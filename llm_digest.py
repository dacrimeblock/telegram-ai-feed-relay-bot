# -*- coding: utf-8 -*-
"""LLM digest building: categorization, compact formatting, X thread generation."""
import html as html_lib
import json
import logging
import re
import time
from datetime import datetime
from typing import Dict, List, Optional, Tuple
from urllib.parse import urlsplit, urlunsplit
from zoneinfo import ZoneInfo

from config import (
    CUSTOM_EMOJI_ID,
    DIGEST_COMPACT_MAX_EVENTS_PER_SECTION,
    DIGEST_COMPACT_MAX_LINE_CHARS,
    DIGEST_COMPACT_MAX_RELEASE_VERSIONS,
    DIGEST_COMPACT_MIN_SIGNAL_SCORE,
    DIGEST_COMPACT_SECTIONS_ENABLED,
    DIGEST_DISTINCT_ENABLED,
    DIGEST_DISTINCT_LLM_MAX_ITEMS,
    DIGEST_DISTINCT_LLM_MIN_ITEMS,
    DIGEST_DISTINCT_MAX_KEEP,
    DIGEST_DROP_MODE,
    DIGEST_DROP_TO_FIT_ENABLED,
    DIGEST_EN_RU_PARITY_ENABLED,
    DIGEST_FORCE_PAST_TENSE,
    DIGEST_INCLUDE_ALL_EVENTS,
    DIGEST_INCLUDE_ALL_FIRST,
    DIGEST_KEY_MAX_ITEMS,
    DIGEST_KEY_SELECTION_ENABLED,
    DIGEST_MAX_ITEMS_PER_CATEGORY,
    DIGEST_MAX_LLM_CALLS,
    DIGEST_MAX_POST_CHARS,
    DIGEST_MAX_VISIBLE_CHARS,
    DIGEST_MIN_ITEMS_TARGET,
    DIGEST_OPENAI_MODEL,
    DIGEST_OVERFLOW_STRATEGY,
    OPENAI_API_KEY,
    OPENAI_MODEL,
)
from openai import OpenAI
from openai_client import get_client_en as _get_client_en, llm_completion_with_retry
from llm_text import _EN_CHANNEL_HANDLE_LINE, _RU_CHANNEL_HANDLE_LINE

logger = logging.getLogger("rss-mod-bot")

DIGEST_CATEGORIES = [
    "Investments", "Cursor", "OpenClaw", "OpenAI", "Anthropic", "Gemini", "Google", "Meta", "Mistral", "Stability",
    "HF Findings", "Hugging Face", "Microsoft", "NVIDIA", "Apple", "Other",
]

_CATEGORY_INFER_RE: Dict[str, re.Pattern] = {
    "Investments": re.compile(
        r"\b(series\s+[a-z]|funding|round|raised|raises|invested|investment|valuation|deal|seed|"
        r"раунд\w*|привлек\w*|инвест\w*|оценк\w*|сделк\w*|посевн\w*|финансирован\w*|привлечени\w*)\b",
        flags=re.I,
    ),
    "HF Findings": re.compile(
        r"(hugging\s*face|on\s+hugging\s*face|at\s+hugging\s*face|hf)\b.*"
        r"(compare|comparison|benchmark|discuss|advantages|findings|tokenizer|template|moe|mixture\s+of\s+experts|olmo|empty\s+lists?)"
        r"|"
        r"(сравнил|сравнили|сравнение|бенчмарк|обсудил|обсудили|преимуществ|находк|токенизатор|шаблон|moe|смесь\s+экспертов|olmo|пуст(ой|ые)\s+спис)",
        flags=re.I,
    ),
    "Cursor": re.compile(r"\bcursor\b", flags=re.I),
    "OpenClaw": re.compile(r"\bopenclaw\b", flags=re.I),
    "OpenAI": re.compile(r"\bopenai|chatgpt|gpt-?\d|codex\b", flags=re.I),
    "Anthropic": re.compile(r"\banthropic|claude\b", flags=re.I),
    "Gemini": re.compile(r"\bgemini\b", flags=re.I),
    "Google": re.compile(r"\bgoogle|deepmind|alphabet\b", flags=re.I),
    "Meta": re.compile(r"\bmeta|llama\b", flags=re.I),
    "Mistral": re.compile(r"\bmistral\b", flags=re.I),
    "Stability": re.compile(r"\bstability\b", flags=re.I),
    "Hugging Face": re.compile(r"\bhugging\s*face\b", flags=re.I),
    "Microsoft": re.compile(r"\bmicrosoft|azure\b", flags=re.I),
    "NVIDIA": re.compile(r"\bnvidia\b", flags=re.I),
    "Apple": re.compile(r"\bapple\b", flags=re.I),
}

_EN_PERSON_STATEMENT_RE = re.compile(
    r"\b(ceo|founder|co-?founder|president|cto|cfo|chair|vp|head|chief|sam altman|satya nadella|elon musk)\b",
    flags=re.I,
)
_RU_PERSON_STATEMENT_RE = re.compile(
    r"\b(ceo|основател|соосновател|президент|глава|директор|гендиректор|cto|cfo|сам альтман|сатя наделла|илон маск)\b",
    flags=re.I,
)

_EN_CATEGORY_PREFIX_RE: Dict[str, re.Pattern] = {
    "Cursor": re.compile(r"^\s*cursor(?:['’]s)?\s+", flags=re.I),
    "OpenClaw": re.compile(r"^\s*(?:(?:company\s+)?every|openclaw)(?:['’]s)?\s+", flags=re.I),
    "OpenAI": re.compile(r"^\s*openai(?:['’]s)?\s+", flags=re.I),
    "Anthropic": re.compile(r"^\s*anthropic(?:['’]s)?\s+", flags=re.I),
    "Gemini": re.compile(r"^\s*(?:(?:google\s+)?gemini|google)\s+(?:['’]s\s+)?", flags=re.I),
    "Google": re.compile(r"^\s*google(?:['’]s)?\s+", flags=re.I),
    "Meta": re.compile(r"^\s*meta(?:['’]s)?\s+", flags=re.I),
    "Mistral": re.compile(r"^\s*mistral(?:\s+ai)?(?:['’]s)?\s+", flags=re.I),
    "Stability": re.compile(r"^\s*stability(?:\s+ai)?(?:['’]s)?\s+", flags=re.I),
    "HF Findings": re.compile(r"^\s*hugging\s*face(?:['’]s)?\s+", flags=re.I),
    "Hugging Face": re.compile(r"^\s*hugging\s*face(?:['’]s)?\s+", flags=re.I),
    "Microsoft": re.compile(r"^\s*microsoft(?:['’]s)?\s+", flags=re.I),
    "NVIDIA": re.compile(r"^\s*nvidia(?:['’]s)?\s+", flags=re.I),
    "Apple": re.compile(r"^\s*apple(?:['’]s)?\s+", flags=re.I),
}

_RU_CATEGORY_PREFIX_RE: Dict[str, re.Pattern] = {
    "Cursor": re.compile(r"^\s*cursor\s+", flags=re.I),
    "OpenClaw": re.compile(r"^\s*(?:компания\s+)?(?:every|openclaw)\s+", flags=re.I),
    "OpenAI": re.compile(r"^\s*openai\s+", flags=re.I),
    "Anthropic": re.compile(r"^\s*anthropic\s+", flags=re.I),
    "Gemini": re.compile(r"^\s*(?:(?:google\s+)?gemini|google)\s+", flags=re.I),
    "Google": re.compile(r"^\s*google\s+", flags=re.I),
    "Meta": re.compile(r"^\s*meta\s+", flags=re.I),
    "Mistral": re.compile(r"^\s*mistral(?:\s+ai)?\s+", flags=re.I),
    "Stability": re.compile(r"^\s*stability(?:\s+ai)?\s+", flags=re.I),
    "HF Findings": re.compile(r"^\s*hugging\s*face\s+", flags=re.I),
    "Hugging Face": re.compile(r"^\s*hugging\s*face\s+", flags=re.I),
    "Microsoft": re.compile(r"^\s*microsoft\s+", flags=re.I),
    "NVIDIA": re.compile(r"^\s*nvidia\s+", flags=re.I),
    "Apple": re.compile(r"^\s*apple\s+", flags=re.I),
}


_PRIMARY_ACTOR_RULES: List[Tuple[re.Pattern, str]] = [
    (re.compile(r"^\s*(?:компания\s+)?openai\b", flags=re.I), "OpenAI"),
    (re.compile(r"^\s*(?:компания\s+)?anthropic\b", flags=re.I), "Anthropic"),
    (re.compile(r"^\s*(?:компания\s+)?(?:google\s+)?gemini\b", flags=re.I), "Gemini"),
    (re.compile(r"^\s*(?:компания\s+)?google\b", flags=re.I), "Google"),
    (re.compile(r"^\s*(?:компания\s+)?deepmind\b", flags=re.I), "Google"),
    (re.compile(r"^\s*(?:компания\s+)?meta\b", flags=re.I), "Meta"),
    (re.compile(r"^\s*(?:компания\s+)?mistral(?:\s+ai)?\b", flags=re.I), "Mistral"),
    (re.compile(r"^\s*(?:компания\s+)?nvidia\b", flags=re.I), "NVIDIA"),
    (re.compile(r"^\s*(?:компания\s+)?microsoft\b", flags=re.I), "Microsoft"),
    (re.compile(r"^\s*(?:компания\s+)?apple\b", flags=re.I), "Apple"),
    (re.compile(r"^\s*(?:компания\s+)?openclaw\b", flags=re.I), "OpenClaw"),
    (re.compile(r"^\s*(?:компания\s+)?cursor\b", flags=re.I), "Cursor"),
    (re.compile(r"^\s*(?:компания\s+)?hugging\s*face\b", flags=re.I), "Hugging Face"),
]
_PRIMARY_ACTOR_OTHER_RE = re.compile(
    r"^\s*(?:компания\s+)?(alibaba|multiverse|moxxy|perplexity|amazon|byte(?:dance)?|bytedance|guide labs|read ai|sentient|runway|kilo)\b",
    flags=re.I,
)
_PRIMARY_ACTOR_LEAD_PREFIX_RE = re.compile(
    r"^\s*(?:the\s+|a\s+|an\s+)?(?:spanish\s+|chinese\s+|brazilian\s+|french\s+|indian\s+|"
    r"испанский\s+|китайский\s+|бразильский\s+|французский\s+)?"
    r"(?:startup|company|developer|стартап|компания|разработчик)\s+",
    flags=re.I,
)
_DIGEST_SOCIAL_SUMMARY_HOSTS = {
    "t.me",
    "telegra.ph",
    "twitter.com",
    "www.twitter.com",
    "x.com",
    "www.x.com",
}
_DIGEST_OFFICIAL_SOURCE_HOSTS: Dict[str, Tuple[str, ...]] = {
    "Anthropic": ("anthropic.com", "www.anthropic.com"),
    "Apple": ("apple.com", "www.apple.com"),
    "Cursor": ("cursor.com", "www.cursor.com"),
    "Gemini": (
        "ai.google.dev",
        "blog.google",
        "deepmind.google",
        "developers.googleblog.com",
        "google.com",
        "workspace.google.com",
        "www.google.com",
    ),
    "Google": (
        "ai.google.dev",
        "blog.google",
        "deepmind.google",
        "developers.googleblog.com",
        "google.com",
        "workspace.google.com",
        "www.google.com",
    ),
    "Hugging Face": ("huggingface.co", "hf.co", "www.huggingface.co"),
    "Meta": ("about.fb.com", "ai.meta.com", "meta.com", "www.meta.com"),
    "Microsoft": ("blogs.microsoft.com", "microsoft.com", "news.microsoft.com", "www.microsoft.com"),
    "Mistral": ("mistral.ai", "www.mistral.ai"),
    "NVIDIA": ("developer.nvidia.com", "nvidia.com", "www.nvidia.com"),
    "OpenAI": ("chatgpt.com", "openai.com", "www.openai.com"),
    "Stability": ("stability.ai", "www.stability.ai"),
}
_DIGEST_COMPANY_FAMILY_RULES: List[Tuple[re.Pattern, str]] = [
    (re.compile(r"\bopenai|chatgpt|codex|gpt-?\d\b", flags=re.I), "OpenAI"),
    (re.compile(r"\banthropic|claude\b", flags=re.I), "Anthropic"),
    (re.compile(r"\bgoogle|deepmind|gemini\b", flags=re.I), "Google"),
    (re.compile(r"\bmeta|llama\b", flags=re.I), "Meta"),
    (re.compile(r"\bmicrosoft|azure\b", flags=re.I), "Microsoft"),
    (re.compile(r"\bnvidia\b", flags=re.I), "NVIDIA"),
    (re.compile(r"\bapple\b", flags=re.I), "Apple"),
    (re.compile(r"\bmistral\b", flags=re.I), "Mistral"),
    (re.compile(r"\bhugging\s*face\b", flags=re.I), "Hugging Face"),
    (re.compile(r"\bcursor\b", flags=re.I), "Cursor"),
    (re.compile(r"\bopenclaw\b", flags=re.I), "OpenClaw"),
]
_DIGEST_SAME_EVENT_GENERIC_RE = re.compile(
    r"\b(?:"
    r"launch(?:ed|es|ing)?|introduc(?:ed|es|ing)?|release(?:d|s|ing)?|ship(?:ped|s|ping)?|"
    r"roll(?:ed)?\s+out|announc(?:ed|es|ing)?|make(?:s|ing)?|made|preview|beta|research\s+preview|"
    r"unveil(?:ed|s|ing)?|present(?:ed|s|ing)?|expand(?:ed|s|ing)?|update(?:d|s|ing)?|"
    r"outline(?:d|s|ing)?|detail(?:ed|s|ing)?|reveal(?:ed|s|ing)?|show(?:ed|s|ing)?|"
    r"commit(?:s|ted|ting)?|pledg(?:e|ed|es|ing)|sign(?:ed|s|ing)?|partner(?:ed|s|ing)?|"
    r"rais(?:ed|es|ing)|secure(?:d|s|ing)|complet(?:ed|es|ing)|"
    r"запустил(?:а|и)?|запускает|запустив|представил(?:а|и)?|представляет|выпустил(?:а|и)?|"
    r"выпускает|объявил(?:а|и)?|объявляет|обновил(?:а|и)?|обновляет|"
    r"раскрыл(?:а|и)?|раскрывает|показал(?:а|и)?|показывает|"
    r"подписал(?:а|и)?|подписывает|привлек(?:ла|ли)?|привлекает|получил(?:а|и)?|получает"
    r")\b",
    flags=re.I,
)
_DIGEST_SAME_EVENT_STOPWORD_RE = re.compile(
    r"\b(?:the|a|an|and|or|of|to|for|with|without|in|on|at|by|as|into|from|that|this|these|those|its|their|"
    r"company|startup|users?|teams?|developers?|customers?|researchers?|preview|beta|free|all|new|latest|major|"
    r"в|на|по|для|с|к|из|от|при|под|без|про|это|этот|эта|эти|сво(?:й|я|е|и|его|ей|им|их)|"
    r"компания|стартап|пользовател(?:ь|и|ям)|разработчик(?:и|ов|ам)|клиент(?:ы|ам)|"
    r"нов(?:ый|ая|ое|ые)|последн(?:ий|яя|ее|ие)|бесплатн(?:ый|ая|ое|ые)|всем)\b",
    flags=re.I,
)
_DIGEST_SAME_EVENT_NUMBER_RE = re.compile(
    r"\b(?:\$?\d+(?:[.,]\d+)?(?:\s?(?:billion|million|thousand|k|m|bn|млрд|миллион(?:ов|а)?|тысяч(?:а|и)?))?|v?\d+\.\d+(?:\.\d+)?(?:-[a-z0-9.]+)?)\b",
    flags=re.I,
)
_DIGEST_SIGNATURE_KEEP_SHORT_TOKENS = {"ai", "api", "gpt", "llm", "ui", "ux"}
_DIGEST_SAME_EVENT_LEAD_COMPANY_RE = re.compile(
    r"^\s*(?:openai|anthropic|google(?:\s+deepmind)?|gemini|meta|microsoft|nvidia|apple|mistral(?:\s+ai)?|"
    r"openclaw|every|cursor|hugging\s*face)\s+",
    flags=re.I,
)
_DIGEST_SAME_EVENT_NAMED_OBJECT_RE = re.compile(
    r"^\s*([A-Z][A-Za-z0-9.+-]*(?:\s+[A-Z][A-Za-z0-9.+-]*){1,3}|[A-Z]{2,}\d+(?:\.\d+)+)\b"
)


def _infer_primary_actor_category(one_liner: str) -> Optional[str]:
    raw = re.sub(r"^[•▪●◦\-\*\s\"'«»]+", "", (one_liner or "").strip())
    if not raw:
        return None
    raw = _PRIMARY_ACTOR_LEAD_PREFIX_RE.sub("", raw, count=1)
    if _PRIMARY_ACTOR_OTHER_RE.search(raw):
        return "Other"
    for rx, cat in _PRIMARY_ACTOR_RULES:
        if rx.search(raw):
            return cat
    return None


def _infer_digest_category(post: dict) -> str:
    one = (post.get("one_liner") or post.get("one_liner_en") or post.get("one_liner_ru") or "").strip()
    link = (post.get("source_link") or post.get("link") or "").strip()
    text = f"{one}\n{link}".strip().lower()
    one_text = one.lower()
    if not text:
        return "Other"
    if "perplexity" in text:
        return "Other"
    if "manus" in text:
        return "Other"
    # Investment routing must be grounded in the one-liner text, not URL tokens only.
    if _is_investment_item_text(one_text):
        return "Investments"
    if _is_investment_item_text(text) and bool(_DIGEST_FINANCE_AMOUNT_RE.search(one_text)):
        return "Investments"
    primary_cat = _infer_primary_actor_category(one)
    if primary_cat:
        if primary_cat == "Google" and "gemini" in one_text:
            return "Gemini"
        return primary_cat
    if _DIGEST_HF_FINDINGS_RE.search(one_text):
        return "HF Findings"
    for cat in DIGEST_CATEGORIES:
        if cat in {"Other", "Investments"}:
            continue
        rx = _CATEGORY_INFER_RE.get(cat)
        if rx and rx.search(text):
            return cat
    return "Other"


def _digest_source_host(post: dict) -> str:
    raw = (
        (post or {}).get("source_link")
        or (post or {}).get("link")
        or (post or {}).get("post_url")
        or (post or {}).get("channel_post_url")
        or ""
    ).strip()
    if not raw:
        return ""
    try:
        host = (urlsplit(raw).netloc or "").strip().lower()
    except Exception:
        return ""
    if host.startswith("www."):
        return host[4:]
    return host


def _digest_company_family_mentions(text: str) -> set[str]:
    raw = re.sub(r"\s+", " ", (text or "").strip())
    if not raw:
        return set()
    found: set[str] = set()
    for rx, family in _DIGEST_COMPANY_FAMILY_RULES:
        if rx.search(raw):
            found.add(family)
    return found


def _is_roundup_digest_post(post: dict) -> bool:
    host = _digest_source_host(post)
    if host not in _DIGEST_SOCIAL_SUMMARY_HOSTS:
        return False
    one = (post.get("one_liner") or post.get("one_liner_en") or post.get("one_liner_ru") or "").strip()
    if not one:
        return False
    mentions = _digest_company_family_mentions(one)
    if len(mentions) < 2:
        return False
    raw = one.lower()
    if len(mentions) >= 3:
        return True
    return bool(";" in raw or " while " in raw or " в то время как " in raw or " meanwhile " in raw)


def _matches_official_source_host(host: str, category: str) -> bool:
    raw_host = (host or "").strip().lower()
    cat = (category or "").strip()
    if not raw_host or not cat:
        return False
    for official in _DIGEST_OFFICIAL_SOURCE_HOSTS.get(cat, ()):
        root = official.lower()
        if raw_host == root or raw_host.endswith("." + root):
            return True
    return False


def _digest_source_quality_adjustment(post: dict) -> float:
    host = _digest_source_host(post)
    if not host:
        return 0.0
    category = _infer_digest_category(post)
    bonus = 0.0
    if _matches_official_source_host(host, category):
        bonus += 0.85
    if _is_roundup_digest_post(post):
        bonus -= 2.6
    return float(bonus)


def _has_person_statement_context(text: str, lang: str) -> bool:
    raw = (text or "").strip()
    if not raw:
        return False
    rx = _RU_PERSON_STATEMENT_RE if lang == "ru" else _EN_PERSON_STATEMENT_RE
    return bool(rx.search(raw))


def _strip_section_company_prefix(one_liner: str, category: str, lang: str) -> str:
    one = (one_liner or "").strip()
    cat = (category or "").strip()
    if not one or not cat or cat == "Other":
        return one
    mapping = _RU_CATEGORY_PREFIX_RE if lang == "ru" else _EN_CATEGORY_PREFIX_RE
    rx = mapping.get(cat)
    if not rx:
        return one
    out = rx.sub("", one, count=1).lstrip(" ,:;-")
    out = re.sub(r"\s+", " ", out).strip()
    if lang == "en" and re.match(r"^(?:for|with|in|on|at|to)\b", out, flags=re.I):
        return one
    if lang == "ru" and re.match(r"^(?:для|в|на|по|с|к|из|о|об|при|for|with|in|on|at|to)\b", out, flags=re.I):
        return one
    if len(out) < 12:
        return one
    return out


_DIGEST_CATEGORY_LABELS_RU: Dict[str, str] = {
    "Investments": "Инвестиции",
    "HF Findings": "HF находки",
    "Other": "Другое",
}
_DIGEST_HEADER_EMOJI_ID = "5433982607035474385"
_DIGEST_INVEST_EMOJI_ID = "5472030678633684592"


def _tg_emoji_html(emoji_id: str, fallback_char: str) -> str:
    safe_id = (emoji_id or "").strip()
    safe_char = _escape_telegram_html(fallback_char or "")
    if not safe_id:
        return safe_char
    return f'<tg-emoji emoji-id="{html_lib.escape(safe_id, quote=True)}">{safe_char}</tg-emoji>'


def _digest_category_title(category: str, lang: str) -> str:
    cat = (category or "").strip() or "Other"
    if lang == "ru":
        return _DIGEST_CATEGORY_LABELS_RU.get(cat, cat)
    return cat


_DIGEST_CONSUMER_PRIORITY_ORDER: List[str] = [
    "release",
    "product_feature",
    "security_incident",
    "policy_regulation",
    "partnership_mna",
    "investment",
    "hf_findings",
    "research_benchmark",
    "business_market",
    "community_ecosystem",
    "other",
]
_DIGEST_CONSUMER_PRIORITY_INDEX: Dict[str, int] = {
    name: idx for idx, name in enumerate(_DIGEST_CONSUMER_PRIORITY_ORDER)
}
_DIGEST_CONSUMER_PRIORITY_BOOST: Dict[str, float] = {
    "release": 4.6,
    "product_feature": 4.2,
    "security_incident": 3.9,
    "policy_regulation": 3.7,
    "partnership_mna": 3.5,
    "investment": 3.3,
    "hf_findings": 3.1,
    "research_benchmark": 2.8,
    "business_market": 2.4,
    "community_ecosystem": 2.0,
    "other": 1.2,
}
_DIGEST_SECURITY_INCIDENT_RE = re.compile(
    r"\b(security|incident|breach|vulnerability|exploit|leak|leaked|ultimatum|"
    r"безопасност|инцидент|утечк|уязвим|эксплойт|ультиматум)\w*\b",
    flags=re.I,
)
_DIGEST_POLICY_REGULATION_RE = re.compile(
    r"\b(policy|regulat|court|lawsuit|legal|government|pentagon|white house|ministry|compliance|"
    r"политик|регулятор|суд|закон|правительств|пентагон|белый дом|минобороны|комплаенс)\w*\b",
    flags=re.I,
)
_DIGEST_PARTNERSHIP_MNA_RE = re.compile(
    r"\b(partnership|partnered|signed|agreement|deal|acquired|acquisition|merged|mna|"
    r"партнерств|соглашени|контракт|подписал|сделк|купил|поглотил|приобрел|приобрела)\w*\b",
    flags=re.I,
)
_DIGEST_PRODUCT_FEATURE_RE = re.compile(
    r"\b(feature|rolled out|introduced|available|api|integration|workflow|mode|tool|"
    r"функц|режим|интеграц|инструмент|workflow|api|добавил|добавила|обновил|обновила)\w*\b",
    flags=re.I,
)
_DIGEST_RESEARCH_BENCHMARK_RE = re.compile(
    r"\b(research|paper|study|benchmark|evaluation|dataset|arxiv|"
    r"исследован|статья|бенчмарк|оценк|датасет|arxiv)\w*\b",
    flags=re.I,
)
_DIGEST_BUSINESS_MARKET_RE = re.compile(
    r"\b(revenue|arr|market|adoption|productivity|gdp|growth|quarterly|earnings|"
    r"выручк|рынок|внедрен|производительност|ввп|рост|квартальн|отчет)\w*\b",
    flags=re.I,
)
_DIGEST_COMMUNITY_ECOSYSTEM_RE = re.compile(
    r"\b(open source|github|community|ecosystem|summit|meetup|forum|"
    r"open-source|opensource|сообществ|экосистем|саммит|митап|форум|github)\w*\b",
    flags=re.I,
)
_DIGEST_HF_FINDINGS_RE = re.compile(
    r"\b(hugging\s*face|on\s+hugging\s*face|at\s+hugging\s*face|hf)\b.*"
    r"(compare|comparison|benchmark|discuss|advantages|findings|tokenizer|template|moe|mixture\s+of\s+experts|olmo|empty\s+lists?)"
    r"|"
    r"(сравнил|сравнили|сравнение|бенчмарк|обсудил|обсудили|преимуществ|находк|токенизатор|шаблон|moe|смесь\s+экспертов|olmo|пуст(ой|ые)\s+спис)",
    flags=re.I,
)


