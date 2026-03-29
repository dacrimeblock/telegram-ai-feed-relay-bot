# -*- coding: utf-8 -*-
"""Ingest / autopublish helper functions extracted from bot_helpers."""

import logging
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Optional
from urllib.parse import urlsplit

from config import (
    AUTOPUBLISH_MAX_AGE_DAYS,
    AUTOPUBLISH_SIGNAL_ALLOWLIST,
    AUTOPUBLISH_SIGNAL_PRIORITY_ENABLED,
    AUTOPUBLISH_SIGNAL_SOURCE_ALLOWLIST,
    BACKFILL_GRACE_MAX_DAYS,
    INGEST_CACHE_STALE_SECONDS,
    PARSER_AUTOPUBLISH_ALLOWLIST,
    PARSER_AUTOPUBLISH_ENABLED,
    PARSER_AUTOPUBLISH_MAX_AGE_HOURS,
    PARSER_AUTOPUBLISH_MAX_PER_RUN,
    PARSER_AUTOPUBLISH_SEED_NEW_SOURCES,
    PARSER_EXTRA_TO_MOD_ENABLED,
    PARSER_SOURCE_DATE_MAX_CHECKS_PER_SOURCE,
    PARSER_SOURCE_DATE_MAX_CHECKS_TOTAL,
    PARSER_SOURCE_DATE_STRICT,
    RELEASEBOT_ENABLED,
    RSS_URL,
    RSS_URL_X,
    SOURCE_DATE_CHECK_ENABLED,
    WEBSITES_RSS_AUTOPUBLISH_ENABLED,
    WEBSITES_RSS_ENABLED,
    WEBSITES_SOURCE_DATE_MAX_PER_FEED,
    X_RSSAPP_AUTOPUBLISH_ENABLED,
    X_RSSAPP_ENABLED,
    X_RSSAPP_MERGE_NITTER_ENABLED,
    _is_website_parser_source,
    get_parser_sources,
)
from bot_state import (
    _AUTO_PUBLISH_CACHE,
    _INGESTION_CACHE,
)
from llm import fetch_og_image
from quality_gate import classify_autopublish_signals
from rss import RssItem, _normalize_link_for_dedupe, fetch_feed, get_all_parser_items
from github_releases import get_all_github_release_items
from huggingface_hub_updates import get_all_hf_hub_items
from x_parser import get_all_x_items
from storage import (
    get_runtime_state_json,
    is_already_published,
    is_seen,
    mark_seen,
    record_event_audit_batch,
    record_fetch_incident,
    set_runtime_state_json,
)
from utils import _normalize_feed_marker, _pub_date_to_ts
from helpers.release_helpers import _is_releasebot_item

logger = logging.getLogger("rss-mod-bot")
_PARSER_AUTOPUBLISH_SEED_STATE_KEY = "parser_autopublish_seed_state_v1"
_PARSER_AUTOPUBLISH_SEED_STATE_MAX_MARKERS = 2048
_PARSER_SOURCE_DATE_FAIL_OPEN_HOSTS = {"anthropic.com"}
_PARSER_SOURCE_DATE_FAIL_OPEN_STATUS_CODES = {
    "http_403",
    "http_408",
    "http_429",
    "http_500",
    "http_502",
    "http_503",
    "http_504",
}

__all__ = [
    "_collect_all_items",
    "_collect_parser_autopublish_candidates",
    "_items_for_auto_publish_with_stats",
    "_items_for_auto_publish",
    "_ingest_horizon_days",
    "_ingest_fetch_rssapp_items_with_stats",
    "_ingest_fetch_github_items_with_stats",
    "_ingest_fetch_hf_items_with_stats",
    "_ingest_fetch_websites_parser_items_with_stats",
    "_autopublish_items_from_ingestion_cache",
    "_get_auto_publish_from_cache",
    "_is_reddit_item",
    "_source_bucket_for_item",
    "_autopublish_signal_allowlist",
    "_autopublish_signal_source_allowlist",
    "_autopublish_signal_source",
    "_is_signal_filter_source_enabled",
    "_signal_score",
    "_prioritize_items_by_signal",
]


# ---------------------------------------------------------------------------
# Lazy imports for functions that remain in bot_helpers (circular dep guard)
# ---------------------------------------------------------------------------

def _lazy_websites_rss_urls():
    from bot_helpers import _websites_rss_urls as _f
    return _f()


def _lazy_normalize_parser_autopublish_marker(value):
    from bot_helpers import _normalize_parser_autopublish_marker as _f
    return _f(value)


def _lazy_filter_parser_sources_by_allowlist(sources, allowlist):
    from bot_helpers import _filter_parser_sources_by_allowlist as _f
    return _f(sources, allowlist)


def _lazy_parser_source_autopublish_marker(source):
    from bot_helpers import _parser_source_autopublish_marker as _f
    return _f(source)


def _lazy_is_parser_autopublish_allowed(item, allowlist):
    from bot_helpers import _is_parser_autopublish_allowed as _f
    return _f(item, allowlist)


def _lazy_is_parser_core_source(item, allowlist):
    from bot_helpers import _is_parser_core_source as _f
    return _f(item, allowlist)


def _lazy_parser_pub_date_needs_source_verification(item):
    from bot_helpers import _parser_pub_date_needs_source_verification as _f
    return _f(item)


def _lazy_resolve_source_publication_ts_from_page(link):
    from bot_helpers import _resolve_source_publication_ts_from_page as _f
    return _f(link)


def _lazy_apply_verified_pub_date(item, ts, source):
    from bot_helpers import _apply_verified_pub_date as _f
    return _f(item, ts, source)


def _lazy_should_fail_open_websites_source_date(link, feed_ts, cutoff_ts):
    from bot_helpers import _should_fail_open_websites_source_date as _f
    return _f(link, feed_ts, cutoff_ts)


def _parser_source_date_host(link: str) -> str:
    try:
        host = (urlsplit((link or "").strip()).hostname or "").strip().lower()
    except Exception:
        return ""
    return host[4:] if host.startswith("www.") else host


def _should_fail_open_parser_source_date(link: str, feed_ts: float, cutoff_ts: float, source_kind: str) -> bool:
    if feed_ts <= 0 or feed_ts < cutoff_ts:
        return False
    if _parser_source_date_host(link) not in _PARSER_SOURCE_DATE_FAIL_OPEN_HOSTS:
        return False
    kind = (source_kind or "").strip().lower()
    if not kind:
        return False
    return kind.startswith("error:") or kind in _PARSER_SOURCE_DATE_FAIL_OPEN_STATUS_CODES


