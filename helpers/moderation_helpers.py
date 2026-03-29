# -*- coding: utf-8 -*-
"""Moderation / quality-gate helper functions extracted from bot_helpers."""

import asyncio
import hashlib
import logging
import re
import time
from datetime import datetime
from typing import Optional
from urllib.parse import urlsplit, urlunsplit
from zoneinfo import ZoneInfo

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, InputMediaPhoto
from telegram.ext import ContextTypes

from config import (
    AUTO_PUBLISH_REQUIRE_MEDIA,
    GITHUB_AWESOME_READY_CHAT_ID,
    GITHUB_READY_CHAT_ID,
    GITHUB_READY_CHAT_ID_RU,
    INGEST_CACHE_STALE_SECONDS,
    INGEST_TIMEOUT_GITHUB_SECONDS,
    INGEST_TIMEOUT_HF_SECONDS,
    INGEST_TIMEOUT_RSSAPP_SECONDS,
    INGEST_TIMEOUT_WEBSITES_PARSER_SECONDS,
    INGEST_TRIGGER_AUTOPUBLISH_ENABLED,
    INGEST_TRIGGER_AUTOPUBLISH_MIN_INTERVAL_SECONDS,
    INGEST_TRIGGER_AUTOPUBLISH_SOURCES,
    LLM_GATE_AI_RELEVANCE_CONFIDENCE_MIN,
    LLM_GATE_AI_RELEVANCE_ENABLED,
    LLM_GATE_AI_RELEVANCE_STRICT_FALLBACK,
    LLM_GATE_DUPLICATE_ENABLED,
    LLM_GATE_DUPLICATE_SIMILARITY,
    LLM_GATE_ENABLED,
    LLM_GATE_PROMO_CONFIDENCE_MIN,
    LLM_GATE_PROMO_ENABLED,
    LLM_RETRY_ATTEMPTS,
    LLM_RETRY_BACKOFF_SECONDS,
    MOD_CHAT_ID,
    MODERATION_MAX_AGE_DAYS,
    PARSER_AUTOPUBLISH_ALLOWLIST,
    PARSER_EXTRA_TO_MOD_ENABLED,
    PUBLISH_PAIR_MODE,
    QUALITY_REPORT_CHAT_ID,
    READY_CHAT_ID,
    READY_CHAT_ID_RU,
    REDDIT_MODERATION_MAX_AGE_DAYS,
    REJECTED_POSTS_CHAT_ID,
    RELEASEBOT_ENABLED,
    RSS_URL,
    RSS_URL_X,
    RU_TELEGRAPH_AUTOPUBLISH_ENABLED,
    RU_TELEGRAPH_REWRITE_ENABLED,
    RU_TRANSLATION_REQUIRED,
    TRANSLATION_FAIL_ALERT_THRESHOLD,
    TRANSLATION_FAIL_ALERT_WINDOW_MINUTES,
    WEBSITES_RSS_URL,
    WEBSITES_RSS_URLS,
    X_RSSAPP_ENABLED,
    X_RSSAPP_MERGE_NITTER_ENABLED,
    _is_website_parser_source,
    get_feed_source_name,
    get_awesome_github_repos,
    get_github_repos,
)
from bot_state import (
    RSS_POLL_LOCK,
    RUNTIME_STATE_INGEST_LAST_SUCCESS_PREFIX,
    RUNTIME_STATE_INGEST_STATUS_JSON,
    _INGESTION_CACHE,
    _INGESTION_SEMAPHORES,
    _INGESTION_SOURCE_KEYS,
    _INGEST_FAST_TRIGGER_TS,
)
from llm import fetch_og_image, generate_oneliner
from llm_gate import (
    classify_ai_relevance_with_llm,
    classify_combined_with_llm,
    classify_promo_with_llm,
    embed_text,
    find_semantic_duplicate,
    is_ai_relevant_by_keywords,
    semantic_text_from_item,
    semantic_text_from_post,
)
from publish_orchestrator import PublishPairStrictResult, publish_pair_strict
from quality_gate import is_promo, model_channel_for
from reddit_parser import (
    get_all_reddit_items,
    get_all_reddit_meme_items,
    get_cached_reddit_items,
    is_reddit_meme_item,
)
from rss import RssItem, _normalize_link_for_dedupe, fetch_feed, get_all_parser_items
from storage import (
    count_translation_failures_since,
    mark_seen_and_store,
    record_event_audit,
    record_fetch_incident,
    save_published_post,
    record_translation_failure,
    set_runtime_state,
    set_runtime_state_json,
)
from utils import _normalize_feed_marker, _pub_date_to_ts, _run_blocking
from x_parser import get_all_x_items

logger = logging.getLogger("rss-mod-bot")

__all__ = [
    "_websites_rss_urls",
    "_normalize_parser_autopublish_marker",
    "_parser_source_autopublish_marker",
    "_filter_parser_sources_by_allowlist",
    "_is_parser_autopublish_allowed",
    "_is_parser_core_source",
    "_parser_pub_date_needs_source_verification",
    "_get_parser_extra_items_for_mod",
    "_resolve_ready_targets_for_item",
    "_is_llm_gate_target_item",
    "_semantic_history_from_published",
    "_llm_gate_decision",
    "_filter_moderation_items_by_age",
    "_items_for_moderation",
    "_items_for_moderation_with_stats",
    "_items_for_moderation_from_cache_with_stats",
    "_payload_from_item",
    "_item_from_payload",
    "_quality_reason_text",
    "_quality_block_payload",
    "_quality_block_callback_key",
    "_rejected_post_audit_text",
    "_send_rejected_post_audit",
    "_blocked_audit_event",
    "_record_event_for_item",
    "_send_to_moderation_with_reason",
    "_maybe_send_translation_alert",
    "_ingest_timeout_for_source",
    "_ingest_fetch_source_items_with_stats",
    "_ingestion_status_snapshot",
    "_store_ingestion_status_snapshot",
    "_ingest_head_signature",
    "_ingest_fast_trigger_source_enabled",
    "_run_ingest_source",
    "_build_mod_message",
    "_hf_model_root_url_for_preview",
    "_preview_probe_urls_for_item",
    "_send_mod_message",
    "_publish_item_to_ready_channels",
    "_build_channel_post_url",
    "_extract_channel_one_liner",
]


# ---------------------------------------------------------------------------
# Lazy imports for functions that remain in bot_helpers (avoids circular deps)
# ---------------------------------------------------------------------------

def _lazy_bot_helpers():
    import bot_helpers as _bh
    return _bh


# ---------------------------------------------------------------------------
# Functions
# ---------------------------------------------------------------------------

def _websites_rss_urls() -> list[str]:
    urls = [u for u in (WEBSITES_RSS_URLS or []) if (u or "").strip()]
    if not urls and (WEBSITES_RSS_URL or "").strip():
        urls = [WEBSITES_RSS_URL.strip()]
    seen = set()
    out = []
    for u in urls:
        key = (u or "").strip()
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(key)
    return out


