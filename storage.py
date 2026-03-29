# -*- coding: utf-8 -*-
"""SQLite-backed storage for AI Feed Relay bot.

Drop-in replacement for the JSON/fcntl-based storage.  All public functions
keep the exact same signatures, return types, and semantics. The SQLite
database lives in RUNTIME_DATA_DIR / "feedrelay.db" and uses WAL mode for
concurrent reads, while operator-managed source files stay in DATA_DIR.
"""

import json
import logging
import re
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import List, Optional
from urllib.parse import urlsplit

from config import (
    LLM_GATE_MAX_HISTORY_ITEMS,
    LLM_GATE_WINDOW_DAYS,
    MAX_AGE_DAYS,
    MAX_SEEN_KEYS,
    MODEL_DEDUPE_WINDOW_HOURS,
    PENDING_MAX_AGE_DAYS,
    PENDING_MAX_ITEMS,
    PUBLISHED_POSTS_MAX_AGE_DAYS,
    PUBLISHED_POSTS_PATH,
    QUALITY_AUDIT_MAX_EVENTS,
    RELEASE_CURATION_WINDOW_HOURS,
    RUNTIME_DATA_DIR,
    STORAGE_PATH,
    normalize_x_username,
)
from rss import _normalize_link_for_dedupe

logger = logging.getLogger("rss-mod-bot")

# ── compat constants (kept for callers that may import them) ──────────────
STORAGE_LOCK_PATH = STORAGE_PATH.with_suffix(f"{STORAGE_PATH.suffix}.lock")
PUBLISHED_LOCK_PATH = PUBLISHED_POSTS_PATH.with_suffix(
    f"{PUBLISHED_POSTS_PATH.suffix}.lock"
)
PUBLISH_CLAIM_TTL_SECONDS = 900
X_POST_EVENTS_MAX_ITEMS = 5000
X_POST_EVENTS_MAX_AGE_DAYS = 120
HF_WATCH_SEEN_MAX_ITEMS = 5000
HF_WATCH_SEEN_MAX_AGE_DAYS = 180
STORAGE_TMP_CLEANUP_MAX_AGE_SECONDS = 3600
STORAGE_TMP_CLEANUP_KEEP_RECENT = 2
LOCK_TIMEOUT_SECONDS = 30
EVENT_AUDIT_DEDUPE_HOURS = 6

# ── SQLite path ───────────────────────────────────────────────────────────
LEGACY_DATA_DIR = STORAGE_PATH.parent
DATA_DIR = RUNTIME_DATA_DIR
LEGACY_DB_PATH = LEGACY_DATA_DIR / "feedrelay.db"
DB_PATH = DATA_DIR / "feedrelay.db"

# ── connection singleton ──────────────────────────────────────────────────
_conn: Optional[sqlite3.Connection] = None
_conn_lock = threading.Lock()
_write_tx_lock = threading.RLock()
_tx_state = threading.local()
_thread_conn = threading.local()
_db_initialized = False

_SCHEMA_SQL = """\
CREATE TABLE IF NOT EXISTS seen (
    dedupe_key TEXT PRIMARY KEY,
    ts         REAL
);
CREATE TABLE IF NOT EXISTS pending (
    callback_key   TEXT PRIMARY KEY,
    payload        TEXT,
    dedupe_key     TEXT,
    pending_added_at REAL
);
CREATE TABLE IF NOT EXISTS publish_claims (
    dedupe_key TEXT PRIMARY KEY,
    ts         REAL
);
CREATE TABLE IF NOT EXISTS model_seen (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    model_id TEXT,
    link_key TEXT,
    title_fp TEXT,
    ts       REAL
);
CREATE TABLE IF NOT EXISTS quality_audit (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    ts        REAL,
    event     TEXT,
    count     INTEGER,
    reason    TEXT,
    model_id  TEXT,
    dedupe_key TEXT,
    source    TEXT
);
CREATE TABLE IF NOT EXISTS translation_failures (
    id     INTEGER PRIMARY KEY AUTOINCREMENT,
    ts     REAL,
    reason TEXT,
    error  TEXT
);
CREATE TABLE IF NOT EXISTS fetch_incidents (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    ts      REAL,
    kind    TEXT,
    source  TEXT,
    message TEXT
);
CREATE TABLE IF NOT EXISTS event_audit_log (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    ts        REAL,
    event     TEXT,
    source    TEXT,
    title     TEXT,
    link      TEXT,
    reason    TEXT,
    feed_url  TEXT,
    pub_date  TEXT,
    dedupe_key TEXT
);
CREATE TABLE IF NOT EXISTS event_audit_dedup (
    dedup_key TEXT PRIMARY KEY,
    ts        REAL
);
CREATE TABLE IF NOT EXISTS runtime_state (
    key   TEXT PRIMARY KEY,
    value REAL
);
CREATE TABLE IF NOT EXISTS runtime_state_json (
    key   TEXT PRIMARY KEY,
    value TEXT
);
CREATE TABLE IF NOT EXISTS channel_sync_state (
    chat_id         INTEGER PRIMARY KEY,
    last_message_id INTEGER,
    synced_at       REAL
);
CREATE TABLE IF NOT EXISTS hf_watch_seen (
    paper_id TEXT PRIMARY KEY,
    ts       REAL
);
CREATE TABLE IF NOT EXISTS semantic_index (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    ts        REAL,
    link_key  TEXT UNIQUE,
    source    TEXT,
    text      TEXT,
    embedding TEXT
);
CREATE TABLE IF NOT EXISTS release_merge_posts (
    group_key TEXT PRIMARY KEY,
    payload   TEXT
);
CREATE TABLE IF NOT EXISTS x_post_events (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    ts         REAL,
    tweet_id   TEXT,
    dedupe_key TEXT,
    ab_group   TEXT,
    hashtag    TEXT,
    mention    TEXT,
    identity_key TEXT,
    chat_id    INTEGER,
    message_id INTEGER,
    source_url TEXT,
    text       TEXT
);
CREATE TABLE IF NOT EXISTS x_identity_registry (
    entity_key       TEXT PRIMARY KEY,
    kind             TEXT,
    display_name     TEXT,
    aliases_json     TEXT,
    x_username       TEXT,
    verified         INTEGER DEFAULT 0,
    confidence       REAL DEFAULT 0,
    source           TEXT,
    last_seen_at     REAL,
    last_verified_at REAL
);
CREATE TABLE IF NOT EXISTS published_posts (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id       INTEGER,
    one_liner     TEXT,
    link          TEXT,
    link_norm     TEXT DEFAULT '',
    published_at  REAL,
    message_id    INTEGER,
    chat_username TEXT,
    post_url      TEXT
);
CREATE TABLE IF NOT EXISTS inline_share_events (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    ts               REAL,
    result_id        TEXT,
    query            TEXT,
    from_user_id     INTEGER,
    from_username    TEXT,
    share_lang       TEXT,
    post_url         TEXT,
    channel_username TEXT,
    message_id       INTEGER
);

CREATE INDEX IF NOT EXISTS idx_seen_ts ON seen(ts);
CREATE INDEX IF NOT EXISTS idx_pending_dedupe ON pending(dedupe_key);
CREATE INDEX IF NOT EXISTS idx_pending_added ON pending(pending_added_at);
CREATE INDEX IF NOT EXISTS idx_model_seen_model_ts ON model_seen(model_id, ts);
CREATE INDEX IF NOT EXISTS idx_quality_audit_ts ON quality_audit(ts);
CREATE INDEX IF NOT EXISTS idx_translation_failures_ts ON translation_failures(ts);
CREATE INDEX IF NOT EXISTS idx_fetch_incidents_ts ON fetch_incidents(ts);
CREATE INDEX IF NOT EXISTS idx_event_audit_log_ts ON event_audit_log(ts);
CREATE INDEX IF NOT EXISTS idx_event_audit_log_event ON event_audit_log(event);
CREATE INDEX IF NOT EXISTS idx_hf_watch_seen_ts ON hf_watch_seen(ts);
CREATE INDEX IF NOT EXISTS idx_semantic_index_ts ON semantic_index(ts);
CREATE INDEX IF NOT EXISTS idx_x_post_events_ts ON x_post_events(ts);
CREATE INDEX IF NOT EXISTS idx_x_post_events_tweet ON x_post_events(tweet_id);
CREATE INDEX IF NOT EXISTS idx_x_post_events_dedupe ON x_post_events(dedupe_key);
CREATE INDEX IF NOT EXISTS idx_x_identity_registry_username ON x_identity_registry(x_username);
CREATE INDEX IF NOT EXISTS idx_x_identity_registry_verified ON x_identity_registry(verified, confidence);
CREATE INDEX IF NOT EXISTS idx_published_posts_at ON published_posts(published_at);
CREATE INDEX IF NOT EXISTS idx_published_posts_link_chat ON published_posts(link, chat_id);
CREATE INDEX IF NOT EXISTS idx_published_posts_link_norm ON published_posts(link_norm);
CREATE INDEX IF NOT EXISTS idx_inline_share_events_ts ON inline_share_events(ts);
CREATE INDEX IF NOT EXISTS idx_inline_share_events_post ON inline_share_events(post_url);
CREATE INDEX IF NOT EXISTS idx_inline_share_events_user_result ON inline_share_events(from_user_id, result_id);

CREATE TABLE IF NOT EXISTS schema_version (
    version INTEGER PRIMARY KEY
);
"""

CURRENT_SCHEMA_VERSION = 1

_MIGRATIONS: dict[int, str] = {
    # version 1 → 2: add example (placeholder for future migrations)
    # 2: "ALTER TABLE ... ADD COLUMN ...;",
}


def _apply_migrations(conn: sqlite3.Connection) -> None:
    """Run pending schema migrations in order."""
    row = conn.execute("SELECT MAX(version) FROM schema_version").fetchone()
    db_version = int(row[0] or 0) if row and row[0] is not None else 0
    if db_version >= CURRENT_SCHEMA_VERSION:
        return
    if db_version == 0:
        conn.execute(
            "INSERT OR IGNORE INTO schema_version(version) VALUES(?)",
            (CURRENT_SCHEMA_VERSION,),
        )
        conn.commit()
        return
    for ver in sorted(_MIGRATIONS):
        if ver > db_version:
            conn.executescript(_MIGRATIONS[ver])
            conn.execute(
                "INSERT OR REPLACE INTO schema_version(version) VALUES(?)", (ver,)
            )
            conn.commit()
            logger.info("storage: applied migration to schema version %d", ver)


def _configure_conn(conn: sqlite3.Connection) -> sqlite3.Connection:
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA busy_timeout=30000")
    return conn


def _seed_runtime_db_from_legacy_if_needed() -> None:
    """One-time copy from the legacy bind-mounted DB into the runtime DB path."""
    if DB_PATH == LEGACY_DB_PATH:
        return
    if DB_PATH.exists() or not LEGACY_DB_PATH.exists():
        return
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    src = None
    dst = None
    try:
        src = sqlite3.connect(str(LEGACY_DB_PATH), check_same_thread=False)
        dst = sqlite3.connect(str(DB_PATH), check_same_thread=False)
        src.backup(dst)
        dst.commit()
        try:
            (DATA_DIR / ".sqlite_migrated").write_text(str(time.time()))
        except OSError:
            pass
        logger.info(
            "storage: seeded runtime DB from legacy path %s -> %s",
            LEGACY_DB_PATH,
            DB_PATH,
        )
    except Exception as e:
        logger.warning(
            "storage: failed to seed runtime DB from legacy path %s -> %s: %s",
            LEGACY_DB_PATH,
            DB_PATH,
            e,
        )
    finally:
        if dst is not None:
            try:
                dst.close()
            except Exception:
                pass
        if src is not None:
            try:
                src.close()
            except Exception:
                pass


