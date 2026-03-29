# -*- coding: utf-8 -*-
"""Callback query handler – Approve / Reject / Telegraph actions."""
import logging
import time

from telegram import Update
from telegram.ext import ContextTypes

from bot_state import _EN_CHANNEL_HANDLE_LINE, _RU_CHANNEL_HANDLE_LINE, _is_admin, CUSTOM_EMOJI_ID
from bot_helpers import (
    _apply_ru_telegraph_to_post,
    _autopublish_signal_allowlist,
    _autopublish_signal_source,
    _blocked_audit_event,
    _build_ready_texts,
    _enrich_x_item_media,
    _extract_photo_file_id,
    _extract_video_file_id,
    _fetch_article_text_for_item,
    _is_llm_gate_target_item,
    _is_signal_filter_source_enabled,
    _item_from_payload,
    _llm_gate_decision,
    _maybe_autopost_to_x_from_publish_result,
    _maybe_build_ru_telegraph_link,
    _maybe_publish_ru_telegraph_blog_post,
    _maybe_send_translation_alert,
    _prepare_oneliner_inputs_for_item,
    _publish_ready_en_ru,
    _quality_block_callback_key,
    _quality_block_payload,
    _resolve_ready_targets_for_item,
    _resolve_topic_redirect_urls_for_publish,
    _ru_telegraph_control_markup,
    _run_blocking,
    _save_release_merge_anchor,
    _send_rejected_post_audit,
    _send_photo_with_retry,
    _send_ru_telegraph_button_to_chat,
    _send_ru_text_with_optional_media,
    _send_to_moderation_with_reason,
    _send_video_with_fallbacks,
    _is_topic_duplicate_hard_block,
    _merge_topic_history_row,
    _topic_duplicate_reason,
    _topic_tokens_for_item,
    _topic_tokens_for_published_post,
)
from config import (
    AUTOPUBLISH_SIGNAL_FILTER_ENABLED,
    AUTOPUBLISH_SIGNAL_STRICT,
    AUTOPUBLISH_SIGNAL_TO_MODERATION,
    LLM_GATE_DUPLICATE_ENABLED,
    LLM_GATE_ENABLED,
    LLM_GATE_MAX_HISTORY_ITEMS,
    LLM_GATE_WINDOW_DAYS,
    LLM_RETRY_ATTEMPTS,
    LLM_RETRY_BACKOFF_SECONDS,
    PENDING_MAX_AGE_DAYS,
    PUBLISH_PAIR_MODE,
    RU_TELEGRAPH_AUTOPUBLISH_ENABLED,
    RU_TELEGRAPH_REWRITE_ENABLED,
    RU_TRANSLATION_REQUIRED,
    TOPIC_DUPLICATE_ANCHOR_WINDOW_MINUTES,
    TOPIC_DUPLICATE_GUARD_ENABLED,
    TOPIC_DUPLICATE_MAX_HISTORY_ITEMS,
    TOPIC_DUPLICATE_WINDOW_MINUTES,
)
from llm import generate_oneliner, generate_oneliner_ru_strict
from llm_gate import embed_text, semantic_text_from_item, semantic_text_from_post
from publish_orchestrator import publish_pair_strict
from quality_gate import (
    classify_autopublish_signals,
    classify_model,
    classify_x_autopublish_eligibility,
    is_model_duplicate,
    is_promo,
    model_channel_for,
)
from reddit_parser import is_reddit_meme_item
from rss import _normalize_link_for_dedupe
from storage import (
    get_pending_stats,
    get_published_posts_since,
    get_semantic_index_since,
    is_already_published,
    mark_model_seen,
    pop_pending,
    record_quality_audit,
    record_translation_failure,
    restore_pending,
    save_published_post,
    upsert_semantic_index_entry,
)

logger = logging.getLogger("rss-mod-bot")