def _digest_consumer_priority_rank(category: str) -> int:
    key = (category or "other").strip().lower() or "other"
    return int(_DIGEST_CONSUMER_PRIORITY_INDEX.get(key, _DIGEST_CONSUMER_PRIORITY_INDEX["other"]))


def _digest_consumer_priority_boost(category: str) -> float:
    key = (category or "other").strip().lower() or "other"
    return float(_DIGEST_CONSUMER_PRIORITY_BOOST.get(key, _DIGEST_CONSUMER_PRIORITY_BOOST["other"]))


def _infer_digest_content_category(post: dict, category_hint: str = "") -> str:
    one = (post.get("one_liner") or post.get("one_liner_en") or post.get("one_liner_ru") or "").strip()
    link = (post.get("source_link") or post.get("link") or "").strip()
    raw = f"{one}\n{link}".strip().lower()
    if not raw:
        return "other"

    if (category_hint or "").strip() == "Investments" or _is_investment_item_text(raw):
        return "investment"
    if _DIGEST_SECURITY_INCIDENT_RE.search(raw):
        return "security_incident"
    if _DIGEST_POLICY_REGULATION_RE.search(raw):
        return "policy_regulation"
    if _DIGEST_PARTNERSHIP_MNA_RE.search(raw):
        return "partnership_mna"
    if _DIGEST_HF_FINDINGS_RE.search(raw):
        return "hf_findings"
    if _has_release_strict_context(one or raw, "en") or _has_release_strict_context(one or raw, "ru"):
        return "release"
    if _DIGEST_PRODUCT_FEATURE_RE.search(raw):
        return "product_feature"
    if _DIGEST_RESEARCH_BENCHMARK_RE.search(raw):
        return "research_benchmark"
    if _DIGEST_BUSINESS_MARKET_RE.search(raw):
        return "business_market"
    if _DIGEST_COMMUNITY_ECOSYSTEM_RE.search(raw):
        return "community_ecosystem"
    return "other"


# Плотность как в эталоне 15.02–22.02: широкое окно для целой мысли, fallback — мягкая обрезка по слову (_finalize_clause отсекает обрубки).
_DIGEST_COMPACT_CLAUSE_MAX_CHARS = 160
_DIGEST_COMPACT_CLAUSE_SOFT_CAP = 118
_DIGEST_INCLUDE_ALL_MAX_LINE_CHARS = 680
_EN_DANGLING_TAIL_RE = re.compile(
    r"(?:\b(?:the|a|an|of|to|for|with|and|or|in|on|at|from|by|as|that|this|these|those|into|under|over|across|"
    r"has|have|had|is|are|was|were|be|been|being|can|could|will|would|should|may|might)\b)\s*$",
    flags=re.I,
)
_RU_DANGLING_TAIL_RE = re.compile(
    r"(?:\b(?:в|на|по|и|или|с|для|к|о|об|от|из|что|как|при|до|после|над|под|у|без|про|это|этот|эти|того|"
    r"был|была|были|будет|будут|является|являются|может|могут)\b)\s*$",
    flags=re.I,
)
_EN_BLAND_CLAUSE_RE = re.compile(
    r"^(?:announced an update|announced update|introduced a new feature|compared advantages|discussed advantages|it was found)\b",
    flags=re.I,
)
_RU_BLAND_CLAUSE_RE = re.compile(
    r"^(?:объявил(?:а|и)? обновление|объявил(?:а|и)? апдейт|представил(?:а|и)? новую функцию|сравнил(?:а|и)? преимущества|обсудил(?:а|и)? преимущества|было обнаружено)\b",
    flags=re.I,
)
_RU_DANGLING_VERB_END_RE = re.compile(
    r"\b(показывает|показал(?:а|и)?|сообщает|сообщил(?:а|и)?|заявляет|заявил(?:а|и)?|"
    r"объявил(?:а|и)?|отметил(?:а|и)?|подчеркнул(?:а|и)?|подчеркивает|утверждает|критикует|обсуждает|указывает|указывал(?:а|и)?|"
    r"представил(?:а|и)?|обнаружил(?:а|и)?|призывает|призвал(?:а|и)?|"
    r"запустил(?:а|и)?|выпустил(?:а|и)?|представили|запустили|выпустили|объявили)$",
    flags=re.I,
)
_RU_DANGLING_ADJ_END_RE = re.compile(
    r"\b[А-Яа-яЁё]{4,}(?:ый|ий|ая|яя|ое|ее|ую|юю|ого|его|ому|ему|ым|им|ыми|ими|ых|их)\s*$",
    flags=re.I,
)


def _take_complete_clause_up_to(text: str, max_chars: int, lang: str) -> str:
    """Взять из text законченную мысль длиной не больше max_chars. Не резать посередине фразы — либо целый клауз, либо пусто."""
    if not text or max_chars < 20:
        return ""
    text = (text or "").strip()
    if len(text) <= max_chars:
        return text
    # Ищем последнюю границу законченной мысли до max_chars.
    window = text[: max_chars + 1]
    for sep in (". ", "; ", "? ", "! "):
        idx = window.rfind(sep)
        if idx > 30:
            out = (window[: idx + len(sep)].rstrip(" ,;:-") or "").strip()
            if len(out) >= 20:
                return out
    # Первая запятая как граница (часто "Company did X, and Y" — берём до запятой).
    comma = window.rfind(", ")
    if comma > 40:
        out = (window[:comma].rstrip(" ,;:-") or "").strip()
        if len(out) >= 20:
            return out
    # Обрезка по последнему пробелу даёт обрубок — не делаем. Отбрасываем клауз.
    return ""


def _trim_dangling_clause_tail(text: str, lang: str) -> str:
    out = (text or "").strip(" ,;:-")
    if not out:
        return ""
    tail_re = _RU_DANGLING_TAIL_RE if lang == "ru" else _EN_DANGLING_TAIL_RE
    prev = None
    while out and out != prev:
        prev = out
        out = tail_re.sub("", out).strip(" ,;:-")
    if lang == "en":
        out = re.sub(r"\bto\s+[a-z][a-z0-9-]{1,20}\s*$", "", out, flags=re.I).strip(" ,;:-")
        out = re.sub(r"\bfor\s+[a-z][a-z0-9-]{1,24}\s*$", "", out, flags=re.I).strip(" ,;:-")
        out = re.sub(
            r"\b(?:allows?|enables?|helps?)\s+(?:users?|teams?|companies?|developers?|customers?)\s*$",
            "",
            out,
            flags=re.I,
        ).strip(" ,;:-")
        out = re.sub(r"\b(?:its|their|his|her)\s*$", "", out, flags=re.I).strip(" ,;:-")
        out = re.sub(r"\bup\s+to\s+\$?\d+(?:[.,]\d+)?\s*$", "", out, flags=re.I).strip(" ,;:-")
        out = re.sub(r"\bover\s+\d+(?:[.,]\d+)?\s*$", "", out, flags=re.I).strip(" ,;:-")
    else:
        out = re.sub(r"\bчтобы\s+[а-яёa-z][а-яёa-z0-9-]{1,24}\s*$", "", out, flags=re.I).strip(" ,;:-")
        out = re.sub(r"\bдля\s+[а-яёa-z][а-яёa-z0-9-]{1,24}\s*$", "", out, flags=re.I).strip(" ,;:-")
        out = re.sub(r"\bсво(?:й|я|е|его|ему|им|их|ей|ю)\s*$", "", out, flags=re.I).strip(" ,;:-")
        out = re.sub(r"\bдо\s+\d+(?:[.,]\d+)?\s*$", "", out, flags=re.I).strip(" ,;:-")
        prev_adj = None
        while out and out != prev_adj:
            prev_adj = out
            out = _RU_DANGLING_ADJ_END_RE.sub("", out).strip(" ,;:-")
    if out.count('"') % 2 == 1:
        out = out.rsplit('"', 1)[0].rstrip(" ,;:-")
    if out.count("«") > out.count("»"):
        out = out.rsplit("«", 1)[0].rstrip(" ,;:-")
    if out.count("“") > out.count("”"):
        out = out.rsplit("“", 1)[0].rstrip(" ,;:-")
    return out


def _sanitize_digest_clause_text(text: str, lang: str) -> str:
    out = re.sub(r"\s+", " ", (text or "").strip()).strip(" ,;:-—")
    if not out:
        return ""
    out = re.sub(r"\bannounced planned to\b", "announced plans to", out, flags=re.I)
    out = re.sub(r"\bhas released\b", "released", out, flags=re.I)
    out = re.sub(r"\bhas launched\b", "launched", out, flags=re.I)
    out = re.sub(r"\bhave\s+([A-Za-z][A-Za-z'’\-]{2,}(?:ed|en))\b", r"\1", out, flags=re.I)
    out = re.sub(r"\bthree new personality\b", "three new personalities", out, flags=re.I)
    out = re.sub(r"\b([A-Za-zА-Яа-яЁё]+)\.(\d+)\b", r"\1 \2", out)
    out = re.sub(r"\s+", " ", out).strip(" ,;:-—")
    return out


def _fit_clause_words(text: str, lang: str, max_clause_chars: int) -> str:
    def _finalize(candidate: str) -> str:
        out = re.sub(r"\s+", " ", (candidate or "").strip()).strip(" ,;:-")
        if not out:
            return ""
        out = _trim_dangling_clause_tail(out, lang).strip(" ,;:-")
        out = _sanitize_digest_clause_text(out, lang)
        if not out or _digest_clause_has_forbidden_tail(out, lang):
            return ""
        return out

    raw = re.sub(r"\s+", " ", (text or "").strip()).strip(" ,;:-")
    if not raw:
        return ""
    out = _finalize(raw) or raw
    if lang == "ru":
        if max_clause_chars >= 100:
            cap = 18
        elif max_clause_chars >= 80:
            cap = 14
        elif max_clause_chars >= 64:
            cap = 10
        elif max_clause_chars >= 52:
            cap = 9
        else:
            cap = 8
    else:
        if max_clause_chars >= 100:
            cap = 16
        elif max_clause_chars >= 80:
            cap = 12
        elif max_clause_chars >= 64:
            cap = 9
        elif max_clause_chars >= 52:
            cap = 8
        else:
            cap = 7
    words = out.split()
    if len(words) <= cap:
        candidate = _finalize(out)
        if candidate:
            return candidate
        min_words = 5 if lang == "ru" else 4
        for take in range(len(words) - 1, min_words - 1, -1):
            candidate = _finalize(" ".join(words[:take]))
            if candidate:
                return candidate
        return ""
    min_words = 5 if lang == "ru" else 4
    for take in range(cap, min_words - 1, -1):
        candidate = _finalize(" ".join(words[:take]))
        if candidate:
            return candidate
    return ""


def _compact_clause_text(one_liner: str, category: str, lang: str, max_chars: Optional[int] = None) -> str:
    min_clause_chars = 20
    one = _compact_digest_oneliner(one_liner, lang)
    one = _normalize_digest_tense(one, lang)
    one = _strip_section_company_prefix(one, category, lang)
    if lang == "ru":
        one = re.sub(r"^\s*компания\s+", "", one, flags=re.I).strip()
        one = re.sub(r"^\s*ai\s+", "", one, flags=re.I).strip()
        one = re.sub(r"^\s*(?:было\s+обнаружено|выяснилось|оказалось)\s*,?\s*что\s+", "", one, flags=re.I).strip()
        one = re.sub(r"^\s*в\s+то\s+время\s+как\s+", "", one, flags=re.I).strip()
        one = re.sub(r"^\s*(?:и|а|но)\s+", "", one, flags=re.I).strip()
        one = re.sub(r"^\s*(?:сообщил(?:а|и)?|заявил(?:а|и)?|отметил(?:а|и)?)\s*,?\s*что\s+", "", one, flags=re.I).strip()
        joined = re.search(r"\b(присоединил(?:ся|ась|ись)\s+к\s+[A-Za-zА-Яа-яЁё0-9_.-]+)\b", one, flags=re.I)
        if joined:
            one = (joined.group(1) or "").strip()
    else:
        one = re.sub(r"^\s*ai\s+", "", one, flags=re.I).strip()
        one = re.sub(r"^\s*it\s+was\s+found\s+that\s+", "", one, flags=re.I).strip()
        one = re.sub(r"^\s*while\s+", "", one, flags=re.I).strip()
        one = re.sub(r"^\s*(?:and|but)\s+", "", one, flags=re.I).strip()
    if category != "Investments" and "," in one and len(one) > 72:
        lead = (one.split(",", 1)[0] or "").strip()
        if len(lead) >= 20:
            has_action = bool(
                (_RU_LINK_INSERT_RE.search(lead) or _RU_VERBISH_LINK_RE.search(lead))
                if lang == "ru"
                else (_EN_LINK_INSERT_RE.search(lead) or _EN_AUX_LINK_VERB_RE.search(lead))
            )
            if has_action and not _digest_clause_has_forbidden_tail(lead, lang):
                one = lead
    one = re.sub(r"\bon\s+[A-Z][a-z]+\s+\d{1,2}(?:,\s*\d{4})?\b", "", one).strip()
    one = re.sub(r"\b\d{1,2}\s+[а-яё]+\s+\d{4}\s+года\b", "", one, flags=re.I).strip()
    one = re.sub(r"(?<!\d),000\b", " 1,000", one)
    one = _sanitize_digest_clause_text(one, lang)
    one = re.sub(r"[.!?]+$", "", one or "").strip()
    before_trim = one
    one = _trim_dangling_clause_tail(one, lang)
    if len(one) < min_clause_chars and len(before_trim) >= min_clause_chars:
        tail_match = re.search(r"([A-Za-zА-Яа-яЁё0-9]{1,6})\s*$", before_trim)
        if tail_match:
            tail = (tail_match.group(1) or "").strip()
            # Preserve semantic suffixes like "feature A", "v2", "3.5" that look like a short token.
            if re.fullmatch(r"[A-Z0-9]{1,6}", tail):
                one = before_trim
    if lang == "ru":
        tokens = re.findall(r"[A-Za-zА-Яа-яЁё0-9]+", one)
        if len(tokens) <= 5 and _RU_DANGLING_VERB_END_RE.search(one):
            return ""

    def _finalize_clause(out: str) -> str:
        txt = (out or "").strip(" ,;:-")
        # Убрать мусор " link" в конце (остаток от разметки).
        txt = re.sub(r"\s+link\s*$", "", txt, flags=re.I).strip(" ,;:-")
        if not txt:
            return ""
        # Не допускать обрубки: конец на существительное/подлежащее без сказуемого.
        if lang == "ru" and re.search(r"\b(?:AI|система|инструмент|своей?|свою|своё|который|которая|необходимость)\s*$", txt, flags=re.I):
            return ""
        if lang == "ru" and re.search(r"\b(?:к Фонду|компании ИИ|присоединилась к Фонду)\s*$", txt, flags=re.I):
            return ""
        if lang == "en" and re.search(r"\b(?:AI|system|tool|its|their|which|link|due|omitting|introduced)\s*$", txt, flags=re.I):
            return ""
        if lang == "en" and re.search(r"\bfor its [A-Za-z]+\s*$", txt):
            return ""
        if lang == "en" and re.search(r"\b(?:that|as|while)\s+[A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,2}\s*$", txt):
            return ""
        if lang == "ru" and re.search(r"\b(?:что|где)\s+[А-ЯЁ][а-яё]+(?:\s+[А-ЯЁ][а-яё]+){0,2}\s*$", txt):
            return ""
        if lang == "ru" and _RU_DANGLING_VERB_END_RE.search(txt):
            if not re.search(r"\sи\s+(?:представил(?:а|и)?|объявил(?:а|и)?|запустил(?:а|и)?)\s*$", txt, flags=re.I):
                return ""
        if lang == "en":
            m = re.search(r"\bthat\s+(.+)$", txt, flags=re.I)
            if m:
                tail = (m.group(1) or "").strip()
                if tail and not (
                    _EN_LINK_INSERT_RE.search(tail)
                    or _EN_AUX_LINK_VERB_RE.search(tail)
                    or _EN_PARTICIPLE_LINK_RE.search(tail)
                ):
                    return ""
        else:
            m = re.search(r"\b(?:что|чтобы)\s+(.+)$", txt, flags=re.I)
            if m:
                tail = (m.group(1) or "").strip()
                if tail and not (_RU_LINK_INSERT_RE.search(tail) or _RU_VERBISH_LINK_RE.search(tail)):
                    return ""
        if lang == "en":
            has_action = bool(
                _EN_LINK_INSERT_RE.search(txt)
                or _EN_AUX_LINK_VERB_RE.search(txt)
            )
            if not has_action:
                return ""
        else:
            has_action = bool(_RU_LINK_INSERT_RE.search(txt) or _RU_VERBISH_LINK_RE.search(txt))
            if not has_action:
                return ""
        return txt if len(txt) >= min_clause_chars else ""

    max_clause_chars = max(40, int(max_chars or _DIGEST_COMPACT_CLAUSE_MAX_CHARS))
    if len(one) <= max_clause_chars:
        return _finalize_clause(one)
    cut = _take_complete_clause_up_to(one, max_clause_chars, lang)
    if not cut:
        # Адаптивная плотность: мягкая обрезка по слову; _finalize_clause отсечёт link/due/омitting/подчеркивает.
        soft_cap = max(44, min(max_clause_chars, _DIGEST_COMPACT_CLAUSE_SOFT_CAP))
        soft = one[:soft_cap].rstrip(" ,;:-")
        if " " in soft:
            soft = soft.rsplit(" ", 1)[0].rstrip(" ,;:-")
        soft = _trim_dangling_clause_tail(soft, lang)
        cut = soft if len(soft) >= min_clause_chars else ""
    if not cut:
        return ""
    cut = _trim_dangling_clause_tail(cut, lang)
    return _finalize_clause(cut)


def _digest_clause_has_forbidden_tail(plain_text: str, lang: str) -> bool:
    """True если клауз заканчивается на запрещённый обрубок — такой пункт не должен попадать в дайджест."""
    txt = re.sub(r"<[^>]+>", "", (plain_text or "").strip())
    txt = re.sub(r"\s+", " ", txt).strip(" ,;:-—")
    if not txt:
        return True
    if txt.count('"') % 2 == 1 or txt.count("«") > txt.count("»") or txt.count("“") > txt.count("”"):
        return True
    if re.search(r"[—-](?:\s|\"|')*$", txt):
        return True
    if lang == "ru":
        if _RU_DANGLING_TAIL_RE.search(txt):
            return True
        if _RU_BLAND_CLAUSE_RE.search(txt):
            return True
    else:
        if _EN_DANGLING_TAIL_RE.search(txt):
            return True
        if _EN_BLAND_CLAUSE_RE.search(txt):
            return True
    if lang == "ru":
        if re.search(r"\b(?:AI|система|инструмент|необходимость|подчеркивает|утверждает|к Фонду|компании ИИ)\s*$", txt, flags=re.I):
            return True
        if re.search(r"\b(?:теперь|уже|ещ[её]|около|примерно|почти|более|менее|до)\s*$", txt, flags=re.I):
            return True
        if re.search(r"\b(?:в качестве|с новым|годовом увеличении|в открытый доступ)\s*$", txt, flags=re.I):
            return True
        if re.search(r"\bпри\s+оценке(?:\s+в)?(?:\s+\d+(?:[.,]\d+)?)?\s*$", txt, flags=re.I):
            return True
        if re.search(r"\bс\s+\d+(?:[.,]\d+)?\s*$", txt, flags=re.I):
            return True
        if re.search(r"\b(?:в|на|по|при)\s+[А-Яа-яЁё]{5,}(?:ении|ании|ости|стве)\s*$", txt, flags=re.I):
            return True
        if re.search(r"\b(?:в|на|по|при)\s+сво(?:ем|ём|ей|их)\s*$", txt, flags=re.I):
            return True
        if _RU_DANGLING_ADJ_END_RE.search(txt):
            return True
        if re.search(r"\b[А-Яа-яЁё]{6,}(?:ируя|ывая|ивая|вши(?:сь)?|шись|аясь|ясь|уя|юя)\s*$", txt):
            return True
        if _RU_DANGLING_VERB_END_RE.search(txt) and not re.search(r"\sи\s+(?:представил(?:а|и)?|объявил(?:а|и)?|запустил(?:а|и)?)\s*$", txt, flags=re.I):
            return True
        if re.search(r"\b[А-Яа-яЁё]{4,}(?:ать|ять|еть|ить|ыть|уть|оть|чь|ти)\s*$", txt):
            return True
        if re.search(r"\b(?:что|чтобы)\s+[А-ЯЁ][а-яё]+(?:\s+[А-ЯЁ][а-яё]+){0,2}\s*$", txt):
            return True
        m_ru = re.search(r"\b(?:что|чтобы)\s+(.+)$", txt, flags=re.I)
        if m_ru:
            tail_ru = (m_ru.group(1) or "").strip()
            has_ru_predicate = bool(
                re.search(
                    r"\b(?:был(?:а|и)?|стал(?:а|и)?|доступен(?:а|ы)?|вырос(?:ла|ли)?|снизил(?:ся|ась|ись)?|"
                    r"увеличил(?:ся|ась|ись)?|получил(?:а|и)?|смог(?:ла|ли)?|может|могут|"
                    r"[А-Яа-яЁё]{4,}(?:л(?:а|и)?|ет|ют|ется|ются|лась|лись|лся))\b",
                    tail_ru,
                    flags=re.I,
                )
            )
            if not has_ru_predicate:
                return True
    else:
        if re.search(r"\b(?:link|due|omitting|introduced|including|AI|system|tool|its|their|which)\s*$", txt, flags=re.I):
            return True
        if re.search(r"\b(?:now|already|about|around|approximately|nearly|almost|up to|over|under|roughly)\s*$", txt, flags=re.I):
            return True
        if re.search(r"\b(?:in quarterly|with the new|reported significant|a browser-based|open-sourced an \d+(?:[.,]\d+)? billion)\s*$", txt, flags=re.I):
            return True
        if re.search(r"\bat\s+a\s+valuation\s+of(?:\s+\$?\d+(?:[.,]\d+)?)?\s*$", txt, flags=re.I):
            return True
        if re.search(r"\bthat\s*$", txt, flags=re.I):
            return True
        if re.search(r"\bfor its [A-Za-z]+\s*$", txt):
            return True
        if re.search(
            r"\b(?:announced|launched|released|introduced|expanded|planned|reported|discussed|compared|said|noted|formed|signed|acquired|raised|invested|updated|found|finds|entered|enter)\s*$",
            txt,
            flags=re.I,
        ):
            return True
        if re.search(r"\b(?:that|as|while)\s+[A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,2}\s*$", txt):
            return True
        m_en = re.search(r"\bthat\s+(.+)$", txt, flags=re.I)
        if m_en:
            tail_en = (m_en.group(1) or "").strip()
            has_en_predicate = bool(
                re.search(
                    r"\b(?:is|are|was|were|has|have|had|can|could|will|would|did|"
                    r"[a-z][a-z'’\-]{2,}(?:ed|en|ing|s))\b",
                    tail_en,
                    flags=re.I,
                )
            )
            if not has_en_predicate:
                return True
    if lang == "ru":
        if not (_RU_LINK_INSERT_RE.search(txt) or _RU_VERBISH_LINK_RE.search(txt)):
            return True
    else:
        if not (_EN_LINK_INSERT_RE.search(txt) or _EN_AUX_LINK_VERB_RE.search(txt)):
            return True
    return False


def _compact_clause_fingerprint(text: str) -> str:
    raw = (text or "").strip().lower()
    raw = re.sub(r"<[^>]+>", " ", raw)
    raw = re.sub(r"\b(has|have|had|recently|just|the|a|an|and|of|to|for|with|is|was|were)\b", " ", raw)
    raw = re.sub(r"\b(и|а|но|в|на|по|для|с|к|из|это|был[аио]?)\b", " ", raw)
    raw = re.sub(r"[^a-zа-яё0-9\s]", " ", raw)
    raw = re.sub(r"\s+", " ", raw).strip()
    return raw[:100]


def _build_compact_release_clause(rows: List[dict], lang: str) -> Tuple[str, List[dict]]:
    release_rows: List[dict] = []
    regular_rows: List[dict] = []
    seen_versions: set[str] = set()
    version_parts: List[str] = []
    for row in rows:
        one = (row.get("one") or "").strip()
        rel = _extract_release_rollup_entry(one, lang)
        if rel is None:
            regular_rows.append(row)
            continue
        version, _summary = rel
        key = (version or "").lower().strip()
        if not key or key in seen_versions:
            continue
        link = (row.get("post_link") or "").strip()
        if not link:
            regular_rows.append(row)
            continue
        seen_versions.add(key)
        version_html = _escape_telegram_html(version)
        href = html_lib.escape(link, quote=True)
        version_parts.append(f'<a href="{href}">{version_html}</a>')
        release_rows.append(row)
    if not version_parts:
        return "", rows
    release_limit = int(DIGEST_COMPACT_MAX_RELEASE_VERSIONS)
    if DIGEST_INCLUDE_ALL_EVENTS:
        release_limit = min(release_limit, 5)  # плотный дайджест: 4–5 версий в рулоне, как в эталоне 15.02–22.02
    if len(version_parts) > release_limit:
        version_parts = version_parts[:release_limit]
    prefix = "Released" if lang == "en" else "Релизы"
    clause = f"{prefix}: {', '.join(version_parts)}"
    release_ids = {id(r) for r in release_rows}
    leftovers = [r for r in rows if id(r) not in release_ids]
    return clause, leftovers