def _initialize_db_once() -> None:
    global _db_initialized
    if _db_initialized:
        return
    with _conn_lock:
        if _db_initialized:
            return
        _seed_runtime_db_from_legacy_if_needed()
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        conn = _configure_conn(sqlite3.connect(str(DB_PATH), check_same_thread=False))
        try:
            conn.executescript(_SCHEMA_SQL)
            _apply_migrations(conn)
            _maybe_migrate_json(conn)
            _ensure_x_post_event_columns(conn)
            _ensure_link_norm_column(conn)
        finally:
            conn.close()
        _db_initialized = True


def _get_conn() -> sqlite3.Connection:
    global _conn
    _initialize_db_once()
    conn = getattr(_thread_conn, "conn", None)
    if conn is not None:
        return conn
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = _configure_conn(sqlite3.connect(str(DB_PATH), check_same_thread=False))
    _thread_conn.conn = conn
    if threading.current_thread() is threading.main_thread():
        _conn = conn
    return conn


def _ensure_link_norm_column(conn: sqlite3.Connection) -> None:
    """Add link_norm column to published_posts if missing and backfill it."""
    cols = {row[1] for row in conn.execute("PRAGMA table_info(published_posts)").fetchall()}
    if "link_norm" in cols:
        empty = conn.execute(
            "SELECT COUNT(*) FROM published_posts WHERE link_norm IS NULL OR link_norm = ''"
        ).fetchone()[0]
        if not empty:
            return
    else:
        conn.execute("ALTER TABLE published_posts ADD COLUMN link_norm TEXT DEFAULT ''")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_published_posts_link_norm ON published_posts(link_norm)"
        )
    rows = conn.execute("SELECT id, link FROM published_posts WHERE link_norm IS NULL OR link_norm = ''").fetchall()
    if rows:
        for row_id, link_raw in rows:
            norm = _normalize_link_for_dedupe((link_raw or "").strip())
            conn.execute("UPDATE published_posts SET link_norm=? WHERE id=?", (norm, row_id))
        conn.commit()
        logger.info("storage: backfilled link_norm for %d published_posts rows", len(rows))


def _ensure_x_post_event_columns(conn: sqlite3.Connection) -> None:
    """Add newer x_post_events columns for installs created before mention support."""
    cols = {row[1] for row in conn.execute("PRAGMA table_info(x_post_events)").fetchall()}
    changed = False
    if "mention" not in cols:
        conn.execute("ALTER TABLE x_post_events ADD COLUMN mention TEXT DEFAULT ''")
        changed = True
    if "identity_key" not in cols:
        conn.execute("ALTER TABLE x_post_events ADD COLUMN identity_key TEXT DEFAULT ''")
        changed = True
    if changed:
        conn.commit()
        logger.info("storage: ensured x_post_events mention columns")


@contextmanager
def _tx():
    """Write transaction with IMMEDIATE lock."""
    conn = _get_conn()
    depth = int(getattr(_tx_state, "depth", 0) or 0)
    if depth > 0:
        _tx_state.depth = depth + 1
        try:
            yield conn
        finally:
            _tx_state.depth = max(0, int(getattr(_tx_state, "depth", 1) or 1) - 1)
        return

    with _write_tx_lock:
        _tx_state.depth = 1
        conn.execute("BEGIN IMMEDIATE")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            _tx_state.depth = 0


# ── JSON → SQLite one-time migration ─────────────────────────────────────

def _maybe_migrate_json(conn: sqlite3.Connection) -> None:
    marker = DATA_DIR / ".sqlite_migrated"
    if marker.exists():
        _maybe_backfill_published_posts_from_json(conn)
        _maybe_backfill_seen_from_json(conn)
        return
    migrated = False
    if STORAGE_PATH.exists():
        migrated |= _migrate_main_storage(conn)
    if PUBLISHED_POSTS_PATH.exists():
        migrated |= _migrate_published_posts(conn)
    try:
        marker.write_text(str(time.time()))
    except OSError as e:
        logger.warning("storage: failed to write migration marker: %s", e)
    if migrated:
        logger.info("storage: JSON → SQLite migration complete")


