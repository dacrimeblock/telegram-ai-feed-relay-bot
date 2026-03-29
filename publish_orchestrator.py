# -*- coding: utf-8 -*-
import asyncio
import re
import time
from dataclasses import dataclass
from typing import Optional

from config import (
    GITHUB_READY_CHAT_ID,
    GITHUB_READY_CHAT_ID_RU,
    READY_CHAT_ID,
    READY_CHAT_ID_RU,
    TOPIC_DUPLICATE_ANCHOR_WINDOW_MINUTES,
    TOPIC_DUPLICATE_GUARD_ENABLED,
    TOPIC_DUPLICATE_MAX_HISTORY_ITEMS,
    TOPIC_DUPLICATE_WINDOW_MINUTES,
)
from rss import _normalize_link_for_dedupe
from storage import get_published_posts_since, is_already_published

_CYRILLIC_RE = re.compile(r"[А-Яа-яЁё]")


@dataclass
class PublishPairStrictResult:
    status: str
    reason_code: str = ""
    reason_text: str = ""
    one_liner: str = ""
    one_liner_ru: str = ""
    publish_refs: Optional[dict] = None


def _has_cyrillic(text: str) -> bool:
    return bool(_CYRILLIC_RE.search(text or ""))


def _chat_id_set(*raw_chat_ids: Optional[str]) -> set[int]:
    out: set[int] = set()
    for raw_chat_id in raw_chat_ids:
        try:
            chat_id = int(raw_chat_id or 0)
        except Exception:
            chat_id = 0
        if chat_id:
            out.add(chat_id)
    return out


def _news_lane_chat_ids() -> set[int]:
    return _chat_id_set(READY_CHAT_ID, READY_CHAT_ID_RU)


def _changelog_lane_chat_ids() -> set[int]:
    return _chat_id_set(GITHUB_READY_CHAT_ID, GITHUB_READY_CHAT_ID_RU)


def _lane_chat_ids_for_targets(
    ready_chat_id: Optional[str],
    ready_chat_id_ru: Optional[str],
) -> set[int]:
    target_chat_ids = _chat_id_set(ready_chat_id, ready_chat_id_ru)
    if not target_chat_ids:
        return set()
    changelog_chat_ids = _changelog_lane_chat_ids()
    if target_chat_ids & changelog_chat_ids:
        return changelog_chat_ids or target_chat_ids
    news_chat_ids = _news_lane_chat_ids()
    if target_chat_ids & news_chat_ids:
        return news_chat_ids or target_chat_ids
    return target_chat_ids


def _history_row_preferred(current: dict, candidate: dict) -> dict:
    current_one = (current.get("one_liner") or "").strip()
    candidate_one = (candidate.get("one_liner") or "").strip()
    if _has_cyrillic(current_one) and not _has_cyrillic(candidate_one):
        return candidate
    return current


def _topic_history_from_published_posts(posts: list[dict], lane_chat_ids: set[int]) -> list[dict]:
    from helpers.topic_helpers import _topic_tokens_for_published_post

    picked_by_link: dict[str, dict] = {}
    fallback_rows: list[dict] = []
    for row in posts or []:
        if not isinstance(row, dict):
            continue
        try:
            row_chat_id = int(row.get("chat_id") or 0)
        except Exception:
            row_chat_id = 0
        if row_chat_id not in lane_chat_ids:
            continue
        row_link = (row.get("link") or "").strip()
        link_key = _normalize_link_for_dedupe(row_link)
        if not link_key:
            fallback_rows.append(row)
            continue
        prev = picked_by_link.get(link_key)
        if prev is None:
            picked_by_link[link_key] = row
            continue
        picked_by_link[link_key] = _history_row_preferred(prev, row)

    selected_rows = list(picked_by_link.values()) + fallback_rows
    selected_rows.sort(key=lambda x: float(x.get("published_at") or 0.0), reverse=True)

    out: list[dict] = []
    for row in selected_rows:
        tks = _topic_tokens_for_published_post(row)
        if not tks:
            continue
        out.append(
            {
                "tokens": tks,
                "link": (row.get("link") or "").strip(),
                "title": (row.get("one_liner") or row.get("title") or "").strip(),
                "ts": float(row.get("published_at") or row.get("ts") or 0.0),
            }
        )
        if len(out) >= max(20, int(TOPIC_DUPLICATE_MAX_HISTORY_ITEMS)):
            break
    return out


