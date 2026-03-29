# -*- coding: utf-8 -*-
"""Shared helper functions for bot commands, jobs, and handlers.

Functions are progressively extracted into sub-modules under ``helpers/``
and ``utils.py``.  This file re-exports everything for backward compatibility:
all existing ``from bot_helpers import X`` statements continue to work.
"""

import asyncio
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import html
from io import BytesIO
import json
import logging
import os

logger = logging.getLogger("rss-mod-bot")
import re
import time
import unicodedata
from collections import Counter, deque
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional, Union
from urllib.parse import quote, unquote, urljoin, urlsplit, urlunsplit
from zoneinfo import ZoneInfo
import requests
from telegram import (
    BotCommand,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputMediaPhoto,
    MessageEntity,
    ReplyKeyboardRemove,
    SwitchInlineQueryChosenChat,
    Update,
)
from telegram.error import BadRequest, Conflict
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, ContextTypes, MessageHandler, filters

from config import (
    ADMIN_IDS,
    APPROVE_LOGO_EMOJI_ENABLED,
    APPROVE_LOGO_EMOJI_RULES,
    APP_ENV,
    AUTO_SOURCE_MIX_ENABLED,
    AUTO_PUBLISH_CACHE_ENABLED,
    AUTO_PUBLISH_CACHE_MAX_AGE_SECONDS,
    INGEST_CACHE_STALE_SECONDS,
    INGEST_GITHUB_INTERVAL_MINUTES,
    INGEST_HF_INTERVAL_MINUTES,
    INGEST_RSSAPP_INTERVAL_MINUTES,
    INGEST_SEMAPHORE_GITHUB,
    INGEST_SEMAPHORE_HF,
    INGEST_SEMAPHORE_RSSAPP,
    INGEST_SEMAPHORE_WEBSITES_PARSER,
    INGEST_TIMEOUT_GITHUB_SECONDS,
    INGEST_TIMEOUT_HF_SECONDS,
    INGEST_TIMEOUT_RSSAPP_SECONDS,
    INGEST_TIMEOUT_WEBSITES_PARSER_SECONDS,
    INGEST_TRIGGER_AUTOPUBLISH_ENABLED,
    INGEST_TRIGGER_AUTOPUBLISH_MIN_INTERVAL_SECONDS,
    INGEST_TRIGGER_AUTOPUBLISH_SOURCES,
    INGEST_WEBSITES_PARSER_INTERVAL_MINUTES,
    AUTOPUBLISH_MAX_AGE_DAYS,
    AUTOPUBLISH_SIGNAL_ALLOWLIST,
    AUTOPUBLISH_SIGNAL_FILTER_ENABLED,
    AUTOPUBLISH_SIGNAL_PRIORITY_ENABLED,
    AUTOPUBLISH_SIGNAL_SOURCE_ALLOWLIST,
    AUTOPUBLISH_SIGNAL_STRICT,
    AUTOPUBLISH_SIGNAL_TO_MODERATION,
    PARSER_AUTOPUBLISH_ALLOWLIST,
    PARSER_EXTRA_TO_MOD_ENABLED,
    PARSER_AUTOPUBLISH_ENABLED,
    PARSER_AUTOPUBLISH_MAX_AGE_HOURS,
    PARSER_AUTOPUBLISH_MAX_PER_RUN,
    PARSER_SOURCE_DATE_STRICT,
    PARSER_SOURCE_DATE_MAX_CHECKS_TOTAL,
    PARSER_SOURCE_DATE_MAX_CHECKS_PER_SOURCE,
    BACKFILL_GRACE_ENABLED,
    BACKFILL_GRACE_MAX_DAYS,
    BACKFILL_MAX_DAYS,
    BACKFILL_MAX_ITEMS_AUTO,
    BACKFILL_MAX_ITEMS_MODERATION,
    BOT_USERNAME,
    CHANNEL_SHARE_BUTTONS_ENABLED,
    CHANNEL_SHARE_BUTTON_STYLE,
    CHANNEL_SHARE_BUTTON_STYLE_AIRELEASES,
    CHANNEL_SHARE_LABEL_EN,
    CHANNEL_SHARE_LABEL_RU,
    CHANNEL_SHARE_TEXT_EN,
    CHANNEL_SHARE_TEXT_RU,
    CUSTOM_EMOJI_ID,
    DIGEST_BACKFILL_CHANNEL_EN,
    DIGEST_BACKFILL_CHANNEL_RU,
    DIGEST_BACKFILL_MAX_PAGES,
    DIGEST_IMAGE_EN,
    DIGEST_IMAGE_RU,
    DIGEST_WEEKLY_CHANNEL_ENABLED,
    DIGEST_WEEKLY_DM_ENABLED,
    DIGEST_WEEKLY_DM_HOUR_MSK,
    DIGEST_WEEKLY_DM_MINUTE_MSK,
    DIGEST_WEEKLY_MISFIRE_GRACE_SECONDS,
    DIGEST_WEEKLY_MODERATION_CHAT_ID,
    DIGEST_WEEKLY_MODERATION_ENABLED,
    DIGEST_WEEKLY_MODERATION_HOUR_MSK,
    DIGEST_WEEKLY_MODERATION_MINUTE_MSK,
    LLM_RETRY_ATTEMPTS,
    LLM_RETRY_BACKOFF_SECONDS,
    SOURCE_PREVIEW_TIMEOUT_SECONDS,
    TELEGRAPH_TIMEOUT_SECONDS,
    SOURCE_PAGE_HTML_MAX_CHARS,
    DIGEST_BACKFILL_MAX_MESSAGES,
    LLM_GATE_AI_RELEVANCE_CONFIDENCE_MIN,
    LLM_GATE_AI_RELEVANCE_ENABLED,
    LLM_GATE_AI_RELEVANCE_STRICT_FALLBACK,
    LLM_GATE_DUPLICATE_ENABLED,
    LLM_GATE_DUPLICATE_SIMILARITY,
    LLM_GATE_ENABLED,
    LLM_GATE_HISTORY_BACKFILL_PER_RUN,
    LLM_GATE_MAX_HISTORY_ITEMS,
    LLM_GATE_PROMO_CONFIDENCE_MIN,
    LLM_GATE_PROMO_ENABLED,
    LLM_GATE_WINDOW_DAYS,
    MOD_CHAT_ID,
    MODERATION_MAX_AGE_DAYS,
    MODERATION_MAX_PER_RUN,
    MODEL_ROUTING_ENABLED,
    PENDING_MAX_AGE_DAYS,
    PENDING_MAX_ITEMS,
    POST_REDIRECT_ENABLED,
    POST_REDIRECT_MIN_ANCHOR_SHARED,
    POST_REDIRECT_MIN_JACCARD,
    POST_REDIRECT_MIN_SHARED_TOKENS,
    POST_REDIRECT_WINDOW_HOURS,
    PROMO_TO_MODERATION,
    PUBLISH_PAIR_MODE,
    PUBLISHED_POSTS_PATH,
    PUBLIC_CHANGELOG_USERNAME,
    PUBLIC_CHANNEL_URL_EN,
    PUBLIC_USER_AGENT,
    QUALITY_REPORT_CHAT_ID,
    REJECTED_POSTS_CHAT_ID,
    RU_TELEGRAPH_AUTOPUBLISH_ENABLED,
    RU_TELEGRAPH_BLOG_ENABLED,
    RU_TELEGRAPH_BLOG_CHAT_ID,
    RU_TELEGRAPH_BLOG_USE_USER_CLIENT,
    RU_TELEGRAPH_REWRITE_ENABLED,
    READY_CHAT_ID,
    READY_CHAT_ID_RU,
    GITHUB_READY_CHAT_ID,
    GITHUB_READY_CHAT_ID_RU,
    GITHUB_AWESOME_READY_CHAT_ID,
    RELEASE_CURATION_ENABLED,
    RELEASE_CURATION_BURST_WINDOW_MINUTES,
    RELEASE_CURATION_MAX_CLAUSES,
    RELEASE_CURATION_WINDOW_HOURS,
    REDDIT_MODERATION_MAX_AGE_DAYS,
    REDDIT_VIDEO_MAX_DOWNLOAD_MB,
    REDDIT_VIDEO_MUX_ENABLED,
    REDDIT_VIDEO_MUX_TIMEOUT_SECONDS,
    RELEASEBOT_ENABLED,
    RU_TRANSLATION_REQUIRED,
    RSS_URL,
    RSS_URL_X,
    SAFETY_BLOCK_ON_PROTECTED_CHATS,
    TRANSLATION_FAIL_ALERT_THRESHOLD,
    TRANSLATION_FAIL_ALERT_WINDOW_MINUTES,
    TELEGRAPH_ACCESS_TOKEN,
    TELEGRAPH_API_URL,
    TELEGRAPH_AUTHOR_NAME,
    TELEGRAPH_AUTHOR_URL,
    TELEGRAPH_CHANNEL_URL,
    TELEGRAPH_MAX_MEDIA_ITEMS,
    TELEGRAM_USER_API_HASH,
    TELEGRAM_USER_API_ID,
    TELEGRAM_USER_SESSION_FILE,
    TOPIC_DUPLICATE_GUARD_ENABLED,
    TOPIC_DUPLICATE_ANCHOR_WINDOW_MINUTES,
    TOPIC_DUPLICATE_JACCARD_MIN,
    TOPIC_DUPLICATE_MAX_HISTORY_ITEMS,
    TOPIC_DUPLICATE_MIN_SHARED_TOKENS,
    TOPIC_DUPLICATE_RELAXED_ENABLED,
    TOPIC_DUPLICATE_RELAXED_MIN_JACCARD,
    TOPIC_DUPLICATE_RELAXED_MIN_SHARED_TOKENS,
    TOPIC_DUPLICATE_WINDOW_MINUTES,
    WEBSITES_RSS_URL,
    WEBSITES_RSS_URLS,
    WEBSITES_RSS_AUTOPUBLISH_ENABLED,
    SOURCE_DATE_CHECK_ENABLED,
    SOURCE_DATE_CHECK_TIMEOUT_SECONDS,
    SOURCE_DATE_CHECK_CACHE_TTL_SECONDS,
    SOURCE_DATE_CHECK_MISS_TTL_SECONDS,
    WEBSITES_SOURCE_DATE_MAX_PER_FEED,
    assert_runtime_safety,
    is_safe_url,
    _is_website_parser_source,
    get_feed_source_name,
    get_awesome_github_repos,
    get_github_repos,
    get_hf_hub_orgs,
    get_parser_sources,
    get_reddit_sources,
    get_x_sources,
    normalize_x_username,
    _PARSER_SPECIAL_SOURCE_MARKERS,
    parser_source_identity,
    save_awesome_github_repos,
    save_github_repos,
    save_hf_hub_orgs,
    save_parser_sources,
    save_reddit_sources,
    save_x_sources,
    WEBSITES_RSS_ENABLED,
    X_ACCESS_TOKEN,
    X_RSSAPP_ENABLED,
    X_RSSAPP_AUTOPUBLISH_ENABLED,
    X_RSSAPP_MERGE_NITTER_ENABLED,
    X_SOURCES_FILE,
    X_API_BASE_URL,
    X_AB_REPORT_DEFAULT_DAYS,
    X_AUTOPUBLISH_ALERT_CHECK_INTERVAL_MINUTES,
    X_AUTOPUBLISH_ALERT_ENABLED,
    X_AUTOPUBLISH_ALERT_LOOKBACK_DAYS,
    X_AUTOPUBLISH_ALERT_WINDOW_MINUTES,
    X_AUTOPUBLISH_DIGEST_THREAD_DAYS,
    X_AUTOPUBLISH_DIGEST_THREAD_ENABLED,
    X_AUTOPUBLISH_DIGEST_THREAD_MAX_ITEMS,
    X_AUTOPUBLISH_HF_THREAD_ENABLED,
    X_AUTOPUBLISH_HF_THREAD_MAX_ITEMS,
    X_AUTOPUBLISH_MAX_DIGEST_PER_DAY,
    X_AUTOPUBLISH_MAX_HF_PER_DAY,
    X_AUTOPUBLISH_MAX_REGULAR_PER_DAY,
    X_AUTOPUBLISH_DRY_RUN,
    X_AUTOPUBLISH_ENABLED,
    X_HASHTAG_AB_ENABLED,
    X_HASHTAG_AB_RATIO,
    X_HASHTAG_RULES,
    X_IDENTITY_BOOTSTRAP_ENABLED,
    X_MENTION_ENABLED,
    X_MENTION_MIN_ALIAS_CHARS,
    X_AUTOPUBLISH_MAX_POSTS_PER_DAY,
    X_AUTOPUBLISH_SOURCE_CHAT_ID,
    X_AUTOPUBLISH_SOURCE_CHAT_IDS,
    X_CLIENT_ID,
    X_CLIENT_SECRET,
    X_OAUTH1_ACCESS_TOKEN,
    X_OAUTH1_ACCESS_TOKEN_SECRET,
    X_OAUTH1_CONSUMER_KEY,
    X_OAUTH1_CONSUMER_SECRET,
    X_OAUTH2_TOKEN_URL,
    X_REFRESH_TOKEN,
    X_REQUEST_TIMEOUT_SECONDS,
    WEBSITE_PARSER_LABEL,
    HF_PAPERS_CACHE_TTL_SECONDS,
    HF_PAPERS_DEFAULT_LIMIT,
    HF_PAPERS_MAX_LOOKBACK_DAYS,
    HF_PAPERS_TIMEOUT_SECONDS,
    HF_PAPERS_MODERATION_CHAT_ID,
    HF_PAPERS_MODERATION_ENABLED,
    HF_PAPERS_MODERATION_HOUR_MSK,
    HF_PAPERS_MODERATION_ITEMS,
    HF_PAPERS_MODERATION_MINUTE_MSK,
    HF_PAPERS_MODERATION_REPEAT_WINDOW_DAYS,
    HF_PAPERS_MODERATION_WEEKDAY_MSK,
    HF_PAPERS_WEEKLY_MAX_ITEMS,
    is_public_footer_line,
    strip_public_footer_suffix,
)

from channel_backfill import fetch_public_channel_posts
from llm import (
    build_digest_categorized,
    build_digest_categorized_editorial,
    build_digest_x_thread_tweets,
    fetch_article_text,
    fetch_all_images_from_page,
    fetch_og_image,
    get_last_digest_pipeline_stats,
    generate_oneliner,
    generate_oneliner_ru,
    generate_oneliner_ru_strict,
    rewrite_ru_article_for_telegraph,
    translate_hf_summary_and_effect_ru_strict,
)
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
from publish_orchestrator import publish_pair_strict
from quality_gate import (
    classify_autopublish_signals,
    classify_x_autopublish_eligibility,
    classify_model,
    is_model_duplicate,
    is_promo,
    model_channel_for,
)
from release_curation import analyze_release_item, merge_release_oneliners
from reddit_video import cleanup_prepared_video, is_vreddit_video_url, prepare_reddit_video_file
from reddit_parser import (
    get_all_reddit_items,
    get_all_reddit_meme_items,
    get_last_reddit_filter_stats,
    is_reddit_meme_item,
    parse_reddit_url,
)
from rss import fetch_feed, get_all_parser_items, _normalize_link_for_dedupe, RssItem
from x_parser import get_all_x_items
from huggingface_papers import (
    fetch_recent_papers,
    select_papers_to_watch,
)
from github_releases import get_all_github_release_items, parse_github_repo
from huggingface_hub_updates import get_all_hf_hub_items, parse_hf_org
from storage import (
    get_event_audit_since,
    record_event_audit,
    record_event_audit_batch,
    claim_runtime_daily_slot,
    cleanup_pending,
    count_translation_failures_since,
    claim_publish,
    finalize_publish_claim,
    get_fetch_incidents_since,
    get_hf_watch_seen_since,
    get_pending_stats,
    get_published_posts_since,
    get_quality_counters_since,
    get_semantic_index_since,
    get_x_post_event_by_dedupe_key,
    get_x_post_events_since,
    get_runtime_state,
    get_runtime_state_json,
    set_runtime_state_json,
    is_already_published,
    is_seen,
    mark_seen,
    mark_seen_and_store,
    mark_model_seen,
    mark_hf_watch_seen,
    pop_pending,
    record_quality_audit,
    record_x_post_event,
    record_translation_failure,
    record_fetch_incident,
    release_runtime_daily_slot,
    remove_pending,
    restore_pending,
    save_channel_post,
    save_published_post,
    get_release_merge_post,
    save_release_merge_post,
    remove_release_merge_post,
    upsert_semantic_index_entry,
    set_runtime_state,
)
from x_api import XApiError, XPublisher

from bot_state import (
    RSS_POLL_LOCK,
    MOD_POLL_LOCK,
    PARSER_REFRESH_LOCK,
    _AUTO_PUBLISH_CACHE,
    _INGESTION_SOURCE_KEYS,
    _INGESTION_CACHE,
    _INGEST_FAST_TRIGGER_TS,
    _INGESTION_SEMAPHORES,
    BACKFILL_STOP_EVENT,
    BACKFILL_TASK,
    BACKFILL_STARTED_AT_TS,
    BACKFILL_STARTED_DAYS,
    RUNTIME_STATE_RSS_POLL_TS,
    RUNTIME_STATE_MOD_POLL_TS,
    RUNTIME_STATE_HF_MOD_DAY,
    RUNTIME_STATE_DIGEST_MOD_DAY,
    RUNTIME_STATE_X_WATCHDOG_LAST_ALERT_MID,
    RUNTIME_STATE_INGEST_STATUS_JSON,
    RUNTIME_STATE_INGEST_LAST_SUCCESS_PREFIX,
    _X_AUTOPUBLISH_DAILY_LIMIT_PREFIX,
    _X_AUTOPUBLISH_PREFIX_REGULAR,
    _X_AUTOPUBLISH_PREFIX_DIGEST,
    _X_AUTOPUBLISH_PREFIX_HF,
    _X_PUBLISHER,
    _X_AUTOPUBLISH_FROM_TS,
    _X_AUTOPUBLISH_TS_SKEW_SECONDS,
    _SOCIAL_PREFIX_RE,
    _X_DIGEST_RE,
    _X_HF_PAPERS_RE,
    _X_HF_PAPERS_PERIOD_RE,
    _X_HF_WATCH_CATEGORY_RE,
    _X_SOURCE_WORD_RE,
    _X_TWEET_TOO_LONG_RE,
    _STATUS_LINK_PATH_RE,
    _X_REPLY_RESTRICTED_RE,
    _HF_MODEL_LINE_RE,
    _HF_DESC_FIELD_RE,
    _HF_DOC_FILE_WORD_RE,
    _HF_CHANGE_SIGNAL_RE,
    _EMOJI_RETAG_SKIP_RE,
    _EN_CHANNEL_HANDLE_LINE,
    _RU_CHANNEL_HANDLE_LINE,
    _RU_BLOG_CHANNEL_HANDLE_LINE,
    _RU_BLOG_SOURCE_TOKEN,
    _RU_BLOG_TEXT_MAX_CHARS,
    _RU_BLOG_USER_CAPTION_MAX_CHARS,
    _RU_BLOG_USER_MEDIA_MAX_BYTES,
    _AIRELEASES_PUBLIC_URL,
    _FEEDRELAYBLOG_PUBLIC_URL,
    _PUBLIC_BLOG_HANDLE,
    _PUBLIC_CHANGELOG_HANDLE,
    _PUBLIC_EN_CHANNEL_HANDLE,
    _WEBSITES_SOURCE_DATE_FAIL_OPEN_HOSTS,
    _TELETHON_USER_CLIENT,
    _TELETHON_USER_CLIENT_LOCK,
    _HF_LATEST_EMOJI_ID,
    _HF_WATCH_CATEGORY_ORDER,
    _HF_WATCH_CATEGORY_RU,
    _RELEASE_VERSION_SUFFIX_TAIL_RE,
    _RELEASE_VERSION_PRERELEASE_RE,
    _RELEASE_INLINE_VERSION_LINKS_MAX,
    _TOPIC_TOKEN_RE,
    _TOPIC_STOPWORDS,
    _TOPIC_RELAXED_GENERIC,
    _TOPIC_LINK_ANCHOR_GENERIC,
    _TOPIC_TOKEN_ALIASES,
    _TOPIC_ENTITY_TOKENS,
    _TOPIC_FINANCE_EVENT_TOKENS,
    _TOPIC_MONEY_RE,
    _POST_REDIRECT_LABEL_EN,
    _POST_REDIRECT_LABEL_RU,
    _is_admin,
)

