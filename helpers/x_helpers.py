# -*- coding: utf-8 -*-
"""X/Twitter helper functions extracted from bot_helpers."""

import hashlib
import logging
import re
import time
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Optional
from urllib.parse import urlsplit, urlunsplit
from zoneinfo import ZoneInfo

from config import (
    DIGEST_IMAGE_EN,
    is_public_footer_line,
    READY_CHAT_ID,
    X_IDENTITY_BOOTSTRAP_ENABLED,
    X_ACCESS_TOKEN,
    X_API_BASE_URL,
    X_AUTOPUBLISH_DRY_RUN,
    X_AUTOPUBLISH_DIGEST_THREAD_DAYS,
    X_AUTOPUBLISH_DIGEST_THREAD_ENABLED,
    X_AUTOPUBLISH_DIGEST_THREAD_MAX_ITEMS,
    X_AUTOPUBLISH_ENABLED,
    X_AUTOPUBLISH_HF_THREAD_ENABLED,
    X_AUTOPUBLISH_HF_THREAD_MAX_ITEMS,
    X_AUTOPUBLISH_MAX_DIGEST_PER_DAY,
    X_AUTOPUBLISH_MAX_HF_PER_DAY,
    X_AUTOPUBLISH_MAX_REGULAR_PER_DAY,
    X_AUTOPUBLISH_SOURCE_CHAT_ID,
    X_AUTOPUBLISH_SOURCE_CHAT_IDS,
    X_CLIENT_ID,
    X_CLIENT_SECRET,
    X_HASHTAG_AB_ENABLED,
    X_HASHTAG_AB_RATIO,
    X_HASHTAG_RULES,
    X_MENTION_ENABLED,
    X_MENTION_MIN_ALIAS_CHARS,
    X_OAUTH1_ACCESS_TOKEN,
    X_OAUTH1_ACCESS_TOKEN_SECRET,
    X_OAUTH1_CONSUMER_KEY,
    X_OAUTH1_CONSUMER_SECRET,
    X_OAUTH2_TOKEN_URL,
    X_REFRESH_TOKEN,
    X_REQUEST_TIMEOUT_SECONDS,
    get_x_sources,
    normalize_x_username,
)
from bot_state import (
    _SOCIAL_PREFIX_RE,
    _X_DIGEST_RE,
    _X_HF_PAPERS_RE,
    _X_HF_PAPERS_PERIOD_RE,
    _X_HF_WATCH_CATEGORY_RE,
    _X_SOURCE_WORD_RE,
    _X_TWEET_TOO_LONG_RE,
    _X_REPLY_RESTRICTED_RE,
    _X_AUTOPUBLISH_FROM_TS,
    _X_AUTOPUBLISH_TS_SKEW_SECONDS,
    _X_AUTOPUBLISH_DAILY_LIMIT_PREFIX,
    _X_AUTOPUBLISH_PREFIX_REGULAR,
    _X_AUTOPUBLISH_PREFIX_DIGEST,
    _X_AUTOPUBLISH_PREFIX_HF,
    _X_PUBLISHER,
)
from utils import (
    _esc,
    _entity_kind,
    _extract_first_http_url,
    _host_from_link,
    _is_tg_link,
    _line_index_by_utf16_offset,
    _pub_date_to_ts,
    _run_blocking,
    _source_label_from_url,
    _utf16_len,
    _utf16_slice,
)
from x_api import XApiError, XPublisher
from storage import (
    claim_runtime_daily_slot,
    get_published_posts_since,
    get_x_identity_by_username,
    get_x_post_event_by_dedupe_key,
    is_seen,
    list_x_identities,
    mark_seen,
    record_x_post_event,
    release_runtime_daily_slot,
    seed_x_identities_from_sources,
    upsert_x_identity,
)
from llm import build_digest_x_thread_tweets

logger = logging.getLogger("rss-mod-bot")
_X_STATUS_URL_RE = re.compile(r"^/([A-Za-z0-9_]+)/status/\d+(?:/|$)", flags=re.I)
_X_IDENTITY_SANITIZE_RE = re.compile(r"[^a-z0-9]+")
_X_IDENTITY_BOOTSTRAPPED_AT = 0.0


# ---------------------------------------------------------------------------
# Local helper (uses _SOCIAL_PREFIX_RE from bot_state)
# ---------------------------------------------------------------------------

def _strip_social_prefix(text: str) -> str:
    out = (text or "").strip()
    prev = None
    while out and out != prev:
        prev = out
        out = _SOCIAL_PREFIX_RE.sub("", out).strip()
    return out


# ---------------------------------------------------------------------------
# X / Twitter helpers
# ---------------------------------------------------------------------------


