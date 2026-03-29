# -*- coding: utf-8 -*-
"""Ingestion job functions and their private helpers."""

import asyncio
import logging
import time
from typing import Optional

from telegram.ext import ContextTypes

from config import (
    AUTO_PUBLISH_CACHE_ENABLED,
    INGEST_CACHE_STALE_SECONDS,
    INGEST_TIMEOUT_GITHUB_SECONDS,
    INGEST_TIMEOUT_HF_SECONDS,
    INGEST_TIMEOUT_RSSAPP_SECONDS,
    INGEST_TIMEOUT_WEBSITES_PARSER_SECONDS,
    INGEST_TRIGGER_AUTOPUBLISH_ENABLED,
    INGEST_TRIGGER_AUTOPUBLISH_MIN_INTERVAL_SECONDS,
    INGEST_TRIGGER_AUTOPUBLISH_SOURCES,
    READY_CHAT_ID,
    get_awesome_github_repos,
    get_github_repos,
)
from bot_state import (
    _INGESTION_CACHE,
    _INGESTION_SEMAPHORES,
    _INGESTION_SOURCE_KEYS,
    RSS_POLL_LOCK,
    RUNTIME_STATE_INGEST_LAST_SUCCESS_PREFIX,
    RUNTIME_STATE_INGEST_STATUS_JSON,
)
from storage import (
    record_fetch_incident,
    set_runtime_state,
    set_runtime_state_json,
)
from rss import _normalize_link_for_dedupe

logger = logging.getLogger("rss-mod-bot")

_INGEST_FAST_TRIGGER_TS = 0.0


def _ingest_timeout_for_source(source_key: str) -> int:
    key = (source_key or "").strip().lower()
    if key == "rssapp":
        return int(INGEST_TIMEOUT_RSSAPP_SECONDS)
    if key == "github":
        return int(INGEST_TIMEOUT_GITHUB_SECONDS)
    if key == "hf":
        return int(INGEST_TIMEOUT_HF_SECONDS)
    if key == "websites_parser":
        return int(INGEST_TIMEOUT_WEBSITES_PARSER_SECONDS)
    return 60


def _ingest_fetch_source_items_with_stats(source_key: str) -> tuple[list, dict]:
    from bot_helpers import (
        _ingest_horizon_days,
        _ingest_fetch_rssapp_items_with_stats,
        _ingest_fetch_github_items_with_stats,
        _ingest_fetch_hf_items_with_stats,
        _ingest_fetch_websites_parser_items_with_stats,
    )
    horizon_days = _ingest_horizon_days()
    key = (source_key or "").strip().lower()
    if key == "rssapp":
        return _ingest_fetch_rssapp_items_with_stats(horizon_days)
    if key == "github":
        return _ingest_fetch_github_items_with_stats()
    if key == "hf":
        return _ingest_fetch_hf_items_with_stats()
    if key == "websites_parser":
        return _ingest_fetch_websites_parser_items_with_stats(horizon_days)
    return [], {}


def _ingestion_status_snapshot() -> dict:
    from bot_helpers import _pub_date_to_ts
    now_ts = time.time()
    out = {}
    for key in _INGESTION_SOURCE_KEYS:
        row = dict(_INGESTION_CACHE.get(key) or {})
        items = list(row.get("items") or [])
        updated_at = float(row.get("updated_at") or 0.0)
        age_s = int(max(0.0, now_ts - updated_at)) if updated_at > 0 else -1
        head_pub_ts = 0.0
        for item in items:
            head_pub_ts = max(head_pub_ts, float(_pub_date_to_ts(getattr(item, "pub_date", None)) or 0.0))
        out[key] = {
            "updated_at": updated_at,
            "last_success": float(row.get("last_success") or 0.0),
            "last_error": (row.get("last_error") or "")[:240],
            "last_duration_ms": int(row.get("last_duration_ms") or 0),
            "item_count": len(items),
            "head_pub_ts": head_pub_ts,
            "cache_age_s": age_s,
            "cache_stale": bool(age_s >= 0 and age_s > INGEST_CACHE_STALE_SECONDS),
        }
    return out


