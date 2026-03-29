# -*- coding: utf-8 -*-
"""Pipeline watchdog for stale ingestion caches and long publish silence."""

from html import escape
import logging
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from telegram.ext import ContextTypes

from bot_state import (
    RUNTIME_STATE_INGEST_STATUS_JSON,
    RUNTIME_STATE_PIPELINE_WATCHDOG_JSON,
)
from config import (
    GITHUB_AWESOME_READY_CHAT_ID,
    GITHUB_READY_CHAT_ID,
    GITHUB_READY_CHAT_ID_RU,
    PIPELINE_WATCHDOG_ALERT_CHAT_ID,
    PIPELINE_WATCHDOG_ALERT_COOLDOWN_MINUTES,
    PIPELINE_WATCHDOG_CHECK_INTERVAL_MINUTES,
    PIPELINE_WATCHDOG_ENABLED,
    PIPELINE_WATCHDOG_INGEST_STALE_MINUTES,
    PIPELINE_WATCHDOG_PUBLISH_SILENCE_MINUTES,
    READY_CHAT_ID,
    READY_CHAT_ID_RU,
)
from storage import (
    get_published_posts_since,
    get_runtime_state_json,
    set_runtime_state_json,
)

logger = logging.getLogger("rss-mod-bot")


def _fmt_msk(ts: float) -> str:
    if ts <= 0:
        return "-"
    return datetime.fromtimestamp(ts, tz=ZoneInfo("Europe/Moscow")).strftime("%Y-%m-%d %H:%M:%S MSK")


def _pipeline_watchdog_targets() -> list[tuple[str, str, tuple[str, ...]]]:
    raw = [
        ("feedrelay", (READY_CHAT_ID or "").strip(), ("rssapp", "hf", "websites_parser")),
        ("feedrelayru", (READY_CHAT_ID_RU or "").strip(), ("rssapp", "hf", "websites_parser")),
        ("aireleases", (GITHUB_READY_CHAT_ID or "").strip(), ("github", "hf", "websites_parser")),
        ("aireleases_ru", (GITHUB_READY_CHAT_ID_RU or "").strip(), ("github", "hf", "websites_parser")),
        ("awesome_github", (GITHUB_AWESOME_READY_CHAT_ID or "").strip(), ("github",)),
    ]
    out: list[tuple[str, str, tuple[str, ...]]] = []
    seen_chat_ids: set[str] = set()
    for name, chat_id, source_keys in raw:
        if not chat_id or chat_id in seen_chat_ids:
            continue
        seen_chat_ids.add(chat_id)
        out.append((name, chat_id, source_keys))
    return out


