# -*- coding: utf-8 -*-
import logging
import re
import time
from typing import Optional

from telegram import Update
from telegram.ext import ContextTypes

from config import (
    DIGEST_BACKFILL_CHANNEL_EN,
    DIGEST_BACKFILL_CHANNEL_RU,
    DIGEST_BACKFILL_MAX_PAGES,
    PUBLISHED_POSTS_PATH,
    READY_CHAT_ID,
    READY_CHAT_ID_RU,
)
from storage import get_published_posts_since, save_channel_post
from channel_backfill import fetch_public_channel_posts
from llm import (
    build_digest_categorized,
    build_digest_categorized_editorial,
    get_last_digest_pipeline_stats,
)
from bot_state import _is_admin
from bot_helpers import (
    _collect_digest_posts,
    _count_digest_events,
    _parse_digest_days,
    _parse_positive_int_arg,
    _run_blocking,
    _send_digest_with_image,
    _split_posts_by_channel,
    _visible_digest_len,
)

logger = logging.getLogger("rss-mod-bot")


def _count_digest_linked_clauses(text: str) -> int:
    return len(re.findall(r'<a href="https://t\.me/[^"]+">', text or ""))


def _format_digest_preview_stats(
    posts_en_count: int,
    posts_ru_count: int,
    en_text: str,
    ru_text: str,
    pipe: Optional[dict],
) -> str:
    en_events = _count_digest_events(en_text)
    ru_events = _count_digest_events(ru_text)
    en_clauses = _count_digest_linked_clauses(en_text)
    ru_clauses = _count_digest_linked_clauses(ru_text)
    en_total = max(1, int(posts_en_count or 0))
    ru_total = max(1, int(posts_ru_count or 0))
    render_mode = ((pipe or {}).get("render_mode") or "legacy").strip().lower()
    lines = [
        "Digest output:",
        f"Raw weekly posts EN/RU: {posts_en_count}/{posts_ru_count}",
        f"Visible bullets EN/RU: {en_events}/{ru_events}",
        f"Linked clauses EN/RU: {en_clauses}/{ru_clauses}",
        f"Editorial compression EN/RU: {max(0.0, (1 - en_events / en_total) * 100):.1f}%/{max(0.0, (1 - ru_events / ru_total) * 100):.1f}%",
        f"LEN VISIBLE EN/RU: {_visible_digest_len(en_text)}/{_visible_digest_len(ru_text)} chars",
    ]
    if not pipe:
        return "\n".join(lines)

    canonical_after = int(pipe.get("canonical_after_semantic", pipe.get("canonical", 0)) or 0)
    top_story_events = int(pipe.get("top_story_events", pipe.get("final_events", 0)) or 0)
    final_events = int(pipe.get("final_events", 0) or 0)
    drop_reasons = pipe.get("drop_reasons") or {}
    retained_pct = (final_events / max(1, canonical_after) * 100.0) if canonical_after else 0.0
    if render_mode == "editorial":
        section_counts = pipe.get("editorial_section_counts") or {}
        lines.extend(
            [
                f"Editorial candidates: {pipe.get('editorial_candidate_events', 0)}/{canonical_after} canonical",
                f"Selected digest events: {final_events}/{canonical_after} canonical ({retained_pct:.1f}% retained)",
                f"Sections EN/RU: {pipe.get('editorial_section_count_en', 0)}/{pipe.get('editorial_section_count_ru', 0)}",
                "Section counts: "
                + ", ".join(
                    f"{label}={section_counts.get(key, 0)}"
                    for key, label in [
                        ("top_stories", "top"),
                        ("releases_launches", "releases"),
                        ("research_benchmarks", "research"),
                        ("policy_security", "policy"),
                        ("market_deals", "market"),
                    ]
                ),
                "",
                "Pipeline:",
                f"EN raw->usable: {pipe.get('raw_en', 0)}->{pipe.get('usable_en', 0)} (rejected {pipe.get('rejected_en', 0)}, exact dedupe {pipe.get('deduped_exact_en', 0)})",
                f"RU raw->usable: {pipe.get('raw_ru', 0)}->{pipe.get('usable_ru', 0)} (rejected {pipe.get('rejected_ru', 0)}, exact dedupe {pipe.get('deduped_exact_ru', 0)})",
                f"Canonical: {pipe.get('canonical_before_semantic', 0)} -> {canonical_after} (semantic dedupe {pipe.get('deduped_semantic', 0)})",
                f"Editorial candidate pool: paired={pipe.get('editorial_candidate_paired', 0)}, single-lane={pipe.get('editorial_candidate_single_lane', 0)}",
                f"Overflow dropped: {pipe.get('dropped_overflow', 0)}",
                f"Bad clause dropped: {pipe.get('dropped_bad_clause', 0)}",
                f"Drop reasons: overflow={drop_reasons.get('overflow_impact', 0)}, bad_clause={drop_reasons.get('bad_clause', 0)}",
            ]
        )
        omitted = pipe.get("editorial_omitted_candidates") or []
        if omitted:
            lines.append("")
            lines.append("Strong omitted candidates:")
            for row in omitted[:5]:
                actor = (row.get("actor") or "Other").strip()
                score = row.get("score", 0)
                text = re.sub(r"\s+", " ", (row.get("text") or "").strip())
                if len(text) > 96:
                    text = text[:96].rstrip(" ,;:-")
                lines.append(f"- {actor} ({score}): {text}")
        return "\n".join(lines)

    lines.extend(
        [
            f"Selected digest events: {final_events}/{canonical_after} canonical ({retained_pct:.1f}% retained)",
            f"Top-story pool before fit: {top_story_events}",
            "",
            "Pipeline:",
            f"EN raw->usable: {pipe.get('raw_en', 0)}->{pipe.get('usable_en', 0)} (rejected {pipe.get('rejected_en', 0)}, exact dedupe {pipe.get('deduped_exact_en', 0)})",
            f"RU raw->usable: {pipe.get('raw_ru', 0)}->{pipe.get('usable_ru', 0)} (rejected {pipe.get('rejected_ru', 0)}, exact dedupe {pipe.get('deduped_exact_ru', 0)})",
            f"Canonical: {pipe.get('canonical_before_semantic', 0)} -> {canonical_after} (semantic dedupe {pipe.get('deduped_semantic', 0)})",
            f"Overflow dropped: {pipe.get('dropped_overflow', 0)}",
            f"Bad clause dropped: {pipe.get('dropped_bad_clause', 0)}",
            f"Drop reasons: overflow={drop_reasons.get('overflow_impact', 0)}, bad_clause={drop_reasons.get('bad_clause', 0)}",
        ]
    )
    return "\n".join(lines)


