# -*- coding: utf-8 -*-
"""Backfill / emoji-retag helper functions extracted from bot_helpers."""

import asyncio
import logging
import re
from typing import Optional

import bot_state
from telegram import MessageEntity
from telegram.error import BadRequest
from telegram.ext import ContextTypes

from config import (
    AUTOPUBLISH_SIGNAL_FILTER_ENABLED,
    AUTOPUBLISH_SIGNAL_STRICT,
    AUTOPUBLISH_SIGNAL_TO_MODERATION,
    BACKFILL_MAX_ITEMS_AUTO,
    BACKFILL_MAX_ITEMS_MODERATION,
    GITHUB_AWESOME_READY_CHAT_ID,
    GITHUB_READY_CHAT_ID,
    GITHUB_READY_CHAT_ID_RU,
    MOD_CHAT_ID,
    PROMO_TO_MODERATION,
    READY_CHAT_ID,
    READY_CHAT_ID_RU,
)
from bot_state import (
    BACKFILL_STOP_EVENT,
    _EMOJI_RETAG_SKIP_RE,
    _EN_CHANNEL_HANDLE_LINE,
    _RU_CHANNEL_HANDLE_LINE,
)
from quality_gate import (
    classify_autopublish_signals,
    classify_model,
    classify_x_autopublish_eligibility,
    is_model_duplicate,
    is_promo,
)
from rss import RssItem
from storage import (
    claim_publish,
    finalize_publish_claim,
    is_already_published,
    is_seen,
    mark_model_seen,
    mark_seen_and_store,
    record_quality_audit,
)
from utils import _pub_date_to_ts, _run_blocking, _utf16_len

logger = logging.getLogger("rss-mod-bot")

__all__ = [
    "_is_backfill_changelog_direct_item",
    "_should_backfill_route_to_moderation",
    "_is_backfill_running",
    "_is_backfill_cancel_requested",
    "_backfill_process_one_auto_item",
    "_backfill_record_quality_counts",
    "_backfill_process_mod_items",
    "_run_backfill_job",
    "_parse_emoji_retag_args",
    "_build_emoji_retag_payload",
    "_edit_message_text_or_caption",
]

# ---------------------------------------------------------------------------
# Lazy imports (break circular dependency with bot_helpers)
# ---------------------------------------------------------------------------


def _lazy_autopublish_signal_allowlist():
    from bot_helpers import _autopublish_signal_allowlist as _f
    return _f()


def _lazy_autopublish_signal_source(item):
    from bot_helpers import _autopublish_signal_source as _f
    return _f(item)


def _lazy_is_signal_filter_source_enabled(item):
    from bot_helpers import _is_signal_filter_source_enabled as _f
    return _f(item)


def _lazy_payload_from_item(*args, **kwargs):
    from bot_helpers import _payload_from_item as _f
    return _f(*args, **kwargs)


def _lazy_send_mod_message(*args, **kwargs):
    from bot_helpers import _send_mod_message as _f
    return _f(*args, **kwargs)


def _lazy_send_to_moderation_with_reason(**kwargs):
    from bot_helpers import _send_to_moderation_with_reason as _f
    return _f(**kwargs)


def _lazy_send_rejected_post_audit(*args, **kwargs):
    from bot_helpers import _send_rejected_post_audit as _f
    return _f(*args, **kwargs)


def _lazy_quality_block_payload(*args, **kwargs):
    from bot_helpers import _quality_block_payload as _f
    return _f(*args, **kwargs)


def _lazy_quality_block_callback_key(item):
    from bot_helpers import _quality_block_callback_key as _f
    return _f(item)


def _lazy_publish_item_to_ready_channels(**kwargs):
    from bot_helpers import _publish_item_to_ready_channels as _f
    return _f(**kwargs)


def _lazy_blocked_audit_event(reason_code):
    from bot_helpers import _blocked_audit_event as _f
    return _f(reason_code)


def _lazy_record_quality_count(*args, **kwargs):
    from bot_helpers import _record_quality_count as _f
    return _f(*args, **kwargs)