def _extract_source_link_from_message(text: str, entities: list) -> str:
    labeled = []
    generic = []
    for e in entities or []:
        etype = _entity_kind(e)
        eurl = (getattr(e, "url", None) or "").strip()
        span = _utf16_slice(text, getattr(e, "offset", 0), getattr(e, "length", 0)).strip()
        if etype == "text_link" and eurl:
            if _X_SOURCE_WORD_RE.match(span):
                labeled.append(eurl)
            else:
                generic.append(eurl)
            continue
        if etype == "url" and span.startswith("http"):
            generic.append(span.strip("()[]<>,;"))
    if not labeled and not generic:
        generic.extend(re.findall(r"https?://[^\s)>\]]+", text or "", flags=re.I))

    def _pick(items: list) -> str:
        for u in items:
            if u and not _is_tg_link(u):
                return u
        for u in items:
            if u:
                return u
        return ""

    return _pick(labeled) or _pick(generic)


def _cleanup_news_text_for_x(text: str) -> str:
    lines = []
    for ln in (text or "").splitlines():
        s = ln.strip()
        if not s:
            continue
        if is_public_footer_line(s):
            continue
        lines.append(s)
    out = " ".join(lines).strip()
    out = _strip_social_prefix(out)
    out = re.sub(r"\s*[—-]\s*(link|ссылка)\s*$", "", out, flags=re.I).strip()
    out = re.sub(r"\s{2,}", " ", out).strip()
    return out


def _ensure_x_lead_emoji(text: str) -> str:
    out = (text or "").strip()
    if not out:
        return ""
    if out.startswith("🦞"):
        return out
    first = out[0]
    # Preserve existing emoji/symbol prefixes; add lobster when text starts plainly.
    if unicodedata.category(first) in {"So", "Sk"}:
        return out
    return f"🦞 {out}"


def _normalize_x_hashtag(tag: str) -> str:
    raw = (tag or "").strip().replace(" ", "")
    if not raw:
        return ""
    if not raw.startswith("#"):
        raw = f"#{raw.lstrip('#')}"
    return raw if len(raw) > 1 else ""


def _normalize_x_mention(raw: str) -> str:
    username = normalize_x_username(raw)
    return f"@{username}" if username else ""


def _normalize_identity_match_text(raw: str) -> str:
    text = _X_IDENTITY_SANITIZE_RE.sub(" ", (raw or "").lower())
    norm = " ".join(text.split())
    return f" {norm} " if norm else " "


def _extract_x_status_username_from_url(url: str) -> str:
    raw = (url or "").strip()
    if not raw:
        return ""
    try:
        parsed = urlsplit(raw)
    except Exception:
        return ""
    host = (parsed.netloc or "").strip().lower()
    if host.startswith("www."):
        host = host[4:]
    if host not in {"x.com", "twitter.com", "mobile.twitter.com"}:
        return ""
    match = _X_STATUS_URL_RE.match((parsed.path or "").strip())
    if not match:
        return ""
    return normalize_x_username(match.group(1) or "")


def _ensure_x_identities_seeded() -> int:
    global _X_IDENTITY_BOOTSTRAPPED_AT
    if not X_IDENTITY_BOOTSTRAP_ENABLED:
        return 0
    if _X_IDENTITY_BOOTSTRAPPED_AT > 0:
        return 0
    sources = get_x_sources()
    if not sources:
        _X_IDENTITY_BOOTSTRAPPED_AT = time.time()
        return 0
    count = seed_x_identities_from_sources(sources, ts=time.time())
    _X_IDENTITY_BOOTSTRAPPED_AT = time.time()
    return count


def _resolve_x_mention_candidate(news_text: str, source_url: str, fallback_url: str = "") -> tuple[str, str]:
    if not X_MENTION_ENABLED:
        return "", ""

    _ensure_x_identities_seeded()

    for candidate_url in ((source_url or "").strip(), (fallback_url or "").strip()):
        username = _extract_x_status_username_from_url(candidate_url)
        if not username:
            continue
        row = get_x_identity_by_username(username)
        if row is None:
            row = upsert_x_identity(
                entity_key=username.lower(),
                kind="account",
                display_name=username,
                aliases=[username],
                x_username=username,
                verified=True,
                confidence=1.0,
                source="x_status_url",
                last_seen_at=time.time(),
                last_verified_at=time.time(),
            )
        identity_key = ""
        if isinstance(row, dict):
            identity_key = str(row.get("entity_key") or "").strip()
        return _normalize_x_mention(username), identity_key or username.lower()

    text_norm = _normalize_identity_match_text(news_text)
    min_len = max(4, int(X_MENTION_MIN_ALIAS_CHARS or 5))
    matched: dict[str, tuple[int, dict]] = {}
    for row in list_x_identities(verified_only=True):
        username = normalize_x_username(row.get("x_username") or "")
        if not username:
            continue
        aliases = list(row.get("aliases") or [])
        aliases.extend([row.get("display_name") or "", username])
        best_score = 0
        for alias in aliases:
            alias_norm = " ".join(_normalize_identity_match_text(alias).split())
            compact = alias_norm.replace(" ", "")
            if len(compact) < min_len:
                continue
            if f" {alias_norm} " in text_norm:
                best_score = max(best_score, len(compact))
        if best_score <= 0:
            continue
        key = str(row.get("entity_key") or username.lower()).strip()
        prev = matched.get(key)
        if prev is None or best_score > prev[0]:
            matched[key] = (best_score, row)

    if len(matched) != 1:
        return "", ""
    _score, row = next(iter(matched.values()))
    username = normalize_x_username(row.get("x_username") or "")
    if not username:
        return "", ""
    return _normalize_x_mention(username), str(row.get("entity_key") or username.lower()).strip()


