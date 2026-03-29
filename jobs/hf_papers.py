# -*- coding: utf-8 -*-
"""HF Papers moderation job."""

import logging
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from telegram.ext import ContextTypes

from config import (
    HF_PAPERS_CACHE_TTL_SECONDS,
    HF_PAPERS_MODERATION_CHAT_ID,
    HF_PAPERS_MODERATION_ENABLED,
    HF_PAPERS_MODERATION_ITEMS,
    HF_PAPERS_MODERATION_REPEAT_WINDOW_DAYS,
    HF_PAPERS_MODERATION_WEEKDAY_MSK,
    HF_PAPERS_TIMEOUT_SECONDS,
)
from bot_state import RUNTIME_STATE_HF_MOD_DAY
from storage import (
    get_hf_watch_seen_since,
    get_runtime_state,
    mark_hf_watch_seen,
    set_runtime_state,
)
from huggingface_papers import select_papers_to_watch

logger = logging.getLogger("rss-mod-bot")


async def job_hf_papers_moderation(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Weekly hot HF Papers (Papers to Watch) -> moderation (EN+RU) on configured weekday/time (MSK)."""
    from bot_helpers import _run_blocking, _build_hf_watch_texts, _send_digest_text_html
    if not HF_PAPERS_MODERATION_ENABLED:
        return
    chat_id_raw = (HF_PAPERS_MODERATION_CHAT_ID or "").strip()
    if not chat_id_raw:
        return

    now_msk = datetime.now(tz=ZoneInfo("Europe/Moscow"))
    if now_msk.weekday() != HF_PAPERS_MODERATION_WEEKDAY_MSK:
        return
    day_id = int(now_msk.strftime("%Y%m%d"))
    last_day = int(await _run_blocking(get_runtime_state, RUNTIME_STATE_HF_MOD_DAY, 0.0))
    if last_day == day_id:
        return

    try:
        picks = await _run_blocking(
            select_papers_to_watch,
            week_days=7,
            max_items=HF_PAPERS_MODERATION_ITEMS,
            timeout_seconds=HF_PAPERS_TIMEOUT_SECONDS,
            cache_ttl_seconds=HF_PAPERS_CACHE_TTL_SECONDS,
        )
        repeat_window_days = max(1, int(HF_PAPERS_MODERATION_REPEAT_WINDOW_DAYS or 28))
        repeat_cutoff_ts = time.time() - repeat_window_days * 86400
        recently_seen = await _run_blocking(get_hf_watch_seen_since, repeat_cutoff_ts)
        if recently_seen:
            before = len(picks)
            picks = [
                (category, paper)
                for category, paper in (picks or [])
                if ((getattr(paper, "paper_id", "") or "").strip().lower() not in recently_seen)
            ]
            dropped = max(0, before - len(picks))
            if dropped:
                logger.info(
                    "job_hf_papers_moderation: skipped repeated picks=%s remain=%s window_days=%s",
                    dropped,
                    len(picks),
                    repeat_window_days,
                )
        if not picks:
            logger.info("job_hf_papers_moderation: no new picks after repeat filter")
            return
        text_en, text_ru = await _build_hf_watch_texts(picks)
        chat_id = int(chat_id_raw)
        await _send_digest_text_html(context, chat_id, text_en, max_len=4090)
        await _send_digest_text_html(context, chat_id, text_ru, max_len=4090)
        sent_ids = [
            (getattr(paper, "paper_id", "") or "").strip().lower()
            for _category, paper in picks
            if (getattr(paper, "paper_id", "") or "").strip()
        ]
        if sent_ids:
            await _run_blocking(mark_hf_watch_seen, sent_ids)
        await _run_blocking(set_runtime_state, RUNTIME_STATE_HF_MOD_DAY, float(day_id))
        logger.info(
            "job_hf_papers_moderation: sent day=%s chat=%s picks=%s",
            day_id,
            chat_id_raw,
            len(picks),
        )
    except Exception as e:
        logger.warning("job_hf_papers_moderation: failed: %s", e)
