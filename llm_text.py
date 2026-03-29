# -*- coding: utf-8 -*-
"""LLM text utilities: HTML processing, link enrichment, OG images, Nitter/X parsing, article fetching."""
import html as html_lib
import json
import logging
import re
import time
from typing import Dict, List, Optional, Tuple
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

import requests

from config import (
    ARTICLE_FETCH_MAX_CHARS,
    ARTICLE_FETCH_TIMEOUT_SECONDS,
    ARTICLE_LINK_ENRICH_ENABLED,
    ARTICLE_LINK_ENRICH_MAX_LINKS,
    ARTICLE_LINK_ENRICH_MAX_TOTAL_CHARS,
    ARTICLE_LINK_ENRICH_TIMEOUT,
    ARTICLE_LINK_ENRICH_TRIGGER_CHARS,
    NITTER_BASE_URL,
    NITTER_BASE_URLS,
    NITTER_THREAD_CACHE_MAX_SIZE as _CFG_NITTER_CACHE_MAX_SIZE,
    NITTER_THREAD_CACHE_TTL_SECONDS as _CFG_NITTER_CACHE_TTL,
    NITTER_THREAD_FETCH_TIMEOUT_SECONDS as _CFG_NITTER_FETCH_TIMEOUT,
    OPENAI_API_KEY,
    OPENAI_MODEL,
    PUBLIC_FOOTER_LINE_EN,
    PUBLIC_FOOTER_LINE_RU,
    SOURCE_HTML_MAX_BYTES,
)
from openai_client import get_client_en as _get_client_en, llm_completion_with_retry
from page_fetcher import get_page_response_sync as get_page_response

logger = logging.getLogger("rss-mod-bot")

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; rv:121.0) Gecko/20100101 Firefox/121.0",
    "Accept": "text/html,application/xhtml+xml",
    "Accept-Language": "en-US,en;q=0.9,ru;q=0.8",
}
_LINK_RE = re.compile(r'<a[^>]+href=["\']([^"\']+)["\']', flags=re.I)
_URL_IN_TEXT_RE = re.compile(r"https?://[^\s<>'\"()]+", flags=re.I)
_SKIP_LINK_EXT_RE = re.compile(
    r"\.(?:png|jpe?g|gif|webp|svg|ico|mp4|webm|mov|m4v|avi|mp3|wav|zip|rar|7z|tar|gz|pdf|docx?|xlsx?|pptx?|csv|xml|json)(?:$|\?)",
    flags=re.I,
)
_META_REFRESH_URL_RE = re.compile(
    r"""http-equiv=["']refresh["'][^>]*content=["'][^"']*?\burl=([^"'>\s]+)""",
    flags=re.I,
)
_JS_LOCATION_REPLACE_RE = re.compile(
    r"""location\.replace\(\s*["']([^"']+)["']\s*\)""",
    flags=re.I,
)
_MAX_SOURCE_HTML_BYTES = SOURCE_HTML_MAX_BYTES
_SOCIAL_PREFIX_RE = re.compile(
    r"^(?:(?:RT\s+by|RT|Repost(?:ed)?\s+by)\s+@[A-Za-z0-9_.-]+:\s*)+",
    flags=re.I,
)
_X_REPLY_PREFIX_RE = re.compile(r"^(?:R\s+to\s+@[A-Za-z0-9_]+:\s*)+", flags=re.I)
_X_REPLY_TO_RE = re.compile(r"^\s*R\s+to\s+@([A-Za-z0-9_]+):\s*", flags=re.I)
_NITTER_STATUS_PATH_RE = re.compile(r"^/([A-Za-z0-9_]+)/status/(\d+)(?:/|$)", flags=re.I)
_X_STATUS_PATH_RE = re.compile(r"^/([A-Za-z0-9_]+)/status/(\d+)(?:/|$)", flags=re.I)
_NITTER_RSS_ITEM_RE = re.compile(r"<item>([\s\S]*?)</item>", flags=re.I)
_META_TAG_RE = re.compile(r"<meta\b[^>]*>", flags=re.I)
_IMG_TAG_RE = re.compile(r"<img\b[^>]*>", flags=re.I)
_DIMENSION_PAIR_RE = re.compile(r"(?<!\d)(\d{2,4})[xX](\d{2,4})(?!\d)")
_NITTER_THREAD_FETCH_TIMEOUT_SECONDS = _CFG_NITTER_FETCH_TIMEOUT
_NITTER_THREAD_MAX_ITEMS = 24
_NITTER_THREAD_SCAN_WINDOW = 12
_NITTER_THREAD_MAX_LINKS = 6
_X_IMAGE_FALLBACK_MAX_LINKS = 3
_X_IMAGE_FALLBACK_MIN_SCORE = 90
_NITTER_THREAD_CACHE_TTL_SECONDS = _CFG_NITTER_CACHE_TTL
_NITTER_THREAD_CACHE_MAX_SIZE = _CFG_NITTER_CACHE_MAX_SIZE
_NITTER_THREAD_CACHE: Dict[str, Tuple[float, List[dict]]] = {}
_BARE_LINK_RE = re.compile(
    r"\b(?:www\.)?(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}(?:/[^\s<>'\"()]+)?",
    flags=re.I,
)
_FIRST_PERSON_RE = re.compile(
    r"\b(?:i|i['’]m|i['’]ve|i['’]d|i['’]ll|me|my|we|we['’]re|we['’]ve|we['’]d|we['’]ll|us|our)\b",
    flags=re.I,
)
_REDDIT_ATTRIBUTION_RE = re.compile(r"\b(?:reddit user|user on reddit|redditor)\b", flags=re.I)
_EN_MONTHS_RE = (
    r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
    r"Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
)
_RU_MONTHS_RE = (
    r"(?:января|февраля|марта|апреля|мая|июня|июля|августа|"
    r"сентября|октября|ноября|декабря)"
)
_EN_INLINE_DATE_RE = re.compile(
    rf"\b(?:on|as of|dated)\s+{_EN_MONTHS_RE}\s+\d{{1,2}}(?:,\s*\d{{4}})?\b",
    flags=re.I,
)
_EN_STANDALONE_DATE_RE = re.compile(
    rf"\b{_EN_MONTHS_RE}\s+\d{{1,2}}(?:,\s*\d{{4}})?\b",
    flags=re.I,
)
_RU_INLINE_DATE_RE = re.compile(
    rf"\b(?:на|от|по\s+состоянию\s+на)\s+\d{{1,2}}\s+{_RU_MONTHS_RE}\s+\d{{4}}(?:\s*г(?:\.|ода)?)?\b",
    flags=re.I,
)
_RU_STANDALONE_DATE_RE = re.compile(
    rf"\b\d{{1,2}}\s+{_RU_MONTHS_RE}\s+\d{{4}}(?:\s*г(?:\.|ода)?)?\b",
    flags=re.I,
)
_EN_CHANNEL_HANDLE_LINE = PUBLIC_FOOTER_LINE_EN
_RU_CHANNEL_HANDLE_LINE = PUBLIC_FOOTER_LINE_RU
_IMAGE_BAD_HINTS = (
    "logo",
    "icon",
    "avatar",
    "profile",
    "emoji",
    "sprite",
    "favicon",
    "apple-touch",
)
_IMAGE_GOOD_HINTS = (
    "hero",
    "cover",
    "featured",
    "social",
    "preview",
    "lead",
    "card",
)
_MICROSOFT_SOURCE_ENRICH_TTL_SECONDS = 1800
_MICROSOFT_SOURCE_ENRICH_MAX_ITEMS = 24
_MICROSOFT_SOURCE_ENRICH_MIN_PRIMARY_CHARS = 280
_MICROSOFT_SOURCE_ENRICH_HINT_TOKENS = {
    "microsoft",
    "copilot",
    "azure",
    "phi",
    "bing",
    "github",
}
_MICROSOFT_SOURCE_ENRICH_GENERIC_TOKENS = {
    "microsoft",
    "copilot",
    "ai",
    "tool",
    "tools",
    "feature",
    "features",
    "launch",
    "launches",
    "launched",
    "new",
    "agent",
    "agents",
    "model",
    "models",
    "work",
}
_OFFICIAL_FEED_ENRICH_STOPWORDS = {
    "http",
    "https",
    "www",
    "com",
    "www2",
    "amp",
    "utm",
    "amphtml",
    "that",
    "this",
    "with",
    "from",
    "into",
    "about",
    "their",
    "there",
    "would",
    "could",
    "should",
    "have",
    "has",
    "had",
    "after",
    "before",
    "which",
    "what",
    "when",
    "where",
    "amid",
    "amidst",
    "over",
    "under",
    "more",
    "most",
    "than",
    "they",
    "them",
    "then",
    "also",
    "says",
    "said",
    "saying",
    "using",
    "used",
    "will",
    "just",
    "into",
    "your",
    "yours",
    "ours",
    "feature",
    "product",
    "technology",
    "software",
    "business",
}
_MICROSOFT_SOURCE_ENRICH_CACHE: Dict[str, Tuple[float, List[dict]]] = {}


