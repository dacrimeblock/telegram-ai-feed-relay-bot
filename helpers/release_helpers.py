# -*- coding: utf-8 -*-
"""Release curation helper functions extracted from bot_helpers."""

import asyncio
import logging
import re
import time
from datetime import datetime
from typing import Optional
from zoneinfo import ZoneInfo

from telegram.error import BadRequest
from telegram.ext import ContextTypes

from config import (
    LLM_RETRY_ATTEMPTS,
    LLM_RETRY_BACKOFF_SECONDS,
    READY_CHAT_ID,
    READY_CHAT_ID_RU,
    RELEASE_CURATION_BURST_WINDOW_MINUTES,
    RELEASE_CURATION_ENABLED,
    RELEASE_CURATION_MAX_CLAUSES,
    RELEASE_CURATION_WINDOW_HOURS,
    RELEASEBOT_ENABLED,
    RSS_URL,
)
from bot_state import (
    _SOCIAL_PREFIX_RE,
    _RELEASE_VERSION_SUFFIX_TAIL_RE,
    _RELEASE_VERSION_PRERELEASE_RE,
    _RELEASE_INLINE_VERSION_LINKS_MAX,
)
from llm import fetch_article_text, generate_oneliner, generate_oneliner_ru_strict
from release_curation import analyze_release_item, merge_release_oneliners
from storage import get_release_merge_post, save_release_merge_post, remove_release_merge_post
from utils import _has_cyrillic, _normalize_feed_marker, _pub_date_to_ts, _run_blocking
from quality_gate import model_channel_for
from rss import RssItem

logger = logging.getLogger("rss-mod-bot")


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
# Release-bot detection
# ---------------------------------------------------------------------------

def _is_releasebot_item(item: RssItem) -> bool:
    if not RELEASEBOT_ENABLED:
        return False
    feed = _normalize_feed_marker(getattr(item, "feed_url", None) or "")
    src = _normalize_feed_marker(RSS_URL)
    return bool(feed and src and feed == src)


# ---------------------------------------------------------------------------
# Grouping / burst helpers
# ---------------------------------------------------------------------------

def _release_fallback_group_day(pub_date: str) -> str:
    ts = _pub_date_to_ts(pub_date)
    if ts <= 0:
        return datetime.now(tz=ZoneInfo("UTC")).strftime("%Y-%m-%d")
    return datetime.fromtimestamp(ts, tz=ZoneInfo("UTC")).strftime("%Y-%m-%d")


def _release_burst_group_key(product_slug: str) -> str:
    slug = (product_slug or "").strip()
    if not slug:
        return ""
    return f"{slug}:burst"


def _release_merge_storage_keys(curation) -> list[str]:
    out: list[str] = []
    cycle_key = (getattr(curation, "group_key", None) or "").strip()
    if cycle_key:
        out.append(cycle_key)
    burst_key = _release_burst_group_key((getattr(curation, "product_slug", None) or "").strip())
    if burst_key and burst_key not in out:
        out.append(burst_key)
    return out


def _release_within_burst_window(existing: dict, now_ts: float) -> bool:
    window_minutes = float(RELEASE_CURATION_BURST_WINDOW_MINUTES or 0.0)
    if window_minutes <= 0:
        return False
    ts = float((existing or {}).get("last_updated_at") or (existing or {}).get("created_at") or 0.0)
    if ts <= 0:
        return False
    return (float(now_ts) - ts) <= (window_minutes * 60.0 + 1.0)


# ---------------------------------------------------------------------------
# Version display / sort / merge
# ---------------------------------------------------------------------------

def _release_version_display(version: str) -> str:
    raw = (version or "").strip().lstrip("vV").strip()
    if not raw:
        return ""
    return f"v{raw}"


def _release_version_sort_key(version: str) -> tuple:
    raw = _release_version_display(version).lower().lstrip("v")
    nums = tuple(int(x) for x in re.findall(r"\d+", raw)[:8]) or (-1,)
    prerelease_rank = 0 if _RELEASE_VERSION_PRERELEASE_RE.search(raw) else 1
    return nums, prerelease_rank, raw


def _strip_release_versions_tail(text: str) -> str:
    clean = (text or "").strip()
    if not clean:
        return ""
    clean = _RELEASE_VERSION_SUFFIX_TAIL_RE.sub("", clean).strip()
    return clean.rstrip(" ;")


