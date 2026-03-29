# -*- coding: utf-8 -*-
"""Digest helper functions extracted from bot_helpers."""

import html
import logging
import re
import time
from pathlib import Path
from typing import Optional
from urllib.parse import urlsplit

from telegram.error import BadRequest
from telegram.ext import ContextTypes

from config import (
    DIGEST_BACKFILL_CHANNEL_EN,
    DIGEST_BACKFILL_CHANNEL_RU,
    DIGEST_BACKFILL_MAX_MESSAGES,
    DIGEST_BACKFILL_MAX_PAGES,
    DIGEST_IMAGE_EN,
    DIGEST_IMAGE_RU,
    READY_CHAT_ID,
    READY_CHAT_ID_RU,
    GITHUB_READY_CHAT_ID,
    GITHUB_READY_CHAT_ID_RU,
    GITHUB_AWESOME_READY_CHAT_ID,
    strip_public_footer_suffix,
)
from storage import get_event_audit_since, get_published_posts_since
from channel_backfill import fetch_public_channel_posts
from utils import (
    _esc,
    _pub_date_to_ts,
    _run_blocking,
    _split_message_by_lines,
    _visible_digest_len,
)

logger = logging.getLogger("rss-mod-bot")


# ---------------------------------------------------------------------------
# Lazy imports for functions that remain in bot_helpers
# ---------------------------------------------------------------------------

def _lazy_build_channel_post_url(chat_id, message_id, username=""):
    from bot_helpers import _build_channel_post_url
    return _build_channel_post_url(chat_id, message_id, username)


def _lazy_extract_channel_one_liner(raw_text):
    from bot_helpers import _extract_channel_one_liner
    return _extract_channel_one_liner(raw_text)


def _lazy_extract_source_link_from_message(text, entities):
    from bot_helpers import _extract_source_link_from_message
    return _extract_source_link_from_message(text, entities)


async def _lazy_get_telethon_user_client(require_ru_blog_mode=False):
    from bot_helpers import _get_telethon_user_client
    return await _get_telethon_user_client(require_ru_blog_mode=require_ru_blog_mode)


# ---------------------------------------------------------------------------
# _split_posts_by_channel
# ---------------------------------------------------------------------------

def _split_posts_by_channel(posts: list) -> tuple:
    """Разбить посты на EN (из READY_CHAT_ID) и RU (из READY_CHAT_ID_RU). Поддержка старого формата (one_liner_en/one_liner_ru)."""
    posts_en = []
    posts_ru = []
    seen_en_msg_ids: dict[int, int] = {}
    seen_ru_msg_ids: dict[int, int] = {}

    def _upsert(target: list, seen_map: dict, msg_id: int, item: dict) -> None:
        prev_idx = seen_map.get(msg_id)
        if prev_idx is None:
            seen_map[msg_id] = len(target)
            target.append(item)
            return
        target[prev_idx] = item

    for p in posts:
        if p.get("chat_id") is not None:
            try:
                message_id = int(p.get("message_id") or 0)
            except Exception:
                message_id = 0
            if message_id <= 0:
                continue
            one = (p.get("one_liner") or "").strip()
            if not one:
                continue
            link = (p.get("link") or "").strip()
            post_url = (p.get("post_url") or "").strip()
            stored_username = (p.get("chat_username") or "").strip().lstrip("@").lower()
            if not post_url:
                try:
                    post_url = _lazy_build_channel_post_url(
                        int(p.get("chat_id") or 0),
                        message_id,
                        (p.get("chat_username") or "").strip(),
                    )
                except Exception:
                    post_url = ""
            if not post_url:
                continue
            item = {
                "chat_id": int(p.get("chat_id") or 0),
                "message_id": message_id,
                "chat_username": stored_username,
                "one_liner": one,
                "link": link,
                "source_link": link,
                "post_url": post_url,
                "published_at": float(p.get("published_at") or 0.0),
            }
            if str(p["chat_id"]) == str(READY_CHAT_ID):
                expected = (DIGEST_BACKFILL_CHANNEL_EN or "").strip().lstrip("@").lower()
                if expected:
                    if stored_username and stored_username != expected:
                        continue
                    if (not stored_username) and (f"t.me/{expected}/" not in post_url.lower()):
                        continue
                _upsert(posts_en, seen_en_msg_ids, message_id, item)
            elif READY_CHAT_ID_RU and str(p["chat_id"]) == str(READY_CHAT_ID_RU):
                expected = (DIGEST_BACKFILL_CHANNEL_RU or "").strip().lstrip("@").lower()
                if expected:
                    if stored_username and stored_username != expected:
                        continue
                    if (not stored_username) and (f"t.me/{expected}/" not in post_url.lower()):
                        continue
                _upsert(posts_ru, seen_ru_msg_ids, message_id, item)
        else:
            continue
    return posts_en, posts_ru


