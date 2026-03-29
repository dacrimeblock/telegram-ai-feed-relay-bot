# -*- coding: utf-8 -*-
import asyncio
import logging
import time

from telegram import Update
from telegram.ext import ContextTypes

from config import (
    BACKFILL_MAX_DAYS,
    BACKFILL_MAX_ITEMS_AUTO,
    BACKFILL_MAX_ITEMS_MODERATION,
)
from bot_state import (
    BACKFILL_STARTED_AT_TS,
    BACKFILL_STARTED_DAYS,
    BACKFILL_STOP_EVENT,
    BACKFILL_TASK,
    _is_admin,
)
from bot_helpers import (
    _is_backfill_running,
    _parse_backfill_days,
    _parse_backfill_mode,
    _run_backfill_job,
    _run_blocking,
)

logger = logging.getLogger("rss-mod-bot")


async def cmd_backfill(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Backfill за N дней без дублей: автофиды -> каналы, остальные -> модерация.

    Доп. режим: `/backfill [days] mod` — всё, кроме changelog (github/hf c override), в модерацию.
    """
    global BACKFILL_TASK, BACKFILL_STARTED_AT_TS, BACKFILL_STARTED_DAYS
    if not update.message:
        return
    if not _is_admin(update.effective_user.id if update.effective_user else None):
        await update.message.reply_text("Доступ только для администраторов.")
        return

    if _is_backfill_running():
        elapsed = 0
        if BACKFILL_STARTED_AT_TS > 0:
            elapsed = int(max(0, time.time() - BACKFILL_STARTED_AT_TS))
        await update.message.reply_text(
            f"⏳ Backfill уже выполняется ({BACKFILL_STARTED_DAYS}d, {elapsed}s). Для остановки: /backfill_stop"
        )
        return

    args = list(context.args or [])
    days = _parse_backfill_days(args, default=min(3, BACKFILL_MAX_DAYS))
    mode = _parse_backfill_mode(args)
    chat_id = update.effective_chat.id if update.effective_chat else None
    if chat_id is None:
        await update.message.reply_text("Не удалось определить чат для отчёта backfill.")
        return

    BACKFILL_STOP_EVENT.clear()
    BACKFILL_STARTED_AT_TS = time.time()
    BACKFILL_STARTED_DAYS = days
    BACKFILL_TASK = asyncio.create_task(
        _run_backfill_job(context, origin_chat_id=int(chat_id), days=days, mode=mode)
    )
    mode_text = (
        "Режим: main->moderation, changelog->direct."
        if mode == "main_to_moderation"
        else "Режим: standard."
    )
    await update.message.reply_text(
        (
            f"⏳ Запустил backfill за {days} дн. в фоне.\n"
            f"Лимиты: auto={BACKFILL_MAX_ITEMS_AUTO}, moderation={BACKFILL_MAX_ITEMS_MODERATION}.\n"
            f"{mode_text}\n"
            "Остановить: /backfill_stop"
        )
    )


async def cmd_backfill_stop(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Остановить текущий backfill без рестарта бота."""
    if not update.message:
        return
    if not _is_admin(update.effective_user.id if update.effective_user else None):
        await update.message.reply_text("Доступ только для администраторов.")
        return
    if not _is_backfill_running():
        await update.message.reply_text("Активного backfill сейчас нет.")
        return

    elapsed = 0
    if BACKFILL_STARTED_AT_TS > 0:
        elapsed = int(max(0, time.time() - BACKFILL_STARTED_AT_TS))
    BACKFILL_STOP_EVENT.set()
    await update.message.reply_text(
        f"⏹ Запрос на остановку backfill принят ({BACKFILL_STARTED_DAYS}d, {elapsed}s)."
    )