# ---------------------------------------------------------------------------
# Re-exports from extracted sub-modules (backward-compatible public API)
# ---------------------------------------------------------------------------
from utils import (  # noqa: E402,F401
    _append_text_link_entities,
    _count_digest_events,
    _esc,
    _entity_kind,
    _extract_first_http_url,
    _extract_photo_file_id,
    _extract_video_file_id,
    _fallback_title_from_link,
    _format_date_moscow,
    _has_cyrillic,
    _host_from_link,
    _html_tag_attr,
    _is_tg_link,
    _line_index_by_utf16_offset,
    _normalize_feed_marker,
    _paragraphize,
    _parse_backfill_days,
    _parse_backfill_mode,
    _parse_digest_days,
    _parse_positive_int_arg,
    _pub_date_to_ts,
    _run_blocking,
    _source_label_from_url,
    _split_message_by_lines,
    _utf16_len,
    _utf16_slice,
    _visible_digest_len,
    _x_metric_int,
)

from helpers.x_helpers import (  # noqa: E402,F401
    _build_digest_thread_tweets_for_x,
    _build_hf_papers_thread_tweets_for_x,
    _build_x_post_text,
    _cleanup_news_text_for_x,
    _compact_source_url_for_x_thread,
    _default_x_sources,
    _digest_image_path_for_x,
    _ensure_x_lead_emoji,
    _extract_hf_thread_rows_from_message,
    _extract_source_link_from_message,
    _extract_x_metrics,
    _get_x_publisher,
    _is_digest_text_for_x,
    _is_hf_papers_text_for_x,
    _is_x_hashtag_bucket,
    _is_x_reply_restricted_error,
    _is_x_tweet_too_long_error,
    _maybe_autopost_to_x,
    _maybe_autopost_to_x_from_publish_result,
    _normalize_x_hashtag,
    _parser_source_to_line,
    _resolve_local_media_path,
    _select_x_hashtag,
    _truncate_x_thread_part,
    _x_autopublish_source_chat_ids,
    _x_day_id_msk,
)

from helpers.hf_helpers import (  # noqa: E402,F401
    _build_hf_ru_item,
    _build_hf_watch_texts,
    _clean_hf_change_text,
    _collect_item_media_urls,
    _compact_hf_summary,
    _dedupe_hf_papers,
    _extract_channel_one_liner,
    _extract_hf_change_focus,
    _extract_hf_desc_fields,
    _fetch_article_text_for_item,
    _group_hf_watch_picks,
    _hf_model_revision_from_link,
    _hf_model_root_url_for_preview,
    _hf_owner_model_for_revision_link,
    _infer_hf_practical_effect_en,
    _is_distinct_hf_model_revisions_same_model,
    _is_distinct_hf_models_same_org,
    _is_hf_blog_parser_item,
    _is_hf_item,
    _normalize_hf_en_third_person,
    _normalize_hf_ru_effect_style,
    _normalize_hf_ru_news_style,
    _prepare_oneliner_inputs_for_item,
    _preview_probe_urls_for_item,
    _send_hf_latest,
)

from helpers.telegraph_helpers import (  # noqa: E402,F401
    _apply_ru_telegraph_to_post,
    _attach_ru_telegraph_button_for_publish_result,
    _build_ru_blog_channel_post_html,
    _build_ru_blog_channel_post_text,
    _build_ru_more_details_text_and_entities,
    _build_ru_telegraph_nodes,
    _download_media_buffer_for_user_sender,
    _get_ru_blog_user_client,
    _get_ru_telegraph_runtime_payload,
    _get_telethon_user_client,
    _maybe_build_ru_telegraph_link,
    _maybe_publish_ru_telegraph_blog_post,
    _public_source_link,
    _ru_telegraph_callback_key,
    _ru_telegraph_control_markup,
    _ru_telegraph_pending_payload,
    _send_ru_blog_post_via_user_client,
    _send_ru_telegraph_button_to_chat,
    _set_ru_telegraph_runtime_payload,
    create_telegra_ph_page,
)

from helpers.topic_helpers import (  # noqa: E402,F401
    _find_topic_redirect_post_url,
    _github_release_repo_tag,
    _is_topic_duplicate_hard_block,
    _is_distinct_github_release_tags_same_repo,
    _merge_topic_history_row,
    _resolve_topic_redirect_urls_for_publish,
    _topic_anchor_tokens_from_link,
    _topic_duplicate_reason as _canonical_topic_duplicate_reason,
    _topic_money_tokens,
    _topic_normalize_token,
    _topic_tokens_for_item,
    _topic_tokens_for_published_post,
    _topic_tokens_for_redirect_match,
    _topic_tokens_from_text,
)

from helpers.release_helpers import (  # noqa: E402,F401
    _build_release_versions_suffix,
    _coerce_release_version_links,
    _edit_or_reply_release_post,
    _is_releasebot_item,
    _merge_release_update_if_possible,
    _merge_release_version_links,
    _release_burst_group_key,
    _release_fallback_group_day,
    _release_merge_storage_keys,
    _release_version_display,
    _release_version_sort_key,
    _release_within_burst_window,
    _save_release_merge_anchor,
    _strip_release_versions_tail,
    _translate_ru_strict_with_retry,
)

from helpers.digest_helpers import (  # noqa: E402,F401
    _clean_digest_one_liner,
    _collect_digest_posts,
    _digest_image_source,
    _fetch_digest_channel_posts_via_telethon,
    _resolve_local_image_path,
    _send_digest_photo,
    _send_digest_text_html,
    _send_digest_with_image,
    _split_posts_by_channel,
)

from helpers.ingest_helpers import (  # noqa: E402,F401
    _autopublish_items_from_ingestion_cache,
    _autopublish_signal_allowlist,
    _autopublish_signal_source,
    _autopublish_signal_source_allowlist,
    _collect_all_items,
    _collect_parser_autopublish_candidates,
    _get_auto_publish_from_cache,
    _ingest_fetch_github_items_with_stats,
    _ingest_fetch_hf_items_with_stats,
    _ingest_fetch_rssapp_items_with_stats,
    _ingest_fetch_websites_parser_items_with_stats,
    _ingest_horizon_days,
    _is_reddit_item,
    _is_signal_filter_source_enabled,
    _items_for_auto_publish,
    _items_for_auto_publish_with_stats,
    _prioritize_items_by_signal,
    _signal_score,
    _source_bucket_for_item,
)

from helpers.moderation_helpers import (  # noqa: E402,F401
    _blocked_audit_event,
    _build_channel_post_url,
    _build_mod_message,
    _extract_channel_one_liner,
    _filter_moderation_items_by_age,
    _filter_parser_sources_by_allowlist,
    _get_parser_extra_items_for_mod,
    _hf_model_root_url_for_preview,
    _ingest_fast_trigger_source_enabled,
    _ingest_fetch_source_items_with_stats,
    _ingest_head_signature,
    _ingest_timeout_for_source,
    _ingestion_status_snapshot,
    _is_llm_gate_target_item,
    _is_parser_autopublish_allowed,
    _is_parser_core_source,
    _item_from_payload,
    _items_for_moderation,
    _items_for_moderation_from_cache_with_stats,
    _items_for_moderation_with_stats,
    _llm_gate_decision,
    _maybe_send_translation_alert,
    _normalize_parser_autopublish_marker,
    _parser_pub_date_needs_source_verification,
    _parser_source_autopublish_marker,
    _payload_from_item,
    _preview_probe_urls_for_item,
    _publish_item_to_ready_channels,
    _quality_block_callback_key,
    _quality_block_payload,
    _quality_reason_text,
    _record_event_for_item,
    _rejected_post_audit_text,
    _resolve_ready_targets_for_item,
    _run_ingest_source,
    _semantic_history_from_published,
    _send_mod_message,
    _send_rejected_post_audit,
    _send_to_moderation_with_reason,
    _store_ingestion_status_snapshot,
    _websites_rss_urls,
)

from helpers.media_helpers import (  # noqa: E402,F401
    _enrich_x_item_media,
    _download_photo_for_telegram,
    _first_text_link_url,
    _github_opengraph_fallback_url,
    _is_githubassets_image_url,
    _looks_like_image_payload,
    _media_fallback_candidates,
    _send_photo_from_fallback_candidates,
    _send_photo_with_retry,
    _send_ru_text_with_optional_media,
    _send_video_with_fallbacks,
    _should_try_local_photo_upload,
    _video_url_candidates,
)

from helpers.backfill_helpers import (  # noqa: E402,F401
    _backfill_process_mod_items,
    _backfill_process_one_auto_item,
    _backfill_record_quality_counts,
    _build_emoji_retag_payload,
    _edit_message_text_or_caption,
    _is_backfill_cancel_requested,
    _is_backfill_changelog_direct_item,
    _is_backfill_running,
    _parse_emoji_retag_args,
    _run_backfill_job,
    _should_backfill_route_to_moderation,
)


def _topic_normalize_token(token: str) -> str:
    raw = (token or "").strip().lower()
    if not raw:
        return ""
    return _TOPIC_TOKEN_ALIASES.get(raw, raw)


def _topic_money_tokens(text: str) -> set[str]:
    raw = (text or "").lower()
    if not raw:
        return set()
    out: set[str] = set()
    for m in _TOPIC_MONEY_RE.finditer(raw):
        try:
            amount = float((m.group(1) or "").strip())
        except Exception:
            continue
        suffix = (m.group(2) or "").strip().lower()
        if suffix in {"t", "tn", "trillion"}:
            amount_b = amount * 1000.0
        else:
            amount_b = amount
        value = int(round(amount_b))
        if value <= 0 or value > 200000:
            continue
        out.add(f"amtb{value}")
    return out


def _select_approve_emoji_id(
    title: str,
    link: str,
    description: str,
    one_liner_en: str,
    one_liner_ru: str,
) -> str:
    if not APPROVE_LOGO_EMOJI_ENABLED:
        return CUSTOM_EMOJI_ID
    if not APPROVE_LOGO_EMOJI_RULES:
        return CUSTOM_EMOJI_ID
    parsed = urlsplit((link or "").strip())
    haystack = " ".join([
        title or "",
        link or "",
        parsed.netloc or "",
        parsed.path or "",
        parsed.query or "",
        one_liner_en or "",
        one_liner_ru or "",
        description or "",
    ]).lower()
    if not haystack.strip():
        return CUSTOM_EMOJI_ID

    best_idx = None
    best_emoji_id = ""
    for emoji_id, keywords in APPROVE_LOGO_EMOJI_RULES:
        local_best = None
        for kw in keywords:
            needle = (kw or "").strip().lower()
            if not needle:
                continue
            pos = haystack.find(needle)
            if pos >= 0 and (local_best is None or pos < local_best):
                local_best = pos
        if local_best is None:
            continue
        if best_idx is None or local_best < best_idx:
            best_idx = local_best
            best_emoji_id = emoji_id
    if best_emoji_id:
        return best_emoji_id
    return CUSTOM_EMOJI_ID


def _esc(s: str) -> str:
    return html.escape(str(s or ""), quote=False)


def _strip_social_prefix(text: str) -> str:
    out = (text or "").strip()
    prev = None
    while out and out != prev:
        prev = out
        out = _SOCIAL_PREFIX_RE.sub("", out).strip()
    return out


def _is_hf_item(item: Optional[RssItem]) -> bool:
    feed_url = (getattr(item, "feed_url", None) or "").strip().lower()
    return bool(feed_url.startswith("hf:"))


def _is_hf_blog_parser_item(item: Optional[RssItem]) -> bool:
    feed_url = (getattr(item, "feed_url", None) or "").strip().lower()
    if feed_url.startswith("parser:hf_blog_feed"):
        return True
    link = (getattr(item, "link", None) or "").strip().lower()
    return "huggingface.co/blog/" in link


def _extract_hf_desc_fields(description: str) -> dict[str, str]:
    desc = (description or "").strip()
    out: dict[str, str] = {}
    for m in _HF_DESC_FIELD_RE.finditer(desc):
        key = (m.group(1) or "").strip().lower()
        value = (m.group(2) or "").strip()
        if key and value and key not in out:
            out[key] = value
    return out


def _clean_hf_change_text(text: str) -> str:
    out = _strip_social_prefix(text or "")
    out = re.sub(r"^\s*(?:for|with|to)\s+", "", out, flags=re.I)
    out = _HF_DOC_FILE_WORD_RE.sub(" ", out)
    out = re.sub(r"\s+", " ", out).strip(" .;:-")
    return out


def _extract_hf_change_focus(title: str, description: str) -> str:
    fields = _extract_hf_desc_fields(description)
    candidates = []
    change_field = (fields.get("change") or "").strip()
    if change_field:
        candidates.append(change_field)
    title_raw = (title or "").strip()
    if ":" in title_raw and " updated " in title_raw.lower():
        candidates.append(title_raw.split(":", 1)[1].strip())
    for raw in candidates:
        clean = _clean_hf_change_text(raw)
        if not clean:
            continue
        if _HF_DOC_FILE_WORD_RE.search(clean):
            continue
        if len(clean.split()) < 3 and not _HF_CHANGE_SIGNAL_RE.search(clean):
            continue
        return clean[:260]
    return ""


def _prepare_oneliner_inputs_for_item(
    item: Optional[RssItem],
    title: str,
    description: str,
    article_text: str,
) -> tuple[str, str, str]:
    desc = (description or "").strip()
    text = (article_text or "").strip()
    if _is_hf_blog_parser_item(item):
        # Для HF blog в основных EN/RU каналах держим внешний newsroom тон,
        # без формулировок "Hugging Face discusses/explains ...".
        hf_style_hint = (
            "Use an external newsroom voice in third person. "
            "Do not frame as the author's own voice and avoid 'Hugging Face discusses/explains'. "
            "Lead with the concrete claim/result and one practical detail."
        )
        return desc, text, hf_style_hint
    if not _is_hf_item(item):
        return desc, text, ""

    model_line = ""
    m_model = _HF_MODEL_LINE_RE.search(desc)
    if m_model:
        model_line = (m_model.group(1) or "").strip()
    if not model_line:
        model_line = _strip_social_prefix(title or "").strip()

    fields = _extract_hf_desc_fields(desc)
    task = (fields.get("task") or "").strip()
    focus = _extract_hf_change_focus(title, desc)

    parts = []
    if model_line:
        parts.append(model_line)
    if task:
        parts.append(f"task={task}")
    if focus:
        parts.append(f"functional_change={focus}")
    parts.append(
        "instruction=Summarize only what changed in the new model version "
        "(capabilities, behavior, limits, performance); ignore file-edit wording and repository housekeeping details."
    )
    prepared_desc = "; ".join(parts).strip()[:1200]
    return prepared_desc, "", ""


def _fetch_article_text_for_item(item: Optional[RssItem], link: str, max_chars: int, description: str) -> str:
    if _is_hf_item(item):
        return ""
    title = ""
    if isinstance(item, dict):
        title = (item.get("title") or "").strip()
    elif item is not None:
        title = (getattr(item, "title", None) or "").strip()
    return fetch_article_text(link, max_chars, description, title_hint=title)


def _collect_item_media_urls(item: Optional[RssItem]) -> list[str]:
    urls: list[str] = []
    seen: set[str] = set()
    if item is None:
        return urls
    media_urls = getattr(item, "media_urls", None) or []
    if not media_urls:
        media_url = (getattr(item, "media_url", None) or "").strip()
        if media_url:
            media_urls = [media_url]
    for raw in media_urls:
        url = (raw or "").strip()
        if not url or url in seen:
            continue
        seen.add(url)
        urls.append(url)
        if len(urls) >= TELEGRAPH_MAX_MEDIA_ITEMS:
            break
    return urls


def _source_label_from_url(url: str) -> str:
    host = (urlsplit((url or "").strip()).netloc or "").lower()
    if host.startswith("www."):
        host = host[4:]
    return host or "источник"


def _public_source_link(url: str) -> str:
    raw = (url or "").strip()
    if not raw:
        return raw
    try:
        p = urlsplit(raw)
    except Exception:
        return raw
    host = (p.netloc or "").strip().lower()
    if host.startswith("www."):
        host = host[4:]
    path = (p.path or "").strip()
    if not path:
        return raw
    m = _STATUS_LINK_PATH_RE.match(path)
    if not m:
        return raw
    user = (m.group(1) or "").strip()
    sid = (m.group(2) or "").strip()
    if not user or not sid:
        return raw
    if host == "nitter.net" or host.startswith("nitter.") or host.endswith(".nitter.net"):
        return f"https://x.com/{user}/status/{sid}"
    if host in {"twitter.com", "mobile.twitter.com"}:
        return f"https://x.com/{user}/status/{sid}"
    return raw


def _is_social_host_for_telegraph_media_enrichment(url: str) -> bool:
    raw = (url or "").strip()
    if not raw:
        return False
    try:
        host = (urlsplit(raw).netloc or "").strip().lower()
    except Exception:
        return False
    if host.startswith("www."):
        host = host[4:]
    if host in {"x.com", "twitter.com", "mobile.twitter.com", "nitter.net"}:
        return True
    if host.startswith("nitter.") or host.endswith(".nitter.net"):
        return True
    return False


