# -*- coding: utf-8 -*-
import json
import logging
import math
import re
from dataclasses import dataclass
from typing import Optional

from openai_client import get_client_en as _get_client_en, reset_cached_clients as _reset_cached_clients

from config import (
    LLM_GATE_EMBEDDING_MODEL,
    LLM_GATE_MODEL,
    OPENAI_API_KEY,
)
from rss import _normalize_link_for_dedupe

logger = logging.getLogger("rss-mod-bot")


_JSON_BLOCK_RE = re.compile(r"\{[\s\S]*\}")
_URL_RE = re.compile(r"https?://\S+", flags=re.I)
_TOKEN_RE = re.compile(r"[a-zа-я0-9]+", flags=re.I)
_TEXT_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "been", "being", "by", "for", "from", "has", "have",
    "in", "into", "is", "it", "its", "of", "on", "or", "that", "the", "their", "this", "to", "was",
    "were", "will", "with",
    "в", "во", "и", "из", "или", "к", "как", "на", "над", "не", "но", "о", "об", "по", "под", "при",
    "с", "со", "что", "это", "эти", "этот", "для", "его", "ее", "их",
    "title", "description", "one_liner", "link",
}
_TEXT_DUPLICATE_STRICT_JACCARD = 0.62
_TEXT_EVENT_MIN_JACCARD = 0.36
_TEXT_EVENT_MIN_SHARED_NUMBERS = 1
_TEXT_EVENT_MIN_SHARED_RARE_TOKENS = 3
_TEXT_EVENT_RELAXED_JACCARD = 0.30
_TEXT_EVENT_RELAXED_MIN_SHARED_NUMBERS = 2
_TEXT_EVENT_RELAXED_MIN_SHARED_RARE_TOKENS = 4
_RELEASE_LIKE_TOKENS = {
    "release",
    "released",
    "version",
    "versions",
    "changelog",
    "patch",
    "hotfix",
    "sdk",
    "релиз",
    "выпустил",
    "выпустила",
    "обновление",
    "обновления",
    "версия",
    "версии",
    "версию",
}
_AI_RELEVANCE_PATTERNS = (
    (re.compile(r"\b(ai|a\.i\.|artificial intelligence|machine learning|генеративн\w+\s+ии|искусственн\w+\s+интеллект|машинн\w+\s+обучен\w*)\b", flags=re.I), "kw:core_ai"),
    (re.compile(r"\b(llm|llms|gpt(?:-\d+)?|chatgpt|claude|gemini|deepmind|openai|anthropic|xai|grok|mistral|llama|qwen|deepseek|moonshot|minimax|perplexity|copilot|cursor ai|midjourney|stable diffusion|stability ai|hugging ?face)\b", flags=re.I), "kw:ai_ecosystem"),
    (re.compile(r"\b(embedding(?:s)?|inference|fine[-\s]?tuning|distillation|prompt(?:ing)?|token(?:s)?|neural network|transformer model|foundation model|multimodal)\b", flags=re.I), "kw:ai_tech"),
    (re.compile(r"\b(ai chip(?:s)?|ai accelerator|gpu cluster|npu|h100|h200|b200|blackwell|rubin)\b", flags=re.I), "kw:ai_hardware"),
    (re.compile(r"\b(ai act|ai regulation|ai safety|export control\w*\s+(?:for\s+)?ai|chip export\w*\s+(?:for\s+)?ai)\b", flags=re.I), "kw:ai_policy"),
)


@dataclass
class LlmPromoDecision:
    is_promo: bool
    confidence: float
    reason: str = ""
    unavailable: bool = False


@dataclass
class LlmRelevanceDecision:
    is_ai_relevant: bool
    confidence: float
    reason: str = ""
    unavailable: bool = False


def _item_value(item, key: str) -> str:
    if isinstance(item, dict):
        return str(item.get(key) or "")
    return str(getattr(item, key, "") or "")


def semantic_text_from_item(item) -> str:
    title = _item_value(item, "title").strip()
    desc = _item_value(item, "description").strip()
    parts = []
    if title:
        parts.append(f"title: {title}")
    if desc:
        parts.append(f"description: {desc}")
    out = " | ".join(parts).strip()
    return out[:1800]


def semantic_text_from_post(one_liner: str, link: str) -> str:
    one = (one_liner or "").strip()
    _ = (link or "").strip()  # kept for backward-compatible function signature
    if one:
        return f"one_liner: {one}"[:1800]
    return ""