def _load_seeded_parser_markers_state() -> dict[str, float]:
    raw = get_runtime_state_json(_PARSER_AUTOPUBLISH_SEED_STATE_KEY, default={}) or {}
    markers_raw = raw
    if isinstance(raw, dict) and isinstance(raw.get("markers"), dict):
        markers_raw = raw.get("markers") or {}
    if isinstance(raw, dict) and isinstance(raw.get("known_sources"), list):
        out = {}
        for marker in raw.get("known_sources") or []:
            token = (marker or "").strip()
            if token:
                out[token] = 0.0
        return out
    if isinstance(markers_raw, list):
        out = {}
        for marker in markers_raw:
            token = (marker or "").strip()
            if token:
                out[token] = 0.0
        return out
    if not isinstance(markers_raw, dict):
        return {}
    out: dict[str, float] = {}
    for marker, ts in markers_raw.items():
        token = (marker or "").strip()
        if not token:
            continue
        try:
            out[token] = float(ts or 0.0)
        except Exception:
            out[token] = 0.0
    return out


def _save_seeded_parser_markers_state(markers: dict[str, float]) -> None:
    if not isinstance(markers, dict):
        markers = {}
    ranked = sorted(
        ((k, float(v or 0.0)) for k, v in markers.items() if (k or "").strip()),
        key=lambda row: row[1],
        reverse=True,
    )[: max(32, int(_PARSER_AUTOPUBLISH_SEED_STATE_MAX_MARKERS))]
    payload = {
        "version": 1,
        "updated_at": time.time(),
        "markers": {k: float(ts) for k, ts in ranked},
    }
    set_runtime_state_json(_PARSER_AUTOPUBLISH_SEED_STATE_KEY, payload)


def _seed_new_parser_source_items(
    parser_candidates: list,
    parser_sources_scope: list,
    stats: dict,
    audit_events: list,
) -> list:
    if not PARSER_AUTOPUBLISH_SEED_NEW_SOURCES:
        return parser_candidates
    try:
        known_markers = _load_seeded_parser_markers_state()
    except Exception as e:
        logger.warning("parser source seed: failed to load state: %s", e)
        known_markers = {}
    known_marker_set = set(known_markers.keys())
    now_ts = time.time()

    scope_markers: set[str] = set()
    for source in parser_sources_scope or []:
        marker = ""
        if isinstance(source, dict):
            marker = _lazy_parser_source_autopublish_marker(source)
        else:
            marker = _lazy_normalize_parser_autopublish_marker(str(source))
        token = (marker or "").strip()
        if token:
            scope_markers.add(token)

    candidate_markers: set[str] = set()
    for candidate in parser_candidates or []:
        token = _lazy_normalize_parser_autopublish_marker(getattr(candidate, "feed_url", None) or "")
        if token:
            candidate_markers.add(token)

    discovered_markers = {m for m in (scope_markers | candidate_markers) if m and m not in known_marker_set}
    if not discovered_markers:
        return parser_candidates

    stats["parser_seeded_new_sources"] += len(discovered_markers)
    seeded_keys: set[str] = set()
    kept_candidates = []
    for candidate in parser_candidates or []:
        marker = _lazy_normalize_parser_autopublish_marker(getattr(candidate, "feed_url", None) or "")
        if marker not in discovered_markers:
            kept_candidates.append(candidate)
            continue
        dedupe_key = (
            getattr(candidate, "dedupe_key", None)
            or _normalize_link_for_dedupe(getattr(candidate, "link", "") or "")
            or ""
        ).strip()
        if dedupe_key and dedupe_key not in seeded_keys:
            try:
                if not is_seen(dedupe_key) and not is_already_published(dedupe_key):
                    mark_seen(dedupe_key)
            except Exception as e:
                logger.warning("parser source seed: mark_seen failed for %s: %s", dedupe_key[:80], e)
            seeded_keys.add(dedupe_key)
        stats["parser_seeded_new_source_items"] += 1
        audit_events.append({
            "event": "parser_seeded_new_source",
            "source": "parser",
            "title": getattr(candidate, "title", "") or "",
            "link": getattr(candidate, "link", "") or "",
            "reason": f"new_source:{marker or 'unknown'}",
            "feed_url": getattr(candidate, "feed_url", "") or "",
            "pub_date": getattr(candidate, "pub_date", "") or "",
            "dedupe_key": getattr(candidate, "dedupe_key", "") or "",
        })

    for marker in scope_markers | candidate_markers:
        if marker:
            known_markers[marker] = now_ts
    try:
        _save_seeded_parser_markers_state(known_markers)
    except Exception as e:
        logger.warning("parser source seed: failed to save state: %s", e)
    return kept_candidates


# ---------------------------------------------------------------------------
# Extracted functions
# ---------------------------------------------------------------------------

def _collect_all_items(
    *,
    include_github_changelog: bool = True,
    enrich_hf_commit: bool = True,
    parser_fetch_og: bool = True,
) -> list:
    """Все источники (RSS + GitHub + HF Hub + Website parser), дедуп по ключу. При дубликате оставляем запись с более новой датой."""
    by_key = {}

    def _merge_items(items: list) -> None:
        for i in items or []:
            ts = _pub_date_to_ts(i.pub_date)
            if i.dedupe_key not in by_key or ts > _pub_date_to_ts(getattr(by_key[i.dedupe_key], "pub_date", None)):
                by_key[i.dedupe_key] = i

    def _collect_rss_items() -> list:
        out = []
        releasebot_url = RSS_URL if RELEASEBOT_ENABLED else ""
        rss_urls = [releasebot_url]
        if X_RSSAPP_ENABLED and RSS_URL_X:
            rss_urls.append(RSS_URL_X)
        if WEBSITES_RSS_ENABLED:
            rss_urls.extend(_lazy_websites_rss_urls())
        for url in rss_urls:
            if not url:
                continue
            try:
                out.extend(fetch_feed(url))
            except Exception as e:
                logger.warning("Фид %s: ошибка при загрузке — %s", url[:50], e)
        return out

    fetch_tasks = {}
    with ThreadPoolExecutor(max_workers=5) as pool:
        fetch_tasks[pool.submit(_collect_rss_items)] = "rss"
        fetch_tasks[pool.submit(get_all_github_release_items, include_changelog=include_github_changelog)] = "github"
        fetch_tasks[pool.submit(get_all_hf_hub_items, enrich_commit=enrich_hf_commit)] = "hf"
        fetch_tasks[pool.submit(get_all_parser_items, fetch_og=parser_fetch_og)] = "parser"
        if not X_RSSAPP_ENABLED:
            fetch_tasks[pool.submit(get_all_x_items)] = "x"
        for future in as_completed(fetch_tasks):
            source = fetch_tasks[future]
            try:
                _merge_items(future.result() or [])
            except Exception as e:
                if source == "github":
                    logger.warning("GitHub releases: ошибка при загрузке — %s", e)
                elif source == "hf":
                    logger.warning("Hugging Face updates: ошибка при загрузке — %s", e)
                elif source == "parser":
                    logger.warning("Website parser: ошибка при загрузке — %s", e)
                elif source == "x":
                    logger.warning("X parser (Nitter): ошибка при загрузке — %s", e)
                else:
                    logger.warning("RSS сбор: ошибка — %s", e)
    out = list(by_key.values())
    out.sort(key=lambda x: _pub_date_to_ts(x.pub_date), reverse=True)
    return out