def _lazy_items_for_moderation_with_stats(*args, **kwargs):
    from bot_helpers import _items_for_moderation_with_stats as _f
    return _f(*args, **kwargs)


def _lazy_items_for_auto_publish_with_stats(*args, **kwargs):
    from bot_helpers import _items_for_auto_publish_with_stats as _f
    return _f(*args, **kwargs)


def _lazy_select_approve_emoji_id(**kwargs):
    from bot_helpers import _select_approve_emoji_id as _f
    return _f(**kwargs)


def _lazy_build_channel_post_url(*args, **kwargs):
    from bot_helpers import _build_channel_post_url as _f
    return _f(*args, **kwargs)


# ---------------------------------------------------------------------------
# Extracted functions
# ---------------------------------------------------------------------------


def _is_backfill_changelog_direct_item(item: Optional[RssItem]) -> bool:
    if item is None:
        return False
    feed_url = (getattr(item, "feed_url", None) or "").strip().lower()
    if feed_url.startswith("github_awesome:"):
        return bool(
            (GITHUB_AWESOME_READY_CHAT_ID or "").strip()
            or (GITHUB_READY_CHAT_ID or "").strip()
        )
    if not (feed_url.startswith("github:") or feed_url.startswith("hf:")):
        return False
    return bool((GITHUB_READY_CHAT_ID or "").strip() or (GITHUB_READY_CHAT_ID_RU or "").strip())


def _should_backfill_route_to_moderation(item: RssItem, mode: str) -> bool:
    if (mode or "default") != "main_to_moderation":
        return False
    return not _is_backfill_changelog_direct_item(item)


def _is_backfill_running() -> bool:
    return bool(bot_state.BACKFILL_TASK and not bot_state.BACKFILL_TASK.done())


def _is_backfill_cancel_requested() -> bool:
    return BACKFILL_STOP_EVENT.is_set()