async def _pre_publish_duplicate_guard(
    *,
    run_blocking,
    item,
    one_liner: str,
    ready_chat_id: Optional[str],
    ready_chat_id_ru: Optional[str],
) -> tuple[str, str]:
    from helpers.topic_helpers import (
        _is_topic_duplicate_hard_block,
        _topic_duplicate_reason,
        _topic_tokens_for_published_post,
    )

    link = getattr(item, "link", None) if not isinstance(item, dict) else item.get("link")
    link = (link or "").strip()
    if link and await run_blocking(is_already_published, link):
        return "ALREADY_PUBLISHED", "final_exact_link already in published_posts"

    if not TOPIC_DUPLICATE_GUARD_ENABLED:
        return "", ""

    lane_chat_ids = _lane_chat_ids_for_targets(ready_chat_id, ready_chat_id_ru)
    if not lane_chat_ids:
        return "", ""

    if not (lane_chat_ids & _news_lane_chat_ids()):
        return "", ""

    candidate_tokens = _topic_tokens_for_published_post(
        {"one_liner": (one_liner or "").strip(), "link": link}
    )
    if not candidate_tokens:
        return "", ""

    topic_window_minutes = max(
        max(10, int(TOPIC_DUPLICATE_WINDOW_MINUTES)),
        int(TOPIC_DUPLICATE_ANCHOR_WINDOW_MINUTES),
    )
    recent_published_posts = await run_blocking(
        get_published_posts_since,
        time.time() - topic_window_minutes * 60,
    )
    topic_history = _topic_history_from_published_posts(recent_published_posts, lane_chat_ids)
    if not topic_history:
        return "", ""

    topic_dup, topic_reason = _topic_duplicate_reason(
        candidate_tokens,
        link,
        topic_history,
    )
    if topic_dup and _is_topic_duplicate_hard_block(topic_reason):
        return "TOPIC_DUPLICATE_BLOCKED", f"final_one_liner {topic_reason}".strip()
    return "", ""


async def _translate_ru_with_retry(
    *,
    run_blocking,
    generate_oneliner_ru_strict_fn,
    one_liner_en: str,
    retry_attempts: int,
    retry_backoff_seconds: float,
    logger,
) -> str:
    last_error = None
    for attempt in range(1, max(1, retry_attempts) + 1):
        try:
            return await run_blocking(generate_oneliner_ru_strict_fn, one_liner_en)
        except Exception as e:
            last_error = e
            logger.warning(
                "RU translation attempt %s/%s failed: %s",
                attempt,
                max(1, retry_attempts),
                e,
            )
            if attempt < max(1, retry_attempts):
                await asyncio.sleep(max(0.1, float(retry_backoff_seconds)) * attempt)
    raise RuntimeError(str(last_error or "RU translation failed"))