# YouTube: watch?v=ID, youtu.be/ID. Vimeo: vimeo.com/ID
_YOUTUBE_EMBED_RE = re.compile(
    r"(?i)(?:youtube\\.com/watch\\?v=|youtu\\.be/)([a-zA-Z0-9_-]{11})"
)
_VIMEO_EMBED_RE = re.compile(r"(?i)vimeo\\.com/(?:video/)?(\\d+)")
_DIRECT_VIDEO_EXT = (".mp4", ".webm", ".ogg", ".mov")


def _telegraph_video_node(video_url: str) -> Optional[dict]:
    """Собрать Node для встраивания видео: iframe для YouTube/Vimeo, video для прямых ссылок."""
    vurl = (video_url or "").strip()
    if not vurl:
        return None
    try:
        _ = urlsplit(vurl)
    except Exception:
        return None
    m = _YOUTUBE_EMBED_RE.search(vurl)
    if m:
        embed_src = f"https://www.youtube.com/embed/{m.group(1)}"
        return {
            "tag": "figure",
            "children": [
                {"tag": "iframe", "attrs": {"src": embed_src}},
                {"tag": "figcaption", "children": ["Видео"]},
            ],
        }
    m = _VIMEO_EMBED_RE.search(vurl)
    if m:
        embed_src = f"https://player.vimeo.com/video/{m.group(1)}"
        return {
            "tag": "figure",
            "children": [
                {"tag": "iframe", "attrs": {"src": embed_src}},
                {"tag": "figcaption", "children": ["Видео"]},
            ],
        }
    if any(vurl.lower().endswith(ext) for ext in _DIRECT_VIDEO_EXT):
        return {
            "tag": "figure",
            "children": [
                {"tag": "video", "attrs": {"src": vurl}},
                {"tag": "figcaption", "children": ["Видео"]},
            ],
        }
    return {
        "tag": "figure",
        "children": [
            {"tag": "video", "attrs": {"src": vurl}},
            {"tag": "figcaption", "children": ["Видео"]},
        ],
    }


def _build_ru_telegraph_nodes(
    *,
    paragraphs: list[str],
    original_url: str,
    media_urls: list[str],
    video_url: str = "",
    channel_url: str = "",
) -> list[dict]:
    nodes: list[dict] = []
    src_url = (original_url or "").strip()
    src_label = _source_label_from_url(src_url)

    cleaned_paragraphs: list[str] = []
    for raw in paragraphs or []:
        text = re.sub(r"\s+", " ", (raw or "").strip()).strip(" \"'«»")
        if len(text) >= 25:
            cleaned_paragraphs.append(text)

    lead_img = ""
    for raw in media_urls or []:
        candidate = (raw or "").strip()
        if not candidate:
            continue
        candidate_lc = candidate.lower()
        if "/emoji/" in candidate_lc or candidate_lc.endswith(".svg") or ".svg?" in candidate_lc:
            continue
        lead_img = candidate
        break

    if lead_img:
        lead_caption_children: list = ["Источник фото: "]
        if src_url:
            lead_caption_children.append({"tag": "a", "attrs": {"href": src_url}, "children": [src_label]})
        else:
            lead_caption_children.append(lead_img)
        nodes.append(
            {
                "tag": "figure",
                "children": [
                    {"tag": "img", "attrs": {"src": lead_img}},
                    {"tag": "figcaption", "children": lead_caption_children},
                ],
            }
        )

    video_node = None
    if (video_url or "").strip():
        video_node = _telegraph_video_node(video_url.strip())

    video_inserted = False
    for idx, paragraph in enumerate(cleaned_paragraphs):
        nodes.append({"tag": "p", "children": [paragraph]})
        if idx == 0 and video_node:
            nodes.append(video_node)
            video_inserted = True

    if video_node and not video_inserted:
        nodes.append(video_node)
    elif (video_url or "").strip() and not video_node:
        vurl = video_url.strip()
        nodes.append(
            {
                "tag": "p",
                "children": [
                    "Видео: ",
                    {"tag": "a", "attrs": {"href": vurl}, "children": [vurl]},
                ],
            }
        )

    if src_url:
        nodes.append(
            {
                "tag": "p",
                "children": [
                    {"tag": "strong", "children": ["Оригинальная статья: "]},
                    {"tag": "a", "attrs": {"href": src_url}, "children": [src_url]},
                ],
            }
        )

    channel_href = (channel_url or "").strip() or PUBLIC_CHANNEL_URL_EN
    nodes.append(
        {
            "tag": "p",
            "children": [
                {"tag": "a", "attrs": {"href": _AIRELEASES_PUBLIC_URL}, "children": [_PUBLIC_CHANGELOG_HANDLE]},
                " • ",
                {"tag": "a", "attrs": {"href": channel_href}, "children": [_PUBLIC_EN_CHANNEL_HANDLE]},
                " • ",
                {"tag": "a", "attrs": {"href": _FEEDRELAYBLOG_PUBLIC_URL}, "children": [_PUBLIC_BLOG_HANDLE]},
            ],
        }
    )
    return nodes


_MANUAL_NEWS_URL_RE = re.compile(r"""https?://[^\s<>"']+""", flags=re.IGNORECASE)
_HTML_TITLE_RE = re.compile(r"""<title[^>]*>(.*?)</title>""", flags=re.IGNORECASE | re.DOTALL)


def _extract_first_http_url(raw_text: str) -> str:
    text = (raw_text or "").strip()
    if not text:
        return ""
    m = _MANUAL_NEWS_URL_RE.search(text)
    if not m:
        return ""
    url = (m.group(0) or "").strip().rstrip(").,;!?'\"")
    if url.lower().startswith(("http://", "https://")):
        return url
    return ""


def _fallback_title_from_link(link: str) -> str:
    raw = (link or "").strip()
    if not raw:
        return "AI update"
    try:
        p = urlsplit(raw)
        slug = (p.path or "/").rstrip("/").split("/")[-1]
        slug = re.sub(r"\.[a-z0-9]{2,6}$", "", slug, flags=re.I)
        slug = re.sub(r"[-_]+", " ", slug).strip()
        if len(slug) >= 4:
            return slug[:180]
        host = (p.netloc or "").lower().removeprefix("www.")
        return host[:120] if host else "AI update"
    except Exception:
        return "AI update"


def _fetch_source_preview_for_url(url: str) -> tuple[str, str, list[str], str]:
    target = (url or "").strip()
    if not target:
        return "", "", [], ""
    resolved_url = target
    title = ""
    description = ""
    media_urls: list[str] = []
    seen_media: set[str] = set()

    try:
        resp = requests.get(
            target,
            timeout=SOURCE_PREVIEW_TIMEOUT_SECONDS,
            headers={
                "User-Agent": _SOURCE_PAGE_USER_AGENT,
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            },
        )
        resp.raise_for_status()
        resolved_url = (resp.url or target).strip() or target
        html_text = (resp.text or "")[:SOURCE_PAGE_HTML_MAX_CHARS]

        for m in _META_TAG_RE.finditer(html_text):
            tag = m.group(0) or ""
            key = (
                _html_tag_attr(tag, "property")
                or _html_tag_attr(tag, "name")
                or _html_tag_attr(tag, "itemprop")
            ).strip().lower()
            content = html.unescape((_html_tag_attr(tag, "content") or "").strip())
            if not key or not content:
                continue
            if key in {"og:title", "twitter:title", "title"} and not title:
                title = content
                continue
            if key in {"og:description", "twitter:description", "description"} and not description:
                description = content
                continue
            if key in {"og:image", "og:image:url", "twitter:image", "twitter:image:src"}:
                media = content.strip()
                if media.startswith("//"):
                    media = "https:" + media
                if media and not media.lower().startswith(("http://", "https://")):
                    media = urljoin(resolved_url, media)
                if not media or media in seen_media:
                    continue
                seen_media.add(media)
                media_urls.append(media)
                if len(media_urls) >= TELEGRAPH_MAX_MEDIA_ITEMS:
                    break

        if not title:
            m = _HTML_TITLE_RE.search(html_text)
            if m:
                title = html.unescape(m.group(1) or "")
    except Exception as e:
        logger.warning("manual RU article preview fetch failed for %s: %s", target[:180], e)

    title = re.sub(r"\s+", " ", (title or "").strip())[:240]
    description = re.sub(r"\s+", " ", (description or "").strip())[:700]
    if not title:
        title = _fallback_title_from_link(resolved_url)
    return title, description, media_urls, resolved_url


def create_telegra_ph_page(
    title_ru: str,
    paragraphs: list[str],
    original_url: str,
    media_urls: list[str],
    video_url: str = "",
) -> str:
    token = (TELEGRAPH_ACCESS_TOKEN or "").strip()
    if not token:
        raise RuntimeError("TELEGRAPH_ACCESS_TOKEN is empty")

    page_title = re.sub(r"\s+", " ", (title_ru or "").strip())[:120] or "AI News (RU)"
    nodes = _build_ru_telegraph_nodes(
        paragraphs=paragraphs,
        original_url=original_url,
        media_urls=media_urls,
        video_url=video_url,
        channel_url=TELEGRAPH_CHANNEL_URL,
    )
    if not nodes:
        raise RuntimeError("Telegraph content is empty")

    payload = {
        "access_token": token,
        "title": page_title,
        "author_name": TELEGRAPH_AUTHOR_NAME,
        "author_url": TELEGRAPH_AUTHOR_URL,
        "content": json.dumps(nodes, ensure_ascii=False),
        "return_content": False,
    }
    api_base = (TELEGRAPH_API_URL or "https://api.telegra.ph").rstrip("/")
    resp = requests.post(f"{api_base}/createPage", data=payload, timeout=TELEGRAPH_TIMEOUT_SECONDS)
    resp.raise_for_status()
    body = resp.json()
    if not body.get("ok"):
        raise RuntimeError(str(body.get("error") or "unknown telegraph error"))
    result = body.get("result") or {}
    page_url = (result.get("url") or "").strip()
    if not page_url:
        path = (result.get("path") or "").strip().lstrip("/")
        if path:
            page_url = f"https://telegra.ph/{path}"
    if not page_url:
        raise RuntimeError("telegraph createPage returned empty url")
    return page_url


async def _queue_manual_url_candidate(
    context: ContextTypes.DEFAULT_TYPE,
    source_url: str,
) -> dict:
    src = (source_url or "").strip()
    if not src:
        raise RuntimeError("empty source url")
    title_hint, description_hint, media_urls, resolved_url = await _run_blocking(
        _fetch_source_preview_for_url,
        src,
    )
    if not resolved_url:
        resolved_url = src

    title = (title_hint or _fallback_title_from_link(resolved_url) or "AI update").strip()[:220]
    description = (description_hint or title)[:700]
    dedupe = _normalize_link_for_dedupe(resolved_url) or hashlib.sha1(resolved_url.encode("utf-8")).hexdigest()[:16]
    callback_seed = f"{dedupe}:{time.time()}:{resolved_url}"
    callback_key = "murl_" + hashlib.sha1(callback_seed.encode("utf-8")).hexdigest()[:12]

    item = RssItem(
        title=title,
        link=resolved_url,
        pub_date=datetime.now(tz=ZoneInfo("UTC")).isoformat(),
        description=description,
        dedupe_key=dedupe,
        callback_key=callback_key,
        feed_url="manual:source_page",
        media_url=(media_urls[0] if media_urls else None),
        media_urls=media_urls,
        video_url=None,
    )
    item = await _run_blocking(_enrich_x_item_media, item)
    payload = _payload_from_item(item, auto_publish=False)
    await _run_blocking(mark_seen_and_store, dedupe, callback_key, payload)
    await _send_mod_message(context, int(MOD_CHAT_ID), item)
    return {
        "callback_key": callback_key,
        "dedupe_key": dedupe,
        "resolved_url": resolved_url,
        "title": title,
        "media_count": len(media_urls),
    }

# --- Module-level constants for source date parsing ---
_SOURCE_PAGE_USER_AGENT = PUBLIC_USER_AGENT
_SOURCE_PUBDATE_CACHE: dict[str, tuple[float, float, str]] = {}
_JSON_LD_RE = re.compile(
    r"""<script[^>]+type=["']application/ld\+json["'][^>]*>(.*?)</script>""",
    flags=re.IGNORECASE | re.DOTALL,
)
_META_TAG_RE = re.compile(r"""<meta\s+[^>]*>""", flags=re.IGNORECASE)
_TIME_TAG_RE = re.compile(r"""<time\s+[^>]*>""", flags=re.IGNORECASE)
_H1_TAG_RE = re.compile(r"""<h1\b[^>]*>.*?</h1>""", flags=re.IGNORECASE | re.DOTALL)
_JS_PUBLISHED_RE = re.compile(
    r"""(?i)(?:\\?["'](?:publishedOn|published_at|publishedAt|publishDate|datePublished|publicationDate|publication_date)\\?["']\s*:\s*\\?["']([^"']+)\\?["'])"""
)
_VISIBLE_PUBDATE_RE = re.compile(
    r"""\b(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"""
    r"""Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|"""
    r"""Dec(?:ember)?)\s+\d{1,2},\s+\d{4}\b|\b\d{4}-\d{2}-\d{2}\b""",
    flags=re.IGNORECASE,
)
_SOURCE_DATE_META_KEYS = {
    "article:published_time",
    "og:published_time",
    "parsely-pub-date",
    "publishdate",
    "pubdate",
    "datepublished",
    "citation_publication_date",
    "dc.date",
    "dc.date.issued",
    "date",
    "itemprop:datepublished",
    "itemprop:datecreated",
}
_SOURCE_DATE_JSON_KEY_PRIORITY = {
    "datepublished": 0,
    "publishedon": 0,
    "published_at": 0,
    "publishedat": 0,
    "publishdate": 0,
    "publicationdate": 0,
    "publication_date": 0,
    "pubdate": 0,
    "datecreated": 1,
    "createdat": 1,
    "created_at": 1,
}

_CYRILLIC_RE = re.compile(r"[А-Яа-яЁё]")

_MANUAL_NEWS_URL_RE = re.compile(r"^https?://[^\s]{8,}$", flags=re.I)
_HTML_TITLE_RE = re.compile(r"<title[^>]*>([^<]+)</title>", flags=re.I | re.DOTALL)

async def _maybe_build_ru_telegraph_link(
    *,
    item: Optional[RssItem],
    title: str,
    link: str,
    description: str,
    article_text: str,
    one_liner_ru: str,
    out_payload: Optional[dict] = None,
) -> str:
    if not RU_TELEGRAPH_REWRITE_ENABLED:
        return ""
    if not (link or "").strip():
        return ""
    if not (TELEGRAPH_ACCESS_TOKEN or "").strip():
        logger.warning("RU Telegraph enabled but TELEGRAPH_ACCESS_TOKEN is empty; fallback to original link")
        return ""
    media_urls = _collect_item_media_urls(item)
    if (
        link
        and len(media_urls) < TELEGRAPH_MAX_MEDIA_ITEMS
        and not _is_social_host_for_telegraph_media_enrichment(link)
    ):
        try:
            page_media = await _run_blocking(
                fetch_all_images_from_page,
                link,
                TELEGRAPH_MAX_MEDIA_ITEMS,
                8,
            )
        except Exception as media_err:
            logger.warning(
                "RU Telegraph media enrichment failed for %s: %s",
                (link or "")[:140],
                media_err,
            )
            page_media = []
        seen_media = set(media_urls)
        for raw_media in page_media or []:
            media = (raw_media or "").strip()
            if not media or media in seen_media:
                continue
            media_lc = media.lower()
            if "/emoji/" in media_lc or media_lc.endswith(".svg") or ".svg?" in media_lc:
                continue
            seen_media.add(media)
            media_urls.append(media)
            if len(media_urls) >= TELEGRAPH_MAX_MEDIA_ITEMS:
                break
    video_url = (getattr(item, "video_url", None) or "").strip() if item else ""
    try:
        title_ru, paragraphs = await _run_blocking(
            rewrite_ru_article_for_telegraph,
            title,
            link,
            description,
            article_text,
            one_liner_ru,
            8,
        )
        title_ru = re.sub(r"\s+", " ", (title_ru or "").strip()).strip(" \"'«»")[:120]
        if not title_ru or not _CYRILLIC_RE.search(title_ru):
            title_ru = "Новость"
        clean_paragraphs: list[str] = []
        for raw_paragraph in paragraphs or []:
            paragraph = re.sub(r"\s+", " ", str(raw_paragraph or "").strip()).strip(" \"'«»")
            if len(paragraph) < 25:
                continue
            if not _CYRILLIC_RE.search(paragraph):
                continue
            clean_paragraphs.append(paragraph)
        paragraphs = clean_paragraphs[:8] or ["Подробнее см. оригинал по ссылке ниже."]
        page_url = await _run_blocking(
            create_telegra_ph_page,
            title_ru,
            paragraphs,
            link,
            media_urls,
            video_url,
        )
        if isinstance(out_payload, dict):
            out_payload.clear()
            out_payload.update(
                {
                    "title_ru": title_ru,
                    "paragraphs": list(paragraphs or []),
                    "original_url": (link or "").strip(),
                    "telegraph_url": page_url,
                    "media_urls": list(media_urls or []),
                    "video_url": (video_url or "").strip(),
                }
            )
        logger.info("RU Telegraph page created: %s", page_url)
        return page_url
    except Exception as e:
        logger.warning("RU Telegraph creation failed for %s: %s", (link or "")[:140], e)
        return ""


def _set_ru_telegraph_runtime_payload(item: Optional[RssItem], payload: Optional[dict]) -> None:
    if item is None:
        return
    try:
        if isinstance(payload, dict) and payload:
            setattr(item, "_ru_telegraph_runtime_payload", dict(payload))
        elif hasattr(item, "_ru_telegraph_runtime_payload"):
            delattr(item, "_ru_telegraph_runtime_payload")
    except Exception:
        return


def _get_ru_telegraph_runtime_payload(item: Optional[RssItem]) -> dict:
    if item is None:
        return {}
    try:
        payload = getattr(item, "_ru_telegraph_runtime_payload", None)
    except Exception:
        payload = None
    if not isinstance(payload, dict):
        return {}
    return dict(payload)