def _collect_parser_autopublish_candidates(
    parser_cutoff_ts: float,
    cutoff_ts: float,
) -> tuple[list, dict, list]:
    """Collect parser autopublish candidates with date verification. Returns (candidates, stats, audit_events)."""
    parser_stats = {
        "parser_candidates_total": 0,
        "parser_dropped_allowlist": 0,
        "parser_dropped_source_date_missing": 0,
        "parser_dropped_source_date_budget": 0,
        "parser_dropped_age": 0,
        "parser_dropped_limit": 0,
        "parser_seeded_new_source_items": 0,
        "parser_seeded_new_sources": 0,
        "parser_selected": 0,
        "parser_source_date_checks": 0,
    }
    audit_events = []
    parser_allowlist = [s for s in (PARSER_AUTOPUBLISH_ALLOWLIST or []) if (s or "").strip()]
    if not parser_allowlist:
        return [], parser_stats, audit_events
    parser_sources_scope = _lazy_filter_parser_sources_by_allowlist(get_parser_sources(), parser_allowlist)
    try:
        if parser_sources_scope:
            parser_all = list(
                get_all_parser_items(fetch_og=True, sources_override=parser_sources_scope) or []
            )
        else:
            parser_all = list(get_all_parser_items() or [])
    except TypeError:
        parser_all = list(get_all_parser_items() or [])
    parser_stats["parser_candidates_total"] = len(parser_all)
    parser_candidates = []
    extra_to_mod = bool(PARSER_EXTRA_TO_MOD_ENABLED and "*" in [s.strip() for s in parser_allowlist if (s or "").strip()])
    source_date_checks_total = 0
    source_date_checks_by_feed: dict[str, int] = {}

    def _make_audit(event_name: str, item, reason: str) -> dict:
        return {
            "event": event_name, "source": "parser",
            "title": getattr(item, "title", "") or "",
            "link": getattr(item, "link", "") or "",
            "reason": reason,
            "feed_url": getattr(item, "feed_url", "") or "",
            "pub_date": getattr(item, "pub_date", "") or "",
            "dedupe_key": getattr(item, "dedupe_key", "") or "",
        }

    for i in parser_all:
        if not _lazy_is_parser_autopublish_allowed(i, parser_allowlist):
            parser_stats["parser_dropped_allowlist"] += 1
            audit_events.append(_make_audit("parser_dropped_allowlist", i, "allowlist"))
            continue
        if extra_to_mod and not _lazy_is_parser_core_source(i, parser_allowlist):
            continue
        feed_marker = _lazy_normalize_parser_autopublish_marker(getattr(i, "feed_url", None) or "")
        pre_ts = _pub_date_to_ts(i.pub_date)
        pre_src = (getattr(i, "pub_date_source", None) or "").strip().lower()
        if pre_ts > 0 and pre_ts < parser_cutoff_ts and pre_src == "url_path":
            parser_stats["parser_dropped_age"] += 1
            audit_events.append(_make_audit("parser_dropped_age", i, "age_precheck"))
            continue
        if PARSER_SOURCE_DATE_STRICT and SOURCE_DATE_CHECK_ENABLED and _lazy_parser_pub_date_needs_source_verification(i):
            checks_for_source = source_date_checks_by_feed.get(feed_marker, 0)
            if (
                source_date_checks_total >= PARSER_SOURCE_DATE_MAX_CHECKS_TOTAL
                or checks_for_source >= PARSER_SOURCE_DATE_MAX_CHECKS_PER_SOURCE
            ):
                parser_stats["parser_dropped_source_date_budget"] += 1
                audit_events.append(_make_audit("parser_dropped_source_date_budget", i, "source_date_budget"))
                continue
            source_date_checks_total += 1
            source_date_checks_by_feed[feed_marker] = checks_for_source + 1
            parser_stats["parser_source_date_checks"] += 1
            source_ts, source_kind = _lazy_resolve_source_publication_ts_from_page(i.link)
            if source_ts <= 0:
                if _should_fail_open_parser_source_date(i.link, pre_ts, parser_cutoff_ts, source_kind):
                    logger.warning(
                        "Parser source-date fail-open host=%s source=%s link=%s kind=%s",
                        _parser_source_date_host(i.link),
                        feed_marker,
                        (getattr(i, "link", "") or "")[:180],
                        source_kind,
                    )
                    source_ts = pre_ts
                    source_kind = "feed_fail_open"
                else:
                    parser_stats["parser_dropped_source_date_missing"] += 1
                    audit_events.append(_make_audit("parser_dropped_source_date_missing", i, "source_date_missing"))
                    continue
            _lazy_apply_verified_pub_date(i, source_ts, f"source_page:{source_kind}")
        candidate_ts = _pub_date_to_ts(i.pub_date)
        if candidate_ts <= 0:
            parser_stats["parser_dropped_source_date_missing"] += 1
            audit_events.append(_make_audit("parser_dropped_source_date_missing", i, "candidate_ts_missing"))
            continue
        if candidate_ts < parser_cutoff_ts:
            parser_stats["parser_dropped_age"] += 1
            audit_events.append(_make_audit("parser_dropped_age", i, "age"))
            continue
        parser_candidates.append(i)

    parser_candidates = _seed_new_parser_source_items(
        parser_candidates,
        parser_sources_scope,
        parser_stats,
        audit_events,
    )

    parser_candidates.sort(key=lambda x: _pub_date_to_ts(x.pub_date), reverse=True)
    parser_limit = max(0, int(PARSER_AUTOPUBLISH_MAX_PER_RUN))
    processed_cache: dict[str, bool] = {}

    def _is_already_processed(candidate: RssItem) -> bool:
        dedupe_key = (
            getattr(candidate, "dedupe_key", None)
            or _normalize_link_for_dedupe(getattr(candidate, "link", "") or "")
            or ""
        ).strip()
        if not dedupe_key:
            return False
        cached = processed_cache.get(dedupe_key)
        if cached is not None:
            return cached
        seen_or_published = bool(is_seen(dedupe_key) or is_already_published(dedupe_key))
        processed_cache[dedupe_key] = seen_or_published
        return seen_or_published

    parser_quota_candidates = [i for i in parser_candidates if not _is_already_processed(i)]

    if parser_limit <= 0:
        for i in parser_quota_candidates:
            audit_events.append(_make_audit("parser_dropped_limit", i, "limit=0"))
        parser_stats["parser_dropped_limit"] += len(parser_quota_candidates)
        parser_candidates = []
    elif len(parser_quota_candidates) > parser_limit:
        for i in parser_quota_candidates[parser_limit:]:
            audit_events.append(_make_audit("parser_dropped_limit", i, "limit"))
        parser_stats["parser_dropped_limit"] += len(parser_quota_candidates) - parser_limit
        parser_candidates = parser_quota_candidates[:parser_limit]
    else:
        parser_candidates = parser_quota_candidates
    parser_stats["parser_selected"] = len(parser_candidates)
    return parser_candidates, parser_stats, audit_events