def _select_x_hashtag(news_text: str, source_url: str, fallback_url: str = "") -> str:
    if not X_HASHTAG_RULES:
        return ""
    parsed_src = urlsplit((source_url or "").strip())
    parsed_fb = urlsplit((fallback_url or "").strip())
    haystack = " ".join(
        [
            news_text or "",
            source_url or "",
            fallback_url or "",
            parsed_src.netloc or "",
            parsed_src.path or "",
            parsed_fb.netloc or "",
            parsed_fb.path or "",
        ]
    ).lower()
    for keys, hashtag in X_HASHTAG_RULES:
        for key in keys:
            needle = (key or "").strip().lower()
            if needle and needle in haystack:
                return _normalize_x_hashtag(hashtag)
    return ""


def _is_x_hashtag_bucket(chat_id: int, message_id: int) -> bool:
    if not X_HASHTAG_AB_ENABLED:
        return False
    ratio = max(0.0, min(1.0, float(X_HASHTAG_AB_RATIO or 0.0)))
    if ratio <= 0.0:
        return False
    if ratio >= 1.0:
        return True
    seed = f"{int(chat_id)}:{int(message_id)}".encode("utf-8")
    bucket = int(hashlib.sha256(seed).hexdigest()[:8], 16) / 0xFFFFFFFF
    return bucket < ratio


def _is_x_tweet_too_long_error(err_text: str) -> bool:
    return bool(_X_TWEET_TOO_LONG_RE.search((err_text or "").strip()))


def _is_x_reply_restricted_error(err_text: str) -> bool:
    return bool(_X_REPLY_RESTRICTED_RE.search((err_text or "").strip()))


def _is_digest_text_for_x(text: str) -> bool:
    return bool(_X_DIGEST_RE.search((text or "").strip()))


def _is_hf_papers_text_for_x(text: str) -> bool:
    return bool(_X_HF_PAPERS_RE.search((text or "").strip()))


def _compact_source_url_for_x_thread(url: str) -> str:
    raw = (url or "").strip()
    if not raw:
        return ""
    try:
        p = urlsplit(raw)
        if p.scheme in {"http", "https"} and p.netloc:
            out = urlunsplit((p.scheme, p.netloc, p.path or "/", "", ""))
            if len(out) <= 118:
                return out
            base = f"{p.scheme}://{p.netloc}"
            room = max(8, 118 - len(base))
            path = (p.path or "/")[:room].rstrip("/")
            return f"{base}{path}..."
    except Exception:
        pass
    return raw


def _truncate_x_thread_part(text: str, max_chars: int) -> str:
    raw = re.sub(r"\s+", " ", (text or "").strip())
    limit = max(1, int(max_chars or 1))
    if len(raw) <= limit:
        return raw
    hard = max(1, limit - 3)
    cut = raw[:hard].rstrip(" ,;:-")
    if " " in cut:
        cut = cut.rsplit(" ", 1)[0].rstrip(" ,;:-")
    if not cut:
        cut = raw[:hard].rstrip(" ,;:-")
    return (cut + "...")[:limit]