def _normalize_parser_autopublish_marker(value: str) -> str:
    raw = (value or "").strip().lower()
    if not raw:
        return ""
    if raw == "blog_google":
        raw = "https://blog.google/innovation-and-ai/"
    elif raw == "openai_news":
        raw = "parser:openai_news"
    elif raw == "qwen_news":
        raw = "https://qwen.ai/api/page_config?code=news.news-list"
    elif raw == "claude_release_notes":
        raw = "parser:claude_release_notes"
    elif raw == "openai_codex_changelog":
        raw = "parser:openai_codex_changelog"
    elif raw == "time_ai_feed":
        raw = "parser:time_ai_feed"
    elif raw == "wsj_ai_feed":
        raw = "parser:wsj_ai_feed"
    elif raw == "lesswrong_feed":
        raw = "parser:lesswrong_feed"
    elif raw == "cnbc_ai_feed":
        raw = "parser:cnbc_ai_feed"
    elif raw == "techcrunch_ai_feed":
        raw = "parser:techcrunch_ai_feed"
    elif raw == "ai_news_feed":
        raw = "parser:ai_news_feed"
    elif raw == "the_decoder_feed":
        raw = "parser:the_decoder_feed"
    elif raw == "hf_blog_feed":
        raw = "parser:hf_blog_feed"
    elif raw == "midjourney_updates_feed":
        raw = "parser:midjourney_updates_feed"
    elif raw == "windsurf_blog_feed":
        raw = "parser:windsurf_blog_feed"
    elif raw == "stability_news_feed":
        raw = "parser:stability_news_feed"
    if raw.startswith(("http://", "https://")):
        try:
            p = urlsplit(raw)
            scheme = (p.scheme or "https").lower()
            host = (p.netloc or "").lower()
            path = (p.path or "/").rstrip("/") or "/"
            normalized = urlunsplit((scheme, host, path, "", ""))
            legacy_alias = {
                "https://techcrunch.com/sitemap.xml": "parser:techcrunch_ai_feed",
                "https://www.artificialintelligence-news.com/sitemap.xml": "parser:ai_news_feed",
                "https://the-decoder.com/sitemap.xml": "parser:the_decoder_feed",
                "https://developers.openai.com/codex/changelog": "parser:openai_codex_changelog",
                "https://time.com/tag/ai": "parser:time_ai_feed",
                "https://www.wsj.com/tech/ai": "parser:wsj_ai_feed",
                "https://www.cnbc.com/ai-artificial-intelligence": "parser:cnbc_ai_feed",
                "https://huggingface.co/sitemap.xml": "parser:hf_blog_feed",
                "https://huggingface.co/sitemap-blog.xml": "parser:hf_blog_feed",
                "https://updates.midjourney.com/sitemap.xml": "parser:midjourney_updates_feed",
                "https://stability.ai/sitemap.xml": "parser:stability_news_feed",
                "https://windsurf.com/sitemap.xml": "parser:windsurf_blog_feed",
            }
            return legacy_alias.get(normalized, normalized)
        except Exception:
            return raw.rstrip("/")
    return raw.rstrip("/")


def _parser_source_autopublish_marker(source: dict) -> str:
    if not isinstance(source, dict):
        return ""
    src_type = (source.get("type") or "").strip().lower()
    if src_type == "blog_google":
        return _normalize_parser_autopublish_marker("blog_google")
    if src_type == "openai_news":
        return _normalize_parser_autopublish_marker("openai_news")
    if src_type == "qwen_news":
        return _normalize_parser_autopublish_marker("qwen_news")
    if src_type == "claude_release_notes":
        return _normalize_parser_autopublish_marker("claude_release_notes")
    if src_type == "openai_codex_changelog":
        return _normalize_parser_autopublish_marker("openai_codex_changelog")
    if src_type == "time_ai_feed":
        return _normalize_parser_autopublish_marker("time_ai_feed")
    if src_type == "wsj_ai_feed":
        return _normalize_parser_autopublish_marker("wsj_ai_feed")
    if src_type == "lesswrong_feed":
        return _normalize_parser_autopublish_marker("lesswrong_feed")
    if src_type == "cnbc_ai_feed":
        return _normalize_parser_autopublish_marker("cnbc_ai_feed")
    if src_type == "techcrunch_ai_feed":
        return _normalize_parser_autopublish_marker("techcrunch_ai_feed")
    if src_type == "ai_news_feed":
        return _normalize_parser_autopublish_marker("ai_news_feed")
    if src_type == "the_decoder_feed":
        return _normalize_parser_autopublish_marker("the_decoder_feed")
    if src_type == "hf_blog_feed":
        return _normalize_parser_autopublish_marker("hf_blog_feed")
    if src_type == "midjourney_updates_feed":
        return _normalize_parser_autopublish_marker("midjourney_updates_feed")
    if src_type == "windsurf_blog_feed":
        return _normalize_parser_autopublish_marker("windsurf_blog_feed")
    if src_type == "stability_news_feed":
        return _normalize_parser_autopublish_marker("stability_news_feed")
    if src_type == "sitemap":
        return _normalize_parser_autopublish_marker((source.get("url") or "").strip())
    return _normalize_parser_autopublish_marker(src_type)


def _filter_parser_sources_by_allowlist(sources: list[dict], allowlist: list[str]) -> list[dict]:
    if not sources:
        return []
    if not allowlist:
        return []
    normalized_allowlist = [
        _normalize_parser_autopublish_marker(v) for v in (allowlist or []) if (v or "").strip()
    ]
    normalized_allowlist = [v for v in normalized_allowlist if v]
    if not normalized_allowlist:
        return []
    if "*" in normalized_allowlist:
        return list(sources)
    out = []
    for src in sources:
        marker = _parser_source_autopublish_marker(src)
        if not marker:
            continue
        matched = False
        for allow in normalized_allowlist:
            if allow.startswith(("http://", "https://", "parser:")):
                if marker == allow:
                    matched = True
                    break
            elif allow in marker:
                matched = True
                break
        if matched:
            out.append(src)
    return out


def _is_parser_autopublish_allowed(item: RssItem, allowlist: list[str]) -> bool:
    if not allowlist:
        return False
    if "*" in [s.strip() for s in allowlist if (s or "").strip()]:
        return bool(_normalize_parser_autopublish_marker(getattr(item, "feed_url", None) or ""))
    source = _normalize_parser_autopublish_marker(getattr(item, "feed_url", None) or "")
    if not source:
        return False
    for marker_raw in allowlist:
        marker = _normalize_parser_autopublish_marker(marker_raw)
        if not marker:
            continue
        if marker.startswith(("http://", "https://")):
            if source == marker:
                return True
            continue
        if marker in source:
            return True
    return False


def _is_parser_core_source(item: RssItem, allowlist: list[str]) -> bool:
    """True если источник в явном allowlist (без учёта *)."""
    core = [s for s in (allowlist or []) if (s or "").strip() and (s or "").strip() != "*"]
    if not core:
        return False
    return _is_parser_autopublish_allowed(item, core)