def _items_for_auto_publish_with_stats(lookback_days: Optional[int] = None) -> tuple[list, dict]:
    """Кандидаты автопубликации + статистика отсеивания (возраст и parser safe-mode)."""
    days = int(lookback_days if lookback_days is not None else AUTOPUBLISH_MAX_AGE_DAYS)
    days = max(1, days)
    by_key = {}
    source_counts = {"rss": 0, "github": 0, "hf": 0, "parser": 0}
    parser_stats = {
        "parser_candidates_total": 0,
        "parser_dropped_allowlist": 0,
        "parser_dropped_source_date_missing": 0,
        "parser_dropped_source_date_budget": 0,
        "parser_dropped_age": 0,
        "parser_dropped_limit": 0,
        "parser_seeded_new_source_items": 0,
        "parser_seeded_new_sources": 0,
        "parser_selected": 0,
        "parser_source_date_checks": 0,
        "websites_dropped_source_date_missing": 0,
        "websites_dropped_source_date_old": 0,
        "websites_dropped_source_date_budget": 0,
        "websites_source_date_fail_open": 0,
    }
    audit_events = []
    now_ts = time.time()
    cutoff_ts = now_ts - (days * 86400)
    releasebot_url = RSS_URL if RELEASEBOT_ENABLED else ""
    websites_urls = (
        _lazy_websites_rss_urls()
        if (WEBSITES_RSS_ENABLED and WEBSITES_RSS_AUTOPUBLISH_ENABLED)
        else []
    )
    websites_feed_norms = {
        _normalize_feed_marker(u)
        for u in websites_urls
        if (u or "").strip()
    }
    for url in [releasebot_url, *websites_urls]:
        if not url:
            continue
        is_websites_feed = bool(
            websites_feed_norms and _normalize_feed_marker(url) in websites_feed_norms
        )
        try:
            feed_items = list(fetch_feed(url) or [])
            feed_items.sort(key=lambda x: _pub_date_to_ts(getattr(x, "pub_date", None)), reverse=True)
            for idx, i in enumerate(feed_items):
                if is_websites_feed and SOURCE_DATE_CHECK_ENABLED:
                    if idx >= max(1, int(WEBSITES_SOURCE_DATE_MAX_PER_FEED)):
                        parser_stats["websites_dropped_source_date_budget"] += 1
                        continue
                    source_ts, source_kind = _lazy_resolve_source_publication_ts_from_page(i.link)
                    if source_ts <= 0:
                        feed_ts = _pub_date_to_ts(i.pub_date)
                        if _lazy_should_fail_open_websites_source_date(i.link, feed_ts, cutoff_ts):
                            parser_stats["websites_source_date_fail_open"] += 1
                        else:
                            parser_stats["websites_dropped_source_date_missing"] += 1
                            continue
                    if source_ts > 0 and source_ts < cutoff_ts:
                        parser_stats["websites_dropped_source_date_old"] += 1
                        continue
                    if source_ts > 0:
                        _lazy_apply_verified_pub_date(i, source_ts, f"source_page:{source_kind}")
                ts = _pub_date_to_ts(i.pub_date)
                if i.dedupe_key not in by_key or ts > _pub_date_to_ts(getattr(by_key[i.dedupe_key], "pub_date", None)):
                    by_key[i.dedupe_key] = i
                    source_counts["rss"] += 1
        except Exception as e:
            logger.warning("Фид автопостинга %s: ошибка — %s", url[:50], e)
    try:
        for i in get_all_github_release_items():
            ts = _pub_date_to_ts(i.pub_date)
            if i.dedupe_key not in by_key or ts > _pub_date_to_ts(getattr(by_key[i.dedupe_key], "pub_date", None)):
                by_key[i.dedupe_key] = i
                source_counts["github"] += 1
    except Exception as e:
        logger.warning("GitHub releases для автопостинга: ошибка — %s", e)
    try:
        for i in get_all_hf_hub_items():
            ts = _pub_date_to_ts(i.pub_date)
            if i.dedupe_key not in by_key or ts > _pub_date_to_ts(getattr(by_key[i.dedupe_key], "pub_date", None)):
                by_key[i.dedupe_key] = i
                source_counts["hf"] += 1
    except Exception as e:
        logger.warning("Hugging Face updates для автопостинга: ошибка — %s", e)
    if PARSER_AUTOPUBLISH_ENABLED:
        try:
            parser_cutoff_ts = max(
                cutoff_ts,
                now_ts - (max(1, int(PARSER_AUTOPUBLISH_MAX_AGE_HOURS)) * 3600),
            )
            parser_candidates, p_stats, p_audit = _collect_parser_autopublish_candidates(
                parser_cutoff_ts, cutoff_ts,
            )
            parser_stats.update(p_stats)
            audit_events.extend(p_audit)
            for i in parser_candidates:
                ts = _pub_date_to_ts(i.pub_date)
                if i.dedupe_key not in by_key or ts > _pub_date_to_ts(
                    getattr(by_key[i.dedupe_key], "pub_date", None)
                ):
                    by_key[i.dedupe_key] = i
                    source_counts["parser"] += 1
        except Exception as e:
            logger.warning("Website parser для автопостинга: ошибка — %s", e)
    out_all = list(by_key.values())
    out_all.sort(key=lambda x: _pub_date_to_ts(x.pub_date), reverse=True)
    out = [i for i in out_all if _pub_date_to_ts(i.pub_date) >= cutoff_ts]
    stats = {
        "lookback_days": days,
        "candidates_total": len(out_all),
        "source_rss": source_counts["rss"],
        "source_github": source_counts["github"],
        "source_hf": source_counts["hf"],
        "source_parser": source_counts["parser"],
        "parser_autopublish_enabled": 1 if PARSER_AUTOPUBLISH_ENABLED else 0,
        "parser_candidates_total": parser_stats["parser_candidates_total"],
        "parser_dropped_allowlist": parser_stats["parser_dropped_allowlist"],
        "parser_dropped_source_date_missing": parser_stats["parser_dropped_source_date_missing"],
        "parser_dropped_source_date_budget": parser_stats["parser_dropped_source_date_budget"],
        "parser_source_date_checks": parser_stats["parser_source_date_checks"],
        "parser_dropped_age": parser_stats["parser_dropped_age"],
        "parser_dropped_limit": parser_stats["parser_dropped_limit"],
        "parser_seeded_new_source_items": parser_stats["parser_seeded_new_source_items"],
        "parser_seeded_new_sources": parser_stats["parser_seeded_new_sources"],
        "parser_selected": parser_stats["parser_selected"],
        "websites_dropped_source_date_missing": parser_stats["websites_dropped_source_date_missing"],
        "websites_dropped_source_date_old": parser_stats["websites_dropped_source_date_old"],
        "websites_dropped_source_date_budget": parser_stats["websites_dropped_source_date_budget"],
        "websites_source_date_fail_open": parser_stats["websites_source_date_fail_open"],
        "dropped_auto_age": max(0, len(out_all) - len(out)),
    }
    if audit_events:
        try:
            record_event_audit_batch(audit_events)
        except Exception as e:
            logger.warning("record_event_audit_batch: %s", e)
    return out, stats


