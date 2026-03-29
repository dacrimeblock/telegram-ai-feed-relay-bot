# -*- coding: utf-8 -*-
"""Channel post handler – saves digest data and triggers X autopublish."""
import logging
import time

from telegram import Update
from telegram.error import BadRequest
from telegram.ext import ContextTypes

from bot_helpers import (
    _build_channel_post_url,
    _channel_share_markup_matches,
    _extract_channel_one_liner,
    _extract_source_link_from_message,
    _merge_channel_share_markup,
    _maybe_autopost_to_x,
    _run_blocking,
    _share_lang_for_chat_id,
)
from config import (
    GITHUB_AWESOME_READY_CHAT_ID,
    GITHUB_READY_CHAT_ID,
    GITHUB_READY_CHAT_ID_RU,
    READY_CHAT_ID,
    READY_CHAT_ID_RU,
    strip_public_footer_suffix,
)
from storage import save_channel_post

logger = logging.getLogger("rss-mod-bot")


def _tracked_channel_ids() -> set[str]:
    return {
        str(chat_id).strip()
        for chat_id in (
            READY_CHAT_ID,
            READY_CHAT_ID_RU,
            GITHUB_READY_CHAT_ID,
            GITHUB_READY_CHAT_ID_RU,
            GITHUB_AWESOME_READY_CHAT_ID,
        )
        if str(chat_id or "").strip()
    }


async def _on_channel_post(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Сохранять в SQL-память всё, что появляется в publish-каналах."""
    msg = update.channel_post or update.edited_channel_post
    if not msg:
        return
    is_edited = update.edited_channel_post is not None
    chat_id = msg.chat_id if msg.chat_id else 0
    tracked_chat_ids = _tracked_channel_ids()
    if not tracked_chat_ids:
        return
    if str(chat_id) not in tracked_chat_ids:
        return
    text = (msg.text or msg.caption or "").strip()
    entities = (getattr(msg, "entities", None) if getattr(msg, "text", None) else getattr(msg, "caption_entities", None)) or []
    if not entities:
        entities = getattr(msg, "entities", None) or getattr(msg, "caption_entities", None) or []
    link = _extract_source_link_from_message(text, entities)
    if not text and not link:
        return
    one_liner = _extract_channel_one_liner(text)
    one_liner = strip_public_footer_suffix(one_liner)
    if not one_liner and link:
        one_liner = "(link)"
    chat_username = (getattr(getattr(msg, "chat", None), "username", None) or "").strip().lstrip("@")
    post_url = (getattr(msg, "link", None) or "").strip()
    if not post_url:
        post_url = _build_channel_post_url(chat_id, getattr(msg, "message_id", None), chat_username)
    published_at = msg.date.timestamp() if getattr(msg, "date", None) else time.time()
    try:
        await _run_blocking(
            save_channel_post,
            int(chat_id),
            one_liner,
            link,
            published_at,
            getattr(msg, "message_id", None),
            chat_username,
            post_url,
        )
        logger.debug("channel_post сохранён: chat_id=%s", chat_id)
    except Exception as e:
        logger.warning("channel_post не удалось сохранить: %s", e)
        return
    share_lang = _share_lang_for_chat_id(chat_id)
    markup = _merge_channel_share_markup(getattr(msg, "reply_markup", None), post_url, share_lang=share_lang)
    if markup and not _channel_share_markup_matches(getattr(msg, "reply_markup", None), post_url, share_lang=share_lang):
        try:
            await context.bot.edit_message_reply_markup(
                chat_id=chat_id,
                message_id=getattr(msg, "message_id", None),
                reply_markup=markup,
            )
        except BadRequest as e:
            if "message is not modified" not in str(e).lower():
                logger.warning(
                    "channel_post не удалось прикрепить share-кнопку: chat_id=%s msg=%s err=%s",
                    chat_id,
                    getattr(msg, "message_id", None),
                    e,
                )
        except Exception as e:
            logger.warning(
                "channel_post не удалось прикрепить share-кнопку: chat_id=%s msg=%s err=%s",
                chat_id,
                getattr(msg, "message_id", None),
                e,
            )
    if not is_edited:
        await _maybe_autopost_to_x(
            chat_id=int(chat_id),
            message_id=getattr(msg, "message_id", None),
            news_text=text or one_liner,
            source_url=link,
            post_url=post_url,
            message_ts=published_at,
            message_entities=list(entities or []),
        )
