# -*- coding: utf-8 -*-
from telegram import ReplyKeyboardRemove, Update
from telegram.ext import ContextTypes

from config import (
    RELEASEBOT_ENABLED,
    RSS_URL_X,
    WEBSITES_RSS_ENABLED,
    X_RSSAPP_ENABLED,
    get_x_sources,
)


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message:
        paused = []
        if not RELEASEBOT_ENABLED:
            paused.append("ReleaseBot (/lastrs*)")
        if not X_RSSAPP_ENABLED and not get_x_sources():
            paused.append("X (нет аккаунтов)")
        elif X_RSSAPP_ENABLED and not RSS_URL_X:
            paused.append("X (RSS не задан)")
        if not WEBSITES_RSS_ENABLED:
            paused.append("Websites RSS (/lastwb*)")
        paused_line = ", ".join(paused) if paused else "—"
        await update.message.reply_text(
            "🦞 <b>AI Feed Relay</b>\n\n"
            "🛠 <b>Операции</b>\n"
            "/backfill · /backfill_stop · /quality_status · /share_stats · /events · /fetch_report · /parser_dropped_send · /pending_cleanup · /emoji_retag · /ru_article · /mod_url · /x_ab_report\n"
            "Либо просто пришли ссылку в личку боту — отправлю в модерацию сразу.\n\n"
            "📋 <b>Дайджест</b>\n"
            "/digest_preview · /digest_publish · /digest_status · /digest_backfill\n\n"
            "📰 <b>Ленты</b>\n"
            "/last · /last5 · /last10\n"
            "/lastgh · /lastgh5 · /lastgh10 (GitHub)\n"
            "/lastagh · /lastagh5 · /lastagh10 (Awesome GitHub)\n"
            "/lasthf · /lasthf5 · /lasthf10 (HF Hub)\n"
            "/lastpr · /lastpr5 · /lastpr20 (Parser)\n"
            "/lastx · /lastx5 · /lastx10 (X)\n"
            "/lastred · /lastred5 · /lastred10 (Reddit)\n\n"
            "⚙️ <b>Источники</b>\n"
            "/sources · /sources_list\n"
            "/x · /x_add · /x_remove\n"
            "/parsers · /parser_add · /parser_remove · /parser_reset · /parser_merge_defaults\n"
            "/reddit · /reddit_add · /reddit_remove\n"
            "/github · /github_add · /github_remove\n"
            "/awesome_github · /awesome_github_add · /awesome_github_remove\n"
            "/hf · /hf_add · /hf_remove\n\n"
            "🔬 <b>Papers</b>\n"
            "/lasthug · /lasthug10 · /lasthug20 · /papers_watch\n\n"
            "⏸ <b>На паузе</b>\n"
            f"{paused_line}",
            parse_mode="HTML",
            reply_markup=ReplyKeyboardRemove(),
        )
