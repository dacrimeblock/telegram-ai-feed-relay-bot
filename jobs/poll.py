# -*- coding: utf-8 -*-
"""RSS / moderation polling job functions."""

import logging
import time
from typing import Optional

from telegram.ext import ContextTypes

from config import (
    AUTO_PUBLISH_CACHE_ENABLED,
    AUTO_PUBLISH_CACHE_FALLBACK_COOLDOWN_SECONDS,
    AUTO_PUBLISH_CACHE_FALLBACK_ENABLED,
    AUTO_SOURCE_MIX_ENABLED,
    AUTOPUBLISH_MAX_AGE_DAYS,
    AUTOPUBLISH_MAX_PER_RUN,
    AUTOPUBLISH_SIGNAL_FILTER_ENABLED,
    AUTOPUBLISH_SIGNAL_PRIORITY_ENABLED,
    AUTOPUBLISH_SIGNAL_STRICT,
    AUTOPUBLISH_SIGNAL_TO_MODERATION,
    BACKFILL_GRACE_ENABLED,
    BACKFILL_GRACE_MAX_DAYS,
    LLM_GATE_DUPLICATE_ENABLED,
    LLM_GATE_ENABLED,
    LLM_GATE_HISTORY_BACKFILL_PER_RUN,
    LLM_GATE_MAX_HISTORY_ITEMS,
    LLM_GATE_WINDOW_DAYS,
    MOD_CHAT_ID,
    MODERATION_MAX_AGE_DAYS,
    MODERATION_MAX_PER_RUN,
    PROMO_TO_MODERATION,
    READY_CHAT_ID,
    REDDIT_MODERATION_MAX_AGE_DAYS,
    TOPIC_DUPLICATE_ANCHOR_WINDOW_MINUTES,
    TOPIC_DUPLICATE_GUARD_ENABLED,
    TOPIC_DUPLICATE_MAX_HISTORY_ITEMS,
    TOPIC_DUPLICATE_WINDOW_MINUTES,
)
from bot_state import (
    _INGESTION_CACHE,
    _INGESTION_SOURCE_KEYS,
    MOD_POLL_LOCK,
    PARSER_REFRESH_LOCK,
    RSS_POLL_LOCK,
    RUNTIME_STATE_RSS_POLL_CACHE_FALLBACK_TS,
    RUNTIME_STATE_MOD_POLL_TS,
    RUNTIME_STATE_RSS_POLL_TS,
)
from storage import (
    claim_publish,
    finalize_publish_claim,
    get_event_audit_since,
    get_published_posts_since,
    get_runtime_state,
    get_semantic_index_since,
    is_already_published,
    is_seen,
    mark_model_seen,
    mark_seen_and_store,
    record_quality_audit,
    set_runtime_state,
    upsert_semantic_index_entry,
)
from quality_gate import (
    classify_autopublish_signals,
    classify_model,
    classify_x_autopublish_eligibility,
    is_model_duplicate,
    is_promo,
)
from llm_gate import (
    embed_text,
    semantic_text_from_item,
    semantic_text_from_post,
)
from rss import _normalize_link_for_dedupe
from reddit_parser import get_last_reddit_filter_stats

logger = logging.getLogger("rss-mod-bot")


def _effective_lookback_days(
    base_days: int,
    last_run_ts: float,
    now_ts: Optional[float] = None,
) -> int:
    base = max(1, int(base_days or 1))
    if not BACKFILL_GRACE_ENABLED or last_run_ts <= 0:
        return base
    stamp = float(now_ts or time.time())
    if stamp <= last_run_ts:
        return base
    downtime_days = int((stamp - last_run_ts) / 86400) + 1
    if downtime_days <= base:
        return base
    return min(BACKFILL_GRACE_MAX_DAYS, downtime_days)