def _maybe_backfill_published_posts_from_json(conn: sqlite3.Connection) -> None:
    """Safety net: if SQLite published_posts is nearly empty but JSON has data, re-import.

    Prevents duplicate publishing after DB reset while migration marker persists.
    """
    if not PUBLISHED_POSTS_PATH.exists():
        return
    db_count = conn.execute("SELECT COUNT(*) FROM published_posts").fetchone()[0]
    if db_count >= 200:
        return
    try:
        with open(PUBLISHED_POSTS_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        posts = (
            data.get("posts")
            if isinstance(data, dict)
            else (data if isinstance(data, list) else [])
        )
    except Exception as e:
        logger.warning("storage: backfill: cannot read %s: %s", PUBLISHED_POSTS_PATH, e)
        return
    if not posts or len(posts) <= db_count:
        return
    existing_keys = set()
    for row in conn.execute("SELECT link, chat_id FROM published_posts").fetchall():
        existing_keys.add((row[0], row[1]))
    rows = []
    for p in posts:
        if not isinstance(p, dict):
            continue
        link_val = (p.get("link") or "").strip()
        chat_id = int(p.get("chat_id") or 0)
        if (link_val, chat_id) in existing_keys:
            continue
        mid = p.get("message_id")
        rows.append((
            chat_id,
            (p.get("one_liner") or "").strip(),
            link_val,
            _normalize_link_for_dedupe(link_val),
            float(p.get("published_at") or 0.0),
            int(mid) if mid is not None else None,
            (p.get("chat_username") or "").strip(),
            (p.get("post_url") or "").strip(),
        ))
    if not rows:
        return
    conn.execute("BEGIN")
    try:
        conn.executemany(
            "INSERT INTO published_posts(chat_id,one_liner,link,link_norm,published_at,message_id,chat_username,post_url) VALUES(?,?,?,?,?,?,?,?)",
            rows,
        )
        conn.commit()
        logger.warning(
            "storage: backfill published_posts from JSON: imported %d rows (DB had %d, JSON had %d)",
            len(rows), db_count, len(posts),
        )
    except Exception as e:
        conn.rollback()
        logger.error("storage: backfill published_posts from JSON failed: %s", e)


def _maybe_backfill_seen_from_json(conn: sqlite3.Connection) -> None:
    """Safety net: if SQLite seen table is small but JSON has data, re-import."""
    if not STORAGE_PATH.exists():
        return
    db_count = conn.execute("SELECT COUNT(*) FROM seen").fetchone()[0]
    if db_count >= 500:
        return
    try:
        with open(STORAGE_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return
    except Exception:
        return
    seen = data.get("seen", {})
    seen_at = data.get("seen_at", {})
    if not isinstance(seen, dict) or len(seen) <= db_count:
        return
    existing = {row[0] for row in conn.execute("SELECT dedupe_key FROM seen").fetchall()}
    rows = []
    for k in seen:
        if k in existing:
            continue
        ts = float((seen_at or {}).get(k, 0.0)) if isinstance(seen_at, dict) else 0.0
        rows.append((k, ts))
    if not rows:
        return
    conn.execute("BEGIN")
    try:
        conn.executemany(
            "INSERT OR IGNORE INTO seen(dedupe_key,ts) VALUES(?,?)", rows
        )
        conn.commit()
        logger.warning(
            "storage: backfill seen from JSON: imported %d rows (DB had %d, JSON had %d)",
            len(rows), db_count, len(seen),
        )
    except Exception as e:
        conn.rollback()
        logger.error("storage: backfill seen from JSON failed: %s", e)


def _migrate_main_storage(conn: sqlite3.Connection) -> bool:
    try:
        with open(STORAGE_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return False
    except Exception as e:
        logger.warning("storage: migration: cannot read %s: %s", STORAGE_PATH, e)
        return False

    conn.execute("BEGIN")
    try:
        seen = data.get("seen", {})
        seen_at = data.get("seen_at", {})
        if isinstance(seen, dict):
            rows = []
            for k in seen:
                ts = float((seen_at or {}).get(k, 0.0)) if isinstance(seen_at, dict) else 0.0
                rows.append((k, ts))
            if rows:
                conn.executemany(
                    "INSERT OR IGNORE INTO seen(dedupe_key,ts) VALUES(?,?)", rows
                )

        pending = data.get("pending", {})
        if isinstance(pending, dict):
            rows = []
            for cb, pl in pending.items():
                if not isinstance(pl, dict):
                    continue
                dk = (pl.get("dedupe_key") or "").strip()
                added = float(pl.get("pending_added_at") or 0.0)
                rows.append((cb, json.dumps(pl, ensure_ascii=False), dk, added))
            if rows:
                conn.executemany(
                    "INSERT OR IGNORE INTO pending(callback_key,payload,dedupe_key,pending_added_at) VALUES(?,?,?,?)",
                    rows,
                )

        claims = data.get("publish_claims", {})
        if isinstance(claims, dict):
            rows = [(k, float(v or 0)) for k, v in claims.items()]
            if rows:
                conn.executemany(
                    "INSERT OR IGNORE INTO publish_claims(dedupe_key,ts) VALUES(?,?)", rows
                )

        ms = data.get("model_seen", {})
        if isinstance(ms, dict):
            rows = []
            for mid, entries in ms.items():
                if not isinstance(entries, list):
                    continue
                for e in entries:
                    if not isinstance(e, dict):
                        continue
                    rows.append((
                        mid,
                        (e.get("link_key") or "").strip(),
                        (e.get("title_fp") or "").strip(),
                        float(e.get("ts") or 0.0),
                    ))
            if rows:
                conn.executemany(
                    "INSERT INTO model_seen(model_id,link_key,title_fp,ts) VALUES(?,?,?,?)",
                    rows,
                )

        qa = data.get("quality_audit", [])
        if isinstance(qa, list):
            rows = []
            for e in qa:
                if not isinstance(e, dict):
                    continue
                rows.append((
                    float(e.get("ts") or 0.0),
                    (e.get("event") or "").strip(),
                    int(e.get("count") or 1),
                    (e.get("reason") or "").strip(),
                    (e.get("model_id") or "").strip(),
                    (e.get("dedupe_key") or "").strip(),
                    (e.get("source") or "").strip(),
                ))
            if rows:
                conn.executemany(
                    "INSERT INTO quality_audit(ts,event,count,reason,model_id,dedupe_key,source) VALUES(?,?,?,?,?,?,?)",
                    rows,
                )

        tf = data.get("translation_failures", [])
        if isinstance(tf, list):
            rows = []
            for e in tf:
                if not isinstance(e, dict):
                    continue
                rows.append((
                    float(e.get("ts") or 0.0),
                    (e.get("reason") or "").strip(),
                    (e.get("error") or "").strip(),
                ))
            if rows:
                conn.executemany(
                    "INSERT INTO translation_failures(ts,reason,error) VALUES(?,?,?)", rows
                )

        fi = data.get("fetch_incidents", [])
        if isinstance(fi, list):
            rows = []
            for e in fi:
                if not isinstance(e, dict):
                    continue
                rows.append((
                    float(e.get("ts") or 0.0),
                    (e.get("kind") or "").strip(),
                    (e.get("source") or "").strip(),
                    (e.get("message") or "").strip(),
                ))
            if rows:
                conn.executemany(
                    "INSERT INTO fetch_incidents(ts,kind,source,message) VALUES(?,?,?,?)",
                    rows,
                )

        eal = data.get("event_audit_log", [])
        if isinstance(eal, list):
            rows = []
            for e in eal:
                if not isinstance(e, dict):
                    continue
                rows.append((
                    float(e.get("ts") or 0.0),
                    (e.get("event") or "").strip(),
                    (e.get("source") or "").strip(),
                    (e.get("title") or "").strip(),
                    (e.get("link") or "").strip(),
                    (e.get("reason") or "").strip(),
                    (e.get("feed_url") or "").strip(),
                    (e.get("pub_date") or "").strip(),
                    (e.get("dedupe_key") or "").strip(),
                ))
            if rows:
                conn.executemany(
                    "INSERT INTO event_audit_log(ts,event,source,title,link,reason,feed_url,pub_date,dedupe_key) VALUES(?,?,?,?,?,?,?,?,?)",
                    rows,
                )

        ead = data.get("event_audit_dedup", {})
        if isinstance(ead, dict):
            rows = [(k, float(v or 0)) for k, v in ead.items()]
            if rows:
                conn.executemany(
                    "INSERT OR IGNORE INTO event_audit_dedup(dedup_key,ts) VALUES(?,?)",
                    rows,
                )

        rs = data.get("runtime_state", {})
        if isinstance(rs, dict):
            rows = [(k, float(v or 0)) for k, v in rs.items()]
            if rows:
                conn.executemany(
                    "INSERT OR IGNORE INTO runtime_state(key,value) VALUES(?,?)", rows
                )

        rsj = data.get("runtime_state_json", {})
        if isinstance(rsj, dict):
            rows = [(k, json.dumps(v, ensure_ascii=False)) for k, v in rsj.items()]
            if rows:
                conn.executemany(
                    "INSERT OR IGNORE INTO runtime_state_json(key,value) VALUES(?,?)",
                    rows,
                )

        hf = data.get("hf_watch_seen", {})
        if isinstance(hf, dict):
            rows = [
                ((k or "").strip().lower(), float(v or 0))
                for k, v in hf.items()
                if (k or "").strip()
            ]
            if rows:
                conn.executemany(
                    "INSERT OR IGNORE INTO hf_watch_seen(paper_id,ts) VALUES(?,?)", rows
                )

        si = data.get("semantic_index", [])
        if isinstance(si, list):
            rows = []
            for e in si:
                if not isinstance(e, dict):
                    continue
                lk = (e.get("link_key") or "").strip()
                emb = e.get("embedding")
                if not lk or not isinstance(emb, list):
                    continue
                rows.append((
                    float(e.get("ts") or 0.0),
                    lk,
                    (e.get("source") or "").strip(),
                    (e.get("text") or "").strip(),
                    json.dumps(emb),
                ))
            if rows:
                conn.executemany(
                    "INSERT OR IGNORE INTO semantic_index(ts,link_key,source,text,embedding) VALUES(?,?,?,?,?)",
                    rows,
                )

        rmp = data.get("release_merge_posts", {})
        if isinstance(rmp, dict):
            rows = []
            for k, v in rmp.items():
                if not isinstance(v, dict):
                    continue
                rows.append((k, json.dumps(v, ensure_ascii=False)))
            if rows:
                conn.executemany(
                    "INSERT OR IGNORE INTO release_merge_posts(group_key,payload) VALUES(?,?)",
                    rows,
                )

        xpe = data.get("x_post_events", [])
        if isinstance(xpe, list):
            rows = []
            for e in xpe:
                if not isinstance(e, dict):
                    continue
                rows.append((
                    float(e.get("ts") or 0.0),
                    str(e.get("tweet_id") or "").strip(),
                    (e.get("dedupe_key") or "").strip(),
                    (e.get("ab_group") or "").strip(),
                    (e.get("hashtag") or "").strip(),
                    int(e.get("chat_id") or 0),
                    int(e.get("message_id") or 0),
                    (e.get("source_url") or "").strip(),
                    (e.get("text") or "").strip(),
                ))
            if rows:
                conn.executemany(
                    "INSERT INTO x_post_events(ts,tweet_id,dedupe_key,ab_group,hashtag,chat_id,message_id,source_url,text) VALUES(?,?,?,?,?,?,?,?,?)",
                    rows,
                )

        conn.commit()
        logger.info(
            "storage: migrated main JSON → SQLite (%s seen rows)",
            conn.execute("SELECT COUNT(*) FROM seen").fetchone()[0],
        )
        return True
    except Exception as e:
        conn.rollback()
        logger.error("storage: migration of main JSON failed: %s", e)
        return False


def _migrate_published_posts(conn: sqlite3.Connection) -> bool:
    try:
        with open(PUBLISHED_POSTS_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        posts = (
            data.get("posts")
            if isinstance(data, dict)
            else (data if isinstance(data, list) else [])
        )
    except Exception as e:
        logger.warning("storage: migration: cannot read %s: %s", PUBLISHED_POSTS_PATH, e)
        return False
    if not posts:
        return False
    rows = []
    for p in posts:
        if not isinstance(p, dict):
            continue
        mid = p.get("message_id")
        link_val = (p.get("link") or "").strip()
        rows.append((
            int(p.get("chat_id") or 0),
            (p.get("one_liner") or "").strip(),
            link_val,
            _normalize_link_for_dedupe(link_val),
            float(p.get("published_at") or 0.0),
            int(mid) if mid is not None else None,
            (p.get("chat_username") or "").strip(),
            (p.get("post_url") or "").strip(),
        ))
    if not rows:
        return False
    conn.execute("BEGIN")
    try:
        conn.executemany(
            "INSERT INTO published_posts(chat_id,one_liner,link,link_norm,published_at,message_id,chat_username,post_url) VALUES(?,?,?,?,?,?,?,?)",
            rows,
        )
        conn.commit()
        logger.info("storage: migrated published_posts JSON → SQLite (%d rows)", len(rows))
        return True
    except Exception as e:
        conn.rollback()
        logger.error("storage: migration of published_posts failed: %s", e)
        return False


# ── helpers ───────────────────────────────────────────────────────────────

def _pub_date_to_ts(pub_date: str) -> float:
    if not (pub_date or "").strip():
        return 0.0
    raw = (pub_date or "").strip().replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(raw).timestamp()
    except Exception:
        pass
    try:
        from email.utils import parsedate_to_datetime
        return parsedate_to_datetime(raw).timestamp()
    except Exception:
        return 0.0


def _normalize_embedding(embedding: list[float]) -> list[float]:
    out = []
    for x in embedding or []:
        try:
            out.append(round(float(x), 8))
        except Exception:
            continue
    return out


def _event_audit_dedup_key(dedupe_key: str, event_type: str) -> str:
    return f"{(event_type or '').strip()}||{(dedupe_key or '').strip()}"


# ── trim / cleanup (SQL-based) ───────────────────────────────────────────

def _cleanup_pending_sql(
    conn: sqlite3.Connection,
    *,
    now: Optional[float] = None,
    max_age_days: int = PENDING_MAX_AGE_DAYS,
    max_items: int = PENDING_MAX_ITEMS,
) -> dict:
    stamp = float(now or time.time())
    cutoff = stamp - max(1, int(max_age_days)) * 86400

    removed_by_age = conn.execute(
        "DELETE FROM pending WHERE pending_added_at > 0 AND pending_added_at < ?",
        (cutoff,),
    ).rowcount

    max_items_int = max(100, int(max_items))
    total = conn.execute("SELECT COUNT(*) FROM pending").fetchone()[0]
    removed_by_limit = 0
    if total > max_items_int:
        removed_by_limit = conn.execute(
            "DELETE FROM pending WHERE callback_key NOT IN "
            "(SELECT callback_key FROM pending ORDER BY pending_added_at DESC LIMIT ?)",
            (max_items_int,),
        ).rowcount

    total = conn.execute("SELECT COUNT(*) FROM pending").fetchone()[0]
    return {
        "removed_by_age": removed_by_age,
        "removed_by_limit": removed_by_limit,
        "pending_total": total,
    }


_TRIM_INTERVAL_SECONDS = 300
_last_trim_ts: float = 0.0
_trim_lock = threading.Lock()


def _trim(conn: sqlite3.Connection) -> None:
    """Periodic cleanup of old rows. Designed to be called from a scheduled job.

    Also safe to call inline — a time-based throttle prevents running more
    often than _TRIM_INTERVAL_SECONDS.
    """
    global _last_trim_ts
    now = time.time()
    if now - _last_trim_ts < _TRIM_INTERVAL_SECONDS:
        return
    if not _trim_lock.acquire(blocking=False):
        return
    try:
        _last_trim_ts = now

        # ── seen: age + limit ─────────────────────────────────────────
        cutoff = now - MAX_AGE_DAYS * 86400
        conn.execute("DELETE FROM seen WHERE ts > 0 AND ts < ?", (cutoff,))
        cnt = conn.execute("SELECT COUNT(*) FROM seen").fetchone()[0]
        if cnt > MAX_SEEN_KEYS:
            conn.execute(
                "DELETE FROM seen WHERE dedupe_key NOT IN "
                "(SELECT dedupe_key FROM seen ORDER BY ts DESC LIMIT ?)",
                (MAX_SEEN_KEYS,),
            )

        # ── pending: orphans whose dedupe_key left seen ───────────────
        conn.execute(
            "DELETE FROM pending "
            "WHERE dedupe_key IS NOT NULL AND dedupe_key != '' "
            "AND dedupe_key NOT IN (SELECT dedupe_key FROM seen)"
        )
        _cleanup_pending_sql(conn, now=now)

        # ── x_post_events: age + limit ────────────────────────────────
        x_cutoff = now - X_POST_EVENTS_MAX_AGE_DAYS * 86400
        conn.execute(
            "DELETE FROM x_post_events WHERE ts < ? OR tweet_id IS NULL OR tweet_id = ''",
            (x_cutoff,),
        )
        xc = conn.execute("SELECT COUNT(*) FROM x_post_events").fetchone()[0]
        if xc > X_POST_EVENTS_MAX_ITEMS:
            conn.execute(
                "DELETE FROM x_post_events WHERE id NOT IN "
                "(SELECT id FROM x_post_events ORDER BY ts DESC LIMIT ?)",
                (X_POST_EVENTS_MAX_ITEMS,),
            )

        # ── publish_claims: stale ─────────────────────────────────────
        stale_cutoff = now - max(PUBLISH_CLAIM_TTL_SECONDS * 2, 600)
        conn.execute("DELETE FROM publish_claims WHERE ts < ?", (stale_cutoff,))

        # ── model_seen: age ───────────────────────────────────────────
        model_cutoff = now - max(MODEL_DEDUPE_WINDOW_HOURS * 3600 * 2, 3600)
        conn.execute("DELETE FROM model_seen WHERE ts < ?", (model_cutoff,))

        # ── quality_audit: age + limit ────────────────────────────────
        conn.execute("DELETE FROM quality_audit WHERE ts < ?", (now - 30 * 86400,))
        qc = conn.execute("SELECT COUNT(*) FROM quality_audit").fetchone()[0]
        if qc > QUALITY_AUDIT_MAX_EVENTS:
            conn.execute(
                "DELETE FROM quality_audit WHERE id NOT IN "
                "(SELECT id FROM quality_audit ORDER BY ts DESC LIMIT ?)",
                (QUALITY_AUDIT_MAX_EVENTS,),
            )

        # ── hf_watch_seen: age + limit ────────────────────────────────
        hf_cutoff = now - HF_WATCH_SEEN_MAX_AGE_DAYS * 86400
        conn.execute(
            "DELETE FROM hf_watch_seen WHERE ts <= 0 OR ts < ? OR paper_id = ''",
            (hf_cutoff,),
        )
        hc = conn.execute("SELECT COUNT(*) FROM hf_watch_seen").fetchone()[0]
        if hc > HF_WATCH_SEEN_MAX_ITEMS:
            conn.execute(
                "DELETE FROM hf_watch_seen WHERE paper_id NOT IN "
                "(SELECT paper_id FROM hf_watch_seen ORDER BY ts DESC LIMIT ?)",
                (HF_WATCH_SEEN_MAX_ITEMS,),
            )

        # ── translation_failures: age + limit ─────────────────────────
        conn.execute(
            "DELETE FROM translation_failures WHERE ts < ?", (now - 14 * 86400,)
        )
        tc = conn.execute("SELECT COUNT(*) FROM translation_failures").fetchone()[0]
        if tc > 3000:
            conn.execute(
                "DELETE FROM translation_failures WHERE id NOT IN "
                "(SELECT id FROM translation_failures ORDER BY ts DESC LIMIT 3000)"
            )

        # ── event_audit_log: age + limit ──────────────────────────────
        conn.execute("DELETE FROM event_audit_log WHERE ts < ?", (now - 7 * 86400,))
        ec = conn.execute("SELECT COUNT(*) FROM event_audit_log").fetchone()[0]
        if ec > 15000:
            conn.execute(
                "DELETE FROM event_audit_log WHERE id NOT IN "
                "(SELECT id FROM event_audit_log ORDER BY ts DESC LIMIT 15000)"
            )

        # ── event_audit_dedup: trim when over 30k ─────────────────────
        dc = conn.execute("SELECT COUNT(*) FROM event_audit_dedup").fetchone()[0]
        if dc > 30000:
            conn.execute(
                "DELETE FROM event_audit_dedup WHERE ts < ?", (now - 7 * 86400,)
            )

        # ── semantic_index: age + limit ───────────────────────────────
        sem_cutoff = now - max(1, LLM_GATE_WINDOW_DAYS * 2) * 86400
        conn.execute("DELETE FROM semantic_index WHERE ts < ?", (sem_cutoff,))
        conn.execute(
            "DELETE FROM semantic_index "
            "WHERE link_key IS NULL OR link_key = '' "
            "OR embedding IS NULL OR embedding = ''"
        )
        max_sem = max(200, LLM_GATE_MAX_HISTORY_ITEMS * 4)
        sc = conn.execute("SELECT COUNT(*) FROM semantic_index").fetchone()[0]
        if sc > max_sem:
            conn.execute(
                "DELETE FROM semantic_index WHERE id NOT IN "
                "(SELECT id FROM semantic_index ORDER BY ts DESC LIMIT ?)",
                (max_sem,),
            )

        # ── release_merge_posts: age (ts extracted from JSON payload) ─────
        merge_cutoff = (
            now - max(24.0, float(RELEASE_CURATION_WINDOW_HOURS) * 3.0) * 3600.0
        )
        conn.execute(
            "DELETE FROM release_merge_posts WHERE "
            "COALESCE(json_extract(payload,'$.last_updated_at'),"
            "json_extract(payload,'$.created_at'),0.0) <= 0 "
            "OR COALESCE(json_extract(payload,'$.last_updated_at'),"
            "json_extract(payload,'$.created_at'),0.0) < ?",
            (merge_cutoff,),
        )

        # ── fetch_incidents: age + limit ──────────────────────────────
        conn.execute("DELETE FROM fetch_incidents WHERE ts < ?", (now - 7 * 86400,))
        fc = conn.execute("SELECT COUNT(*) FROM fetch_incidents").fetchone()[0]
        if fc > 400:
            conn.execute(
                "DELETE FROM fetch_incidents WHERE id NOT IN "
                "(SELECT id FROM fetch_incidents ORDER BY ts DESC LIMIT 400)"
            )
    finally:
        _trim_lock.release()


def run_periodic_trim() -> None:
    """Entry point for scheduled trim job. Safe to call from any context."""
    conn = _get_conn()
    _trim(conn)
    conn.commit()


# ── public API (same signatures, return types, semantics) ────────────────


def is_already_published(dedupe_key: str) -> bool:
    """Единственный источник правды: был ли этот контент уже опубликован в канал.

    Проверяет published_posts по нормализованной ссылке. Вызывать ВСЕГДА перед
    любой отправкой в READY_CHAT_ID / READY_CHAT_ID_RU (автопостинг и Approve → каналы).
    seen вытирается по лимиту 1000 и по возрасту — на него не полагаться для «не дублировать».
    """
    key = (dedupe_key or "").strip()
    if not key:
        return False
    key_lower = key.lower()
    key_norm = _normalize_link_for_dedupe(key)
    conn = _get_conn()
    candidates = [key_lower, key, key_norm]
    if "#" in key_lower:
        candidates = [key_lower, key]
    row = conn.execute(
        "SELECT 1 FROM published_posts "
        "WHERE LOWER(link) = ? OR link_norm IN ({}) LIMIT 1".format(
            ",".join("?" for _ in candidates)
        ),
        (key_lower, *candidates),
    ).fetchone()
    return row is not None


def claim_publish(dedupe_key: str, ttl_seconds: int = PUBLISH_CLAIM_TTL_SECONDS) -> bool:
    """Атомарно забронировать публикацию dedupe_key.

    Возвращает True только для первого воркера/инстанса, который взял claim.
    Уже опубликованные (по истории published_posts) и в seen — не публикуем повторно.
    """
    if is_already_published(dedupe_key):
        return False
    now = time.time()
    with _tx() as conn:
        if conn.execute(
            "SELECT 1 FROM seen WHERE dedupe_key=?", (dedupe_key,)
        ).fetchone():
            return False
        row = conn.execute(
            "SELECT ts FROM publish_claims WHERE dedupe_key=?", (dedupe_key,)
        ).fetchone()
        if row and (now - row[0]) < max(1, int(ttl_seconds)):
            return False
        conn.execute(
            "INSERT OR REPLACE INTO publish_claims(dedupe_key,ts) VALUES(?,?)",
            (dedupe_key, now),
        )
    return True


def finalize_publish_claim(dedupe_key: str, success: bool) -> None:
    """Снять claim; при success=True отметить dedupe_key в seen (история канала — в save_published_post)."""
    with _tx() as conn:
        conn.execute("DELETE FROM publish_claims WHERE dedupe_key=?", (dedupe_key,))
        if success:
            conn.execute(
                "INSERT OR REPLACE INTO seen(dedupe_key,ts) VALUES(?,?)",
                (dedupe_key, time.time()),
            )


def is_seen(dedupe_key: str) -> bool:
    conn = _get_conn()
    return conn.execute(
        "SELECT 1 FROM seen WHERE dedupe_key=?", (dedupe_key,)
    ).fetchone() is not None


def mark_seen(dedupe_key: str) -> None:
    """Отметить ключ как просмотренный без сохранения в pending (для автопубликации без модерации)."""
    now = time.time()
    with _tx() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO seen(dedupe_key,ts) VALUES(?,?)",
            (dedupe_key, now),
        )
        conn.execute(
            "DELETE FROM publish_claims WHERE dedupe_key=?", (dedupe_key,)
        )


def mark_seen_and_store(dedupe_key: str, callback_key: str, payload: dict) -> None:
    now = time.time()
    pending_payload = {**payload, "dedupe_key": dedupe_key}
    if not float(pending_payload.get("pending_added_at") or 0.0):
        pending_payload["pending_added_at"] = now
    added_at = float(pending_payload.get("pending_added_at") or now)
    with _tx() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO seen(dedupe_key,ts) VALUES(?,?)",
            (dedupe_key, now),
        )
        conn.execute(
            "DELETE FROM publish_claims WHERE dedupe_key=?", (dedupe_key,)
        )
        conn.execute(
            "INSERT OR REPLACE INTO pending(callback_key,payload,dedupe_key,pending_added_at) VALUES(?,?,?,?)",
            (callback_key, json.dumps(pending_payload, ensure_ascii=False), dedupe_key, added_at),
        )


def get_pending(callback_key: str) -> Optional[dict]:
    conn = _get_conn()
    row = conn.execute(
        "SELECT payload FROM pending WHERE callback_key=?", (callback_key,)
    ).fetchone()
    if row is None:
        return None
    try:
        return json.loads(row[0])
    except (json.JSONDecodeError, TypeError, ValueError) as e:
        logger.warning("get_pending: corrupt payload for %s: %s", callback_key, e)
        return None


def pop_pending(callback_key: str) -> Optional[dict]:
    """Атомарно получить payload по callback_key и удалить из pending (для Approve)."""
    with _tx() as conn:
        row = conn.execute(
            "SELECT payload FROM pending WHERE callback_key=?", (callback_key,)
        ).fetchone()
        if row is None:
            return None
        conn.execute("DELETE FROM pending WHERE callback_key=?", (callback_key,))
    try:
        return json.loads(row[0])
    except (json.JSONDecodeError, TypeError, ValueError) as e:
        logger.warning("pop_pending: corrupt payload for %s: %s", callback_key, e)
        return None


def restore_pending(callback_key: str, payload: dict) -> None:
    """Вернуть payload в pending после сбоя отправки (чтобы пользователь мог снова нажать Approve)."""
    payload_copy = dict(payload or {})
    if not float(payload_copy.get("pending_added_at") or 0.0):
        payload_copy["pending_added_at"] = time.time()
    added_at = float(payload_copy.get("pending_added_at") or time.time())
    dk = (payload_copy.get("dedupe_key") or "").strip()
    with _tx() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO pending(callback_key,payload,dedupe_key,pending_added_at) VALUES(?,?,?,?)",
            (callback_key, json.dumps(payload_copy, ensure_ascii=False), dk, added_at),
        )


def remove_pending(callback_key: str) -> None:
    with _tx() as conn:
        conn.execute("DELETE FROM pending WHERE callback_key=?", (callback_key,))


def find_model_duplicate(
    model_id: str,
    link_key: str,
    title_fp: str,
    extra_title_fps: Optional[list[str]] = None,
    window_hours: int = MODEL_DEDUPE_WINDOW_HOURS,
) -> Optional[str]:
    """Проверить, был ли похожий пост по модели в окне window_hours.

    Возвращает reason: "same_link", "same_title", "same_hf_change_family" или None.
    """
    model = (model_id or "other").strip().lower() or "other"
    now = time.time()
    model_cutoff = now - max(1, int(window_hours)) * 3600
    title_fps = []
    seen_title_fps = set()
    for fp in [title_fp, *((extra_title_fps or []))]:
        clean_fp = (fp or "").strip()
        if not clean_fp or clean_fp in seen_title_fps:
            continue
        seen_title_fps.add(clean_fp)
        title_fps.append(clean_fp)
    conn = _get_conn()
    rows = conn.execute(
        "SELECT link_key, title_fp FROM model_seen "
        "WHERE model_id=? AND ts>=? ORDER BY ts DESC",
        (model, model_cutoff),
    ).fetchall()
    for lk, tfp in rows:
        if link_key and (lk or "") == link_key:
            return "same_link"
        clean_tfp = (tfp or "").strip()
        if clean_tfp and clean_tfp in title_fps:
            if clean_tfp.startswith("hfchg:"):
                return "same_hf_change_family"
            return "same_title"
    return None


def mark_model_seen(
    model_id: str,
    link_key: str,
    title_fp: str,
    extra_title_fps: Optional[list[str]] = None,
    ts: Optional[float] = None,
) -> None:
    model = (model_id or "other").strip().lower() or "other"
    stamp = float(ts or time.time())
    title_fps = []
    seen_title_fps = set()
    for fp in [title_fp, *((extra_title_fps or []))]:
        clean_fp = (fp or "").strip()
        if not clean_fp or clean_fp in seen_title_fps:
            continue
        seen_title_fps.add(clean_fp)
        title_fps.append(clean_fp)
    if not title_fps:
        title_fps = [""]
    with _tx() as conn:
        conn.executemany(
            "INSERT INTO model_seen(model_id,link_key,title_fp,ts) VALUES(?,?,?,?)",
            [
                (model, (link_key or "").strip(), fp, stamp)
                for fp in title_fps
            ],
        )


def record_quality_audit(
    event: str,
    reason: str = "",
    model_id: str = "",
    dedupe_key: str = "",
    source: str = "",
    count: int = 1,
) -> None:
    with _tx() as conn:
        conn.execute(
            "INSERT INTO quality_audit(ts,event,count,reason,model_id,dedupe_key,source) VALUES(?,?,?,?,?,?,?)",
            (
                time.time(),
                (event or "").strip(),
                max(1, int(count or 1)),
                (reason or "").strip(),
                (model_id or "").strip().lower(),
                (dedupe_key or "").strip(),
                (source or "").strip(),
            ),
        )


def record_translation_failure(reason: str, error_text: str = "") -> None:
    with _tx() as conn:
        conn.execute(
            "INSERT INTO translation_failures(ts,reason,error) VALUES(?,?,?)",
            (time.time(), (reason or "").strip(), (error_text or "").strip()[:500]),
        )


def count_translation_failures_since(cutoff_ts: float, reason_substr: str = "") -> int:
    needle = (reason_substr or "").strip().lower()
    conn = _get_conn()
    if not needle:
        row = conn.execute(
            "SELECT COUNT(*) FROM translation_failures WHERE ts>=?", (cutoff_ts,)
        ).fetchone()
        return row[0]
    rows = conn.execute(
        "SELECT reason, error FROM translation_failures WHERE ts>=?", (cutoff_ts,)
    ).fetchall()
    out = 0
    for reason_val, error_val in rows:
        if needle in (error_val or "").lower() or needle in (reason_val or "").lower():
            out += 1
    return out


def record_fetch_incident(kind: str, source: str = "", message: str = "") -> None:
    """Записать инцидент загрузки (rate limit, ошибка API и т.п.) для отчёта."""
    now = time.time()
    with _tx() as conn:
        conn.execute(
            "INSERT INTO fetch_incidents(ts,kind,source,message) VALUES(?,?,?,?)",
            (now, (kind or "").strip()[:64], (source or "").strip()[:200], (message or "").strip()[:300]),
        )
        conn.execute(
            "INSERT INTO event_audit_log(ts,event,source,title,link,reason,feed_url,pub_date,dedupe_key) "
            "VALUES(?,?,?,?,?,?,?,?,?)",
            (
                now,
                f"fetch_{kind}",
                (source or "")[:120],
                "",
                "",
                (message or "")[:200],
                "",
                "",
                "",
            ),
        )
        fc = conn.execute("SELECT COUNT(*) FROM fetch_incidents").fetchone()[0]
        if fc > 500:
            fi_cutoff = now - 7 * 86400
            conn.execute("DELETE FROM fetch_incidents WHERE ts < ?", (fi_cutoff,))
            fc2 = conn.execute("SELECT COUNT(*) FROM fetch_incidents").fetchone()[0]
            if fc2 > 400:
                conn.execute(
                    "DELETE FROM fetch_incidents WHERE id NOT IN "
                    "(SELECT id FROM fetch_incidents ORDER BY ts DESC LIMIT 400)"
                )


def get_fetch_incidents_since(cutoff_ts: float) -> list:
    """Список инцидентов загрузки за период."""
    conn = _get_conn()
    rows = conn.execute(
        "SELECT ts, kind, source, message FROM fetch_incidents WHERE ts>=? ORDER BY ts",
        (cutoff_ts,),
    ).fetchall()
    return [
        {"ts": r[0], "kind": r[1] or "", "source": r[2] or "", "message": r[3] or ""}
        for r in rows
    ]


def record_event_audit(
    event_type: str,
    source: str = "",
    *,
    title: str = "",
    link: str = "",
    reason: str = "",
    feed_url: str = "",
    pub_date: str = "",
    dedupe_key: str = "",
) -> None:
    """Записать событие в audit log. Детали: пост ушёл/не ушёл, причина. Дедуп по (dedupe_key, event_type) за 6ч."""
    event_type = (event_type or "").strip() or "unknown"
    now = time.time()
    dk = (dedupe_key or "").strip() or (link or "").strip()
    dedup_key_str = _event_audit_dedup_key(dk, event_type)
    with _tx() as conn:
        row = conn.execute(
            "SELECT ts FROM event_audit_dedup WHERE dedup_key=?", (dedup_key_str,)
        ).fetchone()
        if row:
            if now - float(row[0] or 0) < EVENT_AUDIT_DEDUPE_HOURS * 3600:
                return
        conn.execute(
            "INSERT INTO event_audit_log(ts,event,source,title,link,reason,feed_url,pub_date,dedupe_key) "
            "VALUES(?,?,?,?,?,?,?,?,?)",
            (
                now,
                event_type,
                (source or "")[:120],
                (title or "")[:300],
                (link or "")[:500],
                (reason or "")[:200],
                (feed_url or "")[:200],
                (pub_date or "")[:80],
                (dedupe_key or "")[:300],
            ),
        )
        conn.execute(
            "INSERT OR REPLACE INTO event_audit_dedup(dedup_key,ts) VALUES(?,?)",
            (dedup_key_str, now),
        )


def record_event_audit_batch(events: list) -> None:
    """Пакетная запись событий (один lock вместо N). events = [dict с полями event, source, title, link, ...]."""
    if not events:
        return
    now = time.time()
    with _tx() as conn:
        added_any = False
        for ev in events:
            event_type = (ev.get("event") or "").strip() or "unknown"
            dk = (ev.get("dedupe_key") or ev.get("link") or "").strip()
            dedup_key_str = _event_audit_dedup_key(dk, event_type)
            row = conn.execute(
                "SELECT ts FROM event_audit_dedup WHERE dedup_key=?",
                (dedup_key_str,),
            ).fetchone()
            if row and now - float(row[0] or 0) < EVENT_AUDIT_DEDUPE_HOURS * 3600:
                continue
            conn.execute(
                "INSERT INTO event_audit_log(ts,event,source,title,link,reason,feed_url,pub_date,dedupe_key) "
                "VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    now,
                    event_type,
                    str(ev.get("source") or "")[:120],
                    str(ev.get("title") or "")[:300],
                    str(ev.get("link") or "")[:500],
                    str(ev.get("reason") or "")[:200],
                    str(ev.get("feed_url") or "")[:200],
                    str(ev.get("pub_date") or "")[:80],
                    str(ev.get("dedupe_key") or "")[:300],
                ),
            )
            conn.execute(
                "INSERT OR REPLACE INTO event_audit_dedup(dedup_key,ts) VALUES(?,?)",
                (dedup_key_str, now),
            )
            added_any = True