def _build_ru_blog_channel_post_text(
    *,
    title_ru: str,
    paragraphs: list[str],
    source_url: str,
    max_total_chars: int = _RU_BLOG_TEXT_MAX_CHARS,
) -> tuple[str, list]:
    title_clean = re.sub(r"\s+", " ", (title_ru or "").strip()).strip(" \"'«»")
    cleaned_paragraphs: list[str] = []
    for raw in paragraphs or []:
        clean = re.sub(r"\s+", " ", (raw or "").strip()).strip(" \"'«»")
        if len(clean) >= 25:
            cleaned_paragraphs.append(clean)
    content_parts: list[str] = []
    if title_clean:
        content_parts.append(f"✨ {title_clean}")
    content_parts.extend(cleaned_paragraphs)
    body = "\n\n".join(content_parts).strip() or "RU longread"

    suffix = f"\n\n{_RU_BLOG_SOURCE_TOKEN}\n{_RU_BLOG_CHANNEL_HANDLE_LINE}"
    safe_total = max(400, int(max_total_chars or _RU_BLOG_TEXT_MAX_CHARS))
    max_body_len = max(200, safe_total - len(suffix))
    if len(body) > max_body_len:
        trimmed = body[:max_body_len].rstrip()
        if trimmed and not trimmed.endswith("…"):
            trimmed = trimmed[:-1].rstrip() + "…"
        body = trimmed or body[:max_body_len]

    text = f"{body}{suffix}"
    entities: list = []
    if title_clean:
        entities.append(
            MessageEntity(
                type=MessageEntity.BOLD,
                offset=_utf16_len("✨ "),
                length=_utf16_len(title_clean),
            )
        )
    src = (source_url or "").strip()
    if src:
        entities.append(
            MessageEntity(
                type=MessageEntity.TEXT_LINK,
                offset=_utf16_len(body + "\n\n"),
                length=_utf16_len(_RU_BLOG_SOURCE_TOKEN),
                url=src,
            )
        )
    return text, entities


def _build_ru_blog_channel_post_html(
    *,
    title_ru: str,
    paragraphs: list[str],
    source_url: str,
    max_total_chars: int = _RU_BLOG_USER_CAPTION_MAX_CHARS,
) -> str:
    text, _ = _build_ru_blog_channel_post_text(
        title_ru=title_ru,
        paragraphs=paragraphs,
        source_url=source_url,
        max_total_chars=max_total_chars,
    )
    lines = text.split("\n")
    out: list[str] = []
    src = (source_url or "").strip()
    for idx, line in enumerate(lines):
        if idx == 0 and line.startswith("✨ "):
            out.append(f"✨ <b>{html.escape(line[2:])}</b>")
            continue
        if src and line == _RU_BLOG_SOURCE_TOKEN:
            out.append(
                f'<a href="{html.escape(src, quote=True)}">{html.escape(_RU_BLOG_SOURCE_TOKEN)}</a>'
            )
            continue
        out.append(html.escape(line))
    return "\n".join(out)


async def _get_telethon_user_client(*, require_ru_blog_mode: bool = False):
    global _TELETHON_USER_CLIENT
    if require_ru_blog_mode and not RU_TELEGRAPH_BLOG_USE_USER_CLIENT:
        return None
    if TELEGRAM_USER_API_ID <= 0 or not (TELEGRAM_USER_API_HASH or "").strip():
        if require_ru_blog_mode:
            logger.warning("RU blog user mode enabled but TELEGRAM_USER_API_ID/HASH are not configured")
        else:
            logger.warning("digest telethon mode: TELEGRAM_USER_API_ID/HASH are not configured")
        return None

    try:
        if _TELETHON_USER_CLIENT is not None and _TELETHON_USER_CLIENT.is_connected():
            return _TELETHON_USER_CLIENT
    except Exception:
        _TELETHON_USER_CLIENT = None

    async with _TELETHON_USER_CLIENT_LOCK:
        try:
            if _TELETHON_USER_CLIENT is not None and _TELETHON_USER_CLIENT.is_connected():
                return _TELETHON_USER_CLIENT
        except Exception:
            _TELETHON_USER_CLIENT = None
        try:
            from telethon import TelegramClient
        except Exception as e:
            if require_ru_blog_mode:
                logger.warning("RU blog user mode: telethon import failed: %s", e)
            else:
                logger.warning("digest telethon mode: telethon import failed: %s", e)
            return None

        session_path = (TELEGRAM_USER_SESSION_FILE or "/data/telethon_user_session").strip()
        try:
            client = TelegramClient(session_path, TELEGRAM_USER_API_ID, TELEGRAM_USER_API_HASH)
        except Exception as e:
            if require_ru_blog_mode:
                logger.warning("RU blog user mode: failed to create Telethon session (%s): %s", session_path, e)
            else:
                logger.warning("digest telethon mode: failed to create session (%s): %s", session_path, e)
            return None
        try:
            await client.connect()
            if not await client.is_user_authorized():
                if require_ru_blog_mode:
                    logger.warning("RU blog user mode: Telethon session is not authorized (%s)", session_path)
                else:
                    logger.warning("digest telethon mode: session is not authorized (%s)", session_path)
                await client.disconnect()
                return None
        except Exception as e:
            if require_ru_blog_mode:
                logger.warning("RU blog user mode: failed to init Telethon client: %s", e)
            else:
                logger.warning("digest telethon mode: failed to init Telethon client: %s", e)
            try:
                await client.disconnect()
            except Exception:
                pass
            return None

        _TELETHON_USER_CLIENT = client
        logger.info("Telethon user client enabled (session=%s)", session_path)
        return _TELETHON_USER_CLIENT


async def _get_ru_blog_user_client():
    return await _get_telethon_user_client(require_ru_blog_mode=True)


def _download_media_buffer_for_user_sender(
    media_url: str,
    *,
    max_bytes: int = _RU_BLOG_USER_MEDIA_MAX_BYTES,
    default_ext: str = ".jpg",
):
    src = (media_url or "").strip()
    if not src.startswith(("http://", "https://")):
        return None
    try:
        resp = requests.get(
            src,
            timeout=TELEGRAPH_TIMEOUT_SECONDS,
            stream=True,
            headers={
                "User-Agent": _SOURCE_PAGE_USER_AGENT,
                "Accept": "*/*",
            },
        )
        resp.raise_for_status()
        content_type = (resp.headers.get("Content-Type") or "").lower()
        ext = Path(urlsplit(src).path or "").suffix.lower()
        if ext not in {".jpg", ".jpeg", ".png", ".webp", ".gif", ".mp4", ".mov", ".webm"}:
            if "png" in content_type:
                ext = ".png"
            elif "webp" in content_type:
                ext = ".webp"
            elif "gif" in content_type:
                ext = ".gif"
            elif "mp4" in content_type:
                ext = ".mp4"
            elif "video" in content_type:
                ext = ".mov"
            else:
                ext = default_ext
        chunks: list[bytes] = []
        total = 0
        for chunk in resp.iter_content(chunk_size=65_536):
            if not chunk:
                continue
            chunks.append(chunk)
            total += len(chunk)
            if total > max_bytes:
                return None
        payload = b"".join(chunks)
        if len(payload) < 128:
            return None
        stream = BytesIO(payload)
        stream.name = f"media{ext}"
        return stream
    except Exception:
        return None


async def _send_ru_blog_post_via_user_client(
    *,
    chat_id: int,
    post_html: str,
    media_url: str = "",
    video_url: str = "",
) -> dict:
    client = await _get_ru_blog_user_client()
    if client is None:
        return {}
    target = int(chat_id)
    media = (video_url or media_url or "").strip()
    stream = None
    try:
        if media:
            default_ext = ".mp4" if video_url else ".jpg"
            stream = await _run_blocking(
                _download_media_buffer_for_user_sender,
                media,
                max_bytes=_RU_BLOG_USER_MEDIA_MAX_BYTES,
                default_ext=default_ext,
            )
            file_arg = stream or media
            sent = await client.send_file(
                target,
                file=file_arg,
                caption=post_html,
                parse_mode="html",
                link_preview=False,
            )
            message_id = int(getattr(sent, "id", 0) or getattr(sent, "message_id", 0) or 0)
            return {"chat_id": target, "message_id": message_id, "edit_kind": "caption"}
        sent = await client.send_message(
            target,
            message=post_html,
            parse_mode="html",
            link_preview=False,
        )
        message_id = int(getattr(sent, "id", 0) or getattr(sent, "message_id", 0) or 0)
        return {"chat_id": target, "message_id": message_id, "edit_kind": "text"}
    except Exception as e:
        logger.warning("RU blog user-mode publish failed for chat %s: %s", target, e)
        return {}
    finally:
        if stream is not None:
            try:
                stream.close()
            except Exception:
                pass


async def _maybe_publish_ru_telegraph_blog_post(
    context: ContextTypes.DEFAULT_TYPE,
    item: Optional[RssItem],
    *,
    source: str,
) -> dict:
    if not RU_TELEGRAPH_BLOG_ENABLED:
        return {}
    blog_chat = (RU_TELEGRAPH_BLOG_CHAT_ID or "").strip()
    if not blog_chat:
        return {}
    src_name = (source or "").strip().lower()
    if src_name.startswith("backfill"):
        return {}

    payload = _get_ru_telegraph_runtime_payload(item)
    if not payload:
        return {}
    source_url = (payload.get("original_url") or "").strip()
    title_ru = (payload.get("title_ru") or "").strip()
    paragraphs = payload.get("paragraphs")
    if not source_url or not isinstance(paragraphs, list) or not paragraphs:
        return {}
    media_url = ""
    for raw_media in payload.get("media_urls") or []:
        cand = (raw_media or "").strip()
        if cand:
            media_url = cand
            break
    if not media_url:
        media_url = (getattr(item, "media_url", None) or "").strip() if item else ""
    video_url = (payload.get("video_url") or "").strip()
    if not video_url and item is not None:
        video_url = (getattr(item, "video_url", None) or "").strip()
    if RU_TELEGRAPH_BLOG_USE_USER_CLIENT:
        post_html = _build_ru_blog_channel_post_html(
            title_ru=title_ru,
            paragraphs=paragraphs,
            source_url=source_url,
            max_total_chars=_RU_BLOG_USER_CAPTION_MAX_CHARS,
        )
        user_ref = await _send_ru_blog_post_via_user_client(
            chat_id=int(blog_chat),
            post_html=post_html,
            media_url=media_url,
            video_url=video_url,
        )
        if user_ref:
            logger.info(
                "RU blog post published (user mode): chat=%s msg=%s source=%s",
                user_ref.get("chat_id"),
                user_ref.get("message_id"),
                src_name or "auto",
            )
            return user_ref
    post_text, entities = _build_ru_blog_channel_post_text(
        title_ru=title_ru,
        paragraphs=paragraphs,
        source_url=source_url,
        max_total_chars=_RU_BLOG_TEXT_MAX_CHARS,
    )
    try:
        ref = await _send_ready_post_to_channel(
            context=context,
            chat_id=int(blog_chat),
            ready_text=post_text,
            entities=entities,
            media_url=(media_url or None),
            video_url=(video_url or None),
            log_prefix="RU blog: ",
            share_lang="ru",
        )
        logger.info(
            "RU blog post published: chat=%s msg=%s source=%s",
            ref.get("chat_id"),
            ref.get("message_id"),
            src_name or "auto",
        )
        return ref
    except Exception as e:
        logger.warning("RU blog publish failed for %s: %s", source_url[:140], e)
        return {}


def _ru_telegraph_callback_key(seed: str) -> str:
    raw = (seed or "").strip() or f"seed:{time.time()}"
    return "tgh_" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


def _ru_telegraph_pending_payload(
    *,
    item: RssItem,
    one_liner_ru: str,
    source: str,
    ru_post_ref: Optional[dict] = None,
    ru_ready_text: str = "",
    ru_emoji_id: str = "",
) -> tuple[str, dict]:
    dedupe_base = (item.dedupe_key or _normalize_link_for_dedupe(item.link) or "").strip()
    dedupe_key = f"ru_telegraph:{dedupe_base}:{int(time.time() * 1000)}"
    callback_key = _ru_telegraph_callback_key(f"{dedupe_key}:{source}")
    payload = _payload_from_item(item, auto_publish=False, extra={"dedupe_key": dedupe_key})
    payload.update(
        {
            "kind": "ru_telegraph",
            "one_liner_ru": (one_liner_ru or "").strip(),
            "telegraph_source": (source or "").strip(),
        }
    )
    ref = ru_post_ref or {}
    if ref:
        payload.update(
            {
                "ru_post_chat_id": int(ref.get("chat_id") or 0),
                "ru_post_message_id": int(ref.get("message_id") or 0),
                "ru_post_edit_kind": (ref.get("edit_kind") or "text"),
            }
        )
    if (ru_ready_text or "").strip():
        payload["ru_post_text"] = (ru_ready_text or "").strip()
    if (ru_emoji_id or "").strip():
        payload["ru_post_emoji_id"] = (ru_emoji_id or "").strip()
    return callback_key, payload


def _ru_telegraph_control_markup(callback_key: str, telegraph_url: str = "") -> InlineKeyboardMarkup:
    key = (callback_key or "").strip()
    url = (telegraph_url or "").strip()
    rows = []
    if url:
        rows.append([InlineKeyboardButton("Открыть перевод", url=url)])
        rows.append([InlineKeyboardButton("Перерайтить", callback_data=f"TGHRU::{key}")])
        rows.append([InlineKeyboardButton("Добавить в пост", callback_data=f"TGHRU_APPLY::{key}")])
    else:
        rows.append([InlineKeyboardButton("Перевести статью", callback_data=f"TGHRU::{key}")])
    return InlineKeyboardMarkup(rows)


def _build_ru_more_details_text_and_entities(
    ready_text_ru: str,
    telegraph_url: str,
    emoji_id: str = "",
) -> tuple[str, list]:
    text = (ready_text_ru or "").strip()
    if not text:
        raise RuntimeError("RU post text is empty")
    url = (telegraph_url or "").strip()
    if not url:
        raise RuntimeError("Telegraph URL is empty")
    lines = text.splitlines()
    if not lines:
        raise RuntimeError("RU post lines are empty")
    first_line = lines[0]
    if re.search(r"\s*[—-]\s*подробнее\b", first_line, flags=re.I):
        first_line = re.sub(r"(\s*[—-]\s*)подробнее\b", r"\1подробнее", first_line, count=1, flags=re.I)
    elif re.search(r"\s*[—-]\s*ссылка\b", first_line, flags=re.I):
        first_line = re.sub(r"\s*[—-]\s*ссылка\b", " — подробнее", first_line, count=1, flags=re.I)
    else:
        first_line = f"{first_line} — подробнее"
    lines[0] = first_line
    updated_text = "\n".join(lines).strip()
    link_token = "подробнее"
    link_pos = updated_text.find(link_token)
    if link_pos < 0:
        raise RuntimeError("Could not place 'подробнее' token")

    emoji_custom_id = (emoji_id or "").strip() or CUSTOM_EMOJI_ID
    emoji_char = "🦞"
    entities = [
        MessageEntity(
            type="custom_emoji",
            offset=0,
            length=_utf16_len(emoji_char),
            custom_emoji_id=emoji_custom_id,
        ),
        MessageEntity(
            type=MessageEntity.TEXT_LINK,
            offset=_utf16_len(updated_text[:link_pos]),
            length=_utf16_len(link_token),
            url=url,
        ),
    ]
    return updated_text, entities


async def _apply_ru_telegraph_to_post(context: ContextTypes.DEFAULT_TYPE, payload: dict) -> tuple[bool, str, str]:
    url = (payload.get("telegraph_url") or "").strip()
    if not url:
        return False, "Telegraph URL is empty", ""
    chat_id = int(payload.get("ru_post_chat_id") or 0)
    message_id = int(payload.get("ru_post_message_id") or 0)
    edit_kind = (payload.get("ru_post_edit_kind") or "text").strip().lower()
    ready_text_ru = (payload.get("ru_post_text") or "").strip()
    emoji_id = (payload.get("ru_post_emoji_id") or "").strip()
    if chat_id == 0 or message_id == 0:
        return False, "RU post reference is missing", ""
    try:
        updated_text, updated_entities = _build_ru_more_details_text_and_entities(
            ready_text_ru,
            url,
            emoji_id=emoji_id,
        )
    except Exception as e:
        return False, str(e), ""
    try:
        if edit_kind == "caption":
            await context.bot.edit_message_caption(
                chat_id=chat_id,
                message_id=message_id,
                caption=updated_text,
                caption_entities=updated_entities,
            )
        else:
            await context.bot.edit_message_text(
                chat_id=chat_id,
                message_id=message_id,
                text=updated_text,
                entities=updated_entities,
                disable_web_page_preview=True,
            )
        return True, "", updated_text
    except Exception as e:
        return False, str(e), ""


async def _send_ru_telegraph_button_to_chat(
    context: ContextTypes.DEFAULT_TYPE,
    item: RssItem,
    one_liner_ru: str,
    *,
    chat_id: Optional[int],
    source: str,
    ru_post_ref: Optional[dict] = None,
    ru_ready_text: str = "",
    ru_emoji_id: str = "",
) -> None:
    if not RU_TELEGRAPH_REWRITE_ENABLED:
        return
    if not (TELEGRAPH_ACCESS_TOKEN or "").strip():
        logger.warning("RU Telegraph enabled but TELEGRAPH_ACCESS_TOKEN is empty; button will not be attached")
        return
    if not chat_id:
        return
    callback_key, payload = _ru_telegraph_pending_payload(
        item=item,
        one_liner_ru=one_liner_ru or "",
        source=source,
        ru_post_ref=ru_post_ref,
        ru_ready_text=ru_ready_text,
        ru_emoji_id=ru_emoji_id,
    )
    await _run_blocking(restore_pending, callback_key, payload)
    button = _ru_telegraph_control_markup(callback_key)
    try:
        await context.bot.send_message(
            chat_id=int(chat_id),
            text="RU longread: создать перевод статьи в Telegraph?",
            disable_web_page_preview=True,
            reply_markup=button,
        )
    except Exception as e:
        await _run_blocking(remove_pending, callback_key)
        logger.warning("RU Telegraph control button send failed: chat_id=%s err=%s", chat_id, e)


async def _attach_ru_telegraph_button_for_publish_result(
    context: ContextTypes.DEFAULT_TYPE,
    item: RssItem,
    result,
    *,
    chat_id: Optional[int],
    source: str,
) -> None:
    await _send_ru_telegraph_button_to_chat(
        context=context,
        item=item,
        one_liner_ru=getattr(result, "one_liner_ru", "") or "",
        chat_id=chat_id,
        source=source,
    )


def _is_tg_link(url: str) -> bool:
    parsed = urlsplit((url or "").strip())
    host = (parsed.netloc or "").lower()
    return host in {"t.me", "telegram.me", "telegram.dog"}


def _utf16_slice(text: str, offset: int, length: int) -> str:
    if not text:
        return ""
    try:
        raw = text.encode("utf-16-le")
        start = max(0, int(offset)) * 2
        end = start + max(0, int(length)) * 2
        return raw[start:end].decode("utf-16-le", errors="ignore")
    except Exception:
        return ""