# ---------------------------------------------------------------------------
# _clean_digest_one_liner
# ---------------------------------------------------------------------------

def _clean_digest_one_liner(raw_text: str) -> str:
    one_liner = _lazy_extract_channel_one_liner(raw_text or "")
    return strip_public_footer_suffix(one_liner)


_DIGEST_BRIDGE_HOSTS = {"telegra.ph", "t.me", "telegram.me"}


def _digest_source_link(post: Optional[dict]) -> str:
    if not post:
        return ""
    return (post.get("source_link") or post.get("link") or "").strip()


def _is_digest_bridge_link(url: str) -> bool:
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
    return host in _DIGEST_BRIDGE_HOSTS


def _set_digest_source_link(post: dict, link: str, reason: str = "") -> bool:
    if not post:
        return False
    link_s = (link or "").strip()
    if not link_s or _is_digest_bridge_link(link_s):
        return False
    prev = _digest_source_link(post)
    if prev == link_s:
        return False
    post["link"] = link_s
    post["source_link"] = link_s
    if reason:
        post["digest_source_repair"] = reason
    return True


def _overlay_digest_links_from_storage(posts: list[dict], storage_posts: list[dict]) -> int:
    if not posts or not storage_posts:
        return 0
    by_message: dict[tuple[int, int], dict] = {}
    for row in storage_posts:
        try:
            key = (int(row.get("chat_id") or 0), int(row.get("message_id") or 0))
        except Exception:
            key = (0, 0)
        if key[0] and key[1]:
            by_message[key] = row
    repaired = 0
    for post in posts:
        if not _is_digest_bridge_link(_digest_source_link(post)):
            continue
        try:
            key = (int(post.get("chat_id") or 0), int(post.get("message_id") or 0))
        except Exception:
            key = (0, 0)
        row = by_message.get(key)
        if not row:
            continue
        repaired += int(_set_digest_source_link(post, _digest_source_link(row), "storage"))
    return repaired


def _repair_digest_links_between_channels(
    posts_primary: list[dict],
    posts_secondary: list[dict],
    *,
    max_delta_seconds: float = 5.0,
) -> int:
    if not posts_primary or not posts_secondary:
        return 0
    secondary_sorted = sorted(
        enumerate(posts_secondary),
        key=lambda row: float(row[1].get("published_at") or 0.0),
    )
    used_secondary: set[int] = set()
    repaired = 0
    for primary in sorted(posts_primary, key=lambda p: float(p.get("published_at") or 0.0)):
        ts_primary = float(primary.get("published_at") or 0.0)
        if ts_primary <= 0:
            continue
        best_idx: Optional[int] = None
        best_other: Optional[dict] = None
        best_delta: Optional[float] = None
        for secondary_idx, other in secondary_sorted:
            if secondary_idx in used_secondary:
                continue
            ts_other = float(other.get("published_at") or 0.0)
            if ts_other <= 0:
                continue
            delta = abs(ts_primary - ts_other)
            if delta > max_delta_seconds:
                continue
            if best_delta is None or delta < best_delta:
                best_idx = secondary_idx
                best_other = other
                best_delta = delta
        if best_idx is None or best_other is None:
            continue
        used_secondary.add(best_idx)
        primary_link = _digest_source_link(primary)
        other_link = _digest_source_link(best_other)
        primary_good = not _is_digest_bridge_link(primary_link)
        other_good = not _is_digest_bridge_link(other_link)
        if primary_good and not other_good:
            repaired += int(_set_digest_source_link(best_other, primary_link, "paired_channel"))
        elif other_good and not primary_good:
            repaired += int(_set_digest_source_link(primary, other_link, "paired_channel"))
    return repaired


