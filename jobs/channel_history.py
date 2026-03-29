# -*- coding: utf-8 -*-
"""Telethon channel history sync into SQL-backed published_posts memory."""

import logging
import time

from telegram.ext import ContextTypes

from config import (
    DIGEST_BACKFILL_CHANNEL_EN,
    DIGEST_BACKFILL_CHANNEL_RU,
    DIGEST_BACKFILL_MAX_MESSAGES,
    GITHUB_AWESOME_READY_CHAT_ID,
    GITHUB_READY_CHAT_ID,
    GITHUB_READY_CHAT_ID_RU,
    PUBLISHED_POSTS_MAX_AGE_DAYS,
    READY_CHAT_ID,
    READY_CHAT_ID_RU,
)

logger = logging.getLogger("rss-mod-bot")


def _channel_history_targets() -> list[tuple[int, str]]:
    seen: set[int] = set()
    out: list[tuple[int, str]] = []
    raw_targets = [
        (READY_CHAT_ID, (DIGEST_BACKFILL_CHANNEL_EN or "").strip().lstrip("@")),
        (READY_CHAT_ID_RU, (DIGEST_BACKFILL_CHANNEL_RU or "").strip().lstrip("@")),
        (GITHUB_READY_CHAT_ID, ""),
        (GITHUB_READY_CHAT_ID_RU, ""),
        (GITHUB_AWESOME_READY_CHAT_ID, ""),
    ]
    for raw_chat_id, username in raw_targets:
        try:
            chat_id = int(raw_chat_id or 0)
        except Exception:
            chat_id = 0
        if chat_id == 0 or chat_id in seen:
            continue
        seen.add(chat_id)
        out.append((chat_id, username))
    return out


async def job_channel_history_sync(context: ContextTypes.DEFAULT_TYPE) -> None:
    from bot_helpers import _fetch_digest_channel_posts_via_telethon, _run_blocking
    from storage import (
        get_channel_sync_cursor,
        save_channel_post,
        set_channel_sync_cursor,
    )

    job_data = dict(getattr(getattr(context, "job", None), "data", None) or {})
    days = max(1, int(job_data.get("days") or PUBLISHED_POSTS_MAX_AGE_DAYS))
    max_messages = max(50, int(job_data.get("max_messages") or DIGEST_BACKFILL_MAX_MESSAGES))
    targets = _channel_history_targets()
    if not targets:
        return

    imported_total = 0
    synced_targets = 0
    for chat_id, chat_username in targets:
        last_message_id = await _run_blocking(get_channel_sync_cursor, chat_id)
        posts = await _fetch_digest_channel_posts_via_telethon(
            days=days,
            chat_id=chat_id,
            chat_username=chat_username,
            max_messages=max_messages,
        )
        if not posts:
            continue

        newest_message_id = last_message_id
        imported_chat = 0
        for post in reversed(posts):
            try:
                message_id = int(post.get("message_id") or 0)
            except Exception:
                message_id = 0
            if last_message_id > 0 and message_id > 0 and message_id <= last_message_id:
                break
            await _run_blocking(
                save_channel_post,
                int(post.get("chat_id") or chat_id),
                (post.get("one_liner") or "").strip(),
                (post.get("link") or "").strip(),
                float(post.get("published_at") or time.time()),
                message_id if message_id > 0 else None,
                (post.get("chat_username") or chat_username or "").strip(),
                (post.get("post_url") or "").strip(),
            )
            if message_id > newest_message_id:
                newest_message_id = message_id
            imported_chat += 1

        if newest_message_id > last_message_id:
            await _run_blocking(
                set_channel_sync_cursor,
                chat_id,
                newest_message_id,
                time.time(),
            )
        imported_total += imported_chat
        synced_targets += 1

    if imported_total:
        logger.info(
            "channel_history_sync: targets=%s imported=%s days=%s max_messages=%s",
            synced_targets,
            imported_total,
            days,
            max_messages,
        )