def _extract_hf_thread_rows_from_message(text: str, entities: list, max_items: int) -> list[dict]:
    lines = (text or "").splitlines()
    if not lines:
        return []

    normalized_max = max(1, min(20, int(max_items or 8)))
    category_by_line: dict[int, str] = {}
    current_category = ""
    for idx, raw_line in enumerate(lines):
        line = (raw_line or "").strip()
        if not line:
            continue
        m = _X_HF_WATCH_CATEGORY_RE.match(line)
        if m:
            matched = (m.group(1) or "").strip().lower()
            if matched == "production oss":
                current_category = "Production OSS"
            else:
                current_category = matched.title()
            continue
        category_by_line[idx] = current_category

    links_by_line: dict[int, str] = {}
    sorted_entities = sorted(
        list(entities or []),
        key=lambda e: int(getattr(e, "offset", 0) or 0),
    )
    for ent in sorted_entities:
        etype = str(getattr(ent, "type", "") or "").lower()
        offset = int(getattr(ent, "offset", 0) or 0)
        length = int(getattr(ent, "length", 0) or 0)
        url = ""
        if etype == "text_link":
            url = (getattr(ent, "url", None) or "").strip()
        elif etype == "url":
            span = _utf16_slice(text, offset, length).strip("()[]<>,;")
            if span.startswith("http"):
                url = span
        if not url or _is_tg_link(url):
            continue
        line_idx = _line_index_by_utf16_offset(text, offset)
        if line_idx is None or line_idx in links_by_line:
            continue
        links_by_line[line_idx] = url

    rows = []
    seen = set()
    for line_idx in sorted(links_by_line.keys()):
        raw_line = (lines[line_idx] or "").strip()
        if not raw_line:
            continue
        one = re.sub(r"^[•▪●◦\-\*\d\.\)\s]+", "", raw_line)
        one = re.sub(r"\s*[—-]\s*(?:link|ссылка)\s*$", "", one, flags=re.I).strip(" -")
        if not one:
            continue
        lower = one.lower()
        if lower.startswith("↳") or lower.startswith("practical effect:") or lower.startswith("практический эффект:"):
            continue
        if _is_hf_papers_text_for_x(one):
            continue
        source = _compact_source_url_for_x_thread(links_by_line[line_idx])
        if not source:
            continue
        row_key = (one.casefold(), source)
        if row_key in seen:
            continue
        seen.add(row_key)
        rows.append(
            {
                "one": one,
                "source": source,
                "category": (category_by_line.get(line_idx) or "").strip(),
            }
        )
        if len(rows) >= normalized_max:
            break
    return rows


def _build_hf_papers_thread_tweets_for_x(news_text: str, entities: list, post_url: str, max_items: int) -> list[str]:
    if not _is_hf_papers_text_for_x(news_text):
        return []
    rows = _extract_hf_thread_rows_from_message(news_text, entities, max_items=max_items)
    if not rows:
        return []

    period_match = _X_HF_PAPERS_PERIOD_RE.search((news_text or "").strip())
    if period_match:
        period = (period_match.group(1) or "").strip()
        root = f"🔬 HF Papers to Watch ({period}): practical papers for product and engineering teams."
    else:
        root = "🔬 Latest HF Papers: practical paper signals from HuggingFace for product and engineering teams."
    details_url = _compact_source_url_for_x_thread(post_url)
    if details_url:
        root = f"{root}\n\nMore details: {details_url}"
    tweets = [_truncate_x_thread_part(root, 280)]

    total = len(rows)
    for idx, row in enumerate(rows, start=1):
        cat = (row.get("category") or "").strip() or "HF Papers"
        prefix = f"{idx}/{total} {cat}: "
        source_line = f"Source: {row['source']}"
        budget = 280 - len(prefix) - 1 - len(source_line)
        if budget < 32:
            prefix = f"{idx}/{total} "
            budget = 280 - len(prefix) - 1 - len(source_line)
        one = _truncate_x_thread_part((row.get("one") or "").strip(), max(16, budget))
        tweet = f"{prefix}{one}\n{source_line}"
        if len(tweet) > 280:
            shrink = len(tweet) - 280
            one = _truncate_x_thread_part(one, max(12, len(one) - shrink))
            tweet = f"{prefix}{one}\n{source_line}"
        tweets.append(tweet.strip())
    return tweets


def _x_day_id_msk() -> int:
    return int(datetime.now(ZoneInfo("Europe/Moscow")).strftime("%Y%m%d"))


def _x_autopublish_source_chat_ids() -> set[str]:
    out = set()
    primary = (X_AUTOPUBLISH_SOURCE_CHAT_ID or "").strip()
    if primary:
        out.add(primary)
    for token in (X_AUTOPUBLISH_SOURCE_CHAT_IDS or set()):
        chat_id = str(token or "").strip()
        if chat_id:
            out.add(chat_id)
    return out


def _get_x_publisher() -> Optional[XPublisher]:
    global _X_PUBLISHER
    if not X_AUTOPUBLISH_ENABLED:
        return None
    if _X_PUBLISHER is None:
        _X_PUBLISHER = XPublisher(
            api_base_url=X_API_BASE_URL,
            token_url=X_OAUTH2_TOKEN_URL,
            client_id=X_CLIENT_ID,
            client_secret=X_CLIENT_SECRET,
            access_token=X_ACCESS_TOKEN,
            refresh_token=X_REFRESH_TOKEN,
            oauth1_consumer_key=X_OAUTH1_CONSUMER_KEY,
            oauth1_consumer_secret=X_OAUTH1_CONSUMER_SECRET,
            oauth1_access_token=X_OAUTH1_ACCESS_TOKEN,
            oauth1_access_token_secret=X_OAUTH1_ACCESS_TOKEN_SECRET,
            timeout_seconds=X_REQUEST_TIMEOUT_SECONDS,
        )
    if not (
        _X_PUBLISHER.access_token
        or (_X_PUBLISHER.client_id and _X_PUBLISHER.refresh_token)
        or _X_PUBLISHER.has_oauth1_user_context()
    ):
        return None
    return _X_PUBLISHER