def _merge_release_version_links(
    existing_rows: list[dict],
    version: str,
    url: str,
    event_ts: float,
) -> list[dict]:
    merged_by_version: dict[str, dict] = {}
    for row in existing_rows or []:
        if not isinstance(row, dict):
            continue
        ver = _release_version_display(row.get("version") or "")
        href = (row.get("url") or row.get("link") or "").strip()
        if not ver or not href:
            continue
        try:
            row_ts = float(row.get("ts") or 0.0)
        except Exception:
            row_ts = 0.0
        key = ver.lower()
        cur = merged_by_version.get(key)
        if cur is None or row_ts >= float(cur.get("ts") or 0.0):
            merged_by_version[key] = {
                "version": ver,
                "url": href,
                "ts": row_ts,
            }

    ver_new = _release_version_display(version)
    href_new = (url or "").strip()
    if ver_new and href_new:
        key_new = ver_new.lower()
        cur = merged_by_version.get(key_new)
        stamp = float(event_ts or 0.0)
        if cur is None or stamp >= float(cur.get("ts") or 0.0):
            merged_by_version[key_new] = {
                "version": ver_new,
                "url": href_new,
                "ts": stamp,
            }

    out = sorted(
        merged_by_version.values(),
        key=lambda r: _release_version_sort_key(r.get("version") or ""),
    )
    if len(out) > _RELEASE_INLINE_VERSION_LINKS_MAX:
        out = out[-_RELEASE_INLINE_VERSION_LINKS_MAX:]
    return out


def _coerce_release_version_links(payload: dict) -> list[dict]:
    rows = []
    if isinstance(payload, dict):
        raw_rows = payload.get("version_links")
        if isinstance(raw_rows, list):
            for row in raw_rows:
                if isinstance(row, dict):
                    rows.append(dict(row))
    if not rows:
        fallback_ver = _release_version_display((payload or {}).get("version") or "")
        fallback_link = ((payload or {}).get("main_link") or "").strip()
        if fallback_ver and fallback_link:
            rows.append(
                {
                    "version": fallback_ver,
                    "url": fallback_link,
                    "ts": float((payload or {}).get("latest_pub_ts") or 0.0),
                }
            )
    return _merge_release_version_links(rows, "", "", 0.0)


def _build_release_versions_suffix(rows: list[dict], lang: str) -> tuple[str, list[tuple[str, str]], str]:
    normalized = _merge_release_version_links(rows or [], "", "", 0.0)
    if len(normalized) < 2:
        return "", [], ""
    prefix = "Версии" if (lang or "").strip().lower() == "ru" else "Versions"
    versions = [str(r.get("version") or "").strip() for r in normalized if (r.get("version") or "").strip()]
    versions = [v for v in versions if v]
    if len(versions) < 2:
        return "", [], ""
    suffix = f"; {prefix}: {', '.join(versions)}"
    links = [
        (str(r.get("version") or "").strip(), str(r.get("url") or "").strip())
        for r in normalized
        if (r.get("version") or "").strip() and (r.get("url") or "").strip()
    ]
    latest_link = str(normalized[-1].get("url") or "").strip()
    return suffix, links, latest_link


# ---------------------------------------------------------------------------
# RU translation with retry
# ---------------------------------------------------------------------------

async def _translate_ru_strict_with_retry(one_liner_en: str) -> str:
    last_error = None
    for attempt in range(1, max(1, LLM_RETRY_ATTEMPTS) + 1):
        try:
            out = await _run_blocking(generate_oneliner_ru_strict, one_liner_en)
            if not _has_cyrillic(out):
                raise RuntimeError("RU translation has no cyrillic content")
            return out
        except Exception as e:
            last_error = e
            logger.warning("release merge RU translation attempt %s/%s failed: %s", attempt, LLM_RETRY_ATTEMPTS, e)
            if attempt < max(1, LLM_RETRY_ATTEMPTS):
                await asyncio.sleep(max(0.1, float(LLM_RETRY_BACKOFF_SECONDS)) * attempt)
    raise RuntimeError(str(last_error or "RU translation failed"))


# ---------------------------------------------------------------------------
# Edit / reply release post
# ---------------------------------------------------------------------------