async def job_moderation_poll(context: ContextTypes.DEFAULT_TYPE) -> None:
    """По расписанию: новые посты из X и Reddit — в чат модерации (MOD_CHAT_ID). Website parser в модерацию не попадает."""
    from bot_helpers import (
        _run_blocking,
        _items_for_moderation_from_cache_with_stats,
        _items_for_moderation_with_stats,
        _payload_from_item,
        _send_mod_message,
        _record_quality_count,
    )
    if not MOD_CHAT_ID:
        return
    if MOD_POLL_LOCK.locked():
        logger.info("job_moderation_poll: предыдущий запуск ещё не завершён, пропуск")
        return
    async with MOD_POLL_LOCK:
        now_ts = time.time()
        last_run_ts = await _run_blocking(get_runtime_state, RUNTIME_STATE_MOD_POLL_TS, 0.0)
        lookback_common_days = _effective_lookback_days(MODERATION_MAX_AGE_DAYS, last_run_ts, now_ts)
        lookback_reddit_days = _effective_lookback_days(REDDIT_MODERATION_MAX_AGE_DAYS, last_run_ts, now_ts)
        if lookback_common_days > MODERATION_MAX_AGE_DAYS or lookback_reddit_days > REDDIT_MODERATION_MAX_AGE_DAYS:
            logger.info(
                "job_moderation_poll: grace lookback enabled common=%sd reddit=%sd (base %sd/%sd)",
                lookback_common_days,
                lookback_reddit_days,
                MODERATION_MAX_AGE_DAYS,
                REDDIT_MODERATION_MAX_AGE_DAYS,
            )
        moderation_loader = (
            _items_for_moderation_from_cache_with_stats
            if AUTO_PUBLISH_CACHE_ENABLED
            else _items_for_moderation_with_stats
        )
        items, source_stats = await _run_blocking(
            moderation_loader,
            lookback_common_days,
            lookback_reddit_days,
        )
        reddit_stats = await _run_blocking(get_last_reddit_filter_stats)
        sent = 0
        skipped_seen = 0
        skipped_limit = 0
        for idx, item in enumerate(items):
            if sent >= MODERATION_MAX_PER_RUN:
                skipped_limit += max(0, len(items) - idx)
                break
            if await _run_blocking(is_seen, item.dedupe_key):
                skipped_seen += 1
                continue
            payload = _payload_from_item(item, auto_publish=False)
            await _run_blocking(mark_seen_and_store, item.dedupe_key, item.callback_key, payload)
            try:
                await _send_mod_message(context, MOD_CHAT_ID, item)
                sent += 1
            except Exception as e:
                logger.exception("Модерация: не удалось отправить кандидата %s: %s", item.callback_key, e)
        await _record_quality_count("dropped_mod_age_common", source_stats.get("dropped_mod_age_common", 0), source="moderation")
        await _record_quality_count("dropped_mod_age_reddit", source_stats.get("dropped_mod_age_reddit", 0), source="moderation")
        await _record_quality_count("mod_skipped_seen", skipped_seen, source="moderation")
        await _record_quality_count("mod_skipped_limit", skipped_limit, source="moderation")
        await _record_quality_count("reddit_no_engagement", int(reddit_stats.get("no_engagement") or 0), source="reddit")
        await _record_quality_count("reddit_below_threshold", int(reddit_stats.get("below_threshold") or 0), source="reddit")
        if reddit_stats.get("fallback_used"):
            await _record_quality_count(
                "reddit_metrics_fallback",
                int(reddit_stats.get("fallback_items") or 1),
                source="reddit",
            )
        await _run_blocking(set_runtime_state, RUNTIME_STATE_MOD_POLL_TS, time.time())
        if sent:
            logger.info("Модерация: отправлено кандидатов в чат: %d", sent)