def _build_x_post_text(
    news_text: str,
    source_url: str,
    fallback_url: str = "",
    mention: str = "",
    hashtag: str = "",
) -> str:
    body = _ensure_x_lead_emoji(_cleanup_news_text_for_x(news_text))
    source = (source_url or "").strip() or (fallback_url or "").strip()
    handle = _normalize_x_mention(mention)
    tag = _normalize_x_hashtag(hashtag)
    if not body and not source:
        return ""
    parts = []
    if body:
        parts.append(body)
    if source:
        parts.append(source)
    if handle:
        parts.append(handle)
    if tag:
        parts.append(tag)
    return "\n\n".join(parts).strip()


def _resolve_local_media_path(path_ref: str) -> str:
    raw = (path_ref or "").strip()
    if not raw:
        return ""
    if re.match(r"^https?://", raw, flags=re.I):
        return ""
    p = Path(raw)
    if not p.is_absolute():
        p = (Path(__file__).resolve().parent / raw).resolve()
    if p.is_file():
        return str(p)
    return ""


def _digest_image_path_for_x() -> str:
    return _resolve_local_media_path(DIGEST_IMAGE_EN)


async def _build_digest_thread_tweets_for_x(message_ts: Optional[float], digest_post_url: str) -> list[str]:
    days = max(1, int(X_AUTOPUBLISH_DIGEST_THREAD_DAYS or 7))
    ts = float(message_ts or time.time())
    cutoff = ts - days * 86400
    posts = await _run_blocking(get_published_posts_since, cutoff)
    posts = sorted(posts, key=lambda p: p.get("published_at") or 0)
    from bot_helpers import _split_posts_by_channel
    posts_en, _posts_ru = _split_posts_by_channel(posts)
    return await _run_blocking(
        build_digest_x_thread_tweets,
        posts_en,
        days,
        (digest_post_url or "").strip(),
        int(X_AUTOPUBLISH_DIGEST_THREAD_MAX_ITEMS or 12),
    )


# ---------------------------------------------------------------------------
# Main X autopost logic
# ---------------------------------------------------------------------------