def get_event_audit_since(
    cutoff_ts: float,
    event_types: Optional[List[str]] = None,
    limit: int = 500,
) -> list:
    """События за период. event_types — фильтр (пусто = все). limit — макс. записей."""
    conn = _get_conn()
    if event_types:
        want = [t.strip() for t in event_types if (t or "").strip()]
        if want:
            placeholders = ",".join("?" * len(want))
            rows = conn.execute(
                f"SELECT ts,event,source,title,link,reason,feed_url,pub_date,dedupe_key "
                f"FROM event_audit_log WHERE ts>=? AND event IN ({placeholders}) "
                f"ORDER BY ts DESC LIMIT ?",
                (cutoff_ts, *want, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT ts,event,source,title,link,reason,feed_url,pub_date,dedupe_key "
                "FROM event_audit_log WHERE ts>=? ORDER BY ts DESC LIMIT ?",
                (cutoff_ts, limit),
            ).fetchall()
    else:
        rows = conn.execute(
            "SELECT ts,event,source,title,link,reason,feed_url,pub_date,dedupe_key "
            "FROM event_audit_log WHERE ts>=? ORDER BY ts DESC LIMIT ?",
            (cutoff_ts, limit),
        ).fetchall()
    return [
        {
            "ts": r[0],
            "event": r[1] or "",
            "source": r[2] or "",
            "title": r[3] or "",
            "link": r[4] or "",
            "reason": r[5] or "",
            "feed_url": r[6] or "",
            "pub_date": r[7] or "",
            "dedupe_key": r[8] or "",
        }
        for r in rows
    ]


def get_quality_counters_since(cutoff_ts: float) -> dict:
    counters = {
        "published_ok": 0,
        "blocked_promo": 0,
        "blocked_duplicate": 0,
        "blocked_irrelevant": 0,
        "blocked_ru_translation": 0,
        "dropped_auto_age": 0,
        "dropped_mod_age_common": 0,
        "dropped_mod_age_reddit": 0,
        "auto_skipped_claimed": 0,
        "auto_skipped_published": 0,
        "mod_skipped_seen": 0,
        "mod_skipped_limit": 0,
        "reddit_no_engagement": 0,
        "reddit_below_threshold": 0,
        "reddit_metrics_fallback": 0,
        "backfill_auto_published": 0,
        "backfill_auto_skipped": 0,
        "backfill_mod_sent": 0,
        "backfill_mod_skipped": 0,
        "pending_cleanup_removed": 0,
    }
    conn = _get_conn()
    rows = conn.execute(
        "SELECT event, count FROM quality_audit WHERE ts>=?", (cutoff_ts,)
    ).fetchall()
    for ev, cnt in rows:
        ev_s = (ev or "").strip()
        n = max(1, int(cnt or 1))
        counters[ev_s] = counters.get(ev_s, 0) + n
    return counters


def get_runtime_state(key: str, default: float = 0.0) -> float:
    name = (key or "").strip()
    if not name:
        return float(default)
    conn = _get_conn()
    row = conn.execute(
        "SELECT value FROM runtime_state WHERE key=?", (name,)
    ).fetchone()
    if row is None:
        return float(default)
    try:
        return float(row[0])
    except Exception:
        return float(default)


def set_runtime_state(key: str, value: float) -> None:
    name = (key or "").strip()
    if not name:
        return
    with _tx() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO runtime_state(key,value) VALUES(?,?)",
            (name, float(value)),
        )


