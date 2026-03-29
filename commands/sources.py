# -*- coding: utf-8 -*-
import logging

from telegram import Update
from telegram.ext import ContextTypes

from config import (
    MOD_CHAT_ID,
    RELEASEBOT_ENABLED,
    RSS_URL,
    RSS_URL_X,
    WEBSITE_PARSER_LABEL,
    WEBSITES_RSS_ENABLED,
    X_RSSAPP_ENABLED,
    _PARSER_SPECIAL_SOURCE_MARKERS,
    get_awesome_github_repos,
    get_github_repos,
    get_hf_hub_orgs,
    get_parser_sources,
    get_reddit_sources,
    get_x_sources,
    is_safe_url,
    normalize_x_username,
    parser_source_identity,
    save_awesome_github_repos,
    save_github_repos,
    save_hf_hub_orgs,
    save_parser_sources,
    save_reddit_sources,
    save_x_sources,
)
from github_releases import parse_github_repo
from huggingface_hub_updates import parse_hf_org
from reddit_parser import parse_reddit_url
from bot_state import _is_admin
from bot_helpers import (
    _default_parser_sources,
    _run_blocking,
    _websites_rss_urls,
)

logger = logging.getLogger("rss-mod-bot")


def _parser_source_to_line(src: dict) -> str:
    if src.get("type") == "blog_google":
        return "blog_google"
    if src.get("type") == "openai_news":
        return "openai_news"
    if src.get("type") == "qwen_news":
        return "qwen_news"
    if src.get("type") == "claude_release_notes":
        return "claude_release_notes"
    if src.get("type") == "openai_codex_changelog":
        return "openai_codex_changelog"
    if src.get("type") == "time_ai_feed":
        return "time_ai_feed"
    if src.get("type") == "wsj_ai_feed":
        return "wsj_ai_feed"
    if src.get("type") == "cnbc_ai_feed":
        return "cnbc_ai_feed"
    if src.get("type") == "techcrunch_ai_feed":
        return "techcrunch_ai_feed"
    if src.get("type") == "ai_news_feed":
        return "ai_news_feed"
    if src.get("type") == "the_decoder_feed":
        return "the_decoder_feed"
    if src.get("type") == "hf_blog_feed":
        return "hf_blog_feed"
    if src.get("type") == "midjourney_updates_feed":
        return "midjourney_updates_feed"
    if src.get("type") == "windsurf_blog_feed":
        return "windsurf_blog_feed"
    if src.get("type") == "stability_news_feed":
        return "stability_news_feed"
    if src.get("type") == "sitemap":
        u = (src.get("url") or "").strip()
        pf = src.get("path_filter")
        return f"{u}||{pf}" if pf else u
    return ""


def _merge_parser_sources(current: list[dict], extra: list[dict]) -> tuple[list[dict], int]:
    merged = list(current or [])
    seen = {
        parser_source_identity(src)
        for src in merged
        if parser_source_identity(src)
    }
    added = 0
    for src in extra or []:
        identity = parser_source_identity(src)
        if not identity or identity in seen:
            continue
        seen.add(identity)
        merged.append(src)
        added += 1
    return merged, added


