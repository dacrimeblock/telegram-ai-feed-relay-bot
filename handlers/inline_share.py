# -*- coding: utf-8 -*-
"""Inline share flow for branded post sharing."""
import hashlib
import logging
import time

from telegram import (
    InlineQueryResultArticle,
    InputTextMessageContent,
    LinkPreviewOptions,
    Update,
)
from telegram.ext import ContextTypes

from bot_helpers import (
    _build_inline_share_message_text,
    _parse_inline_share_query,
    _run_blocking,
)
from storage import record_inline_share_event

logger = logging.getLogger("rss-mod-bot")


async def _on_inline_share_query(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    inline_query = update.inline_query
    if inline_query is None:
        return
    payload = _parse_inline_share_query(inline_query.query or "")
    if payload is None:
        await inline_query.answer([], cache_time=0, is_personal=True)
        return

    post_url = payload["post_url"]
    share_lang = payload["share_lang"]
    message_text = _build_inline_share_message_text(post_url, share_lang=share_lang)
    result_title = "Поделиться постом" if share_lang == "ru" else "Share this post"
    result_desc = message_text
    result = InlineQueryResultArticle(
        id=hashlib.sha1(f"{share_lang}:{post_url}".encode("utf-8")).hexdigest()[:32],
        title=result_title,
        description=result_desc,
        input_message_content=InputTextMessageContent(
            message_text=message_text,
            link_preview_options=LinkPreviewOptions(
                url=post_url,
                prefer_small_media=True,
                show_above_text=False,
            ),
        ),
    )
    await inline_query.answer([result], cache_time=0, is_personal=True)


async def _on_inline_share_chosen(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chosen = update.chosen_inline_result
    if chosen is None:
        return
    payload = _parse_inline_share_query(chosen.query or "")
    if payload is None:
        return
    user = chosen.from_user
    try:
        await _run_blocking(
            record_inline_share_event,
            ts=time.time(),
            result_id=(chosen.result_id or "").strip(),
            query=(chosen.query or "").strip(),
            from_user_id=int(getattr(user, "id", 0) or 0),
            from_username=(getattr(user, "username", None) or "").strip(),
            share_lang=payload["share_lang"],
            post_url=payload["post_url"],
            channel_username=payload["chat_username"],
            message_id=payload["message_id"],
        )
    except Exception as e:
        logger.warning("inline share tracking failed: %s", e)