def _log_url(url: str, limit: int = 140) -> str:
    raw = (url or "").strip()
    if len(raw) <= limit:
        return raw
    return raw[: limit - 3] + "..."


def _tokenize_official_enrichment_text(text: str) -> set[str]:
    tokens = set()
    for raw in re.findall(r"[a-z0-9]{2,}", (html_lib.unescape(text or "")).lower()):
        if raw.isdigit() or raw in _OFFICIAL_FEED_ENRICH_STOPWORDS:
            continue
        tokens.add(raw)
    return tokens


def _microsoft_source_hint_text(source_url: str, extra_text: str, title_hint: str = "") -> str:
    try:
        parsed = urlsplit((source_url or "").strip())
        path_text = re.sub(r"[^a-z0-9]+", " ", (parsed.path or "").lower())
    except Exception:
        path_text = ""
    title_text = html_lib.unescape(title_hint or "")
    extra = html_lib.unescape(extra_text or "")
    return f"{path_text} {title_text} {extra}".strip()


def _microsoft_source_anchor_text(source_url: str, title_hint: str = "") -> str:
    try:
        parsed = urlsplit((source_url or "").strip())
        path_text = re.sub(r"[^a-z0-9]+", " ", (parsed.path or "").lower())
    except Exception:
        path_text = ""
    title_text = html_lib.unescape(title_hint or "")
    return f"{path_text} {title_text}".strip()


def _fetch_microsoft_source_enrichment_items() -> List[dict]:
    now = time.time()
    cached = _MICROSOFT_SOURCE_ENRICH_CACHE.get("items")
    if cached and now - float(cached[0] or 0.0) <= _MICROSOFT_SOURCE_ENRICH_TTL_SECONDS:
        return list(cached[1] or [])

    rows: List[dict] = []
    try:
        from rss import fetch_feed_microsoft_source

        items = fetch_feed_microsoft_source(max_age_days=14)
    except Exception as e:
        logger.warning("microsoft_source enrichment feed fetch failed: %s", e)
        items = []

    for item in items[:_MICROSOFT_SOURCE_ENRICH_MAX_ITEMS]:
        title = re.sub(r"\s+", " ", (getattr(item, "title", None) or "").strip())
        link = (getattr(item, "link", None) or "").strip()
        description = re.sub(r"\s+", " ", (getattr(item, "description", None) or "").strip())
        if not title or not link:
            continue
        rows.append(
            {
                "title": title,
                "link": link,
                "description": description,
                "tokens": _tokenize_official_enrichment_text(f"{title} {link}"),
            }
        )
    _MICROSOFT_SOURCE_ENRICH_CACHE["items"] = (now, rows)
    return list(rows)


def _microsoft_source_fallback_context(source_url: str, extra_text: str, title_hint: str = "") -> str:
    hint_text = _microsoft_source_hint_text(source_url, extra_text, title_hint=title_hint)
    source_tokens = _tokenize_official_enrichment_text(hint_text)
    anchor_tokens = _tokenize_official_enrichment_text(
        _microsoft_source_anchor_text(source_url, title_hint=title_hint)
    )
    if not source_tokens or not (source_tokens & _MICROSOFT_SOURCE_ENRICH_HINT_TOKENS):
        return ""

    best_title = ""
    best_score = 0
    for row in _fetch_microsoft_source_enrichment_items():
        item_tokens = set(row.get("tokens") or set())
        overlap = source_tokens & item_tokens
        if len(overlap) < 2:
            continue
        specific_overlap = overlap - _MICROSOFT_SOURCE_ENRICH_GENERIC_TOKENS
        anchor_overlap = anchor_tokens & item_tokens
        specific_anchor_overlap = anchor_overlap - _MICROSOFT_SOURCE_ENRICH_GENERIC_TOKENS
        if anchor_tokens and not specific_anchor_overlap:
            continue
        if not specific_overlap:
            continue
        score = len(specific_anchor_overlap) * 20 + len(specific_overlap) * 10 + len(overlap)
        if score <= best_score:
            continue
        best_score = score
        best_title = (row.get("title") or "").strip()

    if not best_title:
        return ""
    clean_title = re.sub(r"\s+", " ", best_title).strip(" .")
    return f"Primary source title: {clean_title}." if clean_title else ""


def _strip_social_prefix(text: str) -> str:
    """Убрать типичные X/RT префиксы вида 'RT by @name:' в начале строки."""
    out = (text or "").strip()
    prev = None
    while out and out != prev:
        prev = out
        out = _SOCIAL_PREFIX_RE.sub("", out).strip()
    return re.sub(r"\s+", " ", out).strip()


