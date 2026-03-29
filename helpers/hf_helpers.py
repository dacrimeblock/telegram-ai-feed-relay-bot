# -*- coding: utf-8 -*-
"""HuggingFace helper functions extracted from bot_helpers."""

import logging
import re
from datetime import datetime, timedelta
from typing import Optional
from urllib.parse import unquote, urlsplit
from zoneinfo import ZoneInfo

from telegram import Update
from telegram.ext import ContextTypes

from config import (
    CUSTOM_EMOJI_ID,
    HF_PAPERS_CACHE_TTL_SECONDS,
    HF_PAPERS_MAX_LOOKBACK_DAYS,
    HF_PAPERS_TIMEOUT_SECONDS,
    READY_CHAT_ID,
    READY_CHAT_ID_RU,
    RU_TRANSLATION_REQUIRED,
    TELEGRAPH_MAX_MEDIA_ITEMS,
)
from bot_state import (
    _SOCIAL_PREFIX_RE,
    _HF_MODEL_LINE_RE,
    _HF_DESC_FIELD_RE,
    _HF_DOC_FILE_WORD_RE,
    _HF_CHANGE_SIGNAL_RE,
    _HF_LATEST_EMOJI_ID,
    _HF_WATCH_CATEGORY_ORDER,
    _HF_WATCH_CATEGORY_RU,
    _EN_CHANNEL_HANDLE_LINE,
    _RU_CHANNEL_HANDLE_LINE,
)
from rss import RssItem
from huggingface_papers import fetch_recent_papers
from llm import (
    fetch_article_text,
    generate_oneliner,
    generate_oneliner_ru,
    translate_hf_summary_and_effect_ru_strict,
)
from utils import (
    _esc,
    _pub_date_to_ts,
    _run_blocking,
    _utf16_len,
)

logger = logging.getLogger("rss-mod-bot")


# ---------------------------------------------------------------------------
# Lazy imports to avoid circular dependency with bot_helpers
# ---------------------------------------------------------------------------

def _is_admin(user_id):
    from bot_helpers import _is_admin as _impl
    return _impl(user_id)


async def _send_digest_text_html(context, chat_id, text, max_len=4090):
    from bot_helpers import _send_digest_text_html as _impl
    return await _impl(context, chat_id, text, max_len=max_len)


async def _translate_ru_strict_with_retry(text):
    from bot_helpers import _translate_ru_strict_with_retry as _impl
    return await _impl(text)


# ---------------------------------------------------------------------------
# Local helper (same as in bot_helpers.py)
# ---------------------------------------------------------------------------

def _strip_social_prefix(text: str) -> str:
    out = (text or "").strip()
    prev = None
    while out and out != prev:
        prev = out
        out = _SOCIAL_PREFIX_RE.sub("", out).strip()
    return out


# ---------------------------------------------------------------------------
# HF item detection & description parsing
# ---------------------------------------------------------------------------

def _is_hf_item(item: Optional[RssItem]) -> bool:
    feed_url = (getattr(item, "feed_url", None) or "").strip().lower()
    return bool(feed_url.startswith("hf:"))


def _is_hf_blog_parser_item(item: Optional[RssItem]) -> bool:
    feed_url = (getattr(item, "feed_url", None) or "").strip().lower()
    if feed_url.startswith("parser:hf_blog_feed"):
        return True
    link = (getattr(item, "link", None) or "").strip().lower()
    return "huggingface.co/blog/" in link


def _extract_hf_desc_fields(description: str) -> dict[str, str]:
    desc = (description or "").strip()
    out: dict[str, str] = {}
    for m in _HF_DESC_FIELD_RE.finditer(desc):
        key = (m.group(1) or "").strip().lower()
        value = (m.group(2) or "").strip()
        if key and value and key not in out:
            out[key] = value
    return out


def _clean_hf_change_text(text: str) -> str:
    out = _strip_social_prefix(text or "")
    out = re.sub(r"^\s*(?:for|with|to)\s+", "", out, flags=re.I)
    out = _HF_DOC_FILE_WORD_RE.sub(" ", out)
    out = re.sub(r"\s+", " ", out).strip(" .;:-")
    return out