async def _maybe_autopost_to_x(
    chat_id: int,
    message_id: Optional[int],
    news_text: str,
    source_url: str,
    post_url: str,
    message_ts: Optional[float] = None,
    message_entities: Optional[list] = None,
) -> None:
    if not X_AUTOPUBLISH_ENABLED:
        return
    source_ids = _x_autopublish_source_chat_ids()
    if not source_ids:
        return
    if str(chat_id) not in source_ids:
        return
    if not message_id:
        return
    try:
        ts = float(message_ts or 0.0)
    except Exception:
        ts = 0.0
    if ts > 0 and ts < (_X_AUTOPUBLISH_FROM_TS - _X_AUTOPUBLISH_TS_SKEW_SECONDS):
        logger.info(
            "x autopost skip historical update message_id=%s msg_ts=%.3f from_ts=%.3f",
            message_id,
            ts,
            _X_AUTOPUBLISH_FROM_TS,
        )
        return
    is_digest_post = _is_digest_text_for_x(news_text)
    is_hf_papers_post = _is_hf_papers_text_for_x(news_text)
    if is_digest_post and (not X_AUTOPUBLISH_DIGEST_THREAD_ENABLED or X_AUTOPUBLISH_MAX_DIGEST_PER_DAY <= 0):
        logger.info("x autopost skip digest message_id=%s (enabled=%s limit=%s)", message_id, X_AUTOPUBLISH_DIGEST_THREAD_ENABLED, X_AUTOPUBLISH_MAX_DIGEST_PER_DAY)
        return
    if is_hf_papers_post and (not X_AUTOPUBLISH_HF_THREAD_ENABLED or X_AUTOPUBLISH_MAX_HF_PER_DAY <= 0):
        logger.info("x autopost skip hf-papers message_id=%s (enabled=%s limit=%s)", message_id, X_AUTOPUBLISH_HF_THREAD_ENABLED, X_AUTOPUBLISH_MAX_HF_PER_DAY)
        return
    if (is_digest_post or is_hf_papers_post) and (not READY_CHAT_ID or str(chat_id) != str(READY_CHAT_ID)):
        logger.info("x autopost skip non-en thread chat_id=%s message_id=%s", chat_id, message_id)
        return
    dedupe_key = f"xpost:{chat_id}:{int(message_id)}"
    if await _run_blocking(is_seen, dedupe_key):
        return
    existing_x_post = await _run_blocking(get_x_post_event_by_dedupe_key, dedupe_key)
    if isinstance(existing_x_post, dict):
        existing_post_id = str(existing_x_post.get("tweet_id") or "").strip() or "-"
        logger.info(
            "x autopost skip already logged message_id=%s post_id=%s",
            message_id,
            existing_post_id,
        )
        await _run_blocking(mark_seen, dedupe_key)
        return

    ab_group = "A"
    hashtag = ""
    mention = ""
    identity_key = ""
    thread_tweets = []
    thread_kind = ""
    if is_digest_post:
        try:
            thread_tweets = await _build_digest_thread_tweets_for_x(ts, post_url)
        except Exception as e:
            logger.warning("x autopost digest-thread build failed message_id=%s: %s", message_id, e)
            return
        if len(thread_tweets) < 2:
            logger.info("x autopost digest-thread skipped: no usable thread items message_id=%s", message_id)
            return
        ab_group = "DIGEST_THREAD"
        thread_kind = "digest"
        text = thread_tweets[0]
    elif is_hf_papers_post:
        try:
            thread_tweets = _build_hf_papers_thread_tweets_for_x(
                news_text,
                list(message_entities or []),
                post_url,
                int(X_AUTOPUBLISH_HF_THREAD_MAX_ITEMS or 8),
            )
        except Exception as e:
            logger.warning("x autopost hf-papers-thread build failed message_id=%s: %s", message_id, e)
            return
        if len(thread_tweets) < 2:
            logger.info("x autopost hf-papers-thread skipped: no usable thread items message_id=%s", message_id)
            return
        ab_group = "HF_PAPERS_THREAD"
        thread_kind = "hf"
        text = thread_tweets[0]
    else:
        mention, identity_key = await _run_blocking(
            _resolve_x_mention_candidate,
            news_text,
            source_url,
            post_url,
        )
        if _is_x_hashtag_bucket(chat_id, int(message_id)):
            candidate = _select_x_hashtag(news_text, source_url, post_url)
            if candidate:
                ab_group = "B"
                hashtag = candidate
        text = _build_x_post_text(
            news_text,
            source_url,
            post_url,
            mention=mention,
            hashtag=hashtag,
        )
        if not text:
            return
    day_id = _x_day_id_msk()
    if thread_kind == "digest":
        slot_prefix = _X_AUTOPUBLISH_PREFIX_DIGEST
        slot_limit = X_AUTOPUBLISH_MAX_DIGEST_PER_DAY
    elif thread_kind == "hf":
        slot_prefix = _X_AUTOPUBLISH_PREFIX_HF
        slot_limit = X_AUTOPUBLISH_MAX_HF_PER_DAY
    else:
        slot_prefix = _X_AUTOPUBLISH_PREFIX_REGULAR
        slot_limit = X_AUTOPUBLISH_MAX_REGULAR_PER_DAY
    allowed, used = await _run_blocking(
        claim_runtime_daily_slot,
        slot_prefix,
        day_id,
        slot_limit,
    )
    if not allowed:
        logger.info(
            "x autopost %s limit reached (%s/%s), skip message_id=%s",
            thread_kind or "regular",
            used,
            slot_limit,
            message_id,
        )
        return
    if X_AUTOPUBLISH_DRY_RUN:
        if thread_tweets:
            logger.info(
                "x autopost dry-run %s-thread message_id=%s tweets=%s root=%s",
                thread_kind or "x",
                message_id,
                len(thread_tweets),
                text[:220],
            )
        else:
            logger.info(
                "x autopost dry-run message_id=%s ab=%s mention=%s hashtag=%s text=%s",
                message_id,
                ab_group,
                mention or "-",
                hashtag or "-",
                text[:220],
            )
        await _run_blocking(mark_seen, dedupe_key)
        await _run_blocking(release_runtime_daily_slot, slot_prefix, day_id)
        return
    publisher = _get_x_publisher()
    if publisher is None:
        await _run_blocking(release_runtime_daily_slot, slot_prefix, day_id)
        logger.warning("x autopost skipped: X credentials are not configured")
        return
    digest_media_id = ""
    if thread_kind == "digest":
        image_path = _digest_image_path_for_x()
        if image_path:
            try:
                digest_media_id = str(await _run_blocking(publisher.upload_media_file, image_path)).strip()
            except Exception as e:
                logger.warning("x autopost digest-thread image upload failed message_id=%s path=%s: %s", message_id, image_path, e)
    thread_fallback_standalone = False
    post_id = ""
    try:
        if thread_tweets:
            if digest_media_id:
                post_id = await _run_blocking(
                    publisher.create_post,
                    thread_tweets[0],
                    media_ids=[digest_media_id],
                )
            else:
                post_id = await _run_blocking(publisher.create_post, thread_tweets[0])
            reply_to = post_id
            for idx, reply_text in enumerate(thread_tweets[1:], start=1):
                try:
                    reply_to = await _run_blocking(
                        publisher.create_post,
                        reply_text,
                        reply_to_tweet_id=reply_to,
                    )
                except XApiError as e:
                    if _is_x_reply_restricted_error(str(e)):
                        logger.warning(
                            "x autopost thread reply restricted message_id=%s root=%s idx=%s: %s; fallback to standalone tail",
                            message_id,
                            post_id,
                            idx,
                            e,
                        )
                        thread_fallback_standalone = True
                        for tail_text in thread_tweets[idx:]:
                            await _run_blocking(publisher.create_post, tail_text)
                        break
                    raise
            logger.info(
                "x autopost %s-thread published message_id=%s root_post_id=%s tweets=%s fallback_standalone=%s",
                thread_kind or "x",
                message_id,
                post_id,
                len(thread_tweets),
                thread_fallback_standalone,
            )
        else:
            post_id = await _run_blocking(publisher.create_post, text)
    except XApiError as e:
        err_text = str(e)
        if (not thread_tweets) and _is_x_tweet_too_long_error(err_text) and (hashtag or mention):
            fallback_variants = []
            if hashtag:
                fallback_variants.append(
                    (
                        "B_RETRY_NO_TAG" if ab_group == "B" else "A_RETRY_NO_TAG",
                        mention,
                        "",
                        identity_key,
                    )
                )
            if mention:
                fallback_variants.append(("A_RETRY_NO_MENTION", "", "", ""))
            fallback_ok = False
            last_error: Exception = e
            for fallback_ab_group, fallback_mention, fallback_hashtag, fallback_identity_key in fallback_variants:
                try:
                    candidate_text = _build_x_post_text(
                        news_text,
                        source_url,
                        post_url,
                        mention=fallback_mention,
                        hashtag=fallback_hashtag,
                    )
                    post_id = await _run_blocking(publisher.create_post, candidate_text)
                    text = candidate_text
                    mention = fallback_mention
                    hashtag = fallback_hashtag
                    identity_key = fallback_identity_key
                    ab_group = fallback_ab_group
                    fallback_ok = True
                    logger.info(
                        "x autopost length fallback succeeded message_id=%s post_id=%s mention=%s hashtag=%s",
                        message_id,
                        post_id,
                        mention or "-",
                        hashtag or "-",
                    )
                    break
                except XApiError as e2:
                    last_error = e2
                    if _is_x_tweet_too_long_error(str(e2)):
                        continue
                    raise
                except Exception as e2:
                    last_error = e2
                    break
            if not fallback_ok:
                await _run_blocking(release_runtime_daily_slot, slot_prefix, day_id)
                logger.warning("x autopost failed message_id=%s: %s", message_id, last_error)
                return
        else:
            await _run_blocking(release_runtime_daily_slot, slot_prefix, day_id)
            logger.warning("x autopost failed message_id=%s: %s", message_id, e)
            return
    except Exception as e:
        await _run_blocking(release_runtime_daily_slot, slot_prefix, day_id)
        logger.warning("x autopost unexpected failure message_id=%s: %s", message_id, e)
        return

    try:
        await _run_blocking(
            record_x_post_event,
            post_id,
            dedupe_key=dedupe_key,
            ab_group=ab_group,
            hashtag=hashtag,
            mention=mention,
            identity_key=identity_key,
            chat_id=int(chat_id),
            message_id=int(message_id),
            source_url=(source_url or "").strip() or (post_url or "").strip(),
            text=text,
        )
        logger.info(
            "x autopost success message_id=%s post_id=%s ab=%s mention=%s hashtag=%s",
            message_id,
            post_id,
            ab_group,
            mention or "-",
            hashtag or "-",
        )
    except Exception as e:
        try:
            await _run_blocking(mark_seen, dedupe_key)
        except Exception as e2:
            logger.warning(
                "x autopost mark_seen fallback failed message_id=%s post_id=%s: %s",
                message_id,
                post_id,
                e2,
            )
        logger.warning(
            "x autopost published but bookkeeping failed message_id=%s post_id=%s: %s",
            message_id,
            post_id,
            e,
        )


