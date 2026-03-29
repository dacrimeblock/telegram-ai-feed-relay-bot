# -*- coding: utf-8 -*-
import logging

from telegram import Update
from telegram.ext import ContextTypes

from config import (
    HF_PAPERS_CACHE_TTL_SECONDS,
    HF_PAPERS_DEFAULT_LIMIT,
    HF_PAPERS_TIMEOUT_SECONDS,
    HF_PAPERS_WEEKLY_MAX_ITEMS,
    MOD_CHAT_ID,
    RELEASEBOT_ENABLED,
    RSS_URL,
    RSS_URL_X,
    WEBSITES_RSS_ENABLED,
    X_RSSAPP_ENABLED,
    get_awesome_github_repos,
    get_github_repos,
    get_hf_hub_orgs,
    get_parser_sources,
    get_reddit_sources,
    get_x_sources,
)
from storage import is_seen, mark_seen_and_store
from rss import fetch_feed, get_all_parser_items
from x_parser import get_all_x_items
from reddit_parser import get_all_reddit_items
from github_releases import get_all_github_release_items
from huggingface_hub_updates import get_all_hf_hub_items
from huggingface_papers import select_papers_to_watch
from bot_state import _is_admin
from bot_helpers import (
    _build_hf_watch_texts,
    _collect_all_items,
    _payload_from_item,
    _pub_date_to_ts,
    _run_blocking,
    _send_digest_text_html,
    _send_hf_latest,
    _send_mod_message,
    _websites_rss_urls,
)

logger = logging.getLogger("rss-mod-bot")


def _parse_cmd_n(message_text: str, args: list, prefix: str, default: int = 1, max_n: int = 20) -> int:
    """Generic parser for /last* command count argument."""
    parts = (message_text or "").strip().split()
    cmd = (parts[0] if parts else "").lower().lstrip("/")
    n = default
    if args and args[0].isdigit():
        n = min(int(args[0]), max_n)
    if cmd.startswith(prefix):
        suffix = cmd[len(prefix):]
        if suffix.isdigit():
            n = min(int(suffix), max_n)
    return max(1, n)


async def _send_items_to_mod(
    context: ContextTypes.DEFAULT_TYPE,
    update: Update,
    items: list,
    label: str,
    *,
    mark_seen: bool = True,
) -> None:
    """Generic loop: mark seen + send each item to moderation chat."""
    sent = 0
    for item in items:
        payload = _payload_from_item(item, auto_publish=False)
        if mark_seen:
            await _run_blocking(mark_seen_and_store, item.dedupe_key, item.callback_key, payload)
        chat_id = update.effective_chat.id if update.effective_chat else MOD_CHAT_ID
        if not chat_id and MOD_CHAT_ID:
            chat_id = MOD_CHAT_ID
        try:
            await _send_mod_message(context, chat_id, item)
            sent += 1
        except Exception as e:
            logger.exception("Отправка по /%s: %s", label, e)
    await update.message.reply_text(f"Отправлено постов ({label}): {sent}.")