def _entity_kind(entity) -> str:
    kind = str(getattr(entity, "type", "") or "").strip().lower()
    if kind:
        return kind
    name = entity.__class__.__name__.strip().lower()
    if "texturl" in name or name.endswith("text_link"):
        return "text_link"
    if name.endswith("url") or "entityurl" in name:
        return "url"
    return name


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


def _line_index_by_utf16_offset(text: str, offset_u16: int) -> Optional[int]:
    if offset_u16 < 0:
        return None
    cur = 0
    lines = (text or "").splitlines()
    for idx, line in enumerate(lines):
        start = cur
        end = start + _utf16_len(line)
        if start <= offset_u16 <= end:
            return idx
        cur = end + 1  # "\n"
    return None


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
    hashtag: str = "",
) -> str:
    body = _ensure_x_lead_emoji(_cleanup_news_text_for_x(news_text))
    source = (source_url or "").strip() or (fallback_url or "").strip()
    tag = _normalize_x_hashtag(hashtag)
    if not body and not source:
        return ""
    parts = []
    if body:
        parts.append(body)
    if source:
        parts.append(source)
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
    posts_en, _posts_ru = _split_posts_by_channel(posts)
    return await _run_blocking(
        build_digest_x_thread_tweets,
        posts_en,
        days,
        (digest_post_url or "").strip(),
        int(X_AUTOPUBLISH_DIGEST_THREAD_MAX_ITEMS or 12),
    )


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
        if _is_x_hashtag_bucket(chat_id, int(message_id)):
            candidate = _select_x_hashtag(news_text, source_url, post_url)
            if candidate:
                ab_group = "B"
                hashtag = candidate
        text = _build_x_post_text(news_text, source_url, post_url, hashtag=hashtag)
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
                "x autopost dry-run message_id=%s ab=%s hashtag=%s text=%s",
                message_id,
                ab_group,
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
        if (not thread_tweets) and hashtag and _is_x_tweet_too_long_error(err_text):
            try:
                text_no_tag = _build_x_post_text(news_text, source_url, post_url, hashtag="")
                post_id = await _run_blocking(publisher.create_post, text_no_tag)
                text = text_no_tag
                hashtag = ""
                ab_group = "A_RETRY_NO_TAG"
                logger.info(
                    "x autopost length fallback succeeded message_id=%s post_id=%s",
                    message_id,
                    post_id,
                )
            except Exception as e2:
                await _run_blocking(release_runtime_daily_slot, slot_prefix, day_id)
                logger.warning("x autopost failed message_id=%s: %s", message_id, e2)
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
            chat_id=int(chat_id),
            message_id=int(message_id),
            source_url=(source_url or "").strip() or (post_url or "").strip(),
            text=text,
        )
        logger.info(
            "x autopost success message_id=%s post_id=%s ab=%s hashtag=%s",
            message_id,
            post_id,
            ab_group,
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


def _reddit_engagement_plain(item: RssItem) -> str:
    """Для опубликованного поста: компактно, без n/a и (fallback)."""
    score = getattr(item, "reddit_score", None)
    comments = getattr(item, "reddit_comments", None)
    parts = []
    if score is not None:
        parts.append(f"↑{score}")
    if comments is not None:
        parts.append(f"💬{comments}")
    return " | ".join(parts) if parts else ""


def _reddit_engagement_html(item: RssItem) -> str:
    """Для модерации: с пометкой fallback если метрики из comments RSS."""
    score = getattr(item, "reddit_score", None)
    comments = getattr(item, "reddit_comments", None)
    source = (getattr(item, "reddit_metrics_source", None) or "").strip().lower()
    upvotes_text = str(score) if score is not None else "n/a"
    comments_text = str(comments) if comments is not None else "n/a"
    suffix = " (fallback)" if source == "comments_rss" else ""
    return f"↑{_esc(upvotes_text)} | 💬{_esc(comments_text)}{_esc(suffix)}"


async def _record_quality_count(
    event: str,
    count: int,
    *,
    reason: str = "",
    model_id: str = "",
    dedupe_key: str = "",
    source: str = "",
) -> None:
    n = int(count or 0)
    if n <= 0:
        return
    await _run_blocking(
        record_quality_audit,
        event,
        reason,
        model_id,
        dedupe_key,
        source,
        n,
    )


def _html_tag_attr(tag: str, attr: str) -> str:
    m = re.search(
        rf"""\b{re.escape(attr)}\s*=\s*(['"])(.*?)\1""",
        tag or "",
        flags=re.IGNORECASE | re.DOTALL,
    )
    return (m.group(2) if m else "").strip()


def _parse_publication_candidate_ts(raw_value: str) -> float:
    text = html.unescape(str(raw_value or "")).strip().strip("\"'")
    if not text:
        return 0.0
    text = text.replace("\\/", "/").replace('\\"', '"').strip("\\")
    text = re.sub(r"\s+", " ", text)
    if len(text) > 120:
        return 0.0
    normalized = text
    normalized = normalized.replace(" UTC", "+00:00").replace(" utc", "+00:00")
    normalized = re.sub(
        r"(\.\d{6})\d+(?=(?:Z|[+-]\d{2}:?\d{2})?$)",
        r"\1",
        normalized,
    )
    ts = _pub_date_to_ts(normalized)
    if ts <= 0:
        for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%B %d, %Y", "%b %d, %Y", "%d %B %Y"):
            try:
                dt = datetime.strptime(normalized, fmt).replace(tzinfo=ZoneInfo("UTC"))
                ts = dt.timestamp()
                break
            except Exception:
                continue
    if ts <= 0:
        return 0.0
    now_ts = time.time()
    # sanity: отсекаем странные даты в далёком будущем/прошлом.
    if ts < 946684800 or ts > (now_ts + 2 * 86400):
        return 0.0
    return ts


def _collect_json_date_candidates(node, out: list[tuple[int, str, str]]) -> None:
    if isinstance(node, dict):
        for key, value in node.items():
            k = str(key or "").strip().lower()
            if isinstance(value, str):
                pr = _SOURCE_DATE_JSON_KEY_PRIORITY.get(k)
                if pr is not None:
                    out.append((pr, value, f"json:{k}"))
            elif isinstance(value, (dict, list)):
                _collect_json_date_candidates(value, out)
    elif isinstance(node, list):
        for row in node:
            _collect_json_date_candidates(row, out)


def _extract_source_publication_ts_from_html(page_html: str) -> tuple[float, str]:
    html_text = page_html or ""
    if not html_text:
        return 0.0, "empty_html"
    candidates: list[tuple[int, str, str]] = []

    h1_match = _H1_TAG_RE.search(html_text)
    if h1_match:
        # Many article pages expose the publication date as visible text right next to the hero H1.
        # Prefer that local date over unrelated "publishedOn" values from related-post blobs later in the page.
        window_start = max(0, h1_match.start() - 256)
        window_end = min(len(html_text), h1_match.end() + 2048)
        window_html = html_text[window_start:window_end]
        window_text = html.unescape(re.sub(r"<[^>]+>", " ", window_html))
        window_text = re.sub(r"\s+", " ", window_text)
        for match in _VISIBLE_PUBDATE_RE.finditer(window_text):
            raw_value = (match.group(0) or "").strip()
            if raw_value:
                candidates.append((-1, raw_value, "visible:h1_date"))

    for m in _JSON_LD_RE.finditer(html_text):
        payload = html.unescape((m.group(1) or "").strip())
        if not payload:
            continue
        payload = re.sub(r"^\s*//<!\[CDATA\[", "", payload)
        payload = re.sub(r"//\]\]>\s*$", "", payload)
        try:
            data = json.loads(payload)
        except Exception:
            continue
        _collect_json_date_candidates(data, candidates)

    for m in _JS_PUBLISHED_RE.finditer(html_text):
        val = (m.group(1) or "").strip()
        if val:
            candidates.append((0, val, "js:published"))

    for m in _META_TAG_RE.finditer(html_text):
        tag = m.group(0) or ""
        key = (
            _html_tag_attr(tag, "property")
            or _html_tag_attr(tag, "name")
            or _html_tag_attr(tag, "itemprop")
        ).strip().lower()
        content = (_html_tag_attr(tag, "content") or "").strip()
        if not key or not content:
            continue
        key_norm = key
        if key_norm in {"datepublished", "datecreated"}:
            key_norm = f"itemprop:{key_norm}"
        if key_norm in _SOURCE_DATE_META_KEYS:
            candidates.append((0, content, f"meta:{key_norm}"))

    for m in _TIME_TAG_RE.finditer(html_text):
        tag = m.group(0) or ""
        value = (_html_tag_attr(tag, "datetime") or _html_tag_attr(tag, "content")).strip()
        if value:
            candidates.append((2, value, "time:datetime"))

    if not candidates:
        return 0.0, "not_found"

    best_by_priority: dict[int, tuple[float, str]] = {}
    for pr, raw_value, source in candidates:
        ts = _parse_publication_candidate_ts(raw_value)
        if ts <= 0:
            continue
        prev = best_by_priority.get(pr)
        if prev is None or ts < prev[0]:
            best_by_priority[pr] = (ts, source)

    if not best_by_priority:
        return 0.0, "not_found"

    pr = sorted(best_by_priority.keys())[0]
    ts, source = best_by_priority[pr]
    return ts, source


def _resolve_source_publication_ts_from_page(link: str) -> tuple[float, str]:
    if not SOURCE_DATE_CHECK_ENABLED:
        return 0.0, "disabled"
    url = (link or "").strip()
    if not url:
        return 0.0, "missing_link"
    link_key = _normalize_link_for_dedupe(url)
    now_ts = time.time()
    cached = _SOURCE_PUBDATE_CACHE.get(link_key)
    if cached and cached[1] > now_ts:
        return cached[0], cached[2]

    ts = 0.0
    source = "not_found"
    try:
        resp = requests.get(
            url,
            timeout=max(3, int(SOURCE_DATE_CHECK_TIMEOUT_SECONDS or 10)),
            headers={
                "User-Agent": _SOURCE_PAGE_USER_AGENT,
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            },
        )
        if int(resp.status_code or 0) >= 400:
            source = f"http_{int(resp.status_code)}"
        else:
            ts, source = _extract_source_publication_ts_from_html(resp.text or "")
    except Exception as e:
        source = f"error:{e.__class__.__name__}"

    ttl = (
        max(60, int(SOURCE_DATE_CHECK_CACHE_TTL_SECONDS or 21600))
        if ts > 0
        else max(30, int(SOURCE_DATE_CHECK_MISS_TTL_SECONDS or 1800))
    )
    _SOURCE_PUBDATE_CACHE[link_key] = (ts, now_ts + ttl, source)
    return ts, source


def _apply_verified_pub_date(item: RssItem, ts: float, source: str) -> None:
    if ts <= 0:
        return
    dt = datetime.fromtimestamp(ts, tz=ZoneInfo("UTC"))
    item.pub_date = dt.isoformat()
    if source:
        setattr(item, "pub_date_source", source)


def _pub_date_to_ts(pub_date: Optional[str]) -> float:
    """Единый парсинг даты в timestamp для корректной сортировки (ISO, только дата, RFC 2822)."""
    if not (pub_date or "").strip():
        return 0.0
    raw = (pub_date or "").strip().replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(raw)
    except Exception:
        try:
            from email.utils import parsedate_to_datetime
            dt = parsedate_to_datetime(pub_date)
        except Exception:
            return 0.0
    if getattr(dt, "tzinfo", None) is None:
        dt = dt.replace(tzinfo=ZoneInfo("UTC"))
    return dt.timestamp()


def _format_date_moscow(pub_date: str) -> str:
    """Перевести дату в московское время. pub_date — ISO, только дата или RFC 2822."""
    if not (pub_date or "").strip():
        return pub_date or "—"
    raw = (pub_date or "").strip().replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(raw)
    except Exception:
        try:
            from email.utils import parsedate_to_datetime
            dt = parsedate_to_datetime(pub_date)
        except Exception:
            return pub_date
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=ZoneInfo("UTC"))
    moscow = dt.astimezone(ZoneInfo("Europe/Moscow"))
    return moscow.strftime("%Y-%m-%d %H:%M МСК")


def _utf16_len(s: str) -> int:
    return len((s or "").encode("utf-16-le")) // 2


def _append_text_link_entities(
    line_text: str,
    entities: list,
    token_links: Optional[list[tuple[str, str]]],
) -> None:
    if not token_links:
        return
    used_ranges: list[tuple[int, int]] = []
    for row in token_links:
        if not isinstance(row, tuple) or len(row) != 2:
            continue
        token = (row[0] or "").strip()
        url = (row[1] or "").strip()
        if not token or not url:
            continue
        start = line_text.find(token)
        while start >= 0:
            end = start + len(token)
            overlap = any(not (end <= s or start >= e) for s, e in used_ranges)
            if not overlap:
                break
            start = line_text.find(token, start + 1)
        if start < 0:
            continue
        end = start + len(token)
        used_ranges.append((start, end))
        entities.append(
            MessageEntity(
                type=MessageEntity.TEXT_LINK,
                offset=_utf16_len(line_text[:start]),
                length=_utf16_len(token),
                url=url,
            )
        )


def _paragraphize(text: str, max_chars_per_paragraph: int = 320) -> str:
    """Если текст длинный и без абзацев — разбить по предложениям на абзацы."""
    if not text or len(text) <= max_chars_per_paragraph:
        return text
    if "\n\n" in text:
        return text
    sentences = re.split(r"(?<=[.!?])\s+", text)
    if len(sentences) <= 1:
        return text
    chunks = []
    current = []
    current_len = 0
    for s in sentences:
        s = s.strip()
        if not s:
            continue
        if current and current_len + len(s) + 1 > max_chars_per_paragraph:
            chunks.append(" ".join(current))
            current = [s]
            current_len = len(s)
        else:
            current.append(s)
            current_len += len(s) + (1 if current else 0)
    if current:
        chunks.append(" ".join(current))
    return "\n\n".join(chunks)


def _is_admin(user_id: Optional[int]) -> bool:
    if user_id is None:
        return False
    return bool(ADMIN_IDS and user_id in ADMIN_IDS)


def _is_public_channel_post_url(url: str) -> bool:
    raw = (url or "").strip()
    return bool(re.match(r"^https://t\.me/(?!c/)[A-Za-z0-9_]{3,}/\d+$", raw))


def _parse_public_channel_post_ref(post_url: str) -> Optional[tuple[str, int]]:
    raw = (post_url or "").strip()
    match = re.match(r"^https://t\.me/(?!c/)([A-Za-z0-9_]{3,})/(\d+)$", raw)
    if not match:
        return None
    try:
        return match.group(1), int(match.group(2))
    except Exception:
        return None


def _share_button_text_for_lang(lang: str) -> tuple[str, str]:
    lang_s = (lang or "").strip().lower()
    if lang_s == "ru":
        return CHANNEL_SHARE_LABEL_RU, CHANNEL_SHARE_TEXT_RU
    return CHANNEL_SHARE_LABEL_EN, CHANNEL_SHARE_TEXT_EN


def _share_lang_for_chat_id(chat_id: Optional[int]) -> str:
    chat_s = str(chat_id or "").strip()
    ru_chat_ids = {
        str(chat_id).strip()
        for chat_id in (
            READY_CHAT_ID_RU,
            GITHUB_READY_CHAT_ID_RU,
            RU_TELEGRAPH_BLOG_CHAT_ID,
        )
        if str(chat_id or "").strip()
    }
    return "ru" if chat_s and chat_s in ru_chat_ids else "en"


def _share_button_style_for_post_url(post_url: str) -> str:
    ref = _parse_public_channel_post_ref(post_url)
    if ref is None:
        return CHANNEL_SHARE_BUTTON_STYLE
    username, _message_id = ref
    if PUBLIC_CHANGELOG_USERNAME and username.lower() == PUBLIC_CHANGELOG_USERNAME:
        return CHANNEL_SHARE_BUTTON_STYLE_AIRELEASES
    return CHANNEL_SHARE_BUTTON_STYLE


def _build_inline_share_query(post_url: str, share_lang: str = "en") -> str:
    ref = _parse_public_channel_post_ref(post_url)
    if ref is None:
        return ""
    username, message_id = ref
    lang_s = "ru" if str(share_lang or "").strip().lower() == "ru" else "en"
    return f"share {lang_s} {username} {message_id}"


def _build_inline_share_start_payload(post_url: str, share_lang: str = "en") -> str:
    ref = _parse_public_channel_post_ref(post_url)
    if ref is None:
        return ""
    username, message_id = ref
    lang_s = "ru" if str(share_lang or "").strip().lower() == "ru" else "en"
    return f"sh_{lang_s}_{username}_{message_id}"


def _parse_inline_share_query(query: str) -> Optional[dict]:
    raw = " ".join(str(query or "").strip().split())
    match = re.match(r"^share\s+(en|ru)\s+([A-Za-z0-9_]{3,})\s+(\d+)$", raw, flags=re.I)
    if not match:
        return None
    share_lang = "ru" if match.group(1).lower() == "ru" else "en"
    chat_username = match.group(2)
    try:
        message_id = int(match.group(3))
    except Exception:
        return None
    return {
        "share_lang": share_lang,
        "chat_username": chat_username,
        "message_id": message_id,
        "post_url": f"https://t.me/{chat_username}/{message_id}",
    }


def _parse_inline_share_start_payload(payload: str) -> Optional[dict]:
    raw = " ".join(str(payload or "").strip().split())
    match = re.match(r"^sh_(en|ru)_([A-Za-z0-9_]{3,})_(\d+)$", raw, flags=re.I)
    if not match:
        return None
    return _parse_inline_share_query(
        f"share {'ru' if match.group(1).lower() == 'ru' else 'en'} {match.group(2)} {match.group(3)}"
    )


def _build_inline_share_message_text(post_url: str, share_lang: str = "en") -> str:
    public_url = (post_url or "").strip()
    if not _is_public_channel_post_url(public_url):
        return public_url
    _, share_text = _share_button_text_for_lang(share_lang)
    share_prefix = share_text.rstrip()
    if share_prefix and not share_prefix.endswith(":"):
        share_prefix = f"{share_prefix}:"
    return f"{share_prefix}\n{public_url}" if share_prefix else public_url


def _build_inline_share_picker_markup(post_url: str, share_lang: str = "en") -> Optional[InlineKeyboardMarkup]:
    public_url = (post_url or "").strip()
    if not _is_public_channel_post_url(public_url):
        return None
    label, _ = _share_button_text_for_lang(share_lang)
    inline_query = _build_inline_share_query(public_url, share_lang=share_lang)
    if not inline_query:
        return None
    button_style = _share_button_style_for_post_url(public_url)
    button = InlineKeyboardButton(
        text=label,
        switch_inline_query_chosen_chat=SwitchInlineQueryChosenChat(
            query=inline_query,
            allow_user_chats=True,
            allow_bot_chats=False,
            allow_group_chats=True,
            allow_channel_chats=True,
        ),
        api_kwargs={"style": button_style},
    )
    return InlineKeyboardMarkup([[button]])