def _parser_pub_date_needs_source_verification(item: RssItem) -> bool:
    source = (getattr(item, "pub_date_source", None) or "").strip().lower()
    if not source:
        return True
    if source.startswith("source_page:"):
        return False
    # publication_date (Google News sitemap), feed_published (официальные RSS) и api_date считаем доверенными.
    if source in {"publication_date", "feed_published", "api_date"}:
        return False
    # lastmod, url_path и прочие эвристики требуют валидации по source-page.
    return True


def _get_parser_extra_items_for_mod(days: int = 14, limit: int = 100) -> list:
    """Посты из parser extra sources (не core) за последние N дней. Для ручной отправки в модерацию."""
    parser_allowlist = [s for s in (PARSER_AUTOPUBLISH_ALLOWLIST or []) if (s or "").strip()]
    if "*" not in [s.strip() for s in parser_allowlist if (s or "").strip()]:
        return []
    items = []
    try:
        for i in get_all_parser_items(fetch_og=True) or []:
            if not _is_parser_autopublish_allowed(i, parser_allowlist):
                continue
            if _is_parser_core_source(i, parser_allowlist):
                continue
            ts = _pub_date_to_ts(i.pub_date)
            if ts <= 0:
                continue
            items.append(i)
    except Exception as e:
        logger.warning("_get_parser_extra_items_for_mod: %s", e)
        return []
    cutoff = time.time() - (max(1, days) * 86400)
    items = [i for i in items if _pub_date_to_ts(i.pub_date) >= cutoff]
    items.sort(key=lambda x: _pub_date_to_ts(x.pub_date), reverse=True)
    return items[: limit]


def _resolve_ready_targets_for_item(item: Optional[RssItem]) -> tuple[str, str]:
    """Resolve EN/RU publish targets, with optional changelog-specific override.

    Маршрутизация:
    - github_awesome:, github:, hf:, parser:openai_codex_changelog -> GITHUB_READY_CHAT_ID (aireleases)
    - websites, parser, rss и т.п. -> READY_CHAT_ID (feedrelay)
    """
    ready_en = (READY_CHAT_ID or "").strip()
    ready_ru = (READY_CHAT_ID_RU or "").strip()
    if item is None:
        return ready_en, ready_ru
    feed_url = (getattr(item, "feed_url", None) or "").strip().lower()
    if feed_url.startswith("github_awesome:"):
        # Awesome GitHub -> aireleases (GITHUB_READY_CHAT_ID), EN-only.
        github_en = (GITHUB_READY_CHAT_ID or "").strip()
        if github_en:
            return github_en, ""
        return ready_en, ""
    is_changelog_target = (
        feed_url.startswith("github:")
        or feed_url.startswith("hf:")
        or feed_url == "parser:openai_codex_changelog"
    )
    if not is_changelog_target:
        return ready_en, ready_ru
    github_en = (GITHUB_READY_CHAT_ID or "").strip()
    github_ru = (GITHUB_READY_CHAT_ID_RU or "").strip()
    if not github_en and not github_ru:
        return ready_en, ready_ru
    final_en = github_en or ready_en
    # RU target for GitHub is explicit: empty value disables RU publish for github:* items.
    final_ru = github_ru
    return final_en, final_ru


def _is_llm_gate_target_item(item: RssItem) -> bool:
    """Источники, проходящие LLM gate (AI relevance, promo, semantic dup). Website parser — строго после дедупа."""
    if not LLM_GATE_ENABLED:
        return False
    feed = getattr(item, "feed_url", None) or ""
    if _is_website_parser_source(feed):
        return True
    feed_norm = _normalize_feed_marker(feed)
    if not feed_norm:
        return False
    targets = {
        _normalize_feed_marker(u)
        for u in _websites_rss_urls()
        if (u or "").strip()
    }
    if (WEBSITES_RSS_URL or "").strip():
        targets.add(_normalize_feed_marker(WEBSITES_RSS_URL))
    if RELEASEBOT_ENABLED:
        targets.add(_normalize_feed_marker(RSS_URL))
    targets.discard("")
    return feed_norm in targets


def _semantic_history_from_published(posts: list, existing_link_keys: set[str], limit: int) -> list[dict]:
    out = []
    seen = set()
    for p in sorted(posts or [], key=lambda x: float(x.get("published_at") or 0.0), reverse=True):
        link = (p.get("link") or "").strip()
        lk = _normalize_link_for_dedupe(link)
        if not lk or lk in seen or lk in existing_link_keys:
            continue
        one = (p.get("one_liner") or "").strip()
        text = semantic_text_from_post(one, link)
        if not text:
            continue
        seen.add(lk)
        out.append({
            "link_key": lk,
            "text": text,
            "published_at": float(p.get("published_at") or 0.0),
        })
        if len(out) >= max(1, int(limit)):
            break
    return out


async def _llm_gate_decision(
    item: RssItem,
    semantic_history: list[dict],
) -> tuple[bool, str, str, Optional[list[float]], list[dict]]:
    """LLM gate for AI relevance + promo + semantic near-duplicate."""
    if not _is_llm_gate_target_item(item):
        return False, "", "", None, semantic_history

    relevance = None
    promo = None

    # Combined call when both relevance and promo are enabled (saves one API call)
    if LLM_GATE_AI_RELEVANCE_ENABLED and LLM_GATE_PROMO_ENABLED:
        relevance, promo = await _run_blocking(classify_combined_with_llm, item)
    elif LLM_GATE_AI_RELEVANCE_ENABLED:
        relevance = await _run_blocking(classify_ai_relevance_with_llm, item)

    if LLM_GATE_AI_RELEVANCE_ENABLED and relevance is not None:
        if not relevance.unavailable:
            if (not relevance.is_ai_relevant) and relevance.confidence >= LLM_GATE_AI_RELEVANCE_CONFIDENCE_MIN:
                rs = (relevance.reason or "non_ai_topic").strip()
                reason = f"llm:ai_relevance conf={relevance.confidence:.2f} {rs}".strip()
                return True, "AI_RELEVANCE_BLOCKED", reason[:280], None, semantic_history
            if not relevance.is_ai_relevant:
                keyword_ok, keyword_reason = await _run_blocking(is_ai_relevant_by_keywords, item)
                if not keyword_ok:
                    reason = (
                        f"llm:ai_relevance conf={relevance.confidence:.2f} "
                        f"{(relevance.reason or 'non_ai_topic').strip()} | heuristic:{keyword_reason}"
                    ).strip()
                    return True, "AI_RELEVANCE_BLOCKED", reason[:280], None, semantic_history
        elif LLM_GATE_AI_RELEVANCE_STRICT_FALLBACK:
            keyword_ok, keyword_reason = await _run_blocking(is_ai_relevant_by_keywords, item)
            if not keyword_ok:
                reason = f"heuristic:ai_relevance {keyword_reason} (llm_unavailable)"
                return True, "AI_RELEVANCE_BLOCKED", reason[:280], None, semantic_history

    if LLM_GATE_PROMO_ENABLED:
        if promo is None:
            promo = await _run_blocking(classify_promo_with_llm, item)
        if not promo.unavailable and promo.is_promo and promo.confidence >= LLM_GATE_PROMO_CONFIDENCE_MIN:
            rs = (promo.reason or "llm_promo").strip()
            reason = f"llm:promo conf={promo.confidence:.2f} {rs}".strip()
            return True, "PROMO_BLOCKED", reason[:280], None, semantic_history

    if not LLM_GATE_DUPLICATE_ENABLED:
        return False, "", "", None, semantic_history

    semantic_text = semantic_text_from_item(item)
    if not semantic_text:
        return False, "", "", None, semantic_history
    candidate_embedding = await _run_blocking(embed_text, semantic_text)

    blocked, score, matched_link = await _run_blocking(
        find_semantic_duplicate,
        candidate_embedding or [],
        getattr(item, "link", None) or "",
        semantic_history,
        LLM_GATE_DUPLICATE_SIMILARITY,
        semantic_text,
    )
    if blocked:
        reason = f"llm:semantic_duplicate score={score:.3f} link={matched_link or '-'}"
        return True, "SEMANTIC_DUPLICATE_BLOCKED", reason[:280], candidate_embedding, semantic_history
    return False, "", "", candidate_embedding, semantic_history