def _extract_hf_change_focus(title: str, description: str) -> str:
    fields = _extract_hf_desc_fields(description)
    candidates = []
    change_field = (fields.get("change") or "").strip()
    if change_field:
        candidates.append(change_field)
    title_raw = (title or "").strip()
    if ":" in title_raw and " updated " in title_raw.lower():
        candidates.append(title_raw.split(":", 1)[1].strip())
    for raw in candidates:
        clean = _clean_hf_change_text(raw)
        if not clean:
            continue
        if _HF_DOC_FILE_WORD_RE.search(clean):
            continue
        if len(clean.split()) < 3 and not _HF_CHANGE_SIGNAL_RE.search(clean):
            continue
        return clean[:260]
    return ""


def _prepare_oneliner_inputs_for_item(
    item: Optional[RssItem],
    title: str,
    description: str,
    article_text: str,
) -> tuple[str, str, str]:
    desc = (description or "").strip()
    text = (article_text or "").strip()
    if _is_hf_blog_parser_item(item):
        hf_style_hint = (
            "Use an external newsroom voice in third person. "
            "Do not frame as the author's own voice and avoid 'Hugging Face discusses/explains'. "
            "Lead with the concrete claim/result and one practical detail."
        )
        return desc, text, hf_style_hint
    if not _is_hf_item(item):
        return desc, text, ""

    model_line = ""
    m_model = _HF_MODEL_LINE_RE.search(desc)
    if m_model:
        model_line = (m_model.group(1) or "").strip()
    if not model_line:
        model_line = _strip_social_prefix(title or "").strip()

    fields = _extract_hf_desc_fields(desc)
    task = (fields.get("task") or "").strip()
    focus = _extract_hf_change_focus(title, desc)

    parts = []
    if model_line:
        parts.append(model_line)
    if task:
        parts.append(f"task={task}")
    if focus:
        parts.append(f"functional_change={focus}")
    parts.append(
        "instruction=Summarize only what changed in the new model version "
        "(capabilities, behavior, limits, performance); ignore file-edit wording and repository housekeeping details."
    )
    prepared_desc = "; ".join(parts).strip()[:1200]
    return prepared_desc, "", ""


def _fetch_article_text_for_item(item: Optional[RssItem], link: str, max_chars: int, description: str) -> str:
    if _is_hf_item(item):
        return ""
    title = ""
    if isinstance(item, dict):
        title = (item.get("title") or "").strip()
    elif item is not None:
        title = (getattr(item, "title", None) or "").strip()
    return fetch_article_text(link, max_chars, description, title_hint=title)


def _collect_item_media_urls(item: Optional[RssItem]) -> list[str]:
    urls: list[str] = []
    seen: set[str] = set()
    if item is None:
        return urls
    media_urls = getattr(item, "media_urls", None) or []
    if not media_urls:
        media_url = (getattr(item, "media_url", None) or "").strip()
        if media_url:
            media_urls = [media_url]
    for raw in media_urls:
        url = (raw or "").strip()
        if not url or url in seen:
            continue
        seen.add(url)
        urls.append(url)
        if len(urls) >= TELEGRAPH_MAX_MEDIA_ITEMS:
            break
    return urls


# ---------------------------------------------------------------------------
# HF model revision / org helpers
# ---------------------------------------------------------------------------

def _hf_model_revision_from_link(link: str) -> tuple[str, str]:
    raw = (link or "").strip()
    if not raw.startswith(("http://", "https://")):
        return "", ""
    try:
        p = urlsplit(raw)
    except Exception:
        return "", ""
    host = (p.netloc or "").lower()
    if host.startswith("www."):
        host = host[4:]
    if host != "huggingface.co":
        return "", ""
    parts = [seg for seg in (p.path or "").split("/") if seg]
    if len(parts) < 4:
        return "", ""
    owner = (parts[0] or "").strip()
    model = (parts[1] or "").strip()
    if not owner or not model:
        return "", ""
    marker = (parts[2] or "").strip().lower()
    if marker not in {"tree", "commit"}:
        return "", ""
    revision = unquote(parts[3] or "").strip().lower()
    if not revision:
        return "", ""
    model_id = f"{owner.lower()}/{model.lower()}"
    return model_id, revision