async def _maybe_autopost_to_x_from_publish_result(item, result, source: str = "auto") -> None:
    """Fallback X mirror for publish paths when channel_post updates are unavailable."""
    if (source or "").strip() not in {"auto", "approve_auto"}:
        return
    refs = result.publish_refs if isinstance(getattr(result, "publish_refs", None), dict) else {}
    en_ref = refs.get("en") if isinstance(refs.get("en"), dict) else {}
    chat_id = int(en_ref.get("chat_id") or 0)
    message_id = int(en_ref.get("message_id") or 0)
    if not chat_id or not message_id:
        return
    source_url = ""
    if isinstance(item, dict):
        source_url = (item.get("link") or "").strip()
    else:
        source_url = (getattr(item, "link", None) or "").strip()
    news_text = ""
    if isinstance(item, dict):
        news_text = (result.one_liner or item.get("title") or "").strip()
    else:
        news_text = (result.one_liner or getattr(item, "title", None) or "").strip()
    from bot_helpers import _build_channel_post_url
    post_url = _build_channel_post_url(chat_id, message_id)
    try:
        await _maybe_autopost_to_x(
            chat_id=chat_id,
            message_id=message_id,
            news_text=news_text,
            source_url=source_url,
            post_url=post_url,
            message_ts=time.time(),
        )
    except Exception as e:
        logger.warning(
            "x autopost fallback from publish refs failed source=%s chat_id=%s message_id=%s: %s",
            source,
            chat_id,
            message_id,
            e,
        )