def _filter_moderation_items_by_age(
    items: list,
    now_ts: Optional[float] = None,
    moderation_age_days: Optional[int] = None,
    reddit_age_days: Optional[int] = None,
) -> list:
    """Для Reddit используем отдельное окно возраста, чтобы успел накопиться engagement."""
    from helpers.ingest_helpers import _is_reddit_item
    ts_now = now_ts if now_ts is not None else time.time()
    common_days = int(moderation_age_days if moderation_age_days is not None else MODERATION_MAX_AGE_DAYS)
    reddit_days = int(reddit_age_days if reddit_age_days is not None else REDDIT_MODERATION_MAX_AGE_DAYS)
    cutoff_common = ts_now - (max(1, common_days) * 86400)
    cutoff_reddit = ts_now - (max(1, reddit_days) * 86400)

    out = []
    for item in items:
        ts = _pub_date_to_ts(getattr(item, "pub_date", None))
        if ts <= 0:
            continue
        cutoff = cutoff_reddit if _is_reddit_item(item) else cutoff_common
        if ts >= cutoff:
            out.append(item)
    return out


def _items_for_moderation() -> list:
    """Посты из X (отдельная категория) и Reddit для модерации. Website parser в модерацию не попадает — только в автопостинг через ИИ."""
    items, _stats = _items_for_moderation_with_stats()
    return items


def _items_for_moderation_with_stats(
    moderation_age_days: Optional[int] = None,
    reddit_age_days: Optional[int] = None,
) -> tuple[list, dict]:
    """Посты из X (rssapp) и Reddit для модерации. Website parser не включаем — он идёт только в автопостинг (ИИ → канал)."""
    from helpers.ingest_helpers import _is_reddit_item
    by_key = {}
    source_counts = {"x": 0, "parser": 0, "reddit": 0, "reddit_memes": 0}
    if X_RSSAPP_ENABLED and RSS_URL_X:
        try:
            for i in fetch_feed(RSS_URL_X):
                ts = _pub_date_to_ts(i.pub_date)
                if i.dedupe_key not in by_key or ts > _pub_date_to_ts(getattr(by_key[i.dedupe_key], "pub_date", None)):
                    by_key[i.dedupe_key] = i
                    source_counts["x"] += 1
        except Exception as e:
            logger.warning("Фид модерации X (rssapp) %s: ошибка — %s", (RSS_URL_X or "")[:50], e)
        if X_RSSAPP_MERGE_NITTER_ENABLED:
            try:
                for i in get_all_x_items():
                    ts = _pub_date_to_ts(i.pub_date)
                    if i.dedupe_key not in by_key or ts > _pub_date_to_ts(getattr(by_key[i.dedupe_key], "pub_date", None)):
                        by_key[i.dedupe_key] = i
                        source_counts["x"] += 1
            except Exception as e:
                logger.warning("Фид модерации X (nitter merge): ошибка — %s", e)
    elif not X_RSSAPP_ENABLED:
        try:
            for i in get_all_x_items():
                ts = _pub_date_to_ts(i.pub_date)
                if i.dedupe_key not in by_key or ts > _pub_date_to_ts(getattr(by_key[i.dedupe_key], "pub_date", None)):
                    by_key[i.dedupe_key] = i
                    source_counts["x"] += 1
        except Exception as e:
            logger.warning("Фид модерации X (Nitter): ошибка — %s", e)
    try:
        for i in get_all_reddit_items():
            ts = _pub_date_to_ts(i.pub_date)
            if i.dedupe_key not in by_key or ts > _pub_date_to_ts(getattr(by_key[i.dedupe_key], "pub_date", None)):
                by_key[i.dedupe_key] = i
                source_counts["reddit"] += 1
    except Exception as e:
        logger.warning("Reddit для модерации: ошибка — %s", e)
    try:
        for i in get_all_reddit_meme_items():
            ts = _pub_date_to_ts(i.pub_date)
            if i.dedupe_key not in by_key or ts > _pub_date_to_ts(getattr(by_key[i.dedupe_key], "pub_date", None)):
                by_key[i.dedupe_key] = i
                source_counts["reddit_memes"] += 1
    except Exception as e:
        logger.warning("Reddit memes для модерации: ошибка — %s", e)
    if PARSER_EXTRA_TO_MOD_ENABLED:
        parser_allowlist = [s for s in (PARSER_AUTOPUBLISH_ALLOWLIST or []) if (s or "").strip()]
        if "*" in [s.strip() for s in parser_allowlist if (s or "").strip()]:
            try:
                for i in get_all_parser_items(fetch_og=True) or []:
                    if not _is_parser_autopublish_allowed(i, parser_allowlist):
                        continue
                    if _is_parser_core_source(i, parser_allowlist):
                        continue
                    ts = _pub_date_to_ts(i.pub_date)
                    if ts <= 0:
                        continue
                    if i.dedupe_key not in by_key or ts > _pub_date_to_ts(getattr(by_key[i.dedupe_key], "pub_date", None)):
                        by_key[i.dedupe_key] = i
                        source_counts["parser"] += 1
            except Exception as e:
                logger.warning("Parser (extra→mod) для модерации: ошибка — %s", e)
    out_all = list(by_key.values())
    out_all.sort(key=lambda x: _pub_date_to_ts(x.pub_date), reverse=False)
    out = _filter_moderation_items_by_age(
        out_all,
        moderation_age_days=moderation_age_days,
        reddit_age_days=reddit_age_days,
    )
    kept_keys = {i.dedupe_key for i in out}
    dropped_common = 0
    dropped_reddit = 0
    for i in out_all:
        if i.dedupe_key in kept_keys:
            continue
        if _is_reddit_item(i):
            dropped_reddit += 1
        else:
            dropped_common += 1
    stats = {
        "candidates_total": len(out_all),
        "source_x": source_counts["x"],
        "source_parser": source_counts["parser"],
        "source_reddit": source_counts["reddit"],
        "source_reddit_memes": source_counts["reddit_memes"],
        "dropped_mod_age_common": dropped_common,
        "dropped_mod_age_reddit": dropped_reddit,
    }
    return out, stats