async def _backfill_process_one_auto_item(
    context: ContextTypes.DEFAULT_TYPE,
    item,
    mode: str,
    counters: dict,
) -> None:
    """Process a single auto-publish item inside backfill. Updates *counters* in place."""
    claimed = await _run_blocking(claim_publish, item.dedupe_key)
    if not claimed:
        counters["auto_skipped"] += 1
        return
    if _is_backfill_cancel_requested():
        await _run_blocking(finalize_publish_claim, item.dedupe_key, False)
        counters["auto_skipped"] += 1
        counters["canceled"] = True
        return
    if await _run_blocking(is_already_published, item.dedupe_key):
        counters["auto_skipped"] += 1
        await _run_blocking(finalize_publish_claim, item.dedupe_key, False)
        return
    if _should_backfill_route_to_moderation(item, mode):
        if not MOD_CHAT_ID:
            logger.warning(
                "backfill mode=%s: MOD_CHAT_ID пуст, fallback на auto publish (%s)",
                mode,
                item.dedupe_key,
            )
        else:
            if await _run_blocking(is_seen, item.dedupe_key):
                counters["mod_skipped"] += 1
            else:
                payload = _lazy_payload_from_item(item, auto_publish=False)
                await _run_blocking(mark_seen_and_store, item.dedupe_key, item.callback_key, payload)
                try:
                    await _lazy_send_mod_message(context, MOD_CHAT_ID, item)
                    counters["mod_sent"] += 1
                except Exception as e:
                    logger.exception(
                        "backfill route->moderation: ошибка отправки %s: %s",
                        item.callback_key,
                        e,
                    )
                    counters["mod_skipped"] += 1
            await _run_blocking(finalize_publish_claim, item.dedupe_key, False)
            return
    model_id = classify_model(item)
    promo_blocked, promo_reasons = is_promo(item)
    if promo_blocked:
        await _run_blocking(
            record_quality_audit, "blocked_promo", ",".join(promo_reasons),
            model_id, item.dedupe_key, "backfill_auto",
        )
        if PROMO_TO_MODERATION:
            await _lazy_send_to_moderation_with_reason(
                context=context, item=item, reason_code="PROMO_BLOCKED",
                reason_text="; ".join(promo_reasons), source="backfill_auto", model_id=model_id,
            )
        else:
            await _lazy_send_rejected_post_audit(
                context,
                _lazy_quality_block_payload(item, "PROMO_BLOCKED", "; ".join(promo_reasons), "backfill_auto", model_id),
                callback_key=_lazy_quality_block_callback_key(item), moderator_user_id=None,
            )
        await _run_blocking(finalize_publish_claim, item.dedupe_key, False)
        counters["auto_blocked"] += 1
        return

    signal_tags = set()
    if AUTOPUBLISH_SIGNAL_FILTER_ENABLED and _lazy_is_signal_filter_source_enabled(item):
        signal_tags, signal_reasons = classify_autopublish_signals(item)
        allowed_signal_tags = _lazy_autopublish_signal_allowlist()
        matched_signal_tags = sorted(signal_tags & allowed_signal_tags)
        should_block_signal = (not matched_signal_tags) and (
            AUTOPUBLISH_SIGNAL_STRICT or bool(signal_tags)
        )
        if should_block_signal:
            reason = (
                f"source={_lazy_autopublish_signal_source(item)} "
                f"signals={','.join(sorted(signal_tags)) or '-'} "
                f"allow={','.join(sorted(allowed_signal_tags))}"
            )
            if signal_reasons:
                reason = f"{reason} ({'; '.join(signal_reasons)})"
            await _run_blocking(
                record_quality_audit, "blocked_signal", reason,
                model_id, item.dedupe_key, "backfill_auto",
            )
            if AUTOPUBLISH_SIGNAL_TO_MODERATION:
                await _lazy_send_to_moderation_with_reason(
                    context=context, item=item, reason_code="SIGNAL_FILTER_BLOCKED",
                    reason_text=reason, source="backfill_auto", model_id=model_id,
                )
            else:
                await _lazy_send_rejected_post_audit(
                    context,
                    _lazy_quality_block_payload(item, "SIGNAL_FILTER_BLOCKED", reason, "backfill_auto", model_id),
                    callback_key=_lazy_quality_block_callback_key(item), moderator_user_id=None,
                )
            await _run_blocking(finalize_publish_claim, item.dedupe_key, False)
            counters["auto_blocked"] += 1
            return

    if _lazy_autopublish_signal_source(item) == "x":
        x_ok, x_reason = classify_x_autopublish_eligibility(item, signal_tags=(signal_tags or None))
        if not x_ok:
            reason = f"source=x gate={x_reason} signals={','.join(sorted(signal_tags)) or '-'}"
            await _run_blocking(
                record_quality_audit, "blocked_signal", reason,
                model_id, item.dedupe_key, "backfill_auto",
            )
            await _lazy_send_rejected_post_audit(
                context,
                _lazy_quality_block_payload(item, "X_QUALITY_BLOCKED", reason, "backfill_auto", model_id),
                callback_key=_lazy_quality_block_callback_key(item), moderator_user_id=None,
            )
            await _run_blocking(finalize_publish_claim, item.dedupe_key, False)
            counters["auto_blocked"] += 1
            return

    is_dup, dup_reason, dedupe_meta = is_model_duplicate(item, model_id)
    if is_dup:
        await _run_blocking(
            record_quality_audit, "blocked_duplicate", dup_reason,
            model_id, item.dedupe_key, "backfill_auto",
        )
        await _lazy_send_to_moderation_with_reason(
            context=context, item=item, reason_code="MODEL_DUPLICATE_BLOCKED",
            reason_text=dup_reason, source="backfill_auto", model_id=model_id,
        )
        await _run_blocking(finalize_publish_claim, item.dedupe_key, False)
        counters["auto_blocked"] += 1
        return
    try:
        result = await _lazy_publish_item_to_ready_channels(
            context=context, item=item, model_id=model_id, source="backfill_auto",
        )
        if result.status == "published":
            await _run_blocking(
                mark_model_seen,
                model_id,
                dedupe_meta.get("link_key", ""),
                dedupe_meta.get("title_fp", ""),
                dedupe_meta.get("extra_title_fps", []),
            )
            await _run_blocking(record_quality_audit, "published_ok", "", model_id, item.dedupe_key, "backfill_auto")
            await _run_blocking(finalize_publish_claim, item.dedupe_key, True)
            counters["auto_published"] += 1
        else:
            event_name = _lazy_blocked_audit_event(result.reason_code)
            await _run_blocking(
                record_quality_audit, event_name,
                result.reason_text or result.reason_code,
                model_id, item.dedupe_key, "backfill_auto",
            )
            await _run_blocking(finalize_publish_claim, item.dedupe_key, False)
            counters["auto_blocked"] += 1
    except Exception as e:
        await _run_blocking(finalize_publish_claim, item.dedupe_key, False)
        logger.exception("backfill auto: ошибка публикации %s: %s", item.dedupe_key, e)
        counters["auto_skipped"] += 1


