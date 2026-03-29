# -*- coding: utf-8 -*-
"""LLM HuggingFace paper translation (EN -> RU)."""
import json
import logging
import re
from typing import Tuple

from config import (
    OPENAI_API_KEY_RU,
    OPENAI_MODEL,
)
from openai_client import get_client_ru as _get_client_ru, llm_completion_with_retry

logger = logging.getLogger("rss-mod-bot")

def _strip_json_fence(raw: str) -> str:
    text = (raw or "").strip()
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.I)
    text = re.sub(r"\s*```$", "", text, flags=re.I)
    return text.strip()


def _clean_hf_ru_title(text: str) -> str:
    out = (text or "").strip()
    out = re.sub(r"^[•▪️\-–—\s]+", "", out)
    out = out.strip("\"'«» ")
    out = re.sub(r"\s+", " ", out).strip(" .;:-")
    return out


def _clean_hf_ru_summary(text: str) -> str:
    out = (text or "").strip()
    out = re.sub(r"^[•▪️\-–—\s]+", "", out)
    # Убираем "мета"-вступления, чтобы текст был нейтральной выжимкой от третьего лица.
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


def _clean_hf_ru_effect(text: str) -> str:
    out = (text or "").strip()
    out = re.sub(r"^[•▪️\-–—\s]+", "", out)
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


def translate_hf_item_ru_strict(title_en: str, summary_en: str) -> Tuple[str, str]:
    """
    Перевод/адаптация HF paper item в RU-формат:
    - title_ru: локализованный заголовок (без "в статье")
    - summary_ru: одна короткая фраза, третье лицо, без вводных "В статье..."
    На любой ошибке поднимает исключение.
    """
    title = (title_en or "").strip().split("\n")[0].strip()
    summary = (summary_en or "").strip().split("\n")[0].strip()
    if not OPENAI_API_KEY_RU or not title or not summary:
        raise RuntimeError("OPENAI_API_KEY_RU missing or empty HF title/summary")

    client = _get_client_ru()
    user_content = f"""Adapt this HuggingFace paper item into Russian for a Telegram news bullet.
Return ONLY JSON object with keys: title_ru, summary_ru.

English title: {title}
English summary: {summary}

Rules:
- title_ru: concise Russian title, keep model names/versions unchanged (e.g., GLM-5, v3.5).
- summary_ru: exactly ONE concise sentence, third-person neutral tone, practical essence only.
- Do NOT use phrases like: "В статье", "В работе", "В документе", "Авторы".
- No emoji, no links, no markdown, no ellipsis.
"""

    resp = llm_completion_with_retry(
        client,
        model=OPENAI_MODEL,
        messages=[
            {
                "role": "system",
                "content": (
                    "You convert AI paper snippets into concise Russian newsroom style. "
                    "Return JSON only with title_ru and summary_ru. "
                    "summary_ru must be one neutral third-person sentence."
                ),
            },
            {"role": "user", "content": user_content},
        ],
        temperature=0.2,
        max_tokens=260,
    )
    raw = _strip_json_fence((resp.choices[0].message.content or "").strip())
    m = re.search(r"\{[\s\S]*\}", raw)
    if m:
        raw = m.group(0)
    data = json.loads(raw)
    title_ru = _clean_hf_ru_title(str(data.get("title_ru") or ""))
    summary_ru = _clean_hf_ru_summary(str(data.get("summary_ru") or ""))
    if not title_ru or not summary_ru:
        raise RuntimeError("HF RU adaptation empty")
    if not re.search(r"[А-Яа-яЁё]", title_ru):
        raise RuntimeError("HF RU title has no cyrillic")
    if not re.search(r"[А-Яа-яЁё]", summary_ru):
        raise RuntimeError("HF RU summary has no cyrillic")
    return title_ru, summary_ru