def get_runtime_state_json(key: str, default=None):
    """Возвращает JSON-значение из runtime_state_json (dict, list и т.д.)."""
    name = (key or "").strip()
    if not name:
        return default
    conn = _get_conn()
    row = conn.execute(
        "SELECT value FROM runtime_state_json WHERE key=?", (name,)
    ).fetchone()
    if row is None:
        return default
    try:
        return json.loads(row[0])
    except Exception:
        return default


def set_runtime_state_json(key: str, value) -> None:
    """Сохраняет JSON-значение (dict, list и т.д.) в runtime_state_json."""
    name = (key or "").strip()
    if not name:
        return
    with _tx() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO runtime_state_json(key,value) VALUES(?,?)",
            (name, json.dumps(value, ensure_ascii=False)),
        )


def get_hf_watch_seen_since(cutoff_ts: float) -> set[str]:
    cutoff = float(cutoff_ts or 0.0)
    conn = _get_conn()
    rows = conn.execute(
        "SELECT paper_id FROM hf_watch_seen WHERE ts>=?", (cutoff,)
    ).fetchall()
    return {r[0] for r in rows if (r[0] or "").strip()}


def mark_hf_watch_seen(paper_ids: List[str], ts: Optional[float] = None) -> int:
    stamp = float(ts or time.time())
    ids = []
    for paper_id in paper_ids or []:
        pid = (paper_id or "").strip().lower()
        if pid:
            ids.append(pid)
    if not ids:
        return 0
    with _tx() as conn:
        conn.executemany(
            "INSERT OR REPLACE INTO hf_watch_seen(paper_id,ts) VALUES(?,?)",
            [(pid, stamp) for pid in ids],
        )
    return len(ids)