async def _backfill_record_quality_counts(
    counters: dict,
    auto_source_stats: dict,
    mod_source_stats: dict,
) -> None:
    """Record quality audit counts from backfill run."""
    await _lazy_record_quality_count("backfill_auto_published", counters.get("auto_published", 0), source="backfill")
    await _lazy_record_quality_count("backfill_auto_skipped", counters.get("auto_skipped", 0) + counters.get("auto_blocked", 0), source="backfill")
    for key in (
        "dropped_auto_age", "parser_dropped_allowlist", "parser_dropped_source_date_missing",
        "parser_dropped_source_date_budget", "parser_source_date_checks",
        "parser_dropped_age", "parser_dropped_limit",
        "websites_dropped_source_date_missing", "websites_dropped_source_date_old",
    ):
        await _lazy_record_quality_count(key, auto_source_stats.get(key, 0), source="backfill")
    await _lazy_record_quality_count("backfill_mod_sent", counters.get("mod_sent", 0), source="backfill")
    await _lazy_record_quality_count("backfill_mod_skipped", counters.get("mod_skipped", 0), source="backfill")
    await _lazy_record_quality_count("dropped_mod_age_common", mod_source_stats.get("dropped_mod_age_common", 0), source="backfill")
    await _lazy_record_quality_count("dropped_mod_age_reddit", mod_source_stats.get("dropped_mod_age_reddit", 0), source="backfill")


async def _backfill_process_mod_items(
    context: ContextTypes.DEFAULT_TYPE,
    days: int,
    counters: dict,
) -> dict:
    """Process moderation items during backfill. Returns mod_source_stats."""
    mod_source_stats = {"dropped_mod_age_common": 0, "dropped_mod_age_reddit": 0}
    mod_items, mod_source_stats = await _run_blocking(_lazy_items_for_moderation_with_stats, days, days)
    mod_items = sorted(mod_items, key=lambda x: _pub_date_to_ts(x.pub_date), reverse=True)[:BACKFILL_MAX_ITEMS_MODERATION]
    mod_items = sorted(mod_items, key=lambda x: _pub_date_to_ts(x.pub_date), reverse=False)
    for item in mod_items:
        if _is_backfill_cancel_requested():
            counters["canceled"] = True
            break
        if await _run_blocking(is_seen, item.dedupe_key):
            counters["mod_skipped"] += 1
            continue
        payload = _lazy_payload_from_item(item, auto_publish=False)
        await _run_blocking(mark_seen_and_store, item.dedupe_key, item.callback_key, payload)
        try:
            await _lazy_send_mod_message(context, MOD_CHAT_ID, item)
            counters["mod_sent"] += 1
        except Exception as e:
            logger.exception("backfill moderation: ошибка отправки %s: %s", item.callback_key, e)
            counters["mod_skipped"] += 1
    return mod_source_stats