def _strip_x_reply_prefix(text: str) -> str:
    """Убрать nitter/X reply-prefix вида 'R to @user:'."""
    out = (text or "").strip()
    prev = None
    while out and out != prev:
        prev = out
        out = _X_REPLY_PREFIX_RE.sub("", out).strip()
    return re.sub(r"\s+", " ", out).strip()


def _is_reddit_link(url: str) -> bool:
    host = (urlsplit((url or "").strip()).netloc or "").lower()
    if host.startswith("www."):
        host = host[4:]
    return (
        host == "reddit.com"
        or host.endswith(".reddit.com")
        or host == "redd.it"
        or host.endswith(".redd.it")
    )


def _strip_emoji_chars(text: str) -> str:
    out_chars = []
    for ch in text or "":
        cp = ord(ch)
        if 0x2600 <= cp <= 0x27BF:
            continue
        if 0x1F000 <= cp <= 0x1FAFF:
            continue
        out_chars.append(ch)
    return "".join(out_chars)


def _lowercase_first_letter(text: str) -> str:
    for idx, ch in enumerate(text or ""):
        if ch.isalpha():
            return f"{text[:idx]}{ch.lower()}{text[idx + 1:]}"
    return text


def _ensure_reddit_user_attribution(text: str) -> str:
    out = re.sub(r"\s+", " ", (text or "").strip()).strip(" \"'«»")
    if not out:
        return "A Reddit user shared an AI workflow update."
    if _REDDIT_ATTRIBUTION_RE.search(out):
        return out
    out_lc = _lowercase_first_letter(out)
    return f"A Reddit user shared {out_lc}"


def _humanize_reddit_rewrite(text: str) -> str:
    out = re.sub(r"\s+", " ", (text or "").strip()).strip(" \"'«»")
    if not out:
        return ""
    out = re.sub(
        r"^A Reddit user\s+(?:reported|said)\s+(?:that\s+)?",
        "A Reddit user shared ",
        out,
        flags=re.I,
    )
    out = re.sub(r"\bdisplays\b", "shows", out, flags=re.I)
    out = re.sub(r"\bfeatures\b", "has", out, flags=re.I)
    out = re.sub(r"\band includes\b", "and even has", out, flags=re.I)
    out = re.sub(r"\s+", " ", out).strip(" \"'«»")
    return out


def _clean_reddit_description_for_rewrite(description: str) -> str:
    out = html_lib.unescape(description or "")
    out = re.sub(r"https?://\S+", " ", out, flags=re.I)
    out = re.sub(r"\bsubmitted by\b[\s\S]*$", " ", out, flags=re.I)
    out = re.sub(r"\[(?:link|comments)\]", " ", out, flags=re.I)
    out = out.replace("•", ". ")
    out = re.sub(r"\s+", " ", out).strip(" \"'«»")
    if not out:
        return ""
    parts = []
    for chunk in re.split(r"(?<=[.!?])\s+", out):
        sentence = re.sub(r"\s+", " ", (chunk or "").strip(" -")).strip(" \"'«»")
        if len(sentence) < 24:
            continue
        parts.append(sentence)
        if len(parts) >= 2:
            break
    candidate = " ".join(parts).strip()
    if not candidate:
        candidate = out[:280].rsplit(" ", 1)[0].strip() if len(out) > 280 else out
    return candidate[:280]


def _rewrite_reddit_title_third_person_heuristic(title: str, description: str = "") -> str:
    out = _strip_emoji_chars((title or "").strip())
    out = re.sub(r"\s+", " ", out).strip(" \"'«»")
    if not out:
        return "A Reddit user shared an AI workflow update."

    replacements = (
        (r"^i['’]ve\s+", "A Reddit user has "),
        (r"^i['’]m\s+", "A Reddit user is "),
        (r"^i\s+", "A Reddit user "),
        (r"^my\s+", "A Reddit user's "),
        (r"^we['’]ve\s+", "A team has "),
        (r"^we['’]re\s+", "A team is "),
        (r"^we\s+", "A team "),
        (r"^our\s+", "A team's "),
    )
    for pattern, repl in replacements:
        if re.search(pattern, out, flags=re.I):
            out = re.sub(pattern, repl, out, count=1, flags=re.I)
            break

    desc = _clean_reddit_description_for_rewrite(description)
    desc_l = desc.lower()
    if "openclaw" in desc_l and "openclaw" not in out.lower():
        out = re.sub(r"[.!?]+$", "", out).strip()
        out = f"{out} for OpenClaw"
    if "real-time" in desc_l and "real-time" not in out.lower():
        out = re.sub(r"[.!?]+$", "", out).strip()
        out = f"{out} with real-time status updates"

    out = re.sub(r"\s+", " ", out).strip(" \"'«»")
    out = _ensure_reddit_user_attribution(out)
    out = _humanize_reddit_rewrite(out)
    if not out.endswith((".", "!", "?")):
        out = f"{out}."
    return out[:220]


def _rewrite_reddit_title_third_person(title: str, description: str = "") -> str:
    base = _rewrite_reddit_title_third_person_heuristic(title, description)
    if not OPENAI_API_KEY:
        return base
    context = _clean_reddit_description_for_rewrite(description)
    try:
        client = _get_client_en()
        resp = llm_completion_with_retry(
            client,
            model=OPENAI_MODEL,
            messages=[
                {
                    "role": "system",
                    "content": (
                        "Rewrite Reddit post titles into exactly one human, community-style sentence in English. "
                        "Tone should feel from-community-for-community (natural, not corporate), "
                        "use only third person, keep one concrete detail if present, remove hype and emoji, "
                        "and never use first-person pronouns (I/we/my/our). Start with explicit author attribution "
                        "like 'A Reddit user ...'. If context names a concrete product/project, include it. No links."
                    ),
                },
                {
                    "role": "user",
                    "content": (
                        f"Title: {title}\n"
                        f"Author context/snippet: {context if context else '—'}\n"
                        "Output exactly one sentence."
                    ),
                },
            ],
            temperature=0.1,
            max_tokens=120,
        )
        out = (resp.choices[0].message.content or "").strip()
        out = _strip_social_prefix(out)
        out = _strip_emoji_chars(out)
        out = re.sub(r"^[•▪️\-–—\s]+", "", out)
        out = re.sub(r"\s*[—-]\s*https?://\S+\s*$", "", out, flags=re.I).strip()
        if out and "\n" in out:
            out = out.split("\n", 1)[0].strip()
        out = re.sub(r"\s+", " ", out).strip(" \"'«»")
        out = _humanize_reddit_rewrite(out)
        if not out:
            return base
        if _FIRST_PERSON_RE.search(out):
            return base
        if not _REDDIT_ATTRIBUTION_RE.search(out):
            return base
        if not out.endswith((".", "!", "?")):
            out = f"{out}."
        return out[:220]
    except Exception as e:
        logger.warning("reddit title rewrite: fallback to heuristic, title=%r err=%s", (title or "")[:120], e)
        return base