async def _store_ingestion_status_snapshot() -> None:
    from bot_helpers import _run_blocking
    await _run_blocking(set_runtime_state_json, RUNTIME_STATE_INGEST_STATUS_JSON, _ingestion_status_snapshot())


def _ingest_head_signature(items: list, limit: int = 16) -> tuple[str, ...]:
    from bot_helpers import _pub_date_to_ts
    ranked = sorted(
        list(items or []),
        key=lambda x: _pub_date_to_ts(getattr(x, "pub_date", None)),
        reverse=True,
    )
    out: list[str] = []
    seen: set[str] = set()
    for item in ranked:
        dedupe_key = (
            getattr(item, "dedupe_key", None)
            or _normalize_link_for_dedupe(getattr(item, "link", "") or "")
            or ""
        ).strip()
        if not dedupe_key or dedupe_key in seen:
            continue
        seen.add(dedupe_key)
        out.append(dedupe_key)
        if len(out) >= max(1, int(limit)):
            break
    return tuple(out)


def _ingest_empty_result_is_error(source_key: str, items: list) -> bool:
    key = (source_key or "").strip().lower()
    if key != "github" or items:
        return False
    configured = len(get_github_repos() or []) + len(get_awesome_github_repos() or [])
    return configured > 0


def _ingest_fast_trigger_source_enabled(source_key: str) -> bool:
    enabled = {(s or "").strip().lower() for s in (INGEST_TRIGGER_AUTOPUBLISH_SOURCES or []) if (s or "").strip()}
    if not enabled:
        enabled = {"rssapp", "github", "hf", "websites_parser"}
    if "*" in enabled:
        return True
    return (source_key or "").strip().lower() in enabled