def _build_compact_section_line(cat: str, items: List[dict], lang: str) -> str:
    prepared_rows: List[dict] = []
    for idx, p in enumerate(items):
        one_raw = (p.get("one_liner") or p.get("one_liner_en") or p.get("one_liner_ru") or "").strip()
        if not one_raw:
            continue
        score = _score_digest_item(p, idx, len(items))
        prepared_rows.append(
            {
                "one": one_raw,
                "post_link": (p.get("post_url") or p.get("channel_post_url") or p.get("source_link") or p.get("link") or "").strip(),
                "score": float(score),
                "idx": idx,
            }
        )
    if not prepared_rows:
        return ""

    release_rollup_allowed = cat in {"Anthropic", "Cursor", "Gemini", "OpenAI", "OpenClaw"}
    clauses: List[dict] = []
    release_clause, rest_rows = _build_compact_release_clause(prepared_rows, lang) if release_rollup_allowed else ("", prepared_rows)
    if release_clause:
        clauses.append({"text": release_clause, "score": 999.0})

    seen_fp: set[str] = set()
    candidate_rows: List[dict] = []
    for row in rest_rows:
        score = float(row.get("score") or 0.0)
        if DIGEST_INCLUDE_ALL_EVENTS:
            min_score = float("-inf")
        else:
            min_score = float(DIGEST_COMPACT_MIN_SIGNAL_SCORE)
        if score < min_score:
            continue
        if cat == "Investments" and not _is_investment_item_text((row.get("one") or "").strip()):
            continue
        one = _compact_clause_text((row.get("one") or "").strip(), cat, lang)
        if not one:
            continue
        if cat == "Investments" and not _is_investment_item_text(one):
            continue
        fp = _compact_clause_fingerprint(one)
        if not fp or fp in seen_fp:
            continue
        seen_fp.add(fp)
        candidate_rows.append(
            {
                "one": one,
                "post_link": (row.get("post_link") or "").strip(),
                "score": score,
                "idx": int(row.get("idx") or 0),
            }
        )

    scored_rows: List[dict] = []
    if candidate_rows:
        base_lines = [r.get("one") or "" for r in candidate_rows]
        should_rewrite = bool(OPENAI_API_KEY) and (not DIGEST_INCLUDE_ALL_EVENTS) and len(base_lines) <= 40
        rewritten = _rewrite_digest_lines_llm_batched(base_lines, lang) if should_rewrite else list(base_lines)
        if len(rewritten) != len(candidate_rows):
            rewritten = list(base_lines)
        for i, row in enumerate(candidate_rows):
            one = _clean_compact_rewritten_clause(rewritten[i], lang)
            if not one:
                one = row.get("one") or ""
            one = _normalize_digest_tense(one, lang)
            if not one:
                continue
            if _digest_clause_has_forbidden_tail(one, lang):
                continue
            post_link = (row.get("post_link") or "").strip()
            if post_link:
                clause = _inline_post_link(one, post_link, lang)
            else:
                clause = _escape_telegram_html(one)
            scored_rows.append(
                {
                    "text": clause,
                    "score": float(row.get("score") or 0.0),
                    "idx": int(row.get("idx") or 0),
                }
            )
    if scored_rows:
        scored_rows.sort(key=lambda r: (float(r.get("score") or 0.0), -int(r.get("idx") or 0)), reverse=True)
        if DIGEST_INCLUDE_ALL_EVENTS:
            keep_limit = max(1, min(10, int(DIGEST_COMPACT_MAX_EVENTS_PER_SECTION)))
            keep_n = min(len(scored_rows), keep_limit)
        else:
            keep_limit = int(DIGEST_COMPACT_MAX_EVENTS_PER_SECTION)
            keep_n = max(1, keep_limit - (1 if release_clause else 0))
        kept = scored_rows[:keep_n]
        kept.sort(key=lambda r: int(r.get("idx") or 0))
        clauses.extend(kept)
    if not clauses:
        return ""
    title = _escape_telegram_html(_digest_category_title(cat, lang))
    if cat == "Investments":
        bullet = _tg_emoji_html(_DIGEST_INVEST_EMOJI_ID, "💸")
    else:
        bullet = "▪️"
    line_limit = int(DIGEST_COMPACT_MAX_LINE_CHARS)
    if DIGEST_INCLUDE_ALL_EVENTS:
        line_limit = min(line_limit, _DIGEST_INCLUDE_ALL_MAX_LINE_CHARS)
    while len(clauses) > 1:
        line_preview = f"{bullet} <b>{title}:</b> " + "; ".join(
            (c.get("text") or "").strip() for c in clauses if (c.get("text") or "").strip()
        )
        if _visible_text_len(line_preview) <= max(160, line_limit):
            break
        drop_idx = None
        drop_score = None
        for i, clause in enumerate(clauses):
            txt = (clause.get("text") or "").strip()
            if not txt:
                continue
            sc = float(clause.get("score") or 0.0)
            if drop_score is None or sc < drop_score:
                drop_score = sc
                drop_idx = i
        if drop_idx is None:
            break
        del clauses[drop_idx]
    body = "; ".join((c.get("text") or "").strip() for c in clauses if (c.get("text") or "").strip())
    if not body:
        return ""
    return f"{bullet} <b>{title}:</b> {body}"


def _compact_category_order(by_cat: Dict[str, List[dict]], lang: str) -> List[str]:
    non_invest = [c for c in by_cat.keys() if c != "Investments"]
    ai_cats = [c for c in non_invest if c != "Other"]
    ai_cats.sort(key=lambda c: _digest_category_title(c, lang).casefold())
    order = list(ai_cats)
    if "Other" in non_invest:
        order.append("Other")
    if "Investments" in by_cat:
        order.append("Investments")
    return order


def _compact_section_prefix_and_parts(line: str) -> Tuple[str, List[str]]:
    raw = (line or "").strip()
    if not raw:
        return "", []
    prefix = ""
    body = ""
    if "</b>" in raw:
        left, right = raw.split("</b>", 1)
        prefix = f"{left}</b>".strip()
        body = (right or "").strip()
    else:
        m = re.match(r"^(▪️|<tg-emoji[^>]*>.*?</tg-emoji>)\s+(.*)$", raw)
        if not m:
            return "", []
        prefix = (m.group(1) or "").strip()
        body = (m.group(2) or "").strip()
    if body.startswith(":"):
        body = body[1:].strip()
    parts = [p.strip() for p in body.split(";") if p.strip()]
    return prefix, parts


def _compact_section_clause_count(line: str) -> int:
    _prefix, parts = _compact_section_prefix_and_parts(line)
    return len(parts)


def _compact_drop_last_clause(line: str) -> str:
    prefix, parts = _compact_section_prefix_and_parts(line)
    if not prefix or len(parts) <= 1:
        return (line or "").strip()
    body = "; ".join(parts[:-1]).strip()
    if not body:
        return (line or "").strip()
    return f"{prefix} {body}".strip()


def _compact_trim_section_clause_once(sections: List[dict]) -> bool:
    best_idx = None
    best_key = None
    for i, sec in enumerate(sections):
        line = (sec.get("line") or "").strip()
        clause_count = _compact_section_clause_count(line)
        if clause_count <= 1:
            continue
        score = float(sec.get("score") or 0.0)
        key = (clause_count, _visible_text_len(line), -score)
        if best_key is None or key > best_key:
            best_key = key
            best_idx = i
    if best_idx is None:
        return False
    old_line = (sections[best_idx].get("line") or "").strip()
    new_line = _compact_drop_last_clause(old_line)
    if not new_line or new_line == old_line:
        return False
    sections[best_idx]["line"] = new_line
    return True


def _create_digest_completion(
    client: OpenAI,
    *,
    messages: list,
    temperature: float,
    max_tokens: int,
):
    preferred = (DIGEST_OPENAI_MODEL or OPENAI_MODEL).strip() or OPENAI_MODEL
    try:
        return llm_completion_with_retry(
            client,
            model=preferred,
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
        )
    except Exception as e:
        if preferred != OPENAI_MODEL:
            logger.warning("digest model %s failed, fallback to %s: %s", preferred, OPENAI_MODEL, e)
            return llm_completion_with_retry(
                client,
                model=OPENAI_MODEL,
                messages=messages,
                temperature=temperature,
                max_tokens=max_tokens,
            )
        raise


def _rebalance_key_posts_for_diversity(posts: List[dict], selected: List[dict], max_items: int) -> List[dict]:
    if not posts or not selected:
        return list(selected or [])
    by_key = {}
    score_by_key = {}
    idx_by_key = {}
    cat_by_key = {}
    for idx, p in enumerate(posts):
        key = _digest_post_key(p)
        if not key or key in by_key:
            continue
        by_key[key] = p
        score_by_key[key] = _score_digest_item(p, idx, len(posts))
        idx_by_key[key] = idx
        cat_by_key[key] = _infer_digest_category(p)

    selected_keys = []
    for p in selected:
        key = _digest_post_key(p)
        if key and key in by_key and key not in selected_keys:
            selected_keys.append(key)
    if not selected_keys:
        return list(selected)

    present_categories = []
    for cat in DIGEST_CATEGORIES:
        if cat == "Other":
            continue
        if any(cat_by_key.get(k) == cat for k in by_key):
            present_categories.append(cat)
    selected_categories = {cat_by_key.get(k, "Other") for k in selected_keys}
    missing = [cat for cat in present_categories if cat not in selected_categories]
    if not missing:
        return [by_key[k] for k in selected_keys]

    best_by_cat = {}
    for k, p in by_key.items():
        cat = cat_by_key.get(k, "Other")
        if cat not in missing or k in selected_keys:
            continue
        sc = score_by_key.get(k, 0.0)
        cur = best_by_cat.get(cat)
        if cur is None or sc > cur[0]:
            best_by_cat[cat] = (sc, k)

    for cat in missing:
        pair = best_by_cat.get(cat)
        if not pair:
            continue
        _cand_score, cand_key = pair
        if cand_key in selected_keys:
            continue
        if len(selected_keys) < max_items:
            selected_keys.append(cand_key)
            continue

        counts = {}
        for sk in selected_keys:
            c = cat_by_key.get(sk, "Other")
            counts[c] = counts.get(c, 0) + 1

        drop_key = None
        drop_score = None
        for sk in selected_keys:
            c = cat_by_key.get(sk, "Other")
            sc = score_by_key.get(sk, 0.0)
            if counts.get(c, 0) > 1 or c == "Other":
                if drop_score is None or sc < drop_score:
                    drop_key = sk
                    drop_score = sc
        if drop_key is None:
            for sk in selected_keys:
                c = cat_by_key.get(sk, "Other")
                if c == cat:
                    continue
                sc = score_by_key.get(sk, 0.0)
                if drop_score is None or sc < drop_score:
                    drop_key = sk
                    drop_score = sc
        if drop_key is None:
            continue
        selected_keys = [k for k in selected_keys if k != drop_key]
        selected_keys.append(cand_key)

    selected_keys = sorted(selected_keys, key=lambda k: idx_by_key.get(k, 0))[:max_items]
    return [by_key[k] for k in selected_keys if k in by_key]

_DIGEST_IMPORTANCE_COMPANY_RE = re.compile(
    r"\b(openai|anthropic|claude|gemini|google|microsoft|nvidia|meta|xai|mistral|openclaw|chatgpt|gpt)\b",
    flags=re.I,
)
_DIGEST_IMPORTANCE_MONEY_RE = re.compile(
    r"((?:\$|€|£|¥)\s?\d+(?:[.,]\d+)?(?:\s*(?:billion|million|bn|mn|m|k|млрд|млн|миллиард\w*|миллион\w*))?)"
    r"|\b\d+(?:[.,]\d+)?\s*(billion|million|млрд|млн|миллиард\w*|миллион\w*|%)\b",
    flags=re.I,
)
_DIGEST_FINANCE_AMOUNT_RE = re.compile(
    r"((?:\$|€|£|¥)\s?\d+(?:[.,]\d+)?(?:\s*(?:billion|million|bn|mn|m|k|млрд|млн|миллиард\w*|миллион\w*))?)"
    r"|\b\d+(?:[.,]\d+)?\s*(billion|million|млрд|млн|миллиард\w*|миллион\w*)\b",
    flags=re.I,
)
_DIGEST_IMPORTANCE_ACTION_RE = re.compile(
    r"\b(launched|released|ships|rolled out|announced|raises|invest|funding|acquired|preview|beta|update|launch|release|показал|представил|запустил|выпустил|инвест|привлек|анонс|обнов)\w*\b",
    flags=re.I,
)
_DIGEST_INVEST_WORD_RE = re.compile(
    r"\b(series\s+[a-z]|funding|round|raised|raises|invested|investment|valuation|deal|"
    r"seed|financing|funded|committed|commitment|"
    r"раунд\w*|привлек\w*|инвест\w*|оценк\w*|сделк\w*|посевн\w*|финансирован\w*|привлечени\w*)\b",
    flags=re.I,
)
_DIGEST_HIGH_SIGNAL_RE = re.compile(
    r"\b("
    r"launched|released|shipped|rolled out|announced|introduced|acquired|signed|opened|"
    r"security|fix(?:ed)?|patched|"
    r"запустил|выпустил|представил|объявил|подписал|открыл|исправил|устранил|релиз"
    r")\w*\b",
    flags=re.I,
)
_DIGEST_LOW_SIGNAL_RE = re.compile(
    r"\b("
    r"reportedly|according to|sources|rumor|might|could|may|discussion|discussed|"
    r"insight|analysis|opinion|paper|study|thread|"
    r"по сообщениям|по данным|согласно источникам|слух|обсуждени|разбор|анализ|исследован"
    r")\b",
    flags=re.I,
)
_DIGEST_VERSION_RE = re.compile(
    r"\bv?\d+\.\d+(?:\.\d+)?(?:-(?:alpha|beta|rc)\.\d+)?\b",
    flags=re.I,
)
_DIGEST_NON_VERSION_TRAIL_RE = re.compile(
    r"^\s*(?:million|billion|thousand|percent|%|commits?|tokens?|users?|employees?|workers?|"
    r"миллион(?:ов|а)?|млрд|тысяч(?:а|и)?|процент(?:ов|а)?|коммит(?:ов|а)?|токен(?:ов|а)?)\b",
    flags=re.I,
)
_DIGEST_INVEST_STRICT_RE = re.compile(
    r"\b(series\s+[a-z]|funding|round|raised|raises|invest(?:ed|ment)?|valuation|seed|"
    r"раунд\w*|привлек\w*|инвест\w*|оценк\w*|посевн\w*|финансирован\w*|привлечени\w*)\b",
    flags=re.I,
)
_DIGEST_CEO_SIGNAL_RE = re.compile(
    r"\b(ceo|founder|co-?founder|president|cto|cfo|chair|head|chief|основател|соосновател|президент|глава|директор|гендиректор)\b",
    flags=re.I,
)
_DIGEST_MINOR_PATCH_RE = re.compile(
    r"\b(v?\d+\.\d+\.\d+)\b|(?:patch|hotfix|bugfix|fixes|исправлен|патч)",
    flags=re.I,
)
_DIGEST_RELEASE_SIGNAL_RE_EN = re.compile(
    r"\b(released|shipped|rolled out|introduced|launched|version|beta|rc)\b",
    flags=re.I,
)
_DIGEST_RELEASE_SIGNAL_RE_RU = re.compile(
    r"\b(выпустил|выпустила|вышел|вышла|релиз|верси|бета|обновлени)\w*\b",
    flags=re.I,
)
_DIGEST_RELEASE_LEAD_RE_EN = re.compile(
    r"^\s*(?:released|shipped|rolled out|introduced|launched)\s+",
    flags=re.I,
)
_DIGEST_RELEASE_LEAD_RE_RU = re.compile(
    r"^\s*(?:выпустил[аи]?|выш[её]л[аи]?|представил[аи]?|запустил[аи]?|обновил[аи]?)\s+",
    flags=re.I,
)
_DIGEST_KNOWN_COMPANY_PREFIX_RE = re.compile(
    r"^\s*(?:openai|anthropic|openclaw|gemini|google(?:\s+deepmind)?|meta|microsoft|nvidia|apple|mistral|stability(?:\s+ai)?|hugging\s*face)\s*[:\-]?\s*",
    flags=re.I,
)


def _is_investment_item_text(text: str) -> bool:
    raw = (text or "").strip().lower()
    if not raw:
        return False
    has_money = bool(_DIGEST_FINANCE_AMOUNT_RE.search(raw))
    has_strict_words = bool(_DIGEST_INVEST_STRICT_RE.search(raw))
    if not has_strict_words:
        return False
    # Accept explicit financing terms without exact amount, but avoid generic "deal" noise.
    return has_money or "valuation" in raw or "seed" in raw or "посевн" in raw


def _find_release_version_match(text: str) -> Optional[re.Match]:
    raw = text or ""
    if not raw:
        return None
    for match in _DIGEST_VERSION_RE.finditer(raw):
        tail = raw[match.end() : match.end() + 24]
        if _DIGEST_NON_VERSION_TRAIL_RE.search(tail):
            continue
        return match
    return None


def _has_release_version_token(text: str) -> bool:
    return _find_release_version_match(text) is not None


def _normalize_release_version_token(token: str) -> str:
    raw = (token or "").strip()
    if not raw:
        return ""
    if raw.lower().startswith("v"):
        return raw
    return "v" + raw


def _release_signal_re(lang: str) -> re.Pattern:
    return _DIGEST_RELEASE_SIGNAL_RE_RU if lang == "ru" else _DIGEST_RELEASE_SIGNAL_RE_EN


def _release_lead_re(lang: str) -> re.Pattern:
    return _DIGEST_RELEASE_LEAD_RE_RU if lang == "ru" else _DIGEST_RELEASE_LEAD_RE_EN


_DIGEST_RELEASE_STRICT_CONTEXT_EN_RE = re.compile(
    r"^\s*(?:(?:[A-Z][A-Za-z0-9&.+-]*|[A-Z]{2,})\s+){0,4}"
    r"(?:released|shipped|rolled out|launched|introduced|version|v\d+\.\d+|release)\b",
    flags=re.I,
)
_DIGEST_RELEASE_STRICT_CONTEXT_RU_RE = re.compile(
    r"^\s*(?:компания\s+)?(?:(?:[A-ZА-ЯЁ][A-Za-zА-Яа-яЁё0-9&.+-]*)\s+){0,4}"
    r"(?:релиз(?:ы)?|выпустил(?:а|и)?|выш[её]л(?:а|и)?|запустил(?:а|и)?|"
    r"представил(?:а|и)?\s+верси|версия|обновил(?:а|и)?|обновление)\b",
    flags=re.I,
)


def _has_release_strict_context(one_liner: str, lang: str) -> bool:
    one = (one_liner or "").strip()
    if not one:
        return False
    rx = _DIGEST_RELEASE_STRICT_CONTEXT_RU_RE if lang == "ru" else _DIGEST_RELEASE_STRICT_CONTEXT_EN_RE
    return bool(rx.search(one))


def _extract_release_rollup_entry(one_liner: str, lang: str) -> Optional[Tuple[str, str]]:
    one = (one_liner or "").strip()
    if not one:
        return None
    if not _release_signal_re(lang).search(one):
        return None
    if not _has_release_strict_context(one, lang):
        return None
    m = _find_release_version_match(one)
    if not m:
        return None
    version_raw = (m.group(0) or "").strip()
    if not version_raw:
        return None
    version = _normalize_release_version_token(version_raw)

    summary = _release_lead_re(lang).sub("", one, count=1).strip()
    summary = re.sub(r"^\s*(?:version|версия)\s*", "", summary, flags=re.I).strip()
    summary = summary.replace(version_raw, "", 1).strip()
    summary = _DIGEST_KNOWN_COMPANY_PREFIX_RE.sub("", summary, count=1).strip()
    summary = re.sub(r"^\s*[-—:,\.\)\(]+", "", summary).strip()
    summary = re.sub(r"\s+", " ", summary).strip()
    if not summary:
        summary = "релиз с обновлениями" if lang == "ru" else "release update"
    summary = _compact_digest_oneliner(summary, lang)
    summary = re.sub(r"[.!?]+$", "", summary).strip()
    if not summary:
        summary = "релиз с обновлениями" if lang == "ru" else "release update"
    return version, summary


def _build_release_rollup_rows(
    rows: List[dict],
    lang: str,
) -> Tuple[List[dict], List[dict]]:
    release_rows = []
    regular_rows = []
    for row in rows:
        one = (row.get("one") or "").strip()
        rel = _extract_release_rollup_entry(one, lang)
        if rel is None:
            regular_rows.append(row)
            continue
        version, summary = rel
        release_rows.append(
            {
                "version": version,
                "summary": summary,
                "post_link": (row.get("post_link") or "").strip(),
                "score": float(row.get("score") or 0.0),
                "idx": int(row.get("idx") or 0),
            }
        )
    if len(release_rows) < 2:
        # Keep original rows unchanged when there are not enough release items for rollup.
        return [], rows

    best_by_version: Dict[str, dict] = {}
    for r in release_rows:
        key = (r.get("version") or "").lower()
        cur = best_by_version.get(key)
        if cur is None:
            best_by_version[key] = r
            continue
        if float(r.get("score") or 0.0) > float(cur.get("score") or 0.0):
            best_by_version[key] = r

    selected = list(best_by_version.values())
    selected.sort(key=lambda x: (float(x.get("score") or 0.0), -int(x.get("idx") or 0)), reverse=True)
    selected = selected[:5]
    selected.sort(key=lambda x: int(x.get("idx") or 0))

    lead = "▪️ Были реализованы версии:" if lang == "ru" else "▪️ Releases delivered this week:"
    lines = [lead]
    for r in selected:
        version_html = _escape_telegram_html(r.get("version") or "")
        summary_html = _escape_telegram_html(r.get("summary") or "")
        link = (r.get("post_link") or "").strip()
        if link:
            href = html_lib.escape(link, quote=True)
            lines.append(f'— <a href="{href}">{version_html}</a>: {summary_html}')
        else:
            lines.append(f"— {version_html}: {summary_html}")

    rollup_score = max(float(r.get("score") or 0.0) for r in selected) + 0.6
    rollup = [{"line": "\n".join(lines), "score": rollup_score, "idx": min(int(r.get("idx") or 0) for r in selected)}]
    return rollup, regular_rows


def _categorize_posts_llm(posts: List[dict]) -> List[str]:
    """Один вызов LLM: присвоить каждой новости категорию. Возвращает список категорий в том же порядке."""
    if not posts:
        return []
    if not OPENAI_API_KEY:
        return [_infer_digest_category(p) for p in posts]
    lines = []
    for i, p in enumerate(posts, 1):
        one = (p.get("one_liner") or p.get("one_liner_en") or p.get("one_liner_ru") or "").strip()[:200]
        link = (p.get("link") or "").strip()[:80]
        lines.append(f"{i}. {one} | {link}")
    user = "Assign each line to exactly one category. Categories: " + ", ".join(DIGEST_CATEGORIES) + ".\nReply with one category per line, same order (e.g. 1. OpenAI\\n2. Other).\n\n" + "\n".join(lines)
    client = _get_client_en()
    try:
        resp = _create_digest_completion(
            client,
            messages=[
                {"role": "system", "content": "You assign AI/tech news to a single company category. Reply only with one category per line, same number of lines as input."},
                {"role": "user", "content": user},
            ],
            temperature=0.1,
            max_tokens=400,
        )
        text = (resp.choices[0].message.content or "").strip()
        out = []
        for line in text.splitlines():
            line = line.strip()
            for c in DIGEST_CATEGORIES:
                if c.lower() in line.lower():
                    out.append(c)
                    break
            else:
                out.append("Other")
        if len(out) < len(posts):
            out.extend(["Other"] * (len(posts) - len(out)))
        out = out[: len(posts)]
        resolved = []
        for i, p in enumerate(posts):
            llm_cat = out[i] if i < len(out) else "Other"
            inferred = _infer_digest_category(p)
            if inferred == "Investments" and llm_cat != "Investments":
                resolved.append("Investments")
                continue
            if inferred == "Gemini" and llm_cat in {"Google", "Other"}:
                resolved.append("Gemini")
                continue
            if llm_cat == "Other" and inferred != "Other":
                resolved.append(inferred)
                continue
            resolved.append(llm_cat)
        return resolved
    except Exception as e:
        logger.warning("digest categorize: fallback в 'Other' для %s постов: %s", len(posts), e)
        return [_infer_digest_category(p) for p in posts]


def _normalize_digest_link(link: str) -> str:
    raw = (link or "").strip()
    if not raw:
        return ""
    try:
        p = urlsplit(raw)
        path = (p.path or "/").rstrip("/") or "/"
        return urlunsplit((p.scheme.lower(), p.netloc.lower(), path, "", ""))
    except Exception:
        return raw


def _digest_post_key(post: dict) -> str:
    for key in ("source_link", "link", "post_url"):
        val = _normalize_digest_link(post.get(key) or "")
        if val:
            return val
    one = (post.get("one_liner") or post.get("one_liner_en") or post.get("one_liner_ru") or "").strip().lower()
    return re.sub(r"\s+", " ", one)[:220]


def _score_digest_item(post: dict, idx: int, total: int) -> float:
    one = (post.get("one_liner") or post.get("one_liner_en") or post.get("one_liner_ru") or "").strip()
    txt = one.lower()
    score = 0.0
    if _DIGEST_IMPORTANCE_COMPANY_RE.search(txt):
        score += 1.8
    if _DIGEST_IMPORTANCE_MONEY_RE.search(txt):
        score += 3.2
    if _DIGEST_INVEST_WORD_RE.search(txt):
        score += 1.4
    if _DIGEST_HIGH_SIGNAL_RE.search(txt):
        score += 2.8
    if _DIGEST_IMPORTANCE_ACTION_RE.search(txt):
        score += 1.4
    if _has_release_version_token(txt):
        score += 0.8
    if _DIGEST_CEO_SIGNAL_RE.search(txt):
        score += 1.2
    if _DIGEST_LOW_SIGNAL_RE.search(txt):
        score -= 2.6
    if _DIGEST_MINOR_PATCH_RE.search(txt):
        score -= 0.9
    score += _digest_source_quality_adjustment(post)
    # Newer posts (list is usually oldest -> newest) get small boost.
    score += (idx + 1) / max(1.0, float(total)) * 0.9
    # Slightly reward concise posts in digest.
    score += max(0.0, 1.1 - min(len(one), 240) / 190.0)
    return score