def _repair_digest_links_from_audit(
    posts: list[dict],
    audit_rows: list[dict],
    *,
    max_delta_seconds: float = 5.0,
) -> int:
    if not posts or not audit_rows:
        return 0
    audit_points: list[tuple[float, str]] = []
    for row in audit_rows:
        link = (row.get("link") or "").strip()
        if _is_digest_bridge_link(link):
            continue
        try:
            ts = float(row.get("ts") or 0.0)
        except Exception:
            ts = 0.0
        if ts > 0:
            audit_points.append((ts, link))
    if not audit_points:
        return 0
    repaired = 0
    for post in posts:
        if not _is_digest_bridge_link(_digest_source_link(post)):
            continue
        try:
            published_at = float(post.get("published_at") or 0.0)
        except Exception:
            published_at = 0.0
        if published_at <= 0:
            continue
        candidates = [
            (abs(ts - published_at), link)
            for ts, link in audit_points
            if abs(ts - published_at) <= max_delta_seconds
        ]
        unique_links = {link for _, link in candidates}
        if len(unique_links) != 1:
            continue
        repaired += int(_set_digest_source_link(post, min(candidates, key=lambda row: row[0])[1], "published_ok"))
    return repaired


def _repair_digest_source_links(
    posts_en: list[dict],
    posts_ru: list[dict],
    *,
    storage_posts: Optional[list[dict]] = None,
    audit_rows: Optional[list[dict]] = None,
) -> None:
    storage_repairs = 0
    if storage_posts:
        storage_repairs += _overlay_digest_links_from_storage(posts_en, storage_posts)
        storage_repairs += _overlay_digest_links_from_storage(posts_ru, storage_posts)
    paired_repairs = _repair_digest_links_between_channels(posts_en, posts_ru)
    audit_repairs = 0
    if audit_rows:
        audit_repairs += _repair_digest_links_from_audit(posts_en, audit_rows)
        audit_repairs += _repair_digest_links_from_audit(posts_ru, audit_rows)
    if storage_repairs or paired_repairs or audit_repairs:
        logger.info(
            "digest source repair: storage=%s paired=%s audit=%s",
            storage_repairs,
            paired_repairs,
            audit_repairs,
        )


# ---------------------------------------------------------------------------
# _fetch_digest_channel_posts_via_telethon
# ---------------------------------------------------------------------------

