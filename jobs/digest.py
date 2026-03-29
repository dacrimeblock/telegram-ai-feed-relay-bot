# -*- coding: utf-8 -*-
"""Weekly digest job functions."""

import logging
from datetime import datetime
from zoneinfo import ZoneInfo

from telegram.ext import ContextTypes

from config import (
    ADMIN_IDS,
    DIGEST_WEEKLY_CHANNEL_ENABLED,
    DIGEST_WEEKLY_DM_ENABLED,
    DIGEST_WEEKLY_MODERATION_CHAT_ID,
    DIGEST_WEEKLY_MODERATION_ENABLED,
    READY_CHAT_ID,
    READY_CHAT_ID_RU,
)
from bot_state import RUNTIME_STATE_DIGEST_MOD_DAY
from storage import get_runtime_state, set_runtime_state
from llm import build_digest_categorized, build_digest_categorized_editorial

logger = logging.getLogger("rss-mod-bot")


def _weekly_digest_dm_targets() -> list[int]:
    seen: set[int] = set()
    targets: list[int] = []
    moderation_chat_id = 0
    if DIGEST_WEEKLY_MODERATION_ENABLED:
        try:
            moderation_chat_id = int((DIGEST_WEEKLY_MODERATION_CHAT_ID or "").strip() or 0)
        except Exception:
            moderation_chat_id = 0
    for raw_admin_id in ADMIN_IDS:
        try:
            admin_id = int(raw_admin_id or 0)
        except Exception:
            admin_id = 0
        if admin_id <= 0 or admin_id in seen:
            continue
        seen.add(admin_id)
        if moderation_chat_id and admin_id == moderation_chat_id:
            logger.info(
                "job_digest_weekly_dm_admins: skip admin_id=%s because moderation chat already receives the draft",
                admin_id,
            )
            continue
        targets.append(admin_id)
    return targets