def translate_hf_summary_and_effect_ru_strict(title_en: str, summary_en: str) -> Tuple[str, str]:
    """
    Строгая RU-адаптация HF item для Telegram:
    - summary_ru: одна короткая нейтральная строка (3-е лицо).
    - practical_effect_ru: одна строка "кому и где применимо".
    Название paper остаётся в оригинале (EN) вне этой функции.
    """
    title = (title_en or "").strip().split("\n")[0].strip()
    summary = (summary_en or "").strip().split("\n")[0].strip()
    if not OPENAI_API_KEY_RU or not title or not summary:
        raise RuntimeError("OPENAI_API_KEY_RU missing or empty HF title/summary")

    client = _get_client_ru()
    user_content = f"""Adapt this HuggingFace paper item into concise Russian for a Telegram news feed.
Return ONLY JSON object with keys: summary_ru, practical_effect_ru.

English title: {title}
English summary: {summary}

Rules:
- summary_ru: exactly ONE concise sentence, neutral third-person tone, practical essence only.
- practical_effect_ru: exactly ONE concise sentence answering where this can be applied in products/engineering.
- Keep technical terms and identifiers in English when direct Russian translation sounds unnatural
  (e.g., OneVision-Encoder, sparse attention, Top-k, Top-p, distillation, benchmark names).
- Do NOT start with: "В статье", "В работе", "Авторы", "Исследователи".
- No emoji, no links, no markdown, no ellipsis.
"""

    resp = llm_completion_with_retry(
        client,
        model=OPENAI_MODEL,
        messages=[
            {
                "role": "system",
                "content": (
                    "You rewrite AI paper snippets into concise Russian newsroom style. "
                    "Return JSON only with keys summary_ru and practical_effect_ru. "
                    "Both values must be one sentence each."
                ),
            },
            {"role": "user", "content": user_content},
        ],
        temperature=0.2,
        max_tokens=320,
    )
    raw = _strip_json_fence((resp.choices[0].message.content or "").strip())
    m = re.search(r"\{[\s\S]*\}", raw)
    if m:
        raw = m.group(0)
    data = json.loads(raw)
    summary_ru = _clean_hf_ru_summary(str(data.get("summary_ru") or ""))
    effect_ru = _clean_hf_ru_effect(str(data.get("practical_effect_ru") or ""))
    if not summary_ru or not effect_ru:
        raise RuntimeError("HF RU summary/effect adaptation empty")
    if not re.search(r"[А-Яа-яЁё]", summary_ru):
        raise RuntimeError("HF RU summary has no cyrillic")
    if not re.search(r"[А-Яа-яЁё]", effect_ru):
        raise RuntimeError("HF RU effect has no cyrillic")
    return summary_ru, effect_ru


def translate_hf_title_ru_strict(title_en: str) -> str:
    """Строгий перевод HF paper title в RU newsroom-стиль. На ошибке кидает исключение."""
    title = (title_en or "").strip().split("\n")[0].strip()
    if not OPENAI_API_KEY_RU or not title:
        raise RuntimeError("OPENAI_API_KEY_RU missing or empty HF title")

    client = _get_client_ru()
    user_content = f"""Translate this HuggingFace paper title into concise Russian.
Keep model names and versions unchanged (e.g., GLM-5, v3.5).
No quotes, no emoji, no link.

Title: {title}
"""
    resp = llm_completion_with_retry(
        client,
        model=OPENAI_MODEL,
        messages=[
            {
                "role": "system",
                "content": "You translate AI paper titles into concise Russian newsroom style. Reply with title only.",
            },
            {"role": "user", "content": user_content},
        ],
        temperature=0.2,
        max_tokens=120,
    )
    out = _clean_hf_ru_title((resp.choices[0].message.content or "").strip())
    if not out:
        raise RuntimeError("HF RU title empty")
    if not re.search(r"[А-Яа-яЁё]", out):
        raise RuntimeError("HF RU title has no cyrillic")
    return out