async def _edit_or_reply_release_post(
    context: ContextTypes.DEFAULT_TYPE,
    *,
    post_ref: dict,
    text: str,
    entities: list,
    fallback_reply_text: str,
) -> bool:
    chat_id = int(post_ref.get("chat_id") or 0)
    message_id = int(post_ref.get("message_id") or 0)
    edit_kind = (post_ref.get("edit_kind") or "text").strip().lower() or "text"
    if not chat_id or not message_id:
        return False
    try:
        if edit_kind == "caption":
            await context.bot.edit_message_caption(
                chat_id=chat_id,
                message_id=message_id,
                caption=text,
                caption_entities=entities,
            )
        else:
            await context.bot.edit_message_text(
                chat_id=chat_id,
                message_id=message_id,
                text=text,
                entities=entities,
                disable_web_page_preview=True,
            )
        return True
    except BadRequest as e:
        msg = str(e).lower()
        if "message is not modified" in msg:
            return True
        logger.warning("release merge edit failed chat=%s msg=%s: %s", chat_id, message_id, e)
    except Exception as e:
        logger.warning("release merge edit failed chat=%s msg=%s: %s", chat_id, message_id, e)

    try:
        await context.bot.send_message(
            chat_id=chat_id,
            text=fallback_reply_text,
            reply_to_message_id=message_id,
            disable_web_page_preview=True,
        )
        return True
    except Exception as e:
        logger.warning("release merge reply fallback failed chat=%s msg=%s: %s", chat_id, message_id, e)
        return False


# ---------------------------------------------------------------------------
# Merge release update
# ---------------------------------------------------------------------------

async def _merge_release_update_if_possible(
    context: ContextTypes.DEFAULT_TYPE,
    item: RssItem,
    *,
    model_id: str,
    source: str,
) -> bool:
    if not RELEASE_CURATION_ENABLED:
        return False
    if not _is_releasebot_item(item):
        return False

    curation = analyze_release_item(
        item.title,
        item.description,
        item.link,
        fallback_group_day=_release_fallback_group_day(item.pub_date),
    )
    if not curation.applicable or not curation.group_key:
        return False

    now_ts = time.time()
    merge_keys = _release_merge_storage_keys(curation)
    existing_candidates: list[tuple[str, dict]] = []
    for key in merge_keys:
        candidate = await _run_blocking(
            get_release_merge_post,
            key,
            RELEASE_CURATION_WINDOW_HOURS,
            now_ts,
        )
        if isinstance(candidate, dict):
            existing_candidates.append((key, candidate))
    if not existing_candidates:
        return False
    existing_group_key, existing = max(
        existing_candidates,
        key=lambda it: float((it[1] or {}).get("last_updated_at") or (it[1] or {}).get("created_at") or 0.0),
    )
    if not curation.is_micro and not _release_within_burst_window(existing, now_ts):
        return False

    base_en = (existing.get("one_liner_en") or "").strip()
    base_ru = (existing.get("one_liner_ru") or "").strip()
    if not base_en:
        await _run_blocking(remove_release_merge_post, existing_group_key)
        return False

    article_text = await _run_blocking(fetch_article_text, item.link, 6000, item.description)
    incoming_en = await _run_blocking(generate_oneliner, item.title, item.link, item.description, article_text)
    incoming_en = _strip_social_prefix(incoming_en or "").strip()
    if not incoming_en:
        return False
    incoming_ru = await _translate_ru_strict_with_retry(incoming_en)

    merged_en_core = merge_release_oneliners(
        _strip_release_versions_tail(base_en),
        incoming_en,
        max_clauses=RELEASE_CURATION_MAX_CLAUSES,
    )
    merged_ru_core = merge_release_oneliners(
        _strip_release_versions_tail(base_ru or incoming_ru),
        incoming_ru,
        max_clauses=RELEASE_CURATION_MAX_CLAUSES,
    )
    incoming_pub_ts = _pub_date_to_ts(item.pub_date) or now_ts
    version_links = _merge_release_version_links(
        _coerce_release_version_links(existing),
        curation.version,
        item.link,
        incoming_pub_ts,
    )
    suffix_en, version_token_links, latest_version_link = _build_release_versions_suffix(version_links, "en")
    suffix_ru, _, _ = _build_release_versions_suffix(version_links, "ru")
    merged_en = f"{merged_en_core}{suffix_en}" if suffix_en else merged_en_core
    merged_ru = f"{merged_ru_core}{suffix_ru}" if suffix_ru else merged_ru_core

    try:
        existing_latest_pub_ts = float(existing.get("latest_pub_ts") or 0.0)
    except Exception:
        existing_latest_pub_ts = 0.0
    latest_pub_ts = max(existing_latest_pub_ts, incoming_pub_ts)
    main_link = (existing.get("main_link") or item.link).strip()
    if incoming_pub_ts >= existing_latest_pub_ts and (item.link or "").strip():
        main_link = (item.link or "").strip()
    if latest_version_link:
        main_link = latest_version_link

    from bot_helpers import _build_ready_texts

    _, _, ready_text_en, entities_en, ready_text_ru, entities_ru = await _build_ready_texts(
        title=item.title,
        link=main_link,
        description=item.description,
        article_text=article_text,
        one_liner_en=merged_en,
        one_liner_ru=merged_ru,
        model_channel=model_channel_for(model_id),
        item=item,
        extra_links_en=version_token_links,
        extra_links_ru=version_token_links,
    )

    en_ref = {
        "chat_id": int(existing.get("en_chat_id") or 0),
        "message_id": int(existing.get("en_message_id") or 0),
        "edit_kind": (existing.get("en_edit_kind") or "text"),
    }
    ru_ref = {
        "chat_id": int(existing.get("ru_chat_id") or 0),
        "message_id": int(existing.get("ru_message_id") or 0),
        "edit_kind": (existing.get("ru_edit_kind") or "text"),
    }

    en_ok = await _edit_or_reply_release_post(
        context,
        post_ref=en_ref,
        text=ready_text_en,
        entities=entities_en,
        fallback_reply_text=f"🔄 Update: {incoming_en}",
    )
    if not en_ok:
        return False
    ru_ok = True
    if READY_CHAT_ID_RU and ru_ref["chat_id"] and ru_ref["message_id"]:
        ru_ok = await _edit_or_reply_release_post(
            context,
            post_ref=ru_ref,
            text=ready_text_ru,
            entities=entities_ru,
            fallback_reply_text=f"🔄 Обновление: {incoming_ru}",
        )
    if not ru_ok:
        return False

    updated_payload = {
        **existing,
        "last_updated_at": now_ts,
        "one_liner_en": merged_en,
        "one_liner_ru": merged_ru,
        "main_link": main_link,
        "latest_pub_ts": latest_pub_ts,
        "version_links": version_links,
        "source": source,
        "model_id": model_id,
    }
    save_keys = set(_release_merge_storage_keys(curation))
    if existing_group_key:
        save_keys.add(existing_group_key)
    for key in save_keys:
        await _run_blocking(save_release_merge_post, key, updated_payload)
    logger.info(
        "release merge applied group=%s mode=%s reason=%s",
        existing_group_key,
        ("micro" if curation.is_micro else "burst"),
        curation.reason,
    )
    return True