def record_x_post_event(
    tweet_id: str,
    *,
    dedupe_key: str = "",
    ab_group: str = "A",
    hashtag: str = "",
    mention: str = "",
    identity_key: str = "",
    chat_id: int = 0,
    message_id: int = 0,
    source_url: str = "",
    text: str = "",
    ts: Optional[float] = None,
) -> None:
    tid = (tweet_id or "").strip()
    if not tid:
        return
    stamp = float(ts or time.time())
    dedupe_key_s = (dedupe_key or "").strip()
    ab = ((ab_group or "A").strip().upper() or "A")[:16]
    ht = (hashtag or "").strip()
    mt = (mention or "").strip()
    identity_key_s = (identity_key or "").strip()
    cid = int(chat_id or 0)
    mid = int(message_id or 0)
    surl = (source_url or "").strip()
    txt = (text or "").strip()[:600]

    with _tx() as conn:
        replaced = False
        row = conn.execute(
            "SELECT id FROM x_post_events WHERE tweet_id=? LIMIT 1", (tid,)
        ).fetchone()
        if row:
            conn.execute(
                "UPDATE x_post_events SET ts=?,tweet_id=?,dedupe_key=?,ab_group=?,"
                "hashtag=?,mention=?,identity_key=?,chat_id=?,message_id=?,source_url=?,text=? WHERE id=?",
                (stamp, tid, dedupe_key_s, ab, ht, mt, identity_key_s, cid, mid, surl, txt, row[0]),
            )
            replaced = True

        if not replaced and dedupe_key_s:
            row = conn.execute(
                "SELECT id FROM x_post_events WHERE dedupe_key=? LIMIT 1",
                (dedupe_key_s,),
            ).fetchone()
            if row:
                conn.execute(
                    "UPDATE x_post_events SET ts=?,tweet_id=?,dedupe_key=?,ab_group=?,"
                    "hashtag=?,mention=?,identity_key=?,chat_id=?,message_id=?,source_url=?,text=? WHERE id=?",
                    (stamp, tid, dedupe_key_s, ab, ht, mt, identity_key_s, cid, mid, surl, txt, row[0]),
                )
                replaced = True

        if not replaced:
            conn.execute(
                "INSERT INTO x_post_events(ts,tweet_id,dedupe_key,ab_group,hashtag,mention,identity_key,chat_id,message_id,source_url,text) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (stamp, tid, dedupe_key_s, ab, ht, mt, identity_key_s, cid, mid, surl, txt),
            )

        if dedupe_key_s:
            conn.execute(
                "INSERT OR REPLACE INTO seen(dedupe_key,ts) VALUES(?,?)",
                (dedupe_key_s, stamp),
            )


def _normalize_identity_key(raw: str) -> str:
    text = " ".join(str(raw or "").strip().split())
    if not text:
        return ""
    text = re.sub(r"[^a-z0-9]+", " ", text.lower())
    return " ".join(text.split())


def _clean_identity_text(raw: str) -> str:
    return " ".join(str(raw or "").strip().split())[:200]


def _parse_identity_aliases(raw: str) -> list[str]:
    if not (raw or "").strip():
        return []
    try:
        data = json.loads(raw)
    except Exception:
        return []
    if not isinstance(data, list):
        return []
    out: list[str] = []
    seen: set[str] = set()
    for item in data:
        text = _clean_identity_text(item)
        key = text.lower()
        if not text or key in seen:
            continue
        seen.add(key)
        out.append(text)
    return out


def _merge_identity_aliases(*values) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for value in values:
        items = value if isinstance(value, list) else [value]
        for item in items:
            text = _clean_identity_text(item)
            key = text.lower()
            if not text or key in seen:
                continue
            seen.add(key)
            out.append(text)
    return out


def _humanize_x_username(username: str) -> str:
    raw = normalize_x_username(username)
    if not raw:
        return ""
    text = re.sub(r"[_\-.]+", " ", raw)
    text = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", text)
    text = re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])", " ", text)
    return _clean_identity_text(text)


def get_x_identity_by_username(username: str) -> Optional[dict]:
    uname = normalize_x_username(username)
    if not uname:
        return None
    conn = _get_conn()
    row = conn.execute(
        "SELECT entity_key,kind,display_name,aliases_json,x_username,verified,confidence,source,last_seen_at,last_verified_at "
        "FROM x_identity_registry WHERE lower(x_username)=? LIMIT 1",
        (uname.lower(),),
    ).fetchone()
    if row is None:
        return None
    return {
        "entity_key": row[0] or "",
        "kind": row[1] or "",
        "display_name": row[2] or "",
        "aliases": _parse_identity_aliases(row[3] or ""),
        "x_username": row[4] or "",
        "verified": bool(row[5]),
        "confidence": float(row[6] or 0.0),
        "source": row[7] or "",
        "last_seen_at": float(row[8] or 0.0),
        "last_verified_at": float(row[9] or 0.0),
    }


def list_x_identities(verified_only: bool = False) -> List[dict]:
    conn = _get_conn()
    query = (
        "SELECT entity_key,kind,display_name,aliases_json,x_username,verified,confidence,source,last_seen_at,last_verified_at "
        "FROM x_identity_registry"
    )
    params: list = []
    if verified_only:
        query += " WHERE verified=1"
    query += " ORDER BY confidence DESC, last_seen_at DESC, entity_key ASC"
    rows = conn.execute(query, params).fetchall()
    out: List[dict] = []
    for row in rows:
        out.append(
            {
                "entity_key": row[0] or "",
                "kind": row[1] or "",
                "display_name": row[2] or "",
                "aliases": _parse_identity_aliases(row[3] or ""),
                "x_username": row[4] or "",
                "verified": bool(row[5]),
                "confidence": float(row[6] or 0.0),
                "source": row[7] or "",
                "last_seen_at": float(row[8] or 0.0),
                "last_verified_at": float(row[9] or 0.0),
            }
        )
    return out


def upsert_x_identity(
    *,
    entity_key: str = "",
    kind: str = "account",
    display_name: str = "",
    aliases: Optional[list] = None,
    x_username: str = "",
    verified: bool = False,
    confidence: float = 0.0,
    source: str = "",
    last_seen_at: float = 0.0,
    last_verified_at: float = 0.0,
) -> Optional[dict]:
    username_s = normalize_x_username(x_username)
    display_s = _clean_identity_text(display_name) or _humanize_x_username(username_s)
    key = _normalize_identity_key(entity_key) or _normalize_identity_key(display_s) or username_s.lower()
    if not key:
        return None
    source_s = _clean_identity_text(source)[:80]
    try:
        confidence_f = max(0.0, min(1.0, float(confidence or 0.0)))
    except Exception:
        confidence_f = 0.0
    stamp = max(float(last_seen_at or 0.0), time.time())
    verified_stamp = float(last_verified_at or 0.0)
    if verified and verified_stamp <= 0.0:
        verified_stamp = stamp
    kind_s = _clean_identity_text(kind) or "account"
    alias_list = _merge_identity_aliases(aliases or [], display_s, _humanize_x_username(username_s))
    if username_s and len(username_s) >= 5:
        alias_list = _merge_identity_aliases(alias_list, username_s)

    with _tx() as conn:
        row = None
        if username_s:
            row = conn.execute(
                "SELECT entity_key,kind,display_name,aliases_json,x_username,verified,confidence,source,last_seen_at,last_verified_at "
                "FROM x_identity_registry WHERE lower(x_username)=? LIMIT 1",
                (username_s.lower(),),
            ).fetchone()
        if row is None:
            row = conn.execute(
                "SELECT entity_key,kind,display_name,aliases_json,x_username,verified,confidence,source,last_seen_at,last_verified_at "
                "FROM x_identity_registry WHERE entity_key=? LIMIT 1",
                (key,),
            ).fetchone()

        if row is not None:
            key = row[0] or key
            kind_s = kind_s or (row[1] or "account")
            display_s = display_s or (row[2] or "")
            alias_list = _merge_identity_aliases(_parse_identity_aliases(row[3] or ""), alias_list)
            username_s = username_s or (row[4] or "")
            verified = bool(verified or row[5])
            confidence_f = max(confidence_f, float(row[6] or 0.0))
            source_s = source_s or (row[7] or "")
            stamp = max(stamp, float(row[8] or 0.0))
            verified_stamp = max(verified_stamp, float(row[9] or 0.0))

        conn.execute(
            "INSERT OR REPLACE INTO x_identity_registry(entity_key,kind,display_name,aliases_json,x_username,verified,confidence,source,last_seen_at,last_verified_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?)",
            (
                key,
                kind_s,
                display_s,
                json.dumps(alias_list, ensure_ascii=False),
                username_s,
                1 if verified else 0,
                confidence_f,
                source_s,
                stamp,
                verified_stamp,
            ),
        )

    return get_x_identity_by_username(username_s) if username_s else next(
        (row for row in list_x_identities() if row.get("entity_key") == key),
        None,
    )


