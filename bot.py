# -*- coding: utf-8 -*-
"""AI Feed Relay Telegram Bot — thin entry point.

All logic is split into:
- bot_state.py: shared mutable state, locks, caches, constants
- bot_helpers.py: shared utility/publishing/ingestion functions
- commands/: command handlers (cmd_*)
- jobs/: scheduled jobs (job_*)
- handlers/: callback/message handlers
"""
import logging
import os
import time
from datetime import time as dt_time
from zoneinfo import ZoneInfo

from telegram import BotCommand, Update
from telegram.error import Conflict
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    ChosenInlineResultHandler,
    CommandHandler,
    ContextTypes,
    InlineQueryHandler,
    MessageHandler,
    filters,
)

from config import (
    APP_ENV,
    AUTO_PUBLISH_CACHE_ENABLED,
    AUTO_PUBLISH_CACHE_FALLBACK_COOLDOWN_SECONDS,
    AUTO_PUBLISH_CACHE_FALLBACK_ENABLED,
    BOT_TOKEN,
    DIGEST_BACKFILL_MAX_MESSAGES,
    DIGEST_WEEKLY_CHANNEL_ENABLED,
    DIGEST_WEEKLY_DM_ENABLED,
    DIGEST_WEEKLY_DM_HOUR_MSK,
    DIGEST_WEEKLY_DM_MINUTE_MSK,
    DIGEST_WEEKLY_MISFIRE_GRACE_SECONDS,
    DIGEST_WEEKLY_MODERATION_ENABLED,
    DIGEST_WEEKLY_MODERATION_HOUR_MSK,
    DIGEST_WEEKLY_MODERATION_MINUTE_MSK,
    HEARTBEAT_PATH,
    HF_PAPERS_MODERATION_HOUR_MSK,
    HF_PAPERS_MODERATION_MINUTE_MSK,
    INGEST_GITHUB_INTERVAL_MINUTES,
    INGEST_HF_INTERVAL_MINUTES,
    INGEST_RSSAPP_INTERVAL_MINUTES,
    INGEST_WEBSITES_PARSER_INTERVAL_MINUTES,
    PIPELINE_WATCHDOG_CHECK_INTERVAL_MINUTES,
    PIPELINE_WATCHDOG_ENABLED,
    PIPELINE_WATCHDOG_ALERT_CHAT_ID,
    PIPELINE_WATCHDOG_ALERT_COOLDOWN_MINUTES,
    PIPELINE_WATCHDOG_INGEST_STALE_MINUTES,
    PIPELINE_WATCHDOG_PUBLISH_SILENCE_MINUTES,
    PARSER_SOURCES_FILE,
    POLL_INTERVAL_MINUTES,
    REDDIT_CACHE_TTL_SECONDS,
    RELEASEBOT_ENABLED,
    SAFETY_BLOCK_ON_PROTECTED_CHATS,
    TELEGRAM_USER_API_HASH,
    TELEGRAM_USER_API_ID,
    X_AUTOPUBLISH_ALERT_CHECK_INTERVAL_MINUTES,
    X_AUTOPUBLISH_ALERT_ENABLED,
    X_SOURCES_FILE,
    assert_runtime_safety,
    get_parser_sources,
    get_x_sources,
    save_parser_sources,
    save_x_sources,
    validate_config,
)

import sys as _sys
import types as _types
import io  # noqa: F401 — tests use bot.io

import bot_helpers as _bh
import bot_state as _bs
import storage as _storage_mod
from rss import RssItem  # noqa: F401 — backward compat
from x_api import XApiError  # noqa: F401 — backward compat

from bot_helpers import (
    _default_parser_sources,
    _default_x_sources,
    _error_handler,
    _merge_parser_sources,
)