def _strip_inline_calendar_dates(text: str) -> str:
    """Убрать из one-liner вставки календарной даты вроде 'on February 23, 2026'."""
    out = (text or "").strip()
    if not out:
        return ""
    out = _EN_INLINE_DATE_RE.sub("", out)
    out = _EN_STANDALONE_DATE_RE.sub("", out)
    out = _RU_INLINE_DATE_RE.sub("", out)
    out = _RU_STANDALONE_DATE_RE.sub("", out)
    # Tidy punctuation/spaces after date removal.
    out = re.sub(r"\s+([,.;:!?])", r"\1", out)
    out = re.sub(r"([,.;:])\1+", r"\1", out)
    out = re.sub(r",\s*(?:and|but)\b", lambda m: f" {m.group(0).split()[-1]}", out, flags=re.I)
    out = re.sub(r"\s{2,}", " ", out).strip(" ,;:-")
    return out


def _decode_html_entities(text: str) -> str:
    return html_lib.unescape(text or "")


def _strip_html_blocks(raw_html: str) -> str:
    cleaned = re.sub(r"<script[\s\S]*?</script>", " ", raw_html or "", flags=re.I)
    cleaned = re.sub(r"<style[\s\S]*?</style>", " ", cleaned, flags=re.I)
    cleaned = re.sub(r"<noscript[\s\S]*?</noscript>", " ", cleaned, flags=re.I)
    return cleaned


def _html_to_text(fragment: str) -> str:
    txt = re.sub(r"<[^>]+>", " ", fragment or "")
    txt = _decode_html_entities(txt)
    return re.sub(r"\s+", " ", txt).strip()


def _extract_primary_block(raw_html: str) -> str:
    html_doc = _strip_html_blocks(raw_html)
    for pattern in (
        r'<div[^>]*class="[^"]*markdown-body[^"]*"[^>]*>([\s\S]*?)</div>',
        r"<article[^>]*>([\s\S]*?)</article>",
        r"<main[^>]*>([\s\S]*?)</main>",
        r'<div[^>]*data-pjax[^>]*>([\s\S]*?)</div>',
        r'<div[^>]*class="[^"]*release-body[^"]*"[^>]*>([\s\S]*?)</div>',
        r'<div[^>]*class="[^"]*content[^"]*"[^>]*>([\s\S]*?)</div>',
        r'<div[^>]*class="[^"]*(?:entry-content|post-content|article-body)[^"]*"[^>]*>([\s\S]*?)</div>',
        r'<div[^>]*class="[^"]*prose[^"]*"[^>]*>([\s\S]*?)</div>',
    ):
        m = re.search(pattern, html_doc, re.I)
        if m:
            block = m.group(1)
            if len(_html_to_text(block)) > 100:
                return block
    return html_doc


def _normalize_candidate_link(base_url: str, href: str) -> Optional[str]:
    raw = (href or "").strip()
    if not raw:
        return None
    if raw.startswith(("mailto:", "javascript:", "#", "tel:")):
        return None
    try:
        abs_url = urljoin(base_url, raw)
        p = urlsplit(abs_url)
        if p.scheme not in ("http", "https"):
            return None
        if not p.netloc:
            return None
        normalized = urlunsplit((p.scheme, p.netloc, p.path or "/", p.query, ""))
        if _SKIP_LINK_EXT_RE.search(normalized):
            return None
        return normalized
    except Exception:
        return None


def _extract_links_for_enrichment(base_url: str, primary_block_html: str, extra_text: str = "") -> List[str]:
    out = []
    seen = set()

    def _push(raw_link: str) -> None:
        u = _normalize_candidate_link(base_url, raw_link)
        if not u or u in seen:
            return
        seen.add(u)
        out.append(u)

    for href in _LINK_RE.findall(primary_block_html or ""):
        _push(_decode_html_entities(href))
    for raw in _URL_IN_TEXT_RE.findall(extra_text or ""):
        _push(raw)
    if not out:
        return out

    src_host = (urlsplit(base_url).netloc or "").lower()
    same_host = [u for u in out if (urlsplit(u).netloc or "").lower() == src_host]
    cross_host = [u for u in out if (urlsplit(u).netloc or "").lower() != src_host]
    return same_host + cross_host


def _extract_client_redirect_target(base_url: str, html_doc: str) -> Optional[str]:
    doc = html_lib.unescape(html_doc or "")
    for pattern in (_META_REFRESH_URL_RE, _JS_LOCATION_REPLACE_RE):
        m = pattern.search(doc)
        if not m:
            continue
        raw = (m.group(1) or "").strip().replace("\\/", "/")
        target = _normalize_candidate_link(base_url, raw)
        if target:
            return target
    return None


def _fetch_link_text_for_enrichment(url: str, timeout: int, max_chars: int, depth: int = 0) -> str:
    try:
        r = get_page_response(url, timeout=timeout, headers=HEADERS)
        if r is None:
            return ""
        content_type = (r.headers.get("Content-Type") or "").lower()
        if content_type and ("text/html" not in content_type and "application/xhtml+xml" not in content_type):
            return ""
        html_doc = (r.text or "")[:_MAX_SOURCE_HTML_BYTES]
        if not html_doc:
            return ""
        if depth < 2:
            redirect_target = _extract_client_redirect_target(url, html_doc)
            if redirect_target and redirect_target != url:
                return _fetch_link_text_for_enrichment(
                    redirect_target,
                    timeout=timeout,
                    max_chars=max_chars,
                    depth=depth + 1,
                )
        primary_block = _extract_primary_block(html_doc)
        text = _html_to_text(primary_block)
        return text[:max_chars] if text else ""
    except Exception as e:
        logger.warning("link enrichment: не удалось загрузить %s: %s", _log_url(url), e)
        return ""