def _select_key_posts_heuristic(posts: List[dict], max_items: int) -> List[dict]:
    if len(posts) <= max_items:
        return list(posts)
    scored = []
    total = len(posts)
    seen = set()
    for idx, p in enumerate(posts):
        key = _digest_post_key(p)
        if key in seen:
            continue
        seen.add(key)
        scored.append((_score_digest_item(p, idx, total), idx, p))
    scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
    selected = [p for _s, _i, p in scored[:max_items]]
    selected.sort(key=lambda x: posts.index(x))
    return selected


def _select_key_posts_llm(posts: List[dict], max_items: int, lang: str) -> Optional[List[dict]]:
    if len(posts) <= max_items or not OPENAI_API_KEY:
        return None
    lines = []
    for i, p in enumerate(posts, 1):
        one = (p.get("one_liner") or p.get("one_liner_en") or p.get("one_liner_ru") or "").strip()[:220]
        link = (p.get("source_link") or p.get("link") or "").strip()[:120]
        lines.append(f"{i}. {one} | {link}")
    lang_hint = "Russian" if lang == "ru" else "English"
    user = (
        f"Select up to {max_items} most important and diverse news lines for a weekly digest.\n"
        "Prioritize official releases, major launches, funding/deals, high-impact incidents, and executive statements.\n"
        "De-prioritize rumors, speculative reports, opinion/analysis pieces, and repetitive minor patch notes.\n"
        "Avoid near-duplicates and minor repetitive items.\n"
        f"Text language: {lang_hint}.\n"
        "Reply ONLY as comma-separated line numbers in descending importance, e.g. 12,5,1,7.\n\n"
        + "\n".join(lines)
    )
    client = _get_client_en()
    try:
        resp = _create_digest_completion(
            client,
            messages=[
                {
                    "role": "system",
                    "content": "You are an editor selecting the most important weekly AI news. Output only comma-separated indices.",
                },
                {"role": "user", "content": user},
            ],
            temperature=0.1,
            max_tokens=120,
        )
        text = (resp.choices[0].message.content or "").strip()
        idxs = []
        for tok in re.split(r"[,\s]+", text):
            if tok.isdigit():
                i = int(tok)
                if 1 <= i <= len(posts) and i not in idxs:
                    idxs.append(i)
        if not idxs:
            return None
        selected = [posts[i - 1] for i in idxs[:max_items]]
        return selected
    except Exception as e:
        logger.warning("digest key selection: LLM fallback to heuristic (%s items): %s", len(posts), e)
        return None


def _select_key_posts(posts: List[dict], max_items: int, lang: str) -> List[dict]:
    if not DIGEST_KEY_SELECTION_ENABLED or max_items <= 0 or len(posts) <= max_items:
        return list(posts)
    llm_selected = _select_key_posts_llm(posts, max_items, lang=lang)
    if llm_selected:
        return _rebalance_key_posts_for_diversity(posts, llm_selected, max_items)
    heuristic = _select_key_posts_heuristic(posts, max_items)
    return _rebalance_key_posts_for_diversity(posts, heuristic, max_items)


def _filter_posts_by_keys(posts: List[dict], selected_keys: set[str], max_items: int) -> List[dict]:
    if not posts or not selected_keys:
        return []
    out = []
    seen = set()
    for p in posts:
        key = _digest_post_key(p)
        if not key or key not in selected_keys or key in seen:
            continue
        seen.add(key)
        out.append(p)
        if len(out) >= max_items:
            break
    return out


def _digest_source_key(post: dict) -> str:
    return _normalize_digest_link((post or {}).get("source_link") or (post or {}).get("link") or "")


def _build_digest_source_map(posts: List[dict]) -> Tuple[Dict[str, dict], List[str]]:
    by_key: Dict[str, dict] = {}
    order: List[str] = []
    for p in posts or []:
        if not isinstance(p, dict):
            continue
        key = _digest_source_key(p) or _digest_post_key(p)
        if not key:
            continue
        if key not in by_key:
            order.append(key)
        by_key[key] = dict(p)
    return by_key, order


def _topic_fingerprint_from_post(post: dict, lang: str) -> str:
    one = (post.get("one_liner") or post.get("one_liner_en") or post.get("one_liner_ru") or "").strip()
    if not one:
        return ""
    compact = _compact_digest_oneliner(one, lang)
    compact = re.sub(r"\bv?\d+\.\d+(?:\.\d+)?(?:-[a-z0-9.]+)?\b", "", compact, flags=re.I)
    return _compact_clause_fingerprint(compact)


def _fingerprint_is_dedupe_eligible(fp: str) -> bool:
    # Very short signatures over-collapse unrelated events.
    norm = (fp or "").strip()
    if len(norm) < 28:
        return False
    return len([tok for tok in norm.split() if tok]) >= 4


def _dedupe_source_keys_by_topic(keys: List[str], by_key: Dict[str, dict], lang: str) -> List[str]:
    out: List[str] = []
    seen_fp: set[str] = set()
    for key in keys:
        row = by_key.get(key) or {}
        fp = _topic_fingerprint_from_post(row, lang)
        if fp and not _fingerprint_is_dedupe_eligible(fp):
            fp = ""
        if fp and fp in seen_fp:
            continue
        if fp:
            seen_fp.add(fp)
        out.append(key)
    return out


def _select_aligned_digest_posts(
    posts_en: List[dict],
    posts_ru: List[dict],
    *,
    max_items: int,
) -> Tuple[List[dict], List[dict]]:
    by_en, order_en = _build_digest_source_map(posts_en)
    by_ru, order_ru = _build_digest_source_map(posts_ru)
    if not by_en or not by_ru:
        return [], []

    common = [k for k in order_en if k in by_ru]
    if not common:
        common = [k for k in order_ru if k in by_en]
    if not common:
        return [], []

    merged_by_key: Dict[str, dict] = {}
    merged: List[dict] = []
    for key in common:
        base = dict(by_en.get(key) or by_ru.get(key) or {})
        if not base:
            continue
        base["_pair_key"] = key
        merged_by_key[key] = base
        merged.append(base)
    if not merged:
        return [], []

    if not DIGEST_INCLUDE_ALL_EVENTS:
        common = _dedupe_source_keys_by_topic(common, merged_by_key, "en")
        if not common:
            return [], []

    if DIGEST_INCLUDE_ALL_EVENTS:
        selected_keys = list(common)
    else:
        merged_for_select = [merged_by_key[k] for k in common if k in merged_by_key]
        selected = _select_key_posts(merged_for_select, max_items=max_items, lang="en")
        selected_keys: List[str] = []
        for row in selected:
            key = (row.get("_pair_key") or "").strip() or _digest_source_key(row) or _digest_post_key(row)
            if key and key in by_en and key in by_ru and key not in selected_keys:
                selected_keys.append(key)
        if not selected_keys:
            selected_keys = common[:max_items]

    selected_en = [by_en[k] for k in selected_keys if k in by_en]
    selected_ru = [by_ru[k] for k in selected_keys if k in by_ru]
    if not selected_en or not selected_ru:
        return [], []
    return selected_en, selected_ru


_DIGEST_DISTINCT_MIN_ITEMS_FOR_LLM = int(DIGEST_DISTINCT_LLM_MIN_ITEMS)
_DIGEST_DISTINCT_MAX_ITEMS_FOR_LLM = int(DIGEST_DISTINCT_LLM_MAX_ITEMS)
_DIGEST_DISTINCT_MAX_KEEP = int(DIGEST_DISTINCT_MAX_KEEP)


def _aligned_pair_key(en_post: dict, ru_post: dict, fallback_idx: int) -> str:
    key = _digest_source_key(en_post) or _digest_source_key(ru_post)
    if not key:
        key = _digest_post_key(en_post) or _digest_post_key(ru_post) or f"pair:{fallback_idx}"
    return key


def _dedupe_aligned_pairs_heuristic(pairs: List[dict]) -> List[dict]:
    if not pairs:
        return []
    best_by_fp: Dict[str, dict] = {}
    ordered_misc: List[dict] = []
    for row in pairs:
        en_post = row.get("en") or {}
        fp = _topic_fingerprint_from_post(en_post, "en")
        if fp and not _fingerprint_is_dedupe_eligible(fp):
            fp = ""
        if not fp:
            ordered_misc.append(row)
            continue
        prev = best_by_fp.get(fp)
        if prev is None or float(row.get("score") or 0.0) > float(prev.get("score") or 0.0):
            best_by_fp[fp] = row
    deduped = list(best_by_fp.values()) + ordered_misc
    deduped.sort(key=lambda r: int(r.get("idx") or 0))
    return deduped


def _select_distinct_aligned_pairs_llm(pairs: List[dict], max_keep: int) -> List[dict]:
    if not pairs:
        return []
    if not OPENAI_API_KEY:
        return list(pairs[:max_keep])
    sample = list(pairs)
    if len(sample) > _DIGEST_DISTINCT_MAX_ITEMS_FOR_LLM:
        sample = sorted(sample, key=lambda r: (float(r.get("score") or 0.0), -int(r.get("idx") or 0)), reverse=True)
        sample = sorted(sample[:_DIGEST_DISTINCT_MAX_ITEMS_FOR_LLM], key=lambda r: int(r.get("idx") or 0))
    if len(sample) < _DIGEST_DISTINCT_MIN_ITEMS_FOR_LLM:
        return list(sample[:max_keep])

    lines: List[str] = []
    for i, row in enumerate(sample, 1):
        en_post = row.get("en") or {}
        cat = _infer_digest_category(en_post)
        one = (en_post.get("one_liner") or en_post.get("one_liner_en") or "").strip()
        one = _compact_digest_oneliner(one, "en")
        if len(one) > 120:
            one = one[:120].rstrip(" ,;:-")
        lines.append(f"{i}. [{cat}] {one}")

    keep_n = max(12, min(int(max_keep or _DIGEST_DISTINCT_MAX_KEEP), len(sample)))
    prompt = (
        "Select distinct weekly AI news events.\n"
        "Task:\n"
        "- Remove near-duplicates that describe the same underlying event.\n"
        "- Keep one strongest representative per event.\n"
        "- Keep category diversity.\n"
        f"- Return up to {keep_n} item numbers.\n"
        "Output format: comma-separated numbers only.\n\n"
        + "\n".join(lines)
    )
    client = _get_client_en()
    try:
        resp = _create_digest_completion(
            client,
            messages=[
                {
                    "role": "system",
                    "content": "You deduplicate weekly AI news events. Return only comma-separated item numbers.",
                },
                {"role": "user", "content": prompt},
            ],
            temperature=0.1,
            max_tokens=220,
        )
        text = (resp.choices[0].message.content or "").strip()
        ids: List[int] = []
        for tok in re.split(r"[,\s]+", text):
            if not tok.isdigit():
                continue
            n = int(tok)
            if 1 <= n <= len(sample) and n not in ids:
                ids.append(n)
        if not ids:
            return list(sample[:keep_n])
        picked = [sample[i - 1] for i in ids[:keep_n]]
        picked.sort(key=lambda r: int(r.get("idx") or 0))
        return picked
    except Exception as e:
        logger.warning("digest distinct LLM fallback to heuristic: %s", e)
        return list(sample[:keep_n])


def _select_distinct_aligned_digest_posts(
    posts_en: List[dict], posts_ru: List[dict], max_keep_override: Optional[int] = None
) -> Tuple[List[dict], List[dict]]:
    if not posts_en or not posts_ru:
        return list(posts_en), list(posts_ru)
    if not DIGEST_DISTINCT_ENABLED:
        return list(posts_en), list(posts_ru)
    max_keep = int(max_keep_override) if max_keep_override is not None else _DIGEST_DISTINCT_MAX_KEEP
    n = min(len(posts_en), len(posts_ru))
    pairs: List[dict] = []
    for i in range(n):
        en_post = posts_en[i] or {}
        ru_post = posts_ru[i] or {}
        score = max(
            _score_digest_item(en_post, i, n),
            _score_digest_item(ru_post, i, n),
        )
        pairs.append(
            {
                "idx": i,
                "key": _aligned_pair_key(en_post, ru_post, i),
                "en": en_post,
                "ru": ru_post,
                "score": float(score),
            }
        )

    pairs = _dedupe_aligned_pairs_heuristic(pairs)
    if len(pairs) >= _DIGEST_DISTINCT_MIN_ITEMS_FOR_LLM:
        pairs = _select_distinct_aligned_pairs_llm(pairs, max_keep=max_keep)
    en_out = [dict(p.get("en") or {}) for p in pairs]
    ru_out = [dict(p.get("ru") or {}) for p in pairs]
    return en_out, ru_out


def _digest_date_range_moscow(days: int) -> Tuple[datetime, datetime]:
    now = datetime.now(ZoneInfo("Europe/Moscow"))
    from_start = time.time() - days * 86400
    start = datetime.fromtimestamp(from_start, tz=ZoneInfo("Europe/Moscow"))
    return start, now


def _format_digest_header(lang: str, start: datetime, end: datetime) -> str:
    s_d = start.strftime("%d.%m")
    e_d = end.strftime("%d.%m")
    if lang == "ru":
        return f"Еженедельный дайджест новостей ({s_d}-{e_d})"
    return f"Weekly digest of news ({s_d}-{e_d})"


def _format_digest_header_html(lang: str, start: datetime, end: datetime) -> str:
    return f"<b>{_tg_emoji_html(_DIGEST_HEADER_EMOJI_ID, '📰')} {_escape_telegram_html(_format_digest_header(lang, start, end))}</b>"


_DIGEST_ONELINER_MAX_CHARS = 104
_DIGEST_MIN_WORDS = 4
_DIGEST_MIN_TEXT_CHARS = 24
_DIGEST_MIN_MAIN_CLAUSE_CHARS = 48

_SPLIT_SENTENCE_RE = re.compile(r"(?<=[.!?])\s+")

_RU_PREFIX_CLEANUP = (
    r"^\s*Published:\s*",
    r"^\s*По данным [^,]{1,120},\s*",
    r"^\s*По сообщениям [^,]{1,120},\s*",
    r"^\s*Согласно [^,]{1,120},\s*",
)
_EN_PREFIX_CLEANUP = (
    r"^\s*Published:\s*",
    r"^\s*According to [^,]{1,120},\s*",
    r"^\s*Reportedly,\s*",
)

_EN_TENSE_REWRITES = (
    (r"\bhas\s+raised\b", "raised"),
    (r"\bhave\s+raised\b", "raised"),
    (r"\bcan now automate\b", "started automating"),
    (r"\bis\s+launching\b", "launched"),
    (r"\bare\s+launching\b", "launched"),
    (r"\bhas\s+launched\b", "launched"),
    (r"\bhave\s+launched\b", "launched"),
    (r"\bannounces\b", "announced"),
    (r"\blaunches\b", "launched"),
    (r"\breleases\b", "released"),
    (r"\brolls out\b", "rolled out"),
    (r"\bships\b", "shipped"),
    (r"\breports\b", "reported"),
    (r"\bwarns\b", "warned"),
    (r"\bsays\b", "said"),
    (r"\bsecures\b", "secured"),
    (r"\braises\b", "raised"),
    (r"\binvests\b", "invested"),
    (r"\bexpands\b", "expanded"),
    (r"\bpartners with\b", "partnered with"),
    (r"\bintroduces\b", "introduced"),
    (r"\bdiscusses\b", "discussed"),
    (r"\bplans\b", "planned"),
    (r"\bforms\b", "formed"),
    (r"\brelaunches\b", "relaunched"),
    (r"\battends\b", "attended"),
    (r"\bnotes\b", "noted"),
)
_RU_TENSE_REWRITES = (
    (r"\bобъявляют\b", "объявили"),
    (r"\bзапускают\b", "запустили"),
    (r"\bпредставляют\b", "представили"),
    (r"\bвыпускают\b", "выпустили"),
    (r"\bобъявляет\b", "объявила"),
    (r"\bзапускает\b", "запустила"),
    (r"\bпредставляет\b", "представила"),
    (r"\bвыпускает\b", "выпустила"),
    (r"\bсообщает\b", "сообщила"),
    (r"\bговорит\b", "заявила"),
    (r"\bпредупреждает\b", "предупредил"),
    (r"\bпривлекает\b", "привлекла"),
    (r"\bинвестирует\b", "инвестировала"),
    (r"\bрасширяет\b", "расширила"),
    (r"\bобсуждает\b", "обсудила"),
    (r"\bпланирует\b", "планировала"),
    (r"\bзаключает\b", "заключила"),
    (r"\bобновляет\b", "обновила"),
    (r"\bлидируют\b", "лидировали"),
    (r"\bпосещает\b", "посетила"),
)
_EN_LINK_INSERT_RE = re.compile(
    r"\b(announced|announces|launched|launches|released|releases|rolled out|rolls out|shipped|ships|"
    r"reported|reports|said|says|secured|secures|raised|raises|invested|invests|expanded|expands|"
    r"partnered|partners|hosted|hosts|published|publishes|unveiled|unveils|introduced|introduces|"
    r"enabled|enables|patched|patches|signed|signs|developed|develops|implemented|implements|"
    r"intensified|intensifies|outlined|outlines|utilized|used|uses|addressed|addresses|addressing|"
    r"reached|reaches|supports|added|adds|improved|improves|removed|removes|discussed|discusses|"
    r"calls|calling|opened|opens|revealed|reveals|shows|showed|warned|warns|critiques|criticized|"
    r"criticizes|critiqued|attended|attends|proposed|proposes|debated|debates|acquired|acquires|"
    r"planned|plans|formed|forms|relaunched|relaunches|noted|notes|issued|issues|disrupted|disrupts|"
    r"retired|retires|retire|altered|alters|found|finds|lead|leads|led|entered|enter)\b",
    flags=re.I,
)
_RU_LINK_INSERT_RE = re.compile(
    r"\b(объявил(?:а|и|о)?|объявляет|запустил(?:а|и|о)?|запускает|представил(?:а|и|о)?|представляет|"
    r"выпустил(?:а|и|о)?|выпускает|сообщил(?:а|и|о)?|сообщает|заявил(?:а|и|о)?|заявляет|"
    r"привлек(?:ла|ли)?|привлекает|инвестировал(?:а|и)?|инвестирует|вложил(?:а|и)?|вкладывает|"
    r"расширил(?:а|и)?|расширяет|опубликовал(?:а|и)?|публикует|внедрил(?:а|и)?|внедряет|"
    r"подписал(?:а|и)?|подписывает|исправил(?:а|и)?|исправляет|включил(?:а|и)?|включает|"
    r"усилил(?:а|и)?|усиливает|использовал(?:а|и)?|использует|обозначил(?:а|и)?|обозначает|"
    r"обсудил(?:а|и)?|обсуждает|достиг(?:ла|ли)?|достигает|добавил(?:а|и)?|добавляет|"
    r"улучшил(?:а|и)?|улучшает|убрал(?:а|и)?|убирает|сотрудничает|сотрудничал(?:а|и)?|"
    r"разработал(?:а|и)?|разрабатывает|поддерживает|предупредил(?:а|и)?|предупреждает|"
    r"показывает|критикует|отметил(?:а|и)?|отмечает|предложил(?:а|и)?|предлагает|"
    r"раскрыл(?:а|и)?|раскрывает|выявил(?:а|и)?|выявляет|провел(?:а|и)?|провела|провели|"
    r"представили|объявили|выпустили|планирует|заключила|заключил(?:а|и|о)?|посетил(?:а|и|о)?|"
    r"присоединил(?:ся|ась|ись)?|"
    r"обнаружено|выявлено|найдено|зафиксировано|"
    r"выдал(?:а|и)?|назвал(?:а|и)?|создал(?:а|и)?|"
    r"обновил(?:а|и|о)?|обновила|лидируют|меняет)\b",
    flags=re.I,
)
_EN_AUX_LINK_VERB_RE = re.compile(
    r"\b(?:has|have|had|is|are|was|were|be|been)\s+([A-Za-z][A-Za-z'’\-]{2,}(?:ed|en))\b",
    flags=re.I,
)
_EN_PARTICIPLE_LINK_RE = re.compile(r"\b([A-Za-z][A-Za-z'’\-]{3,}(?:ed|ing))\b", flags=re.I)
_RU_VERBISH_LINK_RE = re.compile(
    r"\b([А-Яа-яЁё]{4,}(?:ил(?:а|и)?|ает|яют|ует|уют|ировал(?:а|и)?|ировала|ировали|ется|ются|лась|лись|лся))\b",
    flags=re.I,
)
_LINK_FALLBACK_WORD_RE = re.compile(r"\b[0-9A-Za-zА-Яа-яЁё][0-9A-Za-zА-Яа-яЁё'’\-]{1,}\b")
_EN_LINK_FALLBACK_STOPWORDS = {
    "a", "an", "the", "and", "or", "but", "to", "for", "with", "on", "in", "at", "from", "by", "of",
    "is", "are", "was", "were", "be", "been", "being", "has", "have", "had", "will", "would", "can", "could",
    "may", "might", "this", "that", "these", "those", "it", "its",
}
_RU_LINK_FALLBACK_STOPWORDS = {
    "и", "или", "но", "а", "в", "на", "по", "с", "к", "о", "об", "от", "из", "для", "при",
    "это", "этот", "эта", "эти", "тот", "та", "те", "что", "как", "у", "под", "над", "без",
}
_LINK_FALLBACK_SKIP_COMPANIES = {
    "openai", "anthropic", "google", "gemini", "microsoft", "meta", "mistral", "nvidia", "openclaw",
    "apple", "cursor", "stability", "hugging", "face", "allenai", "reddit", "ai",
}


def _is_link_token_disallowed(token: str, lang: str) -> bool:
    low = (token or "").strip().lower()
    if not low:
        return True
    if low.endswith("'s") or low.endswith("’s"):
        return True
    if low in {"was", "were", "is", "are", "be", "been", "было", "была", "были"}:
        return True
    if low in {"billion", "million", "investment", "funding", "инвестиция", "раунд", "финансирования"}:
        return True
    if re.fullmatch(r"\d+(?:[.,]\d+)?", low):
        return True
    if low in _LINK_FALLBACK_SKIP_COMPANIES:
        return True
    if lang == "en" and low in {"labs", "deepmind", "scaling", "policy", "including", "recent"}:
        return True
    return False


def _escape_telegram_html(text: str) -> str:
    return html_lib.escape(text or "", quote=False)


def _plain_text_from_html(text: str) -> str:
    raw = re.sub(r"<[^>]+>", "", (text or ""))
    raw = html_lib.unescape(raw)
    return re.sub(r"\s+", " ", raw).strip()


def _visible_text_len(text: str) -> int:
    raw = re.sub(r"<[^>]+>", "", (text or ""))
    raw = html_lib.unescape(raw)
    raw = raw.replace("\u200b", "")
    return len(raw)


def _build_omitted_rollup_clause(rows: List[dict], lang: str) -> str:
    snippets: List[str] = []
    for row in rows[:2]:
        txt = _plain_text_from_html((row or {}).get("text") or "")
        txt = re.sub(r"^[•▪●◦\-\*\s]+", "", txt)
        txt = re.sub(r"^(?:also|также)\s*:\s*", "", txt, flags=re.I)
        if len(txt) > 58:
            cut = txt[:58].rstrip(" ,;:-")
            if " " in cut:
                cut = cut.rsplit(" ", 1)[0].rstrip(" ,;:-")
            txt = cut
        txt = _trim_dangling_clause_tail(txt, lang)
        txt = txt.strip(" ,;:-")
        if txt:
            snippets.append(txt)
    if not snippets:
        return ""
    lead = "also" if lang == "en" else "также"
    return f"{lead}: " + "; ".join(snippets)


def _link_match_html(text: str, match: re.Match, href: str) -> str:
    left = _escape_telegram_html(text[: match.start()])
    verb = _escape_telegram_html(text[match.start() : match.end()])
    right = _escape_telegram_html(text[match.end() :])
    return f'{left}<a href="{href}">{verb}</a>{right}'


def _group_match_as_span(match: re.Match, group: int) -> Optional[re.Match]:
    if not match:
        return None
    start, end = match.span(group)
    if start < 0 or end <= start:
        return None
    class _SpanProxy:
        def __init__(self, s: int, e: int):
            self._s = s
            self._e = e

        def start(self) -> int:
            return self._s

        def end(self) -> int:
            return self._e

    return _SpanProxy(start, end)


def _fallback_content_word_match(text: str, lang: str) -> Optional[re.Match]:
    def _is_action_like(token: str) -> bool:
        low = (token or "").lower()
        if lang == "en":
            if low in {"major", "minor", "new", "latest", "global", "local", "researchers", "education"}:
                return False
            return bool(re.search(r"(?:ed|ing)$", low))
        return bool(re.search(r"(?:ил(?:а|и)?|ал(?:а|и)?|ает|яют|ует|уют|ировал(?:а|и)?|ется|ются|лась|лись|лся)$", low))

    stopwords = _RU_LINK_FALLBACK_STOPWORDS if lang == "ru" else _EN_LINK_FALLBACK_STOPWORDS
    for m in _LINK_FALLBACK_WORD_RE.finditer(text or ""):
        token = (m.group(0) or "").strip()
        if not token:
            continue
        low = token.lower()
        if low in stopwords:
            continue
        if _is_link_token_disallowed(token, lang):
            continue
        if not _is_action_like(token):
            continue
        return m
    return None


