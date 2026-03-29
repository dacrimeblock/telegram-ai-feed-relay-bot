# -*- coding: utf-8 -*-
"""Daily quality report job."""

import logging
import time

from telegram.ext import ContextTypes

from config import (
    PENDING_MAX_AGE_DAYS,
    PENDING_MAX_ITEMS,
    QUALITY_REPORT_CHAT_ID,
)
from storage import (
    cleanup_pending,
    count_translation_failures_since,
    get_fetch_incidents_since,
    get_pending_stats,
    get_quality_counters_since,
    get_runtime_state_json,
)

logger = logging.getLogger("rss-mod-bot")


async def job_quality_report_daily(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Ежедневный короткий отчёт по quality gate в админ-чат."""
    from bot_helpers import _run_blocking, _record_quality_count
    if not QUALITY_REPORT_CHAT_ID:
        return
    cleanup_stats = await _run_blocking(cleanup_pending, PENDING_MAX_AGE_DAYS, PENDING_MAX_ITEMS)
    removed_pending = int(cleanup_stats.get("removed_by_age", 0)) + int(cleanup_stats.get("removed_by_limit", 0))
    await _record_quality_count("pending_cleanup_removed", removed_pending, source="daily_cleanup")

    cutoff = time.time() - 24 * 3600
    counters = await _run_blocking(get_quality_counters_since, cutoff)
    pending = await _run_blocking(get_pending_stats, PENDING_MAX_AGE_DAYS)
    try:
        await context.bot.send_message(
            chat_id=QUALITY_REPORT_CHAT_ID,
            text=(
                "📊 <b>Quality Gate (24h)</b>\n"
                f"published_ok: <b>{counters.get('published_ok', 0)}</b>\n"
                f"blocked_promo: <b>{counters.get('blocked_promo', 0)}</b>\n"
                f"blocked_signal: <b>{counters.get('blocked_signal', 0)}</b>\n"
                f"blocked_duplicate: <b>{counters.get('blocked_duplicate', 0)}</b>\n"
                f"blocked_irrelevant: <b>{counters.get('blocked_irrelevant', 0)}</b>\n"
                f"blocked_ru_translation: <b>{counters.get('blocked_ru_translation', 0)}</b>\n\n"
                "🧹 <b>Drops/Skips</b>\n"
                f"dropped_auto_age: <b>{counters.get('dropped_auto_age', 0)}</b>\n"
                f"parser_dropped_allowlist: <b>{counters.get('parser_dropped_allowlist', 0)}</b>\n"
                f"parser_dropped_source_date_missing: <b>{counters.get('parser_dropped_source_date_missing', 0)}</b>\n"
                f"parser_dropped_source_date_budget: <b>{counters.get('parser_dropped_source_date_budget', 0)}</b>\n"
                f"parser_source_date_checks: <b>{counters.get('parser_source_date_checks', 0)}</b>\n"
                f"parser_dropped_age: <b>{counters.get('parser_dropped_age', 0)}</b>\n"
                f"parser_dropped_limit: <b>{counters.get('parser_dropped_limit', 0)}</b>\n"
                f"websites_dropped_source_date_missing: <b>{counters.get('websites_dropped_source_date_missing', 0)}</b>\n"
                f"websites_dropped_source_date_old: <b>{counters.get('websites_dropped_source_date_old', 0)}</b>\n"
                f"dropped_mod_age_common: <b>{counters.get('dropped_mod_age_common', 0)}</b>\n"
                f"dropped_mod_age_reddit: <b>{counters.get('dropped_mod_age_reddit', 0)}</b>\n"
                f"auto_skipped_claimed: <b>{counters.get('auto_skipped_claimed', 0)}</b>\n"
                f"auto_skipped_published: <b>{counters.get('auto_skipped_published', 0)}</b>\n"
                f"mod_skipped_seen: <b>{counters.get('mod_skipped_seen', 0)}</b>\n"
                f"mod_skipped_limit: <b>{counters.get('mod_skipped_limit', 0)}</b>\n\n"
                "🔴 <b>Reddit</b>\n"
                f"reddit_no_engagement: <b>{counters.get('reddit_no_engagement', 0)}</b>\n"
                f"reddit_below_threshold: <b>{counters.get('reddit_below_threshold', 0)}</b>\n"
                f"reddit_metrics_fallback: <b>{counters.get('reddit_metrics_fallback', 0)}</b>\n\n"
                "📦 <b>Pending</b>\n"
                f"pending_total: <b>{pending.get('pending_total', 0)}</b>\n"
                f"pending_old(>{PENDING_MAX_AGE_DAYS}d): <b>{pending.get('pending_old', 0)}</b>\n"
                f"pending_cleanup_removed: <b>{removed_pending}</b>"
            ),
            parse_mode="HTML",
            disable_web_page_preview=True,
        )
        incidents = await _run_blocking(get_fetch_incidents_since, cutoff)
        trans_429 = await _run_blocking(count_translation_failures_since, cutoff, "429")
        parser_dropped = await _run_blocking(get_runtime_state_json, "parser_last_dropped_no_date", None)
        if incidents or trans_429 or parser_dropped:
            block = ["⚠️ <b>Fetch & API (24h)</b>"]
            if incidents:
                by_kind = {}
                for e in incidents:
                    k = (e.get("kind") or "unknown").strip()
                    by_kind[k] = by_kind.get(k, 0) + 1
                block.append(" ".join(f"{k}: {v}" for k, v in sorted(by_kind.items())))
            if trans_429:
                block.append(f"Translation 429: <b>{trans_429}</b> (проверь квоту OpenAI)")
            if parser_dropped and isinstance(parser_dropped, dict):
                total = parser_dropped.get("total", 0)
                by_src = parser_dropped.get("by_source", {})
                if total:
                    block.append(f"Parser без даты: <b>{total}</b> постов")
                    if by_src:
                        top = sorted(by_src.items(), key=lambda x: -x[1])[:5]
                        block.append("Источники: " + ", ".join(f"{s}:{c}" for s, c in top))
            if len(block) > 1:
                try:
                    await context.bot.send_message(
                        chat_id=QUALITY_REPORT_CHAT_ID,
                        text="\n".join(block),
                        parse_mode="HTML",
                        disable_web_page_preview=True,
                    )
                except Exception:
                    pass
    except Exception as e:
        logger.warning("job_quality_report_daily: не удалось отправить отчёт: %s", e)