def seed_x_identities_from_sources(sources: Optional[list] = None, ts: Optional[float] = None) -> int:
    stamp = float(ts or time.time())
    source_rows = list(sources or [])
    count = 0
    for entry in source_rows:
        raw = entry.get("username", entry) if isinstance(entry, dict) else entry
        username_s = normalize_x_username(str(raw or ""))
        if not username_s:
            continue
        upsert_x_identity(
            entity_key=username_s.lower(),
            kind="account",
            display_name=_humanize_x_username(username_s) or username_s,
            aliases=[_humanize_x_username(username_s), username_s],
            x_username=username_s,
            verified=True,
            confidence=1.0,
            source="x_sources",
            last_seen_at=stamp,
            last_verified_at=stamp,
        )
        count += 1
    return count


def get_x_post_events_since(cutoff_ts: float) -> List[dict]:
    cutoff = float(cutoff_ts or 0.0)
    conn = _get_conn()
    rows = conn.execute(
        "SELECT ts,tweet_id,dedupe_key,ab_group,hashtag,mention,identity_key,chat_id,message_id,source_url,text "
        "FROM x_post_events WHERE ts>=? ORDER BY ts DESC",
        (cutoff,),
    ).fetchall()
    return [
        {
            "ts": r[0],
            "tweet_id": r[1] or "",
            "dedupe_key": r[2] or "",
            "ab_group": r[3] or "",
            "hashtag": r[4] or "",
            "mention": r[5] or "",
            "identity_key": r[6] or "",
            "chat_id": r[7] or 0,
            "message_id": r[8] or 0,
            "source_url": r[9] or "",
            "text": r[10] or "",
        }
        for r in rows
    ]


def get_x_post_event_by_dedupe_key(dedupe_key: str) -> Optional[dict]:
    key = (dedupe_key or "").strip()
    if not key:
        return None
    conn = _get_conn()
    row = conn.execute(
        "SELECT ts,tweet_id,dedupe_key,ab_group,hashtag,mention,identity_key,chat_id,message_id,source_url,text "
        "FROM x_post_events WHERE dedupe_key=? ORDER BY ts DESC LIMIT 1",
        (key,),
    ).fetchone()
    if row is None:
        return None
    return {
        "ts": row[0],
        "tweet_id": row[1] or "",
        "dedupe_key": row[2] or "",
        "ab_group": row[3] or "",
        "hashtag": row[4] or "",
        "mention": row[5] or "",
        "identity_key": row[6] or "",
        "chat_id": row[7] or 0,
        "message_id": row[8] or 0,
        "source_url": row[9] or "",
        "text": row[10] or "",
    }


def record_inline_share_event(
    *,
    ts: Optional[float] = None,
    result_id: str = "",
    query: str = "",
    from_user_id: int = 0,
    from_username: str = "",
    share_lang: str = "",
    post_url: str = "",
    channel_username: str = "",
    message_id: Optional[int] = None,
) -> None:
    stamp = float(ts or time.time())
    result_id_s = (result_id or "").strip()[:128]
    query_s = " ".join(str(query or "").strip().split())[:255]
    user_id = int(from_user_id or 0)
    username_s = (from_username or "").strip().lstrip("@")[:64]
    lang_s = "ru" if str(share_lang or "").strip().lower() == "ru" else "en"
    post_url_s = (post_url or "").strip()[:300]
    channel_s = (channel_username or "").strip().lstrip("@")[:64]
    msg_id = int(message_id or 0)

    with _tx() as conn:
        if user_id and result_id_s:
            row = conn.execute(
                "SELECT id FROM inline_share_events "
                "WHERE from_user_id=? AND result_id=? AND ABS(ts - ?) < 30 "
                "ORDER BY ts DESC LIMIT 1",
                (user_id, result_id_s, stamp),
            ).fetchone()
            if row:
                conn.execute(
                    "UPDATE inline_share_events "
                    "SET ts=?, query=?, from_username=?, share_lang=?, post_url=?, channel_username=?, message_id=? "
                    "WHERE id=?",
                    (stamp, query_s, username_s, lang_s, post_url_s, channel_s, msg_id, row[0]),
                )
                return
        conn.execute(
            "INSERT INTO inline_share_events(ts,result_id,query,from_user_id,from_username,share_lang,post_url,channel_username,message_id) "
            "VALUES(?,?,?,?,?,?,?,?,?)",
            (stamp, result_id_s, query_s, user_id, username_s, lang_s, post_url_s, channel_s, msg_id),
        )


def get_inline_share_events_since(cutoff_ts: float) -> List[dict]:
    cutoff = float(cutoff_ts or 0.0)
    conn = _get_conn()
    rows = conn.execute(
        "SELECT ts,result_id,query,from_user_id,from_username,share_lang,post_url,channel_username,message_id "
        "FROM inline_share_events WHERE ts>=? ORDER BY ts DESC",
        (cutoff,),
    ).fetchall()
    return [
        {
            "ts": row[0] or 0.0,
            "result_id": row[1] or "",
            "query": row[2] or "",
            "from_user_id": row[3] or 0,
            "from_username": row[4] or "",
            "share_lang": row[5] or "",
            "post_url": row[6] or "",
            "channel_username": row[7] or "",
            "message_id": row[8] or 0,
        }
        for row in rows
    ]


def get_release_merge_post(
    group_key: str,
    window_hours: int = RELEASE_CURATION_WINDOW_HOURS,
    now_ts: Optional[float] = None,
) -> Optional[dict]:
    key = (group_key or "").strip()
    if not key:
        return None
    stamp = float(now_ts or time.time())
    cutoff = stamp - max(1, int(window_hours or 1)) * 3600
    conn = _get_conn()
    row = conn.execute(
        "SELECT payload FROM release_merge_posts WHERE group_key=?", (key,)
    ).fetchone()
    if row is None:
        return None
    try:
        payload = json.loads(row[0])
    except Exception:
        return None
    if not isinstance(payload, dict):
        return None
    ts = float(payload.get("last_updated_at") or payload.get("created_at") or 0.0)
    if ts <= 0 or ts < cutoff:
        return None
    return dict(payload)


def save_release_merge_post(group_key: str, payload: dict) -> None:
    key = (group_key or "").strip()
    if not key or not isinstance(payload, dict):
        return
    cur = dict(payload)
    cur["group_key"] = key
    cur["created_at"] = float(cur.get("created_at") or time.time())
    cur["last_updated_at"] = float(cur.get("last_updated_at") or time.time())
    with _tx() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO release_merge_posts(group_key,payload) VALUES(?,?)",
            (key, json.dumps(cur, ensure_ascii=False)),
        )


def remove_release_merge_post(group_key: str) -> None:
    key = (group_key or "").strip()
    if not key:
        return
    with _tx() as conn:
        conn.execute(
            "DELETE FROM release_merge_posts WHERE group_key=?", (key,)
        )


def claim_runtime_daily_slot(prefix: str, day_id: int, max_items: int) -> tuple[bool, int]:
    """Атомарно зарезервировать слот в дневном лимите для runtime-задачи.

    Возвращает (allowed, used_after_claim).
    """
    name = (prefix or "").strip()
    if not name:
        return False, 0
    day = int(day_id or 0)
    limit = max(1, int(max_items or 1))
    day_key = f"{name}:day"
    count_key = f"{name}:count"
    with _tx() as conn:
        row_d = conn.execute(
            "SELECT value FROM runtime_state WHERE key=?", (day_key,)
        ).fetchone()
        row_c = conn.execute(
            "SELECT value FROM runtime_state WHERE key=?", (count_key,)
        ).fetchone()
        try:
            cur_day = int(float(row_d[0])) if row_d else 0
        except Exception:
            cur_day = 0
        try:
            cur_count = int(float(row_c[0])) if row_c else 0
        except Exception:
            cur_count = 0
        if cur_day != day:
            cur_day = day
            cur_count = 0
        if cur_count >= limit:
            conn.execute(
                "INSERT OR REPLACE INTO runtime_state(key,value) VALUES(?,?)",
                (day_key, float(cur_day)),
            )
            conn.execute(
                "INSERT OR REPLACE INTO runtime_state(key,value) VALUES(?,?)",
                (count_key, float(cur_count)),
            )
            return False, cur_count
        cur_count += 1
        conn.execute(
            "INSERT OR REPLACE INTO runtime_state(key,value) VALUES(?,?)",
            (day_key, float(cur_day)),
        )
        conn.execute(
            "INSERT OR REPLACE INTO runtime_state(key,value) VALUES(?,?)",
            (count_key, float(cur_count)),
        )
        return True, cur_count


def release_runtime_daily_slot(prefix: str, day_id: int) -> int:
    """Откатить один ранее взятый дневной слот (например, при ошибке внешнего API)."""
    name = (prefix or "").strip()
    if not name:
        return 0
    day = int(day_id or 0)
    day_key = f"{name}:day"
    count_key = f"{name}:count"
    with _tx() as conn:
        row_d = conn.execute(
            "SELECT value FROM runtime_state WHERE key=?", (day_key,)
        ).fetchone()
        row_c = conn.execute(
            "SELECT value FROM runtime_state WHERE key=?", (count_key,)
        ).fetchone()
        try:
            cur_day = int(float(row_d[0])) if row_d else 0
        except Exception:
            cur_day = 0
        try:
            cur_count = int(float(row_c[0])) if row_c else 0
        except Exception:
            cur_count = 0
        if cur_day != day:
            return cur_count
        cur_count = max(0, cur_count - 1)
        conn.execute(
            "INSERT OR REPLACE INTO runtime_state(key,value) VALUES(?,?)",
            (day_key, float(cur_day)),
        )
        conn.execute(
            "INSERT OR REPLACE INTO runtime_state(key,value) VALUES(?,?)",
            (count_key, float(cur_count)),
        )
        return cur_count


def cleanup_pending(
    max_age_days: int = PENDING_MAX_AGE_DAYS,
    max_items: int = PENDING_MAX_ITEMS,
) -> dict:
    with _tx() as conn:
        stats = _cleanup_pending_sql(
            conn, now=time.time(), max_age_days=max_age_days, max_items=max_items
        )
        return stats


def get_pending_stats(max_age_days: int = PENDING_MAX_AGE_DAYS) -> dict:
    conn = _get_conn()
    now = time.time()
    cutoff = now - max(1, int(max_age_days)) * 86400
    total = conn.execute("SELECT COUNT(*) FROM pending").fetchone()[0]
    old_count = conn.execute(
        "SELECT COUNT(*) FROM pending WHERE pending_added_at > 0 AND pending_added_at < ?",
        (cutoff,),
    ).fetchone()[0]
    return {"pending_total": total, "pending_old": old_count}