def is_ai_relevant_by_keywords(item) -> tuple[bool, str]:
    text = " ".join([
        _item_value(item, "title"),
        _item_value(item, "description"),
        _item_value(item, "link"),
    ]).lower()
    if not text.strip():
        return False, "empty_text"
    for rx, tag in _AI_RELEVANCE_PATTERNS:
        if rx.search(text):
            return True, tag
    return False, "no_ai_signals"


def _tokenize_semantic_text(text: str) -> set[str]:
    cleaned = (text or "").lower()
    if not cleaned:
        return set()
    cleaned = _URL_RE.sub(" ", cleaned)
    cleaned = re.sub(r"(?<=\d)[,\u202f\u00a0](?=\d)", "", cleaned)
    words = _TOKEN_RE.findall(cleaned)
    out = set()
    for w in words:
        if w in _TEXT_STOPWORDS:
            continue
        if w.isdigit():
            try:
                n = int(w)
            except Exception:
                n = 0
            if 1900 <= n <= 2100:
                continue
            out.add(w.lstrip("0") or "0")
            continue
        if len(w) < 3:
            continue
        out.add(w)
    return out


def _numeric_tokens(tokens: set[str]) -> set[str]:
    return {t for t in tokens if t.isdigit()}


def _text_duplicate_decision(candidate_tokens: set[str], history_tokens: set[str]) -> tuple[float, bool]:
    if not candidate_tokens or not history_tokens:
        return 0.0, False
    inter = candidate_tokens & history_tokens
    if not inter:
        return 0.0, False
    union = candidate_tokens | history_tokens
    if not union:
        return 0.0, False
    score = float(len(inter)) / float(len(union))
    if score >= _TEXT_DUPLICATE_STRICT_JACCARD:
        return score, True
    shared_numbers = _numeric_tokens(inter)
    shared_rare_tokens = {t for t in inter if not t.isdigit() and len(t) >= 5}
    event_like = (
        score >= _TEXT_EVENT_MIN_JACCARD
        and len(shared_numbers) >= _TEXT_EVENT_MIN_SHARED_NUMBERS
        and len(shared_rare_tokens) >= _TEXT_EVENT_MIN_SHARED_RARE_TOKENS
    )
    release_like = bool((candidate_tokens | history_tokens) & _RELEASE_LIKE_TOKENS)
    event_like_relaxed = (
        (not release_like)
        and score >= _TEXT_EVENT_RELAXED_JACCARD
        and len(shared_numbers) >= _TEXT_EVENT_RELAXED_MIN_SHARED_NUMBERS
        and len(shared_rare_tokens) >= _TEXT_EVENT_RELAXED_MIN_SHARED_RARE_TOKENS
    )
    return score, (event_like or event_like_relaxed)


def _extract_json(text: str) -> dict:
    raw = (text or "").strip()
    if not raw:
        return {}
    try:
        return json.loads(raw)
    except Exception:
        pass
    m = _JSON_BLOCK_RE.search(raw)
    if not m:
        return {}
    try:
        return json.loads(m.group(0))
    except Exception:
        return {}


def classify_promo_with_llm(item) -> LlmPromoDecision:
    if not OPENAI_API_KEY:
        return LlmPromoDecision(False, 0.0, "OPENAI_API_KEY missing", unavailable=True)
    title = _item_value(item, "title").strip()
    description = _item_value(item, "description").strip()
    link = _item_value(item, "link").strip()
    feed_url = _item_value(item, "feed_url").strip()
    prompt = (
        "Classify whether this is promotional/advertising/event-sales content.\n"
        "Return strict JSON with keys: is_promo (bool), confidence (0..1), reason (short string).\n"
        "Mark as promo for ticket sales, conference pushes, registration CTAs, discounts, countdowns.\n"
        "Do not mark as promo for changelogs, release notes, docs updates, product/engineering news.\n\n"
        f"title: {title}\n"
        f"description: {description}\n"
        f"link: {link}\n"
        f"feed_url: {feed_url}\n"
    )
    try:
        client = _get_client_en()
        resp = client.chat.completions.create(
            model=LLM_GATE_MODEL,
            messages=[
                {
                    "role": "system",
                    "content": (
                        "You are a strict content classifier. Reply with JSON only."
                    ),
                },
                {"role": "user", "content": prompt},
            ],
            temperature=0,
            max_tokens=120,
        )
        text = (resp.choices[0].message.content or "").strip()
        data = _extract_json(text)
        is_promo = bool(data.get("is_promo"))
        try:
            confidence = float(data.get("confidence", 0.0) or 0.0)
        except Exception:
            confidence = 0.0
        confidence = max(0.0, min(1.0, confidence))
        reason = str(data.get("reason") or "").strip()
        return LlmPromoDecision(is_promo=is_promo, confidence=confidence, reason=reason)
    except Exception as e:
        logger.warning("llm_gate promo: unavailable for %s: %s", (link or "")[:140], e)
        return LlmPromoDecision(False, 0.0, str(e), unavailable=True)