def _items_for_moderation_from_cache_with_stats(
    moderation_age_days: Optional[int] = None,
    reddit_age_days: Optional[int] = None,
) -> tuple[list, dict]:
    """Fast moderation candidates path: X from ingestion cache, Reddit from parser cache."""
    from helpers.ingest_helpers import _autopublish_signal_source, _is_reddit_item

    by_key = {}
    source_counts = {"x": 0, "parser": 0, "reddit": 0, "reddit_memes": 0}
    now_ts = time.time()

    rssapp_cache = dict(_INGESTION_CACHE.get("rssapp") or {})
    rssapp_items = list(rssapp_cache.get("items") or [])
    rssapp_updated_at = float(rssapp_cache.get("updated_at") or 0.0)
    rssapp_age_s = int(max(0.0, now_ts - rssapp_updated_at)) if rssapp_updated_at > 0 else -1
    for item in rssapp_items:
        if _is_reddit_item(item):
            continue
        if (_autopublish_signal_source(item) or "").strip().lower() != "x":
            continue
        ts = _pub_date_to_ts(getattr(item, "pub_date", None))
        prev = by_key.get(item.dedupe_key)
        if prev is None or ts > _pub_date_to_ts(getattr(prev, "pub_date", None)):
            by_key[item.dedupe_key] = item
            source_counts["x"] += 1

    reddit_items, reddit_cache_stats = get_cached_reddit_items(allow_stale=True)
    for item in reddit_items:
        ts = _pub_date_to_ts(getattr(item, "pub_date", None))
        prev = by_key.get(item.dedupe_key)
        if prev is None or ts > _pub_date_to_ts(getattr(prev, "pub_date", None)):
            by_key[item.dedupe_key] = item
            source_counts["reddit"] += 1

    reddit_meme_items, reddit_meme_cache_stats = get_cached_reddit_items(allow_stale=True, lane="memes")
    for item in reddit_meme_items:
        ts = _pub_date_to_ts(getattr(item, "pub_date", None))
        prev = by_key.get(item.dedupe_key)
        if prev is None or ts > _pub_date_to_ts(getattr(prev, "pub_date", None)):
            by_key[item.dedupe_key] = item
            source_counts["reddit_memes"] += 1

    out_all = list(by_key.values())
    out_all.sort(key=lambda x: _pub_date_to_ts(x.pub_date), reverse=False)
    out = _filter_moderation_items_by_age(
        out_all,
        moderation_age_days=moderation_age_days,
        reddit_age_days=reddit_age_days,
    )
    kept_keys = {i.dedupe_key for i in out}
    dropped_common = 0
    dropped_reddit = 0
    for item in out_all:
        if item.dedupe_key in kept_keys:
            continue
        if _is_reddit_item(item):
            dropped_reddit += 1
        else:
            dropped_common += 1
    stats = {
        "candidates_total": len(out_all),
        "source_x": source_counts["x"],
        "source_parser": source_counts["parser"],
        "source_reddit": source_counts["reddit"],
        "source_reddit_memes": source_counts["reddit_memes"],
        "dropped_mod_age_common": dropped_common,
        "dropped_mod_age_reddit": dropped_reddit,
        "rssapp_cache_items": len(rssapp_items),
        "rssapp_cache_age_s": rssapp_age_s,
        "rssapp_cache_stale": 1 if (rssapp_age_s >= 0 and rssapp_age_s > INGEST_CACHE_STALE_SECONDS) else 0,
        "reddit_cache_items": len(reddit_items),
        "reddit_cache_available": 1 if reddit_cache_stats.get("cache_available") else 0,
        "reddit_cache_age_s": int(reddit_cache_stats.get("cache_age_s", -1) or -1),
        "reddit_cache_fresh": 1 if reddit_cache_stats.get("cache_fresh") else 0,
        "reddit_cache_stale": 1 if reddit_cache_stats.get("cache_stale") else 0,
        "reddit_memes_cache_items": len(reddit_meme_items),
        "reddit_memes_cache_available": 1 if reddit_meme_cache_stats.get("cache_available") else 0,
        "reddit_memes_cache_age_s": int(reddit_meme_cache_stats.get("cache_age_s", -1) or -1),
        "reddit_memes_cache_fresh": 1 if reddit_meme_cache_stats.get("cache_fresh") else 0,
        "reddit_memes_cache_stale": 1 if reddit_meme_cache_stats.get("cache_stale") else 0,
    }
    return out, stats


def _payload_from_item(item: RssItem, auto_publish: bool = False, extra: Optional[dict] = None) -> dict:
    payload = {
        "title": item.title,
        "link": item.link,
        "pub_date": item.pub_date,
        "feed_url": getattr(item, "feed_url", None),
        "description": item.description or "",
        "media_url": getattr(item, "media_url", None),
        "media_urls": getattr(item, "media_urls", None) or [],
        "video_url": getattr(item, "video_url", None),
        "reddit_score": getattr(item, "reddit_score", None),
        "reddit_comments": getattr(item, "reddit_comments", None),
        "reddit_metrics_source": getattr(item, "reddit_metrics_source", None),
        "auto_publish": auto_publish,
    }
    if extra:
        payload.update(extra)
    return payload


def _item_from_payload(payload: dict, callback_key: str = "manual_payload") -> RssItem:
    link = (payload.get("link") or "").strip()
    title = payload.get("title") or "(без заголовка)"
    pub_date = payload.get("pub_date") or ""
    dedupe_key = payload.get("dedupe_key") or (_normalize_link_for_dedupe(link) if link else f"h_{callback_key}")
    return RssItem(
        title=title,
        link=link,
        pub_date=pub_date,
        description=payload.get("description") or "",
        dedupe_key=dedupe_key,
        callback_key=callback_key,
        feed_url=payload.get("feed_url"),
        media_url=payload.get("media_url"),
        media_urls=payload.get("media_urls") or [],
        video_url=payload.get("video_url"),
        reddit_score=payload.get("reddit_score"),
        reddit_comments=payload.get("reddit_comments"),
        reddit_metrics_source=payload.get("reddit_metrics_source"),
    )


def _quality_reason_text(reason_code: str, reason_text: str, source: str, model_id: str) -> str:
    _bh = _lazy_bot_helpers()
    _esc = _bh._esc
    model_part = model_id or "other"
    rt = (reason_text or "").strip()
    return (
        "🚫 <b>Quality Gate</b>\n"
        f"<b>Code:</b> <code>{_esc(reason_code)}</code>\n"
        f"<b>Source:</b> {_esc(source)}\n"
        f"<b>Model:</b> {_esc(model_part)}\n"
        f"<b>Reason:</b> {_esc(rt) if rt else '—'}"
    )