def _items_for_auto_publish() -> list:
    """Источники автопубликации: Releasebot + AI Feed Relay Websites + GitHub + HF Hub (+ optional parser safe-mode)."""
    items, _stats = _items_for_auto_publish_with_stats()
    return items


def _ingest_horizon_days() -> int:
    return max(1, max(int(BACKFILL_GRACE_MAX_DAYS or 1), int(AUTOPUBLISH_MAX_AGE_DAYS or 1)))


def _ingest_fetch_rssapp_items_with_stats(lookback_days: int) -> tuple[list, dict]:
    days = max(1, int(lookback_days or 1))
    cutoff_ts = time.time() - (days * 86400)
    by_key = {}
    stats = {
        "source_rss": 0,
        "source_x_nitter": 0,
        "websites_dropped_source_date_missing": 0,
        "websites_dropped_source_date_old": 0,
        "websites_dropped_source_date_budget": 0,
        "websites_source_date_fail_open": 0,
    }

    releasebot_url = RSS_URL if RELEASEBOT_ENABLED else ""
    rss_urls = [releasebot_url]
    # X RSS поток можно держать только в модерации (без автопоста) через X_RSSAPP_AUTOPUBLISH_ENABLED=0.
    if X_RSSAPP_ENABLED and X_RSSAPP_AUTOPUBLISH_ENABLED and RSS_URL_X:
        rss_urls.append(RSS_URL_X)

    websites_urls = (
        _lazy_websites_rss_urls()
        if (WEBSITES_RSS_ENABLED and WEBSITES_RSS_AUTOPUBLISH_ENABLED)
        else []
    )
    rss_urls.extend(websites_urls)
    websites_feed_norms = {_normalize_feed_marker(u) for u in websites_urls if (u or "").strip()}

    feed_items_by_url: dict[str, list] = {}
    targets = [u for u in rss_urls if (u or "").strip()]
    if targets:
        max_workers = min(8, max(1, len(targets)))
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futures = {pool.submit(fetch_feed, url): url for url in targets}
            for future in as_completed(futures):
                url = futures[future]
                try:
                    feed_items_by_url[url] = list(future.result() or [])
                except Exception as e:
                    logger.warning("Ingest rssapp: feed %s error: %s", url[:100], e)
                    feed_items_by_url[url] = []
                    try:
                        record_fetch_incident("ingest_rssapp_error", url[:120], str(e)[:200])
                    except Exception:
                        pass

    for url in targets:
        is_websites_feed = bool(
            websites_feed_norms and _normalize_feed_marker(url) in websites_feed_norms
        )
        feed_items = list(feed_items_by_url.get(url) or [])
        feed_items.sort(key=lambda x: _pub_date_to_ts(getattr(x, "pub_date", None)), reverse=True)
        for idx, item in enumerate(feed_items):
            if is_websites_feed and SOURCE_DATE_CHECK_ENABLED:
                if idx >= max(1, int(WEBSITES_SOURCE_DATE_MAX_PER_FEED)):
                    stats["websites_dropped_source_date_budget"] += 1
                    continue
                source_ts, source_kind = _lazy_resolve_source_publication_ts_from_page(item.link)
                if source_ts <= 0:
                    feed_ts = _pub_date_to_ts(item.pub_date)
                    if _lazy_should_fail_open_websites_source_date(item.link, feed_ts, cutoff_ts):
                        stats["websites_source_date_fail_open"] += 1
                    else:
                        stats["websites_dropped_source_date_missing"] += 1
                        continue
                if source_ts > 0 and source_ts < cutoff_ts:
                    stats["websites_dropped_source_date_old"] += 1
                    continue
                if source_ts > 0:
                    _lazy_apply_verified_pub_date(item, source_ts, f"source_page:{source_kind}")

            ts = _pub_date_to_ts(item.pub_date)
            prev = by_key.get(item.dedupe_key)
            if prev is None or ts > _pub_date_to_ts(getattr(prev, "pub_date", None)):
                by_key[item.dedupe_key] = item
                stats["source_rss"] += 1

    if X_RSSAPP_ENABLED and X_RSSAPP_MERGE_NITTER_ENABLED:
        try:
            for item in get_all_x_items():
                ts = _pub_date_to_ts(getattr(item, "pub_date", None))
                prev = by_key.get(item.dedupe_key)
                if prev is None or ts > _pub_date_to_ts(getattr(prev, "pub_date", None)):
                    by_key[item.dedupe_key] = item
                    stats["source_x_nitter"] += 1
        except Exception as e:
            logger.warning("Ingest rssapp: nitter merge error: %s", e)

    out = list(by_key.values())
    out.sort(key=lambda x: _pub_date_to_ts(x.pub_date), reverse=True)
    return out, stats


def _ingest_fetch_github_items_with_stats() -> tuple[list, dict]:
    by_key = {}
    stats = {"source_github": 0}
    try:
        try:
            raw_items = get_all_github_release_items(include_changelog=False)
        except TypeError:
            raw_items = get_all_github_release_items()
        for item in raw_items:
            ts = _pub_date_to_ts(item.pub_date)
            prev = by_key.get(item.dedupe_key)
            if prev is None or ts > _pub_date_to_ts(getattr(prev, "pub_date", None)):
                by_key[item.dedupe_key] = item
                stats["source_github"] += 1
    except Exception as e:
        logger.warning("Ingest github: %s", e)
        try:
            record_fetch_incident("ingest_github_error", "github", str(e)[:200])
        except Exception:
            pass
    out = list(by_key.values())
    out.sort(key=lambda x: _pub_date_to_ts(x.pub_date), reverse=True)
    return out, stats


def _ingest_fetch_hf_items_with_stats() -> tuple[list, dict]:
    by_key = {}
    stats = {"source_hf": 0}
    try:
        for item in get_all_hf_hub_items():
            ts = _pub_date_to_ts(item.pub_date)
            prev = by_key.get(item.dedupe_key)
            if prev is None or ts > _pub_date_to_ts(getattr(prev, "pub_date", None)):
                by_key[item.dedupe_key] = item
                stats["source_hf"] += 1
    except Exception as e:
        logger.warning("Ingest hf: %s", e)
        try:
            record_fetch_incident("ingest_hf_error", "hf", str(e)[:200])
        except Exception:
            pass
    out = list(by_key.values())
    out.sort(key=lambda x: _pub_date_to_ts(x.pub_date), reverse=True)
    return out, stats


