# -*- coding: utf-8 -*-
"""LLM one-liner generation (EN + RU) and Telegraph article rewrites."""
import json
import logging
import re
from typing import List, Tuple

from config import (
    OPENAI_API_KEY,
    OPENAI_API_KEY_RU,
    OPENAI_MODEL,
)
from openai_client import (
    get_client_en as _get_client_en,
    get_client_ru as _get_client_ru,
    llm_completion_with_retry,
)
from llm_text import (
    _decode_html_entities,
    _extract_primary_block,
    _html_to_text,
    _is_reddit_link,
    _rewrite_reddit_title_third_person,
    _strip_html_blocks,
    _strip_inline_calendar_dates,
    _strip_social_prefix,
    _strip_x_reply_prefix,
)

logger = logging.getLogger("rss-mod-bot")

_CYRILLIC_RE = re.compile(r"[А-Яа-яЁё]")
_INNER_MIXED_TOKEN_RE = re.compile(r"[А-Яа-яЁё]+[A-Za-z]+[А-Яа-яЁё]+")
_LATIN_RUN_RE = re.compile(r"[A-Za-z]+")
_LATIN_TO_CYRILLIC = {
    "a": "а",
    "b": "б",
    "c": "к",
    "d": "д",
    "e": "е",
    "f": "ф",
    "g": "г",
    "h": "х",
    "i": "и",
    "j": "дж",
    "k": "к",
    "l": "л",
    "m": "м",
    "n": "н",
    "o": "о",
    "p": "п",
    "q": "к",
    "r": "р",
    "s": "с",
    "t": "т",
    "u": "у",
    "v": "в",
    "w": "в",
    "x": "кс",
    "y": "й",
    "z": "з",
}
_RU_TOKEN_FIXUPS = {
    "калифорнец": "калифорниец",
}


def _strip_json_fence(raw: str) -> str:
    text = (raw or "").strip()
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.I)
    text = re.sub(r"\s*```$", "", text, flags=re.I)
    return text.strip()


def _apply_case_like(src: str, dst: str) -> str:
    if not src:
        return dst
    if src.isupper():
        return dst.upper()
    if src[0].isupper():
        return dst[:1].upper() + dst[1:]
    return dst


def _transliterate_latin_fragment_to_cyrillic(text: str) -> str:
    out: list[str] = []
    for ch in (text or ""):
        repl = _LATIN_TO_CYRILLIC.get(ch.lower())
        if repl is None:
            out.append(ch)
            continue
        out.append(_apply_case_like(ch, repl))
    return "".join(out)


def _repair_inner_mixed_word(token: str) -> str:
    repaired = _LATIN_RUN_RE.sub(
        lambda m: _transliterate_latin_fragment_to_cyrillic(m.group(0)),
        token or "",
    )
    fixed = _RU_TOKEN_FIXUPS.get(repaired.lower())
    if fixed:
        return _apply_case_like(repaired, fixed)
    return repaired


def _repair_ru_mixed_tokens(text: str) -> str:
    return _INNER_MIXED_TOKEN_RE.sub(
        lambda m: _repair_inner_mixed_word(m.group(0)),
        text or "",
    )


def _find_inner_mixed_tokens(text: str) -> list[str]:
    seen: list[str] = []
    for token in _INNER_MIXED_TOKEN_RE.findall(text or ""):
        if token not in seen:
            seen.append(token)
    return seen


def _normalize_ru_one_liner_text(text: str) -> str:
    out = (text or "").strip()
    out = re.sub(r"^[•▪️\-–—\s]+", "", out)
    out = re.sub(r"^(Опубликовано|Published|Update):\s*", "", out, flags=re.I)
    out = _strip_inline_calendar_dates(out)
    if out and "\n" in out:
        out = out.split("\n")[0].strip()
    out = _repair_ru_mixed_tokens(out)
    out = re.sub(r"\s+", " ", out).strip()
    return out