def _enrich_primary_text_with_links(
    source_url: str,
    primary_block_html: str,
    primary_text: str,
    max_chars: int,
    extra_text: str = "",
    force: bool = False,
) -> str:
    base_text = (primary_text or "")[:max_chars]
    if not ARTICLE_LINK_ENRICH_ENABLED:
        return base_text
    if len(base_text) >= ARTICLE_LINK_ENRICH_TRIGGER_CHARS and not force:
        return base_text

    candidates = _extract_links_for_enrichment(source_url, primary_block_html, extra_text=extra_text)
    if not candidates:
        return base_text

    links_budget = max(0, min(ARTICLE_LINK_ENRICH_MAX_TOTAL_CHARS, max_chars // 2))
    max_links = max(0, min(ARTICLE_LINK_ENRICH_MAX_LINKS, len(candidates)))
    if links_budget <= 0 or max_links <= 0:
        return base_text

    per_link_chars = max(300, links_budget // max_links)
    snippets = []
    used_links = 0
    for link in candidates:
        if used_links >= max_links:
            break
        snippet = _fetch_link_text_for_enrichment(
            link,
            timeout=ARTICLE_LINK_ENRICH_TIMEOUT,
            max_chars=per_link_chars,
        )
        if len(snippet) < 40:
            continue
        snippets.append(f"[{_log_url(link, limit=90)}] {snippet}")
        used_links += 1

    if not snippets:
        return base_text

    related_text = " ".join(snippets)
    related_text = re.sub(r"\s+", " ", related_text).strip()[:links_budget]
    if not related_text:
        return base_text

    prefix = " Linked context: "
    primary_budget = max(0, max_chars - len(prefix) - len(related_text))
    enriched = (base_text[:primary_budget] + prefix + related_text).strip()
    logger.info(
        "link enrichment: source=%s links_checked=%d links_used=%d primary_len=%d final_len=%d",
        _log_url(source_url),
        len(candidates[:max_links]),
        used_links,
        len(base_text),
        len(enriched),
    )
    return enriched[:max_chars]


def _normalize_image_meta_url(page_url: str, raw_url: str) -> str:
    out = html_lib.unescape((raw_url or "").strip())
    if not out:
        return ""
    if out.startswith("//"):
        out = "https:" + out
    if out.startswith("/"):
        out = urljoin(page_url, out)
    return out


def _html_tag_attr(tag: str, attr: str) -> str:
    m = re.search(
        rf"""\b{re.escape(attr)}\s*=\s*(['"])(.*?)\1""",
        tag or "",
        flags=re.IGNORECASE | re.DOTALL,
    )
    return (m.group(2) if m else "").strip()


def _to_positive_int(raw: str) -> int:
    token = str(raw or "").strip()
    if not token:
        return 0
    m = re.match(r"^\d{1,5}$", token)
    if not m:
        return 0
    try:
        val = int(token)
    except Exception:
        return 0
    return val if val > 0 else 0


def _upgrade_twitter_image_quality(url: str) -> str:
    raw = (url or "").strip()
    if not raw:
        return raw
    try:
        p = urlsplit(raw)
    except Exception:
        return raw
    host = (p.netloc or "").lower()
    if host.startswith("www."):
        host = host[4:]
    if host != "pbs.twimg.com":
        return raw
    try:
        query = dict(parse_qsl(p.query, keep_blank_values=True))
    except Exception:
        query = {}
    name = (query.get("name") or "").strip().lower()
    if name in {"small", "thumb", "medium", "240x240", "360x360"}:
        query["name"] = "large"
    if not query:
        return raw
    return urlunsplit((p.scheme or "https", p.netloc, p.path, urlencode(query), ""))


def _image_dims_from_url(url: str) -> Tuple[int, int]:
    raw = (url or "").strip()
    if not raw:
        return 0, 0
    try:
        p = urlsplit(raw)
    except Exception:
        p = None
    text = f"{(p.path if p else '')} {(p.query if p else '')}"
    m = _DIMENSION_PAIR_RE.search(text)
    if m:
        return _to_positive_int(m.group(1)), _to_positive_int(m.group(2))
    if p:
        params = {}
        try:
            params = dict(parse_qsl(p.query, keep_blank_values=True))
        except Exception:
            params = {}
        width = _to_positive_int(params.get("w") or params.get("width") or "")
        height = _to_positive_int(params.get("h") or params.get("height") or "")
        return width, height
    return 0, 0


def _score_image_candidate(
    *,
    url: str,
    source_kind: str,
    width_hint: int = 0,
    height_hint: int = 0,
    class_hint: str = "",
) -> int:
    raw = (url or "").strip()
    if not raw:
        return -10_000
    lower_url = raw.lower()
    score = 0
    if source_kind == "og":
        score += 130
    elif source_kind == "twitter":
        score += 115
    else:
        score += 55

    width = width_hint or 0
    height = height_hint or 0
    if width <= 0 or height <= 0:
        w2, h2 = _image_dims_from_url(raw)
        if width <= 0:
            width = w2
        if height <= 0:
            height = h2
    if width > 0 and height > 0:
        area = width * height
        score += min(75, area // 35_000)
        if width >= 1000 and height >= 500:
            score += 20

    class_lc = (class_hint or "").lower()
    for token in _IMAGE_GOOD_HINTS:
        if token in lower_url or token in class_lc:
            score += 14
    for token in _IMAGE_BAD_HINTS:
        if token in lower_url or token in class_lc:
            score -= 60
    if "thumbnail" in lower_url or "thumb" in lower_url:
        score -= 22
    if lower_url.endswith(".svg") or ".svg?" in lower_url:
        score -= 110
    if lower_url.endswith(".gif") or ".gif?" in lower_url:
        score -= 18
    if "name=large" in lower_url:
        score += 18
    if "name=small" in lower_url or "name=thumb" in lower_url:
        score -= 18
    return score


def _best_srcset_candidate(page_url: str, raw_srcset: str) -> str:
    srcset = (raw_srcset or "").strip()
    if not srcset:
        return ""
    best_url = ""
    best_width = 0
    for chunk in srcset.split(","):
        token = (chunk or "").strip()
        if not token:
            continue
        parts = token.split()
        candidate_raw = (parts[0] if parts else "").strip()
        if not candidate_raw:
            continue
        normalized = _normalize_image_meta_url(page_url, candidate_raw)
        normalized = _upgrade_twitter_image_quality(normalized)
        width = 0
        if len(parts) > 1:
            width = _to_positive_int(parts[1].rstrip("w"))
        if not best_url or width > best_width:
            best_url = normalized
            best_width = width
    return best_url


def _extract_image_candidates_from_html(page_url: str, html_doc: str) -> List[Tuple[str, int]]:
    scored: Dict[str, int] = {}

    def _add(url_raw: str, source_kind: str, width_hint: int = 0, height_hint: int = 0, class_hint: str = "") -> None:
        normalized = _normalize_image_meta_url(page_url, url_raw)
        normalized = _upgrade_twitter_image_quality(normalized)
        if not normalized.startswith(("http://", "https://")):
            return
        score = _score_image_candidate(
            url=normalized,
            source_kind=source_kind,
            width_hint=width_hint,
            height_hint=height_hint,
            class_hint=class_hint,
        )
        prev = scored.get(normalized)
        if prev is None or score > prev:
            scored[normalized] = score

    last_og_url = ""
    for m in _META_TAG_RE.finditer(html_doc or ""):
        tag = (m.group(0) or "").strip()
        if not tag:
            continue
        key = (_html_tag_attr(tag, "property") or _html_tag_attr(tag, "name")).strip().lower()
        content = html_lib.unescape((_html_tag_attr(tag, "content") or "").strip())
        if not key or not content:
            continue
        if key in {"og:image", "og:image:url", "og:image:secure_url"}:
            _add(content, "og")
            last_og_url = _upgrade_twitter_image_quality(_normalize_image_meta_url(page_url, content))
            continue
        if key in {"twitter:image", "twitter:image:src"}:
            _add(content, "twitter")
            continue
        if key == "og:image:width" and last_og_url:
            w = _to_positive_int(content)
            if w > 0:
                _add(last_og_url, "og", width_hint=w)
            continue
        if key == "og:image:height" and last_og_url:
            h = _to_positive_int(content)
            if h > 0:
                _add(last_og_url, "og", height_hint=h)
            continue

    for m in _IMG_TAG_RE.finditer(html_doc or ""):
        tag = (m.group(0) or "").strip()
        if not tag:
            continue
        src = (_html_tag_attr(tag, "src") or "").strip()
        srcset = (_html_tag_attr(tag, "srcset") or "").strip()
        best_srcset = _best_srcset_candidate(page_url, srcset)
        candidate = best_srcset or src
        if not candidate:
            continue
        width = _to_positive_int(_html_tag_attr(tag, "width"))
        height = _to_positive_int(_html_tag_attr(tag, "height"))
        class_hint = (_html_tag_attr(tag, "class") or "") + " " + (_html_tag_attr(tag, "id") or "")
        _add(candidate, "img", width_hint=width, height_hint=height, class_hint=class_hint)

    if not scored:
        return []
    return sorted(scored.items(), key=lambda row: row[1], reverse=True)


def _read_response_bytes_for_images(response, max_bytes: int) -> bytes:
    chunk = b""
    if response is None:
        return chunk
    try:
        iter_content = getattr(response, "iter_content", None)
        if callable(iter_content):
            for b in iter_content(chunk_size=4096):
                if not b:
                    continue
                chunk += b
                if len(chunk) >= max_bytes:
                    break
            return chunk
    except Exception:
        pass
    raw = getattr(response, "content", b"") or b""
    if isinstance(raw, str):
        raw = raw.encode("utf-8", errors="ignore")
    return bytes(raw[:max_bytes])


def _is_html_content_type(headers_obj) -> bool:
    if not hasattr(headers_obj, "get"):
        return True
    ctype = str(headers_obj.get("Content-Type") or "").lower()
    if not ctype:
        return True
    return ("html" in ctype) or ("xhtml" in ctype)


def _fetch_page_html_bytes_for_images(url: str, timeout: int, max_bytes: int) -> bytes:
    r = get_page_response(
        url,
        timeout=timeout,
        stream=True,
        headers=HEADERS,
        max_retries=1,
        backoff_seconds=0.2,
        allow_domain_fallbacks=False,
    )
    if r is not None and _is_html_content_type(getattr(r, "headers", None)):
        chunk = _read_response_bytes_for_images(r, max_bytes)
        if chunk:
            return chunk

    # Fallback for sources where primary fetcher occasionally returns empty/None.
    try:
        with requests.get(
            url,
            timeout=timeout,
            headers=HEADERS,
            stream=True,
            allow_redirects=True,
        ) as fallback:
            fallback.raise_for_status()
            if not _is_html_content_type(getattr(fallback, "headers", None)):
                return b""
            chunk = _read_response_bytes_for_images(fallback, max_bytes)
            return chunk
    except Exception as e:
        logger.debug("image fetch fallback failed for %s: %s", _log_url(url), e)
        return b""


def _fetch_best_image_from_page(url: str, timeout: int, max_bytes: int) -> Tuple[str, int]:
    chunk = _fetch_page_html_bytes_for_images(url, timeout=timeout, max_bytes=max_bytes)
    if not chunk:
        return "", -10_000
    html_doc = chunk.decode("utf-8", errors="ignore")
    if not html_doc:
        return "", -10_000
    candidates = _extract_image_candidates_from_html(url, html_doc)
    if not candidates:
        return "", -10_000
    best_url, best_score = candidates[0]
    return best_url, best_score


def fetch_all_images_from_page(
    url: str,
    max_items: int = 8,
    timeout: int = 8,
    max_bytes: int = 300_000,
) -> List[str]:
    """Извлечь все изображения со страницы (og:image, img) для Telegraph и т.п."""
    if not url or not url.startswith("http"):
        return []
    try:
        chunk = _fetch_page_html_bytes_for_images(url, timeout=timeout, max_bytes=max_bytes)
        if not chunk:
            return []
        html_doc = chunk.decode("utf-8", errors="ignore")
        if not html_doc:
            return []
        candidates = _extract_image_candidates_from_html(url, html_doc)
        out: List[str] = []
        for img_url, _ in candidates[:max_items]:
            if img_url and img_url not in out:
                out.append(img_url)
        return out
    except Exception as e:
        logger.warning("fetch_all_images_from_page: %s для %s", e, _log_url(url))
        return []


def _x_status_context_links(url: str, max_links: int = _X_IMAGE_FALLBACK_MAX_LINKS) -> List[str]:
    if max_links <= 0:
        return []
    base, username, status_id = _split_status_url_for_thread(url)
    if not base or not username or not status_id:
        return []
    try:
        _txt, links = _build_nitter_thread_context(url, max_chars=1400)
    except Exception:
        return []
    out: List[str] = []
    seen: set[str] = set()
    for raw in links or []:
        candidate = (raw or "").strip()
        if not candidate or candidate in seen:
            continue
        try:
            p = urlsplit(candidate)
        except Exception:
            continue
        host = (p.netloc or "").lower()
        if host.startswith("www."):
            host = host[4:]
        if _is_x_host(host) or _is_nitter_host(host):
            continue
        normalized = urlunsplit((p.scheme, p.netloc, p.path or "/", p.query, ""))
        if _SKIP_LINK_EXT_RE.search(normalized):
            continue
        seen.add(normalized)
        out.append(normalized)
        if len(out) >= max_links:
            break
    return out


def fetch_og_image(url: str, timeout: int = 5, max_bytes: int = 80_000) -> Optional[str]:
    """Загрузить первые байты страницы и вернуть URL из og:image (для парсеров без медиа в фиде)."""
    if not url or not url.startswith("http"):
        return None
    try:
        best_url, best_score = _fetch_best_image_from_page(url, timeout=timeout, max_bytes=max_bytes)
        # Для X/nitter status без собственной картинки добираем релевантный image из внешних ссылок треда.
        if best_score < _X_IMAGE_FALLBACK_MIN_SCORE:
            for candidate_link in _x_status_context_links(url):
                linked_url, linked_score = _fetch_best_image_from_page(
                    candidate_link,
                    timeout=max(2, min(timeout, 5)),
                    max_bytes=max_bytes,
                )
                if linked_score > best_score:
                    best_url = linked_url
                    best_score = linked_score
        if best_url:
            return best_url
    except Exception as e:
        logger.warning("fetch_og_image: ошибка для %s: %s", _log_url(url), e)
    return None


def _is_nitter_host(host: str) -> bool:
    h = (host or "").strip().lower()
    if h.startswith("www."):
        h = h[4:]
    return h == "nitter.net" or h.startswith("nitter.") or h.endswith(".nitter.net")


def _is_x_host(host: str) -> bool:
    h = (host or "").strip().lower()
    if h.startswith("www."):
        h = h[4:]
    return h in {"x.com", "twitter.com", "mobile.twitter.com"}


def _preferred_nitter_base() -> str:
    candidates = list(NITTER_BASE_URLS or []) + [NITTER_BASE_URL, "https://nitter.net"]
    for raw in candidates:
        base = (raw or "").strip().rstrip("/")
        if base.startswith("http://") or base.startswith("https://"):
            return base
    return "https://nitter.net"


def _split_status_url_for_thread(url: str) -> Tuple[str, str, str]:
    raw = (url or "").strip()
    if not raw:
        return "", "", ""
    try:
        p = urlsplit(raw)
    except Exception:
        return "", "", ""
    username = ""
    status_id = ""
    if _is_nitter_host(p.netloc):
        m = _NITTER_STATUS_PATH_RE.match(p.path or "")
        if m:
            username = (m.group(1) or "").strip()
            status_id = (m.group(2) or "").strip()
            base = f"{p.scheme or 'https'}://{p.netloc}".rstrip("/")
        else:
            return "", "", ""
    elif _is_x_host(p.netloc):
        m = _X_STATUS_PATH_RE.match(p.path or "")
        if not m:
            return "", "", ""
        username = (m.group(1) or "").strip()
        status_id = (m.group(2) or "").strip()
        base = _preferred_nitter_base()
    else:
        return "", "", ""
    if not username or not status_id:
        return "", "", ""
    return base, username, status_id


def _extract_rss_tag(item_xml: str, tag: str) -> str:
    m = re.search(rf"<{tag}\b[^>]*>([\s\S]*?)</{tag}>", item_xml or "", flags=re.I)
    return (m.group(1) if m else "").strip()


def _clean_nitter_rss_text(text: str) -> str:
    out = re.sub(r"<!\[CDATA\[|\]\]>", " ", _decode_html_entities(text or ""), flags=re.I)
    out = re.sub(r"<[^>]+>", " ", out)
    out = _strip_social_prefix(out)
    out = _strip_x_reply_prefix(out)
    out = re.sub(r"\s+", " ", out).strip()
    return out


def _normalize_nitter_context_link(base_url: str, raw: str) -> str:
    token = _decode_html_entities(raw or "").strip().strip("()[]{}<>")
    token = token.rstrip(".,;:!?\"'")
    if not token:
        return ""
    normalized = ""
    if "://" not in token and "." in token and not token.startswith("@") and not token.startswith("/"):
        normalized = _normalize_candidate_link(base_url, f"https://{token.lstrip('/')}")
    if not normalized:
        normalized = _normalize_candidate_link(base_url, token)
    if not normalized:
        return ""
    try:
        p = urlsplit(normalized)
        host = (p.netloc or "").lower()
        if host.startswith("www."):
            host = host[4:]
        path = (p.path or "").lower()
        # Не плодим внутренние twitter/nitter status-ссылки — берём внешние источники.
        if "/status/" in path and (_is_nitter_host(host) or _is_x_host(host)):
            return ""
    except Exception:
        return ""
    return normalized


def _extract_nitter_item_links(base_url: str, title_raw: str, desc_raw: str) -> List[str]:
    merged_html = f"{title_raw or ''} {desc_raw or ''}"
    merged_text = _decode_html_entities(re.sub(r"<[^>]+>", " ", merged_html))
    out: List[str] = []
    seen: set[str] = set()

    def _push(raw_link: str) -> None:
        normalized = _normalize_nitter_context_link(base_url, raw_link)
        if not normalized or normalized in seen:
            return
        seen.add(normalized)
        out.append(normalized)

    for href in _LINK_RE.findall(merged_html):
        _push(href)
    for raw_link in _URL_IN_TEXT_RE.findall(merged_text):
        _push(raw_link)
    for raw_link in _BARE_LINK_RE.findall(merged_text):
        _push(raw_link)
    return out[:_NITTER_THREAD_MAX_LINKS]


def _parse_nitter_rss_items(xml_text: str, username: str, base_url: str) -> List[dict]:
    out: List[dict] = []
    uname = (username or "").strip().lower()
    base = (base_url or "").strip() or _preferred_nitter_base()
    for raw_item in _NITTER_RSS_ITEM_RE.findall(xml_text or "")[:_NITTER_THREAD_MAX_ITEMS]:
        link = _clean_nitter_rss_text(_extract_rss_tag(raw_item, "link"))
        if not link:
            continue
        try:
            path = (urlsplit(link).path or "").strip()
        except Exception:
            continue
        m_status = _NITTER_STATUS_PATH_RE.match(path)
        if not m_status:
            continue
        status_id = (m_status.group(2) or "").strip()
        title_raw = _extract_rss_tag(raw_item, "title")
        desc_raw = _extract_rss_tag(raw_item, "description")
        title_text = _clean_nitter_rss_text(title_raw)
        desc_text = _clean_nitter_rss_text(desc_raw)
        item_links = _extract_nitter_item_links(base, title_raw, desc_raw)
        text = title_text if len(title_text) >= len(desc_text) else desc_text
        if not text:
            continue
        title_plain = _decode_html_entities(re.sub(r"<[^>]+>", " ", title_raw or ""))
        reply_to_match = _X_REPLY_TO_RE.match(title_plain)
        reply_to = (reply_to_match.group(1) if reply_to_match else "").strip().lower()
        out.append(
            {
                "status_id": status_id,
                "text": text,
                "is_self_reply": bool(reply_to and reply_to == uname),
                "links": item_links,
            }
        )
    return out


def _fetch_nitter_rss_items(base_url: str, username: str) -> List[dict]:
    rss_url = f"{(base_url or '').rstrip('/')}/{(username or '').strip()}/rss"
    if not rss_url.startswith("http"):
        return []
    now = time.time()
    cached = _NITTER_THREAD_CACHE.get(rss_url)
    if cached and (now - float(cached[0] or 0.0) <= _NITTER_THREAD_CACHE_TTL_SECONDS):
        return list(cached[1] or [])
    try:
        headers = {
            "User-Agent": HEADERS.get("User-Agent") or "Mozilla/5.0",
            "Accept": "application/rss+xml,application/xml,text/xml;q=0.9,*/*;q=0.8",
        }
        r = get_page_response(
            rss_url,
            timeout=_NITTER_THREAD_FETCH_TIMEOUT_SECONDS,
            headers=headers,
            allow_domain_fallbacks=False,
        )
        if r is None:
            return []
        xml_text = (r.text or "").strip()
        if not xml_text:
            return []
        items = _parse_nitter_rss_items(xml_text, username, base_url)
        if len(_NITTER_THREAD_CACHE) >= _NITTER_THREAD_CACHE_MAX_SIZE:
            stale = [k for k, (ts, _) in _NITTER_THREAD_CACHE.items() if now - ts > _NITTER_THREAD_CACHE_TTL_SECONDS]
            for k in stale:
                del _NITTER_THREAD_CACHE[k]
            if len(_NITTER_THREAD_CACHE) >= _NITTER_THREAD_CACHE_MAX_SIZE:
                oldest_key = min(_NITTER_THREAD_CACHE, key=lambda k: _NITTER_THREAD_CACHE[k][0])
                del _NITTER_THREAD_CACHE[oldest_key]
        _NITTER_THREAD_CACHE[rss_url] = (now, items)
        return list(items)
    except Exception as e:
        logger.warning("nitter thread: rss fetch failed for %s: %s", _log_url(rss_url), e)
        return []


def _build_nitter_thread_context(url: str, max_chars: int) -> Tuple[str, List[str]]:
    base_url, username, target_status_id = _split_status_url_for_thread(url)
    if not base_url or not username or not target_status_id:
        return "", []
    items = _fetch_nitter_rss_items(base_url, username)
    if not items:
        return "", []

    current_idx = -1
    for idx, row in enumerate(items):
        if (row.get("status_id") or "").strip() == target_status_id:
            current_idx = idx
            break
    if current_idx < 0:
        return "", []

    root_idx = current_idx
    if bool(items[current_idx].get("is_self_reply")):
        upper = min(len(items), current_idx + _NITTER_THREAD_SCAN_WINDOW + 1)
        for idx in range(current_idx + 1, upper):
            if not bool(items[idx].get("is_self_reply")):
                root_idx = idx
                break

    newest_idx = root_idx
    lower = max(-1, root_idx - _NITTER_THREAD_SCAN_WINDOW - 1)
    idx = root_idx - 1
    while idx > lower and idx >= 0:
        if not bool(items[idx].get("is_self_reply")):
            break
        newest_idx = idx
        idx -= 1

    if not (newest_idx <= current_idx <= root_idx):
        newest_idx = current_idx
        root_idx = current_idx

    texts: List[str] = []
    links: List[str] = []
    link_seen: set[str] = set()
    seen: set[str] = set()
    for idx in range(root_idx, newest_idx - 1, -1):
        txt = (items[idx].get("text") or "").strip()
        if not txt or txt in seen:
            continue
        seen.add(txt)
        texts.append(txt)
        for link in (items[idx].get("links") or []):
            url = (link or "").strip()
            if not url or url in link_seen:
                continue
            link_seen.add(url)
            links.append(url)
            if len(links) >= _NITTER_THREAD_MAX_LINKS:
                break
    if not texts:
        return "", []
    if len(texts) == 1:
        return texts[0][: max(80, int(max_chars or 6000))], links

    prefix = f"Thread by @{username}: "
    lines = [f"{i}. {txt}" for i, txt in enumerate(texts, start=1)]
    out = prefix + " ".join(lines)
    budget = max(80, int(max_chars or 6000))
    while len(lines) > 1 and len(out) > budget:
        lines.pop()
        out = prefix + " ".join(lines)
    return out[:budget], links


def fetch_article_text(url: str, max_chars: int = 0, extra_text_for_links: str = "", title_hint: str = "") -> str:
    if max_chars <= 0:
        max_chars = ARTICLE_FETCH_MAX_CHARS
    if not url or not url.startswith("http"):
        return ""
    nitter_text, nitter_links = _build_nitter_thread_context(url, max_chars=max_chars)
    if nitter_text:
        extra_parts = [nitter_text]
        if nitter_links:
            extra_parts.extend(nitter_links)
        return _enrich_primary_text_with_links(
            source_url=url,
            primary_block_html="",
            primary_text=nitter_text,
            max_chars=max_chars,
            extra_text=" ".join(extra_parts),
            force=True,
        )
    try:
        r = get_page_response(url, timeout=ARTICLE_FETCH_TIMEOUT_SECONDS, headers=HEADERS)
        if r is None:
            logger.warning("fetch_article_text: не удалось загрузить %s", _log_url(url))
            fallback_context = _microsoft_source_fallback_context(url, extra_text_for_links, title_hint=title_hint)
            if not fallback_context:
                return ""
            return _enrich_primary_text_with_links(
                source_url=url,
                primary_block_html="",
                primary_text=fallback_context,
                max_chars=max_chars,
                extra_text=extra_text_for_links,
                force=True,
            )
        raw_html = (r.text or "")[:_MAX_SOURCE_HTML_BYTES]
    except Exception as e:
        logger.warning("fetch_article_text: ошибка для %s: %s", _log_url(url), e)
        fallback_context = _microsoft_source_fallback_context(url, extra_text_for_links, title_hint=title_hint)
        if not fallback_context:
            return ""
        return _enrich_primary_text_with_links(
            source_url=url,
            primary_block_html="",
            primary_text=fallback_context,
            max_chars=max_chars,
            extra_text=extra_text_for_links,
            force=True,
        )
    primary_block_html = _extract_primary_block(raw_html)
    primary_text = _html_to_text(primary_block_html)
    if not primary_text:
        primary_text = _html_to_text(raw_html)
    if len(primary_text) < 300:
        full_text = _html_to_text(raw_html)
        if len(full_text) > len(primary_text) and len(full_text) >= 300:
            primary_text = full_text
    if not primary_text:
        fallback_context = _microsoft_source_fallback_context(url, extra_text_for_links, title_hint=title_hint)
        if not fallback_context:
            return ""
        return _enrich_primary_text_with_links(
            source_url=url,
            primary_block_html="",
            primary_text=fallback_context,
            max_chars=max_chars,
            extra_text=extra_text_for_links,
            force=True,
        )
    if len(primary_text) < _MICROSOFT_SOURCE_ENRICH_MIN_PRIMARY_CHARS:
        fallback_context = _microsoft_source_fallback_context(url, extra_text_for_links, title_hint=title_hint)
        if fallback_context and fallback_context not in primary_text:
            primary_text = f"{primary_text.strip()} {fallback_context}".strip()
    return _enrich_primary_text_with_links(
        source_url=url,
        primary_block_html=primary_block_html,
        primary_text=primary_text,
        max_chars=max_chars,
        extra_text=extra_text_for_links,
    )