def _ingest_fetch_websites_parser_items_with_stats(lookback_days: int) -> tuple[list, dict]:
    days = max(1, int(lookback_days or 1))
    now_ts = time.time()
    cutoff_ts = now_ts - (days * 86400)
    stats = {
        "source_parser": 0,
        "parser_candidates_total": 0,
        "parser_dropped_allowlist": 0,
        "parser_dropped_source_date_missing": 0,
        "parser_dropped_source_date_budget": 0,
        "parser_dropped_age": 0,
        "parser_dropped_limit": 0,
        "parser_seeded_new_source_items": 0,
        "parser_seeded_new_sources": 0,
        "parser_selected": 0,
        "parser_source_date_checks": 0,
    }
    if not PARSER_AUTOPUBLISH_ENABLED:
        return [], stats

    parser_allowlist = [s for s in (PARSER_AUTOPUBLISH_ALLOWLIST or []) if (s or "").strip()]
    if not parser_allowlist:
        return [], stats

    audit_events = []
    try:
        parser_sources_scope = _lazy_filter_parser_sources_by_allowlist(get_parser_sources(), parser_allowlist)
        try:
            if parser_sources_scope:
                parser_all = list(
                    get_all_parser_items(fetch_og=False, sources_override=parser_sources_scope) or []
                )
            else:
                parser_all = list(get_all_parser_items(fetch_og=False) or [])
        except TypeError:
            parser_all = list(get_all_parser_items() or [])
    except Exception as e:
        logger.warning("Ingest websites_parser: load error: %s", e)
        try:
            record_fetch_incident("ingest_parser_error", "parser", str(e)[:200])
        except Exception:
            pass
        return [], stats

    stats["parser_candidates_total"] = len(parser_all)
    parser_cutoff_ts = max(
        cutoff_ts,
        now_ts - (max(1, int(PARSER_AUTOPUBLISH_MAX_AGE_HOURS)) * 3600),
    )
    parser_candidates = []
    extra_to_mod = bool(
        PARSER_EXTRA_TO_MOD_ENABLED and "*" in [s.strip() for s in parser_allowlist if (s or "").strip()]
    )
    source_date_checks_total = 0
    source_date_checks_by_feed: dict[str, int] = {}

    for item in parser_all:
        if not _lazy_is_parser_autopublish_allowed(item, parser_allowlist):
            stats["parser_dropped_allowlist"] += 1
            audit_events.append({
                "event": "parser_dropped_allowlist",
                "source": "parser",
                "title": getattr(item, "title", "") or "",
                "link": getattr(item, "link", "") or "",
                "reason": "allowlist",
                "feed_url": getattr(item, "feed_url", "") or "",
                "pub_date": getattr(item, "pub_date", "") or "",
                "dedupe_key": getattr(item, "dedupe_key", "") or "",
            })
            continue

        if extra_to_mod and not _lazy_is_parser_core_source(item, parser_allowlist):
            continue

        feed_marker = _lazy_normalize_parser_autopublish_marker(getattr(item, "feed_url", None) or "")
        pre_ts = _pub_date_to_ts(item.pub_date)
        pre_src = (getattr(item, "pub_date_source", None) or "").strip().lower()
        if pre_ts > 0 and pre_ts < parser_cutoff_ts and pre_src == "url_path":
            stats["parser_dropped_age"] += 1
            audit_events.append({
                "event": "parser_dropped_age",
                "source": "parser",
                "title": getattr(item, "title", "") or "",
                "link": getattr(item, "link", "") or "",
                "reason": "age_precheck",
                "feed_url": getattr(item, "feed_url", "") or "",
                "pub_date": getattr(item, "pub_date", "") or "",
                "dedupe_key": getattr(item, "dedupe_key", "") or "",
            })
            continue

        if PARSER_SOURCE_DATE_STRICT and SOURCE_DATE_CHECK_ENABLED and _lazy_parser_pub_date_needs_source_verification(item):
            checks_for_source = source_date_checks_by_feed.get(feed_marker, 0)
            if (
                source_date_checks_total >= PARSER_SOURCE_DATE_MAX_CHECKS_TOTAL
                or checks_for_source >= PARSER_SOURCE_DATE_MAX_CHECKS_PER_SOURCE
            ):
                stats["parser_dropped_source_date_budget"] += 1
                audit_events.append({
                    "event": "parser_dropped_source_date_budget",
                    "source": "parser",
                    "title": getattr(item, "title", "") or "",
                    "link": getattr(item, "link", "") or "",
                    "reason": "source_date_budget",
                    "feed_url": getattr(item, "feed_url", "") or "",
                    "pub_date": getattr(item, "pub_date", "") or "",
                    "dedupe_key": getattr(item, "dedupe_key", "") or "",
                })
                continue
            source_date_checks_total += 1
            source_date_checks_by_feed[feed_marker] = checks_for_source + 1
            stats["parser_source_date_checks"] += 1
            source_ts, source_kind = _lazy_resolve_source_publication_ts_from_page(item.link)
            if source_ts <= 0:
                if _should_fail_open_parser_source_date(item.link, pre_ts, parser_cutoff_ts, source_kind):
                    logger.warning(
                        "Parser source-date fail-open host=%s source=%s link=%s kind=%s",
                        _parser_source_date_host(item.link),
                        feed_marker,
                        (getattr(item, "link", "") or "")[:180],
                        source_kind,
                    )
                    source_ts = pre_ts
                    source_kind = "feed_fail_open"
                else:
                    stats["parser_dropped_source_date_missing"] += 1
                    audit_events.append({
                        "event": "parser_dropped_source_date_missing",
                        "source": "parser",
                        "title": getattr(item, "title", "") or "",
                        "link": getattr(item, "link", "") or "",
                        "reason": "source_date_missing",
                        "feed_url": getattr(item, "feed_url", "") or "",
                        "pub_date": getattr(item, "pub_date", "") or "",
                        "dedupe_key": getattr(item, "dedupe_key", "") or "",
                    })
                    continue
            _lazy_apply_verified_pub_date(item, source_ts, f"source_page:{source_kind}")

        candidate_ts = _pub_date_to_ts(item.pub_date)
        if candidate_ts <= 0:
            stats["parser_dropped_source_date_missing"] += 1
            audit_events.append({
                "event": "parser_dropped_source_date_missing",
                "source": "parser",
                "title": getattr(item, "title", "") or "",
                "link": getattr(item, "link", "") or "",
                "reason": "candidate_ts_missing",
                "feed_url": getattr(item, "feed_url", "") or "",
                "pub_date": getattr(item, "pub_date", "") or "",
                "dedupe_key": getattr(item, "dedupe_key", "") or "",
            })
            continue
        if candidate_ts < parser_cutoff_ts:
            stats["parser_dropped_age"] += 1
            audit_events.append({
                "event": "parser_dropped_age",
                "source": "parser",
                "title": getattr(item, "title", "") or "",
                "link": getattr(item, "link", "") or "",
                "reason": "age",
                "feed_url": getattr(item, "feed_url", "") or "",
                "pub_date": getattr(item, "pub_date", "") or "",
                "dedupe_key": getattr(item, "dedupe_key", "") or "",
            })
            continue
        parser_candidates.append(item)

    parser_candidates = _seed_new_parser_source_items(
        parser_candidates,
        parser_sources_scope,
        stats,
        audit_events,
    )

    parser_candidates.sort(key=lambda x: _pub_date_to_ts(x.pub_date), reverse=True)
    parser_limit = max(0, int(PARSER_AUTOPUBLISH_MAX_PER_RUN))
    processed_cache: dict[str, bool] = {}

    def _is_already_processed(candidate: RssItem) -> bool:
        dedupe_key = (
            getattr(candidate, "dedupe_key", None)
            or _normalize_link_for_dedupe(getattr(candidate, "link", "") or "")
            or ""
        ).strip()
        if not dedupe_key:
            return False
        cached = processed_cache.get(dedupe_key)
        if cached is not None:
            return cached
        seen_or_published = bool(is_seen(dedupe_key) or is_already_published(dedupe_key))
        processed_cache[dedupe_key] = seen_or_published
        return seen_or_published

    parser_quota_candidates = [i for i in parser_candidates if not _is_already_processed(i)]
    if parser_limit <= 0:
        stats["parser_dropped_limit"] += len(parser_quota_candidates)
        for item in parser_quota_candidates:
            audit_events.append({
                "event": "parser_dropped_limit",
                "source": "parser",
                "title": getattr(item, "title", "") or "",
                "link": getattr(item, "link", "") or "",
                "reason": "limit=0",
                "feed_url": getattr(item, "feed_url", "") or "",
                "pub_date": getattr(item, "pub_date", "") or "",
                "dedupe_key": getattr(item, "dedupe_key", "") or "",
            })
        parser_candidates = []
    elif len(parser_quota_candidates) > parser_limit:
        stats["parser_dropped_limit"] += len(parser_quota_candidates) - parser_limit
        for item in parser_quota_candidates[parser_limit:]:
            audit_events.append({
                "event": "parser_dropped_limit",
                "source": "parser",
                "title": getattr(item, "title", "") or "",
                "link": getattr(item, "link", "") or "",
                "reason": "limit",
                "feed_url": getattr(item, "feed_url", "") or "",
                "pub_date": getattr(item, "pub_date", "") or "",
                "dedupe_key": getattr(item, "dedupe_key", "") or "",
            })
        parser_candidates = parser_quota_candidates[:parser_limit]
    else:
        parser_candidates = parser_quota_candidates
    stats["parser_selected"] = len(parser_candidates)

    by_key = {}
    for item in parser_candidates:
        # Ограниченное OG-обогащение только для финальных кандидатов,
        # чтобы parser refresh не зависал на сотнях страниц.
        if not (getattr(item, "video_url", None) or getattr(item, "media_url", None) or getattr(item, "media_urls", None)):
            try:
                og = (fetch_og_image(getattr(item, "link", "") or "", timeout=5) or "").strip()
            except Exception:
                og = ""
            if og:
                item.media_url = og
                item.media_urls = [og]
        ts = _pub_date_to_ts(item.pub_date)
        prev = by_key.get(item.dedupe_key)
        if prev is None or ts > _pub_date_to_ts(getattr(prev, "pub_date", None)):
            by_key[item.dedupe_key] = item
            stats["source_parser"] += 1

    if audit_events:
        try:
            record_event_audit_batch(audit_events)
        except Exception as e:
            logger.warning("record_event_audit_batch: %s", e)

    out = list(by_key.values())
    out.sort(key=lambda x: _pub_date_to_ts(x.pub_date), reverse=True)
    return out, stats