def _compact_digest_oneliner(text: str, lang: str) -> str:
    raw = (text or "").strip()
    if not raw:
        return "(нет текста)" if lang == "ru" else "(no text)"
    raw = re.sub(r"^[•▪●◦\-\*\s]+", "", raw)
    raw = raw.split("\n", 1)[0].strip()
    raw = re.sub(r"\s*[—-]\s*(link|ссылка)\s*$", "", raw, flags=re.I)
    raw = re.sub(r"^\s*(Pinned|Thread|Update)\s*:\s*", "", raw, flags=re.I)
    raw = re.sub(r"\bPinned:\s*", "", raw, flags=re.I).strip()
    cleanup = _RU_PREFIX_CLEANUP if lang == "ru" else _EN_PREFIX_CLEANUP
    for pattern in cleanup:
        raw = re.sub(pattern, "", raw, flags=re.I).strip()
    if lang == "ru":
        raw = re.sub(r"^\s*компания\s+", "", raw, flags=re.I).strip()

    raw = re.sub(r"\bannounced that\b", "announced", raw, flags=re.I)
    raw = re.sub(r"\breported that\b", "reported", raw, flags=re.I)
    raw = re.sub(r"\s+", " ", raw).strip()

    # Keep digest readable: first sentence only.
    # If first sentence is too short (e.g., "U.S."), keep one more clause.
    parts = _SPLIT_SENTENCE_RE.split(raw, maxsplit=1)
    first_sentence = (parts[0] or "").strip() if parts else ""
    if first_sentence:
        if len(first_sentence) >= _DIGEST_MIN_TEXT_CHARS or len(parts) == 1:
            raw = first_sentence
        else:
            tail = (parts[1] or "").strip() if len(parts) > 1 else ""
            raw = f"{first_sentence} {tail}".strip()

    # Remove common non-critical subordinate tails.
    if lang == "ru":
        raw = re.sub(r",\s*котор[^,.;:!?]*", "", raw, flags=re.I)
        raw = re.sub(r",\s*при этом[^,.;:!?]*", "", raw, flags=re.I)
        raw = re.sub(r",\s*где[^,.;:!?]*", "", raw, flags=re.I)
    else:
        raw = re.sub(r",\s*which[^,.;:!?]*", "", raw, flags=re.I)
        raw = re.sub(r",\s*while[^,.;:!?]*", "", raw, flags=re.I)
        raw = re.sub(r",\s*as [^,.;:!?]*", "", raw, flags=re.I)
    raw = re.sub(r"\s+", " ", raw).strip()

    if len(raw) <= _DIGEST_ONELINER_MAX_CHARS:
        return raw

    # Prefer one clear thought: for too long lines, use first major clause.
    if "," in raw:
        first_clause = (raw.split(",", 1)[0] or "").strip()
        if len(first_clause) >= _DIGEST_MIN_MAIN_CLAUSE_CHARS:
            raw = first_clause
            if len(raw) <= _DIGEST_ONELINER_MAX_CHARS:
                if not re.search(r"[.!?]$", raw):
                    raw += "."
                return raw

    # Prefer complete short clause over hard clipping.
    split_patterns = (
        (r",\s*(?:while|with|as|and|but)\b", r";", r":")
        if lang != "ru"
        else (r",\s*(?:при этом|и|но|а|где)\b", r";", r":")
    )
    for pattern in split_patterns:
        parts = re.split(pattern, raw, maxsplit=1, flags=re.I)
        cand = (parts[0] or "").strip() if parts else ""
        if cand and _DIGEST_MIN_TEXT_CHARS <= len(cand) <= _DIGEST_ONELINER_MAX_CHARS:
            if not re.search(r"[.!?]$", cand):
                cand += "."
            return cand

    cut = raw[:_DIGEST_ONELINER_MAX_CHARS].rstrip(" ,;:-")
    if " " in cut:
        cut = cut.rsplit(" ", 1)[0].rstrip(" ,;:-")
    cut = re.sub(r"\b(and|or|but|with|и|или|но|с)$", "", cut, flags=re.I).strip(" ,;:-")
    cut = re.sub(r"\b(is|are|was|were|that|which|as|to|of|for|что|чтобы|как|это|для|в|на|по|и|а|но)$", "", cut, flags=re.I).strip(" ,;:-")
    if not re.search(r"[.!?]$", cut):
        cut += "."
    return cut


def _normalize_digest_tense(text: str, lang: str) -> str:
    raw = (text or "").strip()
    if not raw:
        return raw
    if not DIGEST_FORCE_PAST_TENSE:
        return raw
    rewrites = _RU_TENSE_REWRITES if lang == "ru" else _EN_TENSE_REWRITES
    out = raw
    for pattern, replacement in rewrites:
        out = re.sub(pattern, replacement, out, flags=re.I)
    return re.sub(r"\s+", " ", out).strip()


def _inline_post_link(one_liner: str, post_link: str, lang: str) -> str:
    one = (one_liner or "").strip()
    link = (post_link or "").strip()
    if not one:
        return one
    if not link:
        return _escape_telegram_html(one)
    href = html_lib.escape(link, quote=True)
    verb_re = _RU_LINK_INSERT_RE if lang == "ru" else _EN_LINK_INSERT_RE
    for m in verb_re.finditer(one):
        token = (m.group(1) or "").strip() if m.lastindex else (m.group(0) or "").strip()
        if _is_link_token_disallowed(token, lang):
            continue
        span = _group_match_as_span(m, 1) if m.lastindex else m
        if span:
            return _link_match_html(one, span, href)

    if lang == "en":
        for aux in _EN_AUX_LINK_VERB_RE.finditer(one):
            token = (aux.group(1) or "").strip()
            if _is_link_token_disallowed(token, lang):
                continue
            aux_span = _group_match_as_span(aux, 1)
            if aux_span:
                return _link_match_html(one, aux_span, href)
        for part in _EN_PARTICIPLE_LINK_RE.finditer(one):
            token = (part.group(1) or "").strip()
            if _is_link_token_disallowed(token, lang):
                continue
            part_span = _group_match_as_span(part, 1)
            if part_span:
                return _link_match_html(one, part_span, href)
    else:
        for ru_verbish in _RU_VERBISH_LINK_RE.finditer(one):
            token = (ru_verbish.group(1) or "").strip()
            if _is_link_token_disallowed(token, lang):
                continue
            ru_span = _group_match_as_span(ru_verbish, 1)
            if ru_span:
                return _link_match_html(one, ru_span, href)

    fallback = _fallback_content_word_match(one, lang)
    if fallback:
        return _link_match_html(one, fallback, href)
    return _escape_telegram_html(one)


def _rewrite_digest_lines_llm(lines: List[str], lang: str) -> List[str]:
    if not lines:
        return []
    if not OPENAI_API_KEY:
        return list(lines)
    numbered = [f"{i+1}. {(ln or '').strip()}" for i, ln in enumerate(lines)]
    lang_name = "Russian" if lang == "ru" else "English"
    prompt = (
        f"Rewrite each line into one short {lang_name} news clause for a weekly digest bullet.\n"
        "Requirements:\n"
        "- Keep who + action + at most one concrete fact.\n"
        "- Keep names and key numbers/versions.\n"
        "- Drop filler, side context, and subordinate tails.\n"
        "- Prefer 6-16 words (hard max 20 words).\n"
        "- No ellipsis.\n"
        "- Do not invent facts.\n"
        "- Keep same order and same number of lines.\n"
        "Reply with one rewritten line per input line, no numbering, no quotes.\n\n"
        + "\n".join(numbered)
    )
    client = _get_client_en()
    try:
        resp = _create_digest_completion(
            client,
            messages=[
                {
                    "role": "system",
                    "content": "You rewrite news digest lines into short, complete, factual one-sentence entries. Keep order.",
                },
                {"role": "user", "content": prompt},
            ],
            temperature=0.2,
            max_tokens=900,
        )
        text = (resp.choices[0].message.content or "").strip()
        raw_out = [re.sub(r"^[\-\d\.\)\s]+", "", ln.strip()) for ln in text.splitlines() if ln.strip()]
        if len(raw_out) != len(lines):
            return list(lines)
        out = []
        for i, ln in enumerate(raw_out):
            ln = re.sub(r"\s+", " ", ln).strip()
            if not ln:
                ln = lines[i]
            ln = re.sub(r"\.\.\.$", ".", ln).strip()
            ln = re.sub(r"…+$", ".", ln).strip()
            if len(ln) < 20:
                ln = lines[i]
            out.append(ln)
        return out
    except Exception as e:
        logger.warning("digest rewrite: fallback to heuristic lines (%s): %s", lang, e)
        return list(lines)


def _rewrite_digest_lines_llm_batched(lines: List[str], lang: str, batch_size: int = 14) -> List[str]:
    if not lines:
        return []
    size = max(1, min(24, int(batch_size or 14)))
    out: List[str] = []
    for start in range(0, len(lines), size):
        chunk = lines[start : start + size]
        rewritten = _rewrite_digest_lines_llm(chunk, lang)
        if len(rewritten) != len(chunk):
            out.extend(chunk)
            continue
        out.extend(rewritten)
    return out


def _clean_compact_rewritten_clause(text: str, lang: str) -> str:
    min_chars = 14
    out = re.sub(r"\s+", " ", (text or "").strip()).strip(" \"'«»")
    if not out:
        return ""
    out = re.sub(r"\bannounced planned to\b", "announced plans to", out, flags=re.I)
    out = re.sub(r"\bare compared\b", "compared", out, flags=re.I)
    out = re.sub(r"\bAPI updated\b", "API updates", out, flags=re.I)
    out = re.sub(r"\bhas been found to\b", "was found to", out, flags=re.I)
    out = re.sub(r"\b([A-Z][a-z]+(?:\s+[A-Z][a-z]+)?)\s+are reportedly\b", r"\1 reportedly", out)
    out = re.sub(r"\.\.\.$", ".", out).strip()
    out = re.sub(r"…+$", ".", out).strip()
    out = re.sub(r"[.!?]+$", "", out).strip()
    out = _trim_dangling_clause_tail(out, lang)
    if out.endswith("'s"):
        out = out[:-2].rstrip(" ,;:-")
    if lang == "en" and re.search(r"\bthat\s+[A-Z][a-z]+(?:\s+[A-Z][a-z]+)?\s*$", out):
        return ""
    tokens = out.split()
    max_words = 12 if lang == "ru" else 10
    if len(tokens) > max_words:
        out = " ".join(tokens[:max_words]).rstrip(" ,;:-")
        out = _trim_dangling_clause_tail(out, lang)
    if len(out) < min_chars:
        return ""
    return out


def _is_digest_item_usable(post: dict) -> bool:
    one = (post.get("one_liner") or post.get("one_liner_en") or post.get("one_liner_ru") or "").strip()
    if not one:
        return False
    if re.search(r"\b(papers to watch|latest hf papers|weekly digest of news|еженедельный дайджест новостей)\b", one, flags=re.I):
        return False
    one = re.sub(r"^[•▪●◦\-\*\s]+", "", one)
    one = re.sub(r"\s*[—-]\s*(link|ссылка)\s*$", "", one, flags=re.I).strip()
    if not one:
        return False
    tokens = re.findall(r"[A-Za-zА-Яа-яЁё0-9]+", one)
    if len(tokens) < _DIGEST_MIN_WORDS and len(one) < _DIGEST_MIN_TEXT_CHARS:
        return False
    letters = re.findall(r"[A-Za-zА-Яа-яЁё]", one)
    if len(letters) < 6:
        return False
    low_signal = bool(_DIGEST_LOW_SIGNAL_RE.search(one))
    has_hard_signal = bool(
        _DIGEST_HIGH_SIGNAL_RE.search(one)
        or _DIGEST_IMPORTANCE_MONEY_RE.search(one)
        or _DIGEST_CEO_SIGNAL_RE.search(one)
        or _DIGEST_INVEST_WORD_RE.search(one)
        or _has_release_version_token(one)
        or _DIGEST_IMPORTANCE_ACTION_RE.search(one)
    )
    if low_signal and not has_hard_signal and len(one) < 90:
        return False
    return True


def _is_digest_item_minimally_usable(post: dict) -> bool:
    one = (post.get("one_liner") or post.get("one_liner_en") or post.get("one_liner_ru") or "").strip()
    if not one:
        return False
    if re.search(
        r"\b(papers to watch|latest hf papers|weekly digest of news|еженедельный дайджест новостей)\b",
        one,
        flags=re.I,
    ):
        return False
    one = re.sub(r"^[•▪●◦\-\*\s]+", "", one)
    one = re.sub(r"\s*[—-]\s*(link|ссылка)\s*$", "", one, flags=re.I).strip()
    if not one:
        return False
    letters = re.findall(r"[A-Za-zА-Яа-яЁё]", one)
    return len(letters) >= 4


def _prepare_digest_posts_with_reasons(posts: List[dict]) -> Tuple[List[dict], Dict[str, int]]:
    out: List[dict] = []
    key_to_idx: dict[str, int] = {}
    reasons = {"rejected_invalid": 0, "deduped_exact": 0}
    for post in posts or []:
        if not isinstance(post, dict):
            reasons["rejected_invalid"] += 1
            continue
        is_ok = _is_digest_item_minimally_usable(post) if DIGEST_INCLUDE_ALL_FIRST else _is_digest_item_usable(post)
        if not is_ok:
            reasons["rejected_invalid"] += 1
            continue
        row = dict(post)
        key = _digest_post_key(row)
        if key and key in key_to_idx:
            reasons["deduped_exact"] += 1
            out[key_to_idx[key]] = row
            continue
        if key:
            key_to_idx[key] = len(out)
        out.append(row)
    return out, reasons


def _prepare_digest_posts(posts: List[dict]) -> List[dict]:
    cleaned, _reasons = _prepare_digest_posts_with_reasons(posts)
    return cleaned


_LAST_DIGEST_PIPELINE_STATS: Dict[str, object] = {}


def get_last_digest_pipeline_stats() -> Dict[str, object]:
    return dict(_LAST_DIGEST_PIPELINE_STATS)


def _set_last_digest_pipeline_stats(stats: Dict[str, object]) -> None:
    global _LAST_DIGEST_PIPELINE_STATS
    _LAST_DIGEST_PIPELINE_STATS = dict(stats or {})


def _canonical_category_from_posts(en_post: Optional[dict], ru_post: Optional[dict]) -> str:
    for post in (en_post or {}, ru_post or {}):
        if not post:
            continue
        cat = _infer_digest_category(post)
        if cat:
            return cat
    return "Other"


def _canonical_content_category_from_posts(
    en_post: Optional[dict],
    ru_post: Optional[dict],
    *,
    category_hint: str = "",
) -> str:
    candidates: List[str] = []
    if en_post:
        candidates.append(_infer_digest_content_category(en_post, category_hint=category_hint))
    if ru_post:
        candidates.append(_infer_digest_content_category(ru_post, category_hint=category_hint))
    if not candidates:
        return "other"
    best = min(candidates, key=lambda c: (_digest_consumer_priority_rank(c), c))
    return best or "other"


def _canonical_impact_score(
    en_post: Optional[dict],
    ru_post: Optional[dict],
    idx_en: int,
    idx_ru: int,
    total_en: int,
    total_ru: int,
    *,
    content_category: str = "other",
) -> float:
    scores: List[float] = []
    if en_post:
        scores.append(_score_digest_item(en_post, max(0, idx_en), max(1, total_en)))
    if ru_post:
        scores.append(_score_digest_item(ru_post, max(0, idx_ru), max(1, total_ru)))
    base_score = max(scores) if scores else 0.0
    return float(base_score + _digest_consumer_priority_boost(content_category))


_DIGEST_PAIRED_STORY_BONUS = 0.35
_DIGEST_SINGLE_LANE_ENTRY_MARGIN = 0.75
_DIGEST_SINGLE_LANE_PRIORITY_FLOOR = 8.5


def _canonical_event_keys(
    order_en: List[str],
    order_ru: List[str],
    *,
    allow_single_lane: bool,
) -> List[str]:
    if order_en and order_ru and DIGEST_EN_RU_PARITY_ENABLED and not allow_single_lane:
        keys = [k for k in order_en if k in set(order_ru)]
        if not keys:
            keys = [k for k in order_ru if k in set(order_en)]
        return keys
    ordered: List[str] = []
    seen: set[str] = set()
    for key in list(order_en) + list(order_ru):
        if not key or key in seen:
            continue
        seen.add(key)
        ordered.append(key)
    return ordered


def _event_lane_kind(event: dict) -> str:
    has_en = bool((event or {}).get("en_post"))
    has_ru = bool((event or {}).get("ru_post"))
    if has_en and has_ru:
        return "paired"
    if has_en:
        return "en_only"
    if has_ru:
        return "ru_only"
    return "none"


def _event_selection_score(event: dict) -> float:
    score = float((event or {}).get("impact_score") or 0.0)
    lane = _event_lane_kind(event)
    if lane == "paired":
        score += _DIGEST_PAIRED_STORY_BONUS
    elif DIGEST_EN_RU_PARITY_ENABLED:
        score -= 0.15
    return float(score)


def _event_top_story_sort_key(event: dict) -> Tuple[float, float, int, int]:
    return (
        float(_event_selection_score(event)),
        float((event or {}).get("impact_score") or 0.0),
        -_digest_consumer_priority_rank((event or {}).get("content_category") or "other"),
        int((event or {}).get("order_idx") or 0),
    )


def _is_single_lane_story_candidate(event: dict, cutoff_score: float) -> bool:
    lane = _event_lane_kind(event)
    if lane == "paired":
        return True
    score = _event_selection_score(event)
    if score >= cutoff_score + _DIGEST_SINGLE_LANE_ENTRY_MARGIN:
        return True
    content = ((event or {}).get("content_category") or "other").strip().lower()
    if content in {"investment", "security_incident", "policy_regulation", "partnership_mna", "research_benchmark"}:
        return score >= max(_DIGEST_SINGLE_LANE_PRIORITY_FLOOR, cutoff_score - 0.25)
    return False


def _select_top_story_events_global(events: List[dict], max_items: int) -> List[dict]:
    if not events:
        return []
    ranked = sorted(events, key=_event_top_story_sort_key, reverse=True)
    if max_items > 0:
        ranked = ranked[:max_items]
    ranked.sort(key=lambda ev: int((ev or {}).get("order_idx") or 0))
    return ranked


def _select_top_story_events(events: List[dict], max_items: int) -> Tuple[List[dict], Dict[str, int]]:
    if not events:
        return [], {"top_story_events": 0, "single_lane_candidates": 0, "single_lane_selected": 0}
    if max_items <= 0:
        ordered = sorted(events, key=lambda ev: int((ev or {}).get("order_idx") or 0))
        singles = sum(1 for ev in ordered if _event_lane_kind(ev) != "paired")
        return ordered, {
            "top_story_events": len(ordered),
            "single_lane_candidates": singles,
            "single_lane_selected": singles,
        }

    paired = [ev for ev in events if _event_lane_kind(ev) == "paired"]
    single = [ev for ev in events if _event_lane_kind(ev) != "paired"]
    single_lane_selected = 0

    if DIGEST_EN_RU_PARITY_ENABLED and paired and single:
        paired_top = _select_top_story_events_global(paired, max_items=max_items)
        cutoff = min((_event_selection_score(ev) for ev in paired_top), default=float("inf"))
        eligible_single = [ev for ev in single if _is_single_lane_story_candidate(ev, cutoff)]
        pool = list(paired_top)
        pool.extend(eligible_single)
        selected = _select_top_story_events_global(pool, max_items=max_items)
        single_lane_selected = sum(1 for ev in selected if _event_lane_kind(ev) != "paired")
    else:
        selected = _select_top_story_events_global(events, max_items=max_items)
        single_lane_selected = sum(1 for ev in selected if _event_lane_kind(ev) != "paired")

    return selected, {
        "top_story_events": len(selected),
        "single_lane_candidates": len(single),
        "single_lane_selected": single_lane_selected,
    }


def _event_identity_key(event: dict) -> str:
    return (
        (event or {}).get("event_id")
        or (event or {}).get("source_key")
        or (event or {}).get("same_story_sig")
        or f"idx:{int((event or {}).get('order_idx') or 0)}"
    )


def _digest_fill_target_visible_chars(max_visible: int) -> int:
    budget = max(256, int(max_visible or 0))
    return min(max(1100, int(budget * 0.72)), max(900, budget - 220))


def _render_digest_visible_len(events: List[dict], days: int, max_clause_chars: int = 110) -> int:
    en_text = _render_digest_from_events(events, days, "en", max_clause_chars=max_clause_chars)
    ru_text = _render_digest_from_events(events, days, "ru", max_clause_chars=max_clause_chars)
    return max(_visible_text_len(en_text), _visible_text_len(ru_text))


def _expand_top_story_events_to_fill_budget(
    all_events: List[dict],
    selected_events: List[dict],
    *,
    days: int,
    max_items: int,
) -> Tuple[List[dict], Dict[str, int]]:
    if not all_events or DIGEST_INCLUDE_ALL_EVENTS:
        return list(selected_events), {"adaptive_fill_added": 0, "adaptive_fill_target": 0, "adaptive_fill_visible": 0}
    max_visible = max(
        256,
        min(
            4096,
            int(min(int(DIGEST_MAX_VISIBLE_CHARS or 2048), int(DIGEST_MAX_POST_CHARS or 4096))),
        ),
    )
    target_visible = _digest_fill_target_visible_chars(max_visible)
    work = sorted(list(selected_events), key=lambda ev: int((ev or {}).get("order_idx") or 0))
    current_visible = _render_digest_visible_len(work, days)
    if current_visible >= target_visible:
        return work, {
            "adaptive_fill_added": 0,
            "adaptive_fill_target": target_visible,
            "adaptive_fill_visible": current_visible,
        }

    ranked = _select_top_story_events_global(all_events, max_items=len(all_events))
    selected_ids = {_event_identity_key(ev) for ev in work}
    soft_limit = max(len(work), min(len(ranked), max(max_items + 8, int(max_items * 1.75))))
    stagnant = 0

    while current_visible < target_visible and len(work) < soft_limit:
        seen_categories = {_event_display_category(ev) for ev in work}
        selected_cutoff = min(
            (
                _event_selection_score(ev)
                for ev in work
                if _event_lane_kind(ev) == "paired"
            ),
            default=min((_event_selection_score(ev) for ev in work), default=float("inf")),
        )
        best_next = None
        best_key = None
        for ev in ranked:
            ev_id = _event_identity_key(ev)
            if ev_id in selected_ids:
                continue
            if _event_lane_kind(ev) != "paired" and not _is_single_lane_story_candidate(ev, selected_cutoff):
                continue
            category = _event_display_category(ev)
            sort_key = (
                1 if category not in seen_categories else 0,
                float((ev or {}).get("selection_score") or (ev or {}).get("impact_score") or 0.0),
                -_digest_consumer_priority_rank((ev or {}).get("content_category") or "other"),
                -int((ev or {}).get("order_idx") or 0),
            )
            if best_key is None or sort_key > best_key:
                best_key = sort_key
                best_next = ev
        if best_next is None:
            break
        trial = sorted(work + [best_next], key=lambda ev: int((ev or {}).get("order_idx") or 0))
        next_visible = _render_digest_visible_len(trial, days)
        work = trial
        selected_ids.add(_event_identity_key(best_next))
        if next_visible <= current_visible + 6:
            stagnant += 1
        else:
            stagnant = 0
        current_visible = next_visible
        if stagnant >= 4 and current_visible >= max(960, int(target_visible * 0.82)):
            break

    return work, {
        "adaptive_fill_added": max(0, len(work) - len(selected_events)),
        "adaptive_fill_target": target_visible,
        "adaptive_fill_visible": current_visible,
    }


def _build_canonical_events(
    posts_en: List[dict],
    posts_ru: List[dict],
    *,
    allow_single_lane: bool = False,
) -> Tuple[List[dict], Dict[str, int]]:
    by_en, order_en = _build_digest_source_map(posts_en)
    by_ru, order_ru = _build_digest_source_map(posts_ru)
    keys = _canonical_event_keys(order_en, order_ru, allow_single_lane=allow_single_lane)

    idx_en_map = {k: i for i, k in enumerate(order_en)}
    idx_ru_map = {k: i for i, k in enumerate(order_ru)}
    total_en = max(1, len(order_en))
    total_ru = max(1, len(order_ru))
    events: List[dict] = []
    paired_count = 0
    single_lane_count = 0
    for idx, key in enumerate(keys):
        en_post = dict(by_en.get(key) or {})
        ru_post = dict(by_ru.get(key) or {})
        if not en_post and not ru_post:
            continue
        seed_post = en_post or ru_post
        category = _canonical_category_from_posts(en_post if en_post else None, ru_post if ru_post else None)
        content_category = _canonical_content_category_from_posts(
            en_post if en_post else None,
            ru_post if ru_post else None,
            category_hint=category,
        )
        event = {
            "event_id": f"evt:{idx:04d}",
            "source_key": key,
            "category": category,
            "content_category": content_category,
            "impact_score": float(
                _canonical_impact_score(
                    en_post if en_post else None,
                    ru_post if ru_post else None,
                    idx_en_map.get(key, idx),
                    idx_ru_map.get(key, idx),
                    total_en,
                    total_ru,
                    content_category=content_category,
                )
            ),
            "en_post": en_post if en_post else None,
            "ru_post": ru_post if ru_post else None,
            "dedupe_fp": _topic_fingerprint_from_post(seed_post, "en"),
            "order_idx": idx,
        }
        event["display_category"] = _infer_event_display_category(event)
        event["same_story_sig"] = _event_same_story_signature(event, "en")
        lane = _event_lane_kind(event)
        event["lane_kind"] = lane
        event["selection_score"] = _event_selection_score(event)
        if lane == "paired":
            paired_count += 1
        else:
            single_lane_count += 1
        events.append(event)
    return events, {"deduped_semantic": 0, "paired": paired_count, "single_lane": single_lane_count}