async def cmd_lasthug(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _send_hf_latest(
        update,
        context,
        limit=HF_PAPERS_DEFAULT_LIMIT,
    )


async def cmd_lasthug10(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _send_hf_latest(
        update,
        context,
        limit=10,
    )


async def cmd_lasthug20(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _send_hf_latest(
        update,
        context,
        limit=20,
    )


async def cmd_papers_watch(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return
    if not _is_admin(update.effective_user.id if update.effective_user else None):
        await update.message.reply_text("Доступ только для администраторов.")
        return
    try:
        picks = await _run_blocking(
            select_papers_to_watch,
            week_days=7,
            max_items=HF_PAPERS_WEEKLY_MAX_ITEMS,
            timeout_seconds=HF_PAPERS_TIMEOUT_SECONDS,
            cache_ttl_seconds=HF_PAPERS_CACHE_TTL_SECONDS,
        )
        text_en, text_ru = await _build_hf_watch_texts(picks)
    except Exception as e:
        logger.warning("HF papers watch failed: %s", e)
        await update.message.reply_text("Источник временно недоступен, попробуйте позже.")
        return
    chat_id = update.effective_chat.id if update.effective_chat else update.message.chat_id
    await _send_digest_text_html(context, chat_id, text_en, max_len=4090)
    await _send_digest_text_html(context, chat_id, text_ru, max_len=4090)


async def cmd_last(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return
    if not _is_admin(update.effective_user.id if update.effective_user else None):
        await update.message.reply_text("Доступ только для администраторов.")
        return
    cmd = (update.message.text or "").strip().split()[0].lower()
    if cmd == "/last10":
        n = 10
    elif cmd == "/last5":
        n = 5
    elif context.args and context.args[0].isdigit():
        n = min(int(context.args[0]), 20)
    else:
        n = 1
    all_items = await _run_blocking(
        _collect_all_items,
        include_github_changelog=False,
        enrich_hf_commit=False,
        parser_fetch_og=False,
    )
    items = sorted(all_items, key=lambda x: _pub_date_to_ts(x.pub_date), reverse=False)
    to_send = []
    for item in items:
        if len(to_send) >= n:
            break
        if not await _run_blocking(is_seen, item.dedupe_key):
            to_send.append(item)
    if not to_send:
        await update.message.reply_text("В фиде нет новых постов (все уже просмотрены).")
        return
    await _send_items_to_mod(context, update, to_send, "last")


def _parse_lastx_n(message_text: str, args: list) -> int:
    return _parse_cmd_n(message_text, args, "lastx")


async def cmd_lastx(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Посты только из AI Feed Relay X (rssapp или Nitter по x_sources)."""
    if not update.message:
        return
    if not _is_admin(update.effective_user.id if update.effective_user else None):
        await update.message.reply_text("Доступ только для администраторов.")
        return
    if X_RSSAPP_ENABLED and not RSS_URL_X:
        await update.message.reply_text("Не настроен фид X. Задай RSS_URL_X в .env или отключи X_RSSAPP_ENABLED.")
        return
    if not X_RSSAPP_ENABLED and not get_x_sources():
        await update.message.reply_text("Нет аккаунтов X. Добавь через /x_add.")
        return
    n = _parse_lastx_n(update.message.text or "", list(context.args or []))
    if X_RSSAPP_ENABLED:
        raw = await _run_blocking(fetch_feed, RSS_URL_X)
    else:
        raw = await _run_blocking(get_all_x_items)
    if not raw:
        logger.info("Фид X (RSS_URL_X) пустой или ошибка загрузки: %s", (RSS_URL_X or "")[:80])
        await update.message.reply_text("В фиде AI Feed Relay X пока ничего нет. Проверь логи и scripts/check_feeds.py.")
        return
    raw = raw[:n]
    items = sorted(raw, key=lambda x: _pub_date_to_ts(getattr(x, "pub_date", None)), reverse=False)
    await _send_items_to_mod(context, update, items, "AI Feed Relay X")


def _parse_lastwb_n(message_text: str, args: list) -> int:
    return _parse_cmd_n(message_text, args, "lastwb")


async def cmd_lastwb(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Посты только из AI Feed Relay Websites (rss.app feeds) или parser fallback."""
    if not update.message:
        return
    if not _is_admin(update.effective_user.id if update.effective_user else None):
        await update.message.reply_text("Доступ только для администраторов.")
        return
    websites_urls = _websites_rss_urls()
    if WEBSITES_RSS_ENABLED and not websites_urls:
        await update.message.reply_text(
            "Не настроены фиды AI Feed Relay Websites. Задай WEBSITES_RSS_URLS (или WEBSITES_RSS_URL) в .env."
        )
        return
    if not WEBSITES_RSS_ENABLED and not get_parser_sources():
        await update.message.reply_text("Websites RSS отключён и нет источников в parser. Добавь через /parser_add.")
        return
    n = _parse_lastwb_n(update.message.text or "", list(context.args or []))
    if WEBSITES_RSS_ENABLED:
        by_key = {}
        for feed_url in websites_urls:
            batch = await _run_blocking(fetch_feed, feed_url)
            for i in batch or []:
                ts = _pub_date_to_ts(getattr(i, "pub_date", None))
                prev = by_key.get(i.dedupe_key)
                if prev is None or ts > _pub_date_to_ts(getattr(prev, "pub_date", None)):
                    by_key[i.dedupe_key] = i
        raw = list(by_key.values())[:n]
    else:
        raw = (await _run_blocking(get_all_parser_items, fetch_og=False))[:n]
    items = sorted(raw, key=lambda x: _pub_date_to_ts(getattr(x, "pub_date", None)), reverse=False)
    if not items:
        await update.message.reply_text("В фиде AI Feed Relay Websites пока ничего нет.")
        return
    await _send_items_to_mod(context, update, items, "AI Feed Relay Websites")


def _parse_lastrs_n(message_text: str, args: list) -> int:
    return _parse_cmd_n(message_text, args, "lastrs")


async def cmd_lastrs(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Посты только из Releasebot (RSS_URL)."""
    if not update.message:
        return
    if not _is_admin(update.effective_user.id if update.effective_user else None):
        await update.message.reply_text("Доступ только для администраторов.")
        return
    if not RELEASEBOT_ENABLED:
        await update.message.reply_text("ReleaseBot на паузе.")
        return
    if not RSS_URL:
        await update.message.reply_text("ReleaseBot RSS не настроен.")
        return
    n = _parse_lastrs_n(update.message.text or "", list(context.args or []))
    raw = (await _run_blocking(fetch_feed, RSS_URL))[:n]
    items = sorted(raw, key=lambda x: _pub_date_to_ts(getattr(x, "pub_date", None)), reverse=False)
    if not items:
        await update.message.reply_text("В фиде Releasebot пока ничего нет.")
        return
    await _send_items_to_mod(context, update, items, "Releasebot")


def _parse_lastgh_n(message_text: str, args: list) -> int:
    return _parse_cmd_n(message_text, args, "lastgh")


async def cmd_lastgh(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Посты только из GitHub releases (настроенные репозитории)."""
    if not update.message:
        return
    if not _is_admin(update.effective_user.id if update.effective_user else None):
        await update.message.reply_text("Доступ только для администраторов.")
        return
    repos = await _run_blocking(get_github_repos)
    if not repos:
        await update.message.reply_text("Репозитории GitHub не настроены. Добавь: /github_add owner/repo")
        return
    n = _parse_lastgh_n(update.message.text or "", list(context.args or []))
    raw = (
        await _run_blocking(
            get_all_github_release_items,
            include_main=True,
            include_awesome=False,
        )
    )[:n]
    items = sorted(raw, key=lambda x: _pub_date_to_ts(getattr(x, "pub_date", None)), reverse=False)
    if not items:
        await update.message.reply_text("В GitHub releases пока ничего нет.")
        return
    await _send_items_to_mod(context, update, items, "GitHub releases")


def _parse_lastagh_n(message_text: str, args: list) -> int:
    return _parse_cmd_n(message_text, args, "lastagh")


async def cmd_lastagh(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Посты только из Awesome GitHub category."""
    if not update.message:
        return
    if not _is_admin(update.effective_user.id if update.effective_user else None):
        await update.message.reply_text("Доступ только для администраторов.")
        return
    repos = await _run_blocking(get_awesome_github_repos)
    if not repos:
        await update.message.reply_text(
            "Репозитории Awesome GitHub не настроены. Добавь: /awesome_github_add owner/repo"
        )
        return
    n = _parse_lastagh_n(update.message.text or "", list(context.args or []))
    raw = (
        await _run_blocking(
            get_all_github_release_items,
            include_main=False,
            include_awesome=True,
        )
    )[:n]
    items = sorted(raw, key=lambda x: _pub_date_to_ts(getattr(x, "pub_date", None)), reverse=False)
    if not items:
        await update.message.reply_text("В Awesome GitHub пока ничего нет.")
        return
    await _send_items_to_mod(context, update, items, "Awesome GitHub")


def _parse_lasthf_n(message_text: str, args: list) -> int:
    return _parse_cmd_n(message_text, args, "lasthf")


async def cmd_lasthf(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Посты только из Hugging Face Hub updates (настроенные orgs)."""
    if not update.message:
        return
    if not _is_admin(update.effective_user.id if update.effective_user else None):
        await update.message.reply_text("Доступ только для администраторов.")
        return
    orgs = await _run_blocking(get_hf_hub_orgs)
    if not orgs:
        await update.message.reply_text("HF-организации не настроены. Добавь: /hf_add Qwen")
        return
    n = _parse_lasthf_n(update.message.text or "", list(context.args or []))
    raw = (await _run_blocking(get_all_hf_hub_items))[:n]
    items = sorted(raw, key=lambda x: _pub_date_to_ts(getattr(x, "pub_date", None)), reverse=False)
    if not items:
        await update.message.reply_text("В Hugging Face updates пока ничего нет.")
        return
    await _send_items_to_mod(context, update, items, "Hugging Face updates")


def _parse_lastpr_n(message_text: str, args: list) -> int:
    return _parse_cmd_n(message_text, args, "lastpr")


async def cmd_lastpr(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Посты только из Website parser (все parser-источники: adapters + sitemap)."""
    if not update.message:
        return
    if not _is_admin(update.effective_user.id if update.effective_user else None):
        await update.message.reply_text("Доступ только для администраторов.")
        return
    n = _parse_lastpr_n(update.message.text or "", list(context.args or []))
    raw = await _run_blocking(get_all_parser_items, fetch_og=False)
    items = sorted(raw, key=lambda x: _pub_date_to_ts(getattr(x, "pub_date", None)), reverse=False)
    to_send = []
    for item in items:
        if len(to_send) >= n:
            break
        if not await _run_blocking(is_seen, item.dedupe_key):
            to_send.append(item)
    if not to_send:
        sources = await _run_blocking(get_parser_sources)
        count = len(sources)
        hint = "Проверь /parsers (источники). Добавить дефолты: /parser_merge_defaults."
        if count == 0:
            hint = "Нет источников. Добавь: /parser_merge_defaults или /parser_add https://..."
        await update.message.reply_text(f"В Website parser нет новых постов (все просмотрены или пусто).\n{hint}")
        return
    await _send_items_to_mod(context, update, to_send, "Website parser")


def _parse_lastred_n(message_text: str, args: list) -> int:
    return _parse_cmd_n(message_text, args, "lastred")


async def cmd_lastred(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Посты только из Reddit (все добавленные подписки: hot/top)."""
    if not update.message:
        return
    if not _is_admin(update.effective_user.id if update.effective_user else None):
        await update.message.reply_text("Доступ только для администраторов.")
        return
    sources = await _run_blocking(get_reddit_sources)
    if not sources:
        await update.message.reply_text("Нет источников Reddit. Добавь: /reddit_add https://www.reddit.com/r/OpenAI/hot/")
        return
    n = _parse_lastred_n(update.message.text or "", list(context.args or []))
    raw = await _run_blocking(get_all_reddit_items)
    raw = raw[:n]
    items = sorted(raw, key=lambda x: _pub_date_to_ts(getattr(x, "pub_date", None)), reverse=False)
    if not items:
        await update.message.reply_text("В Reddit пока ничего нет. Проверь /reddit — список подписок.")
        return
    await _send_items_to_mod(context, update, items, "Reddit")