async def callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query or not query.data:
        return
    if not _is_admin(query.from_user.id if query.from_user else None):
        await query.answer("Только для администраторов.", show_alert=True)
        return
    raw = query.data.strip()
    parts = raw.split("::", 1)
    action = (parts[0] or "").upper()
    callback_key = (parts[1] if len(parts) > 1 else "").strip()
    if action in {"APPROVE", "REJECT", "TGHRU", "TGHRU_APPLY"} and not callback_key:
        await query.answer("Некорректный callback payload.", show_alert=True)
        return
    if action == "REJECT":
        payload = await _run_blocking(pop_pending, callback_key)
        if payload:
            await _send_rejected_post_audit(
                context,
                payload,
                callback_key=callback_key,
                moderator_user_id=(query.from_user.id if query.from_user else None),
            )
        await query.edit_message_reply_markup(reply_markup=None)
        await query.answer("Отклонено")
        return
    if action == "TGHRU":
        payload = await _run_blocking(pop_pending, callback_key)
        if not payload:
            await query.answer("Кнопка уже обработана или устарела.", show_alert=True)
            return
        if (payload.get("kind") or "").strip() != "ru_telegraph":
            await query.answer("Некорректный payload кнопки.", show_alert=True)
            return

        item = _item_from_payload(payload, callback_key=callback_key)
        title = payload.get("title", "")
        link = payload.get("link", "")
        description = payload.get("description", "")
        one_liner_ru = (payload.get("one_liner_ru") or "").strip()

        article_text = await _run_blocking(_fetch_article_text_for_item, item, link, 6000, description)
        telegraph_url = await _maybe_build_ru_telegraph_link(
            item=item,
            title=title,
            link=link,
            description=description,
            article_text=article_text,
            one_liner_ru=one_liner_ru,
        )
        if not telegraph_url:
            await _run_blocking(restore_pending, callback_key, payload)
            await query.answer("Не удалось создать Telegraph-статью.", show_alert=True)
            return

        payload["telegraph_url"] = telegraph_url
        await _run_blocking(restore_pending, callback_key, payload)
        try:
            await query.edit_message_reply_markup(
                reply_markup=_ru_telegraph_control_markup(callback_key, telegraph_url),
            )
        except Exception as e:
            logger.warning("TGHRU: failed to replace control button callback_key=%s err=%s", callback_key, e)
        await query.answer("Готово: Telegraph-статья готова.", show_alert=True)
        return
    if action == "TGHRU_APPLY":
        payload = await _run_blocking(pop_pending, callback_key)
        if not payload:
            await query.answer("Кнопка уже обработана или устарела.", show_alert=True)
            return
        if (payload.get("kind") or "").strip() != "ru_telegraph":
            await query.answer("Некорректный payload кнопки.", show_alert=True)
            return
        telegraph_url = (payload.get("telegraph_url") or "").strip()
        if not telegraph_url:
            await _run_blocking(restore_pending, callback_key, payload)
            await query.answer("Сначала нажми «Перевести статью».", show_alert=True)
            return

        ok, err_text, updated_text = await _apply_ru_telegraph_to_post(context, payload)
        if not ok:
            await _run_blocking(restore_pending, callback_key, payload)
            await query.answer(f"Не удалось обновить RU пост: {err_text}", show_alert=True)
            return
        payload["ru_post_text"] = updated_text
        await _run_blocking(restore_pending, callback_key, payload)
        try:
            await query.edit_message_reply_markup(
                reply_markup=_ru_telegraph_control_markup(callback_key, telegraph_url),
            )
        except Exception as e:
            logger.warning("TGHRU_APPLY: failed to refresh control button callback_key=%s err=%s", callback_key, e)
        await query.answer("Готово: в пост добавлено «— подробнее».", show_alert=True)
        return
    if action != "APPROVE":
        await query.answer()
        return

    payload = await _run_blocking(pop_pending, callback_key)
    if not payload:
        stats = await _run_blocking(get_pending_stats, PENDING_MAX_AGE_DAYS)
        logger.warning(
            "APPROVE missing pending: callback_key=%s pending_total=%s pending_old=%s",
            callback_key,
            stats.get("pending_total", 0),
            stats.get("pending_old", 0),
        )
        await query.answer("Кандидат не найден или уже обработан.", show_alert=True)
        return

    title = payload.get("title", "")
    link = payload.get("link", "")
    description = payload.get("description", "")
    media_url = payload.get("media_url")
    media_urls = list(payload.get("media_urls") or [])
    video_url = payload.get("video_url")
    item = _item_from_payload(payload, callback_key=callback_key)
    item = await _run_blocking(_enrich_x_item_media, item)
    media_url = getattr(item, "media_url", None)
    media_urls = list(getattr(item, "media_urls", None) or [])
    video_url = getattr(item, "video_url", None)
    # blocked-by-quality кандидаты всегда идут в ручной approve в личку (без каналов)
    quality_reason_code = (payload.get("quality_reason_code") or "").strip()
    auto_publish = bool(payload.get("auto_publish", False)) and not bool(quality_reason_code)
    user_chat_id = query.from_user.id if query.from_user else None

    if auto_publish:
        dedupe_key = payload.get("dedupe_key") or (_normalize_link_for_dedupe(link) if link else "")
        model_id = classify_model(item)
        target_chat_id, target_chat_id_ru = _resolve_ready_targets_for_item(item)

        if dedupe_key and await _run_blocking(is_already_published, dedupe_key):
            try:
                await query.edit_message_reply_markup(reply_markup=None)
            except Exception:
                pass
            await query.answer("Уже опубликовано ранее.", show_alert=True)
            return

        quality_bypass = bool(payload.get("quality_bypass"))

        promo_blocked, promo_reasons = is_promo(item)
        if promo_blocked and not quality_bypass:
            logger.info("PROMO_BLOCKED dedupe=%s model=%s reasons=%s", dedupe_key, model_id, promo_reasons)
            await _run_blocking(
                record_quality_audit,
                "blocked_promo",
                ",".join(promo_reasons),
                model_id,
                dedupe_key,
                "approve_auto",
            )
            await _send_to_moderation_with_reason(
                context=context,
                item=item,
                reason_code="PROMO_BLOCKED",
                reason_text="; ".join(promo_reasons),
                source="approve_auto",
                model_id=model_id,
            )
            try:
                await query.edit_message_reply_markup(reply_markup=None)
            except Exception:
                pass
            await query.answer("Заблокировано quality gate (promo).", show_alert=True)
            return

        signal_tags: set[str] = set()
        if (
            AUTOPUBLISH_SIGNAL_FILTER_ENABLED
            and _is_signal_filter_source_enabled(item)
            and not quality_bypass
        ):
            signal_tags, signal_reasons = classify_autopublish_signals(item)
            allowed_signal_tags = _autopublish_signal_allowlist()
            matched_signal_tags = sorted(signal_tags & allowed_signal_tags)
            should_block_signal = (not matched_signal_tags) and (
                AUTOPUBLISH_SIGNAL_STRICT or bool(signal_tags)
            )
            if should_block_signal:
                reason = (
                    f"source={_autopublish_signal_source(item)} "
                    f"signals={','.join(sorted(signal_tags)) or '-'} "
                    f"allow={','.join(sorted(allowed_signal_tags))}"
                )
                if signal_reasons:
                    reason = f"{reason} ({'; '.join(signal_reasons)})"
                logger.info(
                    "SIGNAL_FILTER_BLOCKED dedupe=%s model=%s reason=%s",
                    dedupe_key,
                    model_id,
                    reason,
                )
                await _run_blocking(
                    record_quality_audit,
                    "blocked_signal",
                    reason,
                    model_id,
                    dedupe_key,
                    "approve_auto",
                )
                if AUTOPUBLISH_SIGNAL_TO_MODERATION:
                    await _send_to_moderation_with_reason(
                        context=context,
                        item=item,
                        reason_code="SIGNAL_FILTER_BLOCKED",
                        reason_text=reason,
                        source="approve_auto",
                        model_id=model_id,
                    )
                else:
                    await _send_rejected_post_audit(
                        context,
                        _quality_block_payload(
                            item,
                            "SIGNAL_FILTER_BLOCKED",
                            reason,
                            "approve_auto",
                            model_id,
                        ),
                        callback_key=_quality_block_callback_key(item),
                        moderator_user_id=None,
                    )
                try:
                    await query.edit_message_reply_markup(reply_markup=None)
                except Exception:
                    pass
                await query.answer("Заблокировано quality gate (signal).", show_alert=True)
                return

        if (not quality_bypass) and _autopublish_signal_source(item) == "x":
            x_ok, x_reason = classify_x_autopublish_eligibility(
                item,
                signal_tags=(signal_tags or None),
            )
            if not x_ok:
                reason = (
                    f"source=x gate={x_reason} "
                    f"signals={','.join(sorted(signal_tags)) or '-'}"
                )
                logger.info(
                    "X_QUALITY_BLOCKED dedupe=%s model=%s reason=%s",
                    dedupe_key,
                    model_id,
                    reason,
                )
                await _run_blocking(
                    record_quality_audit,
                    "blocked_signal",
                    reason,
                    model_id,
                    dedupe_key,
                    "approve_auto",
                )
                await _send_rejected_post_audit(
                    context,
                    _quality_block_payload(
                        item,
                        "X_QUALITY_BLOCKED",
                        reason,
                        "approve_auto",
                        model_id,
                    ),
                    callback_key=_quality_block_callback_key(item),
                    moderator_user_id=None,
                )
                try:
                    await query.edit_message_reply_markup(reply_markup=None)
                except Exception:
                    pass
                await query.answer("Заблокировано quality gate (x).", show_alert=True)
                return

        is_dup, dup_reason, dedupe_meta = is_model_duplicate(item, model_id)
        if is_dup and not quality_bypass:
            logger.info("MODEL_DUPLICATE_BLOCKED dedupe=%s model=%s reason=%s", dedupe_key, model_id, dup_reason)
            await _run_blocking(
                record_quality_audit,
                "blocked_duplicate",
                dup_reason,
                model_id,
                dedupe_key,
                "approve_auto",
            )
            await _send_to_moderation_with_reason(
                context=context,
                item=item,
                reason_code="MODEL_DUPLICATE_BLOCKED",
                reason_text=dup_reason,
                source="approve_auto",
                model_id=model_id,
            )
            try:
                await query.edit_message_reply_markup(reply_markup=None)
            except Exception:
                pass
            await query.answer("Заблокировано quality gate (duplicate).", show_alert=True)
            return

        if TOPIC_DUPLICATE_GUARD_ENABLED and not quality_bypass:
            target_chat_ids: set[int] = set()
            for raw_chat_id in (target_chat_id, target_chat_id_ru):
                try:
                    chat_id_int = int(raw_chat_id or 0)
                except Exception:
                    chat_id_int = 0
                if chat_id_int:
                    target_chat_ids.add(chat_id_int)
            if target_chat_ids:
                topic_window_base = max(10, int(TOPIC_DUPLICATE_WINDOW_MINUTES))
                topic_window_anchor = max(
                    topic_window_base,
                    int(TOPIC_DUPLICATE_ANCHOR_WINDOW_MINUTES),
                )
                topic_cutoff_ts = time.time() - topic_window_anchor * 60
                recent_published_posts = await _run_blocking(
                    get_published_posts_since,
                    topic_cutoff_ts,
                )
                topic_history = []
                for row in recent_published_posts:
                    if not isinstance(row, dict):
                        continue
                    try:
                        row_chat_id = int(row.get("chat_id") or 0)
                    except Exception:
                        continue
                    if row_chat_id not in target_chat_ids:
                        continue
                    row_link = (row.get("link") or "").strip()
                    tks = _topic_tokens_for_published_post(row)
                    if not tks:
                        continue
                    _merge_topic_history_row(
                        topic_history,
                        tokens=tks,
                        link=row_link,
                        title=(row.get("one_liner") or row.get("title") or "").strip(),
                        ts=float(row.get("published_at") or 0.0),
                    )
                if len(topic_history) > max(20, int(TOPIC_DUPLICATE_MAX_HISTORY_ITEMS)):
                    topic_history = topic_history[-int(TOPIC_DUPLICATE_MAX_HISTORY_ITEMS):]
                topic_dup, topic_reason = _topic_duplicate_reason(
                    _topic_tokens_for_item(item),
                    link,
                    topic_history,
                )
                if topic_dup:
                    audit_event = (
                        "blocked_duplicate"
                        if _is_topic_duplicate_hard_block(topic_reason)
                        else "soft_duplicate"
                    )
                    await _run_blocking(
                        record_quality_audit,
                        audit_event,
                        topic_reason,
                        model_id,
                        dedupe_key,
                        "approve_auto",
                    )
                    if _is_topic_duplicate_hard_block(topic_reason):
                        await _send_to_moderation_with_reason(
                            context=context,
                            item=item,
                            reason_code="TOPIC_DUPLICATE_BLOCKED",
                            reason_text=topic_reason,
                            source="approve_auto",
                            model_id=model_id,
                        )
                        try:
                            await query.edit_message_reply_markup(reply_markup=None)
                        except Exception:
                            pass
                        await query.answer(
                            "Заблокировано quality gate (topic duplicate).",
                            show_alert=True,
                        )
                        return

        if not quality_bypass:
            semantic_history = []
            if LLM_GATE_ENABLED and LLM_GATE_DUPLICATE_ENABLED and _is_llm_gate_target_item(item):
                cutoff_ts = time.time() - max(1, LLM_GATE_WINDOW_DAYS) * 86400
                semantic_history = await _run_blocking(
                    get_semantic_index_since,
                    cutoff_ts,
                    LLM_GATE_MAX_HISTORY_ITEMS,
                )
            llm_blocked, llm_reason_code, llm_reason_text, _emb, semantic_history = await _llm_gate_decision(
                item,
                semantic_history,
            )
            if llm_blocked:
                await _run_blocking(
                    record_quality_audit,
                    _blocked_audit_event(llm_reason_code),
                    llm_reason_text,
                    model_id,
                    dedupe_key,
                    "approve_auto",
                )
                await _send_to_moderation_with_reason(
                    context=context,
                    item=item,
                    reason_code=llm_reason_code,
                    reason_text=llm_reason_text,
                    source="approve_auto",
                    model_id=model_id,
                )
                try:
                    await query.edit_message_reply_markup(reply_markup=None)
                except Exception:
                    pass
                alert_text = "Заблокировано quality gate."
                if llm_reason_code == "AI_RELEVANCE_BLOCKED":
                    alert_text = "Заблокировано: нерелевантно ИИ."
                await query.answer(alert_text, show_alert=True)
                return

        async def _on_ru_fail_to_moderation(reason_code: str, reason_text: str, source: str) -> None:
            await _send_to_moderation_with_reason(
                context=context,
                item=item,
                reason_code=reason_code,
                reason_text=reason_text,
                source=source,
                model_id=model_id,
            )

        ru_telegraph_for_targets = False
        redirect_url_en = ""
        redirect_url_ru = ""

        async def _build_ready_texts_for_approve(**kwargs):
            return await _build_ready_texts(
                **kwargs,
                use_logo_emoji=True,
                redirect_url_en=redirect_url_en,
                redirect_url_ru=redirect_url_ru,
                use_ru_telegraph=ru_telegraph_for_targets,
            )

        def _fetch_article_text_for_approve(link: str, max_chars: int, description: str) -> str:
            return _fetch_article_text_for_item(item, link, max_chars, description)

        def _generate_oneliner_for_approve(title: str, link: str, description: str, article_text: str) -> str:
            prepared_desc, prepared_article_text, style_hint = _prepare_oneliner_inputs_for_item(
                item,
                title,
                description,
                article_text,
            )
            return generate_oneliner(title, link, prepared_desc, prepared_article_text, style_hint)

        try:
            ru_telegraph_for_targets = bool(
                RU_TELEGRAPH_REWRITE_ENABLED and RU_TELEGRAPH_AUTOPUBLISH_ENABLED and target_chat_id_ru
            )
            redirect_url_en, redirect_url_ru = await _resolve_topic_redirect_urls_for_publish(
                item,
                target_chat_id,
                target_chat_id_ru,
            )
            ru_required_for_item = bool(RU_TRANSLATION_REQUIRED and target_chat_id_ru)
            result = await publish_pair_strict(
                context=context,
                item=item,
                run_blocking=_run_blocking,
                fetch_article_text_fn=_fetch_article_text_for_approve,
                generate_oneliner_fn=_generate_oneliner_for_approve,
                generate_oneliner_ru_strict_fn=generate_oneliner_ru_strict,
                build_ready_texts_fn=_build_ready_texts_for_approve,
                publish_ready_en_ru_fn=_publish_ready_en_ru,
                save_published_post_fn=save_published_post,
                send_to_moderation_fn=_on_ru_fail_to_moderation,
                record_translation_failure_fn=record_translation_failure,
                ready_chat_id=target_chat_id,
                ready_chat_id_ru=target_chat_id_ru,
                model_channel=model_channel_for(model_id),
                is_promo_after_oneliner_fn=(None if quality_bypass else is_promo),
                publish_pair_mode=PUBLISH_PAIR_MODE,
                ru_translation_required=ru_required_for_item,
                llm_retry_attempts=LLM_RETRY_ATTEMPTS,
                llm_retry_backoff_seconds=LLM_RETRY_BACKOFF_SECONDS,
                logger=logger,
                source="approve_auto",
            )
            if result.status == "published":
                await _run_blocking(
                    mark_model_seen,
                    model_id,
                    dedupe_meta.get("link_key", ""),
                    dedupe_meta.get("title_fp", ""),
                    dedupe_meta.get("extra_title_fps", []),
                )
                await _run_blocking(
                    record_quality_audit,
                    "published_ok",
                    "",
                    model_id,
                    dedupe_key,
                    "approve_auto",
                )
                await _save_release_merge_anchor(
                    item,
                    model_id=model_id,
                    source="approve_auto",
                    one_liner_en=result.one_liner,
                    one_liner_ru=result.one_liner_ru,
                    publish_refs=result.publish_refs,
                )
                await _maybe_autopost_to_x_from_publish_result(
                    item,
                    result,
                    source="approve_auto",
                )
                if ru_telegraph_for_targets:
                    await _maybe_publish_ru_telegraph_blog_post(
                        context,
                        item,
                        source="approve_auto",
                    )
                if _is_llm_gate_target_item(item) and LLM_GATE_DUPLICATE_ENABLED:
                    semantic_text = semantic_text_from_post(result.one_liner, item.link)
                    if not semantic_text:
                        semantic_text = semantic_text_from_item(item)
                    emb = await _run_blocking(embed_text, semantic_text)
                    if emb:
                        await _run_blocking(
                            upsert_semantic_index_entry,
                            _normalize_link_for_dedupe(item.link),
                            semantic_text,
                            emb,
                            "approve_auto_publish",
                            time.time(),
                        )
            else:
                event_name = _blocked_audit_event(result.reason_code)
                logger.warning(
                    "%s dedupe=%s model=%s reason=%s",
                    (result.reason_code or "ATOMIC_BLOCKED"),
                    dedupe_key,
                    model_id,
                    result.reason_code or result.reason_text,
                )
                await _run_blocking(
                    record_quality_audit,
                    event_name,
                    result.reason_text or result.reason_code,
                    model_id,
                    dedupe_key,
                    "approve_auto",
                )
                if result.reason_code == "RU_TRANSLATION_FAILED":
                    logger.warning("RU_TRANSLATION_FAILED dedupe=%s model=%s", item.dedupe_key, model_id)
                    await _maybe_send_translation_alert(context)
                alert_text = "Пара EN/RU заблокирована (RU translation)."
                if result.reason_code == "ALREADY_PUBLISHED":
                    alert_text = "Уже опубликовано ранее."
                if result.reason_code == "PROMO_BLOCKED":
                    alert_text = "Заблокировано quality gate (promo)."
                if result.reason_code == "TOPIC_DUPLICATE_BLOCKED":
                    alert_text = "Заблокировано quality gate (topic duplicate)."
                try:
                    await query.edit_message_reply_markup(reply_markup=None)
                except Exception:
                    pass
                await query.answer(alert_text, show_alert=True)
                return
        except Exception as e:
            await _run_blocking(restore_pending, callback_key, payload)
            logger.exception("Не удалось отправить в каналы автопостинга: %s", e)
            await query.answer("Ошибка отправки.", show_alert=True)
            return

        try:
            await query.edit_message_reply_markup(reply_markup=None)
        except Exception as e:
            logger.warning("Не удалось снять кнопки после approve (%s): %s", callback_key, e)
        await query.answer("Approved ✅", show_alert=True)
        return

    if is_reddit_meme_item(item):
        meme_media_url = media_url or (media_urls[0] if media_urls else None)
        ready_text = _EN_CHANNEL_HANDLE_LINE
        ready_text_ru = _RU_CHANNEL_HANDLE_LINE

        async def _send_meme_pair(chat_id) -> None:
            try:
                en_media_kind = None
                en_media_ref = None
                if video_url:
                    sent_en_video = await _send_video_with_fallbacks(
                        context=context,
                        chat_id=chat_id,
                        video_url=video_url,
                        caption=ready_text,
                        caption_entities=[],
                    )
                    en_media_kind = "video"
                    en_media_ref = _extract_video_file_id(sent_en_video) or video_url
                elif meme_media_url:
                    sent_en_photo = await context.bot.send_photo(
                        chat_id=chat_id,
                        photo=meme_media_url,
                        caption=ready_text,
                    )
                    en_media_kind = "photo"
                    en_media_ref = _extract_photo_file_id(sent_en_photo) or meme_media_url
                else:
                    await context.bot.send_message(
                        chat_id=chat_id,
                        text=f"{ready_text}\n{link}".strip(),
                        disable_web_page_preview=False,
                    )
                await _send_ru_text_with_optional_media(
                    context=context,
                    chat_id=chat_id,
                    ready_text_ru=(ready_text_ru if en_media_kind else f"{ready_text_ru}\n{link}".strip()),
                    entities_ru=[],
                    media_kind=en_media_kind,
                    media_ref=en_media_ref,
                )
            except Exception as e:
                logger.exception("Отправка meme-пары в чат %s: %s", chat_id, e)
                raise

        if not user_chat_id:
            await _run_blocking(restore_pending, callback_key, payload)
            await query.answer("Не удалось определить чат для ответа.", show_alert=True)
            return
        try:
            await _send_meme_pair(user_chat_id)
        except Exception:
            await _run_blocking(restore_pending, callback_key, payload)
            await query.answer("Ошибка отправки.", show_alert=True)
            return
        try:
            await query.edit_message_reply_markup(reply_markup=None)
        except Exception as e:
            logger.warning("Не удалось снять кнопки после meme-approve (%s): %s", callback_key, e)
        await query.answer("Approved ✅", show_alert=True)
        return

    # manual flow: build EN/RU for user chat
    article_text = await _run_blocking(_fetch_article_text_for_item, item, link, 6000, description)
    one_liner, one_liner_ru, ready_text, entities, ready_text_ru, entities_ru = await _build_ready_texts(
        title, link, description, article_text, item=item, use_logo_emoji=True
    )

    async def _send_en_ru(chat_id) -> dict:
        """Отправить EN и RU в чат. Если есть медиа — отправить и для RU тоже."""
        try:
            en_media_kind = None
            en_media_ref = None
            primary_media_url = (media_url or "").strip() or ((media_urls[0] if media_urls else "") or "").strip()
            if video_url:
                try:
                    sent_en_video = await _send_video_with_fallbacks(
                        context=context,
                        chat_id=chat_id,
                        video_url=video_url,
                        caption=ready_text,
                        caption_entities=entities,
                    )
                    en_media_kind = "video"
                    en_media_ref = _extract_video_file_id(sent_en_video) or video_url
                except Exception as video_err:
                    logger.warning(
                        "Manual approve video failed for %s, fallback to photo/text: %s",
                        (link or "")[:160],
                        video_err,
                    )
            if not en_media_kind and primary_media_url:
                try:
                    sent_en_photo = await _send_photo_with_retry(
                        context,
                        chat_id,
                        primary_media_url,
                        entities,
                        caption=ready_text,
                        caption_entities=entities,
                    )
                    en_media_kind = "photo"
                    en_media_ref = _extract_photo_file_id(sent_en_photo) or primary_media_url
                except Exception as photo_err:
                    logger.warning(
                        "Manual approve photo fallback failed for %s, fallback to text: %s",
                        (link or "")[:160],
                        photo_err,
                    )
            if not en_media_kind:
                await context.bot.send_message(
                    chat_id=chat_id,
                    text=ready_text,
                    entities=entities,
                    disable_web_page_preview=True,
                )
            ru_ref = await _send_ru_text_with_optional_media(
                context=context,
                chat_id=chat_id,
                ready_text_ru=ready_text_ru,
                entities_ru=entities_ru,
                media_kind=en_media_kind,
                media_ref=en_media_ref,
            )
            return ru_ref
        except Exception as e:
            logger.exception("Отправка в чат %s: %s", chat_id, e)
            raise

    # Модерация: EN + RU только в бот тому, кто нажал — дальше сам шлёшь куда надо
    if not user_chat_id:
        await _run_blocking(restore_pending, callback_key, payload)
        await query.answer("Не удалось определить чат для ответа.", show_alert=True)
        return
    ru_post_ref = {}
    try:
        ru_post_ref = await _send_en_ru(user_chat_id)
    except Exception:
        await _run_blocking(restore_pending, callback_key, payload)
        await query.answer("Ошибка отправки.", show_alert=True)
        return
    ru_emoji_id = CUSTOM_EMOJI_ID
    for ent in entities_ru or []:
        if str(getattr(ent, "type", "") or "").lower() == "custom_emoji" and getattr(ent, "custom_emoji_id", None):
            ru_emoji_id = str(getattr(ent, "custom_emoji_id"))
            break
    await _send_ru_telegraph_button_to_chat(
        context=context,
        item=item,
        one_liner_ru=one_liner_ru,
        chat_id=user_chat_id,
        source="approve_manual",
        ru_post_ref=ru_post_ref,
        ru_ready_text=ready_text_ru,
        ru_emoji_id=ru_emoji_id,
    )

    try:
        await query.edit_message_reply_markup(reply_markup=None)
    except Exception as e:
        logger.warning("Не удалось снять кнопки после approve (%s): %s", callback_key, e)
    await query.answer("Approved ✅", show_alert=True)