from commands import (
    cmd_start,
    cmd_last,
    cmd_lastx,
    cmd_lastwb,
    cmd_lastrs,
    cmd_lastgh,
    cmd_lastagh,
    cmd_lasthf,
    cmd_lastpr,
    cmd_lastred,
    cmd_lasthug,
    cmd_lasthug10,
    cmd_lasthug20,
    cmd_papers_watch,
    cmd_parsers,
    cmd_parser_add,
    cmd_parser_merge_defaults,
    cmd_parser_reset,
    cmd_parser_remove,
    cmd_sources,
    cmd_sources_list,
    cmd_x,
    cmd_x_add,
    cmd_x_remove,
    cmd_reddit,
    cmd_reddit_add,
    cmd_reddit_remove,
    cmd_github,
    cmd_github_add,
    cmd_github_remove,
    cmd_awesome_github,
    cmd_awesome_github_add,
    cmd_awesome_github_remove,
    cmd_hf,
    cmd_hf_add,
    cmd_hf_remove,
    cmd_backfill,
    cmd_backfill_stop,
    cmd_ru_article,
    cmd_mod_url,
    cmd_quality_status,
    cmd_events,
    cmd_fetch_report,
    cmd_parser_dropped_send,
    cmd_pending_cleanup,
    cmd_x_ab_report,
    cmd_emoji_retag,
    cmd_share_stats,
    cmd_digest_status,
    cmd_digest_preview,
    cmd_digest_publish,
    cmd_digest_backfill,
)

from jobs import (
    job_ingest_rssapp,
    job_ingest_github,
    job_ingest_hf,
    job_ingest_reddit,
    job_parser_refresh,
    job_channel_history_sync,
    job_rss_poll,
    job_moderation_poll,
    job_digest_weekly,
    job_digest_weekly_moderation,
    job_digest_weekly_dm_admins,
    job_hf_papers_moderation,
    job_pipeline_watchdog,
    job_quality_report_daily,
    job_x_autopost_watchdog,
)

from handlers import (
    callback_handler,
    on_channel_post,
    on_inline_share_chosen,
    on_inline_share_query,
    handle_private_manual_url,
)
_handle_private_manual_url = handle_private_manual_url  # noqa: F841 — backward compat alias

# ── Module proxy: lazy attribute lookup & monkeypatch propagation ─────────
_DELEGATE_MODULES = [_bh, _bs, _storage_mod]

import config as _config_mod
import rss as _rss_mod
import llm as _llm_mod

_PROPAGATE_TARGETS = list(_DELEGATE_MODULES) + [_config_mod, _rss_mod, _llm_mod]
try:
    import commands as _cmd_pkg, jobs as _jobs_pkg, handlers as _hdl_pkg, helpers as _hlp_pkg
    for _pkg in (_cmd_pkg, _jobs_pkg, _hdl_pkg, _hlp_pkg):
        for _attr in dir(_pkg):
            _m = getattr(_pkg, _attr, None)
            if isinstance(_m, _types.ModuleType):
                _PROPAGATE_TARGETS.append(_m)
except ImportError:
    pass


class _BotModuleProxy(_types.ModuleType):
    """Lazy attribute delegation + monkeypatch propagation to submodules.

    DEPRECATED: This proxy exists for backward compatibility with tests that
    do ``monkeypatch.setattr(bot, "some_attr", ...)``.  New code should import
    directly from the owning module (bot_helpers, bot_state, storage, config).
    """

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        for mod in _DELEGATE_MODULES:
            try:
                return getattr(mod, name)
            except AttributeError:
                continue
        raise AttributeError(f"module 'bot' has no attribute {name!r}")

    def __setattr__(self, name, value):
        super().__setattr__(name, value)
        for target in _PROPAGATE_TARGETS:
            if hasattr(target, name):
                try:
                    object.__setattr__(target, name, value)
                except (TypeError, AttributeError):
                    pass


_proxy = _BotModuleProxy(__name__)
_proxy.__dict__.update(_sys.modules[__name__].__dict__)
_proxy.__spec__ = getattr(_sys.modules[__name__], "__spec__", None)
_proxy.__file__ = getattr(_sys.modules[__name__], "__file__", None)
_proxy.__loader__ = getattr(_sys.modules[__name__], "__loader__", None)
_sys.modules[__name__] = _proxy
del _proxy

from log_config import setup_logging
setup_logging()
logger = logging.getLogger("rss-mod-bot")


