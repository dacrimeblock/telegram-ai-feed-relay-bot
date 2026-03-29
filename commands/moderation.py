# -*- coding: utf-8 -*-
import html
import hashlib
import logging
import re
import time
from collections import Counter
from datetime import datetime
from zoneinfo import ZoneInfo

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes

from config import (
    APPROVE_LOGO_EMOJI_ENABLED,
    APPROVE_LOGO_EMOJI_RULES,
    CUSTOM_EMOJI_ID,
    MOD_CHAT_ID,
    PENDING_MAX_AGE_DAYS,
    PENDING_MAX_ITEMS,
    READY_CHAT_ID,
    READY_CHAT_ID_RU,
    RU_TELEGRAPH_REWRITE_ENABLED,
    TELEGRAPH_ACCESS_TOKEN,
    X_AB_REPORT_DEFAULT_DAYS,
)
from storage import (
    cleanup_pending,
    count_translation_failures_since,
    get_event_audit_since,
    get_fetch_incidents_since,
    get_inline_share_events_since,
    get_pending_stats,
    get_published_posts_since,
    get_quality_counters_since,
    get_runtime_state_json,
    get_x_post_events_since,
    is_seen,
    mark_seen_and_store,
)
from rss import RssItem, _normalize_link_for_dedupe
from bot_state import (
    RUNTIME_STATE_INGEST_STATUS_JSON,
    _EMOJI_RETAG_SKIP_RE,
    _EN_CHANNEL_HANDLE_LINE,
    _RU_CHANNEL_HANDLE_LINE,
    _is_admin,
)
from bot_helpers import (
    _build_emoji_retag_payload,
    _edit_message_text_or_caption,
    _esc,
    _extract_first_http_url,
    _fallback_title_from_link,
    _fetch_article_text_for_item,
    _fetch_source_preview_for_url,
    _get_parser_extra_items_for_mod,
    _get_x_publisher,
    _extract_x_metrics,
    _maybe_build_ru_telegraph_link,
    _normalize_x_hashtag,
    _parse_emoji_retag_args,
    _parse_positive_int_arg,
    _payload_from_item,
    _queue_manual_url_candidate,
    _record_quality_count,
    _run_blocking,
    _select_approve_emoji_id,
    _send_mod_message,
    _utf16_len,
)

logger = logging.getLogger("rss-mod-bot")