# ---------------------------------------------------------------------------
# Save release merge anchor
# ---------------------------------------------------------------------------

async def _save_release_merge_anchor(
    item: RssItem,
    *,
    model_id: str,
    source: str,
    one_liner_en: str,
    one_liner_ru: str,
    publish_refs: Optional[dict],
) -> None:
    if not RELEASE_CURATION_ENABLED:
        return
    if not _is_releasebot_item(item):
        return
    curation = analyze_release_item(
        item.title,
        item.description,
        item.link,
        fallback_group_day=_release_fallback_group_day(item.pub_date),
    )
    if not curation.applicable or not curation.group_key:
        return

    def _to_int(raw) -> int:
        try:
            return int(raw)
        except Exception:
            return 0

    refs = publish_refs or {}
    en_ref = refs.get("en") if isinstance(refs.get("en"), dict) else {}
    ru_ref = refs.get("ru") if isinstance(refs.get("ru"), dict) else {}
    now_ts = time.time()
    pub_ts = _pub_date_to_ts(item.pub_date) or now_ts
    version_links = _merge_release_version_links([], curation.version, item.link, pub_ts)
    one_liner_en_base = _strip_release_versions_tail(one_liner_en)
    one_liner_ru_base = _strip_release_versions_tail(one_liner_ru)
    suffix_en, _, latest_version_link = _build_release_versions_suffix(version_links, "en")
    suffix_ru, _, _ = _build_release_versions_suffix(version_links, "ru")
    payload = {
        "created_at": now_ts,
        "last_updated_at": now_ts,
        "source": source,
        "model_id": model_id,
        "main_link": (latest_version_link or item.link or "").strip(),
        "latest_pub_ts": pub_ts,
        "version_links": version_links,
        "one_liner_en": (f"{one_liner_en_base}{suffix_en}" if suffix_en else one_liner_en_base).strip(),
        "one_liner_ru": (f"{one_liner_ru_base}{suffix_ru}" if suffix_ru else one_liner_ru_base).strip(),
        "en_chat_id": _to_int(en_ref.get("chat_id") or _to_int(READY_CHAT_ID)),
        "en_message_id": _to_int(en_ref.get("message_id")),
        "en_edit_kind": (en_ref.get("edit_kind") or "text"),
        "ru_chat_id": _to_int(ru_ref.get("chat_id") or _to_int(READY_CHAT_ID_RU)),
        "ru_message_id": _to_int(ru_ref.get("message_id")),
        "ru_edit_kind": (ru_ref.get("edit_kind") or "text"),
    }
    if payload["en_chat_id"] and payload["en_message_id"]:
        for key in _release_merge_storage_keys(curation):
            await _run_blocking(save_release_merge_post, key, payload)