def _bot_commands() -> list[BotCommand]:
    releasebot_cmd_desc = "Releasebot: пауза" if not RELEASEBOT_ENABLED else "Releasebot: 1 пост"
    releasebot_cmd_desc_n = "Releasebot: пауза" if not RELEASEBOT_ENABLED else "Releasebot: 5 постов"
    releasebot_cmd_desc_n10 = "Releasebot: пауза" if not RELEASEBOT_ENABLED else "Releasebot: 10 постов"
    return [
        BotCommand("start", "Меню и быстрые кнопки"),
        BotCommand("last", "Все фиды: 1 пост"),
        BotCommand("last5", "Все фиды: 5 постов"),
        BotCommand("last10", "Все фиды: 10 постов"),
        BotCommand("lastx", "Только X: 1 пост"),
        BotCommand("lastx5", "Только X: 5 постов"),
        BotCommand("lastx10", "Только X: 10 постов"),
        BotCommand("lastred", "Reddit: 1 пост"),
        BotCommand("lastwb", "AI Feed Relay Websites: 1 пост"),
        BotCommand("lastwb5", "AI Feed Relay Websites: 5 постов"),
        BotCommand("lastwb10", "AI Feed Relay Websites: 10 постов"),
        BotCommand("lastrs", releasebot_cmd_desc),
        BotCommand("lastrs5", releasebot_cmd_desc_n),
        BotCommand("lastrs10", releasebot_cmd_desc_n10),
        BotCommand("lastgh", "GitHub releases: 1 пост"),
        BotCommand("lastgh5", "GitHub releases: 5 постов"),
        BotCommand("lastgh10", "GitHub releases: 10 постов"),
        BotCommand("lastagh", "Awesome GitHub: 1 пост"),
        BotCommand("lastagh5", "Awesome GitHub: 5 постов"),
        BotCommand("lastagh10", "Awesome GitHub: 10 постов"),
        BotCommand("lasthf", "HF Hub updates: 1 пост"),
        BotCommand("lasthf5", "HF Hub updates: 5 постов"),
        BotCommand("lasthf10", "HF Hub updates: 10 постов"),
        BotCommand("lastpr", "Website parser: 1 пост"),
        BotCommand("lastpr5", "Website parser: 5 постов"),
        BotCommand("lastpr20", "Website parser: 20 постов"),
        BotCommand("lasthug", "HF Papers: последние 5"),
        BotCommand("lasthug10", "HF Papers: последние 10"),
        BotCommand("lasthug20", "HF Papers: последние 20"),
        BotCommand("papers_watch", "HF Papers: weekly highlights"),
        BotCommand("sources", "Источники: сводка"),
        BotCommand("sources_list", "Все источники по категориям"),
        BotCommand("x", "Список аккаунтов X"),
        BotCommand("x_add", "Добавить аккаунт X"),
        BotCommand("x_remove", "Удалить аккаунт X"),
        BotCommand("parsers", "Список parser-источников"),
        BotCommand("parser_add", "Добавить parser-источник"),
        BotCommand("parser_remove", "Удалить parser-источник"),
        BotCommand("parser_reset", "Сбросить parser-источники"),
        BotCommand("parser_merge_defaults", "Добавить дефолтные parser-источники"),
        BotCommand("reddit", "Список Reddit-подписок"),
        BotCommand("reddit_add", "Добавить Reddit-подписку"),
        BotCommand("reddit_remove", "Удалить Reddit-подписку"),
        BotCommand("github", "Список GitHub-репозиториев"),
        BotCommand("github_add", "Добавить GitHub-репозиторий"),
        BotCommand("github_remove", "Удалить GitHub-репозиторий"),
        BotCommand("awesome_github", "Список Awesome GitHub"),
        BotCommand("awesome_github_add", "Добавить Awesome GitHub"),
        BotCommand("awesome_github_remove", "Удалить Awesome GitHub"),
        BotCommand("hf", "Список HF-организаций"),
        BotCommand("hf_add", "Добавить HF-организацию"),
        BotCommand("hf_remove", "Удалить HF-организацию"),
        BotCommand("backfill", "Бэкфилл без дублей"),
        BotCommand("backfill_stop", "Остановить backfill"),
        BotCommand("ru_article", "RU Telegraph по ссылке"),
        BotCommand("mod_url", "Ссылка -> модерация"),
        BotCommand("emoji_retag", "Ретег logo-эмодзи (dry-run/apply)"),
        BotCommand("x_ab_report", "X A/B отчёт CTR/ER"),
        BotCommand("quality_status", "Статусы quality gate"),
        BotCommand("share_stats", "Статистика inline-шеров"),
        BotCommand("events", "Audit: события (пост ушёл/не ушёл)"),
        BotCommand("fetch_report", "Инциденты загрузки (rate limit, 429)"),
        BotCommand("parser_dropped_send", "Пропущенные parser-посты → модерация"),
        BotCommand("pending_cleanup", "Очистить старые pending"),
        BotCommand("digest_status", "Статус данных дайджеста"),
        BotCommand("digest_preview", "Превью дайджеста"),
        BotCommand("digest_publish", "Публикация дайджеста"),
        BotCommand("digest_backfill", "Подтянуть историю каналов"),
    ]