# ---------------------------------------------------------------------------
# X sources / metrics / parser helpers
# ---------------------------------------------------------------------------


def _default_x_sources() -> list:
    """Дефолтный список аккаунтов X для парсера."""
    return [
        {"username": "alexalbert__"},
        {"username": "DarioAmodei"},
        {"username": "sama"},
        {"username": "gdb"},
        {"username": "demishassabis"},
        {"username": "ilyasut"},
        {"username": "karpathy"},
        {"username": "fchollet"},
        {"username": "ylecun"},
        {"username": "AndrewYNg"},
        {"username": "mustafasuleyman"},
        {"username": "ClementDelangue"},
        {"username": "AravSrinivas"},
        {"username": "natolambert"},
        {"username": "jasonwei20"},
        {"username": "emollick"},
        {"username": "fidjissimo"},
        {"username": "steipete"},
        {"username": "timnitGebru"},
        {"username": "GaryMarcus"},
        {"username": "rohanpaul_ai"},
    ]


def _x_metric_int(payload: dict, key: str) -> int:
    try:
        return max(0, int(payload.get(key) or 0))
    except Exception:
        return 0


def _extract_x_metrics(tweet_payload: dict) -> dict:
    public_metrics = tweet_payload.get("public_metrics") if isinstance(tweet_payload, dict) else {}
    organic_metrics = tweet_payload.get("organic_metrics") if isinstance(tweet_payload, dict) else {}
    non_public_metrics = tweet_payload.get("non_public_metrics") if isinstance(tweet_payload, dict) else {}
    if not isinstance(public_metrics, dict):
        public_metrics = {}
    if not isinstance(organic_metrics, dict):
        organic_metrics = {}
    if not isinstance(non_public_metrics, dict):
        non_public_metrics = {}

    def _pick(key: str) -> int:
        return max(
            _x_metric_int(organic_metrics, key),
            _x_metric_int(non_public_metrics, key),
            _x_metric_int(public_metrics, key),
        )

    likes = _pick("like_count")
    replies = _pick("reply_count")
    reposts = _pick("retweet_count")
    quotes = _pick("quote_count")
    impressions = _pick("impression_count")
    engagement = likes + replies + reposts + quotes

    click_available = ("url_link_clicks" in organic_metrics) or ("url_link_clicks" in non_public_metrics)
    clicks = 0
    if click_available:
        clicks = max(
            _x_metric_int(organic_metrics, "url_link_clicks"),
            _x_metric_int(non_public_metrics, "url_link_clicks"),
        )

    return {
        "impressions": impressions,
        "engagement": engagement,
        "clicks": clicks,
        "click_available": click_available,
    }


def _parser_source_to_line(src: dict) -> str:
    if src.get("type") == "blog_google":
        return "blog_google"
    if src.get("type") == "openai_news":
        return "openai_news"
    if src.get("type") == "qwen_news":
        return "qwen_news"
    if src.get("type") == "claude_release_notes":
        return "claude_release_notes"
    if src.get("type") == "openai_codex_changelog":
        return "openai_codex_changelog"
    if src.get("type") == "time_ai_feed":
        return "time_ai_feed"
    if src.get("type") == "wsj_ai_feed":
        return "wsj_ai_feed"
    if src.get("type") == "cnbc_ai_feed":
        return "cnbc_ai_feed"
    if src.get("type") == "techcrunch_ai_feed":
        return "techcrunch_ai_feed"
    if src.get("type") == "ai_news_feed":
        return "ai_news_feed"
    if src.get("type") == "the_decoder_feed":
        return "the_decoder_feed"
    if src.get("type") == "hf_blog_feed":
        return "hf_blog_feed"
    if src.get("type") == "midjourney_updates_feed":
        return "midjourney_updates_feed"
    if src.get("type") == "windsurf_blog_feed":
        return "windsurf_blog_feed"
    if src.get("type") == "stability_news_feed":
        return "stability_news_feed"
    if src.get("type") == "sitemap":
        u = (src.get("url") or "").strip()
        pf = src.get("path_filter")
        return f"{u}||{pf}" if pf else u
    return ""
