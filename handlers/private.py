# -*- coding: utf-8 -*-
"""Private message handler – manual URL submission to moderation."""
import logging

from telegram import Update
from telegram.ext import ContextTypes

from bot_state import _is_admin
from bot_helpers import _esc, _extract_first_http_url, _queue_manual_url_candidate
from config import MOD_CHAT_ID

logger = logging.getLogger("rss-mod-bot")


async def _handle_private_manual_url(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return
    if not _is_admin(update.effective_user.id if update.effective_user else None):
        return
    chat = update.effective_chat
    if not chat or str(getattr(chat, "type", "")).lower() != "private":
        return
    text = (update.message.text or "").strip()
    if not text or text.startswith("/"):
        return
    source_url = _extract_first_http_url(text)
    if not source_url:
        return
    if not (MOD_CHAT_ID or "").strip():
        await update.message.reply_text("MOD_CHAT_ID не задан.")
        return

    await update.message.reply_text("⏳ Отправляю ссылку в модерацию...")
    try:
        result = await _queue_manual_url_candidate(context, source_url)
        await update.message.reply_text(
            f"✅ В модерации: <code>{_esc(result.get('callback_key') or '-')}</code>",
            parse_mode="HTML",
            disable_web_page_preview=True,
        )
    except Exception as e:
        logger.warning("private manual url handler failed for %s: %s", source_url[:180], e)
        await update.message.reply_text("Ошибка отправки ссылки в модерацию. Попробуй позже.")
