# -*- coding: utf-8 -*-
"""X autopost watchdog job."""

import logging
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from telegram.ext import ContextTypes

from config import (
    ADMIN_IDS,
    X_AUTOPUBLISH_ALERT_ENABLED,
    X_AUTOPUBLISH_ALERT_LOOKBACK_DAYS,
    X_AUTOPUBLISH_ALERT_WINDOW_MINUTES,
    X_AUTOPUBLISH_ENABLED,
    X_AUTOPUBLISH_SOURCE_CHAT_ID,
)
from bot_state import RUNTIME_STATE_X_WATCHDOG_LAST_ALERT_MID
from storage import (
    get_published_posts_since,
    get_runtime_state,
    get_x_post_events_since,
    set_runtime_state,
)

logger = logging.getLogger("rss-mod-bot")


async def job_x_autopost_watchdog(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Alert admins when source channel has newer posts than X for too long."""
    from bot_helpers import _run_blocking
    if not X_AUTOPUBLISH_ALERT_ENABLED:
        return
    if not X_AUTOPUBLISH_ENABLED:
        return
    if not X_AUTOPUBLISH_SOURCE_CHAT_ID:
        return
    if not ADMIN_IDS:
        logger.info("job_x_autopost_watchdog: ADMIN_IDS пуст, пропуск")
        return

    now_ts = time.time()
    cutoff_ts = now_ts - max(1, int(X_AUTOPUBLISH_ALERT_LOOKBACK_DAYS)) * 86400
    window_seconds = max(5, int(X_AUTOPUBLISH_ALERT_WINDOW_MINUTES)) * 60

    posts = await _run_blocking(get_published_posts_since, cutoff_ts)
    source_posts = []
    for post in posts:
        if str(post.get("chat_id")) != str(X_AUTOPUBLISH_SOURCE_CHAT_ID):
            continue
        mid = int(post.get("message_id") or 0)
        if mid <= 0:
            continue
        source_posts.append(post)
    if not source_posts:
        return
    latest_source = max(source_posts, key=lambda p: float(p.get("published_at") or 0.0))
    latest_source_mid = int(latest_source.get("message_id") or 0)
    latest_source_ts = float(latest_source.get("published_at") or 0.0)
    if latest_source_mid <= 0 or latest_source_ts <= 0:
        return
    # Grace window: allow some time after source post before alerting.
    if (now_ts - latest_source_ts) < window_seconds:
        return

    events = await _run_blocking(get_x_post_events_since, cutoff_ts)
    source_events = []
    for ev in events:
        if int(ev.get("chat_id") or 0) != int(X_AUTOPUBLISH_SOURCE_CHAT_ID):
            continue
        mid = int(ev.get("message_id") or 0)
        if mid <= 0:
            continue
        source_events.append(ev)

    latest_x_mid = 0
    latest_x_ts = 0.0
    latest_x_tweet_id = ""
    if source_events:
        latest_x = max(source_events, key=lambda e: int(e.get("message_id") or 0))
        latest_x_mid = int(latest_x.get("message_id") or 0)
        latest_x_ts = float(latest_x.get("ts") or 0.0)
        latest_x_tweet_id = str(latest_x.get("tweet_id") or "").strip()

    # Healthy: X is already caught up by message_id.
    if latest_source_mid <= latest_x_mid:
        return

    last_alert_mid = int(await _run_blocking(get_runtime_state, RUNTIME_STATE_X_WATCHDOG_LAST_ALERT_MID, 0.0))
    if latest_source_mid <= last_alert_mid:
        return

    source_time_msk = datetime.fromtimestamp(latest_source_ts, tz=ZoneInfo("Europe/Moscow")).strftime(
        "%Y-%m-%d %H:%M:%S MSK"
    )
    last_x_time_msk = "-"
    if latest_x_ts > 0:
        last_x_time_msk = datetime.fromtimestamp(latest_x_ts, tz=ZoneInfo("Europe/Moscow")).strftime(
            "%Y-%m-%d %H:%M:%S MSK"
        )
    source_link = (latest_source.get("post_url") or latest_source.get("link") or "").strip() or "-"
    last_x_url = f"https://x.com/i/web/status/{latest_x_tweet_id}" if latest_x_tweet_id else "-"

    alert_text = (
        "⚠️ <b>X Autopost Alert</b>\n"
        f"Нет новой публикации в X более <b>{X_AUTOPUBLISH_ALERT_WINDOW_MINUTES} мин</b> после source-поста.\n\n"
        f"Source message_id: <b>{latest_source_mid}</b>\n"
        f"Source time: <b>{source_time_msk}</b>\n"
        f"Source link: {source_link}\n\n"
        f"Last X message_id: <b>{latest_x_mid or 0}</b>\n"
        f"Last X time: <b>{last_x_time_msk}</b>\n"
        f"Last X tweet: {last_x_url}"
    )

    sent = 0
    for admin_id in ADMIN_IDS:
        try:
            await context.bot.send_message(
                chat_id=admin_id,
                text=alert_text,
                parse_mode="HTML",
                disable_web_page_preview=True,
            )
            sent += 1
        except Exception as e:
            logger.warning("job_x_autopost_watchdog: send failed admin_id=%s err=%s", admin_id, e)

    if sent > 0:
        await _run_blocking(set_runtime_state, RUNTIME_STATE_X_WATCHDOG_LAST_ALERT_MID, float(latest_source_mid))
        logger.warning(
            "job_x_autopost_watchdog: alerted sent=%s source_mid=%s last_x_mid=%s",
            sent,
            latest_source_mid,
            latest_x_mid,
        )