async def cmd_parsers(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Список источников Website parser. Удалить: /parser_remove N. Добавить: /parser_add url или token."""
    if not update.message:
        return
    if not _is_admin(update.effective_user.id if update.effective_user else None):
        await update.message.reply_text("Доступ только для администраторов.")
        return
    sources = await _run_blocking(get_parser_sources)
    if not sources:
        await update.message.reply_text(
            "Источников нет. Добавь: /parser_add blog_google, /parser_add openai_news, /parser_add claude_release_notes, /parser_add openai_codex_changelog, /parser_add time_ai_feed, /parser_add wsj_ai_feed, /parser_add cnbc_ai_feed, /parser_add ai_news_feed или /parser_add https://example.com/sitemap.xml"
        )
        return
    lines = [f"{i+1}. {_parser_source_to_line(s)}" for i, s in enumerate(sources)]
    await update.message.reply_text(
        f"📰 <b>{WEBSITE_PARSER_LABEL}</b> — источники:\n\n" + "\n".join(lines) + "\n\n"
        "Удалить: /parser_remove 1\nДобавить: /parser_add https://...\nСбросить до дефолта: /parser_reset",
        parse_mode="HTML",
    )


async def cmd_parser_add(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Добавить источник: /parser_add <token|url>. Примеры token: blog_google/openai_news/claude_release_notes/openai_codex_changelog/time_ai_feed/wsj_ai_feed/ai_news_feed."""
    if not update.message:
        return
    if not _is_admin(update.effective_user.id if update.effective_user else None):
        await update.message.reply_text("Доступ только для администраторов.")
        return
    token = " ".join(context.args or []).strip() if context.args else ""
    if not token:
        await update.message.reply_text(
            "Укажи источник: /parser_add blog_google, /parser_add openai_news, /parser_add qwen_news, /parser_add claude_release_notes, /parser_add openai_codex_changelog, /parser_add time_ai_feed, /parser_add wsj_ai_feed, /parser_add cnbc_ai_feed, /parser_add ai_news_feed, /parser_add the_decoder_feed, /parser_add techcrunch_ai_feed или /parser_add https://..."
        )
        return
    sources = await _run_blocking(get_parser_sources)
    if token.lower() in _PARSER_SPECIAL_SOURCE_MARKERS:
        new = {"type": token.lower()}
    elif token.startswith("http://") or token.startswith("https://"):
        url_to_check = token.split("||")[0].strip() if "||" in token else token
        if not is_safe_url(url_to_check):
            await update.message.reply_text(
                "URL отклонён: указывает на внутренний/приватный адрес. Используй только публичные URL."
            )
            return
        path_filter = None
        if "||" in token:
            token, path_filter = token.split("||", 1)
            token = token.strip()
            path_filter = path_filter.strip() or None
        new = {"type": "sitemap", "url": token, "path_filter": path_filter}
    else:
        known = "/".join(sorted(_PARSER_SPECIAL_SOURCE_MARKERS.keys()))
        await update.message.reply_text(
            f"Источник должен быть token parser-а ({known}) или URL (https://...)."
        )
        return
    new_identity = parser_source_identity(new)
    if not new_identity:
        await update.message.reply_text("Не удалось распознать источник. Проверь формат /parser_add.")
        return
    if any(parser_source_identity(s) == new_identity for s in sources):
        await update.message.reply_text("Источник уже есть в списке. /parsers — проверить.")
        return
    sources.append(new)
    await _run_blocking(save_parser_sources, sources)
    await update.message.reply_text(f"Добавлено. Всего источников: {len(sources)}. /parsers — список.")


async def cmd_parser_merge_defaults(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Добавить в список источников те из дефолта, которых ещё нет."""
    if not update.message:
        return
    if not _is_admin(update.effective_user.id if update.effective_user else None):
        await update.message.reply_text("Доступ только для администраторов.")
        return
    current = await _run_blocking(get_parser_sources)
    default = _default_parser_sources()
    current, added = _merge_parser_sources(current, default)
    if added:
        await _run_blocking(save_parser_sources, current)
        await update.message.reply_text(f"Добавлено недостающих источников: {added}. Всего: {len(current)}. /parsers — список.")
    else:
        await update.message.reply_text("Все дефолтные источники уже есть. /parsers — список.")


async def cmd_parser_reset(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Обнулить список источников до дефолтного набора Website parser."""
    if not update.message:
        return
    if not _is_admin(update.effective_user.id if update.effective_user else None):
        await update.message.reply_text("Доступ только для администраторов.")
        return
    await _run_blocking(save_parser_sources, _default_parser_sources())
    await update.message.reply_text("Список источников сброшен до дефолта. /parsers — список.")


async def cmd_parser_remove(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Удалить источник по номеру: /parser_remove 1"""
    if not update.message:
        return
    if not _is_admin(update.effective_user.id if update.effective_user else None):
        await update.message.reply_text("Доступ только для администраторов.")
        return
    arg = (context.args or [])[0].strip() if context.args else ""
    if not arg:
        await update.message.reply_text("Укажи номер: /parser_remove 1 (см. /parsers)")
        return
    sources = await _run_blocking(get_parser_sources)
    if arg.isdigit():
        idx = int(arg)
        if idx < 1 or idx > len(sources):
            await update.message.reply_text(f"Номер от 1 до {len(sources)}. /parsers — список.")
            return
        sources.pop(idx - 1)
    else:
        await update.message.reply_text("Укажи номер источника (число). /parsers — список.")
        return
    await _run_blocking(save_parser_sources, sources)
    await update.message.reply_text(f"Удалено. Осталось источников: {len(sources)}. /parsers — список.")


def _github_repo_to_line(src: dict) -> str:
    repo = (src.get("repo") or "").strip()
    return repo or "(invalid repo)"


async def cmd_github(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Список GitHub репозиториев для release tracking."""
    if not update.message:
        return
    if not _is_admin(update.effective_user.id if update.effective_user else None):
        await update.message.reply_text("Доступ только для администраторов.")
        return
    repos = await _run_blocking(get_github_repos)
    if not repos:
        await update.message.reply_text(
            "Репозитории GitHub не настроены. Добавь: /github_add owner/repo"
        )
        return
    lines = [f"{i+1}. {_github_repo_to_line(row)}" for i, row in enumerate(repos)]
    await update.message.reply_text(
        "🐙 <b>GitHub Releases</b> — отслеживаемые репозитории:\n\n"
        + "\n".join(lines)
        + "\n\nУдалить: /github_remove 1\nДобавить: /github_add owner/repo",
        parse_mode="HTML",
    )


async def cmd_github_add(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Добавить репозиторий owner/repo в release tracking."""
    if not update.message:
        return
    if not _is_admin(update.effective_user.id if update.effective_user else None):
        await update.message.reply_text("Доступ только для администраторов.")
        return
    token = " ".join(context.args or []).strip() if context.args else ""
    if not token:
        await update.message.reply_text("Укажи репозиторий: /github_add owner/repo")
        return
    repo = parse_github_repo(token)
    if not repo:
        await update.message.reply_text(
            "Неверный формат. Используй owner/repo или URL вида https://github.com/owner/repo"
        )
        return
    repos = await _run_blocking(get_github_repos)
    existing = {(row.get("repo") or "").strip().lower() for row in repos if isinstance(row, dict)}
    if repo.lower() in existing:
        await update.message.reply_text("Такой репозиторий уже есть. /github — список.")
        return
    repos.append({"repo": repo})
    await _run_blocking(save_github_repos, repos)
    await update.message.reply_text(
        f"Добавлено: {repo}. Всего репозиториев: {len(repos)}. /github — список."
    )


async def cmd_github_remove(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Удалить репозиторий по номеру: /github_remove 1."""
    if not update.message:
        return
    if not _is_admin(update.effective_user.id if update.effective_user else None):
        await update.message.reply_text("Доступ только для администраторов.")
        return
    arg = (context.args or [])[0].strip() if context.args else ""
    if not arg:
        await update.message.reply_text("Укажи номер: /github_remove 1 (см. /github)")
        return
    repos = await _run_blocking(get_github_repos)
    if not arg.isdigit():
        await update.message.reply_text("Укажи номер (число). /github — список.")
        return
    idx = int(arg)
    if idx < 1 or idx > len(repos):
        await update.message.reply_text(f"Номер от 1 до {len(repos)}. /github — список.")
        return
    repos.pop(idx - 1)
    await _run_blocking(save_github_repos, repos)
    await update.message.reply_text(f"Удалено. Осталось: {len(repos)}. /github — список.")


async def cmd_awesome_github(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Список Awesome GitHub репозиториев для release tracking."""
    if not update.message:
        return
    if not _is_admin(update.effective_user.id if update.effective_user else None):
        await update.message.reply_text("Доступ только для администраторов.")
        return
    repos = await _run_blocking(get_awesome_github_repos)
    if not repos:
        await update.message.reply_text("Awesome GitHub пуст. Добавь: /awesome_github_add owner/repo")
        return
    lines = [f"{i+1}. {_github_repo_to_line(row)}" for i, row in enumerate(repos)]
    await update.message.reply_text(
        "✨ <b>Awesome GitHub</b> — отслеживаемые репозитории:\n\n"
        + "\n".join(lines)
        + "\n\nУдалить: /awesome_github_remove 1\nДобавить: /awesome_github_add owner/repo",
        parse_mode="HTML",
    )


async def cmd_awesome_github_add(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Добавить репозиторий owner/repo в Awesome GitHub tracking."""
    if not update.message:
        return
    if not _is_admin(update.effective_user.id if update.effective_user else None):
        await update.message.reply_text("Доступ только для администраторов.")
        return
    token = " ".join(context.args or []).strip() if context.args else ""
    if not token:
        await update.message.reply_text("Укажи репозиторий: /awesome_github_add owner/repo")
        return
    repo = parse_github_repo(token)
    if not repo:
        await update.message.reply_text(
            "Неверный формат. Используй owner/repo или URL вида https://github.com/owner/repo"
        )
        return
    repos = await _run_blocking(get_awesome_github_repos)
    existing = {(row.get("repo") or "").strip().lower() for row in repos if isinstance(row, dict)}
    if repo.lower() in existing:
        await update.message.reply_text("Такой репозиторий уже есть. /awesome_github — список.")
        return
    repos.append({"repo": repo})
    await _run_blocking(save_awesome_github_repos, repos)
    await update.message.reply_text(
        f"Добавлено: {repo}. Всего репозиториев: {len(repos)}. /awesome_github — список."
    )


async def cmd_awesome_github_remove(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Удалить репозиторий по номеру: /awesome_github_remove 1."""
    if not update.message:
        return
    if not _is_admin(update.effective_user.id if update.effective_user else None):
        await update.message.reply_text("Доступ только для администраторов.")
        return
    arg = (context.args or [])[0].strip() if context.args else ""
    if not arg:
        await update.message.reply_text("Укажи номер: /awesome_github_remove 1 (см. /awesome_github)")
        return
    repos = await _run_blocking(get_awesome_github_repos)
    if not arg.isdigit():
        await update.message.reply_text("Укажи номер (число). /awesome_github — список.")
        return
    idx = int(arg)
    if idx < 1 or idx > len(repos):
        await update.message.reply_text(f"Номер от 1 до {len(repos)}. /awesome_github — список.")
        return
    repos.pop(idx - 1)
    await _run_blocking(save_awesome_github_repos, repos)
    await update.message.reply_text(
        f"Удалено. Осталось: {len(repos)}. /awesome_github — список."
    )


def _hf_org_to_line(src: dict) -> str:
    org = (src.get("org") or "").strip()
    return org or "(invalid org)"


async def cmd_hf(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Список Hugging Face orgs для model updates tracking."""
    if not update.message:
        return
    if not _is_admin(update.effective_user.id if update.effective_user else None):
        await update.message.reply_text("Доступ только для администраторов.")
        return
    orgs = await _run_blocking(get_hf_hub_orgs)
    if not orgs:
        await update.message.reply_text(
            "HF-организации не настроены. Добавь: /hf_add Qwen"
        )
        return
    lines = [f"{i+1}. {_hf_org_to_line(row)}" for i, row in enumerate(orgs)]
    await update.message.reply_text(
        "🤗 <b>Hugging Face Updates</b> — отслеживаемые организации:\n\n"
        + "\n".join(lines)
        + "\n\nУдалить: /hf_remove 1\nДобавить: /hf_add Qwen",
        parse_mode="HTML",
    )


async def cmd_hf_add(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Добавить HF организацию в tracking."""
    if not update.message:
        return
    if not _is_admin(update.effective_user.id if update.effective_user else None):
        await update.message.reply_text("Доступ только для администраторов.")
        return
    token = " ".join(context.args or []).strip() if context.args else ""
    if not token:
        await update.message.reply_text("Укажи организацию: /hf_add Qwen")
        return
    org = parse_hf_org(token)
    if not org:
        await update.message.reply_text(
            "Неверный формат. Используй org (например Qwen) или URL вида https://huggingface.co/Qwen"
        )
        return
    orgs = await _run_blocking(get_hf_hub_orgs)
    existing = {(row.get("org") or "").strip().lower() for row in orgs if isinstance(row, dict)}
    if org.lower() in existing:
        await update.message.reply_text("Такая организация уже есть. /hf — список.")
        return
    orgs.append({"org": org})
    await _run_blocking(save_hf_hub_orgs, orgs)
    await update.message.reply_text(
        f"Добавлено: {org}. Всего организаций: {len(orgs)}. /hf — список."
    )


async def cmd_hf_remove(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Удалить HF организацию по номеру: /hf_remove 1."""
    if not update.message:
        return
    if not _is_admin(update.effective_user.id if update.effective_user else None):
        await update.message.reply_text("Доступ только для администраторов.")
        return
    arg = (context.args or [])[0].strip() if context.args else ""
    if not arg:
        await update.message.reply_text("Укажи номер: /hf_remove 1 (см. /hf)")
        return
    orgs = await _run_blocking(get_hf_hub_orgs)
    if not arg.isdigit():
        await update.message.reply_text("Укажи номер (число). /hf — список.")
        return
    idx = int(arg)
    if idx < 1 or idx > len(orgs):
        await update.message.reply_text(f"Номер от 1 до {len(orgs)}. /hf — список.")
        return
    orgs.pop(idx - 1)
    await _run_blocking(save_hf_hub_orgs, orgs)
    await update.message.reply_text(f"Удалено. Осталось: {len(orgs)}. /hf — список.")


def _reddit_source_to_line(src: dict) -> str:
    sub = (src.get("subreddit") or "").strip()
    sort = (src.get("sort") or "hot").strip()
    t = (src.get("t") or "day").strip() if sort == "top" else ""
    lane = (src.get("lane") or "main").strip().lower() or "main"
    lane_part = " memes" if lane == "memes" else ""
    min_upvotes = src.get("min_upvotes")
    min_comments = src.get("min_comments")
    thresholds = []
    if min_upvotes not in (None, ""):
        thresholds.append(f"{int(min_upvotes)}+ ups")
    if min_comments not in (None, ""):
        thresholds.append(f"{int(min_comments)}+ comments")
    suffix = f"; {', '.join(thresholds)}" if thresholds else ""
    if sort == "top" and t:
        return f"r/{sub} (top/{t}{lane_part}{suffix})"
    return f"r/{sub} ({sort}{lane_part}{suffix})"


async def cmd_reddit(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Список подписок Reddit. Добавить: /reddit_add https://www.reddit.com/r/OpenAI/hot/ Удалить: /reddit_remove N"""
    if not update.message:
        return
    if not _is_admin(update.effective_user.id if update.effective_user else None):
        await update.message.reply_text("Доступ только для администраторов.")
        return
    sources = await _run_blocking(get_reddit_sources)
    if not sources:
        await update.message.reply_text(
            "Подписок Reddit нет. Добавь: /reddit_add https://www.reddit.com/r/OpenAI/hot/ или .../top/"
        )
        return
    lines = [f"{i+1}. {_reddit_source_to_line(s)}" for i, s in enumerate(sources)]
    await update.message.reply_text(
        "🔴 <b>Reddit</b> — подписки (hot/top, раз в 2 мин на модерацию):\n\n"
        + "\n".join(lines)
        + "\n\nУдалить: /reddit_remove 1\nДобавить: /reddit_add https://www.reddit.com/r/.../hot/",
        parse_mode="HTML",
    )


async def cmd_reddit_add(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Добавить подписку по ссылке: /reddit_add https://www.reddit.com/r/OpenAI/hot/ или .../top/"""
    if not update.message:
        return
    if not _is_admin(update.effective_user.id if update.effective_user else None):
        await update.message.reply_text("Доступ только для администраторов.")
        return
    token = " ".join(context.args or []).strip() if context.args else ""
    if not token:
        await update.message.reply_text(
            "Укажи ссылку: /reddit_add https://www.reddit.com/r/OpenAI/hot/"
        )
        return
    parsed = parse_reddit_url(token)
    if not parsed:
        await update.message.reply_text(
            "Не похоже на ссылку Reddit. Нужно: https://www.reddit.com/r/ИмяСабреддита/hot/ или .../top/"
        )
        return
    sources = await _run_blocking(get_reddit_sources)
    sub = (parsed.get("subreddit") or "").strip().lower()
    sort = (parsed.get("sort") or "hot").strip()
    t = (parsed.get("t") or "day").strip()
    for s in sources:
        if (s.get("subreddit") or "").strip().lower() == sub and (s.get("sort") or "hot") == sort:
            await update.message.reply_text("Такая подписка уже есть. /reddit — список.")
            return
    sources.append(parsed)
    await _run_blocking(save_reddit_sources, sources)
    await update.message.reply_text(f"Добавлено: r/{parsed.get('subreddit')} ({parsed.get('sort')}). Всего: {len(sources)}. /reddit — список.")


async def cmd_reddit_remove(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Удалить подписку по номеру: /reddit_remove 1"""
    if not update.message:
        return
    if not _is_admin(update.effective_user.id if update.effective_user else None):
        await update.message.reply_text("Доступ только для администраторов.")
        return
    arg = (context.args or [])[0].strip() if context.args else ""
    if not arg:
        await update.message.reply_text("Укажи номер: /reddit_remove 1 (см. /reddit)")
        return
    sources = await _run_blocking(get_reddit_sources)
    if not arg.isdigit():
        await update.message.reply_text("Укажи номер (число). /reddit — список.")
        return
    idx = int(arg)
    if idx < 1 or idx > len(sources):
        await update.message.reply_text(f"Номер от 1 до {len(sources)}. /reddit — список.")
        return
    sources.pop(idx - 1)
    await _run_blocking(save_reddit_sources, sources)
    await update.message.reply_text(f"Удалено. Осталось: {len(sources)}. /reddit — список.")


async def cmd_x(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Список аккаунтов X. Добавить: /x_add @username или https://x.com/username. Удалить: /x_remove N"""
    if not update.message:
        return
    if not _is_admin(update.effective_user.id if update.effective_user else None):
        await update.message.reply_text("Доступ только для администраторов.")
        return
    sources = await _run_blocking(get_x_sources)
    if not sources:
        await update.message.reply_text(
            "Аккаунтов X нет. Добавь: /x_add @sama или /x_add https://x.com/username"
        )
        return
    lines = [f"{i+1}. @{s.get('username', '')}" for i, s in enumerate(sources)]
    mode = "rssapp (RSS_URL_X)" if X_RSSAPP_ENABLED else "Nitter (NITTER_BASE_URL)"
    await update.message.reply_text(
        f"𝕏 <b>AI Feed Relay X</b> — аккаунты (режим: {mode}):\n\n"
        + "\n".join(lines)
        + "\n\nУдалить: /x_remove 1\nДобавить: /x_add @username",
        parse_mode="HTML",
    )


async def cmd_x_add(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Добавить аккаунт X: /x_add @sama или /x_add https://x.com/username"""
    if not update.message:
        return
    if not _is_admin(update.effective_user.id if update.effective_user else None):
        await update.message.reply_text("Доступ только для администраторов.")
        return
    token = " ".join(context.args or []).strip() if context.args else ""
    if not token:
        await update.message.reply_text("Укажи аккаунт: /x_add @sama или /x_add https://x.com/username")
        return
    username = normalize_x_username(token)
    if not username:
        await update.message.reply_text("Не удалось извлечь username. Попробуй @username или https://x.com/username")
        return
    sources = await _run_blocking(get_x_sources)
    if any((s.get("username") or "").lower() == username.lower() for s in sources):
        await update.message.reply_text("Такой аккаунт уже есть. /x — список.")
        return
    sources.append({"username": username})
    await _run_blocking(save_x_sources, sources)
    await update.message.reply_text(f"Добавлено: @{username}. Всего: {len(sources)}. /x — список.")


async def cmd_x_remove(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Удалить аккаунт X по номеру: /x_remove 1"""
    if not update.message:
        return
    if not _is_admin(update.effective_user.id if update.effective_user else None):
        await update.message.reply_text("Доступ только для администраторов.")
        return
    arg = (context.args or [])[0].strip() if context.args else ""
    if not arg:
        await update.message.reply_text("Укажи номер: /x_remove 1 (см. /x)")
        return
    sources = await _run_blocking(get_x_sources)
    if not arg.isdigit():
        await update.message.reply_text("Укажи номер (число). /x — список.")
        return
    idx = int(arg)
    if idx < 1 or idx > len(sources):
        await update.message.reply_text(f"Номер от 1 до {len(sources)}. /x — список.")
        return
    sources.pop(idx - 1)
    await _run_blocking(save_x_sources, sources)
    await update.message.reply_text(f"Удалено. Осталось: {len(sources)}. /x — список.")


def _build_all_sources_list_text(
    *,
    parser_sources: list,
    x_sources: list,
    reddit_sources: list,
    github_repos: list,
    awesome_github_repos: list,
    hf_orgs: list,
) -> str:
    """Формирует текст со всеми источниками, отсортированными по категориям."""
    lines = ["📋 <b>Все источники</b> (по категориям)\n"]
    # RSS
    rss_items = []
    if RELEASEBOT_ENABLED and RSS_URL:
        rss_items.append(f"Releasebot: {RSS_URL[:60]}{'…' if len(RSS_URL) > 60 else ''}")
    if X_RSSAPP_ENABLED and RSS_URL_X:
        rss_items.append(f"X (rssapp): {RSS_URL_X[:60]}{'…' if len(RSS_URL_X) > 60 else ''}")
    if WEBSITES_RSS_ENABLED:
        for idx, websites_url in enumerate(_websites_rss_urls(), start=1):
            rss_items.append(
                f"Websites#{idx}: {websites_url[:60]}{'…' if len(websites_url) > 60 else ''}"
            )
    if rss_items:
        lines.append("📡 <b>RSS</b>")
        lines.extend(f"  • {x}" for x in rss_items)
        lines.append("")
    # Websites (parser)
    if parser_sources:
        lines.append("📰 <b>Websites</b> (parser)")
        for s in parser_sources:
            lines.append(f"  • {_parser_source_to_line(s)}")
        lines.append("")
    # X (аккаунты, если не rssapp)
    if x_sources and (not X_RSSAPP_ENABLED or not RSS_URL_X):
        lines.append("𝕏 <b>X</b> (аккаунты)")
        for s in x_sources:
            lines.append(f"  • @{s.get('username', '')}")
        lines.append("")
    elif x_sources and X_RSSAPP_ENABLED:
        lines.append("𝕏 <b>X</b> (rssapp, доп. аккаунты)")
        for s in x_sources:
            lines.append(f"  • @{s.get('username', '')}")
        lines.append("")
    # Reddit
    if reddit_sources:
        lines.append("🔴 <b>Reddit</b>")
        for s in reddit_sources:
            lines.append(f"  • {_reddit_source_to_line(s)}")
        lines.append("")
    # GitHub
    if github_repos:
        lines.append("🐙 <b>GitHub</b>")
        for s in github_repos:
            repo = s.get("repo", "")
            lines.append(f"  • {repo}")
        lines.append("")
    # Awesome GitHub
    if awesome_github_repos:
        lines.append("✨ <b>Awesome GitHub</b>")
        for s in awesome_github_repos:
            repo = s.get("repo", "")
            lines.append(f"  • {repo}")
        lines.append("")
    # HF
    if hf_orgs:
        lines.append("🤗 <b>Hugging Face</b>")
        for s in hf_orgs:
            org = s.get("org", "")
            lines.append(f"  • {org}")
        lines.append("")
    if len(lines) == 1:
        lines.append("(нет источников)")
    return "\n".join(lines).rstrip()


async def cmd_sources(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Сводка по всем источникам: X, сайты, Reddit, GitHub, HF. Добавление/удаление прямо из бота."""
    if not update.message:
        return
    if not _is_admin(update.effective_user.id if update.effective_user else None):
        await update.message.reply_text("Доступ только для администраторов.")
        return
    x_count = len(await _run_blocking(get_x_sources))
    parser_count = len(await _run_blocking(get_parser_sources))
    reddit_count = len(await _run_blocking(get_reddit_sources))
    github_count = len(await _run_blocking(get_github_repos))
    awesome_github_count = len(await _run_blocking(get_awesome_github_repos))
    hf_count = len(await _run_blocking(get_hf_hub_orgs))
    paused = []
    if not RELEASEBOT_ENABLED:
        paused.append("Releasebot")
    if not X_RSSAPP_ENABLED and not x_count:
        paused.append("X (нет аккаунтов)")
    elif X_RSSAPP_ENABLED and not RSS_URL_X:
        paused.append("X (RSS не задан)")
    if not WEBSITES_RSS_ENABLED:
        paused.append("Websites RSS (rssapp)")
    text = (
        "📋 <b>Источники AI Feed Relay</b>\n\n"
        f"𝕏 X: {x_count} акк. · /x · /x_add · /x_remove\n"
        f"📰 Websites: {parser_count} источ. · /parsers · /parser_add · /parser_remove\n"
        f"🔴 Reddit: {reddit_count} подп. · /reddit · /reddit_add · /reddit_remove\n"
        f"🐙 GitHub: {github_count} реп. · /github · /github_add · /github_remove\n"
        f"✨ Awesome GitHub: {awesome_github_count} реп. · /awesome_github · /awesome_github_add · /awesome_github_remove\n"
        f"🤗 HF: {hf_count} орг. · /hf · /hf_add · /hf_remove\n\n"
    )
    if paused:
        text += f"⏸ На паузе: {', '.join(paused)}"
    text += "\n\n📋 Полный список — /sources_list"
    await update.message.reply_text(text, parse_mode="HTML")


async def cmd_sources_list(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Список всех источников по категориям: RSS, Websites, X, Reddit, GitHub, HF."""
    if not update.message:
        return
    if not _is_admin(update.effective_user.id if update.effective_user else None):
        await update.message.reply_text("Доступ только для администраторов.")
        return
    parser_sources = await _run_blocking(get_parser_sources)
    x_sources = await _run_blocking(get_x_sources)
    reddit_sources = await _run_blocking(get_reddit_sources)
    github_repos = await _run_blocking(get_github_repos)
    awesome_github_repos = await _run_blocking(get_awesome_github_repos)
    hf_orgs = await _run_blocking(get_hf_hub_orgs)
    text = _build_all_sources_list_text(
        parser_sources=parser_sources,
        x_sources=x_sources,
        reddit_sources=reddit_sources,
        github_repos=github_repos,
        awesome_github_repos=awesome_github_repos,
        hf_orgs=hf_orgs,
    )
    await update.message.reply_text(text, parse_mode="HTML")