def classify_ai_relevance_with_llm(item) -> LlmRelevanceDecision:
    if not OPENAI_API_KEY:
        return LlmRelevanceDecision(False, 0.0, "OPENAI_API_KEY missing", unavailable=True)
    title = _item_value(item, "title").strip()
    description = _item_value(item, "description").strip()
    link = _item_value(item, "link").strip()
    feed_url = _item_value(item, "feed_url").strip()
    prompt = (
        "Classify whether this item is materially related to AI/ML.\n"
        "Return strict JSON with keys: is_ai_relevant (bool), confidence (0..1), reason (short string).\n"
        "Mark as AI-relevant only when the main topic is AI models/products/features, AI research, AI chips/"
        "infrastructure for training/inference, AI policy/regulation, or company actions explicitly about AI.\n"
        "Mark false for generic telecom/network/cloud/devops/security/business news without explicit AI context.\n\n"
        f"title: {title}\n"
        f"description: {description}\n"
        f"link: {link}\n"
        f"feed_url: {feed_url}\n"
    )
    try:
        client = _get_client_en()
        resp = client.chat.completions.create(
            model=LLM_GATE_MODEL,
            messages=[
                {
                    "role": "system",
                    "content": (
                        "You are a strict AI-news relevance classifier. Reply with JSON only."
                    ),
                },
                {"role": "user", "content": prompt},
            ],
            temperature=0,
            max_tokens=120,
        )
        text = (resp.choices[0].message.content or "").strip()
        data = _extract_json(text)
        if not data:
            return LlmRelevanceDecision(False, 0.0, "empty_response", unavailable=True)
        raw_flag = data.get("is_ai_relevant")
        if raw_flag is None:
            raw_flag = data.get("is_relevant")
        is_ai_relevant = bool(raw_flag)
        try:
            confidence = float(data.get("confidence", 0.0) or 0.0)
        except Exception:
            confidence = 0.0
        confidence = max(0.0, min(1.0, confidence))
        reason = str(data.get("reason") or "").strip()
        return LlmRelevanceDecision(
            is_ai_relevant=is_ai_relevant,
            confidence=confidence,
            reason=reason,
            unavailable=False,
        )
    except Exception as e:
        logger.warning("llm_gate relevance: unavailable for %s: %s", (link or "")[:140], e)
        return LlmRelevanceDecision(False, 0.0, str(e), unavailable=True)


def classify_combined_with_llm(item) -> tuple[LlmRelevanceDecision, LlmPromoDecision]:
    """Combined AI relevance + promo classification in a single LLM call."""
    if not OPENAI_API_KEY:
        return (
            LlmRelevanceDecision(False, 0.0, "OPENAI_API_KEY missing", unavailable=True),
            LlmPromoDecision(False, 0.0, "OPENAI_API_KEY missing", unavailable=True),
        )
    title = _item_value(item, "title").strip()
    description = _item_value(item, "description").strip()
    link = _item_value(item, "link").strip()
    feed_url = _item_value(item, "feed_url").strip()
    prompt = (
        "Classify this item on TWO dimensions.\n"
        "1) AI relevance: is the main topic materially related to AI/ML? "
        "Mark true only for AI models/products/features, AI research, AI chips/infrastructure, "
        "AI policy/regulation, or company actions explicitly about AI. "
        "Mark false for generic telecom/network/cloud/devops/security/business news.\n"
        "2) Promo: is this promotional/advertising/event-sales content? "
        "Mark true for ticket sales, conference pushes, registration CTAs, discounts, countdowns. "
        "Mark false for changelogs, release notes, docs updates, product/engineering news.\n\n"
        "Return strict JSON with keys: is_ai_relevant (bool), ai_confidence (0..1), ai_reason (short string), "
        "is_promo (bool), promo_confidence (0..1), promo_reason (short string).\n\n"
        f"title: {title}\n"
        f"description: {description}\n"
        f"link: {link}\n"
        f"feed_url: {feed_url}\n"
    )
    try:
        client = _get_client_en()
        resp = client.chat.completions.create(
            model=LLM_GATE_MODEL,
            messages=[
                {
                    "role": "system",
                    "content": "You are a strict content classifier. Reply with JSON only.",
                },
                {"role": "user", "content": prompt},
            ],
            temperature=0,
            max_tokens=200,
        )
        text = (resp.choices[0].message.content or "").strip()
        data = _extract_json(text)
        # Parse relevance
        raw_rel = data.get("is_ai_relevant")
        if raw_rel is None:
            raw_rel = data.get("is_relevant")
        is_ai_relevant = bool(raw_rel)
        try:
            ai_confidence = float(data.get("ai_confidence", 0.0) or 0.0)
        except Exception:
            ai_confidence = 0.0
        ai_confidence = max(0.0, min(1.0, ai_confidence))
        ai_reason = str(data.get("ai_reason") or "").strip()
        # Parse promo
        is_promo = bool(data.get("is_promo"))
        try:
            promo_confidence = float(data.get("promo_confidence", 0.0) or 0.0)
        except Exception:
            promo_confidence = 0.0
        promo_confidence = max(0.0, min(1.0, promo_confidence))
        promo_reason = str(data.get("promo_reason") or "").strip()
        return (
            LlmRelevanceDecision(is_ai_relevant=is_ai_relevant, confidence=ai_confidence, reason=ai_reason),
            LlmPromoDecision(is_promo=is_promo, confidence=promo_confidence, reason=promo_reason),
        )
    except Exception as e:
        logger.warning("llm_gate combined: unavailable for %s: %s", (link or "")[:140], e)
        return (
            LlmRelevanceDecision(False, 0.0, str(e), unavailable=True),
            LlmPromoDecision(False, 0.0, str(e), unavailable=True),
        )