async def job_pipeline_watchdog(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Alert operators when publish targets go silent or ingestion caches go stale."""
    from bot_helpers import _run_blocking

    if not PIPELINE_WATCHDOG_ENABLED:
        return
    alert_chat_id = (PIPELINE_WATCHDOG_ALERT_CHAT_ID or "").strip()
    if not alert_chat_id:
        return

    now_ts = time.time()
    stale_threshold_s = max(15, int(PIPELINE_WATCHDOG_INGEST_STALE_MINUTES)) * 60
    silence_threshold_s = max(30, int(PIPELINE_WATCHDOG_PUBLISH_SILENCE_MINUTES)) * 60
    cooldown_s = max(
        int(PIPELINE_WATCHDOG_CHECK_INTERVAL_MINUTES) * 60,
        max(5, int(PIPELINE_WATCHDOG_ALERT_COOLDOWN_MINUTES)) * 60,
    )

    ingest_status = await _run_blocking(get_runtime_state_json, RUNTIME_STATE_INGEST_STATUS_JSON, {}) or {}
    posts_cutoff = now_ts - max(7 * 86400, silence_threshold_s * 2)
    published_posts = await _run_blocking(get_published_posts_since, posts_cutoff)
    latest_by_chat: dict[str, dict] = {}
    for post in published_posts or []:
        chat_id = str(post.get("chat_id") or "").strip()
        if not chat_id:
            continue
        ts = float(post.get("published_at") or 0.0)
        prev = latest_by_chat.get(chat_id)
        if prev is None or ts > float(prev.get("published_at") or 0.0):
            latest_by_chat[chat_id] = post

    issues: dict[str, str] = {}

    for source_key in ("rssapp", "github", "hf", "websites_parser"):
        row = ingest_status.get(source_key)
        if not isinstance(row, dict):
            continue
        updated_at = float(row.get("updated_at") or 0.0)
        last_success = float(row.get("last_success") or 0.0)
        last_error = (row.get("last_error") or "").strip()
        age_s = int(row.get("cache_age_s") or -1)
        item_count = int(row.get("item_count") or 0)
        if updated_at <= 0 and not last_error:
            continue
        unhealthy = False
        if age_s >= stale_threshold_s:
            unhealthy = True
        elif last_error and (last_success <= 0 or now_ts - last_success >= stale_threshold_s):
            unhealthy = True
        if not unhealthy:
            continue
        issues[f"ingest:{source_key}"] = (
            f"• ingest <code>{escape(source_key)}</code> stale: age={age_s}s, items={item_count}, "
            f"last_success={escape(_fmt_msk(last_success))}, err={escape(last_error[:120] or '-')}"
        )

    for name, chat_id, source_keys in _pipeline_watchdog_targets():
        latest_post = latest_by_chat.get(str(chat_id))
        latest_publish_ts = float((latest_post or {}).get("published_at") or 0.0)
        latest_post_link = ((latest_post or {}).get("post_url") or (latest_post or {}).get("link") or "").strip()
        latest_upstream_ts = 0.0
        for source_key in source_keys:
            row = ingest_status.get(source_key)
            if not isinstance(row, dict):
                continue
            latest_upstream_ts = max(latest_upstream_ts, float(row.get("head_pub_ts") or 0.0))
        if latest_upstream_ts <= 0:
            continue
        if latest_publish_ts > 0:
            is_silent = (now_ts - latest_publish_ts) >= silence_threshold_s
            has_newer_upstream = latest_upstream_ts > latest_publish_ts + 300
        else:
            is_silent = True
            has_newer_upstream = latest_upstream_ts > 0
        if not (is_silent and has_newer_upstream):
            continue
        age_minutes = int(max(0.0, now_ts - latest_publish_ts) // 60) if latest_publish_ts > 0 else -1
        issues[f"publish:{chat_id}"] = (
            f"• publish silence <code>{escape(name)}</code>: last_post={escape(_fmt_msk(latest_publish_ts))}, "
            f"silence_min={age_minutes if age_minutes >= 0 else 'never'}, "
            f"latest_source_item={escape(_fmt_msk(latest_upstream_ts))}, "
            f"last_link={escape(latest_post_link or '-')}"
        )

    prev = await _run_blocking(get_runtime_state_json, RUNTIME_STATE_PIPELINE_WATCHDOG_JSON, {}) or {}
    prev_issues = dict(prev.get("issues") or {}) if isinstance(prev, dict) else {}
    next_issues: dict[str, float] = {}
    due_lines: list[str] = []

    for key, line in issues.items():
        last_alert_ts = float(prev_issues.get(key) or 0.0)
        if now_ts - last_alert_ts >= cooldown_s:
            due_lines.append(line)
            next_issues[key] = now_ts
        else:
            next_issues[key] = last_alert_ts

    if due_lines:
        text = (
            "⚠️ <b>Pipeline Watchdog</b>\n"
            f"Detected at <b>{_fmt_msk(now_ts)}</b>\n\n"
            + "\n".join(due_lines)
        )
        try:
            await context.bot.send_message(
                chat_id=alert_chat_id,
                text=text,
                parse_mode="HTML",
                disable_web_page_preview=True,
            )
            logger.warning("job_pipeline_watchdog: alert sent issues=%s", ",".join(sorted(issues)))
        except Exception as e:
            logger.warning("job_pipeline_watchdog: send failed chat_id=%s err=%s", alert_chat_id, e)
            return

    await _run_blocking(
        set_runtime_state_json,
        RUNTIME_STATE_PIPELINE_WATCHDOG_JSON,
        {"issues": next_issues},
    )