def _semantic_dedupe_canonical_events(events: List[dict]) -> Tuple[List[dict], Dict[str, int]]:
    if not events:
        return [], {"deduped_semantic": 0}
    # Conservative semantic dedupe: collapse only strong same-topic matches.
    kept_by_fp: Dict[Tuple[str, str], dict] = {}
    passthrough: List[dict] = []
    deduped = 0
    for ev in events:
        cat = _event_display_category(ev)
        fp = (ev.get("same_story_sig") or "").strip()
        if not fp:
            fp = (ev.get("dedupe_fp") or "").strip()
        eligible = bool(fp and (fp.startswith("release:") or _fingerprint_is_dedupe_eligible(fp) or len(fp) >= 22))
        if not eligible:
            passthrough.append(ev)
            continue
        bucket = (cat, fp)
        prev = kept_by_fp.get(bucket)
        if prev is None:
            kept_by_fp[bucket] = ev
            continue
        prev_score = float(prev.get("selection_score") or prev.get("impact_score") or 0.0)
        cur_score = float(ev.get("selection_score") or ev.get("impact_score") or 0.0)
        if cur_score > prev_score:
            kept_by_fp[bucket] = ev
        deduped += 1
    out = list(kept_by_fp.values()) + passthrough
    out.sort(key=lambda e: int(e.get("order_idx") or 0))
    return out, {"deduped_semantic": deduped}


def _event_post_for_lang(event: dict, lang: str) -> Optional[dict]:
    if lang == "ru":
        return event.get("ru_post")
    return event.get("en_post")


def _event_display_category(event: dict) -> str:
    return ((event or {}).get("display_category") or (event or {}).get("category") or "Other").strip() or "Other"


def _infer_category_from_clause_text(text: str) -> str:
    raw = re.sub(r"<[^>]+>", " ", (text or "").strip())
    raw = re.sub(r"\s+", " ", raw).strip(" ,;:-")
    if not raw:
        return "Other"
    if _is_investment_item_text(raw.lower()):
        return "Investments"
    primary_cat = _infer_primary_actor_category(raw)
    if primary_cat:
        if primary_cat == "Google" and "gemini" in raw.lower():
            return "Gemini"
        return primary_cat
    return "Other"


def _infer_event_display_category(event: dict) -> str:
    fallback = ((event or {}).get("category") or "Other").strip() or "Other"
    for lang in ("en", "ru"):
        post = _event_post_for_lang(event, lang) or {}
        if not post:
            continue
        clause, reason = _build_event_clause_plain(event, lang, max_clause_chars=128)
        if not clause and reason == "bad_clause":
            continue
        inferred = _infer_category_from_clause_text(clause)
        if inferred and inferred != "Other":
            return inferred
    return fallback


def _event_release_signature(event: dict, lang: str) -> str:
    post = _event_post_for_lang(event, lang) or {}
    if not post:
        return ""
    one = (post.get("one_liner") or post.get("one_liner_en") or post.get("one_liner_ru") or "").strip()
    if not _has_release_strict_context(one, lang):
        return ""
    version_match = _find_release_version_match(one)
    if not version_match:
        return ""
    lead = one[: version_match.start()].strip().lower()
    if not lead:
        return ""
    if len(lead) > 54:
        return ""
    if re.search(r"\b(powered by|using|with|via|for|on|under|based on)\b", lead, flags=re.I):
        return ""
    version = (version_match.group(0) or "").strip()
    version_key = _normalize_release_version_token(version).lower().strip()
    if not version_key:
        return ""
    cat = _event_display_category(event)
    return f"release:{cat.lower()}:{version_key}"


def _normalize_same_story_signature_text(text: str) -> str:
    raw = (text or "").strip().lower()
    if not raw:
        return ""
    raw = re.sub(r"<[^>]+>", " ", raw)
    raw = _DIGEST_SAME_EVENT_NUMBER_RE.sub(" ", raw)
    raw = _DIGEST_SAME_EVENT_GENERIC_RE.sub(" ", raw)
    raw = _DIGEST_SAME_EVENT_STOPWORD_RE.sub(" ", raw)
    raw = re.sub(r"[^a-zа-яё0-9\s]", " ", raw)
    tokens: List[str] = []
    for token in re.findall(r"[a-zа-яё0-9]+", raw):
        if len(token) < 3 and token not in _DIGEST_SIGNATURE_KEEP_SHORT_TOKENS:
            continue
        if token not in tokens:
            tokens.append(token)
        if len(tokens) >= 6:
            break
    return " ".join(tokens)


def _extract_same_story_named_object(text: str) -> str:
    raw = re.sub(r"<[^>]+>", " ", (text or "").strip())
    raw = re.sub(r"\s+", " ", raw).strip(" ,;:-")
    if not raw:
        return ""
    raw = _DIGEST_SAME_EVENT_LEAD_COMPANY_RE.sub("", raw, count=1)
    raw = _DIGEST_SAME_EVENT_GENERIC_RE.sub(" ", raw, count=1)
    raw = re.sub(r"^\s+", "", raw)
    match = _DIGEST_SAME_EVENT_NAMED_OBJECT_RE.search(raw)
    if not match:
        return ""
    named = re.sub(r"\s+", " ", (match.group(1) or "").strip()).strip(" ,;:-")
    if len(named.split()) < 2 and not re.search(r"\d", named):
        return ""
    return re.sub(r"[^a-z0-9\s]", " ", named.lower()).replace("  ", " ").strip()


def _event_same_story_signature(event: dict, lang: str = "en") -> str:
    release_sig = _event_release_signature(event, lang)
    if release_sig:
        return release_sig
    preferred_langs = [lang]
    if lang == "en":
        preferred_langs.append("ru")
    else:
        preferred_langs.append("en")
    for current_lang in preferred_langs:
        post = _event_post_for_lang(event, current_lang) or {}
        if not post:
            continue
        clause, _reason = _build_event_clause_plain(event, current_lang, max_clause_chars=132)
        candidate = clause
        if not candidate:
            candidate = (post.get("one_liner") or post.get("one_liner_en") or post.get("one_liner_ru") or "").strip()
            candidate = _compact_digest_oneliner(candidate, current_lang)
        named_object = _extract_same_story_named_object(candidate)
        if named_object:
            cat = _event_display_category(event)
            content = ((event or {}).get("content_category") or "other").strip().lower() or "other"
            return f"{cat.lower()}|{content}|obj:{named_object}"
        signature = _normalize_same_story_signature_text(candidate)
        if signature:
            cat = _event_display_category(event)
            content = ((event or {}).get("content_category") or "other").strip().lower() or "other"
            return f"{cat.lower()}|{content}|{signature}"
    return ""


_DIGEST_COMPANY_HEAD_RE = re.compile(
    r"^\s*(?:компания|стартап|startup|ai startup|испанский стартап|китайская компания|developer|разработчик)\s+",
    flags=re.I,
)
_DIGEST_SUBJECT_HEAD_RE = re.compile(
    r"^\s*([A-ZА-ЯЁ][A-Za-zА-Яа-яЁё0-9&.+-]*(?:\s+[A-ZА-ЯЁ][A-Za-zА-Яа-яЁё0-9&.+-]*){0,3})"
)
_DIGEST_INVEST_COMPANY_BEFORE_VERB_RE = re.compile(
    r"\b([A-ZА-ЯЁ][A-Za-zА-Яа-яЁё0-9&.+-]{1,}(?:\s+[A-ZА-ЯЁ][A-Za-zА-Яа-яЁё0-9&.+-]{1,}){0,2})\b[^.;:]{0,96}\b(?:raised|raises|secured|closed|привлек(?:ла|ли)?|инвестировал(?:а|и)?)\b"
)
_DIGEST_BAD_COMPANY_WORDS = {
    "startup",
    "ai startup",
    "company",
    "developer",
    "former",
    "бывший",
    "бывшая",
    "экс",
    "раунд",
    "финансирования",
    "hr",
    "технологический",
    "tech",
}


def _extract_company_for_investment(text: str) -> str:
    raw = re.sub(r"\s+", " ", (text or "").strip()).strip(" ,;:-")
    if not raw:
        return ""

    def _is_generic_name(name: str) -> bool:
        low_name = (name or "").strip().lower()
        if not low_name:
            return True
        if low_name in _DIGEST_BAD_COMPANY_WORDS:
            return True
        tokens = set(re.findall(r"[a-zа-яё]+", low_name))
        if tokens & _DIGEST_BAD_COMPANY_WORDS:
            return True
        if low_name.endswith(("ский", "ическая", "ический")):
            return True
        return False

    m_pref = re.search(
        r"\b(?:startup|Startup|стартап|Стартап|company|Company|компания|Компания|developer|Developer|разработчик|Разработчик)\s+"
        r"([A-ZА-ЯЁ][A-Za-zА-Яа-яЁё0-9&.+-]{1,}(?:\s+[A-ZА-ЯЁ][A-Za-zА-Яа-яЁё0-9&.+-]{1,}){0,2})",
        raw,
    )
    if m_pref:
        cand = re.sub(r"\s+", " ", (m_pref.group(1) or "").strip()).strip(" ,;:-")
        if cand and not _is_generic_name(cand):
            return cand

    m2 = _DIGEST_INVEST_COMPANY_BEFORE_VERB_RE.search(raw)
    if m2:
        cand = re.sub(r"\s+", " ", (m2.group(1) or "").strip()).strip(" ,;:-")
        if cand and not _is_generic_name(cand):
            return cand

    raw = _DIGEST_COMPANY_HEAD_RE.sub("", raw, count=1)
    m = _DIGEST_SUBJECT_HEAD_RE.search(raw)
    if not m:
        return ""
    name = re.sub(r"\s+", " ", (m.group(1) or "").strip()).strip(" ,;:-")
    if len(name) < 2:
        return ""
    if _is_generic_name(name):
        return ""
    low = name.lower()
    if re.fullmatch(r"(?:series|round|funding|раунд|финансирования)", low, flags=re.I):
        return ""
    return name


def _segment_has_action(segment: str, lang: str) -> bool:
    seg = (segment or "").strip()
    if not seg:
        return False
    if lang == "ru":
        return bool(_RU_LINK_INSERT_RE.search(seg) or _RU_VERBISH_LINK_RE.search(seg))
    return bool(_EN_LINK_INSERT_RE.search(seg) or _EN_AUX_LINK_VERB_RE.search(seg))


def _strip_leading_clause_bridge(text: str, lang: str) -> str:
    out = re.sub(r"\s+", " ", (text or "").strip()).strip(" ,;:-")
    if not out:
        return ""
    if lang == "ru":
        out = re.sub(r"^\s*в\s+то\s+время\s+как\s+", "", out, flags=re.I).strip()
    else:
        out = re.sub(r"^\s*while\s+", "", out, flags=re.I).strip()
    return out


def _strict_rewrite_event_clause(event: dict, lang: str) -> str:
    cat = (event.get("category") or "Other").strip()
    post = _event_post_for_lang(event, lang) or {}
    raw = (post.get("one_liner") or post.get("one_liner_en") or post.get("one_liner_ru") or "").strip()
    raw = _strip_section_company_prefix(raw, cat, lang)
    raw = re.sub(r"<[^>]+>", " ", raw)
    raw = re.sub(r"\s+", " ", raw).strip(" ,;:-")
    if not raw:
        return ""

    if cat == "Investments":
        amount_match = _DIGEST_FINANCE_AMOUNT_RE.search(raw)
        amount = (amount_match.group(0) or "").strip() if amount_match else ""
        company = _extract_company_for_investment(raw)
        if company and amount:
            clause = f"{company} {'raised' if lang == 'en' else 'привлекла'} {amount}"
            clause = _normalize_digest_tense(clause, lang)
            return clause if not _digest_clause_has_forbidden_tail(clause, lang) else ""
        return ""

    chunks = [c.strip(" ,;:-") for c in re.split(r"[;:.]", raw) if c.strip(" ,;:-")]
    if not chunks:
        chunks = [raw]
    for seg in chunks:
        seg = _normalize_digest_tense(seg, lang)
        seg = _strip_leading_clause_bridge(seg, lang)
        seg = _trim_dangling_clause_tail(seg, lang).strip(" ,;:-")
        if len(seg) < 16:
            continue
        if not _segment_has_action(seg, lang):
            continue
        if _digest_clause_has_forbidden_tail(seg, lang):
            continue
        return seg
    return ""


def _fallback_clause_from_event(event: dict, lang: str) -> str:
    post = _event_post_for_lang(event, lang) or {}
    raw = (post.get("one_liner") or post.get("one_liner_en") or post.get("one_liner_ru") or "").strip()
    cat = (event.get("category") or "Other").strip()
    raw = _strip_section_company_prefix(raw, cat, lang)
    raw = re.sub(r"<[^>]+>", " ", raw)
    raw = re.sub(r"\s+", " ", raw).strip(" ,;:-")
    if not raw:
        return ""
    parts = [p.strip(" ,;:-") for p in re.split(r"[;,.:]", raw) if p.strip(" ,;:-")]
    candidate = ""
    for p in parts:
        p = _normalize_digest_tense(p, lang)
        p = _strip_leading_clause_bridge(p, lang)
        if _segment_has_action(p, lang):
            candidate = p
            break
    if not candidate:
        candidate = _strict_rewrite_event_clause(event, lang)
    if not candidate:
        return ""
    candidate = _strip_leading_clause_bridge(candidate, lang)
    tokens = candidate.split()
    max_words = 14 if lang == "ru" else 12
    if len(tokens) > max_words:
        candidate = " ".join(tokens[:max_words]).rstrip(" ,;:-")
    candidate = _trim_dangling_clause_tail(candidate, lang).strip(" ,;:-")
    candidate = _sanitize_digest_clause_text(_normalize_digest_tense(candidate, lang), lang)
    if not candidate or _digest_clause_has_forbidden_tail(candidate, lang):
        return ""
    return candidate


def _fit_raw_normalized_clause(text: str, lang: str, max_clause_chars: int) -> str:
    candidate = _fit_clause_words(text, lang, max_clause_chars=max_clause_chars)
    if candidate:
        return candidate

    raw = re.sub(r"\s+", " ", (text or "").strip()).strip(" ,;:-")
    if not raw:
        return ""

    # Raw fallback is intentionally more permissive than clause-builder heuristics:
    # keep a minimally usable normalized one-liner rather than dropping the event.
    cut = raw
    if len(cut) > max_clause_chars:
        cut = _take_complete_clause_up_to(cut, max_clause_chars, lang) or cut[:max_clause_chars].rstrip(" ,;:-")
        if " " in cut:
            cut = cut.rsplit(" ", 1)[0].rstrip(" ,;:-")
    cut = _trim_dangling_clause_tail(cut, lang).strip(" ,;:-")
    cut = _sanitize_digest_clause_text(cut, lang)
    if cut and _is_digest_item_minimally_usable({"one_liner": cut}):
        return cut

    words = raw.split()
    min_words = 5 if lang == "ru" else 4
    for take in range(min(len(words), 22), min_words - 1, -1):
        probe = " ".join(words[:take]).rstrip(" ,;:-")
        probe = _trim_dangling_clause_tail(probe, lang).strip(" ,;:-")
        probe = _sanitize_digest_clause_text(probe, lang)
        if probe and _is_digest_item_minimally_usable({"one_liner": probe}):
            return probe
    return ""


def _raw_normalized_clause_from_event(event: dict, lang: str, max_clause_chars: int) -> str:
    post = _event_post_for_lang(event, lang) or {}
    cat = (event.get("category") or "Other").strip()
    raw = (post.get("one_liner") or post.get("one_liner_en") or post.get("one_liner_ru") or "").strip()
    if not raw:
        return ""
    raw = _compact_digest_oneliner(raw, lang)
    raw = _strip_section_company_prefix(raw, cat, lang)
    raw = _strip_leading_clause_bridge(raw, lang)
    raw = _sanitize_digest_clause_text(_normalize_digest_tense(raw, lang), lang)
    raw = re.sub(r"[.!?]+$", "", raw).strip(" ,;:-")
    if not raw:
        return ""
    return _fit_raw_normalized_clause(raw, lang, max_clause_chars=max_clause_chars)


def _build_event_clause_plain(event: dict, lang: str, max_clause_chars: int) -> Tuple[str, str]:
    post = _event_post_for_lang(event, lang) or {}
    cat = (event.get("category") or "Other").strip()
    raw = (post.get("one_liner") or post.get("one_liner_en") or post.get("one_liner_ru") or "").strip()
    clause = ""
    if cat == "Investments":
        clause = _strict_rewrite_event_clause(event, lang)
    if not clause:
        clause = _compact_clause_text(raw, cat, lang, max_chars=max_clause_chars)
    if not clause or _digest_clause_has_forbidden_tail(clause, lang):
        clause = _fallback_clause_from_event(event, lang)
    if not clause:
        clause = _strict_rewrite_event_clause(event, lang)
    if not clause:
        clause = _raw_normalized_clause_from_event(event, lang, max_clause_chars=max_clause_chars)
        clause = _sanitize_digest_clause_text(_normalize_digest_tense((clause or "").strip(" ,;:-"), lang), lang)
        if not clause:
            return "", "bad_clause"
        return clause, "raw_fallback"
    clause = _sanitize_digest_clause_text(_normalize_digest_tense((clause or "").strip(" ,;:-"), lang), lang)
    clause = _fit_clause_words(clause, lang, max_clause_chars=max_clause_chars)
    clause = _sanitize_digest_clause_text(clause, lang)
    if not clause:
        clause = _raw_normalized_clause_from_event(event, lang, max_clause_chars=max_clause_chars)
        clause = _sanitize_digest_clause_text(_normalize_digest_tense((clause or "").strip(" ,;:-"), lang), lang)
        if clause:
            return clause, "raw_fallback"
        return "", "bad_clause"
    if _digest_clause_has_forbidden_tail(clause, lang):
        clause = _raw_normalized_clause_from_event(event, lang, max_clause_chars=max_clause_chars)
        clause = _sanitize_digest_clause_text(_normalize_digest_tense((clause or "").strip(" ,;:-"), lang), lang)
        if clause:
            return clause, "raw_fallback"
        return "", "bad_clause"
    return clause, "ok"


def _event_clause_html(event: dict, lang: str, max_clause_chars: int) -> Tuple[str, str]:
    clause, reason = _build_event_clause_plain(event, lang, max_clause_chars=max_clause_chars)
    if not clause:
        return "", reason
    post = _event_post_for_lang(event, lang) or {}
    link = (post.get("post_url") or post.get("channel_post_url") or post.get("source_link") or post.get("link") or "").strip()
    if link:
        return _inline_post_link(clause, link, lang), "ok"
    return _escape_telegram_html(clause), "ok"


def _render_digest_from_events(events: List[dict], days: int, lang: str, max_clause_chars: int) -> str:
    start, end = _digest_date_range_moscow(days)
    header_html = _format_digest_header_html(lang, start, end)
    mention = _EN_CHANNEL_HANDLE_LINE if lang == "en" else _RU_CHANNEL_HANDLE_LINE
    if not events:
        empty = "(no posts)" if lang == "en" else "(нет постов)"
        return f"{header_html}\n\n{_escape_telegram_html(empty)}\n\n{mention}"

    by_cat: Dict[str, List[dict]] = {}
    for ev in events:
        cat = _event_display_category(ev)
        by_cat.setdefault(cat, []).append(ev)
    order = _compact_category_order(by_cat, lang)

    lines: List[str] = [header_html, ""]
    for cat in order:
        evs = by_cat.get(cat) or []
        if not evs:
            continue
        release_rows: List[dict] = []
        for ev in evs:
            post = _event_post_for_lang(ev, lang) or {}
            one = (post.get("one_liner") or post.get("one_liner_en") or post.get("one_liner_ru") or "").strip()
            link = (post.get("post_url") or post.get("channel_post_url") or post.get("source_link") or post.get("link") or "").strip()
            if one and link:
                row = {
                    "event_id": ev.get("event_id"),
                    "one": one,
                    "post_link": link,
                    "score": float(ev.get("impact_score") or 0.0),
                    "idx": int(ev.get("order_idx") or 0),
                }
                release_rows.append(row)

        release_clause = ""
        non_release_event_ids: set[str] = {str(ev.get("event_id") or "") for ev in evs}
        if cat in {"Anthropic", "Cursor", "Gemini", "OpenAI", "OpenClaw"}:
            release_clause, leftovers = _build_compact_release_clause(release_rows, lang)
            if release_clause:
                kept_ids = {str((row or {}).get("event_id") or "") for row in leftovers}
                if kept_ids:
                    non_release_event_ids = kept_ids
                else:
                    non_release_event_ids = set()

        regular_by_sig: Dict[str, dict] = {}
        regular_misc: List[dict] = []
        for ev in evs:
            event_id = str(ev.get("event_id") or "")
            if event_id and event_id not in non_release_event_ids:
                continue
            if release_clause and _event_release_signature(ev, lang):
                continue
            clause, _reason = _event_clause_html(ev, lang, max_clause_chars=max_clause_chars)
            if clause:
                row = {
                    "text": clause,
                    "score": float(ev.get("selection_score") or ev.get("impact_score") or 0.0),
                    "idx": int(ev.get("order_idx") or 0),
                }
                sig = (_event_same_story_signature(ev, lang) or "").strip()
                if not sig:
                    sig = _compact_clause_fingerprint(re.sub(r"<[^>]+>", " ", clause))
                if not sig:
                    regular_misc.append(row)
                    continue
                prev = regular_by_sig.get(sig)
                if prev is None or float(row.get("score") or 0.0) > float(prev.get("score") or 0.0):
                    regular_by_sig[sig] = row

        regular_clauses = list(regular_by_sig.values()) + regular_misc

        clauses: List[dict] = []
        if release_clause:
            clauses.append({"text": release_clause, "score": 999.0, "idx": -1})
        if regular_clauses:
            regular_clauses.sort(
                key=lambda row: (
                    float(row.get("score") or 0.0),
                    -int(row.get("idx") or 0),
                ),
                reverse=True,
            )
            keep_limit = max(1, int(DIGEST_COMPACT_MAX_EVENTS_PER_SECTION))
            keep_n = max(1, keep_limit - (1 if release_clause else 0))
            if len(regular_clauses) > keep_n:
                regular_clauses = regular_clauses[:keep_n]
            regular_clauses.sort(key=lambda row: int(row.get("idx") or 0))
            clauses.extend(regular_clauses)
        if not clauses:
            continue
        title = _escape_telegram_html(_digest_category_title(cat, lang))
        bullet = _tg_emoji_html(_DIGEST_INVEST_EMOJI_ID, "💸") if cat == "Investments" else "▪️"
        line_limit = int(DIGEST_COMPACT_MAX_LINE_CHARS)
        while len(clauses) > 1:
            preview = f"{bullet} <b>{title}:</b> " + "; ".join(
                (row.get("text") or "").strip() for row in clauses if (row.get("text") or "").strip()
            )
            if _visible_text_len(preview) <= max(180, line_limit):
                break
            drop_idx = None
            drop_score = None
            for i, row in enumerate(clauses):
                if release_clause and i == 0:
                    continue
                text = (row.get("text") or "").strip()
                if not text:
                    continue
                score = float(row.get("score") or 0.0)
                if drop_score is None or score < drop_score:
                    drop_idx = i
                    drop_score = score
            if drop_idx is None:
                break
            del clauses[drop_idx]
        body = "; ".join((row.get("text") or "").strip() for row in clauses if (row.get("text") or "").strip())
        if not body:
            continue
        lines.append(f"{bullet} <b>{title}:</b> {body}")
    lines.append("")
    lines.append(mention)
    return "\n".join(lines)


def _filter_events_by_clause_quality(events: List[dict], max_clause_chars: int) -> Tuple[List[dict], Dict[str, int]]:
    if not events:
        return [], {"bad_clause": 0, "raw_fallback": 0}
    kept: List[dict] = []
    reasons = {"bad_clause": 0, "raw_fallback": 0}
    for ev in events:
        has_en = bool(ev.get("en_post"))
        has_ru = bool(ev.get("ru_post"))
        if not has_en and not has_ru:
            reasons["bad_clause"] += 1
            continue
        raw_used = False
        if has_en:
            en_clause, en_reason = _build_event_clause_plain(ev, "en", max_clause_chars=max_clause_chars)
            if not en_clause:
                reasons["bad_clause"] += 1
                continue
            raw_used = raw_used or en_reason == "raw_fallback"
        if has_ru:
            ru_clause, ru_reason = _build_event_clause_plain(ev, "ru", max_clause_chars=max_clause_chars)
            if not ru_clause:
                reasons["bad_clause"] += 1
                continue
            raw_used = raw_used or ru_reason == "raw_fallback"
        if raw_used:
            reasons["raw_fallback"] += 1
        kept.append(ev)
    return kept, reasons


def _drop_candidate_index(events: List[dict], strategy: str, protected_categories: Optional[set] = None) -> Optional[int]:
    if not events:
        return None
    strategy = (strategy or "impact_first").strip().lower()
    protected_categories = protected_categories or set()
    if strategy == "category_balance":
        by_cat: Dict[str, List[Tuple[int, dict]]] = {}
        for i, ev in enumerate(events):
            cat = _event_display_category(ev)
            by_cat.setdefault(cat, []).append((i, ev))
        drop_cat = max(by_cat.keys(), key=lambda c: len(by_cat.get(c) or []))
        pool = by_cat.get(drop_cat) or []
    elif strategy == "hybrid":
        pool = []
        for i, ev in enumerate(events):
            cat = _event_display_category(ev)
            if cat in protected_categories:
                continue
            pool.append((i, ev))
        if not pool:
            pool = list(enumerate(events))
    else:
        pool = list(enumerate(events))
    if not pool:
        return None
    drop_i, _ev = min(
        pool,
        key=lambda pair: (
            float((pair[1] or {}).get("impact_score") or 0.0),
            -_digest_consumer_priority_rank((pair[1] or {}).get("content_category") or "other"),
            int((pair[1] or {}).get("order_idx") or pair[0]),
            (pair[1] or {}).get("event_id") or "",
        ),
    )
    return int(drop_i)