def _build_channel_share_markup(post_url: str, share_lang: str = "en") -> Optional[InlineKeyboardMarkup]:
    if not CHANNEL_SHARE_BUTTONS_ENABLED:
        return None
    public_url = (post_url or "").strip()
    if not _is_public_channel_post_url(public_url):
        return None
    label, _ = _share_button_text_for_lang(share_lang)
    button_style = _share_button_style_for_post_url(public_url)
    button = InlineKeyboardButton(
        text=label,
        url=f"https://t.me/share/url?url={quote(public_url, safe='')}",
        api_kwargs={"style": button_style},
    )
    return InlineKeyboardMarkup([[button]])


def _is_channel_share_row(row, expected_label: str) -> bool:
    buttons = list(row or [])
    if len(buttons) != 1:
        return False
    button = buttons[0]
    if not hasattr(button, "to_dict"):
        return False
    button_dict = button.to_dict()
    button_url = (button_dict.get("url") or "").strip()
    button_text = (button_dict.get("text") or "").strip()
    switch_obj = button_dict.get("switch_inline_query_chosen_chat")
    switch_query = ""
    if isinstance(switch_obj, dict):
        switch_query = (switch_obj.get("query") or "").strip()
    bot_username = (BOT_USERNAME or "").strip().lstrip("@")
    deep_link_prefix = f"https://t.me/{bot_username}?start=sh_" if bot_username else ""
    return button_text == expected_label and (
        button_url.startswith("https://t.me/share/url?")
        or switch_query.startswith("share ")
        or (deep_link_prefix and button_url.startswith(deep_link_prefix))
    )


def _merge_channel_share_markup(
    existing_markup: Optional[InlineKeyboardMarkup],
    post_url: str,
    share_lang: str = "en",
) -> Optional[InlineKeyboardMarkup]:
    share_markup = _build_channel_share_markup(post_url, share_lang=share_lang)
    if share_markup is None:
        return existing_markup
    existing_rows = list(getattr(existing_markup, "inline_keyboard", None) or [])
    expected_rows = list(getattr(share_markup, "inline_keyboard", None) or [])
    if not expected_rows:
        return existing_markup
    share_row = expected_rows[0]
    expected_label = (share_row[0].to_dict().get("text") or "").strip() if share_row else ""
    if not existing_rows:
        return share_markup
    share_row_dict = [button.to_dict() for button in share_row]
    updated_rows = []
    share_inserted = False
    for row in existing_rows:
        row_dict = [button.to_dict() for button in row]
        if row_dict == share_row_dict or (expected_label and _is_channel_share_row(row, expected_label)):
            if not share_inserted:
                updated_rows.append(share_row)
                share_inserted = True
            continue
        updated_rows.append(row)
    if not share_inserted:
        updated_rows.append(share_row)
    return InlineKeyboardMarkup(updated_rows)


def _channel_share_markup_matches(
    existing_markup: Optional[InlineKeyboardMarkup],
    post_url: str,
    share_lang: str = "en",
) -> bool:
    merged = _merge_channel_share_markup(existing_markup, post_url, share_lang=share_lang)
    existing_dict = existing_markup.to_dict() if hasattr(existing_markup, "to_dict") else None
    merged_dict = merged.to_dict() if hasattr(merged, "to_dict") else None
    return existing_dict == merged_dict


async def _finalize_channel_post_send(
    context: ContextTypes.DEFAULT_TYPE,
    sent_message,
    ref: dict,
    *,
    share_lang: str = "en",
    log_prefix: str = "",
) -> dict:
    message_id = int(getattr(sent_message, "message_id", 0) or 0)
    if message_id > 0:
        ref["message_id"] = message_id
    chat = getattr(sent_message, "chat", None)
    try:
        chat_id = int(getattr(sent_message, "chat_id", None) or getattr(chat, "id", None) or ref.get("chat_id") or 0)
    except Exception:
        chat_id = int(ref.get("chat_id") or 0)
    if chat_id:
        ref["chat_id"] = chat_id
    chat_username = (getattr(chat, "username", None) or "").strip().lstrip("@")
    if chat_username:
        ref["chat_username"] = chat_username
    post_url = _build_channel_post_url(chat_id, message_id, chat_username)
    if post_url:
        ref["post_url"] = post_url
    markup = _merge_channel_share_markup(None, post_url, share_lang=share_lang)
    if markup and chat_id and message_id:
        try:
            await context.bot.edit_message_reply_markup(
                chat_id=chat_id,
                message_id=message_id,
                reply_markup=markup,
            )
        except Exception as e:
            logger.warning(
                "%sfailed to attach share button to channel post chat=%s msg=%s: %s",
                log_prefix,
                chat_id,
                message_id,
                e,
            )
    return ref


async def _build_ready_texts(
    title: str,
    link: str,
    description: str,
    article_text: str,
    one_liner_en: Optional[str] = None,
    one_liner_ru: Optional[str] = None,
    model_channel: Optional[str] = None,
    item: Optional[RssItem] = None,
    extra_links_en: Optional[list[tuple[str, str]]] = None,
    extra_links_ru: Optional[list[tuple[str, str]]] = None,
    redirect_url_en: str = "",
    redirect_url_ru: str = "",
    use_logo_emoji: bool = False,
    use_ru_telegraph: bool = False,
) -> tuple[str, str, str, list, str, list]:
    """Построить one-liner EN/RU, готовые тексты постов и entities. Единая точка для автопостинга и Approve."""
    link = _public_source_link(link)
    one_liner = one_liner_en
    description_for_oneliner, article_text_for_oneliner, style_hint_for_oneliner = _prepare_oneliner_inputs_for_item(
        item,
        title,
        description,
        article_text,
    )
    if not (one_liner or "").strip():
        one_liner = await _run_blocking(
            generate_oneliner,
            title,
            link,
            description_for_oneliner,
            article_text_for_oneliner,
            style_hint_for_oneliner,
        )
    one_liner = _strip_social_prefix(one_liner or "")
    one_liner = re.sub(r"^[•▪️\-–—\s]+", "", one_liner)
    one_liner = _paragraphize(one_liner)
    emoji_char = "🦞"
    link_word = "link"
    redirect_url_en = (redirect_url_en or "").strip()
    redirect_suffix_en = f" | {_POST_REDIRECT_LABEL_EN}" if redirect_url_en else ""
    line1 = (
        f"{emoji_char} {one_liner} — {link_word}{redirect_suffix_en}"
        if link
        else f"{emoji_char} {one_liner}{redirect_suffix_en}"
    )
    engagement_line = ""
    if item is not None and _is_reddit_item(item):
        if getattr(item, "reddit_score", None) is not None or getattr(item, "reddit_comments", None) is not None:
            engagement_line = _reddit_engagement_plain(item)
    tail_lines = [_EN_CHANNEL_HANDLE_LINE]
    if MODEL_ROUTING_ENABLED and (model_channel or "").strip():
        tail_lines.append(model_channel.strip())
    if engagement_line:
        ready_text = f"{line1}\n{engagement_line}\n\n" + "\n".join(tail_lines)
    else:
        ready_text = f"{line1}\n\n" + "\n".join(tail_lines)
    emoji_utf16_len = _utf16_len(emoji_char)
    if not (one_liner_ru or "").strip():
        one_liner_ru = await _run_blocking(generate_oneliner_ru, one_liner)
    one_liner_ru = _strip_social_prefix(one_liner_ru or "")
    one_liner_ru = re.sub(r"^[•▪️\-–—\s]+", "", one_liner_ru)
    one_liner_ru = _paragraphize(one_liner_ru)
    emoji_id = CUSTOM_EMOJI_ID
    if use_logo_emoji:
        emoji_id = _select_approve_emoji_id(
            title=title,
            link=link,
            description=description,
            one_liner_en=one_liner,
            one_liner_ru=one_liner_ru,
        )
    link_ru = link
    link_word_ru = "ссылка"
    if not use_ru_telegraph:
        _set_ru_telegraph_runtime_payload(item, None)
    if use_ru_telegraph:
        telegraph_payload: dict = {}
        telegraph_link = await _maybe_build_ru_telegraph_link(
            item=item,
            title=title,
            link=link,
            description=description,
            article_text=article_text,
            one_liner_ru=one_liner_ru,
            out_payload=telegraph_payload,
        )
        if telegraph_link:
            link_ru = telegraph_link
            link_word_ru = "подробнее"
            _set_ru_telegraph_runtime_payload(item, telegraph_payload)
        else:
            _set_ru_telegraph_runtime_payload(item, None)
    redirect_url_ru = (redirect_url_ru or "").strip()
    redirect_suffix_ru = f" | {_POST_REDIRECT_LABEL_RU}" if redirect_url_ru else ""
    line1_ru = (
        f"{emoji_char} {one_liner_ru} — {link_word_ru}{redirect_suffix_ru}"
        if link_ru
        else f"{emoji_char} {one_liner_ru}{redirect_suffix_ru}"
    )
    tail_lines_ru = [_RU_CHANNEL_HANDLE_LINE]
    if MODEL_ROUTING_ENABLED and (model_channel or "").strip():
        tail_lines_ru.append(model_channel.strip())
    if engagement_line:
        ready_text_ru = f"{line1_ru}\n{engagement_line}\n\n" + "\n".join(tail_lines_ru)
    else:
        ready_text_ru = f"{line1_ru}\n\n" + "\n".join(tail_lines_ru)
    entities = [
        MessageEntity(
            type="custom_emoji",
            offset=0,
            length=emoji_utf16_len,
            custom_emoji_id=emoji_id,
        ),
    ]
    if link:
        link_offset = _utf16_len(line1) - _utf16_len(link_word)
        link_length = _utf16_len(link_word)
        entities.append(
            MessageEntity(type=MessageEntity.TEXT_LINK, offset=link_offset, length=link_length, url=link)
        )
    if redirect_url_en:
        entities.append(
            MessageEntity(
                type=MessageEntity.TEXT_LINK,
                offset=_utf16_len(line1) - _utf16_len(_POST_REDIRECT_LABEL_EN),
                length=_utf16_len(_POST_REDIRECT_LABEL_EN),
                url=redirect_url_en,
            )
        )
    _append_text_link_entities(line1, entities, extra_links_en)
    entities_ru = [
        MessageEntity(
            type="custom_emoji",
            offset=0,
            length=emoji_utf16_len,
            custom_emoji_id=emoji_id,
        ),
    ]
    if link_ru:
        link_offset_ru = _utf16_len(line1_ru) - _utf16_len(link_word_ru)
        link_length_ru = _utf16_len(link_word_ru)
        entities_ru.append(
            MessageEntity(type=MessageEntity.TEXT_LINK, offset=link_offset_ru, length=link_length_ru, url=link_ru)
        )
    if redirect_url_ru:
        entities_ru.append(
            MessageEntity(
                type=MessageEntity.TEXT_LINK,
                offset=_utf16_len(line1_ru) - _utf16_len(_POST_REDIRECT_LABEL_RU),
                length=_utf16_len(_POST_REDIRECT_LABEL_RU),
                url=redirect_url_ru,
            )
        )
    _append_text_link_entities(line1_ru, entities_ru, extra_links_ru)
    return one_liner, one_liner_ru, ready_text, entities, ready_text_ru, entities_ru


async def _send_ready_post_to_channel(
    context: ContextTypes.DEFAULT_TYPE,
    chat_id: int,
    ready_text: str,
    entities: list,
    media_url: Optional[str],
    video_url: Optional[str],
    log_prefix: str = "",
    share_lang: str = "en",
) -> dict:
    """Отправить один пост в канал: видео/фото с caption или текст. При caption > 1024 — медиа без caption + отдельное сообщение."""
    cap_ok = len(ready_text) <= 1024
    ref = {
        "chat_id": int(chat_id),
        "message_id": 0,
        "edit_kind": "text",
    }

    async def _text_fallback() -> dict:
        sent_text = await context.bot.send_message(
            chat_id=chat_id,
            text=ready_text,
            entities=entities,
            disable_web_page_preview=True,
        )
        ref["edit_kind"] = "text"
        return await _finalize_channel_post_send(
            context,
            sent_text,
            ref,
            share_lang=share_lang,
            log_prefix=log_prefix,
        )

    async def _try_photo_fallback_candidates() -> Optional[dict]:
        """Attempt fallback photo candidates; returns ref dict or None."""
        sent_photo = await _send_photo_from_fallback_candidates(
            context, chat_id, media_url, entities,
            caption=(ready_text if cap_ok else ""),
            caption_entities=(entities if cap_ok else None),
            log_prefix=log_prefix,
        )
        if not sent_photo:
            return None
        if cap_ok:
            ref["edit_kind"] = "caption"
            return await _finalize_channel_post_send(
                context,
                sent_photo,
                ref,
                share_lang=share_lang,
                log_prefix=log_prefix,
            )
        sent_text = await context.bot.send_message(
            chat_id=chat_id,
            text=ready_text,
            entities=entities,
            disable_web_page_preview=True,
        )
        ref["edit_kind"] = "text"
        return await _finalize_channel_post_send(
            context,
            sent_text,
            ref,
            share_lang=share_lang,
            log_prefix=log_prefix,
        )

    async def _photo_with_retry_wrapper(*, with_caption: bool = True):
        kw: dict = {}
        if with_caption:
            kw = {"caption": ready_text, "caption_entities": entities}
        return await _send_photo_with_retry(context, chat_id, media_url, entities, **kw)

    if video_url:
        try:
            if cap_ok:
                sent = await _send_video_with_fallbacks(
                    context=context, chat_id=chat_id, video_url=video_url,
                    caption=ready_text, caption_entities=entities, log_prefix=log_prefix,
                )
                ref["edit_kind"] = "caption"
                return await _finalize_channel_post_send(
                    context,
                    sent,
                    ref,
                    share_lang=share_lang,
                    log_prefix=log_prefix,
                )
            else:
                await _send_video_with_fallbacks(
                    context=context, chat_id=chat_id, video_url=video_url, log_prefix=log_prefix,
                )
                return await _text_fallback()
        except Exception as e:
            logger.warning("%sне удалось отправить видео в канал %s, fallback на фото/текст: %s", log_prefix, chat_id, e)
            if media_url:
                try:
                    if cap_ok:
                        sent = await _photo_with_retry_wrapper(with_caption=True)
                        ref["edit_kind"] = "caption"
                        return await _finalize_channel_post_send(
                            context,
                            sent,
                            ref,
                            share_lang=share_lang,
                            log_prefix=log_prefix,
                        )
                    else:
                        await _photo_with_retry_wrapper(with_caption=False)
                        return await _text_fallback()
                except Exception as media_err:
                    logger.warning(
                        "%sне удалось отправить фото fallback в канал %s, отправляю только текст: %s",
                        log_prefix, chat_id, media_err,
                    )
                try:
                    result = await _try_photo_fallback_candidates()
                    if result is not None:
                        return result
                except Exception as photo_err:
                    logger.warning(
                        "%sне удалось отправить photo fallback в канал %s, отправляю только текст: %s",
                        log_prefix, chat_id, photo_err,
                    )
            return await _text_fallback()
    elif media_url:
        try:
            if cap_ok:
                sent = await _photo_with_retry_wrapper(with_caption=True)
                ref["edit_kind"] = "caption"
                return await _finalize_channel_post_send(
                    context,
                    sent,
                    ref,
                    share_lang=share_lang,
                    log_prefix=log_prefix,
                )
            else:
                await _photo_with_retry_wrapper(with_caption=False)
                return await _text_fallback()
        except Exception as e:
            logger.warning("%sне удалось отправить фото в канал %s, отправляю только текст: %s", log_prefix, chat_id, e)
            try:
                result = await _try_photo_fallback_candidates()
                if result is not None:
                    return result
            except Exception as photo_err:
                logger.warning(
                    "%sне удалось отправить photo fallback в канал %s, отправляю только текст: %s",
                    log_prefix, chat_id, photo_err,
                )
            return await _text_fallback()
    else:
        return await _text_fallback()

    return ref


async def _publish_ready_en_ru(
    context: ContextTypes.DEFAULT_TYPE,
    chat_id_en: Optional[int],
    chat_id_ru: Optional[int],
    ready_text: str,
    entities: list,
    ready_text_ru: str,
    entities_ru: list,
    media_url: Optional[str],
    video_url: Optional[str],
) -> dict:
    """Отправить EN-пост в chat_id_en и RU-пост в chat_id_ru (если задан). Один и тот же медиа для обоих каналов."""
    refs = {"en": {}, "ru": {}}
    if chat_id_en:
        refs["en"] = await _send_ready_post_to_channel(
            context, chat_id_en, ready_text, entities, media_url, video_url, share_lang="en"
        )
    if chat_id_ru:
        refs["ru"] = await _send_ready_post_to_channel(
            context,
            chat_id_ru,
            ready_text_ru,
            entities_ru,
            media_url,
            video_url,
            log_prefix="RU: ",
            share_lang="ru",
        )
    return refs

def _normalize_feed_marker(url: str) -> str:
    raw = (url or "").strip().lower()
    if not raw:
        return ""
    try:
        p = urlsplit(raw)
        path = (p.path or "/").rstrip("/") or "/"
        return urlunsplit((p.scheme, p.netloc, path, "", ""))
    except Exception:
        return raw


def _host_from_link(link: str) -> str:
    raw = (link or "").strip()
    if not raw.startswith(("http://", "https://")):
        return ""
    try:
        host = (urlsplit(raw).netloc or "").lower()
    except Exception:
        return ""
    if host.startswith("www."):
        host = host[4:]
    return host


def _github_release_repo_tag(link: str) -> tuple[str, str]:
    raw = (link or "").strip()
    if not raw.startswith(("http://", "https://")):
        return "", ""
    try:
        p = urlsplit(raw)
    except Exception:
        return "", ""
    host = (p.netloc or "").lower()
    if host.startswith("www."):
        host = host[4:]
    if host != "github.com":
        return "", ""
    parts = [seg for seg in (p.path or "").split("/") if seg]
    if len(parts) < 5:
        return "", ""
    owner = (parts[0] or "").strip().lower()
    repo = (parts[1] or "").strip().lower()
    if (parts[2] or "").strip().lower() != "releases":
        return "", ""
    if (parts[3] or "").strip().lower() != "tag":
        return "", ""
    tag = unquote(parts[4] or "").strip().lower()
    if not owner or not repo or not tag:
        return "", ""
    return f"{owner}/{repo}", tag