async def job_rss_poll(context: ContextTypes.DEFAULT_TYPE) -> None:
    from bot_helpers import (
        _run_blocking,
        _autopublish_items_from_ingestion_cache,
        _items_for_auto_publish_with_stats,
        _mix_items_by_source,
        _prioritize_items_by_signal,
        _is_signal_filter_source_enabled,
        _autopublish_signal_allowlist,
        _autopublish_signal_source,
        _send_to_moderation_with_reason,
        _send_rejected_post_audit,
        _quality_block_payload,
        _quality_block_callback_key,
        _record_quality_count,
        _topic_duplicate_reason,
        _is_topic_duplicate_hard_block,
        _topic_tokens_for_item,
        _topic_tokens_from_text,
        _topic_anchor_tokens_from_link,
        _topic_tokens_for_published_post,
        _is_llm_gate_target_item,
        _llm_gate_decision,
        _blocked_audit_event,
        _merge_release_update_if_possible,
        _publish_item_to_ready_channels,
        _record_event_for_item,
        _save_release_merge_anchor,
        _maybe_autopost_to_x_from_publish_result,
        _maybe_send_translation_alert,
        _merge_topic_history_row,
        _semantic_history_from_published,
    )
    if not READY_CHAT_ID:
        logger.warning("READY_CHAT_ID не задан, пропуск опроса RSS")
        return
    if RSS_POLL_LOCK.locked():
        logger.info("job_rss_poll: предыдущий запуск ещё не завершён, пропуск")
        return
    async with RSS_POLL_LOCK:
        now_ts = time.time()
        last_run_ts = await _run_blocking(get_runtime_state, RUNTIME_STATE_RSS_POLL_TS, 0.0)
        lookback_days = _effective_lookback_days(AUTOPUBLISH_MAX_AGE_DAYS, last_run_ts, now_ts)
        if lookback_days > AUTOPUBLISH_MAX_AGE_DAYS:
            logger.info(
                "job_rss_poll: grace lookback enabled=%sd (base=%sd)",
                lookback_days,
                AUTOPUBLISH_MAX_AGE_DAYS,
            )
        if AUTO_PUBLISH_CACHE_ENABLED:
            items, source_stats = _autopublish_items_from_ingestion_cache(lookback_days)
            stale_sources = [
                key for key in _INGESTION_SOURCE_KEYS
                if int(source_stats.get(f"{key}_cache_stale", 0) or 0) == 1
            ]
            if stale_sources:
                logger.info("job_rss_poll: stale ingest caches=%s", ",".join(stale_sources))
            if not items:
                logger.info("job_rss_poll: no candidates from ingest cache (lookback=%sd)", lookback_days)
                cache_fallback_candidates = [
                    key for key in _INGESTION_SOURCE_KEYS
                    if int(source_stats.get(f"{key}_cache_items", 0) or 0) == 0
                    and (
                        float(source_stats.get(f"{key}_cache_age_s", -1) or -1) < 0.0
                        or bool((_INGESTION_CACHE.get(key) or {}).get("last_error"))
                    )
                ]
                if PARSER_REFRESH_LOCK.locked():
                    cache_fallback_candidates = []
                if AUTO_PUBLISH_CACHE_FALLBACK_ENABLED and cache_fallback_candidates:
                    last_fallback_ts = await _run_blocking(
                        get_runtime_state,
                        RUNTIME_STATE_RSS_POLL_CACHE_FALLBACK_TS,
                        0.0,
                    )
                    cooldown_s = max(30, int(AUTO_PUBLISH_CACHE_FALLBACK_COOLDOWN_SECONDS))
                    if now_ts - float(last_fallback_ts or 0.0) >= cooldown_s:
                        logger.warning(
                            "job_rss_poll: ingest cache fallback to direct fetch sources=%s cooldown=%ss",
                            ",".join(cache_fallback_candidates),
                            cooldown_s,
                        )
                        direct_items, direct_stats = await _run_blocking(
                            _items_for_auto_publish_with_stats,
                            lookback_days,
                        )
                        items = list(direct_items or [])
                        merged_stats = dict(source_stats or {})
                        merged_stats.update(dict(direct_stats or {}))
                        merged_stats["cache_fallback_used"] = 1
                        source_stats = merged_stats
                        await _run_blocking(
                            set_runtime_state,
                            RUNTIME_STATE_RSS_POLL_CACHE_FALLBACK_TS,
                            time.time(),
                        )
                    else:
                        logger.info(
                            "job_rss_poll: cache fallback cooldown active remaining=%ss",
                            max(0, cooldown_s - int(now_ts - float(last_fallback_ts or 0.0))),
                        )
        else:
            items, source_stats = await _run_blocking(_items_for_auto_publish_with_stats, lookback_days)
        if items and AUTO_SOURCE_MIX_ENABLED:
            items = _mix_items_by_source(items)
        if items and AUTOPUBLISH_SIGNAL_PRIORITY_ENABLED:
            items = _prioritize_items_by_signal(items)
        new_auto_count = 0
        skipped_claimed = 0
        skipped_published = 0
        skipped_limit = 0
        topic_history: list[dict] = []
        if TOPIC_DUPLICATE_GUARD_ENABLED and items:
            topic_window_base = max(10, int(TOPIC_DUPLICATE_WINDOW_MINUTES))
            topic_window_anchor = max(topic_window_base, int(TOPIC_DUPLICATE_ANCHOR_WINDOW_MINUTES))
            topic_cutoff_ts = time.time() - topic_window_anchor * 60
            recent_topic_events = await _run_blocking(
                get_event_audit_since,
                topic_cutoff_ts,
                ["published_ok"],
                max(20, int(TOPIC_DUPLICATE_MAX_HISTORY_ITEMS)),
            )
            for row in recent_topic_events:
                if not isinstance(row, dict):
                    continue
                row_link = (row.get("link") or "").strip()
                tks = _topic_tokens_from_text((row.get("title") or "").strip())
                if row_link:
                    tks |= _topic_anchor_tokens_from_link(row_link)
                if not tks:
                    continue
                _merge_topic_history_row(
                    topic_history,
                    tokens=tks,
                    link=row_link,
                    title=(row.get("title") or "").strip(),
                    ts=float(row.get("ts") or 0.0),
                )
            # Enrich topic history with actually published one-liners (stronger than title-only audit rows).
            # This helps block same-theme rewrites across sources within the configured 1-2 day horizon.
            recent_published_posts = await _run_blocking(get_published_posts_since, topic_cutoff_ts)
            for row in recent_published_posts:
                if not isinstance(row, dict):
                    continue
                row_link = (row.get("link") or "").strip()
                tks = _topic_tokens_for_published_post(row)
                if not tks:
                    continue
                _merge_topic_history_row(
                    topic_history,
                    tokens=tks,
                    link=row_link,
                    title=(row.get("one_liner") or row.get("title") or "").strip(),
                    ts=float(row.get("published_at") or 0.0),
                )
            topic_history.sort(key=lambda x: float((x or {}).get("ts") or 0.0))
            if len(topic_history) > max(20, int(TOPIC_DUPLICATE_MAX_HISTORY_ITEMS)):
                topic_history = topic_history[-int(TOPIC_DUPLICATE_MAX_HISTORY_ITEMS):]
        semantic_history = []
        if LLM_GATE_ENABLED and LLM_GATE_DUPLICATE_ENABLED and any(_is_llm_gate_target_item(i) for i in items):
            cutoff_ts = time.time() - max(1, LLM_GATE_WINDOW_DAYS) * 86400
            semantic_history = await _run_blocking(
                get_semantic_index_since,
                cutoff_ts,
                LLM_GATE_MAX_HISTORY_ITEMS,
            )
            semantic_link_keys = {
                (e.get("link_key") or "").strip()
                for e in semantic_history
                if isinstance(e, dict)
            }
            if LLM_GATE_HISTORY_BACKFILL_PER_RUN > 0:
                recent_posts = await _run_blocking(get_published_posts_since, cutoff_ts)
                to_backfill = _semantic_history_from_published(
                    recent_posts,
                    semantic_link_keys,
                    LLM_GATE_HISTORY_BACKFILL_PER_RUN,
                )
                for e in to_backfill:
                    emb = await _run_blocking(embed_text, e.get("text") or "")
                    if not emb:
                        continue
                    link_key = (e.get("link_key") or "").strip()
                    pub_ts = float(e.get("published_at") or time.time())
                    await _run_blocking(
                        upsert_semantic_index_entry,
                        link_key,
                        e.get("text") or "",
                        emb,
                        "published_history",
                        pub_ts,
                    )
                    semantic_history.append({
                        "ts": pub_ts,
                        "link_key": link_key,
                        "source": "published_history",
                        "text": e.get("text") or "",
                        "embedding": emb,
                    })
                    semantic_link_keys.add(link_key)
                if to_backfill:
                    semantic_history = sorted(
                        semantic_history,
                        key=lambda x: float((x or {}).get("ts") or 0.0),
                    )[-LLM_GATE_MAX_HISTORY_ITEMS:]
        for item in items:
            if new_auto_count >= AUTOPUBLISH_MAX_PER_RUN:
                skipped_limit += 1
                continue
            claimed = await _run_blocking(claim_publish, item.dedupe_key)
            if not claimed:
                skipped_claimed += 1
                continue
            # Повторная проверка по истории перед отправкой (гонки, обрезка seen по 1000)
            if await _run_blocking(is_already_published, item.dedupe_key):
                skipped_published += 1
                await _run_blocking(finalize_publish_claim, item.dedupe_key, False)
                continue
            model_id = classify_model(item)
            promo_blocked, promo_reasons = is_promo(item)
            if promo_blocked:
                logger.info("PROMO_BLOCKED dedupe=%s model=%s reasons=%s", item.dedupe_key, model_id, promo_reasons)
                await _run_blocking(
                    record_quality_audit,
                    "blocked_promo",
                    ",".join(promo_reasons),
                    model_id,
                    item.dedupe_key,
                    "auto",
                )
                if PROMO_TO_MODERATION:
                    await _send_to_moderation_with_reason(
                        context=context,
                        item=item,
                        reason_code="PROMO_BLOCKED",
                        reason_text="; ".join(promo_reasons),
                        source="auto",
                        model_id=model_id,
                    )
                else:
                    await _send_rejected_post_audit(
                        context,
                        _quality_block_payload(
                            item,
                            "PROMO_BLOCKED",
                            "; ".join(promo_reasons),
                            "auto",
                            model_id,
                        ),
                        callback_key=_quality_block_callback_key(item),
                        moderator_user_id=None,
                    )
                await _run_blocking(finalize_publish_claim, item.dedupe_key, False)
                continue

            signal_tags: set[str] = set()
            signal_reasons: list[str] = []
            signal_tags: set[str] = set()
            signal_reasons: list[str] = []
            if AUTOPUBLISH_SIGNAL_FILTER_ENABLED and _is_signal_filter_source_enabled(item):
                signal_tags, signal_reasons = classify_autopublish_signals(item)
                allowed_signal_tags = _autopublish_signal_allowlist()
                matched_signal_tags = sorted(signal_tags & allowed_signal_tags)
                should_block_signal = (not matched_signal_tags) and (
                    AUTOPUBLISH_SIGNAL_STRICT or bool(signal_tags)
                )
                if should_block_signal:
                    reason = (
                        f"source={_autopublish_signal_source(item)} "
                        f"signals={','.join(sorted(signal_tags)) or '-'} "
                        f"allow={','.join(sorted(allowed_signal_tags))}"
                    )
                    if signal_reasons:
                        reason = f"{reason} ({'; '.join(signal_reasons)})"
                    logger.info(
                        "SIGNAL_FILTER_BLOCKED dedupe=%s model=%s reason=%s",
                        item.dedupe_key,
                        model_id,
                        reason,
                    )
                    await _run_blocking(
                        record_quality_audit,
                        "blocked_signal",
                        reason,
                        model_id,
                        item.dedupe_key,
                        "auto",
                    )
                    if AUTOPUBLISH_SIGNAL_TO_MODERATION:
                        await _send_to_moderation_with_reason(
                            context=context,
                            item=item,
                            reason_code="SIGNAL_FILTER_BLOCKED",
                            reason_text=reason,
                            source="auto",
                            model_id=model_id,
                        )
                    else:
                        await _send_rejected_post_audit(
                            context,
                            _quality_block_payload(
                                item,
                                "SIGNAL_FILTER_BLOCKED",
                                reason,
                                "auto",
                                model_id,
                            ),
                            callback_key=_quality_block_callback_key(item),
                            moderator_user_id=None,
                        )
                    await _run_blocking(finalize_publish_claim, item.dedupe_key, False)
                    continue

            if _autopublish_signal_source(item) == "x":
                x_ok, x_reason = classify_x_autopublish_eligibility(
                    item,
                    signal_tags=(signal_tags or None),
                )
                if not x_ok:
                    reason = (
                        f"source=x gate={x_reason} "
                        f"signals={','.join(sorted(signal_tags)) or '-'}"
                    )
                    logger.info(
                        "X_QUALITY_BLOCKED dedupe=%s model=%s reason=%s",
                        item.dedupe_key,
                        model_id,
                        reason,
                    )
                    await _run_blocking(
                        record_quality_audit,
                        "blocked_signal",
                        reason,
                        model_id,
                        item.dedupe_key,
                        "auto",
                    )
                    await _send_rejected_post_audit(
                        context,
                        _quality_block_payload(
                            item,
                            "X_QUALITY_BLOCKED",
                            reason,
                            "auto",
                            model_id,
                        ),
                        callback_key=_quality_block_callback_key(item),
                        moderator_user_id=None,
                    )
                    await _run_blocking(finalize_publish_claim, item.dedupe_key, False)
                    continue

            is_dup, dup_reason, dedupe_meta = is_model_duplicate(item, model_id)
            if is_dup:
                logger.info("MODEL_DUPLICATE_BLOCKED dedupe=%s model=%s reason=%s", item.dedupe_key, model_id, dup_reason)
                await _run_blocking(
                    record_quality_audit,
                    "blocked_duplicate",
                    dup_reason,
                    model_id,
                    item.dedupe_key,
                    "auto",
                )
                await _send_to_moderation_with_reason(
                    context=context,
                    item=item,
                    reason_code="MODEL_DUPLICATE_BLOCKED",
                    reason_text=dup_reason,
                    source="auto",
                    model_id=model_id,
                )
                await _run_blocking(finalize_publish_claim, item.dedupe_key, False)
                continue
            topic_dup, topic_reason = _topic_duplicate_reason(
                _topic_tokens_for_item(item),
                (getattr(item, "link", None) or "").strip(),
                topic_history,
            )
            if topic_dup:
                if _is_topic_duplicate_hard_block(topic_reason):
                    logger.info(
                        "TOPIC_DUPLICATE_BLOCKED dedupe=%s model=%s reason=%s",
                        item.dedupe_key,
                        model_id,
                        topic_reason,
                    )
                    await _run_blocking(
                        record_quality_audit,
                        "blocked_duplicate",
                        topic_reason,
                        model_id,
                        item.dedupe_key,
                        "auto",
                    )
                    await _send_to_moderation_with_reason(
                        context=context,
                        item=item,
                        reason_code="TOPIC_DUPLICATE_BLOCKED",
                        reason_text=topic_reason,
                        source="auto",
                        model_id=model_id,
                    )
                    await _run_blocking(finalize_publish_claim, item.dedupe_key, False)
                    continue
                logger.info(
                    "TOPIC_DUPLICATE_SOFT dedupe=%s model=%s reason=%s",
                    item.dedupe_key,
                    model_id,
                    topic_reason,
                )
                await _run_blocking(
                    record_quality_audit,
                    "soft_duplicate",
                    topic_reason,
                    model_id,
                    item.dedupe_key,
                    "auto",
                )
            candidate_embedding = None
            llm_blocked, llm_reason_code, llm_reason_text, candidate_embedding, semantic_history = await _llm_gate_decision(
                item,
                semantic_history,
            )
            if llm_blocked:
                logger.info(
                    "%s dedupe=%s model=%s reason=%s",
                    llm_reason_code,
                    item.dedupe_key,
                    model_id,
                    llm_reason_text,
                )
                await _run_blocking(
                    record_quality_audit,
                    _blocked_audit_event(llm_reason_code),
                    llm_reason_text,
                    model_id,
                    item.dedupe_key,
                    "auto",
                )
                await _send_to_moderation_with_reason(
                    context=context,
                    item=item,
                    reason_code=llm_reason_code,
                    reason_text=llm_reason_text,
                    source="auto",
                    model_id=model_id,
                )
                await _run_blocking(finalize_publish_claim, item.dedupe_key, False)
                continue
            merged = await _merge_release_update_if_possible(
                context=context,
                item=item,
                model_id=model_id,
                source="auto",
            )
            if merged:
                await _run_blocking(
                    mark_model_seen,
                    model_id,
                    dedupe_meta.get("link_key", ""),
                    dedupe_meta.get("title_fp", ""),
                )
                await _run_blocking(
                    record_quality_audit,
                    "published_ok",
                    "release_merged",
                    model_id,
                    item.dedupe_key,
                    "auto",
                )
                if TOPIC_DUPLICATE_GUARD_ENABLED:
                    tks = _topic_tokens_for_item(item)
                    tks |= _topic_anchor_tokens_from_link((getattr(item, "link", None) or "").strip())
                    if tks:
                        _merge_topic_history_row(
                            topic_history,
                            tokens=tks,
                            link=(getattr(item, "link", None) or "").strip(),
                            title=(getattr(item, "title", None) or "").strip(),
                            ts=time.time(),
                        )
                        if len(topic_history) > max(20, int(TOPIC_DUPLICATE_MAX_HISTORY_ITEMS)):
                            topic_history = topic_history[-int(TOPIC_DUPLICATE_MAX_HISTORY_ITEMS):]
                await _run_blocking(finalize_publish_claim, item.dedupe_key, True)
                new_auto_count += 1
                continue
            try:
                result = await _publish_item_to_ready_channels(
                    context=context,
                    item=item,
                    model_id=model_id,
                    source="auto",
                )
                if result.status == "published":
                    await _run_blocking(
                        mark_model_seen,
                        model_id,
                        dedupe_meta.get("link_key", ""),
                        dedupe_meta.get("title_fp", ""),
                    )
                    await _run_blocking(
                        _record_event_for_item,
                        "published_ok",
                        item,
                        "",
                        "auto",
                    )
                    await _run_blocking(
                        record_quality_audit,
                        "published_ok",
                        "",
                        model_id,
                        item.dedupe_key,
                        "auto",
                    )
                    await _save_release_merge_anchor(
                        item,
                        model_id=model_id,
                        source="auto",
                        one_liner_en=result.one_liner,
                        one_liner_ru=result.one_liner_ru,
                        publish_refs=result.publish_refs,
                    )
                    await _maybe_autopost_to_x_from_publish_result(
                        item,
                        result,
                        source="auto",
                    )
                    if TOPIC_DUPLICATE_GUARD_ENABLED:
                        tks = _topic_tokens_for_item(item)
                        tks |= _topic_anchor_tokens_from_link((getattr(item, "link", None) or "").strip())
                        if tks:
                            _merge_topic_history_row(
                                topic_history,
                                tokens=tks,
                                link=(getattr(item, "link", None) or "").strip(),
                                title=(result.one_liner or getattr(item, "title", None) or "").strip(),
                                ts=time.time(),
                            )
                            if len(topic_history) > max(20, int(TOPIC_DUPLICATE_MAX_HISTORY_ITEMS)):
                                topic_history = topic_history[-int(TOPIC_DUPLICATE_MAX_HISTORY_ITEMS):]
                    await _run_blocking(finalize_publish_claim, item.dedupe_key, True)
                    if _is_llm_gate_target_item(item) and candidate_embedding:
                        semantic_text = semantic_text_from_post(result.one_liner, item.link)
                        if not semantic_text:
                            semantic_text = semantic_text_from_item(item)
                        title_orig = (item.title or "").strip()
                        if title_orig and "title:" not in (semantic_text or "").lower():
                            semantic_text = f"{(semantic_text or '').strip()} | title: {title_orig}"[:1800]
                        link_key = _normalize_link_for_dedupe(item.link)
                        stamp = time.time()
                        await _run_blocking(
                            upsert_semantic_index_entry,
                            link_key,
                            semantic_text,
                            candidate_embedding,
                            "auto_publish",
                            stamp,
                        )
                        semantic_history.append({
                            "ts": stamp,
                            "link_key": link_key,
                            "source": "auto_publish",
                            "text": semantic_text,
                            "embedding": candidate_embedding,
                        })
                        semantic_history = sorted(
                            semantic_history,
                            key=lambda x: float((x or {}).get("ts") or 0.0),
                        )[-LLM_GATE_MAX_HISTORY_ITEMS:]
                    new_auto_count += 1
                else:
                    event_name = _blocked_audit_event(result.reason_code)
                    logger.warning(
                        "%s dedupe=%s model=%s reason=%s",
                        (result.reason_code or "ATOMIC_BLOCKED"),
                        item.dedupe_key,
                        model_id,
                        result.reason_code or result.reason_text,
                    )
                    await _run_blocking(
                        record_quality_audit,
                        event_name,
                        result.reason_text or result.reason_code,
                        model_id,
                        item.dedupe_key,
                        "auto",
                    )
                    await _run_blocking(finalize_publish_claim, item.dedupe_key, False)
                    if result.reason_code == "RU_TRANSLATION_FAILED":
                        await _maybe_send_translation_alert(context)
            except Exception as e:
                await _run_blocking(finalize_publish_claim, item.dedupe_key, False)
                logger.exception("Не удалось автопубликовать: %s", e)
        await _record_quality_count("dropped_auto_age", source_stats.get("dropped_auto_age", 0), source="auto")
        await _record_quality_count(
            "parser_dropped_allowlist",
            source_stats.get("parser_dropped_allowlist", 0),
            source="auto",
        )
        await _record_quality_count(
            "parser_dropped_source_date_missing",
            source_stats.get("parser_dropped_source_date_missing", 0),
            source="auto",
        )
        await _record_quality_count(
            "parser_dropped_source_date_budget",
            source_stats.get("parser_dropped_source_date_budget", 0),
            source="auto",
        )
        await _record_quality_count(
            "parser_source_date_checks",
            source_stats.get("parser_source_date_checks", 0),
            source="auto",
        )
        await _record_quality_count(
            "parser_dropped_age",
            source_stats.get("parser_dropped_age", 0),
            source="auto",
        )
        await _record_quality_count(
            "parser_dropped_limit",
            source_stats.get("parser_dropped_limit", 0),
            source="auto",
        )
        await _record_quality_count(
            "parser_seeded_new_source_items",
            source_stats.get("parser_seeded_new_source_items", 0),
            source="auto",
        )
        await _record_quality_count(
            "parser_seeded_new_sources",
            source_stats.get("parser_seeded_new_sources", 0),
            source="auto",
        )
        await _record_quality_count(
            "websites_dropped_source_date_missing",
            source_stats.get("websites_dropped_source_date_missing", 0),
            source="auto",
        )
        await _record_quality_count(
            "websites_dropped_source_date_old",
            source_stats.get("websites_dropped_source_date_old", 0),
            source="auto",
        )
        await _record_quality_count(
            "websites_dropped_source_date_budget",
            source_stats.get("websites_dropped_source_date_budget", 0),
            source="auto",
        )
        await _record_quality_count("auto_skipped_claimed", skipped_claimed, source="auto")
        await _record_quality_count("auto_skipped_published", skipped_published, source="auto")
        await _record_quality_count("auto_skipped_limit", skipped_limit, source="auto")
        await _run_blocking(set_runtime_state, RUNTIME_STATE_RSS_POLL_TS, time.time())
        if new_auto_count:
            logger.info("Автопубликация в канал: %d постов", new_auto_count)
        if skipped_limit:
            logger.info(
                "job_rss_poll: per-run autopublish limit reached published=%d skipped_limit=%d limit=%d",
                new_auto_count,
                skipped_limit,
                AUTOPUBLISH_MAX_PER_RUN,
            )