def _fit_canonical_events_to_visible_limit(events: List[dict], days: int) -> Tuple[List[dict], Dict[str, int], str, str]:
    max_visible = max(
        256,
        min(
            4096,
            int(min(int(DIGEST_MAX_VISIBLE_CHARS or 2048), int(DIGEST_MAX_POST_CHARS or 4096))),
        ),
    )
    work = list(events)
    dropped = {"overflow_impact": 0, "bad_clause": 0, "raw_fallback": 0}
    clause_levels = [110, 92]
    work, clause_reasons = _filter_events_by_clause_quality(work, max_clause_chars=clause_levels[0])
    if isinstance(clause_reasons, dict):
        dropped["bad_clause"] += int(clause_reasons.get("bad_clause", 0))
        dropped["raw_fallback"] += int(clause_reasons.get("raw_fallback", 0))
    else:
        dropped["bad_clause"] += int(clause_reasons or 0)
    if not work:
        en_text = _render_digest_from_events([], days, "en", max_clause_chars=clause_levels[0])
        ru_text = _render_digest_from_events([], days, "ru", max_clause_chars=clause_levels[0])
        return [], dropped, en_text, ru_text

    for level in clause_levels:
        en_text = _render_digest_from_events(work, days, "en", max_clause_chars=level)
        ru_text = _render_digest_from_events(work, days, "ru", max_clause_chars=level)
        if max(_visible_text_len(en_text), _visible_text_len(ru_text)) <= max_visible:
            return work, dropped, en_text, ru_text

    strategy = DIGEST_OVERFLOW_STRATEGY if DIGEST_DROP_MODE == "global_impact" else "impact_first"
    protected: set = set()
    if strategy == "hybrid":
        cat_counts: Dict[str, int] = {}
        for ev in work:
            cat = _event_display_category(ev)
            cat_counts[cat] = cat_counts.get(cat, 0) + 1
        protected = {c for c, cnt in cat_counts.items() if cnt > 0 and c != "Other"}

    # If the digest still overflows after moderate clause compaction, keep the clauses rich
    # and drop the lowest-impact events rather than pushing text into fragment territory.
    level = clause_levels[0]
    while len(work) > 1:
        en_text = _render_digest_from_events(work, days, "en", max_clause_chars=level)
        ru_text = _render_digest_from_events(work, days, "ru", max_clause_chars=level)
        if max(_visible_text_len(en_text), _visible_text_len(ru_text)) <= max_visible:
            return work, dropped, en_text, ru_text
        drop_idx = _drop_candidate_index(work, strategy=strategy, protected_categories=protected)
        if drop_idx is None:
            break
        dropped["overflow_impact"] += 1
        del work[drop_idx]

    en_text = _render_digest_from_events(work, days, "en", max_clause_chars=level)
    ru_text = _render_digest_from_events(work, days, "ru", max_clause_chars=level)
    return work, dropped, en_text, ru_text


def _fallback_digest_posts(posts: List[dict], max_items: int) -> List[dict]:
    if not posts:
        return []
    ranked = []
    total = len(posts)
    for idx, p in enumerate(posts):
        if not isinstance(p, dict):
            continue
        ranked.append((_score_digest_item(p, idx, total), idx, dict(p)))
    ranked.sort(key=lambda x: (x[0], x[1]), reverse=True)
    keep_n = max(1, min(len(ranked), max(3, int(max_items))))
    selected = sorted(ranked[:keep_n], key=lambda x: x[1])
    return [p for _s, _i, p in selected]


def _build_digest_one_lang(posts: List[dict], days: int, lang: str) -> str:
    """Один дайджест для одного языка: посты с one_liner и link, категоризация, форматирование."""
    if not posts:
        start, end = _digest_date_range_moscow(days)
        header_html = _format_digest_header_html(lang, start, end)
        empty = "(no posts)" if lang == "en" else "(нет постов)"
        mention = _EN_CHANNEL_HANDLE_LINE if lang == "en" else _RU_CHANNEL_HANDLE_LINE
        if DIGEST_COMPACT_SECTIONS_ENABLED:
            return f"{header_html}\n\n{_escape_telegram_html(empty)}\n\n{mention}"
        return f"{header_html}\n\n{_escape_telegram_html(empty)}\n\n{mention}"

    idx_by_id = {id(p): i for i, p in enumerate(posts)}
    if DIGEST_COMPACT_SECTIONS_ENABLED:
        categories = [_infer_digest_category(p) for p in posts]
    else:
        categories = _categorize_posts_llm(posts)
    for i, p in enumerate(posts):
        cat = categories[i] if i < len(categories) else "Other"
        one = (p.get("one_liner") or p.get("one_liner_en") or p.get("one_liner_ru") or "").strip()
        link = (p.get("source_link") or p.get("link") or "").strip()
        if _is_investment_item_text(f"{one}\n{link}"):
            cat = "Investments"
        p["_category"] = cat
    by_cat = {}
    for p in posts:
        c = p.get("_category") or "Other"
        by_cat.setdefault(c, []).append(p)

    # Optional cap for non-"all events" mode.
    per_cat_limit = max(1, int(DIGEST_MAX_ITEMS_PER_CATEGORY))
    if per_cat_limit > 0 and not DIGEST_INCLUDE_ALL_EVENTS:
        for cat, items in list(by_cat.items()):
            cat_limit = per_cat_limit + 1 if cat == "Investments" else per_cat_limit
            if len(items) <= cat_limit:
                continue
            ranked = sorted(
                items,
                key=lambda p: (
                    _score_digest_item(p, idx_by_id.get(id(p), 0), len(posts)),
                    idx_by_id.get(id(p), 0),
                ),
                reverse=True,
            )
            keep_ids = {id(p) for p in ranked[:cat_limit]}
            kept = [p for p in items if id(p) in keep_ids]
            if kept:
                by_cat[cat] = kept
            else:
                by_cat.pop(cat, None)

    start, end = _digest_date_range_moscow(days)
    header_html = _format_digest_header_html(lang, start, end)
    if DIGEST_COMPACT_SECTIONS_ENABLED:
        order = _compact_category_order(by_cat, lang)
    else:
        order = [x for x in DIGEST_CATEGORIES if x in by_cat]
        order.append("Other")
        order = list(dict.fromkeys(order))
    sections = []

    if DIGEST_COMPACT_SECTIONS_ENABLED:
        for cat in order:
            items = by_cat.get(cat, [])
            if not items:
                continue
            line = _build_compact_section_line(cat, items, lang)
            if not line:
                continue
            sec_score = 0.0
            for idx, p in enumerate(items):
                sec_score = max(sec_score, _score_digest_item(p, idx, len(items)))
            sections.append({"cat": cat, "line": line, "score": sec_score})
        mention = _EN_CHANNEL_HANDLE_LINE if lang == "en" else _RU_CHANNEL_HANDLE_LINE
        def _render_compact() -> str:
            lines = [header_html, ""]
            for sec in sections:
                line = (sec.get("line") or "").strip()
                if not line:
                    continue
                if (sec.get("cat") or "").strip() == "Investments" and len(lines) > 2 and lines[-1] != "":
                    # Visual separator before the final investments block.
                    lines.append("")
                lines.append(line)
            lines.append("")
            lines.append(mention)
            return "\n".join(lines)

        def _compact_drop_rank(sec: dict) -> Tuple[int, float]:
            cat = (sec.get("cat") or "").strip()
            score = float(sec.get("score") or 0.0)
            if cat == "Other":
                return (0, score)
            if cat in {"Google", "Meta", "Microsoft", "NVIDIA", "Apple", "Mistral", "Stability", "Hugging Face"}:
                return (1, score)
            if cat == "Investments":
                return (3, score)
            return (2, score)

        compact_text = _render_compact()
        max_chars = max(1200, min(2048, int(DIGEST_MAX_POST_CHARS)))
        while _visible_text_len(compact_text) > max_chars and sections:
            if DIGEST_INCLUDE_ALL_EVENTS and _compact_trim_section_clause_once(sections):
                compact_text = _render_compact()
                if _visible_text_len(compact_text) <= max_chars:
                    break
                continue
            if len(sections) <= 1:
                break
            drop_idx = None
            drop_key = None
            for i, sec in enumerate(sections):
                rk = _compact_drop_rank(sec)
                if drop_key is None or rk < drop_key:
                    drop_key = rk
                    drop_idx = i
            if drop_idx is None:
                break
            del sections[drop_idx]
            compact_text = _render_compact()
        return compact_text

    for cat in order:
        items = by_cat.get(cat, [])
        if not items:
            continue
        normalized_items = []
        for p in items:
            one_raw = (p.get("one_liner") or p.get("one_liner_en") or p.get("one_liner_ru") or "").strip()
            one = _compact_digest_oneliner(one_raw, lang)
            one = _normalize_digest_tense(one, lang)
            normalized_items.append(one)
        rewritten_items = _rewrite_digest_lines_llm(normalized_items, lang)

        prepared_rows = []
        for idx, p in enumerate(items):
            one = rewritten_items[idx] if idx < len(rewritten_items) else normalized_items[idx]
            one = _strip_section_company_prefix(one, cat, lang)
            post_link = (p.get("post_url") or p.get("channel_post_url") or "").strip()
            line_score = _score_digest_item(p, idx_by_id.get(id(p), idx), len(posts))
            prepared_rows.append(
                {
                    "one": one,
                    "post_link": post_link,
                    "score": float(line_score),
                    "idx": idx_by_id.get(id(p), idx),
                }
            )

        rollup_rows, regular_rows = _build_release_rollup_rows(prepared_rows, lang)
        rows = list(rollup_rows)
        for row in regular_rows:
            one = (row.get("one") or "").strip()
            post_link = (row.get("post_link") or "").strip()
            if post_link:
                line_html = f"▪️ {_inline_post_link(one, post_link, lang)}"
            else:
                line_html = f"▪️ {_escape_telegram_html(one)}"
            rows.append(
                {
                    "line": line_html,
                    "score": float(row.get("score") or 0.0),
                    "idx": int(row.get("idx") or 0),
                }
            )
        rows.sort(key=lambda r: int(r.get("idx") or 0))
        if rows:
            sections.append({"cat": cat, "items": rows})

    mention = _EN_CHANNEL_HANDLE_LINE if lang == "en" else _RU_CHANNEL_HANDLE_LINE

    def _render_text() -> str:
        lines = [header_html, ""]
        for sec in sections:
            items = sec.get("items") or []
            if not items:
                continue
            lines.append(f"<b>{_escape_telegram_html(_digest_category_title(sec.get('cat') or 'Other', lang))}:</b>")
            for row in items:
                lines.append((row.get("line") or "").strip())
            lines.append("")
        lines.append(mention)
        return "\n".join(lines)

    def _total_items() -> int:
        return sum(len(sec.get("items") or []) for sec in sections)

    text = _render_text()
    if DIGEST_DROP_TO_FIT_ENABLED:
        max_chars = max(1200, min(4096, int(DIGEST_MAX_POST_CHARS)))
        min_target = max(1, int(DIGEST_MIN_ITEMS_TARGET))
        while _visible_text_len(text) > max_chars and _total_items() > 1:
            total_now = _total_items()
            candidates = []
            for si, sec in enumerate(sections):
                items = sec.get("items") or []
                if not items:
                    continue
                multi = len(items) > 1
                for ii, row in enumerate(items):
                    # Keep at least min_target items where possible, but still fail-safe fit into one post.
                    if total_now <= min_target and not multi:
                        continue
                    candidates.append(
                        (
                            0 if multi else 1,  # prefer dropping from sections with >1 bullet
                            float(row.get("score") or 0.0),  # lower score drops first
                            -_visible_text_len((row.get("line") or "").strip()),  # then longer line
                            si,
                            ii,
                        )
                    )
            if not candidates:
                # Hard fallback if budget still exceeded.
                for si, sec in enumerate(sections):
                    for ii, row in enumerate(sec.get("items") or []):
                        candidates.append(
                            (
                                float(row.get("score") or 0.0),
                                -_visible_text_len((row.get("line") or "").strip()),
                                si,
                                ii,
                            )
                        )
                if not candidates:
                    break
                _, _, si, ii = min(candidates, key=lambda x: (x[0], x[1]))
            else:
                _, _, _, si, ii = min(candidates, key=lambda x: (x[0], x[1], x[2]))
            del sections[si]["items"][ii]
            sections = [s for s in sections if s.get("items")]
            text = _render_text()

    return text


_EDITORIAL_SECTION_SPECS: Tuple[Dict[str, object], ...] = (
    {"key": "top_stories", "quota": 4, "title_en": "Top stories", "title_ru": "Главное", "bullet": "▪️"},
    {"key": "releases_launches", "quota": 4, "title_en": "Releases & launches", "title_ru": "Релизы и анонсы", "bullet": "▪️"},
    {"key": "research_benchmarks", "quota": 3, "title_en": "Research & benchmarks", "title_ru": "Ресерч и бенчмарки", "bullet": "▪️"},
    {"key": "policy_security", "quota": 3, "title_en": "Policy & security", "title_ru": "Политика и безопасность", "bullet": "▪️"},
    {"key": "market_deals", "quota": 3, "title_en": "Market & deals", "title_ru": "Рынок и сделки", "bullet": "💸"},
)
_EDITORIAL_SECTION_BY_KEY: Dict[str, Dict[str, object]] = {
    str(spec["key"]): dict(spec) for spec in _EDITORIAL_SECTION_SPECS
}
_EDITORIAL_SECTION_ORDER: Tuple[str, ...] = tuple(str(spec["key"]) for spec in _EDITORIAL_SECTION_SPECS)
_EDITORIAL_SECTION_DROP_ORDER: Tuple[str, ...] = tuple(reversed(_EDITORIAL_SECTION_ORDER))
_EDITORIAL_SECTION_PICK_ORDER: Tuple[str, ...] = (
    "policy_security",
    "research_benchmarks",
    "market_deals",
    "top_stories",
    "releases_launches",
)
_EDITORIAL_SECTION_RESERVE_MIN: Dict[str, int] = {
    "policy_security": 1,
    "research_benchmarks": 1,
    "market_deals": 1,
}
_EDITORIAL_SECTION_MIN_SCORE: Dict[str, float] = {
    "top_stories": 10.0,
    "releases_launches": 8.5,
    "research_benchmarks": 8.5,
    "policy_security": 8.0,
    "market_deals": 9.0,
}
_EDITORIAL_TOP_SECOND_ACTOR_MARGIN = 1.0
_EDITORIAL_MAX_CLAUSE_CHARS = 96
_EDITORIAL_MIN_SECTIONS = 4
_EDITORIAL_PLATFORM_SIGNAL_RE = re.compile(
    r"\b(model|frontier|api|agent|tool|workflow|benchmark|dataset|security|enterprise|developer|coding|reasoning|"
    r"context|token|inference|embedding|speech|healthcare|android|excel|evaluation|leaderboard|"
    r"модель|api|агент|инструмент|workflow|бенчмарк|датасет|безопасност|enterprise|разработчик|кодинг|"
    r"контекст|токен|инференс|эмбеддинг|речь|здравоохранен|оценк|лидерборд)\b",
    flags=re.I,
)
_EDITORIAL_RESEARCH_SIGNAL_RE = re.compile(
    r"\b(benchmark|dataset|evaluation\w*|leaderboard|study|paper|measure\w*|metric|accuracy|"
    r"risebench|frontiermath|wer|exposure|бенчмарк|датасет|оценк|исследован|метрик|точност)\b",
    flags=re.I,
)
_EDITORIAL_CONSUMER_DEVICE_RE = re.compile(
    r"\b(macbook|iphone|ipad|smartphone|phone|laptop|tablet|app\s+store|robot(?:ic)?\s+phone)\b|"
    r"роботизированн\w+\s+телефон|смартфон|ноутбук|планшет|app store",
    flags=re.I,
)
_EDITORIAL_HF_RESOURCE_RE = re.compile(
    r"\b(modular\s+diffusers|resource|template|guide|awesome|community\s+resource|комьюнити\s+ресурс|гайд|шаблон)\b",
    flags=re.I,
)
_EDITORIAL_MARKET_SIGNAL_RE = re.compile(
    r"\b(arr|annualized revenue|revenue|quarterly|earnings|valuation|market cap|customers|users|"
    r"выручк|квартальн|оценк|клиент(?:ов|а)?|пользовател(?:ей|я)?)\b",
    flags=re.I,
)
_EDITORIAL_MARKET_FORECAST_RE = re.compile(
    r"\b(market size|forecast|project(?:ed|ing)?|could reach|expected to reach|estimates?)\b|"
    r"\b(размер рынка|прогноз|может достичь|ожидается|оценив(?:ает|ают))\b",
    flags=re.I,
)


def _prepare_digest_canonical_data(
    posts_en: List[dict],
    posts_ru: List[dict],
    days: int,
    *,
    dedupe_trigger_max_items: int,
) -> Dict[str, object]:
    max_items = max(1, int(dedupe_trigger_max_items or 1))
    raw_en = len(posts_en or [])
    raw_ru = len(posts_ru or [])

    posts_en_clean, reasons_en = _prepare_digest_posts_with_reasons(posts_en)
    posts_ru_clean, reasons_ru = _prepare_digest_posts_with_reasons(posts_ru)

    if posts_en and not posts_en_clean:
        posts_en_clean = _fallback_digest_posts(posts_en, max_items=max_items)
    if posts_ru and not posts_ru_clean:
        posts_ru_clean = _fallback_digest_posts(posts_ru, max_items=max_items)

    allow_single_lane = bool(
        (not DIGEST_INCLUDE_ALL_EVENTS)
        and DIGEST_EN_RU_PARITY_ENABLED
        and posts_en_clean
        and posts_ru_clean
    )
    canonical_events, canonical_reasons = _build_canonical_events(
        posts_en_clean,
        posts_ru_clean,
        allow_single_lane=allow_single_lane,
    )
    canonical_before_semantic = len(canonical_events)

    if canonical_events and DIGEST_DISTINCT_ENABLED:
        should_dedupe = len(canonical_events) > max_items
        max_visible = max(1200, min(4096, int(DIGEST_MAX_VISIBLE_CHARS or DIGEST_MAX_POST_CHARS)))
        if not should_dedupe:
            pre_en = _render_digest_from_events(canonical_events, days, "en", max_clause_chars=110)
            pre_ru = _render_digest_from_events(canonical_events, days, "ru", max_clause_chars=110)
            should_dedupe = max(_visible_text_len(pre_en), _visible_text_len(pre_ru)) > max_visible
        if should_dedupe:
            deduped_events, dedupe_reasons = _semantic_dedupe_canonical_events(canonical_events)
            if deduped_events:
                canonical_events = deduped_events
            canonical_reasons["deduped_semantic"] = dedupe_reasons.get("deduped_semantic", 0)

    return {
        "raw_en": raw_en,
        "raw_ru": raw_ru,
        "posts_en_clean": posts_en_clean,
        "posts_ru_clean": posts_ru_clean,
        "reasons_en": reasons_en,
        "reasons_ru": reasons_ru,
        "canonical_events": canonical_events,
        "canonical_before_semantic": canonical_before_semantic,
        "canonical_reasons": canonical_reasons,
    }


def _base_digest_stats(data: Dict[str, object]) -> Dict[str, object]:
    posts_en_clean = data.get("posts_en_clean") or []
    posts_ru_clean = data.get("posts_ru_clean") or []
    reasons_en = data.get("reasons_en") or {}
    reasons_ru = data.get("reasons_ru") or {}
    canonical_events = data.get("canonical_events") or []
    canonical_reasons = data.get("canonical_reasons") or {}
    return {
        "raw_en": int(data.get("raw_en", 0) or 0),
        "raw_ru": int(data.get("raw_ru", 0) or 0),
        "usable_en": len(posts_en_clean),
        "usable_ru": len(posts_ru_clean),
        "rejected_en": int(reasons_en.get("rejected_invalid", 0)),
        "rejected_ru": int(reasons_ru.get("rejected_invalid", 0)),
        "deduped_exact_en": int(reasons_en.get("deduped_exact", 0)),
        "deduped_exact_ru": int(reasons_ru.get("deduped_exact", 0)),
        "canonical_before_semantic": int(data.get("canonical_before_semantic", 0) or 0),
        "canonical_after_semantic": len(canonical_events),
        "canonical": len(canonical_events),
        "canonical_paired": int(canonical_reasons.get("paired", 0)),
        "canonical_single_lane": int(canonical_reasons.get("single_lane", 0)),
        "deduped_semantic": int(canonical_reasons.get("deduped_semantic", 0)),
        "llm_calls_used": 0,
        "llm_calls_budget": int(DIGEST_MAX_LLM_CALLS),
    }


def _editorial_section_title(key: str, lang: str) -> str:
    spec = _EDITORIAL_SECTION_BY_KEY.get((key or "").strip(), {})
    if lang == "ru":
        return str(spec.get("title_ru") or key or "")
    return str(spec.get("title_en") or key or "")


def _editorial_section_quota(key: str) -> int:
    spec = _EDITORIAL_SECTION_BY_KEY.get((key or "").strip(), {})
    return max(0, int(spec.get("quota") or 0))


def _editorial_section_bullet(key: str) -> str:
    spec = _EDITORIAL_SECTION_BY_KEY.get((key or "").strip(), {})
    raw = str(spec.get("bullet") or "▪️")
    if raw == "💸":
        return _tg_emoji_html(_DIGEST_INVEST_EMOJI_ID, raw)
    return raw


def _editorial_section_min_score(key: str) -> float:
    return float(_EDITORIAL_SECTION_MIN_SCORE.get((key or "").strip(), 0.0))


def _editorial_event_texts(event: dict) -> List[str]:
    out: List[str] = []
    for lang in ("en", "ru"):
        post = _event_post_for_lang(event, lang) or {}
        one = (post.get("one_liner") or post.get("one_liner_en") or post.get("one_liner_ru") or "").strip()
        if one:
            out.append(one)
    return out


def _editorial_event_combined_text(event: dict) -> str:
    return "\n".join(_editorial_event_texts(event))


def _editorial_event_actor_key(event: dict) -> str:
    cat = (_event_display_category(event) or "").strip()
    if cat and cat not in {"Other", "Investments", "HF Findings", "Hugging Face"}:
        return cat.lower()
    content = ((event or {}).get("content_category") or "").strip().lower()
    for text in _editorial_event_texts(event):
        if content == "investment":
            company = _extract_company_for_investment(text)
            if company:
                return company.lower()
        primary = _infer_primary_actor_category(text)
        if primary and primary != "Other":
            return primary.lower()
        named = _extract_same_story_named_object(text)
        if named:
            return named
    host = _digest_source_host((event or {}).get("en_post") or (event or {}).get("ru_post") or {})
    return host or f"event:{_event_identity_key(event)}"


def _editorial_event_has_platform_delta(event: dict) -> bool:
    raw = _editorial_event_combined_text(event)
    return bool(_EDITORIAL_PLATFORM_SIGNAL_RE.search(raw) or _has_release_version_token(raw))


def _editorial_event_has_research_signal(event: dict) -> bool:
    raw = _editorial_event_combined_text(event)
    return bool(_EDITORIAL_RESEARCH_SIGNAL_RE.search(raw))


def _editorial_is_large_business_market(event: dict) -> bool:
    raw = _editorial_event_combined_text(event)
    return bool(_EDITORIAL_MARKET_SIGNAL_RE.search(raw) or _DIGEST_IMPORTANCE_MONEY_RE.search(raw))


def _editorial_is_material_product_feature(event: dict) -> bool:
    raw = _editorial_event_combined_text(event)
    if _EDITORIAL_MARKET_FORECAST_RE.search(raw):
        return False
    return _editorial_event_has_platform_delta(event) and float(_event_selection_score(event)) >= 8.0


def _editorial_event_is_low_signal(event: dict) -> bool:
    raw = _editorial_event_combined_text(event)
    if not raw:
        return True
    has_hard_signal = bool(
        _DIGEST_HIGH_SIGNAL_RE.search(raw)
        or _DIGEST_IMPORTANCE_MONEY_RE.search(raw)
        or _DIGEST_CEO_SIGNAL_RE.search(raw)
        or _DIGEST_INVEST_WORD_RE.search(raw)
        or _has_release_version_token(raw)
        or _DIGEST_IMPORTANCE_ACTION_RE.search(raw)
        or _EDITORIAL_PLATFORM_SIGNAL_RE.search(raw)
    )
    return bool(_DIGEST_LOW_SIGNAL_RE.search(raw) and not has_hard_signal)


def _editorial_event_is_consumer_device_filler(event: dict) -> bool:
    raw = _editorial_event_combined_text(event)
    if not raw or not _EDITORIAL_CONSUMER_DEVICE_RE.search(raw):
        return False
    return not _editorial_event_has_platform_delta(event)


def _editorial_event_is_material_hf_finding(event: dict) -> bool:
    raw = _editorial_event_combined_text(event)
    if not raw:
        return False
    if not re.search(r"\b(hugging\s*face|hf)\b", raw, flags=re.I):
        return False
    if _EDITORIAL_HF_RESOURCE_RE.search(raw) and not _editorial_event_has_research_signal(event):
        return False
    return bool(_editorial_event_has_research_signal(event))