def _hf_owner_model_for_revision_link(link: str) -> tuple[str, str]:
    raw = (link or "").strip()
    if not raw.startswith(("http://", "https://")):
        return "", ""
    try:
        p = urlsplit(raw)
    except Exception:
        return "", ""
    host = (p.netloc or "").lower()
    if host.startswith("www."):
        host = host[4:]
    if host != "huggingface.co":
        return "", ""
    parts = [seg for seg in (p.path or "").split("/") if seg]
    if len(parts) < 3:
        return "", ""
    marker = (parts[2] or "").strip().lower()
    if marker not in {"tree", "commit", "blob", "resolve"}:
        return "", ""
    owner = (parts[0] or "").strip().lower()
    model = (parts[1] or "").strip().lower()
    if not owner or not model:
        return "", ""
    return owner, model


def _is_distinct_hf_model_revisions_same_model(link_a: str, link_b: str) -> bool:
    model_a, rev_a = _hf_model_revision_from_link(link_a)
    model_b, rev_b = _hf_model_revision_from_link(link_b)
    if not model_a or not model_b:
        return False
    if model_a != model_b:
        return False
    return bool(rev_a and rev_b and rev_a != rev_b)


def _is_distinct_hf_models_same_org(link_a: str, link_b: str) -> bool:
    owner_a, model_a = _hf_owner_model_for_revision_link(link_a)
    owner_b, model_b = _hf_owner_model_for_revision_link(link_b)
    if not owner_a or not owner_b:
        return False
    if owner_a != owner_b:
        return False
    return bool(model_a and model_b and model_a != model_b)


# ---------------------------------------------------------------------------
# HF preview URL helpers
# ---------------------------------------------------------------------------

def _hf_model_root_url_for_preview(link: str) -> str:
    raw = (link or "").strip()
    if not raw.startswith(("http://", "https://")):
        return ""
    try:
        p = urlsplit(raw)
    except Exception:
        return ""
    host = (p.netloc or "").lower()
    if host.startswith("www."):
        host = host[4:]
    if host != "huggingface.co":
        return ""
    parts = [seg for seg in (p.path or "").split("/") if seg]
    if len(parts) < 4:
        return ""
    marker = (parts[2] or "").strip().lower()
    if marker not in {"tree", "commit", "blob", "resolve"}:
        return ""
    owner = (parts[0] or "").strip()
    model = (parts[1] or "").strip()
    if not owner or not model:
        return ""
    return f"https://huggingface.co/{owner}/{model}"