def get_semantic_index_since(
    cutoff_ts: float, limit: int = LLM_GATE_MAX_HISTORY_ITEMS
) -> list[dict]:
    max_items = max(1, int(limit or 1))
    conn = _get_conn()
    rows = conn.execute(
        "SELECT ts, link_key, source, text, embedding "
        "FROM semantic_index WHERE ts>=? ORDER BY ts ASC",
        (cutoff_ts,),
    ).fetchall()
    out = []
    for ts_val, lk, src, txt, emb_json in rows:
        lk_s = (lk or "").strip()
        if not lk_s:
            continue
        try:
            emb = json.loads(emb_json) if emb_json else []
        except Exception:
            emb = []
        if not isinstance(emb, list) or not emb:
            continue
        out.append({
            "ts": ts_val,
            "link_key": lk_s,
            "source": (src or "").strip(),
            "text": (txt or "").strip(),
            "embedding": [float(x) for x in emb],
        })
    return out[-max_items:]


def upsert_semantic_index_entry(
    link_key: str,
    text: str,
    embedding: list[float],
    source: str = "",
    ts: Optional[float] = None,
) -> None:
    lk = (link_key or "").strip()
    if not lk:
        return
    emb = _normalize_embedding(embedding)
    if not emb:
        return
    stamp = float(ts or time.time())
    with _tx() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO semantic_index(ts,link_key,source,text,embedding) "
            "VALUES(?,?,?,?,?)",
            (stamp, lk, (source or "").strip(), (text or "").strip()[:600], json.dumps(emb)),
        )


# ── published posts ──────────────────────────────────────────────────────


def save_published_post(
    chat_id: int,
    one_liner: str,
    link: str,
    published_at: float,
    message_id: Optional[int] = None,
    chat_username: str = "",
    post_url: str = "",
) -> None:
    """Сохранить пост при публикации ботом (дублирование channel_post, чтобы не потерять свой пост)."""
    save_channel_post(
        chat_id=chat_id,
        one_liner=one_liner,
        link=link,
        published_at=published_at,
        message_id=message_id,
        chat_username=chat_username,
        post_url=post_url,
    )


_CHANNEL_LINK_PLACEHOLDER_HOSTS = {"telegra.ph", "t.me", "telegram.me"}


def _is_channel_placeholder_link(url: str) -> bool:
    raw = (url or "").strip()
    if not raw:
        return True
    try:
        host = (urlsplit(raw).netloc or "").strip().lower()
    except Exception:
        host = ""
    host = host.split(":", 1)[0]
    if host.startswith("www."):
        host = host[4:]
    return host in _CHANNEL_LINK_PLACEHOLDER_HOSTS


def _best_saved_channel_link(existing_link: str, incoming_link: str) -> str:
    existing_s = (existing_link or "").strip()
    incoming_s = (incoming_link or "").strip()
    if not existing_s:
        return incoming_s
    if not incoming_s:
        return existing_s
    existing_placeholder = _is_channel_placeholder_link(existing_s)
    incoming_placeholder = _is_channel_placeholder_link(incoming_s)
    if existing_placeholder and not incoming_placeholder:
        return incoming_s
    if not existing_placeholder and incoming_placeholder:
        return existing_s
    return incoming_s


def _repair_channel_post_link_from_audit(
    conn: sqlite3.Connection,
    link: str,
    published_at: float,
    *,
    max_delta_seconds: float = 5.0,
) -> str:
    link_s = (link or "").strip()
    if not _is_channel_placeholder_link(link_s):
        return link_s
    ts = float(published_at or 0.0)
    if ts <= 0:
        return link_s
    rows = conn.execute(
        "SELECT link FROM event_audit_log "
        "WHERE event='published_ok' AND ts BETWEEN ? AND ? AND link IS NOT NULL AND link != '' "
        "ORDER BY ABS(ts - ?) ASC LIMIT 5",
        (ts - max_delta_seconds, ts + max_delta_seconds, ts),
    ).fetchall()
    candidates = []
    for row in rows:
        candidate = (row[0] or "").strip()
        if candidate and not _is_channel_placeholder_link(candidate):
            candidates.append(candidate)
    if len(set(candidates)) != 1:
        return link_s
    return candidates[0]


def save_channel_post(
    chat_id: int,
    one_liner: str,
    link: str,
    published_at: float,
    message_id: Optional[int] = None,
    chat_username: str = "",
    post_url: str = "",
) -> None:
    """Сохранить пост из канала (channel_post или при публикации ботом). Дедуп: не дублировать тот же link+chat_id в течение 2 мин."""
    one_liner_s = (one_liner or "").strip()
    username_s = (chat_username or "").strip().lstrip("@")
    post_url_s = (post_url or "").strip()
    msg_id = int(message_id) if message_id is not None else None

    with _tx() as conn:
        cutoff = time.time() - PUBLISHED_POSTS_MAX_AGE_DAYS * 86400
        conn.execute("DELETE FROM published_posts WHERE published_at > 0 AND published_at < ?", (cutoff,))
        link_s = _best_saved_channel_link(
            "",
            _repair_channel_post_link_from_audit(conn, (link or "").strip(), float(published_at or 0.0)),
        )

        if msg_id is not None:
            row = conn.execute(
                "SELECT id, one_liner, link, published_at, chat_username, post_url "
                "FROM published_posts WHERE chat_id=? AND message_id=? LIMIT 1",
                (chat_id, msg_id),
            ).fetchone()
            if row:
                row_id, db_liner, db_link, db_published_at, db_user, db_url = row
                sets: list[str] = []
                params: list = []
                preferred_link = _best_saved_channel_link((db_link or "").strip(), link_s)
                if one_liner_s and one_liner_s != (db_liner or "").strip():
                    sets.append("one_liner=?")
                    params.append(one_liner_s)
                if preferred_link and preferred_link != (db_link or "").strip():
                    sets.append("link=?")
                    params.append(preferred_link)
                    sets.append("link_norm=?")
                    params.append(_normalize_link_for_dedupe(preferred_link))
                if published_at > 0 and not float(db_published_at or 0.0):
                    sets.append("published_at=?")
                    params.append(float(published_at))
                if username_s and username_s != (db_user or "").strip():
                    sets.append("chat_username=?")
                    params.append(username_s)
                if post_url_s and post_url_s != (db_url or "").strip():
                    sets.append("post_url=?")
                    params.append(post_url_s)
                if sets:
                    params.append(row_id)
                    conn.execute(
                        f"UPDATE published_posts SET {','.join(sets)} WHERE id=?",
                        params,
                    )
                return

        row = conn.execute(
            "SELECT id, one_liner, message_id, chat_username, post_url "
            "FROM published_posts "
            "WHERE chat_id=? AND link=? AND ABS(published_at - ?) < 120 LIMIT 1",
            (chat_id, link_s, published_at),
        ).fetchone()

        if row:
            row_id, db_liner, db_mid, db_user, db_url = row
            sets: list[str] = []
            params: list = []
            if one_liner_s and not (db_liner or "").strip():
                sets.append("one_liner=?")
                params.append(one_liner_s)
            if msg_id is not None and db_mid is None:
                sets.append("message_id=?")
                params.append(msg_id)
            if username_s and not (db_user or "").strip():
                sets.append("chat_username=?")
                params.append(username_s)
            if post_url_s and not (db_url or "").strip():
                sets.append("post_url=?")
                params.append(post_url_s)
            if sets:
                params.append(row_id)
                conn.execute(
                    f"UPDATE published_posts SET {','.join(sets)} WHERE id=?", params
                )
            return

        link_norm = _normalize_link_for_dedupe(link_s)
        conn.execute(
            "INSERT INTO published_posts(chat_id,one_liner,link,link_norm,published_at,message_id,chat_username,post_url) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (chat_id, one_liner_s, link_s, link_norm, published_at, msg_id, username_s, post_url_s),
        )


def get_published_posts_since(cutoff_ts: float) -> List[dict]:
    """Посты, опубликованные после cutoff_ts (для дайджеста за период)."""
    conn = _get_conn()
    rows = conn.execute(
        "SELECT chat_id, one_liner, link, published_at, message_id, chat_username, post_url "
        "FROM published_posts WHERE published_at>=? ORDER BY published_at",
        (cutoff_ts,),
    ).fetchall()
    return [
        {
            "chat_id": r[0],
            "one_liner": r[1] or "",
            "link": r[2] or "",
            "published_at": r[3] or 0,
            "message_id": r[4],
            "chat_username": r[5] or "",
            "post_url": r[6] or "",
        }
        for r in rows
    ]


def get_channel_sync_cursor(chat_id: int) -> int:
    conn = _get_conn()
    row = conn.execute(
        "SELECT last_message_id FROM channel_sync_state WHERE chat_id=?",
        (int(chat_id),),
    ).fetchone()
    if not row or row[0] is None:
        return 0
    try:
        return int(row[0] or 0)
    except Exception:
        return 0


def set_channel_sync_cursor(
    chat_id: int,
    last_message_id: int,
    synced_at: Optional[float] = None,
) -> None:
    stamp = float(synced_at or time.time())
    with _tx() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO channel_sync_state(chat_id,last_message_id,synced_at) "
            "VALUES(?,?,?)",
            (int(chat_id), int(last_message_id or 0), stamp),
        )


# ── Legacy compat stubs (used by tests that relied on JSON internals) ─────

def _default_storage() -> dict:
    """Return an empty storage-like dict for backward compatibility."""
    return {
        "seen": {},
        "seen_at": {},
        "pending": {},
        "callback_to_key": {},
    }


def _load_published() -> list:
    """Backward-compat: return published posts from the legacy JSON file, or []."""
    if not PUBLISHED_POSTS_PATH.exists():
        return []
    try:
        data = json.loads(PUBLISHED_POSTS_PATH.read_text(encoding="utf-8"))
        return data.get("posts", []) if isinstance(data, dict) else data
    except Exception:
        return []


def _atomic_write_json(path, payload) -> None:
    """Backward-compat: write JSON to a file atomically."""
    import tempfile
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="w", dir=str(p.parent), suffix=".tmp", delete=False, encoding="utf-8"
    ) as tmp:
        json.dump(payload, tmp, ensure_ascii=False, indent=2)
        tmp_name = tmp.name
    Path(tmp_name).replace(p)


def _save(state: dict) -> None:
    """Backward-compat: flush a state dict into SQLite tables.

    Used by tests that build an in-memory state dict and then persist it.
    Only handles the keys that legacy tests actually set:
    seen, seen_at, pending, callback_to_key.
    """
    now = time.time()
    seen_at = state.get("seen_at", {})
    with _tx() as conn:
        all_seen_keys = set(state.get("seen", {}).keys()) | set(seen_at.keys())
        for key in all_seen_keys:
            ts = seen_at.get(key, now)
            conn.execute(
                "INSERT OR REPLACE INTO seen(dedupe_key, ts) VALUES(?, ?)",
                (key, ts),
            )
        if "pending" in state:
            for cb_key, payload in state["pending"].items():
                dk = payload.get("dedupe_key", "")
                added_at = payload.get("pending_added_at", 0)
                if not added_at:
                    added_at = seen_at.get(dk, now)
                conn.execute(
                    "INSERT OR REPLACE INTO pending(callback_key, payload, dedupe_key, pending_added_at) "
                    "VALUES(?, ?, ?, ?)",
                    (cb_key, json.dumps(payload, ensure_ascii=False), dk, added_at),
                )