def _autopublish_items_from_ingestion_cache(lookback_days: int) -> tuple[list, dict]:
    days = max(1, int(lookback_days or 1))
    cutoff_ts = time.time() - (days * 86400)
    by_key = {}
    source_counts = {"rss": 0, "github": 0, "hf": 0, "parser": 0}
    aggregate_stats = {
        "parser_dropped_allowlist": 0,
        "parser_dropped_source_date_missing": 0,
        "parser_dropped_source_date_budget": 0,
        "parser_source_date_checks": 0,
        "parser_dropped_age": 0,
        "parser_dropped_limit": 0,
        "parser_seeded_new_source_items": 0,
        "parser_seeded_new_sources": 0,
        "parser_selected": 0,
        "parser_candidates_total": 0,
        "websites_dropped_source_date_missing": 0,
        "websites_dropped_source_date_old": 0,
        "websites_dropped_source_date_budget": 0,
        "websites_source_date_fail_open": 0,
    }
    cache_meta = {}
    source_map = (
        ("rssapp", "rss"),
        ("github", "github"),
        ("hf", "hf"),
        ("websites_parser", "parser"),
    )
    now_ts = time.time()

    for source_key, bucket in source_map:
        payload = _INGESTION_CACHE.get(source_key) or {}
        items = list(payload.get("items") or [])
        src_stats = dict(payload.get("stats") or {})
        updated_at = float(payload.get("updated_at") or 0.0)
        age_s = int(max(0.0, now_ts - updated_at)) if updated_at > 0 else -1
        cache_meta[f"{source_key}_cache_items"] = len(items)
        cache_meta[f"{source_key}_cache_age_s"] = age_s
        cache_meta[f"{source_key}_cache_stale"] = 1 if (age_s >= 0 and age_s > INGEST_CACHE_STALE_SECONDS) else 0
        cache_meta[f"{source_key}_last_success"] = float(payload.get("last_success") or 0.0)

        for key in aggregate_stats:
            aggregate_stats[key] += int(src_stats.get(key, 0) or 0)

        for item in items:
            ts = _pub_date_to_ts(getattr(item, "pub_date", None))
            prev = by_key.get(item.dedupe_key)
            if prev is None or ts > _pub_date_to_ts(getattr(prev, "pub_date", None)):
                by_key[item.dedupe_key] = item
                source_counts[bucket] += 1

    out_all = list(by_key.values())
    out_all.sort(key=lambda x: _pub_date_to_ts(x.pub_date), reverse=True)
    out = [i for i in out_all if _pub_date_to_ts(i.pub_date) >= cutoff_ts]
    stats = {
        "lookback_days": days,
        "candidates_total": len(out_all),
        "source_rss": source_counts["rss"],
        "source_github": source_counts["github"],
        "source_hf": source_counts["hf"],
        "source_parser": source_counts["parser"],
        "parser_autopublish_enabled": 1 if PARSER_AUTOPUBLISH_ENABLED else 0,
        "dropped_auto_age": max(0, len(out_all) - len(out)),
    }
    stats.update(aggregate_stats)
    stats.update(cache_meta)
    return out, stats