def _quality_block_payload(
    item: RssItem,
    reason_code: str,
    reason_text: str,
    source: str,
    model_id: str,
) -> dict:
    return _payload_from_item(
        item,
        auto_publish=False,
        extra={
            "quality_reason_code": (reason_code or "").strip(),
            "quality_reason_text": (reason_text or "").strip(),
            "quality_source": (source or "").strip(),
            "model_id": (model_id or "").strip().lower(),
        },
    )


def _quality_block_callback_key(item: RssItem) -> str:
    callback_key = (getattr(item, "callback_key", None) or "").strip()
    if callback_key:
        return callback_key
    dedupe_key = (getattr(item, "dedupe_key", None) or "").strip()
    if dedupe_key:
        return f"q_{dedupe_key[:48]}"
    link = (getattr(item, "link", None) or "").strip()
    if link:
        digest = hashlib.sha1(link.encode("utf-8")).hexdigest()[:12]
        return f"q_{digest}"
    return f"q_{int(time.time())}"


def _rejected_post_audit_text(
    payload: dict,
    *,
    callback_key: str,
    moderator_user_id: Optional[int],
    rejected_at_ts: Optional[float] = None,
) -> str:
    _bh = _lazy_bot_helpers()
    _esc = _bh._esc
    _format_date_moscow = _bh._format_date_moscow
    title = (payload.get("title") or "").strip() or "(без заголовка)"
    link = (payload.get("link") or "").strip()
    feed_name = get_feed_source_name((payload.get("feed_url") or "").strip())
    pub_date = _format_date_moscow((payload.get("pub_date") or "").strip())
    snippet = (payload.get("description") or "").strip()
    reason_code = (payload.get("quality_reason_code") or "").strip()
    reason_text = (payload.get("quality_reason_text") or "").strip()
    quality_source = (payload.get("quality_source") or "").strip()
    model_id = (payload.get("model_id") or "").strip()
    rejected_at = datetime.fromtimestamp(
        float(rejected_at_ts or time.time()),
        tz=ZoneInfo("UTC"),
    ).astimezone(ZoneInfo("Europe/Moscow")).strftime("%Y-%m-%d %H:%M:%S МСК")
    moderator = (
        f"<code>{int(moderator_user_id)}</code>"
        if moderator_user_id is not None
        else "—"
    )
    code = reason_code or "MANUAL_REJECT"
    reason = reason_text or "Отклонено модератором вручную"
    quality_source_line = f"<b>Pipeline:</b> {_esc(quality_source)}\n" if quality_source else ""
    model_line = f"<b>Model:</b> {_esc(model_id)}\n" if model_id else ""
    return (
        "🗑 <b>Кандидат отклонён</b>\n"
        f"<b>Когда:</b> {_esc(rejected_at)}\n"
        f"<b>Кем:</b> {moderator}\n"
        f"<b>Подборка:</b> {_esc(feed_name)}\n"
        f"{quality_source_line}"
        f"{model_line}"
        f"<b>Заголовок:</b> {_esc(title)}\n"
        f"<b>Ссылка:</b> {_esc(link) or '—'}\n"
        f"<b>Дата источника:</b> {_esc(pub_date) or '—'}\n"
        f"<b>Причина:</b> <code>{_esc(code)}</code> — {_esc(reason)}\n"
        f"<b>ID кандидата:</b> <code>{_esc(callback_key)}</code>\n"
        f"<b>Snippet:</b> {_esc(snippet[:280]) or '—'}"
    )


async def _send_rejected_post_audit(
    context: ContextTypes.DEFAULT_TYPE,
    payload: dict,
    *,
    callback_key: str,
    moderator_user_id: Optional[int],
) -> None:
    if not REJECTED_POSTS_CHAT_ID:
        return
    text = _rejected_post_audit_text(
        payload,
        callback_key=callback_key,
        moderator_user_id=moderator_user_id,
    )
    try:
        await context.bot.send_message(
            chat_id=REJECTED_POSTS_CHAT_ID,
            text=text,
            parse_mode="HTML",
            disable_web_page_preview=True,
        )
    except Exception as e:
        logger.warning(
            "reject audit: не удалось отправить в chat %s: %s",
            REJECTED_POSTS_CHAT_ID,
            e,
        )


def _blocked_audit_event(reason_code: str) -> str:
    rc = (reason_code or "").strip().upper()
    if rc in {"PROMO_BLOCKED", "LLM_PROMO_BLOCKED"}:
        return "blocked_promo"
    if rc in {"SIGNAL_FILTER_BLOCKED"}:
        return "blocked_signal"
    if rc in {
        "ALREADY_PUBLISHED",
        "MODEL_DUPLICATE_BLOCKED",
        "SEMANTIC_DUPLICATE_BLOCKED",
        "TOPIC_DUPLICATE_BLOCKED",
    }:
        return "blocked_duplicate"
    if rc in {"MEDIA_REQUIRED"}:
        return "blocked_no_media"
    if rc in {"AI_RELEVANCE_BLOCKED", "LLM_AI_RELEVANCE_BLOCKED"}:
        return "blocked_irrelevant"
    if "TRANSLATION" in rc or "429" in rc:
        return "blocked_ru_translation"
    return "blocked"


def _record_event_for_item(
    event_type: str,
    item: RssItem,
    reason: str = "",
    source: str = "",
) -> None:
    """Записать событие в event_audit с полями поста."""
    try:
        record_event_audit(
            event_type=(event_type or "").strip() or "unknown",
            source=(source or "auto")[:120],
            title=getattr(item, "title", "") or "",
            link=getattr(item, "link", "") or "",
            reason=reason,
            feed_url=getattr(item, "feed_url", "") or "",
            pub_date=getattr(item, "pub_date", "") or "",
            dedupe_key=getattr(item, "dedupe_key", "") or "",
        )
    except Exception as e:
        logger.warning("_record_event_for_item: %s", e)


async def _send_to_moderation_with_reason(
    context: ContextTypes.DEFAULT_TYPE,
    item: RssItem,
    reason_code: str,
    reason_text: str,
    source: str,
    model_id: str,
) -> None:
    _record_event_for_item(
        _blocked_audit_event(reason_code) if reason_code else "blocked",
        item,
        reason=reason_text,
        source=source,
    )
    payload = _quality_block_payload(item, reason_code, reason_text, source, model_id)
    callback_key = _quality_block_callback_key(item)
    await _run_blocking(mark_seen_and_store, item.dedupe_key, callback_key, payload)

    send_error = None
    if MOD_CHAT_ID:
        try:
            await _send_mod_message(context, MOD_CHAT_ID, item)
            await context.bot.send_message(
                chat_id=MOD_CHAT_ID,
                text=_quality_reason_text(reason_code, reason_text, source, model_id),
                parse_mode="HTML",
                disable_web_page_preview=True,
            )
        except Exception as e:
            send_error = e
    else:
        logger.warning("%s: MOD_CHAT_ID не задан, кандидат не отправлен в модерацию", reason_code)

    await _send_rejected_post_audit(
        context,
        payload,
        callback_key=callback_key,
        moderator_user_id=None,
    )
    if send_error is not None:
        raise send_error