def generate_oneliner(
    title: str,
    link: str,
    description: str,
    article_text: str,
    style_hint: str = "",
) -> str:
    title_clean = _strip_x_reply_prefix(_strip_social_prefix(title or ""))
    description_clean = _strip_x_reply_prefix(_strip_social_prefix(description or ""))
    context = (article_text or "").strip()

    # Reddit self-posts often expose noisy user text in RSS description.
    # If page content is unavailable, rewrite title in third person without noisy description.
    if _is_reddit_link(link) and not context:
        return _strip_inline_calendar_dates(_rewrite_reddit_title_third_person(title_clean, description_clean))

    if not OPENAI_API_KEY:
        fallback = (title_clean or "Update").strip()[:120] if title_clean else "Update"
        return _strip_inline_calendar_dates(fallback)

    client = _get_client_en()
    style_hint_clean = (style_hint or "").strip()
    style_block = f"\nStyle constraint: {style_hint_clean}\n" if style_hint_clean else ""
    user_content = f"""Link: {link}
Title: {title_clean}
RSS description: {description_clean[:500] if description_clean else "—"}
Page content (main source — use it for the post):
{context if context else "(page empty or failed to load)"}
{style_block}

Write exactly ONE sentence in English that briefly captures the essence of the news. Include: who (company/person), what they did or said, and one concrete detail (number, quote, or fact). No second sentence, no paragraph. Use linked context only to verify/fill key facts, not to make the teaser longer. Keep compact one-line style. Example style: "Anthropic (Claude) highlights low-risk agent actions on its API, revealing that 73% of tool calls involve human oversight, with only 0.8% being irreversible, amidst growing use in security and financial systems." No "Published:" or "Update:". Third person. No link, no emoji. Never include social prefixes like "RT by @...:". Output only that one sentence."""

    try:
        resp = llm_completion_with_retry(
            client,
            model=OPENAI_MODEL,
            messages=[
                {
                    "role": "system",
                    "content": "You write exactly one sentence per news item. Who, what, one concrete detail (number/quote/fact). No second sentence. Keep compact one-line size even if extra linked context is provided. Example: 'Anthropic (Claude) highlights low-risk agent actions on its API, revealing that 73% of tool calls involve human oversight...' No 'Published:' or 'Update:'. Never include social prefixes like 'RT by @...:'. Third person. No emoji, no link. Respect style constraints from the user message when provided. Reply only with that one sentence.",
                },
                {"role": "user", "content": user_content},
            ],
            temperature=0.2,
            max_tokens=180,
        )
        text = (resp.choices[0].message.content or "").strip()
        text = _strip_social_prefix(text)
        text = re.sub(r"^[•▪️\-–—\s]+", "", text)
        text = re.sub(r"^(Published|Update):\s*", "", text, flags=re.I)
        text = re.sub(r"\s*[—-]\s*https?://\S+\s*$", "", text, flags=re.I).strip()
        text = _strip_inline_calendar_dates(text)
        if text and "\n" in text:
            text = text.split("\n")[0].strip()
        text = text or (title_clean or "Update").strip()[:200]
        return _strip_inline_calendar_dates(text)
    except Exception as e:
        logger.warning(
            "generate_oneliner: fallback к title, model=%s, title=%r, error=%s",
            OPENAI_MODEL,
            (title_clean or "")[:120],
            e,
        )
        fallback = (title_clean or "Update").strip()[:200] if title_clean else "Update"
        return _strip_inline_calendar_dates(fallback)


def _generate_oneliner_ru_impl(en_oneliner: str, *, strict: bool = False) -> str:
    """Internal: RU translation. strict=True raises on error; strict=False returns EN fallback."""
    if not OPENAI_API_KEY_RU or not (en_oneliner or "").strip():
        if strict:
            raise RuntimeError("OPENAI_API_KEY_RU missing or empty one_liner")
        logger.warning("RU перевод пропущен: нет OPENAI_API_KEY_RU или пустой one_liner, в RU-канал уйдёт EN")
        return (en_oneliner or "").strip()

    en_one = (en_oneliner or "").strip().split("\n")[0].strip()
    client = _get_client_ru()
    user_content = (
        "Translate this English news teaser into Russian. Exactly ONE sentence, "
        "same meaning and density (who, what, one concrete detail). No second sentence. "
        'Do NOT start with "Опубликовано:" or "Published:". No emoji, no link. '
        "Use natural, grammatically correct Russian. Never mix Latin and Cyrillic letters inside one word. "
        "Never use fake calques/transliterations like 'визия'. Use normal Russian terms; "
        "for fixed technical names, keep the standard original form in Latin. "
        f"Output only that one Russian sentence.\n\nEnglish: {en_one}"
    )
    system_suffix = " in Russian" if strict else ""
    system_content = (
        "You translate news teasers into Russian. Exactly one sentence. "
        "Keep who, what, one concrete detail. No second sentence. "
        "Never start with 'Опубликовано:' or 'Published:'. No emoji, no link. "
        "Use natural, grammatically correct Russian. Never mix Latin and Cyrillic letters inside one word. "
        "Never use fake calques/transliterations like 'визия'; keep terminology natural and standard. "
        f"Reply only with that one sentence{system_suffix}."
    )

    def _clean_response(raw: str) -> str:
        return _normalize_ru_one_liner_text(raw)

    _ru_messages = [
        {"role": "system", "content": system_content},
        {"role": "user", "content": user_content},
    ]
    if strict:
        resp = llm_completion_with_retry(
            client, model=OPENAI_MODEL, messages=_ru_messages,
            temperature=0.2, max_tokens=200,
        )
        text = _clean_response(resp.choices[0].message.content)
        if not text:
            raise RuntimeError("RU translation empty")
        if not _CYRILLIC_RE.search(text):
            raise RuntimeError("RU translation has no cyrillic content")
        mixed = _find_inner_mixed_tokens(text)
        if mixed:
            raise RuntimeError(f"RU translation has mixed-script tokens: {', '.join(mixed[:3])}")
        return text
    else:
        try:
            resp = llm_completion_with_retry(
                client, model=OPENAI_MODEL, messages=_ru_messages,
                temperature=0.2, max_tokens=200,
            )
            text = _clean_response(resp.choices[0].message.content)
            if not text:
                logger.warning("RU перевод: API вернул пустой ответ, в RU-канал уйдёт EN")
            return text or _strip_inline_calendar_dates(en_one)
        except Exception as e:
            logger.warning("RU перевод не удался (в RU-канал уйдёт EN): %s", e)
            return _strip_inline_calendar_dates(en_one)