def _github_repo_from_link(link: str) -> str:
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
    if host != "github.com":
        return ""
    parts = [seg for seg in (p.path or "").split("/") if seg]
    if len(parts) < 2:
        return ""
    owner = (parts[0] or "").strip().lower()
    repo = (parts[1] or "").strip().lower()
    if not owner or not repo:
        return ""
    return f"{owner}/{repo}"


def _is_distinct_github_release_tags_same_repo(link_a: str, link_b: str) -> bool:
    repo_a, tag_a = _github_release_repo_tag(link_a)
    repo_b, tag_b = _github_release_repo_tag(link_b)
    if not repo_a or not repo_b:
        return False
    if repo_a != repo_b:
        return False
    if not tag_a or not tag_b:
        return False
    return tag_a != tag_b


def _openai_codex_changelog_anchor_id(link: str) -> tuple[str, str]:
    raw = (link or "").strip()
    if not raw.startswith(("http://", "https://")):
        return "", ""
    try:
        p = urlsplit(raw)
    except Exception:
        return "", ""
    host = (p.netloc or "").lower()
    if host.startswith("www."):
        host = host[4:]
    path = (p.path or "").strip().rstrip("/").lower()
    if host != "developers.openai.com" or path != "/codex/changelog":
        return "", ""
    return f"{host}{path}", (p.fragment or "").strip().lower()


def _is_distinct_openai_codex_changelog_entries(link_a: str, link_b: str) -> bool:
    base_a, anchor_a = _openai_codex_changelog_anchor_id(link_a)
    base_b, anchor_b = _openai_codex_changelog_anchor_id(link_b)
    if not base_a or not base_b or base_a != base_b:
        return False
    if not anchor_a or not anchor_b:
        return False
    return anchor_a != anchor_b


def _hf_model_revision_from_link(link: str) -> tuple[str, str]:
    raw = (link or "").strip()
    if not raw.startswith(("http://", "https://")):
        return "", ""
    try:
        p = urlsplit(raw)
    except Exception:
        return "", ""
    host = (p.netloc or "").lower()
    if host.startswith("www."):
        host = host[4:]
    if host != "huggingface.co":
        return "", ""
    parts = [seg for seg in (p.path or "").split("/") if seg]
    if len(parts) < 4:
        return "", ""
    owner = (parts[0] or "").strip()
    model = (parts[1] or "").strip()
    if not owner or not model:
        return "", ""
    marker = (parts[2] or "").strip().lower()
    if marker not in {"tree", "commit"}:
        return "", ""
    revision = unquote(parts[3] or "").strip().lower()
    if not revision:
        return "", ""
    model_id = f"{owner.lower()}/{model.lower()}"
    return model_id, revision


def _hf_owner_model_for_revision_link(link: str) -> tuple[str, str]:
    raw = (link or "").strip()
    if not raw.startswith(("http://", "https://")):
        return "", ""
    try:
        p = urlsplit(raw)
    except Exception:
        return "", ""
    host = (p.netloc or "").lower()
    if host.startswith("www."):
        host = host[4:]
    if host != "huggingface.co":
        return "", ""
    parts = [seg for seg in (p.path or "").split("/") if seg]
    if len(parts) < 3:
        return "", ""
    marker = (parts[2] or "").strip().lower()
    if marker not in {"tree", "commit", "blob", "resolve"}:
        return "", ""
    owner = (parts[0] or "").strip().lower()
    model = (parts[1] or "").strip().lower()
    if not owner or not model:
        return "", ""
    return owner, model


def _is_distinct_hf_model_revisions_same_model(link_a: str, link_b: str) -> bool:
    model_a, rev_a = _hf_model_revision_from_link(link_a)
    model_b, rev_b = _hf_model_revision_from_link(link_b)
    if not model_a or not model_b:
        return False
    if model_a != model_b:
        return False
    return bool(rev_a and rev_b and rev_a != rev_b)


def _is_distinct_hf_models_same_org(link_a: str, link_b: str) -> bool:
    owner_a, model_a = _hf_owner_model_for_revision_link(link_a)
    owner_b, model_b = _hf_owner_model_for_revision_link(link_b)
    if not owner_a or not owner_b:
        return False
    if owner_a != owner_b:
        return False
    return bool(model_a and model_b and model_a != model_b)


def _topic_anchor_tokens_from_link(link: str) -> set[str]:
    raw = (link or "").strip()
    if not raw.startswith(("http://", "https://")):
        return set()
    try:
        parsed = urlsplit(raw)
        path = (parsed.path or "").lower()
    except Exception:
        return set()
    if not path:
        return set()
    host = (parsed.netloc or "").lower()
    if host.startswith("www."):
        host = host[4:]
    path_parts = [seg for seg in path.split("/") if seg]
    out: set[str] = set()

    # Hugging Face model revision links are extremely noisy for topic anchors:
    # /{owner}/{model}/tree/{rev} or /commit/{rev}. Owner + host + "tree/commit"
    # creates false duplicates across different models in one org.
    if host == "huggingface.co" and len(path_parts) >= 3 and path_parts[2] in {"tree", "commit", "blob", "resolve"}:
        model_slug = (path_parts[1] or "").lower()
        for token in _TOPIC_TOKEN_RE.findall(model_slug):
            token = _topic_normalize_token(token)
            if not token:
                continue
            if token in _TOPIC_STOPWORDS:
                continue
            if token in _TOPIC_RELAXED_GENERIC:
                continue
            if token in _TOPIC_LINK_ANCHOR_GENERIC:
                continue
            if token.isdigit():
                continue
            out.add(token)
        out |= _topic_money_tokens(model_slug.replace("-", " "))
        return out

    if host:
        for entity in _TOPIC_ENTITY_TOKENS:
            if entity and entity in host:
                out.add(entity)
        # x.ai does not contain contiguous "xai", add explicit alias.
        if host == "x.ai" or host.endswith(".x.ai"):
            out.add("xai")
    # X/Twitter/Nitter status links do not carry stable topical anchors in path:
    # /{user}/status/{id} would otherwise produce generic "user,status" collisions.
    is_social_host = host in {"x.com", "twitter.com"} or ("nitter" in host)
    if is_social_host and _STATUS_LINK_PATH_RE.match(path):
        return out
    for token in _TOPIC_TOKEN_RE.findall(path):
        token = _topic_normalize_token(token)
        if not token:
            continue
        if token in _TOPIC_STOPWORDS:
            continue
        if token in _TOPIC_RELAXED_GENERIC:
            continue
        if token in _TOPIC_LINK_ANCHOR_GENERIC:
            continue
        if token.isdigit():
            continue
        out.add(token)
    out |= _topic_money_tokens(path.replace("/", " "))
    return out


def _should_fail_open_websites_source_date(link: str, feed_ts: float, cutoff_ts: float) -> bool:
    if feed_ts <= 0 or feed_ts < cutoff_ts:
        return False
    return _host_from_link(link) in _WEBSITES_SOURCE_DATE_FAIL_OPEN_HOSTS


def _mix_items_by_source(items: list[RssItem]) -> list[RssItem]:
    """Round-robin по source bucket, сохраняя локальную свежесть внутри каждого источника."""
    if not AUTO_SOURCE_MIX_ENABLED or len(items) <= 2:
        return items
    groups: dict[str, deque[RssItem]] = {}
    order: list[str] = []
    for item in items:
        src = _source_bucket_for_item(item)
        q = groups.get(src)
        if q is None:
            q = deque()
            groups[src] = q
            order.append(src)
        q.append(item)

    active = deque(order)
    out: list[RssItem] = []
    last_src = ""
    while active:
        src = active.popleft()
        q = groups.get(src)
        if not q:
            continue
        if src == last_src and active:
            # Если есть альтернативы, откладываем источник на конец очереди.
            active.append(src)
            continue
        out.append(q.popleft())
        last_src = src
        if q:
            active.append(src)
        else:
            groups.pop(src, None)
    if len(out) != len(items):
        return items
    return out


def _topic_tokens_from_text(text: str) -> set[str]:
    raw = (text or "").lower()
    if not raw:
        return set()
    out = set()
    for w in _TOPIC_TOKEN_RE.findall(raw):
        w = _topic_normalize_token(w)
        if not w:
            continue
        if w in _TOPIC_STOPWORDS:
            continue
        if w.isdigit():
            continue
        out.add(w)
    out |= _topic_money_tokens(raw)
    return out


def _topic_tokens_for_item(item: RssItem) -> set[str]:
    title = (getattr(item, "title", None) or "").strip()
    desc = (getattr(item, "description", None) or "").strip()
    text = f"{title} {desc[:220]}".strip()
    return _topic_tokens_from_text(text)


def _topic_tokens_for_published_post(row: dict) -> set[str]:
    one_liner = (row.get("one_liner") or "").strip()
    link = (row.get("link") or "").strip()
    text = f"{one_liner} {link}".strip()
    tokens = _topic_tokens_from_text(text)
    if link:
        tokens |= _topic_anchor_tokens_from_link(link)
    return tokens


def _topic_tokens_for_redirect_match(tokens: set[str]) -> set[str]:
    """Precision-first набор токенов для redirect: выкидываем шум, но сохраняем entity/финансы/суммы."""
    out: set[str] = set()
    for tok in set(tokens or set()):
        t = (tok or "").strip().lower()
        if not t:
            continue
        if (
            t.startswith("amtb")
            or t in _TOPIC_ENTITY_TOKENS
            or t in _TOPIC_FINANCE_EVENT_TOKENS
        ):
            out.add(t)
            continue
        if t in _TOPIC_RELAXED_GENERIC:
            continue
        if t in _TOPIC_LINK_ANCHOR_GENERIC:
            continue
        out.add(t)
    return out


def _find_topic_redirect_post_url(
    item: RssItem,
    history_posts: list[dict],
    target_chat_id: Optional[int],
    now_ts: Optional[float] = None,
) -> tuple[str, str]:
    """Найти в истории канала релевантный ранний пост для context-redirect."""
    if not POST_REDIRECT_ENABLED:
        return "", ""
    try:
        chat_id = int(target_chat_id or 0)
    except Exception:
        chat_id = 0
    if chat_id == 0:
        return "", ""
    candidate_link = (getattr(item, "link", None) or "").strip()
    candidate_tokens = _topic_tokens_for_item(item)
    candidate_link_tokens = _topic_anchor_tokens_from_link(candidate_link)
    candidate_tokens |= candidate_link_tokens
    candidate_tokens = _topic_tokens_for_redirect_match(candidate_tokens)
    if not candidate_tokens:
        return "", ""

    now = float(now_ts or time.time())
    window_seconds = max(24, int(POST_REDIRECT_WINDOW_HOURS)) * 3600
    candidate_host = _host_from_link(candidate_link)
    candidate_github_repo = _github_repo_from_link(candidate_link)
    best_score = 0.0
    best_ts = 0.0
    best_url = ""
    best_reason = ""

    for row in history_posts:
        if not isinstance(row, dict):
            continue
        try:
            row_chat_id = int(row.get("chat_id") or 0)
        except Exception:
            continue
        if row_chat_id != chat_id:
            continue
        post_url = (row.get("post_url") or "").strip()
        if not post_url:
            continue
        row_ts = float(row.get("published_at") or row.get("ts") or 0.0)
        if row_ts > 0 and (now - row_ts) > window_seconds:
            continue

        hist_link = (row.get("link") or "").strip()
        if hist_link and hist_link == candidate_link:
            continue
        if _is_distinct_openai_codex_changelog_entries(candidate_link, hist_link):
            # Different entries on the same Codex changelog page are distinct events.
            continue
        if _is_distinct_github_release_tags_same_repo(candidate_link, hist_link):
            continue
        if _is_distinct_hf_model_revisions_same_model(candidate_link, hist_link):
            continue
        if _is_distinct_hf_models_same_org(candidate_link, hist_link):
            continue
        hist_github_repo = _github_repo_from_link(hist_link)
        if candidate_github_repo:
            if not hist_github_repo:
                # Keep GitHub release streams isolated from non-GitHub history.
                continue
            if candidate_github_repo != hist_github_repo:
                # Do not collapse unrelated GitHub repos into one topic stream.
                continue
        elif hist_github_repo:
            continue

        hist_tokens = _topic_tokens_for_published_post(row)
        hist_tokens = _topic_tokens_for_redirect_match(hist_tokens)
        if not hist_tokens:
            continue
        inter = candidate_tokens & hist_tokens
        if not inter:
            continue
        union = candidate_tokens | hist_tokens
        if not union:
            continue

        shared = len(inter)
        score = shared / float(len(union))
        mode = ""
        mode_tokens: list[str] = []
        shared_entities = sorted(t for t in inter if t in _TOPIC_ENTITY_TOKENS)
        shared_amount = sorted(t for t in inter if t.startswith("amtb"))
        shared_finance = sorted(t for t in inter if t in _TOPIC_FINANCE_EVENT_TOKENS)
        has_entity_signal = bool(shared_entities)
        if (
            has_entity_signal
            and
            shared >= int(POST_REDIRECT_MIN_SHARED_TOKENS)
            and score >= float(POST_REDIRECT_MIN_JACCARD)
        ):
            mode = "strict"
            mode_tokens = shared_entities[:4]

        hist_link_tokens = _topic_anchor_tokens_from_link(hist_link)
        shared_anchor = sorted(
            t for t in (candidate_link_tokens & hist_link_tokens)
            if len(t) >= 4 and t not in _TOPIC_RELAXED_GENERIC
        )
        anchor_min = max(2, int(POST_REDIRECT_MIN_ANCHOR_SHARED))
        if not mode and len(shared_anchor) >= anchor_min:
            anchor_union = candidate_link_tokens | hist_link_tokens
            anchor_score = len(shared_anchor) / float(len(anchor_union) or len(shared_anchor))
            strong_anchor_only = len(shared_anchor) >= (anchor_min + 2)
            if (
                anchor_score >= max(0.14, float(POST_REDIRECT_MIN_JACCARD) * 0.75)
                and (has_entity_signal or strong_anchor_only)
            ):
                score = anchor_score
                shared = len(shared_anchor)
                mode = "anchor_same_host" if candidate_host and candidate_host == _host_from_link(hist_link) else "anchor"
                mode_tokens = shared_anchor[:6]

        if not mode and candidate_host and hist_link:
            hist_host = _host_from_link(hist_link)
            if hist_host and hist_host != candidate_host:
                if shared_amount and shared_entities and shared_finance:
                    money_shared = len(shared_amount) + len(shared_entities) + len(shared_finance)
                    money_score = money_shared / float(len(union) or money_shared)
                    if money_score >= max(0.12, float(POST_REDIRECT_MIN_JACCARD) * 0.65):
                        score = money_score
                        shared = money_shared
                        mode = "money_cross_source"
                        mode_tokens = (shared_entities + shared_amount + shared_finance)[:6]

        if not mode:
            continue
        if score < best_score:
            continue
        if score == best_score and row_ts < best_ts:
            continue
        best_score = score
        best_ts = row_ts
        best_url = post_url
        best_reason = (
            f"redirect_{mode} score={score:.2f} shared={shared} "
            f"hist_link={hist_link or '-'}"
        )
        if mode_tokens:
            best_reason += f" anchors={','.join(mode_tokens)}"
    return best_url, best_reason


async def _resolve_topic_redirect_urls_for_publish(
    item: Optional[RssItem],
    chat_id_en: Optional[Union[int, str]],
    chat_id_ru: Optional[Union[int, str]],
) -> tuple[str, str]:
    if not POST_REDIRECT_ENABLED or item is None:
        return "", ""

    def _to_int(raw: Optional[Union[int, str]]) -> Optional[int]:
        try:
            val = int(raw) if raw is not None and str(raw).strip() else 0
        except Exception:
            return None
        return val or None

    en_chat = _to_int(chat_id_en)
    ru_chat = _to_int(chat_id_ru)
    if not en_chat and not ru_chat:
        return "", ""

    cutoff_ts = time.time() - max(24, int(POST_REDIRECT_WINDOW_HOURS)) * 3600
    history_posts = await _run_blocking(get_published_posts_since, cutoff_ts)
    if not history_posts:
        return "", ""

    dedupe = (getattr(item, "dedupe_key", None) or "").strip()
    en_url, en_reason = _find_topic_redirect_post_url(item, history_posts, en_chat)
    ru_url, ru_reason = _find_topic_redirect_post_url(item, history_posts, ru_chat)
    if en_url:
        logger.info("post redirect EN dedupe=%s chat=%s reason=%s", dedupe, en_chat, en_reason)
    if ru_url:
        logger.info("post redirect RU dedupe=%s chat=%s reason=%s", dedupe, ru_chat, ru_reason)
    return en_url, ru_url


def _topic_duplicate_reason(
    candidate_tokens: set[str],
    candidate_link: str,
    history: list[dict],
    now_ts: Optional[float] = None,
) -> tuple[bool, str]:
    return _canonical_topic_duplicate_reason(
        candidate_tokens,
        candidate_link,
        history,
        now_ts=now_ts,
    )


def _is_releasebot_item(item: RssItem) -> bool:
    if not RELEASEBOT_ENABLED:
        return False
    feed = _normalize_feed_marker(getattr(item, "feed_url", None) or "")
    src = _normalize_feed_marker(RSS_URL)
    return bool(feed and src and feed == src)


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




def _has_cyrillic(text: str) -> bool:
    return bool(_CYRILLIC_RE.search(text or ""))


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