async def _run_backfill_job(
    context: ContextTypes.DEFAULT_TYPE,
    *,
    origin_chat_id: int,
    days: int,
    mode: str = "default",
) -> None:
    counters = {
        "auto_published": 0, "auto_skipped": 0, "auto_blocked": 0,
        "mod_sent": 0, "mod_skipped": 0, "canceled": False,
    }
    auto_source_stats = {
        "dropped_auto_age": 0, "parser_dropped_allowlist": 0,
        "parser_dropped_source_date_missing": 0, "parser_dropped_source_date_budget": 0,
        "parser_source_date_checks": 0, "parser_dropped_age": 0, "parser_dropped_limit": 0,
        "websites_dropped_source_date_missing": 0, "websites_dropped_source_date_old": 0,
    }
    mod_source_stats = {"dropped_mod_age_common": 0, "dropped_mod_age_reddit": 0}

    try:
        auto_items, auto_source_stats = await _run_blocking(_lazy_items_for_auto_publish_with_stats, days)
        auto_items = sorted(auto_items, key=lambda x: _pub_date_to_ts(x.pub_date), reverse=True)[:BACKFILL_MAX_ITEMS_AUTO]
        auto_items = sorted(auto_items, key=lambda x: _pub_date_to_ts(x.pub_date), reverse=False)
        for item in auto_items:
            if _is_backfill_cancel_requested():
                counters["canceled"] = True
                break
            await _backfill_process_one_auto_item(context, item, mode, counters)
            if counters["canceled"]:
                break

        if MOD_CHAT_ID and not counters["canceled"]:
            mod_source_stats = await _backfill_process_mod_items(context, days, counters)

        await _backfill_record_quality_counts(counters, auto_source_stats, mod_source_stats)

        status_mark = "⏹ Остановлен" if counters["canceled"] else "✅ Backfill завершён"
        await context.bot.send_message(
            chat_id=origin_chat_id,
            text=(
                f"{status_mark} ({days}d).\n\n"
                f"Auto: published={counters['auto_published']}, blocked={counters['auto_blocked']}, skipped={counters['auto_skipped']}, dropped_age={auto_source_stats.get('dropped_auto_age', 0)}, "
                f"parser_no_date={auto_source_stats.get('parser_dropped_source_date_missing', 0)}, "
                f"websites_no_date={auto_source_stats.get('websites_dropped_source_date_missing', 0)}, "
                f"websites_old={auto_source_stats.get('websites_dropped_source_date_old', 0)}\n"
                f"Moderation: sent={counters['mod_sent']}, skipped={counters['mod_skipped']}, "
                f"dropped_age_common={mod_source_stats.get('dropped_mod_age_common', 0)}, "
                f"dropped_age_reddit={mod_source_stats.get('dropped_mod_age_reddit', 0)}"
            ),
            disable_web_page_preview=True,
        )
    except Exception as e:
        logger.exception("backfill job failed: %s", e)
        try:
            await context.bot.send_message(
                chat_id=origin_chat_id,
                text=f"❌ Backfill упал с ошибкой: {e}",
            )
        except Exception:
            logger.exception("backfill job: не удалось отправить сообщение об ошибке")
    finally:
        BACKFILL_STOP_EVENT.clear()
        bot_state.BACKFILL_STARTED_AT_TS = 0.0
        bot_state.BACKFILL_STARTED_DAYS = 0
        if bot_state.BACKFILL_TASK is asyncio.current_task():
            bot_state.BACKFILL_TASK = None


def _parse_emoji_retag_args(args: list) -> tuple[int, int, bool]:
    """Args: [days] [limit] [apply|run|commit] or limit=N."""
    days = 30
    limit = 200
    apply_mode = False
    nums = []
    for raw in args or []:
        token = str(raw or "").strip().lower()
        if not token:
            continue
        if token in {"apply", "run", "commit", "yes"}:
            apply_mode = True
            continue
        if token.startswith("limit="):
            v = token.split("=", 1)[1].strip()
            if v.isdigit():
                limit = min(max(1, int(v)), 500)
            continue
        if token.isdigit():
            nums.append(int(token))
    if nums:
        days = min(max(1, nums[0]), 3650)
    if len(nums) > 1:
        limit = min(max(1, nums[1]), 500)
    return days, limit, apply_mode