async def _run_ingest_source(source_key: str, context: Optional[ContextTypes.DEFAULT_TYPE] = None) -> None:
    global _INGEST_FAST_TRIGGER_TS
    from bot_helpers import _run_blocking
    from jobs.poll import job_rss_poll
    key = (source_key or "").strip().lower()
    if key not in _INGESTION_SEMAPHORES:
        return
    sem = _INGESTION_SEMAPHORES[key]
    if sem.locked():
        logger.info("Ingest %s: previous run in progress, skip", key)
        return

    started = time.time()
    async with sem:
        timeout_s = max(5, _ingest_timeout_for_source(key))
        try:
            cache_row = _INGESTION_CACHE.setdefault(key, {})
            prev_head_sig = tuple(cache_row.get("head_sig") or ())
            items, stats = await asyncio.wait_for(
                _run_blocking(_ingest_fetch_source_items_with_stats, key),
                timeout=timeout_s,
            )
            finished = time.time()
            duration_ms = int(max(0.0, finished - started) * 1000)
            items = list(items or [])
            stats = dict(stats or {})
            if _ingest_empty_result_is_error(key, items):
                cache_row["last_error"] = "empty_result_with_configured_sources"
                cache_row["last_duration_ms"] = duration_ms
                logger.warning(
                    "Ingest %s: empty result with configured sources, keep previous cache",
                    key,
                )
                await _run_blocking(
                    record_fetch_incident,
                    "ingest_empty",
                    key,
                    "empty_result_with_configured_sources",
                )
                return
            cache_row["items"] = list(items or [])
            cache_row["stats"] = stats
            cache_row["updated_at"] = finished
            cache_row["last_success"] = finished
            cache_row["last_error"] = ""
            cache_row["last_duration_ms"] = duration_ms
            head_sig = _ingest_head_signature(items)
            cache_row["head_sig"] = list(head_sig)
            await _run_blocking(set_runtime_state, f"{RUNTIME_STATE_INGEST_LAST_SUCCESS_PREFIX}{key}", finished)
            logger.info("Ingest %s: ok items=%d duration_ms=%d", key, len(items), duration_ms)
            should_trigger_fast_poll = (
                bool(context)
                and bool(READY_CHAT_ID)
                and INGEST_TRIGGER_AUTOPUBLISH_ENABLED
                and _ingest_fast_trigger_source_enabled(key)
                and bool(head_sig)
                and head_sig != prev_head_sig
            )
            if should_trigger_fast_poll:
                now_ts = time.time()
                min_interval = max(0, int(INGEST_TRIGGER_AUTOPUBLISH_MIN_INTERVAL_SECONDS))
                if RSS_POLL_LOCK.locked():
                    logger.info("Ingest %s: fast poll skipped (rss poll in progress)", key)
                elif min_interval > 0 and now_ts - float(_INGEST_FAST_TRIGGER_TS) < min_interval:
                    logger.info(
                        "Ingest %s: fast poll cooldown (%ss), skip",
                        key,
                        min_interval,
                    )
                else:
                    _INGEST_FAST_TRIGGER_TS = now_ts
                    logger.info("Ingest %s: fast poll trigger", key)
                    await job_rss_poll(context)
        except asyncio.TimeoutError:
            finished = time.time()
            duration_ms = int(max(0.0, finished - started) * 1000)
            cache_row = _INGESTION_CACHE.setdefault(key, {})
            cache_row["updated_at"] = finished
            cache_row["last_error"] = f"timeout>{timeout_s}s"
            cache_row["last_duration_ms"] = duration_ms
            logger.warning("Ingest %s: timeout after %ss", key, timeout_s)
            await _run_blocking(record_fetch_incident, "ingest_timeout", key, f"timeout>{timeout_s}s")
        except Exception as e:
            finished = time.time()
            duration_ms = int(max(0.0, finished - started) * 1000)
            cache_row = _INGESTION_CACHE.setdefault(key, {})
            cache_row["updated_at"] = finished
            cache_row["last_error"] = str(e)[:240]
            cache_row["last_duration_ms"] = duration_ms
            logger.warning("Ingest %s: error %s", key, e)
            await _run_blocking(record_fetch_incident, "ingest_error", key, str(e)[:200])
        finally:
            await _store_ingestion_status_snapshot()


async def job_ingest_rssapp(context: ContextTypes.DEFAULT_TYPE) -> None:
    if not AUTO_PUBLISH_CACHE_ENABLED:
        return
    await _run_ingest_source("rssapp", context=context)


async def job_ingest_github(context: ContextTypes.DEFAULT_TYPE) -> None:
    if not AUTO_PUBLISH_CACHE_ENABLED:
        return
    await _run_ingest_source("github", context=context)


async def job_ingest_hf(context: ContextTypes.DEFAULT_TYPE) -> None:
    if not AUTO_PUBLISH_CACHE_ENABLED:
        return
    await _run_ingest_source("hf", context=context)


async def job_ingest_reddit(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Warm Reddit cache in the background so moderation poll stays network-free."""
    from bot_helpers import _run_blocking
    from reddit_parser import get_all_reddit_items, get_all_reddit_meme_items

    started = time.time()
    try:
        items = await _run_blocking(get_all_reddit_items)
        meme_items = await _run_blocking(get_all_reddit_meme_items)
    except Exception as e:
        logger.warning("Ingest reddit: error %s", e)
        await _run_blocking(record_fetch_incident, "ingest_error", "reddit", str(e)[:200])
        return

    duration_ms = int(max(0.0, time.time() - started) * 1000)
    logger.info(
        "Ingest reddit: ok items=%d memes=%d duration_ms=%d",
        len(items or []),
        len(meme_items or []),
        duration_ms,
    )


async def job_parser_refresh(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Backward-compatible name: refresh только для websites-parser контура."""
    if not AUTO_PUBLISH_CACHE_ENABLED:
        return
    await _run_ingest_source("websites_parser", context=context)