def _compact_hf_summary(text: str, max_chars: int = 160) -> str:
    raw = re.sub(r"\s+", " ", (text or "").replace("…", ".").strip())
    if not raw:
        return "No summary available."
    # Prefer full first sentence over chopped fragments.
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", raw) if s.strip()]
    summary = sentences[0] if sentences else raw
    summary = summary.rstrip(" .;:-")
    if len(summary) > max_chars:
        chunk = summary[: max_chars + 1]
        trimmed = ""
        # Prefer punctuation boundaries to keep a complete thought.
        for sep in (". ", "; ", ": ", ", "):
            pos = chunk.rfind(sep)
            if pos >= max(40, int(max_chars * 0.45)):
                trimmed = chunk[:pos]
                break
        if not trimmed:
            # Fallback: keep a bounded number of words instead of hard char cut.
            words = summary.split()
            max_words = max(10, min(26, max_chars // 6))
            trimmed = " ".join(words[:max_words])
        summary = trimmed.rstrip(" ,;:-")
        summary = re.sub(r"\b(and|or|with|for|to|of|in|on|at|from)$", "", summary, flags=re.I).strip()
    if not summary.endswith((".", "!", "?")):
        summary += "."
    return summary


def _normalize_hf_en_third_person(summary: str) -> str:
    out = (summary or "").strip()
    if not out:
        return out
    replacements = (
        (r"^In this paper,\s*we present\b", "The paper presents"),
        (r"^In this paper,\s*we introduce\b", "The paper introduces"),
        (r"^In this paper,\s*we propose\b", "The paper proposes"),
        (r"^In this paper,\s*we describe\b", "The paper describes"),
        (r"^In this paper,\s*we show\b", "The paper shows"),
        (r"^We present\b", "The paper presents"),
        (r"^We introduce\b", "The paper introduces"),
        (r"^We propose\b", "The paper proposes"),
        (r"^We describe\b", "The paper describes"),
        (r"^We show\b", "The paper shows"),
        (r"^This paper presents\b", "The paper presents"),
        (r"^This paper introduces\b", "The paper introduces"),
        (r"^This paper proposes\b", "The paper proposes"),
        (r"^This paper describes\b", "The paper describes"),
        (r"^This paper shows\b", "The paper shows"),
        (r"^Our (?:paper|study|work) presents\b", "The paper presents"),
        (r"^Our (?:paper|study|work) introduces\b", "The paper introduces"),
        (r"^Our (?:paper|study|work) proposes\b", "The paper proposes"),
        (r"^Our (?:paper|study|work) shows\b", "The paper shows"),
    )
    for pattern, repl in replacements:
        new_out = re.sub(pattern, repl, out, flags=re.I)
        if new_out != out:
            out = new_out
            break
    return out


def _normalize_hf_ru_news_style(summary: str) -> str:
    out = (summary or "").strip()
    if not out:
        return out
    out = re.sub(
        r"^(?:в\s+(?:статье|работе|докладе|документе|исследовании|публикации)\s+)+",
        "",
        out,
        flags=re.I,
    )
    out = re.sub(
        r"^(?:авторы|исследователи|команда)\s+(?:в\s+(?:работе|статье)\s+)?",
        "",
        out,
        flags=re.I,
    )
    out = re.sub(r"\s+", " ", out).strip(" .;:-")
    if out and not out.endswith((".", "!", "?")):
        out += "."
    return out


def _infer_hf_practical_effect_en(title: str, summary: str) -> str:
    text = f"{title} {summary}".lower()
    if any(k in text for k in ("agent", "tool-use", "workflow", "gui")):
        return "Useful for product teams building agent workflows and automation assistants."
    if any(k in text for k in ("reasoning", "long-context", "chain-of-thought", "test-time")):
        return "Useful for improving reliability on complex reasoning and long-context tasks."
    if any(k in text for k in ("quantization", "compression", "distillation", "sparse", "latency", "throughput")):
        return "Useful for reducing inference cost and latency in production model serving."
    if any(k in text for k in ("vision", "multimodal", "video", "image", "audio")):
        return "Useful for multimodal copilots and media-processing product pipelines."
    if any(k in text for k in ("security", "risk", "benchmark", "eval", "evaluation")):
        return "Useful for security, risk, and evaluation workflows in AI deployments."
    return "Useful for AI product and engineering teams to improve quality, speed, or cost."


def _normalize_hf_ru_effect_style(effect: str) -> str:
    out = (effect or "").strip()
    if not out:
        return out
    out = re.sub(r"^(?:практический\s+эффект\s*:?\s*)", "", out, flags=re.I)
    out = re.sub(
        r"^(?:в\s+(?:статье|работе|докладе|документе|исследовании|публикации)\s+)+",
        "",
        out,
        flags=re.I,
    )
    out = re.sub(r"\s+", " ", out).strip(" .;:-")
    if out and not out.endswith((".", "!", "?")):
        out += "."
    return out


async def _build_hf_ru_item(title_en: str, en_summary: str, en_effect: str) -> tuple[str, str, str]:
    title_display = (title_en or "").strip() or "Untitled paper"
    try:
        summary_ru, effect_ru = await _run_blocking(
            translate_hf_summary_and_effect_ru_strict,
            title_en,
            en_summary,
        )
        return (
            title_display,
            _compact_hf_summary(_normalize_hf_ru_news_style(summary_ru), 170),
            _compact_hf_summary(_normalize_hf_ru_effect_style(effect_ru), 170),
        )
    except Exception as e:
        logger.warning("HF RU item adaptation failed for %s: %s", title_en[:120], e)
        # Fallback: title остаётся в оригинале, переводим summary/effect.
        try:
            ru_summary_raw = await _translate_ru_strict_with_retry(en_summary)
        except Exception as inner:
            logger.warning("HF RU summary fallback failed for %s: %s", title_en[:120], inner)
            ru_summary_raw = en_summary
        try:
            ru_effect_raw = await _translate_ru_strict_with_retry(en_effect)
        except Exception as inner:
            logger.warning("HF RU effect fallback failed for %s: %s", title_en[:120], inner)
            ru_effect_raw = en_effect
        return (
            title_display,
            _compact_hf_summary(_normalize_hf_ru_news_style(ru_summary_raw), 170),
            _compact_hf_summary(_normalize_hf_ru_effect_style(ru_effect_raw), 170),
        )


def _dedupe_hf_papers(papers: list) -> list:
    out = []
    seen = set()
    for paper in papers or []:
        pid = (getattr(paper, "paper_id", "") or "").strip().lower()
        title = re.sub(r"\s+", " ", (getattr(paper, "title", "") or "").strip().lower())
        url = (getattr(paper, "url", "") or "").strip().lower()
        key = pid or f"{title}|{url}"
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(paper)
    return out


async def _send_hf_latest(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    *,
    limit: int,
) -> None:
    if not update.message:
        return
    if not _is_admin(update.effective_user.id if update.effective_user else None):
        await update.message.reply_text("Доступ только для администраторов.")
        return
    try:
        papers = await _run_blocking(
            fetch_recent_papers,
            limit,
            lookback_days=HF_PAPERS_MAX_LOOKBACK_DAYS,
            timeout_seconds=HF_PAPERS_TIMEOUT_SECONDS,
            cache_ttl_seconds=HF_PAPERS_CACHE_TTL_SECONDS,
        )
    except Exception as e:
        logger.warning("HF papers latest failed: %s", e)
        await update.message.reply_text("Источник временно недоступен, попробуйте позже.")
        return
    papers = _dedupe_hf_papers(papers)
    if not papers:
        await update.message.reply_text("Пока нет свежих HF papers.")
        return

    en_lines = [
        f'<tg-emoji emoji-id="{_HF_LATEST_EMOJI_ID}">🔬</tg-emoji> <b>Latest HF Papers</b>',
        "",
        "Practical AI paper signals from HuggingFace: agents, reasoning, efficiency, production OSS.",
        "",
    ]
    ru_lines = [
        f'<tg-emoji emoji-id="{_HF_LATEST_EMOJI_ID}">🔬</tg-emoji> <b>Latest HF Papers</b>',
        "",
        "Короткая подборка практичных AI-статей недели с HuggingFace.",
        "",
    ]

    for paper in papers:
        title = (paper.title or "").strip() or "Untitled paper"
        link = (paper.url or "").strip()
        en_summary = _normalize_hf_en_third_person(_compact_hf_summary(paper.summary, 160))
        en_effect = _infer_hf_practical_effect_en(title, en_summary)
        title_ru, ru_summary, ru_effect = await _build_hf_ru_item(title, en_summary, en_effect)

        en_lines.append(
            f'▪️ <b>{_esc(title)}</b> — {_esc(en_summary)} — <a href="{_esc(link)}">link</a>'
        )
        en_lines.append(f'↳ Practical effect: {_esc(en_effect)}')
        ru_lines.append(
            f'▪️ <b>{_esc(title_ru)}</b> — {_esc(ru_summary)} — <a href="{_esc(link)}">ссылка</a>'
        )
        ru_lines.append(f'↳ Практический эффект: {_esc(ru_effect)}')

    en_lines.append("")
    en_lines.append(_EN_CHANNEL_HANDLE_LINE)
    ru_lines.append("")
    ru_lines.append(_RU_CHANNEL_HANDLE_LINE)

    text_en = "\n".join(en_lines).strip()
    text_ru = "\n".join(ru_lines).strip()
    chat_id = update.effective_chat.id if update.effective_chat else update.message.chat_id
    await _send_digest_text_html(context, chat_id, text_en, max_len=4090)
    await _send_digest_text_html(context, chat_id, text_ru, max_len=4090)


def _group_hf_watch_picks(picks: list) -> dict:
    grouped = {}
    seen = set()
    for category, paper in picks or []:
        key = (category or "").strip()
        if not key:
            continue
        pid = (getattr(paper, "paper_id", "") or "").strip().lower()
        title = re.sub(r"\s+", " ", (getattr(paper, "title", "") or "").strip().lower())
        url = (getattr(paper, "url", "") or "").strip().lower()
        uniq = pid or f"{title}|{url}"
        dedupe_key = f"{key}|{uniq}"
        if not uniq or dedupe_key in seen:
            continue
        seen.add(dedupe_key)
        grouped.setdefault(key, []).append(paper)
    return grouped


async def _build_hf_watch_texts(picks: list) -> tuple[str, str]:
    now_msk = datetime.now(ZoneInfo("Europe/Moscow")).date()
    week_end = now_msk
    week_start = week_end - timedelta(days=6)
    period = f"{week_start.strftime('%d.%m')}-{week_end.strftime('%d.%m')}"

    header = f'<tg-emoji emoji-id="{_HF_LATEST_EMOJI_ID}">🔬</tg-emoji> <b>Papers to Watch ({period})</b>'
    en_lines = [
        header,
        "",
        "High-signal HuggingFace papers with practical impact for product and engineering teams.",
    ]
    ru_lines = [
        header,
        "",
        "Короткая выборка HF papers с практическим эффектом для продукта и инженерии.",
    ]

    if not picks:
        en_lines.extend(["", "No high-signal papers found this week.", "", _EN_CHANNEL_HANDLE_LINE])
        ru_lines.extend(["", "За неделю не найдено сильных практичных paper-сигналов.", "", _RU_CHANNEL_HANDLE_LINE])
        return "\n".join(en_lines).strip(), "\n".join(ru_lines).strip()

    grouped = _group_hf_watch_picks(picks)

    for category in _HF_WATCH_CATEGORY_ORDER:
        papers = grouped.get(category) or []
        if not papers:
            continue
        en_lines.append("")
        ru_lines.append("")
        en_lines.append(f"<b>{_esc(category)}</b>")
        ru_lines.append(f"<b>{_esc(_HF_WATCH_CATEGORY_RU.get(category, category))}</b>")

        for idx, paper in enumerate(papers):
            title = (getattr(paper, "title", "") or "").strip() or "Untitled paper"
            link = (getattr(paper, "url", "") or "").strip()
            en_summary = _normalize_hf_en_third_person(_compact_hf_summary(getattr(paper, "summary", ""), 155))
            en_effect = _infer_hf_practical_effect_en(title, en_summary)
            title_ru, ru_summary, ru_effect = await _build_hf_ru_item(title, en_summary, en_effect)

            en_lines.append(
                f'▪️ <b>{_esc(title)}</b> — {_esc(en_summary)} — <a href="{_esc(link)}">link</a>'
            )
            en_lines.append(f'↳ Practical effect: {_esc(en_effect)}')
            ru_lines.append(
                f'▪️ <b>{_esc(title_ru)}</b> — {_esc(ru_summary)} — <a href="{_esc(link)}">ссылка</a>'
            )
            ru_lines.append(f'↳ Практический эффект: {_esc(ru_effect)}')
            if idx < (len(papers) - 1):
                en_lines.append("")
                ru_lines.append("")

    en_lines.extend(["", _EN_CHANNEL_HANDLE_LINE])
    ru_lines.extend(["", _RU_CHANNEL_HANDLE_LINE])
    return "\n".join(en_lines).strip(), "\n".join(ru_lines).strip()


async def _error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    if context.error and isinstance(context.error, Conflict):
        logger.error(
            "Конфликт: этот токен уже используется другим процессом (другой бот или n8n). "
            "Создай отдельного бота через @BotFather и укажи его BOT_TOKEN в .env"
        )
        return
    logger.exception("Ошибка: %s", context.error)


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


def _default_parser_sources() -> list:
    """Дефолтный список AI-источников Website parser (перенесено из rssapp + доп. сайты)."""
    return [
        {"type": "blog_google"},
        {"type": "openai_news"},
        {"type": "claude_release_notes"},
        {"type": "openai_codex_changelog"},
        {"type": "time_ai_feed"},
        {"type": "wsj_ai_feed"},
        {"type": "cnbc_ai_feed"},
        {"type": "ai_news_feed"},
        {"type": "the_decoder_feed"},
        {"type": "techcrunch_ai_feed"},
        {"type": "hf_blog_feed"},
        {"type": "midjourney_updates_feed"},
        {"type": "stability_news_feed"},
        {"type": "windsurf_blog_feed"},
        {"type": "sitemap", "url": "https://www.anthropic.com/sitemap.xml", "path_filter": "/news"},
        {"type": "sitemap", "url": "https://www.anthropic.com/sitemap.xml", "path_filter": "/research"},
        {"type": "sitemap", "url": "https://mistral.ai/sitemap.xml", "path_filter": "/news"},
        {"type": "sitemap", "url": "https://docs.x.ai/sitemap.xml", "path_filter": "/release-notes"},
        {
            "type": "sitemap",
            "url": "https://blog.google/sitemap.xml",
            "path_filter": "/products-and-platforms/products/gemini/",
        },
        {"type": "sitemap", "url": "https://www.therundown.ai/sitemap.xml", "path_filter": "/p/"},
        {"type": "sitemap", "url": "https://elevenlabs.io/sitemap.xml", "path_filter": "/blog/"},
        {"type": "sitemap", "url": "https://www.minimax.io/sitemap.xml", "path_filter": "/news"},
        {"type": "sitemap", "url": "https://hailuoai.video/blog-sitemap.xml", "path_filter": "/pages/blog/"},
        {"type": "sitemap", "url": "https://www.wired.com/sitemap.xml", "path_filter": "artificial-intelligence"},
        {"type": "sitemap", "url": "https://www.technologyreview.com/sitemap.xml", "path_filter": "artificial-intelligence"},
    ]


def _merge_parser_sources(current: list[dict], extra: list[dict]) -> tuple[list[dict], int]:
    merged = list(current or [])
    seen = {
        parser_source_identity(src)
        for src in merged
        if parser_source_identity(src)
    }
    added = 0
    for src in extra or []:
        identity = parser_source_identity(src)
        if not identity or identity in seen:
            continue
        seen.add(identity)
        merged.append(src)
        added += 1
    return merged, added


def _parse_digest_days(args: list, default: int = 7) -> int:
    if args and args[0].isdigit():
        return min(max(1, int(args[0])), 60)
    return default


def _parse_positive_int_arg(args: list, index: int, default: int, min_v: int, max_v: int) -> int:
    if len(args) > index and str(args[index]).isdigit():
        return min(max(min_v, int(args[index])), max_v)
    return default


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


# ---------------------------------------------------------------------------
# Functions extracted from original bot.py (modular refactor)
# ---------------------------------------------------------------------------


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


def _parse_backfill_days(args: list, default: int = 3) -> int:
    for raw in args or []:
        token = str(raw).strip()
        if token.isdigit():
            return min(max(1, int(token)), BACKFILL_MAX_DAYS)
    return min(max(1, int(default)), BACKFILL_MAX_DAYS)


def _parse_backfill_mode(args: list) -> str:
    tokens = {str(raw).strip().lower() for raw in (args or []) if str(raw).strip()}
    if tokens & {"mod", "moderation", "manual", "safe", "main_to_moderation", "main_to_mod"}:
        return "main_to_moderation"
    return "default"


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
                    post_url = _build_channel_post_url(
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


def _clean_digest_one_liner(raw_text: str) -> str:
    one_liner = _extract_channel_one_liner(raw_text or "")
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
    client = await _get_telethon_user_client(require_ru_blog_mode=False)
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
            link = _extract_source_link_from_message(text, entities)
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
            post_url = _build_channel_post_url(chat_id, message_id, username)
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


def _split_message_by_lines(text: str, max_len: int = 4090) -> list:
    raw = (text or "").strip("\n")
    if not raw:
        return [""]
    chunks = []
    current = ""
    for line in raw.splitlines():
        line = line.rstrip()
        if not current:
            candidate = line
        else:
            candidate = current + "\n" + line
        if len(candidate) <= max_len:
            current = candidate
            continue
        if current:
            chunks.append(current)
            current = ""
        while len(line) > max_len:
            split_at = line.rfind(" ", 0, max_len)
            if split_at <= 0:
                split_at = max_len
            chunks.append(line[:split_at].rstrip())
            line = line[split_at:].lstrip()
        current = line
    if current:
        chunks.append(current)
    return chunks


def _count_digest_events(text: str) -> int:
    total = 0
    for raw in (text or "").splitlines():
        line = (raw or "").strip()
        if not line:
            continue
        if not (line.startswith("▪️ ") or line.startswith("<tg-emoji")):
            continue
        body = re.sub(r"^.*?</b>\s*", "", line)
        parts = [p.strip() for p in body.split(";") if p.strip()]
        if parts:
            total += len(parts)
    return total


def _visible_digest_len(text: str) -> int:
    raw = re.sub(r"<[^>]+>", "", (text or ""))
    raw = html.unescape(raw)
    raw = raw.replace("\u200b", "")
    return len(raw)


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


def _digest_image_source(lang: str) -> str:
    code = (lang or "").strip().lower()
    if code == "ru":
        return (DIGEST_IMAGE_RU or "").strip()
    return (DIGEST_IMAGE_EN or "").strip()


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


# Keep X autopost entrypoints sourced from helpers/x_helpers.py.
# bot_helpers.py still contains legacy duplicate definitions above; these
# re-imports ensure runtime and tests use the maintained implementation.
from helpers.x_helpers import (  # noqa: E402,F401
    _build_digest_thread_tweets_for_x,
    _build_hf_papers_thread_tweets_for_x,
    _build_x_post_text,
    _cleanup_news_text_for_x,
    _compact_source_url_for_x_thread,
    _default_x_sources,
    _digest_image_path_for_x,
    _ensure_x_lead_emoji,
    _extract_hf_thread_rows_from_message,
    _extract_source_link_from_message,
    _extract_x_metrics,
    _get_x_publisher,
    _is_digest_text_for_x,
    _is_hf_papers_text_for_x,
    _is_x_hashtag_bucket,
    _is_x_reply_restricted_error,
    _is_x_tweet_too_long_error,
    _maybe_autopost_to_x,
    _maybe_autopost_to_x_from_publish_result,
    _normalize_x_hashtag,
    _parser_source_to_line,
    _resolve_local_media_path,
    _resolve_x_mention_candidate,
    _select_x_hashtag,
    _truncate_x_thread_part,
    _x_autopublish_source_chat_ids,
    _x_day_id_msk,
)