async def job_digest_weekly(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Еженедельная автопубликация дайджеста в каналы (включается только DIGEST_WEEKLY_CHANNEL_ENABLED=1)."""
    from bot_helpers import _run_blocking, _collect_digest_posts, _send_digest_with_image
    if not DIGEST_WEEKLY_CHANNEL_ENABLED:
        return
    now_msk = datetime.now(ZoneInfo("Europe/Moscow"))
    if now_msk.weekday() != 6:
        return
    if not READY_CHAT_ID:
        logger.warning("job_digest_weekly: READY_CHAT_ID не задан")
        return
    days = 7
    posts_en, posts_ru, source_mode = await _collect_digest_posts(days)
    if not posts_en and not posts_ru:
        logger.info("job_digest_weekly: постов за 7 дн. нет, пропуск")
        return
    try:
        en_text, ru_text = await _run_blocking(build_digest_categorized_editorial, posts_en, posts_ru, days)
    except Exception as e:
        logger.exception("job_digest_weekly: editorial builder failed, fallback to legacy: %s", e)
        try:
            en_text, ru_text = await _run_blocking(build_digest_categorized, posts_en, posts_ru, days)
        except Exception as legacy_error:
            logger.exception("job_digest_weekly: legacy builder failed: %s", legacy_error)
            return
    try:
        await _send_digest_with_image(context, READY_CHAT_ID, en_text, lang="en")
        if READY_CHAT_ID_RU:
            await _send_digest_with_image(context, READY_CHAT_ID_RU, ru_text, lang="ru")
        logger.info("job_digest_weekly: дайджест за 7 дн. опубликован в каналы (source=%s)", source_mode)
    except Exception as e:
        logger.exception("job_digest_weekly: ошибка отправки: %s", e)


async def job_digest_weekly_moderation(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Еженедельно прислать EN/RU digest в модерацию (черновик перед публикацией)."""
    from bot_helpers import _run_blocking, _collect_digest_posts, _send_digest_with_image
    if not DIGEST_WEEKLY_MODERATION_ENABLED:
        return
    chat_id_raw = (DIGEST_WEEKLY_MODERATION_CHAT_ID or "").strip()
    if not chat_id_raw:
        logger.info("job_digest_weekly_moderation: chat id пуст, пропуск")
        return
    now_msk = datetime.now(ZoneInfo("Europe/Moscow"))
    if now_msk.weekday() != 6:
        return
    day_id = int(now_msk.strftime("%Y%m%d"))
    last_day = int(await _run_blocking(get_runtime_state, RUNTIME_STATE_DIGEST_MOD_DAY, 0.0))
    if last_day == day_id:
        return
    days = 7
    posts_en, posts_ru, source_mode = await _collect_digest_posts(days)
    if not posts_en and not posts_ru:
        logger.info("job_digest_weekly_moderation: постов за 7 дн. нет, пропуск")
        return
    try:
        en_text, ru_text = await _run_blocking(build_digest_categorized_editorial, posts_en, posts_ru, days)
    except Exception as e:
        logger.exception("job_digest_weekly_moderation: ошибка сборки дайджеста: %s", e)
        return
    try:
        chat_id = int(chat_id_raw)
        await context.bot.send_message(
            chat_id=chat_id,
            text="📬 <b>Weekly Digest · moderation draft</b>",
            parse_mode="HTML",
            disable_web_page_preview=True,
        )
        await context.bot.send_message(chat_id=chat_id, text="<b>EN</b>", parse_mode="HTML")
        await _send_digest_with_image(context, chat_id, en_text, lang="en")
        await context.bot.send_message(chat_id=chat_id, text="<b>RU</b>", parse_mode="HTML")
        await _send_digest_with_image(context, chat_id, ru_text, lang="ru")
        await _run_blocking(set_runtime_state, RUNTIME_STATE_DIGEST_MOD_DAY, float(day_id))
        logger.info("job_digest_weekly_moderation: sent day=%s chat=%s source=%s", day_id, chat_id_raw, source_mode)
    except Exception as e:
        logger.exception("job_digest_weekly_moderation: ошибка отправки: %s", e)


async def job_digest_weekly_dm_admins(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Еженедельно (ночью с субботы на воскресенье, МСК) прислать EN/RU дайджест в личку админам."""
    from bot_helpers import _run_blocking, _collect_digest_posts, _send_digest_with_image
    if not DIGEST_WEEKLY_DM_ENABLED:
        return
    now_msk = datetime.now(ZoneInfo("Europe/Moscow"))
    if now_msk.weekday() != 6:
        return
    if not ADMIN_IDS:
        logger.info("job_digest_weekly_dm_admins: ADMIN_IDS пуст, пропуск")
        return
    target_admin_ids = _weekly_digest_dm_targets()
    if not target_admin_ids:
        logger.info("job_digest_weekly_dm_admins: после дедупа адресатов никого не осталось, пропуск")
        return
    days = 7
    posts_en, posts_ru, source_mode = await _collect_digest_posts(days)
    if not posts_en and not posts_ru:
        logger.info("job_digest_weekly_dm_admins: постов за 7 дн. нет, пропуск")
        return
    try:
        en_text, ru_text = await _run_blocking(build_digest_categorized_editorial, posts_en, posts_ru, days)
    except Exception as e:
        logger.exception("job_digest_weekly_dm_admins: ошибка сборки дайджеста: %s", e)
        return

    sent = 0
    for admin_id in target_admin_ids:
        try:
            await context.bot.send_message(
                chat_id=admin_id,
                text="📬 <b>Weekly Digest (EN/RU)</b>",
                parse_mode="HTML",
                disable_web_page_preview=True,
            )
            await context.bot.send_message(chat_id=admin_id, text="<b>EN</b>", parse_mode="HTML")
            await _send_digest_with_image(context, admin_id, en_text, lang="en")
            await context.bot.send_message(chat_id=admin_id, text="<b>RU</b>", parse_mode="HTML")
            await _send_digest_with_image(context, admin_id, ru_text, lang="ru")
            sent += 1
        except Exception as e:
            logger.warning("job_digest_weekly_dm_admins: send failed admin_id=%s: %s", admin_id, e)
    logger.info("job_digest_weekly_dm_admins: sent=%s/%s source=%s", sent, len(target_admin_ids), source_mode)