def embed_text(text: str) -> Optional[list[float]]:
    payload = (text or "").strip()
    if not payload or not OPENAI_API_KEY:
        return None
    try:
        client = _get_client_en()
        resp = client.embeddings.create(
            model=LLM_GATE_EMBEDDING_MODEL,
            input=payload[:8000],
        )
        emb = resp.data[0].embedding if resp and resp.data else None
        if not emb:
            return None
        return [float(x) for x in emb]
    except Exception as e:
        logger.warning("llm_gate embedding: unavailable: %s", e)
        return None


def cosine_similarity(a: list[float], b: list[float]) -> float:
    if not a or not b:
        return 0.0
    n = min(len(a), len(b))
    if n <= 0:
        return 0.0
    dot = 0.0
    norm_a = 0.0
    norm_b = 0.0
    for i in range(n):
        x = float(a[i])
        y = float(b[i])
        dot += x * y
        norm_a += x * x
        norm_b += y * y
    if norm_a <= 0 or norm_b <= 0:
        return 0.0
    return dot / (math.sqrt(norm_a) * math.sqrt(norm_b))


def find_semantic_duplicate(
    candidate_embedding: list[float],
    candidate_link: str,
    history_entries: list[dict],
    similarity_threshold: float,
    candidate_text: str = "",
) -> tuple[bool, float, str]:
    cand_link_key = _normalize_link_for_dedupe((candidate_link or "").strip())
    best_embedding_score = 0.0
    best_embedding_link = ""
    best_text_score = 0.0
    best_text_link = ""
    blocked_score = 0.0
    blocked_link = ""
    blocked = False
    has_candidate_embedding = isinstance(candidate_embedding, list) and bool(candidate_embedding)
    candidate_tokens = _tokenize_semantic_text(candidate_text)
    for e in history_entries or []:
        if not isinstance(e, dict):
            continue
        hist_link = _normalize_link_for_dedupe((e.get("link_key") or "").strip())
        if cand_link_key and hist_link and cand_link_key == hist_link:
            continue
        if has_candidate_embedding:
            emb = e.get("embedding")
            if isinstance(emb, list) and emb:
                score = cosine_similarity(candidate_embedding, emb)
                if score > best_embedding_score:
                    best_embedding_score = score
                    best_embedding_link = hist_link
                if score >= max(0.0, min(1.0, float(similarity_threshold))) and score >= blocked_score:
                    blocked = True
                    blocked_score = score
                    blocked_link = hist_link
        hist_tokens = _tokenize_semantic_text(str(e.get("text") or ""))
        text_score, text_blocked = _text_duplicate_decision(candidate_tokens, hist_tokens)
        if text_score > best_text_score:
            best_text_score = text_score
            best_text_link = hist_link
        if text_blocked and text_score >= blocked_score:
            blocked = True
            blocked_score = text_score
            blocked_link = hist_link
    if blocked:
        return True, blocked_score, blocked_link
    if best_embedding_score >= best_text_score:
        return False, best_embedding_score, best_embedding_link
    return False, best_text_score, best_text_link