async def _maybe_send_translation_alert(context: ContextTypes.DEFAULT_TYPE) -> None:
    if not QUALITY_REPORT_CHAT_ID:
        return
    cutoff = time.time() - TRANSLATION_FAIL_ALERT_WINDOW_MINUTES * 60
    failures_429 = await _run_blocking(count_translation_failures_since, cutoff, "429")
    if failures_429 < TRANSLATION_FAIL_ALERT_THRESHOLD:
        return
    await context.bot.send_message(
        chat_id=QUALITY_REPORT_CHAT_ID,
        text=(
            "⚠️ <b>Translation alert</b>\n"
            f"За последние {TRANSLATION_FAIL_ALERT_WINDOW_MINUTES} мин ошибок перевода (429): <b>{failures_429}</b>.\n"
            "Проверь квоту/биллинг OpenAI."
        ),
        parse_mode="HTML",
        disable_web_page_preview=True,
    )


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
    from helpers.ingest_helpers import (
        _ingest_fetch_github_items_with_stats,
        _ingest_fetch_hf_items_with_stats,
        _ingest_fetch_rssapp_items_with_stats,
        _ingest_fetch_websites_parser_items_with_stats,
        _ingest_horizon_days,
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
    await _run_blocking(set_runtime_state_json, RUNTIME_STATE_INGEST_STATUS_JSON, _ingestion_status_snapshot())


def _ingest_head_signature(items: list, limit: int = 16) -> tuple[str, ...]:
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


def _ingest_fast_trigger_source_enabled(source_key: str) -> bool:
    enabled = {(s or "").strip().lower() for s in (INGEST_TRIGGER_AUTOPUBLISH_SOURCES or []) if (s or "").strip()}
    if not enabled:
        enabled = {"rssapp", "github", "hf", "websites_parser"}
    if "*" in enabled:
        return True
    return (source_key or "").strip().lower() in enabled


def _ingest_empty_result_is_error(source_key: str, items: list) -> bool:
    key = (source_key or "").strip().lower()
    if key != "github" or items:
        return False
    configured = len(get_github_repos() or []) + len(get_awesome_github_repos() or [])
    return configured > 0


async def _run_ingest_source(source_key: str, context: Optional[ContextTypes.DEFAULT_TYPE] = None) -> None:
    import bot_state as _bs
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
                elif min_interval > 0 and now_ts - float(_bs._INGEST_FAST_TRIGGER_TS) < min_interval:
                    logger.info(
                        "Ingest %s: fast poll cooldown (%ss), skip",
                        key,
                        min_interval,
                    )
                else:
                    _bs._INGEST_FAST_TRIGGER_TS = now_ts
                    logger.info("Ingest %s: fast poll trigger", key)
                    from jobs.poll import job_rss_poll as _fast_poll
                    await _fast_poll(context)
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


def _build_mod_message(item: RssItem) -> tuple[str, InlineKeyboardMarkup]:
    _bh = _lazy_bot_helpers()
    _esc = _bh._esc
    _format_date_moscow = _bh._format_date_moscow
    _is_reddit_item = _bh._is_reddit_item
    _reddit_engagement_html = _bh._reddit_engagement_html
    feed_name = get_feed_source_name(getattr(item, "feed_url", None) or "")
    engagement_line = ""
    if _is_reddit_item(item):
        engagement_line = f"\n<b>Engagement:</b> {_reddit_engagement_html(item)}\n"
    header = "😂 <b>Кандидат на мем</b>" if is_reddit_meme_item(item) else "📰 <b>Кандидат на пост</b>"
    text = (
        f"{header}\n"
        f"<b>Подборка:</b> {_esc(feed_name)}\n"
        f"<b>Заголовок:</b> {_esc(item.title)}\n"
        f"<b>Ссылка:</b> {_esc(item.link) or '—'}\n"
        f"<b>Дата:</b> {_esc(_format_date_moscow(item.pub_date or ''))}\n"
        f"{engagement_line}"
        f"<b>Snippet:</b> {_esc((item.description or '')[:220]) or '—'}\n"
        f"<b>ID кандидата:</b> <code>{_esc(item.callback_key)}</code>"
    )
    keyboard = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("Approve ✅", callback_data=f"APPROVE::{item.callback_key}"),
            InlineKeyboardButton("Reject ❌", callback_data=f"REJECT::{item.callback_key}"),
        ]
    ])
    return text, keyboard


def _hf_model_root_url_for_preview(link: str) -> str:
    raw = (link or "").strip()
    if not raw.startswith(("http://", "https://")):
        return ""
    try:
        p = urlsplit(raw)
    except Exception:
        return ""
    host = (p.netloc or "").lower()
    if host.startswith("www."):
        host = host[4:]
    if host != "huggingface.co":
        return ""
    parts = [seg for seg in (p.path or "").split("/") if seg]
    if len(parts) < 4:
        return ""
    marker = (parts[2] or "").strip().lower()
    if marker not in {"tree", "commit", "blob", "resolve"}:
        return ""
    owner = (parts[0] or "").strip()
    model = (parts[1] or "").strip()
    if not owner or not model:
        return ""
    return f"https://huggingface.co/{owner}/{model}"