async def cmd_ru_article(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return
    if not _is_admin(update.effective_user.id if update.effective_user else None):
        await update.message.reply_text("Доступ только для администраторов.")
        return
    if not RU_TELEGRAPH_REWRITE_ENABLED:
        await update.message.reply_text("RU Telegraph режим выключен. Включи RU_TELEGRAPH_REWRITE_ENABLED=1.")
        return
    if not (TELEGRAPH_ACCESS_TOKEN or "").strip():
        await update.message.reply_text("TELEGRAPH_ACCESS_TOKEN не задан.")
        return

    arg_blob = " ".join(context.args or [])
    raw_text = (update.message.text or "").strip()
    source_url = _extract_first_http_url(arg_blob) or _extract_first_http_url(raw_text)
    if not source_url:
        await update.message.reply_text("Формат: /ru_article https://example.com/news")
        return

    await update.message.reply_text("⏳ Готовлю RU Telegraph-статью...")
    try:
        title_hint, description_hint, media_urls, resolved_url = await _run_blocking(
            _fetch_source_preview_for_url,
            source_url,
        )
        if not resolved_url:
            resolved_url = source_url
        title = (title_hint or _fallback_title_from_link(resolved_url) or "AI update").strip()[:200]
        article_text = await _run_blocking(_fetch_article_text_for_item, None, resolved_url, 9000, description_hint or "")
        dedupe = _normalize_link_for_dedupe(resolved_url) or hashlib.sha1(resolved_url.encode("utf-8")).hexdigest()[:16]
        item = RssItem(
            title=title,
            link=resolved_url,
            pub_date=datetime.now(tz=ZoneInfo("UTC")).isoformat(),
            description=(description_hint or title)[:500],
            dedupe_key=f"manual:{dedupe}",
            callback_key=f"mru_{hashlib.sha1(dedupe.encode('utf-8')).hexdigest()[:12]}",
            feed_url="manual:ru_article",
            media_url=(media_urls[0] if media_urls else None),
            video_url=None,
            media_urls=media_urls,
        )
        telegraph_url = await _maybe_build_ru_telegraph_link(
            item=item,
            title=title,
            link=resolved_url,
            description=description_hint or title,
            article_text=article_text,
            one_liner_ru="",
        )
        if not telegraph_url:
            await update.message.reply_text("Не удалось создать Telegraph-статью. Проверь ссылку и попробуй снова.")
            return

        await update.message.reply_text(
            f"✅ RU Telegraph-статья готова.\n\n{telegraph_url}\n\nИсточник: {resolved_url}",
            disable_web_page_preview=True,
            reply_markup=InlineKeyboardMarkup(
                [[InlineKeyboardButton("Открыть статью", url=telegraph_url)]]
            ),
        )
    except Exception as e:
        logger.warning("cmd_ru_article failed for %s: %s", source_url[:180], e)
        await update.message.reply_text("Ошибка при создании RU Telegraph-статьи. Попробуй позже.")


async def cmd_mod_url(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return
    if not _is_admin(update.effective_user.id if update.effective_user else None):
        await update.message.reply_text("Доступ только для администраторов.")
        return
    if not (MOD_CHAT_ID or "").strip():
        await update.message.reply_text("MOD_CHAT_ID не задан.")
        return

    arg_blob = " ".join(context.args or [])
    raw_text = (update.message.text or "").strip()
    source_url = _extract_first_http_url(arg_blob) or _extract_first_http_url(raw_text)
    if not source_url:
        await update.message.reply_text("Формат: /mod_url https://example.com/news")
        return

    await update.message.reply_text("⏳ Отправляю ссылку в модерацию...")
    try:
        result = await _queue_manual_url_candidate(context, source_url)
        await update.message.reply_text(
            (
                "✅ Ссылка отправлена в модерацию.\n"
                f"ID: <code>{_esc(result.get('callback_key') or '-')}</code>\n"
                f"URL: {_esc(result.get('resolved_url') or source_url)}"
            ),
            parse_mode="HTML",
            disable_web_page_preview=True,
        )
    except Exception as e:
        logger.warning("cmd_mod_url failed for %s: %s", source_url[:180], e)
        await update.message.reply_text("Ошибка отправки ссылки в модерацию. Попробуй позже.")


async def cmd_quality_status(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Текущие quality/filter счётчики за 24 часа в одном месте."""
    if not update.message:
        return
    if not _is_admin(update.effective_user.id if update.effective_user else None):
        await update.message.reply_text("Доступ только для администраторов.")
        return
    cutoff = time.time() - 24 * 3600
    counters = await _run_blocking(get_quality_counters_since, cutoff)
    pending = await _run_blocking(get_pending_stats, PENDING_MAX_AGE_DAYS)
    await update.message.reply_text(
        (
            "📊 <b>Pipeline Status (24h)</b>\n"
            f"published_ok: <b>{counters.get('published_ok', 0)}</b>\n"
            f"blocked_promo: <b>{counters.get('blocked_promo', 0)}</b>\n"
            f"blocked_signal: <b>{counters.get('blocked_signal', 0)}</b>\n"
            f"blocked_duplicate: <b>{counters.get('blocked_duplicate', 0)}</b>\n"
            f"blocked_irrelevant: <b>{counters.get('blocked_irrelevant', 0)}</b>\n"
            f"blocked_ru_translation: <b>{counters.get('blocked_ru_translation', 0)}</b>\n\n"
            "🧹 <b>Drop/Skip</b>\n"
            f"dropped_auto_age: <b>{counters.get('dropped_auto_age', 0)}</b>\n"
            f"parser_dropped_allowlist: <b>{counters.get('parser_dropped_allowlist', 0)}</b>\n"
            f"parser_dropped_source_date_missing: <b>{counters.get('parser_dropped_source_date_missing', 0)}</b>\n"
            f"parser_dropped_source_date_budget: <b>{counters.get('parser_dropped_source_date_budget', 0)}</b>\n"
            f"parser_source_date_checks: <b>{counters.get('parser_source_date_checks', 0)}</b>\n"
            f"parser_dropped_age: <b>{counters.get('parser_dropped_age', 0)}</b>\n"
            f"parser_dropped_limit: <b>{counters.get('parser_dropped_limit', 0)}</b>\n"
            f"websites_dropped_source_date_missing: <b>{counters.get('websites_dropped_source_date_missing', 0)}</b>\n"
            f"websites_dropped_source_date_old: <b>{counters.get('websites_dropped_source_date_old', 0)}</b>\n"
            f"dropped_mod_age_common: <b>{counters.get('dropped_mod_age_common', 0)}</b>\n"
            f"dropped_mod_age_reddit: <b>{counters.get('dropped_mod_age_reddit', 0)}</b>\n"
            f"auto_skipped_claimed: <b>{counters.get('auto_skipped_claimed', 0)}</b>\n"
            f"auto_skipped_published: <b>{counters.get('auto_skipped_published', 0)}</b>\n"
            f"mod_skipped_seen: <b>{counters.get('mod_skipped_seen', 0)}</b>\n"
            f"mod_skipped_limit: <b>{counters.get('mod_skipped_limit', 0)}</b>\n\n"
            "🔴 <b>Reddit Metrics</b>\n"
            f"reddit_no_engagement: <b>{counters.get('reddit_no_engagement', 0)}</b>\n"
            f"reddit_below_threshold: <b>{counters.get('reddit_below_threshold', 0)}</b>\n"
            f"reddit_metrics_fallback: <b>{counters.get('reddit_metrics_fallback', 0)}</b>\n\n"
            "📦 <b>Pending</b>\n"
            f"pending_total: <b>{pending.get('pending_total', 0)}</b>\n"
            f"pending_old(>{PENDING_MAX_AGE_DAYS}d): <b>{pending.get('pending_old', 0)}</b>"
        ),
        parse_mode="HTML",
        disable_web_page_preview=True,
    )


def _share_post_label(url: str) -> str:
    raw = (url or "").strip()
    match = re.match(r"^https://t\.me/([A-Za-z0-9_]{3,})/(\d+)$", raw)
    if match:
        return f"{match.group(1)}/{match.group(2)}"
    return raw


async def cmd_share_stats(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Статистика inline-share за период. /share_stats [days] — по умолчанию 7д."""
    if not update.message:
        return
    if not _is_admin(update.effective_user.id if update.effective_user else None):
        await update.message.reply_text("Доступ только для администраторов.")
        return
    days = 7
    args = context.args or []
    if args:
        try:
            days = max(1, min(90, int(args[0])))
        except ValueError:
            pass
    cutoff = time.time() - days * 86400
    events = await _run_blocking(get_inline_share_events_since, cutoff)
    if not events:
        await update.message.reply_text(f"Шеров за {days}д нет.")
        return

    lang_counts = Counter((row.get("share_lang") or "en") for row in events)
    unique_users = len({int(row.get("from_user_id") or 0) for row in events if int(row.get("from_user_id") or 0) > 0})
    post_counts = Counter((row.get("post_url") or "").strip() for row in events if (row.get("post_url") or "").strip())

    lines = [
        f"📤 <b>Share stats ({days}d)</b>",
        f"Successful shares: <b>{len(events)}</b>",
        f"Unique users: <b>{unique_users}</b>",
        f"EN/RU: <b>{lang_counts.get('en', 0)}/{lang_counts.get('ru', 0)}</b>",
    ]
    if post_counts:
        lines.append("\n🔥 <b>Top shared posts</b>")
        for idx, (url, count) in enumerate(post_counts.most_common(5), start=1):
            lines.append(
                f"{idx}. <b>{count}x</b> — "
                f"<a href=\"{html.escape(url, quote=True)}\">{_esc(_share_post_label(url))}</a>"
            )
    await update.message.reply_text(
        "\n".join(lines),
        parse_mode="HTML",
        disable_web_page_preview=True,
    )


async def cmd_events(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Audit: события за период. /events [hours] [event_type] — по умолчанию 24ч, все типы."""
    if not update.message:
        return
    if not _is_admin(update.effective_user.id if update.effective_user else None):
        await update.message.reply_text("Доступ только для администраторов.")
        return
    args = (context.args or [])
    hours = 24
    event_filter = None
    if args:
        try:
            hours = max(1, min(168, int(args[0])))
        except ValueError:
            pass
    if len(args) >= 2:
        event_filter = [a.strip() for a in args[1:] if a.strip()]
    cutoff = time.time() - hours * 3600
    events = await _run_blocking(get_event_audit_since, cutoff, event_filter, 100)
    if not events:
        await update.message.reply_text(f"Событий за {hours}ч нет.")
        return
    from datetime import datetime
    from zoneinfo import ZoneInfo
    lines = [f"📋 <b>Event audit ({hours}h)</b> — {len(events)} записей"]
    for e in events[:30]:
        ts = float(e.get("ts") or 0)
        dt = datetime.fromtimestamp(ts, tz=ZoneInfo("UTC")).strftime("%m-%d %H:%M") if ts else ""
        ev = (e.get("event") or "").replace("fetch_", "⚠️ ")
        src = (e.get("source") or "")[:40]
        reason = (e.get("reason") or "").strip()
        title = (e.get("title") or "").strip()
        link = (e.get("link") or "").strip()
        if ev.startswith("⚠️ "):
            lines.append(f"\n<code>{dt}</code> {ev} {src}\n  {_esc(reason[:180])}")
        elif title or link:
            title_short = (title[:60] + "…") if len(title) > 60 else (title or "—")
            link_short = (link[:70] + "…") if len(link) > 70 else (link or "—")
            lines.append(f"\n<code>{dt}</code> {ev} | {_esc(src)}\n  {_esc(title_short)}\n  {_esc(link_short)}\n  {_esc(reason[:80])}")
        else:
            lines.append(f"\n<code>{dt}</code> {ev} | {_esc(src)}\n  {_esc(reason[:120])}")
    if len(events) > 30:
        lines.append(f"\n… и ещё {len(events) - 30}")
    await update.message.reply_text(
        "\n".join(lines),
        parse_mode="HTML",
        disable_web_page_preview=True,
    )


async def cmd_fetch_report(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Отчёт по инцидентам загрузки (rate limit, ошибки API, источники без даты)."""
    if not update.message:
        return
    if not _is_admin(update.effective_user.id if update.effective_user else None):
        await update.message.reply_text("Доступ только для администраторов.")
        return
    cutoff = time.time() - 24 * 3600
    incidents = await _run_blocking(get_fetch_incidents_since, cutoff)
    trans_429 = await _run_blocking(count_translation_failures_since, cutoff, "429")
    parser_dropped = await _run_blocking(get_runtime_state_json, "parser_last_dropped_no_date", None)
    ingest_status = await _run_blocking(get_runtime_state_json, RUNTIME_STATE_INGEST_STATUS_JSON, None)
    lines = ["⚠️ <b>Fetch & API (24h)</b>"]
    if incidents:
        by_kind = {}
        for e in incidents:
            k = (e.get("kind") or "unknown").strip()
            by_kind[k] = by_kind.get(k, 0) + 1
        lines.append("Инциденты: " + ", ".join(f"{k}: {v}" for k, v in sorted(by_kind.items())))
        for e in incidents[-5:]:
            lines.append(f"• {e.get('kind', '')} {e.get('source', '')[:40]}: {e.get('message', '')[:60]}")
    else:
        lines.append("Инциденты: 0")
    if trans_429:
        lines.append(f"Translation 429: <b>{trans_429}</b> — проверь квоту OpenAI")
    if parser_dropped and isinstance(parser_dropped, dict):
        total = parser_dropped.get("total", 0)
        by_src = parser_dropped.get("by_source", {})
        if total:
            lines.append(f"Parser без даты: <b>{total}</b> постов")
            if by_src:
                for s, c in sorted(by_src.items(), key=lambda x: -x[1])[:10]:
                    lines.append(f"  {s}: {c}")
    if ingest_status and isinstance(ingest_status, dict):
        lines.append("Ingestion:")
        for key in ("rssapp", "github", "hf", "websites_parser"):
            row = ingest_status.get(key) if isinstance(ingest_status, dict) else None
            if not isinstance(row, dict):
                continue
            count = int(row.get("item_count") or 0)
            age_s = int(row.get("cache_age_s") or -1)
            stale = bool(row.get("cache_stale"))
            err = (row.get("last_error") or "").strip()
            mark = "stale" if stale else "ok"
            suffix = f" err={err[:60]}" if err else ""
            lines.append(f"• {key}: {mark}, items={count}, age={age_s}s{suffix}")
    await update.message.reply_text(
        "\n".join(lines) if len(lines) > 1 else lines[0] + "\nВсё ок.",
        parse_mode="HTML",
        disable_web_page_preview=True,
    )


async def cmd_parser_dropped_send(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Ручная отправка пропущенных parser-постов (extra sources) в модерацию. /parser_dropped_send [days] [limit]"""
    if not update.message:
        return
    if not _is_admin(update.effective_user.id if update.effective_user else None):
        await update.message.reply_text("Доступ только для администраторов.")
        return
    if not MOD_CHAT_ID:
        await update.message.reply_text("MOD_CHAT_ID не задан.")
        return
    args = (context.args or [])
    days = 14
    limit = 50
    if args:
        try:
            days = max(1, min(90, int(args[0])))
        except ValueError:
            pass
    if len(args) >= 2:
        try:
            limit = max(1, min(200, int(args[1])))
        except ValueError:
            pass
    await update.message.reply_text(f"Загружаю пропущенные посты (extra, за {days}д, макс {limit})…")
    items = await _run_blocking(_get_parser_extra_items_for_mod, days, limit)
    if not items:
        await update.message.reply_text("Нет пропущенных постов из extra sources.")
        return
    sent = 0
    skipped = 0
    for item in items:
        if await _run_blocking(is_seen, item.dedupe_key):
            skipped += 1
            continue
        payload = _payload_from_item(item, auto_publish=False)
        await _run_blocking(mark_seen_and_store, item.dedupe_key, item.callback_key, payload)
        try:
            await _send_mod_message(context, MOD_CHAT_ID, item)
            sent += 1
        except Exception as e:
            logger.exception("parser_dropped_send: %s", e)
            skipped += 1
    await update.message.reply_text(f"✅ Отправлено в модерацию: {sent}. Пропущено (seen/err): {skipped}. Всего найдено: {len(items)}")


async def cmd_pending_cleanup(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Ручная очистка старых pending-кандидатов."""
    if not update.message:
        return
    if not _is_admin(update.effective_user.id if update.effective_user else None):
        await update.message.reply_text("Доступ только для администраторов.")
        return
    stats = await _run_blocking(cleanup_pending, PENDING_MAX_AGE_DAYS, PENDING_MAX_ITEMS)
    removed = int(stats.get("removed_by_age", 0)) + int(stats.get("removed_by_limit", 0))
    await _record_quality_count("pending_cleanup_removed", removed, source="manual_cleanup")
    await update.message.reply_text(
        (
            "🧹 Pending cleanup done.\n"
            f"Removed by age: {stats.get('removed_by_age', 0)}\n"
            f"Removed by limit: {stats.get('removed_by_limit', 0)}\n"
            f"Pending total now: {stats.get('pending_total', 0)}"
        )
    )


async def cmd_x_ab_report(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return
    if not _is_admin(update.effective_user.id if update.effective_user else None):
        await update.message.reply_text("Доступ только для администраторов.")
        return
    days = _parse_positive_int_arg(list(context.args or []), 0, X_AB_REPORT_DEFAULT_DAYS, 1, 90)
    cutoff = time.time() - days * 86400
    events = await _run_blocking(get_x_post_events_since, cutoff)
    if not events:
        await update.message.reply_text(f"X A/B: за {days} дн. нет зафиксированных автопостов.")
        return

    by_tweet = {}
    for e in events:
        tid = str((e or {}).get("tweet_id") or "").strip()
        if not tid:
            continue
        if tid not in by_tweet:
            by_tweet[tid] = e
    events = list(by_tweet.values())

    publisher = _get_x_publisher()
    metrics_by_id = {}
    fetch_error = ""
    if publisher is None:
        fetch_error = "X publisher не настроен (нет токенов)."
    else:
        tweet_ids = [str(e.get("tweet_id") or "").strip() for e in events if str(e.get("tweet_id") or "").strip()]
        for i in range(0, len(tweet_ids), 100):
            batch = tweet_ids[i : i + 100]
            if not batch:
                continue
            try:
                chunk = await _run_blocking(publisher.get_posts_metrics, batch)
                if isinstance(chunk, dict):
                    metrics_by_id.update(chunk)
            except Exception as e:
                fetch_error = str(e)
                break

    groups = {
        "A": {
            "posts": 0,
            "with_metrics": 0,
            "impressions": 0,
            "engagement": 0,
            "click_impressions": 0,
            "clicks": 0,
            "hashtags": Counter(),
        },
        "B": {
            "posts": 0,
            "with_metrics": 0,
            "impressions": 0,
            "engagement": 0,
            "click_impressions": 0,
            "clicks": 0,
            "hashtags": Counter(),
        },
    }
    for e in events:
        group_raw = str((e or {}).get("ab_group") or "A").upper()
        hashtag = _normalize_x_hashtag((e or {}).get("hashtag") or "")
        is_b = group_raw.startswith("B")
        key = "B" if is_b else "A"
        grp = groups[key]
        grp["posts"] += 1
        if hashtag:
            grp["hashtags"][hashtag] += 1

        tid = str((e or {}).get("tweet_id") or "").strip()
        metrics_payload = metrics_by_id.get(tid)
        if not isinstance(metrics_payload, dict):
            continue
        m = _extract_x_metrics(metrics_payload)
        impressions = int(m["impressions"])
        engagement = int(m["engagement"])
        grp["with_metrics"] += 1
        grp["impressions"] += impressions
        grp["engagement"] += engagement
        if bool(m["click_available"]) and impressions > 0:
            grp["click_impressions"] += impressions
            grp["clicks"] += int(m["clicks"])

    def _pct(num: int, den: int) -> str:
        if den <= 0:
            return "n/a"
        return f"{(num / den) * 100:.2f}%"

    er_a = _pct(groups["A"]["engagement"], groups["A"]["impressions"])
    er_b = _pct(groups["B"]["engagement"], groups["B"]["impressions"])
    ctr_a = _pct(groups["A"]["clicks"], groups["A"]["click_impressions"])
    ctr_b = _pct(groups["B"]["clicks"], groups["B"]["click_impressions"])
    top_b = ", ".join([f"{tag}×{cnt}" for tag, cnt in groups["B"]["hashtags"].most_common(5)]) or "—"

    lines = [
        f"📈 X A/B report ({days}d)",
        "",
        f"Всего автопостов: {len(events)}",
        f"Метрики получены: {len(metrics_by_id)}/{len(events)}",
        "",
        "Группа A (без хэштега):",
        f"posts={groups['A']['posts']} | with_metrics={groups['A']['with_metrics']}",
        f"ER={er_a} ({groups['A']['engagement']}/{groups['A']['impressions']})",
        f"CTR={ctr_a} ({groups['A']['clicks']}/{groups['A']['click_impressions']})",
        "",
        "Группа B (+1 хэштег):",
        f"posts={groups['B']['posts']} | with_metrics={groups['B']['with_metrics']}",
        f"ER={er_b} ({groups['B']['engagement']}/{groups['B']['impressions']})",
        f"CTR={ctr_b} ({groups['B']['clicks']}/{groups['B']['click_impressions']})",
        f"Top hashtags: {top_b}",
    ]
    if fetch_error:
        lines.extend(["", f"⚠️ Метрики X недоступны: {fetch_error[:220]}"])
    lines.extend(
        [
            "",
            "ER = (likes + replies + reposts + quotes) / impressions",
            "CTR = url_link_clicks / impressions (если X отдаёт organic/non_public метрики)",
        ]
    )
    await update.message.reply_text("\n".join(lines), disable_web_page_preview=True)


async def cmd_emoji_retag(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Ретег logo-эмодзи в уже опубликованных EN/RU постах по keyword map.
    По умолчанию dry-run. Для применения добавьте apply:
      /emoji_retag 30 150 apply
      /emoji_retag apply
    """
    if not update.message:
        return
    if not _is_admin(update.effective_user.id if update.effective_user else None):
        await update.message.reply_text("Доступ только для администраторов.")
        return
    if not APPROVE_LOGO_EMOJI_ENABLED or not APPROVE_LOGO_EMOJI_RULES:
        await update.message.reply_text(
            "Ретег недоступен: включите APPROVE_LOGO_EMOJI_ENABLED=1 и заполните APPROVE_LOGO_EMOJI_MAP."
        )
        return
    if not READY_CHAT_ID and not READY_CHAT_ID_RU:
        await update.message.reply_text("READY_CHAT_ID / READY_CHAT_ID_RU не заданы.")
        return

    days, limit, apply_mode = _parse_emoji_retag_args(list(context.args or []))
    cutoff = time.time() - days * 86400
    posts = await _run_blocking(get_published_posts_since, cutoff)
    posts = sorted(posts, key=lambda p: p.get("published_at") or 0, reverse=True)

    scanned = len(posts)
    skipped_non_target = 0
    skipped_no_message = 0
    skipped_no_fields = 0
    skipped_special = 0
    skipped_no_match = 0
    candidates = []

    for post in posts:
        chat_id_raw = post.get("chat_id")
        try:
            chat_id = int(chat_id_raw or 0)
            message_id = int(post.get("message_id") or 0)
        except Exception:
            skipped_no_message += 1
            continue
        is_target_chat = (
            (READY_CHAT_ID and str(chat_id) == str(READY_CHAT_ID))
            or (READY_CHAT_ID_RU and str(chat_id) == str(READY_CHAT_ID_RU))
        )
        if not is_target_chat:
            skipped_non_target += 1
            continue
        if message_id <= 0:
            skipped_no_message += 1
            continue
        one_liner = re.sub(r"\s+", " ", (post.get("one_liner") or "").strip())
        link = (post.get("link") or "").strip()
        if not one_liner or not link:
            skipped_no_fields += 1
            continue
        if _EMOJI_RETAG_SKIP_RE.search(one_liner):
            skipped_special += 1
            continue
        payload = _build_emoji_retag_payload(post)
        if not payload:
            skipped_no_fields += 1
            continue
        if payload["emoji_id"] == CUSTOM_EMOJI_ID:
            skipped_no_match += 1
            continue
        candidates.append(payload)

    plan_count = len(candidates)
    will_apply = min(plan_count, limit)
    sample_lines = []
    for item in candidates[:8]:
        label = "RU" if item.get("is_ru") else "EN"
        target = item.get("post_url") or f"chat={item['chat_id']} msg={item['message_id']}"
        sample_lines.append(f"• {label} {target} -> emoji {item['emoji_id']}")

    if not apply_mode:
        text = (
            f"🧪 <b>/emoji_retag dry-run</b>\n"
            f"Период: {days} дн. | Лимит apply: {limit}\n\n"
            f"Сканировано записей: <b>{scanned}</b>\n"
            f"Кандидаты с logo-match: <b>{plan_count}</b>\n"
            f"Будет обновлено при apply: <b>{will_apply}</b>\n\n"
            f"Пропуски: non-target={skipped_non_target}, no_message={skipped_no_message}, "
            f"no_fields={skipped_no_fields}, special={skipped_special}, no_match={skipped_no_match}"
        )
        if sample_lines:
            text += "\n\nПримеры:\n" + "\n".join(sample_lines)
        text += "\n\nДля применения: <code>/emoji_retag " + str(days) + " " + str(limit) + " apply</code>"
        await update.message.reply_text(text, parse_mode="HTML", disable_web_page_preview=True)
        return

    await update.message.reply_text(
        f"Запускаю /emoji_retag apply: {will_apply} из {plan_count} (период {days} дн., лимит {limit})…"
    )

    edited_text = 0
    edited_caption = 0
    custom_stripped = 0
    unchanged = 0
    failed = 0
    for item in candidates[:limit]:
        try:
            mode = await _edit_message_text_or_caption(
                context,
                chat_id=int(item["chat_id"]),
                message_id=int(item["message_id"]),
                text=item["text"],
                entities=item["entities"],
                expected_emoji_id=item["emoji_id"],
            )
            if mode == "text":
                edited_text += 1
            elif mode == "caption":
                edited_caption += 1
            elif mode in {"text_no_custom", "caption_no_custom"}:
                custom_stripped += 1
            else:
                unchanged += 1
        except Exception as e:
            failed += 1
            logger.warning(
                "emoji_retag: edit failed chat=%s msg=%s err=%s",
                item.get("chat_id"),
                item.get("message_id"),
                e,
            )

    summary = (
        "✅ <b>/emoji_retag apply завершён</b>\n"
        f"Период: {days} дн. | Лимит: {limit}\n\n"
        f"Найдено кандидатов с logo-match: <b>{plan_count}</b>\n"
        f"Обновлено text: <b>{edited_text}</b>\n"
        f"Обновлено caption: <b>{edited_caption}</b>\n"
        f"Telegram срезал custom emoji: <b>{custom_stripped}</b>\n"
        f"Без изменений: <b>{unchanged}</b>\n"
        f"Ошибки: <b>{failed}</b>\n\n"
        f"Пропуски: non-target={skipped_non_target}, no_message={skipped_no_message}, "
        f"no_fields={skipped_no_fields}, special={skipped_special}, no_match={skipped_no_match}"
    )
    if custom_stripped > 0:
        summary += (
            "\n\n⚠️ API вернул отредактированные сообщения без custom_emoji entity. "
            "Обычно это означает, что для этого канала текущий bot-token не может применить кастомные эмодзи."
        )
    await update.message.reply_text(summary, parse_mode="HTML")