def _editorial_event_is_minor_patch_release(event: dict) -> bool:
    raw = _editorial_event_combined_text(event)
    return bool(_DIGEST_MINOR_PATCH_RE.search(raw))


def _editorial_event_is_eligible(event: dict, *, require_paired: bool) -> bool:
    if not event:
        return False
    if require_paired and _event_lane_kind(event) != "paired":
        return False
    raw = _editorial_event_combined_text(event)
    if not raw:
        return False
    if _is_roundup_digest_post((event or {}).get("en_post") or (event or {}).get("ru_post") or {}):
        return False
    if _editorial_event_is_low_signal(event):
        return False
    if _editorial_event_is_consumer_device_filler(event):
        return False
    content = ((event or {}).get("content_category") or "other").strip().lower()
    if content == "community_ecosystem":
        return False
    if content == "hf_findings":
        return _editorial_event_is_material_hf_finding(event)
    if content == "research_benchmark":
        return _editorial_event_has_research_signal(event)
    if content == "release":
        return bool(_editorial_event_has_platform_delta(event) or _editorial_event_has_research_signal(event))
    if content == "product_feature":
        return _editorial_is_material_product_feature(event)
    if content == "business_market":
        return _editorial_is_large_business_market(event)
    if content == "other":
        return bool(float(_event_selection_score(event)) >= 9.0 and _editorial_event_has_platform_delta(event))
    return True


def _editorial_release_candidate(event: dict) -> bool:
    content = ((event or {}).get("content_category") or "").strip().lower()
    if content == "release":
        return bool(_editorial_event_has_platform_delta(event) and not _editorial_event_has_research_signal(event))
    if content == "product_feature":
        return _editorial_is_material_product_feature(event)
    return False


def _editorial_research_candidate(event: dict) -> bool:
    if _editorial_event_has_research_signal(event):
        return True
    content = ((event or {}).get("content_category") or "").strip().lower()
    if content == "hf_findings":
        return _editorial_event_is_material_hf_finding(event)
    return False


def _editorial_policy_security_candidate(event: dict) -> bool:
    content = ((event or {}).get("content_category") or "").strip().lower()
    return content in {"policy_regulation", "security_incident"}


def _editorial_market_deals_candidate(event: dict) -> bool:
    content = ((event or {}).get("content_category") or "").strip().lower()
    if content in {"investment", "partnership_mna"}:
        return True
    if content == "business_market":
        return _editorial_is_large_business_market(event)
    return False


def _editorial_remove_minor_patch_duplicates(events: List[dict]) -> List[dict]:
    if not events:
        return []
    best_release_score: Dict[str, float] = {}
    for ev in events:
        if not _editorial_release_candidate(ev):
            continue
        actor = _editorial_event_actor_key(ev)
        if not actor:
            continue
        score = float(_event_selection_score(ev))
        prev = best_release_score.get(actor)
        if prev is None or score > prev:
            best_release_score[actor] = score

    out: List[dict] = []
    for ev in events:
        if _editorial_release_candidate(ev) and _editorial_event_is_minor_patch_release(ev):
            actor = _editorial_event_actor_key(ev)
            best = float(best_release_score.get(actor, float(_event_selection_score(ev))))
            if best > float(_event_selection_score(ev)) + 0.75:
                continue
        out.append(ev)
    return out


def _editorial_build_candidate_pool(canonical_events: List[dict], *, require_paired: bool) -> Tuple[List[dict], Dict[str, int]]:
    eligible = [ev for ev in canonical_events or [] if _editorial_event_is_eligible(ev, require_paired=require_paired)]
    eligible = _editorial_remove_minor_patch_duplicates(eligible)
    eligible, clause_reasons = _filter_events_by_clause_quality(eligible, max_clause_chars=_EDITORIAL_MAX_CLAUSE_CHARS)
    if not eligible:
        return [], {
            "candidate_events": 0,
            "candidate_paired": 0,
            "candidate_single_lane": 0,
            "candidate_bad_clause": int(clause_reasons.get("bad_clause", 0)),
            "candidate_raw_fallback": int(clause_reasons.get("raw_fallback", 0)),
        }
    return eligible, {
        "candidate_events": len(eligible),
        "candidate_paired": sum(1 for ev in eligible if _event_lane_kind(ev) == "paired"),
        "candidate_single_lane": sum(1 for ev in eligible if _event_lane_kind(ev) != "paired"),
        "candidate_bad_clause": int(clause_reasons.get("bad_clause", 0)),
        "candidate_raw_fallback": int(clause_reasons.get("raw_fallback", 0)),
    }


def _editorial_can_select_event(
    event: dict,
    *,
    section_key: str,
    actor_counts: Dict[str, int],
    actor_content_seen: Dict[str, set],
    candidates: List[dict],
    candidate_idx: int,
    selected_ids: set[str],
) -> bool:
    actor = _editorial_event_actor_key(event)
    content = ((event or {}).get("content_category") or "other").strip().lower() or "other"
    current_count = int(actor_counts.get(actor, 0))
    if current_count <= 0:
        return True
    if section_key != "top_stories":
        return False
    if current_count >= 2:
        return False
    if content in (actor_content_seen.get(actor) or set()):
        return False
    next_alt_score = None
    for other in candidates[candidate_idx + 1 :]:
        other_id = _event_identity_key(other)
        if other_id in selected_ids:
            continue
        other_actor = _editorial_event_actor_key(other)
        if other_actor == actor:
            continue
        next_alt_score = float(_event_selection_score(other))
        break
    if next_alt_score is None:
        return True
    return float(_event_selection_score(event)) >= next_alt_score + _EDITORIAL_TOP_SECOND_ACTOR_MARGIN


def _editorial_select_section_events(
    candidates: List[dict],
    *,
    section_key: str,
    quota: int,
    selected_ids: set[str],
    actor_counts: Dict[str, int],
    actor_content_seen: Dict[str, set],
) -> List[dict]:
    if quota <= 0 or not candidates:
        return []
    picked: List[dict] = []
    ordered = sorted(candidates, key=_event_top_story_sort_key, reverse=True)
    for idx, ev in enumerate(ordered):
        ev_id = _event_identity_key(ev)
        if ev_id in selected_ids:
            continue
        if not _editorial_can_select_event(
            ev,
            section_key=section_key,
            actor_counts=actor_counts,
            actor_content_seen=actor_content_seen,
            candidates=ordered,
            candidate_idx=idx,
            selected_ids=selected_ids,
        ):
            continue
        selected_ids.add(ev_id)
        picked.append(ev)
        actor = _editorial_event_actor_key(ev)
        actor_counts[actor] = int(actor_counts.get(actor, 0)) + 1
        actor_content_seen.setdefault(actor, set()).add(
            ((ev or {}).get("content_category") or "other").strip().lower() or "other"
        )
        if len(picked) >= quota:
            break
    return picked


def _editorial_render_sections(
    sections: Dict[str, List[dict]],
    days: int,
    lang: str,
    *,
    max_clause_chars: int = _EDITORIAL_MAX_CLAUSE_CHARS,
) -> Tuple[str, Dict[str, int]]:
    start, end = _digest_date_range_moscow(days)
    header_html = _format_digest_header_html(lang, start, end)
    mention = _EN_CHANNEL_HANDLE_LINE if lang == "en" else _RU_CHANNEL_HANDLE_LINE
    lines: List[str] = [header_html, ""]
    section_counts: Dict[str, int] = {}
    clause_count = 0
    raw_fallback = 0
    for key in _EDITORIAL_SECTION_ORDER:
        items = sections.get(key) or []
        rendered: List[str] = []
        for ev in items:
            clause, reason = _event_clause_html(ev, lang, max_clause_chars=max_clause_chars)
            if not clause:
                continue
            if reason == "raw_fallback":
                raw_fallback += 1
            rendered.append(clause)
        if not rendered:
            continue
        section_counts[key] = len(rendered)
        clause_count += len(rendered)
        bullet = _editorial_section_bullet(key)
        title = _escape_telegram_html(_editorial_section_title(key, lang))
        lines.append(f"{bullet} <b>{title}:</b> {'; '.join(rendered)}")
    lines.append("")
    lines.append(mention)
    return "\n".join(lines), {
        "section_count": len(section_counts),
        "clause_count": clause_count,
        "raw_fallback": raw_fallback,
        **{f"section_{key}": section_counts.get(key, 0) for key in _EDITORIAL_SECTION_ORDER},
    }


def _editorial_fit_sections_to_visible_limit(
    sections: Dict[str, List[dict]],
    days: int,
) -> Tuple[Dict[str, List[dict]], Dict[str, int], str, str]:
    work = {key: list(items) for key, items in (sections or {}).items()}
    max_visible = max(
        256,
        min(
            4096,
            int(min(int(DIGEST_MAX_VISIBLE_CHARS or 2048), int(DIGEST_MAX_POST_CHARS or 4096))),
        ),
    )

    def _render_current() -> Tuple[str, str, Dict[str, int], Dict[str, int]]:
        en_text, en_meta = _editorial_render_sections(work, days, "en")
        ru_text, ru_meta = _editorial_render_sections(work, days, "ru")
        return en_text, ru_text, en_meta, ru_meta

    en_text, ru_text, en_meta, ru_meta = _render_current()
    while max(_visible_text_len(en_text), _visible_text_len(ru_text)) > max_visible:
        drop_key = next((key for key in _EDITORIAL_SECTION_DROP_ORDER if work.get(key)), "")
        if not drop_key:
            break
        items = work.get(drop_key) or []
        if not items:
            break
        drop_idx = min(
            range(len(items)),
            key=lambda idx: (
                float(_event_selection_score(items[idx])),
                int((items[idx] or {}).get("order_idx") or idx),
            ),
        )
        del items[drop_idx]
        if not items:
            work.pop(drop_key, None)
        en_text, ru_text, en_meta, ru_meta = _render_current()

    drop_reasons = {
        "overflow_impact": max(0, sum(len(v or []) for v in (sections or {}).values()) - sum(len(v or []) for v in work.values())),
        "bad_clause": 0,
        "raw_fallback": max(int(en_meta.get("raw_fallback", 0)), int(ru_meta.get("raw_fallback", 0))),
    }
    return work, drop_reasons, en_text, ru_text


def _editorial_omitted_candidates(pool: List[dict], selected_sections: Dict[str, List[dict]], limit: int = 5) -> List[dict]:
    selected_ids = {
        _event_identity_key(ev)
        for items in (selected_sections or {}).values()
        for ev in (items or [])
    }
    omitted = [ev for ev in pool or [] if _event_identity_key(ev) not in selected_ids]
    omitted.sort(key=_event_top_story_sort_key, reverse=True)
    out: List[dict] = []
    for ev in omitted[: max(1, int(limit or 1))]:
        post = _event_post_for_lang(ev, "ru") or _event_post_for_lang(ev, "en") or {}
        out.append(
            {
                "actor": _event_display_category(ev),
                "content_category": (ev.get("content_category") or "other").strip().lower() or "other",
                "score": round(float(_event_selection_score(ev)), 2),
                "text": (post.get("one_liner") or post.get("one_liner_en") or post.get("one_liner_ru") or "").strip(),
            }
        )
    return out


def build_digest_categorized_editorial(
    posts_en: List[dict],
    posts_ru: List[dict],
    days: int = 7,
) -> Tuple[str, str]:
    data = _prepare_digest_canonical_data(
        posts_en,
        posts_ru,
        days,
        dedupe_trigger_max_items=max(1, int(DIGEST_KEY_MAX_ITEMS)),
    )
    base_stats = _base_digest_stats(data)
    canonical_events = list(data.get("canonical_events") or [])
    require_paired = bool((data.get("posts_en_clean") or []) and (data.get("posts_ru_clean") or []))
    candidate_pool, candidate_stats = _editorial_build_candidate_pool(canonical_events, require_paired=require_paired)

    selected_ids: set[str] = set()
    actor_counts: Dict[str, int] = {}
    actor_content_seen: Dict[str, set] = {}
    sections: Dict[str, List[dict]] = {key: [] for key in _EDITORIAL_SECTION_ORDER}

    candidate_filters = {
        "top_stories": lambda ev: True,
        "releases_launches": _editorial_release_candidate,
        "research_benchmarks": _editorial_research_candidate,
        "policy_security": _editorial_policy_security_candidate,
        "market_deals": _editorial_market_deals_candidate,
    }
    def _section_candidates(key: str) -> List[dict]:
        filt = candidate_filters.get(key, lambda ev: False)
        min_score = _editorial_section_min_score(key)
        return [
            ev for ev in candidate_pool
            if filt(ev) and float(_event_selection_score(ev)) >= min_score
        ]

    for key in ("policy_security", "research_benchmarks", "market_deals"):
        reserve_quota = min(
            _editorial_section_quota(key),
            int(_EDITORIAL_SECTION_RESERVE_MIN.get(key, 0)),
        )
        if reserve_quota <= 0:
            continue
        sections[key] = _editorial_select_section_events(
            _section_candidates(key),
            section_key=key,
            quota=reserve_quota,
            selected_ids=selected_ids,
            actor_counts=actor_counts,
            actor_content_seen=actor_content_seen,
        )

    top_candidates = _section_candidates("top_stories")
    if sections.get("market_deals"):
        non_market_candidates = [
            ev for ev in top_candidates
            if not _editorial_market_deals_candidate(ev)
        ]
        if non_market_candidates:
            top_candidates = non_market_candidates
    sections["top_stories"] = _editorial_select_section_events(
        top_candidates,
        section_key="top_stories",
        quota=_editorial_section_quota("top_stories"),
        selected_ids=selected_ids,
        actor_counts=actor_counts,
        actor_content_seen=actor_content_seen,
    )

    for key in ("policy_security", "research_benchmarks", "market_deals", "releases_launches"):
        remaining = _editorial_section_quota(key) - len(sections.get(key) or [])
        if remaining <= 0:
            continue
        extra = _editorial_select_section_events(
            _section_candidates(key),
            section_key=key,
            quota=remaining,
            selected_ids=selected_ids,
            actor_counts=actor_counts,
            actor_content_seen=actor_content_seen,
        )
        if extra:
            sections.setdefault(key, []).extend(extra)
    sections = {key: items for key, items in sections.items() if items}

    final_sections, drop_reasons, en_text, ru_text = _editorial_fit_sections_to_visible_limit(sections, days)
    final_events = [
        ev
        for key in _EDITORIAL_SECTION_ORDER
        for ev in (final_sections.get(key) or [])
    ]
    omitted = _editorial_omitted_candidates(candidate_pool, final_sections, limit=5)
    en_meta_text, en_render_meta = _editorial_render_sections(final_sections, days, "en")
    ru_meta_text, ru_render_meta = _editorial_render_sections(final_sections, days, "ru")
    # Preserve the already-fitted texts.
    _ = (en_meta_text, ru_meta_text)

    stats = dict(base_stats)
    stats.update(
        {
            "render_mode": "editorial",
            "top_story_events": len(candidate_pool),
            "single_lane_selected": sum(1 for ev in final_events if _event_lane_kind(ev) != "paired"),
            "adaptive_fill_added": 0,
            "adaptive_fill_target": 0,
            "adaptive_fill_visible": max(_visible_text_len(en_text), _visible_text_len(ru_text)),
            "editorial_candidate_events": int(candidate_stats.get("candidate_events", 0)),
            "editorial_candidate_paired": int(candidate_stats.get("candidate_paired", 0)),
            "editorial_candidate_single_lane": int(candidate_stats.get("candidate_single_lane", 0)),
            "editorial_candidate_bad_clause": int(candidate_stats.get("candidate_bad_clause", 0)),
            "editorial_candidate_raw_fallback": int(candidate_stats.get("candidate_raw_fallback", 0)),
            "editorial_section_counts": {
                key: len(final_sections.get(key) or []) for key in _EDITORIAL_SECTION_ORDER
            },
            "editorial_section_count_en": int(en_render_meta.get("section_count", 0)),
            "editorial_section_count_ru": int(ru_render_meta.get("section_count", 0)),
            "editorial_clause_count_en": int(en_render_meta.get("clause_count", 0)),
            "editorial_clause_count_ru": int(ru_render_meta.get("clause_count", 0)),
            "editorial_min_sections_target": int(_EDITORIAL_MIN_SECTIONS),
            "editorial_omitted_candidates": omitted,
            "dropped_overflow": int(drop_reasons.get("overflow_impact", 0)),
            "dropped_bad_clause": int(drop_reasons.get("bad_clause", 0)),
            "raw_clause_fallback": int(drop_reasons.get("raw_fallback", 0)),
            "final_events": len(final_events),
            "drop_reasons": {
                "overflow_impact": int(drop_reasons.get("overflow_impact", 0)),
                "bad_clause": int(drop_reasons.get("bad_clause", 0)),
                "raw_fallback": int(drop_reasons.get("raw_fallback", 0)),
            },
        }
    )
    _set_last_digest_pipeline_stats(stats)
    return en_text, ru_text


def build_digest_categorized(
    posts_en: List[dict],
    posts_ru: List[dict],
    days: int = 7,
) -> Tuple[str, str]:
    """
    Дайджест из постов, которые бот увидел в каналах: posts_en из EN-канала, posts_ru из RU-канала.
    Каждый пост: one_liner, link. Возвращает (текст_EN, текст_RU).
    """
    max_items = max(1, int(DIGEST_KEY_MAX_ITEMS))
    data = _prepare_digest_canonical_data(
        posts_en,
        posts_ru,
        days,
        dedupe_trigger_max_items=max_items,
    )
    base_stats = _base_digest_stats(data)
    canonical_events = list(data.get("canonical_events") or [])
    canonical_reasons = dict(data.get("canonical_reasons") or {})

    top_story_events = list(canonical_events)
    top_story_stats = {
        "top_story_events": len(top_story_events),
        "single_lane_candidates": int(canonical_reasons.get("single_lane", 0)),
        "single_lane_selected": sum(1 for ev in top_story_events if _event_lane_kind(ev) != "paired"),
        "adaptive_fill_added": 0,
        "adaptive_fill_target": 0,
        "adaptive_fill_visible": 0,
    }
    if canonical_events and not DIGEST_INCLUDE_ALL_EVENTS:
        top_story_events, top_story_stats = _select_top_story_events(canonical_events, max_items=max_items)
        top_story_events, fill_stats = _expand_top_story_events_to_fill_budget(
            canonical_events,
            top_story_events,
            days=days,
            max_items=max_items,
        )
        top_story_stats.update(fill_stats)
        top_story_stats["top_story_events"] = len(top_story_events)
        top_story_stats["single_lane_selected"] = sum(1 for ev in top_story_events if _event_lane_kind(ev) != "paired")

    final_events, drop_reasons, en_text, ru_text = _fit_canonical_events_to_visible_limit(top_story_events, days)

    stats = dict(base_stats)
    stats.update(
        {
            "render_mode": "legacy",
            "top_story_events": int(top_story_stats.get("top_story_events", len(top_story_events))),
            "single_lane_selected": int(top_story_stats.get("single_lane_selected", 0)),
            "adaptive_fill_added": int(top_story_stats.get("adaptive_fill_added", 0)),
            "adaptive_fill_target": int(top_story_stats.get("adaptive_fill_target", 0)),
            "adaptive_fill_visible": int(top_story_stats.get("adaptive_fill_visible", 0)),
            "dropped_overflow": int(drop_reasons.get("overflow_impact", 0)),
            "dropped_bad_clause": int(drop_reasons.get("bad_clause", 0)),
            "raw_clause_fallback": int(drop_reasons.get("raw_fallback", 0)),
            "final_events": len(final_events),
            "drop_reasons": {
                "overflow_impact": int(drop_reasons.get("overflow_impact", 0)),
                "bad_clause": int(drop_reasons.get("bad_clause", 0)),
                "raw_fallback": int(drop_reasons.get("raw_fallback", 0)),
            },
        }
    )
    _set_last_digest_pipeline_stats(stats)
    return en_text, ru_text


_X_DIGEST_TITLE_RE = re.compile(r"(weekly digest of news|еженедельный дайджест новостей)", flags=re.I)
_X_THREAD_MAX_CHARS = 280
_X_THREAD_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def _is_digest_title_text(text: str) -> bool:
    return bool(_X_DIGEST_TITLE_RE.search((text or "").strip()))


def _format_x_digest_period(start: datetime, end: datetime) -> str:
    s_m = _X_THREAD_MONTHS[max(0, min(11, int(start.month) - 1))]
    e_m = _X_THREAD_MONTHS[max(0, min(11, int(end.month) - 1))]
    s_d = int(start.day)
    e_d = int(end.day)
    if int(start.year) == int(end.year) and int(start.month) == int(end.month):
        return f"{s_m} {s_d}-{e_d}"
    return f"{s_m} {s_d}-{e_m} {e_d}"


def _truncate_x_thread_text(text: str, max_chars: int) -> str:
    raw = re.sub(r"\s+", " ", (text or "").strip())
    limit = max(1, int(max_chars or 1))
    if len(raw) <= limit:
        return raw
    hard = max(1, limit - 3)
    cut = raw[:hard].rstrip(" ,;:-")
    if " " in cut:
        cut = cut.rsplit(" ", 1)[0].rstrip(" ,;:-")
    if not cut:
        cut = raw[:hard].rstrip(" ,;:-")
    return (cut + "...")[:limit]


def _compact_x_source_url(url: str) -> str:
    raw = _normalize_digest_link((url or "").strip())
    if not raw:
        return ""
    try:
        p = urlsplit(raw)
        if p.scheme in {"http", "https"} and p.netloc:
            out = urlunsplit((p.scheme, p.netloc, p.path or "/", "", ""))
            if len(out) <= 118:
                return out
            base = f"{p.scheme}://{p.netloc}"
            room = max(8, 118 - len(base))
            path = (p.path or "/")[:room].rstrip("/")
            return f"{base}{path}..."
    except Exception:
        pass
    return raw


def build_digest_x_thread_tweets(
    posts_en: List[dict],
    days: int = 7,
    digest_post_url: str = "",
    max_items: int = 12,
) -> List[str]:
    """Build an EN X-thread from weekly digest source posts (root + replies)."""
    keep_n = max(3, min(30, int(max_items or 12)))
    days_n = max(1, min(30, int(days or 7)))
    prepared = []
    for post in posts_en or []:
        if not isinstance(post, dict):
            continue
        one_raw = (post.get("one_liner") or post.get("one_liner_en") or "").strip()
        if _is_digest_title_text(one_raw):
            continue
        source = (post.get("source_link") or post.get("link") or "").strip()
        if not source:
            continue
        row = dict(post)
        row["source_link"] = source
        prepared.append(row)

    posts_clean = _prepare_digest_posts(prepared)
    if prepared and not posts_clean:
        posts_clean = _fallback_digest_posts(prepared, max_items=keep_n)
    if not posts_clean:
        return []

    selected = list(posts_clean)
    if len(selected) > keep_n:
        selected = _select_key_posts(selected, max_items=keep_n, lang="en")
    selected = selected[:keep_n]
    if not selected:
        return []

    idx_by_id = {id(p): i for i, p in enumerate(selected)}
    by_cat: Dict[str, List[dict]] = {}
    for p in selected:
        cat = _infer_digest_category(p)
        by_cat.setdefault(cat, []).append(p)

    rows = []
    seen_keys = set()
    for cat in _compact_category_order(by_cat, "en"):
        items = by_cat.get(cat) or []
        if not items:
            continue
        ranked = sorted(
            items,
            key=lambda p: (
                -_score_digest_item(p, idx_by_id.get(id(p), 0), len(selected)),
                idx_by_id.get(id(p), 0),
            ),
        )
        for p in ranked:
            key = _digest_post_key(p) or f"{cat}:{p.get('source_link') or p.get('link') or p.get('one_liner') or ''}"
            if key in seen_keys:
                continue
            seen_keys.add(key)
            one = _compact_digest_oneliner((p.get("one_liner") or p.get("one_liner_en") or "").strip(), "en")
            one = _normalize_digest_tense(one, "en")
            one = _strip_section_company_prefix(one, cat, "en")
            one = re.sub(r"\s+", " ", one).strip()
            source = _compact_x_source_url(p.get("source_link") or p.get("link") or "")
            if not one or not source:
                continue
            rows.append({"category": cat, "one": one, "source": source})
            if len(rows) >= keep_n:
                break
        if len(rows) >= keep_n:
            break

    if not rows:
        return []

    start, end = _digest_date_range_moscow(days_n)
    period = _format_x_digest_period(start, end)
    root = f"📰 Weekly #AI digest ({period}): releases, infra moves, and key bets."
    digest_url = _compact_x_source_url(digest_post_url)
    if digest_url:
        root = f"{root}\n\nMore details: {digest_url}"
    tweets = [_truncate_x_thread_text(root, _X_THREAD_MAX_CHARS)]

    total = len(rows)
    for idx, row in enumerate(rows, start=1):
        cat = (row.get("category") or "Other").strip() or "Other"
        if cat == "Other":
            cat = "General"
        source_line = f"Source: {row['source']}"
        prefix = f"{idx}/{total} {cat}: "
        budget = _X_THREAD_MAX_CHARS - len(prefix) - 1 - len(source_line)
        if budget < 36:
            prefix = f"{idx}/{total} "
            budget = _X_THREAD_MAX_CHARS - len(prefix) - 1 - len(source_line)
        one = _truncate_x_thread_text(row["one"], max(24, budget))
        tweet = f"{prefix}{one}\n{source_line}"
        if len(tweet) > _X_THREAD_MAX_CHARS:
            shrink = len(tweet) - _X_THREAD_MAX_CHARS
            one = _truncate_x_thread_text(one, max(16, len(one) - shrink))
            tweet = f"{prefix}{one}\n{source_line}"
        tweets.append(tweet.strip())
    return tweets