def _preview_probe_urls_for_item(item: Optional[RssItem]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()

    def _push(raw: str) -> None:
        url = (raw or "").strip()
        if not url or url in seen:
            return
        seen.add(url)
        out.append(url)

    link = (getattr(item, "link", None) or "").strip() if item is not None else ""
    _push(link)
    _push(_hf_model_root_url_for_preview(link))
    return out


# ---------------------------------------------------------------------------
# Channel one-liner & HF summary / RU adaptation
# ---------------------------------------------------------------------------

def _extract_channel_one_liner(text: str) -> str:
    raw = (text or "").strip()
    if not raw:
        return ""
    first = next((ln.strip() for ln in raw.splitlines() if ln.strip()), "")
    if not first:
        return ""
    first = re.sub(r"^[^\wА-Яа-яЁёA-Za-z0-9]+", "", first)
    first = re.sub(r"\s*[—-]\s*(link|ссылка)\s*$", "", first, flags=re.I).strip()
    return first


def _compact_hf_summary(text: str, max_chars: int = 160) -> str:
    raw = re.sub(r"\s+", " ", (text or "").replace("…", ".").strip())
    if not raw:
        return "No summary available."
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", raw) if s.strip()]
    summary = sentences[0] if sentences else raw
    summary = summary.rstrip(" .;:-")
    if len(summary) > max_chars:
        chunk = summary[: max_chars + 1]
        trimmed = ""
        for sep in (". ", "; ", ": ", ", "):
            pos = chunk.rfind(sep)
            if pos >= max(40, int(max_chars * 0.45)):
                trimmed = chunk[:pos]
                break
        if not trimmed:
            words = summary.split()
            max_words = max(10, min(26, max_chars // 6))
            trimmed = " ".join(words[:max_words])
        summary = trimmed.rstrip(" ,;:-")
        summary = re.sub(r"\b(and|or|with|for|to|of|in|on|at|from)$", "", summary, flags=re.I).strip()
    if not summary.endswith((".", "!", "?")):
        summary += "."
    return summary


def _normalize_hf_en_third_person(summary: str) -> str:
    out = (summary or "").strip()
    if not out:
        return out
    replacements = (
        (r"^In this paper,\s*we present\b", "The paper presents"),
        (r"^In this paper,\s*we introduce\b", "The paper introduces"),
        (r"^In this paper,\s*we propose\b", "The paper proposes"),
        (r"^In this paper,\s*we describe\b", "The paper describes"),
        (r"^In this paper,\s*we show\b", "The paper shows"),
        (r"^We present\b", "The paper presents"),
        (r"^We introduce\b", "The paper introduces"),
        (r"^We propose\b", "The paper proposes"),
        (r"^We describe\b", "The paper describes"),
        (r"^We show\b", "The paper shows"),
        (r"^This paper presents\b", "The paper presents"),
        (r"^This paper introduces\b", "The paper introduces"),
        (r"^This paper proposes\b", "The paper proposes"),
        (r"^This paper describes\b", "The paper describes"),
        (r"^This paper shows\b", "The paper shows"),
        (r"^Our (?:paper|study|work) presents\b", "The paper presents"),
        (r"^Our (?:paper|study|work) introduces\b", "The paper introduces"),
        (r"^Our (?:paper|study|work) proposes\b", "The paper proposes"),
        (r"^Our (?:paper|study|work) shows\b", "The paper shows"),
    )
    for pattern, repl in replacements:
        new_out = re.sub(pattern, repl, out, flags=re.I)
        if new_out != out:
            out = new_out
            break
    return out


def _normalize_hf_ru_news_style(summary: str) -> str:
    out = (summary or "").strip()
    if not out:
        return out
    out = re.sub(
        r"^(?:в\s+(?:статье|работе|докладе|документе|исследовании|публикации)\s+)+",
        "",
        out,
        flags=re.I,
    )
    out = re.sub(
        r"^(?:авторы|исследователи|команда)\s+(?:в\s+(?:работе|статье)\s+)?",
        "",
        out,
        flags=re.I,
    )
    out = re.sub(r"\s+", " ", out).strip(" .;:-")
    if out and not out.endswith((".", "!", "?")):
        out += "."
    return out


def _infer_hf_practical_effect_en(title: str, summary: str) -> str:
    text = f"{title} {summary}".lower()
    if any(k in text for k in ("agent", "tool-use", "workflow", "gui")):
        return "Useful for product teams building agent workflows and automation assistants."
    if any(k in text for k in ("reasoning", "long-context", "chain-of-thought", "test-time")):
        return "Useful for improving reliability on complex reasoning and long-context tasks."
    if any(k in text for k in ("quantization", "compression", "distillation", "sparse", "latency", "throughput")):
        return "Useful for reducing inference cost and latency in production model serving."
    if any(k in text for k in ("vision", "multimodal", "video", "image", "audio")):
        return "Useful for multimodal copilots and media-processing product pipelines."
    if any(k in text for k in ("security", "risk", "benchmark", "eval", "evaluation")):
        return "Useful for security, risk, and evaluation workflows in AI deployments."
    return "Useful for AI product and engineering teams to improve quality, speed, or cost."


def _normalize_hf_ru_effect_style(effect: str) -> str:
    out = (effect or "").strip()
    if not out:
        return out
    out = re.sub(r"^(?:практический\s+эффект\s*:?\s*)", "", out, flags=re.I)
    out = re.sub(
        r"^(?:в\s+(?:статье|работе|докладе|документе|исследовании|публикации)\s+)+",
        "",
        out,
        flags=re.I,
    )
    out = re.sub(r"\s+", " ", out).strip(" .;:-")
    if out and not out.endswith((".", "!", "?")):
        out += "."
    return out


async def _build_hf_ru_item(title_en: str, en_summary: str, en_effect: str) -> tuple[str, str, str]:
    title_display = (title_en or "").strip() or "Untitled paper"
    try:
        summary_ru, effect_ru = await _run_blocking(
            translate_hf_summary_and_effect_ru_strict,
            title_en,
            en_summary,
        )
        return (
            title_display,
            _compact_hf_summary(_normalize_hf_ru_news_style(summary_ru), 170),
            _compact_hf_summary(_normalize_hf_ru_effect_style(effect_ru), 170),
        )
    except Exception as e:
        logger.warning("HF RU item adaptation failed for %s: %s", title_en[:120], e)
        try:
            ru_summary_raw = await _translate_ru_strict_with_retry(en_summary)
        except Exception as inner:
            logger.warning("HF RU summary fallback failed for %s: %s", title_en[:120], inner)
            ru_summary_raw = en_summary
        try:
            ru_effect_raw = await _translate_ru_strict_with_retry(en_effect)
        except Exception as inner:
            logger.warning("HF RU effect fallback failed for %s: %s", title_en[:120], inner)
            ru_effect_raw = en_effect
        return (
            title_display,
            _compact_hf_summary(_normalize_hf_ru_news_style(ru_summary_raw), 170),
            _compact_hf_summary(_normalize_hf_ru_effect_style(ru_effect_raw), 170),
        )


def _dedupe_hf_papers(papers: list) -> list:
    out = []
    seen = set()
    for paper in papers or []:
        pid = (getattr(paper, "paper_id", "") or "").strip().lower()
        title = re.sub(r"\s+", " ", (getattr(paper, "title", "") or "").strip().lower())
        url = (getattr(paper, "url", "") or "").strip().lower()
        key = pid or f"{title}|{url}"
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(paper)
    return out


# ---------------------------------------------------------------------------
# HF latest / watch digest builders
# ---------------------------------------------------------------------------

async def _send_hf_latest(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    *,
    limit: int,
) -> None:
    if not update.message:
        return
    if not _is_admin(update.effective_user.id if update.effective_user else None):
        await update.message.reply_text("Доступ только для администраторов.")
        return
    try:
        papers = await _run_blocking(
            fetch_recent_papers,
            limit,
            lookback_days=HF_PAPERS_MAX_LOOKBACK_DAYS,
            timeout_seconds=HF_PAPERS_TIMEOUT_SECONDS,
            cache_ttl_seconds=HF_PAPERS_CACHE_TTL_SECONDS,
        )
    except Exception as e:
        logger.warning("HF papers latest failed: %s", e)
        await update.message.reply_text("Источник временно недоступен, попробуйте позже.")
        return
    papers = _dedupe_hf_papers(papers)
    if not papers:
        await update.message.reply_text("Пока нет свежих HF papers.")
        return

    en_lines = [
        f'<tg-emoji emoji-id="{_HF_LATEST_EMOJI_ID}">🔬</tg-emoji> <b>Latest HF Papers</b>',
        "",
        "Practical AI paper signals from HuggingFace: agents, reasoning, efficiency, production OSS.",
        "",
    ]
    ru_lines = [
        f'<tg-emoji emoji-id="{_HF_LATEST_EMOJI_ID}">🔬</tg-emoji> <b>Latest HF Papers</b>',
        "",
        "Короткая подборка практичных AI-статей недели с HuggingFace.",
        "",
    ]

    for paper in papers:
        title = (paper.title or "").strip() or "Untitled paper"
        link = (paper.url or "").strip()
        en_summary = _normalize_hf_en_third_person(_compact_hf_summary(paper.summary, 160))
        en_effect = _infer_hf_practical_effect_en(title, en_summary)
        title_ru, ru_summary, ru_effect = await _build_hf_ru_item(title, en_summary, en_effect)

        en_lines.append(
            f'▪️ <b>{_esc(title)}</b> — {_esc(en_summary)} — <a href="{_esc(link)}">link</a>'
        )
        en_lines.append(f'↳ Practical effect: {_esc(en_effect)}')
        ru_lines.append(
            f'▪️ <b>{_esc(title_ru)}</b> — {_esc(ru_summary)} — <a href="{_esc(link)}">ссылка</a>'
        )
        ru_lines.append(f'↳ Практический эффект: {_esc(ru_effect)}')

    en_lines.append("")
    en_lines.append(_EN_CHANNEL_HANDLE_LINE)
    ru_lines.append("")
    ru_lines.append(_RU_CHANNEL_HANDLE_LINE)

    text_en = "\n".join(en_lines).strip()
    text_ru = "\n".join(ru_lines).strip()
    chat_id = update.effective_chat.id if update.effective_chat else update.message.chat_id
    await _send_digest_text_html(context, chat_id, text_en, max_len=4090)
    await _send_digest_text_html(context, chat_id, text_ru, max_len=4090)


def _group_hf_watch_picks(picks: list) -> dict:
    grouped = {}
    seen = set()
    for category, paper in picks or []:
        key = (category or "").strip()
        if not key:
            continue
        pid = (getattr(paper, "paper_id", "") or "").strip().lower()
        title = re.sub(r"\s+", " ", (getattr(paper, "title", "") or "").strip().lower())
        url = (getattr(paper, "url", "") or "").strip().lower()
        uniq = pid or f"{title}|{url}"
        dedupe_key = f"{key}|{uniq}"
        if not uniq or dedupe_key in seen:
            continue
        seen.add(dedupe_key)
        grouped.setdefault(key, []).append(paper)
    return grouped


async def _build_hf_watch_texts(picks: list) -> tuple[str, str]:
    now_msk = datetime.now(ZoneInfo("Europe/Moscow")).date()
    week_end = now_msk
    week_start = week_end - timedelta(days=6)
    period = f"{week_start.strftime('%d.%m')}-{week_end.strftime('%d.%m')}"

    header = f'<tg-emoji emoji-id="{_HF_LATEST_EMOJI_ID}">🔬</tg-emoji> <b>Papers to Watch ({period})</b>'
    en_lines = [
        header,
        "",
        "High-signal HuggingFace papers with practical impact for product and engineering teams.",
    ]
    ru_lines = [
        header,
        "",
        "Короткая выборка HF papers с практическим эффектом для продукта и инженерии.",
    ]

    if not picks:
        en_lines.extend(["", "No high-signal papers found this week.", "", _EN_CHANNEL_HANDLE_LINE])
        ru_lines.extend(["", "За неделю не найдено сильных практичных paper-сигналов.", "", _RU_CHANNEL_HANDLE_LINE])
        return "\n".join(en_lines).strip(), "\n".join(ru_lines).strip()

    grouped = _group_hf_watch_picks(picks)

    for category in _HF_WATCH_CATEGORY_ORDER:
        papers = grouped.get(category) or []
        if not papers:
            continue
        en_lines.append("")
        ru_lines.append("")
        en_lines.append(f"<b>{_esc(category)}</b>")
        ru_lines.append(f"<b>{_esc(_HF_WATCH_CATEGORY_RU.get(category, category))}</b>")

        for idx, paper in enumerate(papers):
            title = (getattr(paper, "title", "") or "").strip() or "Untitled paper"
            link = (getattr(paper, "url", "") or "").strip()
            en_summary = _normalize_hf_en_third_person(_compact_hf_summary(getattr(paper, "summary", ""), 155))
            en_effect = _infer_hf_practical_effect_en(title, en_summary)
            title_ru, ru_summary, ru_effect = await _build_hf_ru_item(title, en_summary, en_effect)

            en_lines.append(
                f'▪️ <b>{_esc(title)}</b> — {_esc(en_summary)} — <a href="{_esc(link)}">link</a>'
            )
            en_lines.append(f'↳ Practical effect: {_esc(en_effect)}')
            ru_lines.append(
                f'▪️ <b>{_esc(title_ru)}</b> — {_esc(ru_summary)} — <a href="{_esc(link)}">ссылка</a>'
            )
            ru_lines.append(f'↳ Практический эффект: {_esc(ru_effect)}')
            if idx < (len(papers) - 1):
                en_lines.append("")
                ru_lines.append("")

    en_lines.extend(["", _EN_CHANNEL_HANDLE_LINE])
    ru_lines.extend(["", _RU_CHANNEL_HANDLE_LINE])
    return "\n".join(en_lines).strip(), "\n".join(ru_lines).strip()