def generate_oneliner_ru(en_oneliner: str) -> str:
    """Перевод английского one-liner на русский (одно предложение, суть). При сбое API возвращает EN и пишет в лог."""
    return _generate_oneliner_ru_impl(en_oneliner, strict=False)


def generate_oneliner_ru_strict(en_oneliner: str) -> str:
    """Строгий RU-перевод: на любой ошибке поднимает исключение, fallback в EN запрещён."""
    return _generate_oneliner_ru_impl(en_oneliner, strict=True)


def batch_translate_ru(en_oneliners: List[str]) -> List[str]:
    """Batch-перевод нескольких EN oneliners за один LLM вызов. Возвращает список RU строк того же размера."""
    if not en_oneliners:
        return []
    if len(en_oneliners) == 1:
        return [generate_oneliner_ru(en_oneliners[0])]
    if not OPENAI_API_KEY_RU:
        logger.warning("batch_translate_ru: нет OPENAI_API_KEY_RU, возвращаю EN")
        return list(en_oneliners)

    numbered = "\n".join(f"{i+1}. {line.strip()}" for i, line in enumerate(en_oneliners))
    user_content = (
        f"Translate each numbered English news teaser into Russian. "
        f"Keep the same numbering. Exactly ONE sentence per item. "
        f"Same meaning and density (who, what, one concrete detail). "
        f"No second sentence. No emoji, no link. "
        f"Never use fake calques/transliterations like 'визия'; keep terminology natural and standard.\n\n{numbered}"
    )
    client = _get_client_ru()
    try:
        resp = llm_completion_with_retry(
            client, model=OPENAI_MODEL,
            messages=[
                {
                    "role": "system",
                    "content": (
                        "You translate news teasers into Russian. One sentence per item. Keep numbering. "
                        "Never use fake calques/transliterations like 'визия'; keep terminology natural and standard."
                    ),
                },
                {"role": "user", "content": user_content},
            ],
            temperature=0.2,
            max_tokens=200 * len(en_oneliners),
        )
        raw = (resp.choices[0].message.content or "").strip()
        lines = [l.strip() for l in raw.split("\n") if l.strip()]
        results = []
        for line in lines:
            cleaned = re.sub(r"^\d+[\.\)]\s*", "", line).strip()
            cleaned = _normalize_ru_one_liner_text(cleaned)
            if cleaned:
                results.append(cleaned)
        if len(results) == len(en_oneliners):
            return results
        logger.warning("batch_translate_ru: count mismatch (got %d, expected %d), falling back to individual", len(results), len(en_oneliners))
    except Exception as e:
        logger.warning("batch_translate_ru: batch failed (%s), falling back to individual", e)

    return [generate_oneliner_ru(line) for line in en_oneliners]


def _clean_ru_telegraph_paragraph(text: str) -> str:
    out = (text or "").strip()
    out = re.sub(r"^[•▪️\-–—\s]+", "", out)
    out = re.sub(r"\s+", " ", out).strip(" \"'«»")
    return out


def _has_cyrillic(text: str) -> bool:
    """Проверяет, есть ли кириллица в тексте (признак русского)."""
    if not text:
        return False
    return bool(_CYRILLIC_RE.search(text))