def _build_emoji_retag_payload(post: dict) -> Optional[dict]:
    """Подготовить canonical-текст поста и entities для ретега эмодзи."""
    try:
        chat_id = int(post.get("chat_id") or 0)
        message_id = int(post.get("message_id") or 0)
    except Exception:
        return None
    is_en = bool(READY_CHAT_ID and str(chat_id) == str(READY_CHAT_ID))
    is_ru = bool(READY_CHAT_ID_RU and str(chat_id) == str(READY_CHAT_ID_RU))
    if not (is_en or is_ru):
        return None
    if message_id <= 0:
        return None

    one_liner = re.sub(r"\s+", " ", (post.get("one_liner") or "").strip())
    link = (post.get("link") or "").strip()
    if not one_liner or not link:
        return None
    if _EMOJI_RETAG_SKIP_RE.search(one_liner):
        return None

    link_word = "ссылка" if is_ru else "link"
    channel_handle = _RU_CHANNEL_HANDLE_LINE if is_ru else _EN_CHANNEL_HANDLE_LINE
    line1 = f"🦞 {one_liner} — {link_word}"
    text = f"{line1}\n\n{channel_handle}"
    emoji_id = _lazy_select_approve_emoji_id(
        title=one_liner,
        link=link,
        description="",
        one_liner_en=one_liner if is_en else "",
        one_liner_ru=one_liner if is_ru else "",
    )
    emoji_utf16_len = _utf16_len("🦞")
    link_offset = _utf16_len(line1) - _utf16_len(link_word)
    link_length = _utf16_len(link_word)
    entities = [
        MessageEntity(
            type="custom_emoji",
            offset=0,
            length=emoji_utf16_len,
            custom_emoji_id=emoji_id,
        ),
        MessageEntity(
            type=MessageEntity.TEXT_LINK,
            offset=link_offset,
            length=link_length,
            url=link,
        ),
    ]
    post_url = (post.get("post_url") or "").strip()
    if not post_url:
        post_url = _lazy_build_channel_post_url(chat_id, message_id, (post.get("chat_username") or "").strip())
    return {
        "chat_id": chat_id,
        "message_id": message_id,
        "is_ru": is_ru,
        "text": text,
        "entities": entities,
        "emoji_id": emoji_id,
        "post_url": post_url,
    }


async def _edit_message_text_or_caption(
    context: ContextTypes.DEFAULT_TYPE,
    *,
    chat_id: int,
    message_id: int,
    text: str,
    entities: list,
    expected_emoji_id: str = "",
) -> str:
    """Вернуть режим: text/caption/unchanged."""
    def _has_expected_custom(edited_msg) -> bool:
        expected = (expected_emoji_id or "").strip()
        if not expected:
            return True
        msg_entities = getattr(edited_msg, "entities", None)
        cap_entities = getattr(edited_msg, "caption_entities", None)
        if msg_entities is None and cap_entities is None:
            return True
        all_entities = list(msg_entities or []) + list(cap_entities or [])
        for ent in all_entities:
            if str(getattr(ent, "type", "") or "").lower() != "custom_emoji":
                continue
            if str(getattr(ent, "custom_emoji_id", "") or "").strip() == expected:
                return True
        return False

    try:
        edited = await context.bot.edit_message_text(
            chat_id=chat_id,
            message_id=message_id,
            text=text,
            entities=entities,
            disable_web_page_preview=True,
        )
        if not _has_expected_custom(edited):
            return "text_no_custom"
        return "text"
    except BadRequest as e_text:
        err_text = str(e_text).lower()
        if "message is not modified" in err_text:
            return "unchanged"
        if len(text) > 1024:
            raise
        try:
            edited = await context.bot.edit_message_caption(
                chat_id=chat_id,
                message_id=message_id,
                caption=text,
                caption_entities=entities,
            )
            if not _has_expected_custom(edited):
                return "caption_no_custom"
            return "caption"
        except BadRequest as e_caption:
            if "message is not modified" in str(e_caption).lower():
                return "unchanged"
            raise RuntimeError(f"text_edit={e_text}; caption_edit={e_caption}")