async def _fetch_digest_channel_posts_via_telethon(
    *,
    days: int,
    chat_id: int,
    chat_username: str = "",
    max_messages: int = 0,
) -> list[dict]:
    if max_messages <= 0:
        max_messages = DIGEST_BACKFILL_MAX_MESSAGES
    if not chat_id:
        return []
    username = (chat_username or "").strip().lstrip("@")
    target = f"@{username}" if username else int(chat_id)
    cutoff_ts = time.time() - max(1, int(days)) * 86400
    out: list[dict] = []
    client = await _lazy_get_telethon_user_client(require_ru_blog_mode=False)
    if client is None:
        return []
    try:
        async for msg in client.iter_messages(target, limit=max(100, int(max_messages))):
            if msg is None:
                continue
            msg_dt = getattr(msg, "date", None)
            msg_ts = float(msg_dt.timestamp()) if msg_dt is not None else 0.0
            if msg_ts and msg_ts < cutoff_ts:
                break
            text = (getattr(msg, "message", None) or "").strip()
            entities = list(getattr(msg, "entities", None) or [])
            link = _lazy_extract_source_link_from_message(text, entities)
            if not text and not link:
                continue
            one_liner = _clean_digest_one_liner(text)
            if not one_liner and link:
                one_liner = "(link)"
            if not one_liner:
                continue
            message_id = int(getattr(msg, "id", 0) or 0)
            if message_id <= 0:
                continue
            post_url = _lazy_build_channel_post_url(chat_id, message_id, username)
            out.append(
                {
                    "chat_id": int(chat_id),
                    "message_id": message_id,
                    "chat_username": username,
                    "one_liner": one_liner,
                    "link": link,
                    "source_link": link,
                    "post_url": post_url,
                    "published_at": msg_ts or time.time(),
                }
            )
    except Exception as e:
        logger.warning("digest telethon fetch failed chat_id=%s target=%s: %s", chat_id, target, e)
        return []
    out.sort(key=lambda p: p.get("published_at") or 0)
    return out


# ---------------------------------------------------------------------------
# _collect_digest_posts
# ---------------------------------------------------------------------------

async def _collect_digest_posts(days: int) -> tuple[list, list, str]:
    cutoff = time.time() - max(1, int(days)) * 86400
    posts_en_tg: list = []
    posts_ru_tg: list = []
    if READY_CHAT_ID:
        posts_en_tg = await _fetch_digest_channel_posts_via_telethon(
            days=days,
            chat_id=int(READY_CHAT_ID),
            chat_username=(DIGEST_BACKFILL_CHANNEL_EN or "").strip(),
        )
    if READY_CHAT_ID_RU:
        posts_ru_tg = await _fetch_digest_channel_posts_via_telethon(
            days=days,
            chat_id=int(READY_CHAT_ID_RU),
            chat_username=(DIGEST_BACKFILL_CHANNEL_RU or "").strip(),
        )
    storage_posts = await _run_blocking(get_published_posts_since, cutoff)
    storage_posts = sorted(storage_posts, key=lambda p: p.get("published_at") or 0)
    audit_limit = max(1000, (len(posts_en_tg) + len(posts_ru_tg) + len(storage_posts) + 1) * 3)
    audit_rows = await _run_blocking(get_event_audit_since, cutoff, ["published_ok"], audit_limit)
    if posts_en_tg or posts_ru_tg:
        posts_en, posts_ru = _split_posts_by_channel(posts_en_tg + posts_ru_tg)
        if posts_en or posts_ru:
            _repair_digest_source_links(
                posts_en,
                posts_ru,
                storage_posts=storage_posts,
                audit_rows=audit_rows,
            )
            return posts_en, posts_ru, "telethon"

    posts_en, posts_ru = _split_posts_by_channel(storage_posts)
    _repair_digest_source_links(posts_en, posts_ru, audit_rows=audit_rows)
    return posts_en, posts_ru, "storage"


# ---------------------------------------------------------------------------
# _send_digest_text_html
# ---------------------------------------------------------------------------

async def _send_digest_text_html(context: ContextTypes.DEFAULT_TYPE, chat_id: int, text: str, max_len: int = 4090) -> None:
    for chunk in _split_message_by_lines(text, max_len):
        try:
            await context.bot.send_message(
                chat_id=chat_id,
                text=chunk,
                parse_mode="HTML",
                disable_web_page_preview=True,
            )
        except BadRequest as e:
            err = str(e).lower()
            if "can't parse entities" not in err and "parse entities" not in err:
                raise
            plain = re.sub(r"<[^>]+>", "", chunk or "")
            plain = html.unescape(plain).strip()
            logger.warning("digest html parse fallback chat=%s: %s", chat_id, e)
            await context.bot.send_message(
                chat_id=chat_id,
                text=plain,
                disable_web_page_preview=True,
            )


# ---------------------------------------------------------------------------
# _digest_image_source
# ---------------------------------------------------------------------------