async def publish_pair_strict(
    *,
    context,
    item,
    run_blocking,
    fetch_article_text_fn,
    generate_oneliner_fn,
    generate_oneliner_ru_strict_fn,
    build_ready_texts_fn,
    publish_ready_en_ru_fn,
    save_published_post_fn,
    send_to_moderation_fn,
    record_translation_failure_fn,
    ready_chat_id: Optional[str],
    ready_chat_id_ru: Optional[str],
    model_channel: Optional[str],
    is_promo_after_oneliner_fn=None,
    publish_pair_mode: str,
    ru_translation_required: bool,
    llm_retry_attempts: int,
    llm_retry_backoff_seconds: float,
    logger,
    source: str = "auto",
) -> PublishPairStrictResult:
    title = getattr(item, "title", None) if not isinstance(item, dict) else item.get("title")
    link = getattr(item, "link", None) if not isinstance(item, dict) else item.get("link")
    description = getattr(item, "description", None) if not isinstance(item, dict) else item.get("description")
    media_url = getattr(item, "media_url", None) if not isinstance(item, dict) else item.get("media_url")
    video_url = getattr(item, "video_url", None) if not isinstance(item, dict) else item.get("video_url")
    title = title or ""
    link = link or ""
    description = description or ""

    if link and await run_blocking(is_already_published, link):
        return PublishPairStrictResult(
            status="blocked",
            reason_code="ALREADY_PUBLISHED",
            reason_text="exact_link already in published_posts",
        )

    article_text = await run_blocking(fetch_article_text_fn, link, 6000, description)
    one_liner = await run_blocking(generate_oneliner_fn, title, link, description, article_text)

    if is_promo_after_oneliner_fn is not None:
        promo_item = {
            "title": one_liner,
            "description": description,
            "link": link,
            "feed_url": getattr(item, "feed_url", "") if not isinstance(item, dict) else item.get("feed_url", ""),
        }
        promo_blocked, promo_reasons = is_promo_after_oneliner_fn(promo_item)
        if promo_blocked:
            reason_text = "; ".join(promo_reasons or [])[:300]
            await send_to_moderation_fn(
                reason_code="PROMO_BLOCKED",
                reason_text=reason_text,
                source=source,
            )
            return PublishPairStrictResult(
                status="blocked",
                reason_code="PROMO_BLOCKED",
                reason_text=reason_text,
                one_liner=one_liner,
            )

    one_liner_ru = ""
    if ru_translation_required:
        try:
            one_liner_ru = await _translate_ru_with_retry(
                run_blocking=run_blocking,
                generate_oneliner_ru_strict_fn=generate_oneliner_ru_strict_fn,
                one_liner_en=one_liner,
                retry_attempts=llm_retry_attempts,
                retry_backoff_seconds=llm_retry_backoff_seconds,
                logger=logger,
            )
            if not _has_cyrillic(one_liner_ru):
                raise RuntimeError("RU translation has no cyrillic content")
        except Exception as e:
            await run_blocking(record_translation_failure_fn, "RU_TRANSLATION_FAILED", str(e))
            if (publish_pair_mode or "atomic") == "atomic":
                await send_to_moderation_fn(
                    reason_code="RU_TRANSLATION_FAILED",
                    reason_text=str(e),
                    source=source,
                )
                return PublishPairStrictResult(
                    status="blocked",
                    reason_code="RU_TRANSLATION_FAILED",
                    reason_text=str(e),
                    one_liner=one_liner,
                )
            raise
    else:
        one_liner_ru = one_liner

    one_liner, one_liner_ru, ready_text, entities, ready_text_ru, entities_ru = await build_ready_texts_fn(
        title=title,
        link=link,
        description=description,
        article_text=article_text,
        one_liner_en=one_liner,
        one_liner_ru=one_liner_ru,
        model_channel=model_channel,
        item=item,
    )
    if ru_translation_required and ready_chat_id_ru and not _has_cyrillic(ready_text_ru):
        reason_text = "RU ready text has no cyrillic content"
        await run_blocking(record_translation_failure_fn, "RU_TRANSLATION_FAILED", reason_text)
        if (publish_pair_mode or "atomic") == "atomic":
            await send_to_moderation_fn(
                reason_code="RU_TRANSLATION_FAILED",
                reason_text=reason_text,
                source=source,
            )
            return PublishPairStrictResult(
                status="blocked",
                reason_code="RU_TRANSLATION_FAILED",
                reason_text=reason_text,
                one_liner=one_liner,
            )
        raise RuntimeError(reason_text)

    reason_code, reason_text = await _pre_publish_duplicate_guard(
        run_blocking=run_blocking,
        item=item,
        one_liner=one_liner,
        ready_chat_id=ready_chat_id,
        ready_chat_id_ru=ready_chat_id_ru,
    )
    if reason_code:
        if reason_code == "TOPIC_DUPLICATE_BLOCKED":
            await send_to_moderation_fn(
                reason_code=reason_code,
                reason_text=reason_text,
                source=source,
            )
        return PublishPairStrictResult(
            status="blocked",
            reason_code=reason_code,
            reason_text=reason_text,
            one_liner=one_liner,
            one_liner_ru=one_liner_ru,
        )

    chat_id_en = int(ready_chat_id) if ready_chat_id else None
    chat_id_ru = int(ready_chat_id_ru) if ready_chat_id_ru else None
    publish_refs = await publish_ready_en_ru_fn(
        context,
        chat_id_en,
        chat_id_ru,
        ready_text,
        entities,
        ready_text_ru,
        entities_ru,
        media_url,
        video_url,
    )
    refs = publish_refs if isinstance(publish_refs, dict) else {}
    en_ref = refs.get("en") if isinstance(refs.get("en"), dict) else {}
    ru_ref = refs.get("ru") if isinstance(refs.get("ru"), dict) else {}

    if ready_chat_id:
        en_chat_id = int(en_ref.get("chat_id") or int(ready_chat_id))
        en_message_id = int(en_ref.get("message_id") or 0) or None
        await run_blocking(
            save_published_post_fn,
            en_chat_id,
            one_liner,
            link,
            time.time(),
            en_message_id,
            (en_ref.get("chat_username") or "").strip(),
            (en_ref.get("post_url") or "").strip(),
        )
    if ready_chat_id_ru:
        ru_chat_id = int(ru_ref.get("chat_id") or int(ready_chat_id_ru))
        ru_message_id = int(ru_ref.get("message_id") or 0) or None
        await run_blocking(
            save_published_post_fn,
            ru_chat_id,
            one_liner_ru,
            link,
            time.time(),
            ru_message_id,
            (ru_ref.get("chat_username") or "").strip(),
            (ru_ref.get("post_url") or "").strip(),
        )
    return PublishPairStrictResult(
        status="published",
        one_liner=one_liner,
        one_liner_ru=one_liner_ru,
        publish_refs=publish_refs or {},
    )