async def cmd_digest_status(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Показать путь к хранилищу дайджеста и число постов (для отладки)."""
    if not update.message:
        return
    if not _is_admin(update.effective_user.id if update.effective_user else None):
        await update.message.reply_text("Доступ только для администраторов.")
        return
    posts = await _run_blocking(get_published_posts_since, 0)
    cutoff_7 = time.time() - 7 * 86400
    posts_7 = await _run_blocking(get_published_posts_since, cutoff_7)
    pe, pr = _split_posts_by_channel(posts_7)
    path = str(PUBLISHED_POSTS_PATH)
    exists = "есть" if PUBLISHED_POSTS_PATH.exists() else "нет (создастся при первом channel_post)"
    await update.message.reply_text(
        f"📋 <b>Дайджест — хранилище</b>\n\n"
        f"Путь: <code>{path}</code>\n"
        f"Файл: {exists}\n"
        f"Всего постов: {len(posts)}\n"
        f"За 7 дн. — EN: {len(pe)}, RU: {len(pr)}\n\n"
        "Посты подхватываются из каналов (channel_post). Бот должен быть админом в READY_CHAT_ID и READY_CHAT_ID_RU.",
        parse_mode="HTML",
    )


async def cmd_digest_preview(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Превью дайджеста за период: собирает посты из сохранённых и показывает, как будет выглядеть дайджест (EN + RU)."""
    if not update.message:
        return
    if not _is_admin(update.effective_user.id if update.effective_user else None):
        await update.message.reply_text("Доступ только для администраторов.")
        return
    days = _parse_digest_days(list(context.args or []))
    posts_en, posts_ru, source_mode = await _collect_digest_posts(days)
    await update.message.reply_text(
        f"Собираю дайджест за {days} дн. Источник: {source_mode}. Постов EN: {len(posts_en)}, RU: {len(posts_ru)}…"
    )
    try:
        en_text, ru_text = await _run_blocking(build_digest_categorized_editorial, posts_en, posts_ru, days)
    except Exception as e:
        logger.exception("Ошибка сборки дайджеста: %s", e)
        await update.message.reply_text(f"Ошибка: {e}")
        return
    pipe = await _run_blocking(get_last_digest_pipeline_stats)
    await update.message.reply_text(
        _format_digest_preview_stats(len(posts_en), len(posts_ru), en_text, ru_text, pipe)
    )
    chat_id = update.effective_chat.id if update.effective_chat else None
    if not chat_id:
        await update.message.reply_text("Не удалось определить чат.")
        return
    for label, text, lang in [("EN (preview)", en_text, "en"), ("RU (preview)", ru_text, "ru")]:
        await context.bot.send_message(chat_id=chat_id, text=label, disable_web_page_preview=True)
        await _send_digest_with_image(context, chat_id, text, lang=lang)
    tail = ""
    if len(posts_en) == 0 and len(posts_ru) == 0:
        tail = "\n\nПостов в хранилище нет — бот подхватывает их из каналов (channel_post). Добавь бота админом в каналы и убедись, что в BotFather включены channel_post. Статус: /digest_status"
    await update.message.reply_text("Превью отправлено. Чтобы опубликовать в каналы: /digest_publish " + str(days) + tail)


async def cmd_digest_publish(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Опубликовать дайджест за период в READY_CHAT_ID (EN) и READY_CHAT_ID_RU (RU)."""
    if not update.message:
        return
    if not _is_admin(update.effective_user.id if update.effective_user else None):
        await update.message.reply_text("Доступ только для администраторов.")
        return
    days = _parse_digest_days(list(context.args or []))
    if not READY_CHAT_ID:
        await update.message.reply_text("READY_CHAT_ID не задан.")
        return
    posts_en, posts_ru, source_mode = await _collect_digest_posts(days)
    await update.message.reply_text(
        f"Публикую дайджест за {days} дн. Источник: {source_mode}. (EN: {len(posts_en)}, RU: {len(posts_ru)})…"
    )
    try:
        en_text, ru_text = await _run_blocking(build_digest_categorized_editorial, posts_en, posts_ru, days)
    except Exception as e:
        logger.exception("Ошибка editorial-сборки дайджеста, fallback на legacy: %s", e)
        try:
            en_text, ru_text = await _run_blocking(build_digest_categorized, posts_en, posts_ru, days)
        except Exception as legacy_error:
            logger.exception("Ошибка legacy-сборки дайджеста: %s", legacy_error)
            await update.message.reply_text(f"Ошибка: {legacy_error}")
            return
    try:
        await _send_digest_with_image(context, READY_CHAT_ID, en_text, lang="en")
        if READY_CHAT_ID_RU:
            await _send_digest_with_image(context, READY_CHAT_ID_RU, ru_text, lang="ru")
        await update.message.reply_text("Дайджест опубликован в каналы.")
    except Exception as e:
        logger.exception("Ошибка отправки дайджеста: %s", e)
        await update.message.reply_text(f"Ошибка отправки: {e}")


async def cmd_digest_backfill(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Подтянуть исторические посты из публичных каналов t.me/s/* в локальное хранилище дайджеста."""
    if not update.message:
        return
    if not _is_admin(update.effective_user.id if update.effective_user else None):
        await update.message.reply_text("Доступ только для администраторов.")
        return

    args = list(context.args or [])
    days = _parse_positive_int_arg(args, 0, 30, 1, 3650)
    pages = _parse_positive_int_arg(args, 1, DIGEST_BACKFILL_MAX_PAGES, 1, 500)

    targets = []
    if READY_CHAT_ID and (DIGEST_BACKFILL_CHANNEL_EN or "").strip():
        targets.append(("en", int(READY_CHAT_ID), DIGEST_BACKFILL_CHANNEL_EN.strip().lstrip("@")))
    if READY_CHAT_ID_RU and (DIGEST_BACKFILL_CHANNEL_RU or "").strip():
        targets.append(("ru", int(READY_CHAT_ID_RU), DIGEST_BACKFILL_CHANNEL_RU.strip().lstrip("@")))
    if not targets:
        await update.message.reply_text("Не настроены каналы для backfill (READY_CHAT_ID / READY_CHAT_ID_RU).")
        return

    await update.message.reply_text(
        f"Запускаю backfill дайджеста за {days} дн. (до {pages} страниц на канал)…"
    )

    total_fetched = 0
    total_saved = 0
    lines = []
    for lang, chat_id, channel_username in targets:
        try:
            posts = await _run_blocking(
                fetch_public_channel_posts,
                channel_username,
                days,
                pages,
            )
        except Exception as e:
            logger.warning("digest_backfill: channel=%s error=%s", channel_username, e)
            lines.append(f"{lang.upper()} @{channel_username}: ошибка ({e})")
            continue
        fetched = len(posts)
        saved = 0
        for p in posts:
            await _run_blocking(
                save_channel_post,
                chat_id,
                p.get("one_liner") or "",
                p.get("link") or "",
                float(p.get("published_at") or time.time()),
                p.get("message_id"),
                channel_username,
                p.get("post_url") or "",
            )
            saved += 1
        total_fetched += fetched
        total_saved += saved
        lines.append(f"{lang.upper()} @{channel_username}: fetched={fetched}, saved={saved}")

    await update.message.reply_text(
        "✅ Backfill завершён.\n"
        + "\n".join(lines)
        + f"\n\nИтого: fetched={total_fetched}, saved={total_saved}.\n"
        "Проверь: /digest_status и /digest_preview 7",
    )