def _digest_image_source(lang: str) -> str:
    code = (lang or "").strip().lower()
    if code == "ru":
        return (DIGEST_IMAGE_RU or "").strip()
    return (DIGEST_IMAGE_EN or "").strip()


# ---------------------------------------------------------------------------
# _resolve_local_image_path
# ---------------------------------------------------------------------------

def _resolve_local_image_path(image_ref: str) -> Optional[Path]:
    raw = (image_ref or "").strip()
    if not raw:
        return None
    base_dir = Path(__file__).resolve().parent
    p = Path(raw).expanduser()
    if p.exists() and p.is_file():
        return p
    if not p.is_absolute():
        rel = (base_dir / p).resolve()
        if rel.exists() and rel.is_file():
            return rel
    else:
        parts = list(p.parts)
        project_name = base_dir.name
        for i, part in enumerate(parts):
            if part != project_name:
                continue
            tail = Path(*parts[i + 1 :]) if i + 1 < len(parts) else Path()
            mapped = (base_dir / tail).resolve()
            if mapped.exists() and mapped.is_file():
                return mapped
    return None


# ---------------------------------------------------------------------------
# _send_digest_photo
# ---------------------------------------------------------------------------

async def _send_digest_photo(
    context: ContextTypes.DEFAULT_TYPE,
    chat_id: int,
    image_ref: str,
    *,
    caption: Optional[str] = None,
    parse_mode: Optional[str] = None,
) -> None:
    raw = (image_ref or "").strip()
    local_path = _resolve_local_image_path(raw)
    if local_path:
        with local_path.open("rb") as fh:
            await context.bot.send_photo(
                chat_id=chat_id,
                photo=fh,
                caption=caption,
                parse_mode=parse_mode,
            )
        return
    if raw.startswith(("http://", "https://", "tg://")):
        await context.bot.send_photo(
            chat_id=chat_id,
            photo=raw,
            caption=caption,
            parse_mode=parse_mode,
        )
        return
    if raw.startswith(("/", "./", "../", "~/")) or "/" in raw:
        raise FileNotFoundError(f"Digest image path not found inside runtime: {raw}")
    await context.bot.send_photo(
        chat_id=chat_id,
        photo=raw,
        caption=caption,
        parse_mode=parse_mode,
    )


# ---------------------------------------------------------------------------
# _send_digest_with_image
# ---------------------------------------------------------------------------

async def _send_digest_with_image(
    context: ContextTypes.DEFAULT_TYPE,
    chat_id: int,
    text: str,
    *,
    lang: str,
    max_message_len: int = 4090,
    max_caption_len: int = 1024,
) -> None:
    digest_text = (text or "").strip()
    if not digest_text:
        return
    image_ref = _digest_image_source(lang)
    if not image_ref:
        await _send_digest_text_html(context, chat_id, digest_text, max_message_len)
        return

    if len(digest_text) <= max_caption_len:
        try:
            await _send_digest_photo(
                context,
                chat_id,
                image_ref,
                caption=digest_text,
                parse_mode="HTML",
            )
            return
        except BadRequest as e:
            err = str(e).lower()
            if "can't parse entities" not in err and "parse entities" not in err:
                logger.warning("digest photo+caption send failed chat=%s: %s", chat_id, e)
            else:
                logger.warning("digest photo caption parse fallback chat=%s: %s", chat_id, e)
        except Exception as e:
            logger.warning("digest photo+caption send failed chat=%s: %s", chat_id, e)
        try:
            await _send_digest_photo(context, chat_id, image_ref)
        except Exception as e:
            logger.warning("digest image send failed chat=%s: %s", chat_id, e)
        await _send_digest_text_html(context, chat_id, digest_text, max_message_len)
        return

    try:
        await _send_digest_photo(context, chat_id, image_ref)
    except Exception as e:
        logger.warning("digest image send failed chat=%s: %s", chat_id, e)
    await _send_digest_text_html(context, chat_id, digest_text, max_message_len)