def _fallback_ru_article_for_telegraph(
    title_en: str,
    description: str,
    article_text: str,
    one_liner_ru: str,
    max_paragraphs: int,
) -> Tuple[str, List[str]]:
    # RU-only: не выводим английский текст в русскоязычный Telegraph.
    # Если one_liner_ru пуст и источник на английском — используем placeholder.
    source_text = _clean_ru_telegraph_paragraph(article_text or description or one_liner_ru or title_en)
    if not _has_cyrillic(source_text) and not _has_cyrillic(one_liner_ru or ""):
        return "Новость", ["Подробнее см. оригинал по ссылке ниже."]
    raw_title = _clean_ru_telegraph_paragraph(one_liner_ru or title_en or "Новость")
    title_ru = raw_title if _has_cyrillic(raw_title) else "Новость"
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", source_text) if s.strip()]
    paragraphs: List[str] = []
    for sentence in sentences:
        clean = _clean_ru_telegraph_paragraph(sentence)
        if len(clean) < 25:
            continue
        if not _has_cyrillic(clean):
            continue
        paragraphs.append(clean)
        if len(paragraphs) >= max(1, int(max_paragraphs or 8)):
            break
    if not paragraphs:
        clean = _clean_ru_telegraph_paragraph(source_text)
        if clean and _has_cyrillic(clean):
            paragraphs = [clean]
    if not paragraphs:
        return title_ru[:120], ["Подробнее см. оригинал по ссылке ниже."]
    return title_ru[:120], paragraphs[: max(1, int(max_paragraphs or 8))]


def rewrite_ru_article_for_telegraph(
    title_en: str,
    link: str,
    description: str,
    article_text: str,
    one_liner_ru: str = "",
    max_paragraphs: int = 8,
) -> Tuple[str, List[str]]:
    """
    Полный RU-рерайт для Telegraph: возвращает (title_ru, [paragraphs...]).
    На любой ошибке использует безопасный fallback без исключения.
    """
    limit = max(3, min(16, int(max_paragraphs or 8)))
    title_clean = _strip_social_prefix(title_en or "")
    desc_clean = _strip_social_prefix(description or "")
    text_clean = _strip_social_prefix(article_text or "")
    if not OPENAI_API_KEY_RU:
        return _fallback_ru_article_for_telegraph(
            title_clean,
            desc_clean,
            text_clean,
            one_liner_ru,
            limit,
        )

    payload_text = text_clean[:9000] if text_clean else desc_clean[:3000]
    client = _get_client_ru()
    user_content = f"""Source URL: {link}
Title (EN): {title_clean}
Snippet (EN): {desc_clean[:700] if desc_clean else "—"}
Source text:
{payload_text if payload_text else "(empty source text)"}

Rewrite this news article into Russian as a concise newsroom-style post for Telegraph.
Return ONLY JSON with keys:
- title_ru: short Russian headline
- paragraphs: array of 4-10 Russian paragraphs

Rules:
- CRITICAL: Output MUST be in Russian only. Never output English text — every word must be Russian.
- Russian only.
- Keep factual meaning, entities, numbers, versions, and dates from the source.
- No markdown, no bullets, no links in body paragraphs.
- Neutral third-person tone, no hype.
- Each paragraph should be short and readable."""
    try:
        resp = llm_completion_with_retry(
            client,
            model=OPENAI_MODEL,
            messages=[
                {
                    "role": "system",
                    "content": "You are a Russian tech news editor. Return strict JSON only: title_ru + paragraphs.",
                },
                {"role": "user", "content": user_content},
            ],
            temperature=0.2,
            max_tokens=1800,
        )
        raw = (resp.choices[0].message.content or "").strip()
        raw = _strip_json_fence(raw)
        data = json.loads(raw)
        title_ru = _clean_ru_telegraph_paragraph(str(data.get("title_ru") or ""))
        if not _has_cyrillic(title_ru):
            title_ru = "Новость"
        paras_raw = data.get("paragraphs") or []
        if isinstance(paras_raw, str):
            paras_raw = [p.strip() for p in paras_raw.splitlines() if p.strip()]
        paragraphs: List[str] = []
        if isinstance(paras_raw, list):
            for row in paras_raw:
                clean = _clean_ru_telegraph_paragraph(str(row or ""))
                if len(clean) < 25:
                    continue
                if not _has_cyrillic(clean):
                    continue
                paragraphs.append(clean)
        if not title_ru or not paragraphs:
            raise RuntimeError("empty telegraph rewrite")
        return title_ru[:120], paragraphs[:limit]
    except Exception as e:
        logger.warning("rewrite_ru_article_for_telegraph: fallback, title=%r err=%s", (title_clean or "")[:120], e)
        return _fallback_ru_article_for_telegraph(
            title_clean,
            desc_clean,
            text_clean,
            one_liner_ru,
            limit,
        )