def _preview_probe_urls_for_item(item: Optional[RssItem]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()

    def _push(raw: str) -> None:
        url = (raw or "").strip()
        if not url or url in seen:
            return
        seen.add(url)
        out.append(url)

    link = (getattr(item, "link", None) or "").strip() if item is not None else ""
    _push(link)
    _push(_hf_model_root_url_for_preview(link))
    return out


async def _send_mod_message(context: ContextTypes.DEFAULT_TYPE, chat_id: int, item: RssItem) -> None:
    """Отправить кандидата в чат: сначала медиа (видео / альбом фото / одно фото), затем текст с кнопками."""
    _bh = _lazy_bot_helpers()
    _enrich_x_item_media = _bh._enrich_x_item_media
    _run_blocking = _bh._run_blocking
    _send_video_with_fallbacks = _bh._send_video_with_fallbacks
    item = await _run_blocking(_enrich_x_item_media, item)
    text, keyboard = _build_mod_message(item)
    video_url = getattr(item, "video_url", None)
    media_urls = getattr(item, "media_urls", None) or []
    media_url = getattr(item, "media_url", None)
    try:
        if video_url:
            await _send_video_with_fallbacks(
                context=context,
                chat_id=chat_id,
                video_url=video_url,
            )
        elif len(media_urls) > 1:
            await context.bot.send_media_group(
                chat_id=chat_id,
                media=[InputMediaPhoto(media=u) for u in media_urls[:10]],
            )
        elif media_url:
            await context.bot.send_photo(chat_id=chat_id, photo=media_url)
    except Exception as e:
        logger.warning("Не удалось отправить медиа: %s", e)
        if media_url and video_url:
            try:
                await context.bot.send_photo(chat_id=chat_id, photo=media_url)
            except Exception as e2:
                logger.warning("Не удалось отправить fallback-фото: %s", e2)
    await context.bot.send_message(
        chat_id=chat_id,
        text=text,
        parse_mode="HTML",
        disable_web_page_preview=True,
        reply_markup=keyboard,
    )


async def _publish_item_to_ready_channels(
    context: ContextTypes.DEFAULT_TYPE,
    item: RssItem,
    model_id: str = "other",
    source: str = "auto",
):
    """Строгая публикация пары EN/RU через orchestrator (atomic pair + RU retry)."""
    _bh = _lazy_bot_helpers()
    generate_oneliner_ru_strict = _bh.generate_oneliner_ru_strict
    _build_ready_texts = _bh._build_ready_texts
    _publish_ready_en_ru = _bh._publish_ready_en_ru
    _fetch_article_text_for_item = _bh._fetch_article_text_for_item
    _prepare_oneliner_inputs_for_item = _bh._prepare_oneliner_inputs_for_item
    _resolve_topic_redirect_urls_for_publish = _bh._resolve_topic_redirect_urls_for_publish
    _maybe_publish_ru_telegraph_blog_post = _bh._maybe_publish_ru_telegraph_blog_post

    async def _on_ru_fail_to_moderation(reason_code: str, reason_text: str, source: str) -> None:
        await _send_to_moderation_with_reason(
            context=context,
            item=item,
            reason_code=reason_code,
            reason_text=reason_text,
            source=source,
            model_id=model_id,
        )

    def _fetch_article_text_for_publish(link: str, max_chars: int, description: str) -> str:
        return _fetch_article_text_for_item(item, link, max_chars, description)

    def _generate_oneliner_for_publish(title: str, link: str, description: str, article_text: str) -> str:
        prepared_desc, prepared_article_text, style_hint = _prepare_oneliner_inputs_for_item(
            item,
            title,
            description,
            article_text,
        )
        return generate_oneliner(title, link, prepared_desc, prepared_article_text, style_hint)

    target_chat_id, target_chat_id_ru = _resolve_ready_targets_for_item(item)
    ru_telegraph_for_targets = bool(
        RU_TELEGRAPH_REWRITE_ENABLED and RU_TELEGRAPH_AUTOPUBLISH_ENABLED and target_chat_id_ru
    )
    redirect_url_en, redirect_url_ru = await _resolve_topic_redirect_urls_for_publish(
        item,
        target_chat_id,
        target_chat_id_ru,
    )

    async def _build_ready_texts_for_publish(**kwargs):
        return await _build_ready_texts(
            **kwargs,
            redirect_url_en=redirect_url_en,
            redirect_url_ru=redirect_url_ru,
            use_ru_telegraph=ru_telegraph_for_targets,
        )

    # Second-chance media enrichment right before publish:
    # if ingestion missed media (timeouts/source quirks), probe og:image once more.
    if not (
        (getattr(item, "video_url", None) or "").strip()
        or (getattr(item, "media_url", None) or "").strip()
        or (getattr(item, "media_urls", None) or [])
    ):
        for probe_url in _preview_probe_urls_for_item(item):
            try:
                og = (
                    await _run_blocking(fetch_og_image, probe_url, 6, 180_000)
                    or ""
                ).strip()
            except Exception:
                og = ""
            if not og:
                continue
            item.media_url = og
            item.media_urls = [og]
            break

    if AUTO_PUBLISH_REQUIRE_MEDIA and (source or "").strip().lower() == "auto":
        media_urls = getattr(item, "media_urls", None) or []
        has_media = bool(
            (getattr(item, "video_url", None) or "").strip()
            or (getattr(item, "media_url", None) or "").strip()
            or any((u or "").strip() for u in media_urls)
        )
        if not has_media:
            reason_text = "required media is missing after og enrichment"
            await _send_to_moderation_with_reason(
                context=context,
                item=item,
                reason_code="MEDIA_REQUIRED",
                reason_text=reason_text,
                source=source,
                model_id=model_id,
            )
            return PublishPairStrictResult(
                status="blocked",
                reason_code="MEDIA_REQUIRED",
                reason_text=reason_text,
            )

    ru_required_for_item = bool(RU_TRANSLATION_REQUIRED and target_chat_id_ru)
    result = await publish_pair_strict(
        context=context,
        item=item,
        run_blocking=_run_blocking,
        fetch_article_text_fn=_fetch_article_text_for_publish,
        generate_oneliner_fn=_generate_oneliner_for_publish,
        generate_oneliner_ru_strict_fn=generate_oneliner_ru_strict,
        build_ready_texts_fn=_build_ready_texts_for_publish,
        publish_ready_en_ru_fn=_publish_ready_en_ru,
        save_published_post_fn=save_published_post,
        send_to_moderation_fn=_on_ru_fail_to_moderation,
        record_translation_failure_fn=record_translation_failure,
        ready_chat_id=target_chat_id,
        ready_chat_id_ru=target_chat_id_ru,
        model_channel=model_channel_for(model_id),
        is_promo_after_oneliner_fn=is_promo,
        publish_pair_mode=PUBLISH_PAIR_MODE,
        ru_translation_required=ru_required_for_item,
        llm_retry_attempts=LLM_RETRY_ATTEMPTS,
        llm_retry_backoff_seconds=LLM_RETRY_BACKOFF_SECONDS,
        logger=logger,
        source=source,
    )
    if result.status == "published" and ru_telegraph_for_targets:
        await _maybe_publish_ru_telegraph_blog_post(context, item, source=source)
    return result


def _build_channel_post_url(chat_id: int, message_id: Optional[int], chat_username: str = "") -> str:
    mid = int(message_id) if message_id is not None else 0
    if mid <= 0:
        return ""
    username = (chat_username or "").strip().lstrip("@")
    if username:
        return f"https://t.me/{username}/{mid}"
    sid = str(chat_id or "")
    if sid.startswith("-100") and sid[4:].isdigit():
        return f"https://t.me/c/{sid[4:]}/{mid}"
    if sid.startswith("-") and sid[1:].isdigit():
        return f"https://t.me/c/{sid[1:]}/{mid}"
    return ""


def _extract_channel_one_liner(text: str) -> str:
    raw = (text or "").strip()
    if not raw:
        return ""
    first = next((ln.strip() for ln in raw.splitlines() if ln.strip()), "")
    if not first:
        return ""
    first = re.sub(r"^[^\wА-Яа-яЁёA-Za-z0-9]+", "", first)
    first = re.sub(r"\s*[—-]\s*(link|ссылка)\s*$", "", first, flags=re.I).strip()
    return first