def _get_auto_publish_from_cache(
    lookback_days: int,
    max_age_seconds: int = 300,
) -> Optional[tuple]:
    """Читает кэш, фильтрует по lookback_days. Возвращает (items, stats) или None при промахе/устаревании."""
    raw = _AUTO_PUBLISH_CACHE.get("data")
    if not raw:
        return None
    updated_at = raw.get("updated_at") or 0.0
    if time.time() - updated_at > max_age_seconds:
        return None
    items_all = raw.get("items") or []
    stats = dict(raw.get("stats") or {})
    cutoff_ts = time.time() - (max(1, lookback_days) * 86400)
    filtered = [i for i in items_all if _pub_date_to_ts(getattr(i, "pub_date", None)) >= cutoff_ts]
    stats["lookback_days"] = lookback_days
    stats["dropped_auto_age"] = max(0, len(items_all) - len(filtered))
    stats["candidates_total"] = len(filtered)
    return filtered, stats


def _is_reddit_item(item: RssItem) -> bool:
    feed_url = (getattr(item, "feed_url", None) or "").lower()
    link = (getattr(item, "link", None) or "").lower()
    return any(
        marker in feed_url or marker in link
        for marker in ("reddit.com", "redd.it", "v.redd.it", "i.redd.it")
    )


def _source_bucket_for_item(item: RssItem) -> str:
    link = (getattr(item, "link", None) or "").strip()
    if link.startswith(("http://", "https://")):
        try:
            p = urlsplit(link)
            host = (p.netloc or "").lower()
            if host.startswith("www."):
                host = host[4:]
            if host:
                return host
        except Exception:
            pass
    return _normalize_feed_marker(getattr(item, "feed_url", None) or "") or "unknown"


def _autopublish_signal_allowlist() -> set[str]:
    out = {(x or "").strip().lower() for x in (AUTOPUBLISH_SIGNAL_ALLOWLIST or []) if (x or "").strip()}
    return out or {"release", "lifehack", "statement"}


def _autopublish_signal_source_allowlist() -> set[str]:
    out = {(x or "").strip().lower() for x in (AUTOPUBLISH_SIGNAL_SOURCE_ALLOWLIST or []) if (x or "").strip()}
    return out or {"x"}


def _autopublish_signal_source(item: RssItem) -> str:
    feed_raw = (getattr(item, "feed_url", None) or "").strip()
    feed_norm = _normalize_feed_marker(feed_raw)
    if _is_releasebot_item(item):
        return "releasebot"
    if feed_raw.lower().startswith(("x:nitter:", "x:")):
        return "x"
    if feed_raw.lower().startswith("parser:"):
        return "websites_parser"
    if feed_raw.lower().startswith(("github:", "github_awesome:")):
        return "github"
    if feed_raw.lower().startswith("hf:"):
        return "hf"
    if _is_website_parser_source(feed_raw):
        return "websites_parser"
    x_rss_norm = _normalize_feed_marker(RSS_URL_X)
    if x_rss_norm and feed_norm == x_rss_norm:
        return "x"
    websites_norms = {_normalize_feed_marker(u) for u in _lazy_websites_rss_urls() if (u or "").strip()}
    if websites_norms and feed_norm in websites_norms:
        return "websites_rss"
    return "other"


def _is_signal_filter_source_enabled(item: RssItem) -> bool:
    src_group = (_autopublish_signal_source(item) or "").strip().lower()
    feed_raw = (getattr(item, "feed_url", None) or "").strip()
    feed_norm = _normalize_feed_marker(feed_raw)
    parser_norm = _lazy_normalize_parser_autopublish_marker(feed_raw)
    host = ""
    try:
        p = urlsplit(feed_raw)
        host = (p.netloc or "").strip().lower()
        if host.startswith("www."):
            host = host[4:]
    except Exception:
        host = ""
    allowed_sources = _autopublish_signal_source_allowlist()
    if "*" in allowed_sources:
        return True
    candidates = {
        src_group,
        feed_norm,
        parser_norm,
        feed_raw.lower(),
        host,
    }
    candidates = {c for c in candidates if c}
    for allow in allowed_sources:
        token = (allow or "").strip().lower()
        if not token:
            continue
        if token in candidates:
            return True
    return False


_SOURCE_WEIGHT: dict[str, int] = {
    "parser:openai_news": 10,
    "parser:claude_release_notes": 10,
    "parser:openai_codex_changelog": 10,
    "parser:qwen_news": 8,
    "parser:techcrunch_ai_feed": 7,
    "parser:ai_news_feed": 7,
    "parser:the_decoder_feed": 7,
    "parser:hf_blog_feed": 7,
    "parser:aws_ml_blog_feed": 7,
    "parser:azure_ai_blog_feed": 7,
    "parser:time_ai_feed": 6,
    "parser:wsj_ai_feed": 6,
    "parser:cnbc_ai_feed": 6,
    "parser:stability_news_feed": 6,
    "parser:windsurf_blog_feed": 6,
    "parser:midjourney_updates_feed": 6,
    "parser:replit_blog_feed": 6,
    "parser:github_blog_feed": 6,
}


def _source_weight(item: "RssItem") -> int:
    feed = (getattr(item, "feed_url", None) or "").strip().lower()
    for marker, weight in _SOURCE_WEIGHT.items():
        if marker in feed:
            return weight
    bucket = _source_bucket_for_item(item)
    if bucket == "github":
        return 6
    if bucket == "hf":
        return 5
    if bucket == "x":
        return 4
    if bucket == "websites_parser":
        return 7
    return 3


def _signal_score(tags: set[str]) -> int:
    score = 0
    if "release" in tags:
        score += 3
    if "statement" in tags:
        score += 2
    if "lifehack" in tags:
        score += 2
    if "research" in tags:
        score += 1
    return score


def _freshness_weight(pub_ts: float) -> float:
    if pub_ts <= 0:
        return 0.5
    age_hours = max(0, (time.time() - pub_ts) / 3600)
    if age_hours <= 1:
        return 2.0
    if age_hours <= 6:
        return 1.5
    if age_hours <= 24:
        return 1.0
    return 0.5


def _prioritize_items_by_signal(items: list[RssItem]) -> list[RssItem]:
    if not AUTOPUBLISH_SIGNAL_PRIORITY_ENABLED or len(items) <= 1:
        return items
    rows = []
    has_signal = False
    for idx, item in enumerate(items):
        tags, _ = classify_autopublish_signals(item)
        sig = _signal_score(tags)
        if _autopublish_signal_source(item) == "x":
            sig += 1
        pub_ts = _pub_date_to_ts(getattr(item, "pub_date", None))
        src_w = _source_weight(item)
        fresh_w = _freshness_weight(pub_ts)
        score = (src_w * fresh_w) + (sig * 3)
        reddit_score = getattr(item, "reddit_score", None)
        if isinstance(reddit_score, (int, float)) and reddit_score >= 500:
            score += 4
        if sig > 0 or src_w >= 7:
            has_signal = True
        rows.append((score, pub_ts, idx, item))
    if not has_signal:
        return items
    rows.sort(key=lambda r: (-r[0], -r[1], r[2]))
    return [r[3] for r in rows]