async def _post_init(application: Application) -> None:
    try:
        await application.bot.set_my_commands(_bot_commands())
    except Exception as e:
        logger.warning("set_my_commands failed: %s", e)


async def _post_shutdown(application: Application) -> None:
    from page_fetcher import close_session as _close_pf_session
    try:
        await _close_pf_session()
    except Exception as e:
        logger.debug("page_fetcher session close: %s", e)
    try:
        conn = _storage_mod._conn
        if conn is not None:
            conn.close()
            _storage_mod._conn = None
            logger.info("SQLite connection closed")
    except Exception as e:
        logger.debug("SQLite close: %s", e)


def main() -> None:
    if not BOT_TOKEN:
        raise SystemExit("Задай BOT_TOKEN в окружении или .env")
    config_warnings = validate_config()
    for w in config_warnings:
        logger.warning("config: %s", w)
    assert_runtime_safety()
    logger.info(
        "Runtime: APP_ENV=%s safety_block_on_protected_chats=%s",
        APP_ENV,
        SAFETY_BLOCK_ON_PROTECTED_CHATS,
    )
    if not PARSER_SOURCES_FILE.exists():
        save_parser_sources(_default_parser_sources())
        logger.info("Создан файл источников Website parser: %s", PARSER_SOURCES_FILE)
    else:
        current = get_parser_sources()
        default = _default_parser_sources()
        current, added = _merge_parser_sources(current, default)
        if added:
            save_parser_sources(current)
            logger.info("Website parser: при старте добавлено недостающих источников: %s", added)
    if not X_SOURCES_FILE.exists():
        save_x_sources(_default_x_sources())
        logger.info("Создан файл аккаунтов X: %s", X_SOURCES_FILE)

    app = Application.builder().token(BOT_TOKEN).post_init(_post_init).post_shutdown(_post_shutdown).build()
    app.add_error_handler(_error_handler)

    if AUTO_PUBLISH_CACHE_ENABLED:
        reddit_ingest_interval_seconds = max(
            POLL_INTERVAL_MINUTES * 60,
            int(REDDIT_CACHE_TTL_SECONDS or 0),
            180,
        )
        app.job_queue.run_repeating(
            job_ingest_rssapp,
            interval=INGEST_RSSAPP_INTERVAL_MINUTES * 60,
            first=2,
            job_kwargs={"max_instances": 1},
        )
        app.job_queue.run_repeating(
            job_ingest_github,
            interval=INGEST_GITHUB_INTERVAL_MINUTES * 60,
            first=4,
            job_kwargs={"max_instances": 1},
        )
        app.job_queue.run_repeating(
            job_ingest_hf,
            interval=INGEST_HF_INTERVAL_MINUTES * 60,
            first=6,
            job_kwargs={"max_instances": 1},
        )
        app.job_queue.run_repeating(
            job_ingest_reddit,
            interval=reddit_ingest_interval_seconds,
            first=5,
            job_kwargs={"max_instances": 1},
        )
        app.job_queue.run_repeating(
            job_parser_refresh,
            interval=INGEST_WEBSITES_PARSER_INTERVAL_MINUTES * 60,
            first=8,
            job_kwargs={"max_instances": 1},
        )
    if TELEGRAM_USER_API_ID > 0 and (TELEGRAM_USER_API_HASH or "").strip():
        channel_history_interval_seconds = max(20 * 60, POLL_INTERVAL_MINUTES * 10 * 60)
        startup_history_messages = max(200, int(DIGEST_BACKFILL_MAX_MESSAGES))
        repeat_history_messages = max(100, min(int(DIGEST_BACKFILL_MAX_MESSAGES), 400))
        app.job_queue.run_once(
            job_channel_history_sync,
            when=4,
            data={"max_messages": startup_history_messages},
        )
        app.job_queue.run_repeating(
            job_channel_history_sync,
            interval=channel_history_interval_seconds,
            first=channel_history_interval_seconds,
            data={"max_messages": repeat_history_messages},
            job_kwargs={"max_instances": 1},
        )
    app.job_queue.run_repeating(
        job_rss_poll,
        interval=POLL_INTERVAL_MINUTES * 60,
        first=(12 if AUTO_PUBLISH_CACHE_ENABLED else 5),
        job_kwargs={"max_instances": 1},
    )
    app.job_queue.run_repeating(
        job_moderation_poll,
        interval=POLL_INTERVAL_MINUTES * 60,
        first=10,
    )
    if X_AUTOPUBLISH_ALERT_ENABLED:
        app.job_queue.run_repeating(
            job_x_autopost_watchdog,
            interval=X_AUTOPUBLISH_ALERT_CHECK_INTERVAL_MINUTES * 60,
            first=30,
        )
    if PIPELINE_WATCHDOG_ENABLED:
        app.job_queue.run_repeating(
            job_pipeline_watchdog,
            interval=PIPELINE_WATCHDOG_CHECK_INTERVAL_MINUTES * 60,
            first=35,
            job_kwargs={"max_instances": 1},
        )
    if DIGEST_WEEKLY_CHANNEL_ENABLED:
        app.job_queue.run_daily(
            job_digest_weekly,
            time=dt_time(7, 0, 0, tzinfo=ZoneInfo("Europe/Moscow")),
            job_kwargs={"misfire_grace_time": DIGEST_WEEKLY_MISFIRE_GRACE_SECONDS},
        )
        app.job_queue.run_once(job_digest_weekly, when=45)
    if DIGEST_WEEKLY_MODERATION_ENABLED:
        app.job_queue.run_daily(
            job_digest_weekly_moderation,
            time=dt_time(
                DIGEST_WEEKLY_MODERATION_HOUR_MSK,
                DIGEST_WEEKLY_MODERATION_MINUTE_MSK,
                0,
                tzinfo=ZoneInfo("Europe/Moscow"),
            ),
            job_kwargs={"misfire_grace_time": DIGEST_WEEKLY_MISFIRE_GRACE_SECONDS},
        )
        app.job_queue.run_once(job_digest_weekly_moderation, when=50)
    if DIGEST_WEEKLY_DM_ENABLED:
        app.job_queue.run_daily(
            job_digest_weekly_dm_admins,
            time=dt_time(
                DIGEST_WEEKLY_DM_HOUR_MSK,
                DIGEST_WEEKLY_DM_MINUTE_MSK,
                0,
                tzinfo=ZoneInfo("Europe/Moscow"),
            ),
            job_kwargs={"misfire_grace_time": DIGEST_WEEKLY_MISFIRE_GRACE_SECONDS},
        )
        app.job_queue.run_once(job_digest_weekly_dm_admins, when=55)
    app.job_queue.run_daily(
        job_quality_report_daily,
        time=dt_time(8, 0, 0),
    )
    app.job_queue.run_daily(
        job_hf_papers_moderation,
        time=dt_time(
            HF_PAPERS_MODERATION_HOUR_MSK,
            HF_PAPERS_MODERATION_MINUTE_MSK,
            0,
            tzinfo=ZoneInfo("Europe/Moscow"),
        ),
    )

    async def _job_heartbeat(context: ContextTypes.DEFAULT_TYPE) -> None:
        try:
            HEARTBEAT_PATH.parent.mkdir(parents=True, exist_ok=True)
            HEARTBEAT_PATH.write_text(str(time.time()), encoding="utf-8")
        except Exception as e:
            logger.debug("heartbeat write failed: %s", e)

    async def _job_storage_trim(context: ContextTypes.DEFAULT_TYPE) -> None:
        try:
            _storage_mod.run_periodic_trim()
        except Exception as e:
            logger.warning("storage trim failed: %s", e)

    app.job_queue.run_repeating(_job_heartbeat, interval=60, first=5)
    app.job_queue.run_repeating(_job_storage_trim, interval=300, first=30)

    app.add_handler(CallbackQueryHandler(callback_handler))
    app.add_handler(InlineQueryHandler(on_inline_share_query))
    app.add_handler(ChosenInlineResultHandler(on_inline_share_chosen))
    app.add_handler(MessageHandler(filters.UpdateType.CHANNEL_POST, on_channel_post))
    app.add_handler(MessageHandler(filters.UpdateType.EDITED_CHANNEL_POST, on_channel_post))

    _COMMAND_REGISTRY: list[tuple[str | list[str], object]] = [
        ("start", cmd_start),
        (["last", "last5", "last10"], cmd_last),
        (["lastx", "lastx5", "lastx10"], cmd_lastx),
        ([f"lastred{i}" if i > 1 else "lastred" for i in range(1, 21)], cmd_lastred),
        (["lastwb", "lastwb5", "lastwb10"], cmd_lastwb),
        ([f"lastrs{i}" if i > 1 else "lastrs" for i in range(1, 21)], cmd_lastrs),
        ([f"lastgh{i}" if i > 1 else "lastgh" for i in range(1, 21)], cmd_lastgh),
        ([f"lastagh{i}" if i > 1 else "lastagh" for i in range(1, 21)], cmd_lastagh),
        ([f"lasthf{i}" if i > 1 else "lasthf" for i in range(1, 21)], cmd_lasthf),
        ([f"lastpr{i}" if i > 1 else "lastpr" for i in range(1, 21)], cmd_lastpr),
        ("lasthug", cmd_lasthug),
        ("lasthug10", cmd_lasthug10),
        ("lasthug20", cmd_lasthug20),
        ("papers_watch", cmd_papers_watch),
        ("parsers", cmd_parsers),
        ("parser_add", cmd_parser_add),
        ("parser_merge_defaults", cmd_parser_merge_defaults),
        ("parser_reset", cmd_parser_reset),
        ("parser_remove", cmd_parser_remove),
        ("sources", cmd_sources),
        ("sources_list", cmd_sources_list),
        ("x", cmd_x),
        ("x_add", cmd_x_add),
        ("x_remove", cmd_x_remove),
        ("reddit", cmd_reddit),
        ("reddit_add", cmd_reddit_add),
        ("reddit_remove", cmd_reddit_remove),
        ("github", cmd_github),
        ("github_add", cmd_github_add),
        ("github_remove", cmd_github_remove),
        ("awesome_github", cmd_awesome_github),
        ("awesome_github_add", cmd_awesome_github_add),
        ("awesome_github_remove", cmd_awesome_github_remove),
        ("hf", cmd_hf),
        ("hf_add", cmd_hf_add),
        ("hf_remove", cmd_hf_remove),
        ("backfill", cmd_backfill),
        ("backfill_stop", cmd_backfill_stop),
        ("ru_article", cmd_ru_article),
        ("mod_url", cmd_mod_url),
        ("x_ab_report", cmd_x_ab_report),
        ("quality_status", cmd_quality_status),
        ("share_stats", cmd_share_stats),
        ("events", cmd_events),
        ("fetch_report", cmd_fetch_report),
        ("parser_dropped_send", cmd_parser_dropped_send),
        ("pending_cleanup", cmd_pending_cleanup),
        ("digest_status", cmd_digest_status),
        ("digest_preview", cmd_digest_preview),
        ("digest_publish", cmd_digest_publish),
        ("digest_backfill", cmd_digest_backfill),
        ("emoji_retag", cmd_emoji_retag),
    ]
    for names, handler in _COMMAND_REGISTRY:
        if isinstance(names, str):
            names = [names]
        for name in names:
            app.add_handler(CommandHandler(name, handler))

    app.add_handler(
        MessageHandler(
            filters.ChatType.PRIVATE & filters.TEXT & ~filters.COMMAND,
            handle_private_manual_url,
        )
    )
    logger.info(
        "Бот запущен. RSS каждые %s мин. Команды: /last, /lastx, /lastred, /lastwb, /lastrs, /lastgh, /lastagh, /lasthf, /lastpr, /lasthug, /papers_watch, /parsers, /reddit, /github, /awesome_github, /hf, /backfill, /backfill_stop, /ru_article, /mod_url, /quality_status, /share_stats",
        POLL_INTERVAL_MINUTES,
    )
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
