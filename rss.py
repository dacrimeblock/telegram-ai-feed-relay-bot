# -*- coding: utf-8 -*-
import hashlib
import html
import json
import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import List, Optional
from urllib.parse import parse_qsl, unquote, urlencode, urlparse, urlsplit, urlunparse, urlunsplit
from urllib.request import Request, urlopen

import feedparser

from config import PUBLIC_USER_AGENT

_PARSER_SOURCES_MAX_WORKERS = 20
_FEED_RETRY_ATTEMPTS = 3
_FEED_RETRY_BACKOFF = 1.0

logger = logging.getLogger("rss-mod-bot")

# Паттерны даты в URL path: /2024/01/15/, /2024-01-15/, /20240115/
_URL_DATE_PATTERNS = [
    (re.compile(r"/(\d{4})/(\d{1,2})/(\d{1,2})(?:/|$|[?#-])"), "YYYY/MM/DD"),
    (re.compile(r"/(\d{4})-(\d{1,2})-(\d{1,2})(?:/|$|[?#-])"), "YYYY-MM-DD"),
    (re.compile(r"/(\d{4})(\d{2})(\d{2})(?:/|$|[?#-])"), "YYYYMMDD"),
    (re.compile(r"/(\d{4})/(\d{1,2})(?:/|$|[?#-])"), "YYYY/MM"),  # месяц — 1-е число
]


def _extract_date_from_url(url: str) -> Optional[str]:
    """Извлечь дату из path URL. Паттерны: /2024/01/15/, /2024-01-15/, /20240115/, /2024/01/.
    Возвращает ISO строку YYYY-MM-DD или None."""
    if not (url or "").strip():
        return None
    try:
        p = urlparse(url)
        path = (p.path or "").strip()
        if not path:
            return None
        path = "/" + path.strip("/") + "/"
        for pat, _fmt in _URL_DATE_PATTERNS:
            m = pat.search(path)
            if m:
                g = m.groups()
                if len(g) == 3:
                    y, mo, d = int(g[0]), int(g[1]), int(g[2])
                elif len(g) == 2:
                    y, mo, d = int(g[0]), int(g[1]), 1
                else:
                    continue
                if 1990 <= y <= 2030 and 1 <= mo <= 12 and 1 <= d <= 31:
                    return f"{y:04d}-{mo:02d}-{d:02d}"
    except Exception:
        pass
    return None
_HTML_MEDIA_ATTR_RE = re.compile(r"""(?:href|src)=["']([^"']+)["']""", flags=re.IGNORECASE)
_IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".gif")
_VIDEO_EXTS = (".mp4", ".webm", ".mov", ".m4v", ".gifv")
_HTML_MEDIA_FALLBACK_BLOCKED_HOSTS = {
    "artificialintelligence-news.com",
}
_PARSER_DATE_ENRICH_TIMEOUT = 8
_PARSER_DATE_ENRICH_MAX_FETCH = 20
_PARSER_DATE_CACHE_TTL_SECONDS = 3600
_PARSER_DATE_CACHE: dict[str, tuple[str, float, str]] = {}
_PARSER_JSON_LD_RE = re.compile(
    r"""<script[^>]+type=["']application/ld\+json["'][^>]*>(.*?)</script>""",
    flags=re.IGNORECASE | re.DOTALL,
)
_PARSER_META_TAG_RE = re.compile(r"""<meta\s+[^>]*>""", flags=re.IGNORECASE)
_PARSER_TIME_TAG_RE = re.compile(r"""<time\s+[^>]*>""", flags=re.IGNORECASE)
_PARSER_JS_PUBLISHED_RE = re.compile(
    r"""(?i)(?:\\?["'](?:publishedOn|published_at|publishedAt|publishDate|datePublished|publicationDate|publication_date)\\?["']\s*:\s*\\?["']([^"']+)\\?["'])"""
)
_PARSER_DATE_META_KEYS = {
    "article:published_time",
    "og:published_time",
    "parsely-pub-date",
    "publishdate",
    "pubdate",
    "datepublished",
    "citation_publication_date",
    "dc.date",
    "dc.date.issued",
    "date",
    "itemprop:datepublished",
    "itemprop:datecreated",
}
_PARSER_JSON_DATE_KEYS = {
    "datepublished",
    "publishedon",
    "published_at",
    "publishedat",
    "publishdate",
    "publicationdate",
    "publication_date",
    "pubdate",
}
_CLAUDE_RELEASE_NOTES_URL = "https://support.claude.com/en/articles/12138966-release-notes"
_CLAUDE_RELEASE_NOTES_FEED_URL = "parser:claude_release_notes"
_OPENAI_CODEX_CHANGELOG_RSS_URL = "https://developers.openai.com/codex/changelog/rss.xml"
_OPENAI_CODEX_CHANGELOG_FEED_URL = "parser:openai_codex_changelog"
_OPENAI_NEWS_RSS_URL = "https://openai.com/news/rss.xml"
_OPENAI_NEWS_FEED_URL = "parser:openai_news"
_TIME_AI_RSS_URL = "https://rss.app/feeds/vsYyCVfPxiwxZpCm.xml"
_TIME_AI_FEED_URL = "parser:time_ai_feed"
_WSJ_AI_RSS_URL = "https://rss.app/feeds/UlslEGyntKsStQQL.xml"
_WSJ_AI_FEED_URL = "parser:wsj_ai_feed"
_LESSWRONG_RSS_URL = "https://www.lesswrong.com/feed.xml"
_LESSWRONG_FEED_URL = "parser:lesswrong_feed"
_CNBC_AI_RSS_URL = "https://rss.app/feeds/koQOZdXwY0ixKm2P.xml"
_CNBC_AI_FEED_URL = "parser:cnbc_ai_feed"
_TECHCRUNCH_AI_RSS_URL = "https://techcrunch.com/category/artificial-intelligence/feed/"
_TECHCRUNCH_AI_FEED_URL = "parser:techcrunch_ai_feed"
_AI_NEWS_RSS_URL = "https://www.artificialintelligence-news.com/feed/"
_AI_NEWS_FEED_URL = "parser:ai_news_feed"
_THE_DECODER_RSS_URL = "https://the-decoder.com/feed/"
_THE_DECODER_FEED_URL = "parser:the_decoder_feed"
_HF_BLOG_RSS_URL = "https://huggingface.co/blog/feed.xml"
_HF_BLOG_FEED_URL = "parser:hf_blog_feed"
_MIDJOURNEY_UPDATES_RSS_URL = "https://updates.midjourney.com/rss/"
_MIDJOURNEY_UPDATES_FEED_URL = "parser:midjourney_updates_feed"
_WINDSURF_BLOG_RSS_URL = "https://windsurf.com/feed.xml"
_WINDSURF_BLOG_FEED_URL = "parser:windsurf_blog_feed"
_STABILITY_NEWS_RSS_URL = "https://stability.ai/news?format=rss"
_STABILITY_NEWS_FEED_URL = "parser:stability_news_feed"
_AWS_ML_BLOG_RSS_URL = "https://aws.amazon.com/blogs/machine-learning/feed/"
_AWS_ML_BLOG_FEED_URL = "parser:aws_ml_blog_feed"
_AZURE_AI_BLOG_RSS_URL = "https://techcommunity.microsoft.com/plugins/custom/microsoft/o365/custom-blog-rss?board=Azure-AI-Services-blog&size=20"
_AZURE_AI_BLOG_FEED_URL = "parser:azure_ai_blog_feed"
_MICROSOFT_SOURCE_RSS_URL = "https://news.microsoft.com/source/feed/"
_MICROSOFT_SOURCE_FEED_URL = "parser:microsoft_source_feed"
_REPLIT_BLOG_RSS_URL = "https://blog.replit.com/feed.xml"
_REPLIT_BLOG_FEED_URL = "parser:replit_blog_feed"
_GITHUB_BLOG_RSS_URL = "https://github.blog/feed/"
_GITHUB_BLOG_FEED_URL = "parser:github_blog_feed"
_MICROSOFT_SOURCE_ALLOWED_HOSTS = {"microsoft.com", "news.microsoft.com", "blogs.microsoft.com"}
_MICROSOFT_SOURCE_AI_TOKENS = {
    "ai",
    "copilot",
    "agent",
    "agents",
    "llm",
    "model",
    "models",
    "machine",
    "learning",
    "azure",
    "phi",
}
_CLAUDE_NEXT_DATA_RE = re.compile(
    r"""<script\s+id=["']__NEXT_DATA__["'][^>]*>(.*?)</script>""",
    flags=re.IGNORECASE | re.DOTALL,
)
_CLAUDE_BOLD_RE = re.compile(r"""<b[^>]*>(.*?)</b>""", flags=re.IGNORECASE | re.DOTALL)
_LISTING_SEGMENTS = {
    "category",
    "categories",
    "tag",
    "tags",
    "author",
    "authors",
    "topic",
    "topics",
}
_LISTING_TERMINALS = {
    "news",
    "blog",
    "research",
    "updates",
    "changelog",
    "release-notes",
    "artificial-intelligence-news",
    "short-news",
    "ai-research",
    "ai-practice",
    "automation-and-ai",
    "archive",
}
_NOISE_TERMINALS = {
    "register",
    "sign-in",
    "signin",
    "login",
    "logout",
    "forgot-password",
    "reset-password",
    "reset_password",
    "update-password",
    "update_password",
    "subscribe",
    "subscription",
    "premium-subscription",
    "welcome",
    "authors",
    "author",
}


def _normalize_html_url(raw: str) -> str:
    return html.unescape((raw or "").strip())


def _is_probable_video_url(url: str) -> bool:
    try:
        p = urlsplit(url)
    except Exception:
        return False
    host = (p.netloc or "").lower()
    path = (p.path or "").lower()
    return host.endswith("v.redd.it") or path.endswith(_VIDEO_EXTS)


def _upgrade_pbs_twitter_media_quality(url: str) -> str:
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


def _normalize_nitter_media_url(url: str) -> str:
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
    if host == "pbs.twimg.com":
        return _upgrade_pbs_twitter_media_quality(raw)
    if not (host == "nitter.net" or host.startswith("nitter.") or host.endswith(".nitter.net")):
        return raw
    path = (p.path or "").strip()
    if not path.startswith("/pic/"):
        return raw
    encoded = path[len("/pic/") :]
    decoded = unquote(encoded).strip()
    if not decoded:
        return raw
    if decoded.startswith(("http://", "https://")):
        return _upgrade_pbs_twitter_media_quality(decoded)
    decoded = decoded.lstrip("/")
    if not decoded:
        return raw
    if decoded.startswith(("media/", "card_img/", "amplify_video_thumb/", "ext_tw_video_thumb/", "profile_images/")):
        direct = urlunsplit(("https", "pbs.twimg.com", f"/{decoded}", p.query, ""))
        return _upgrade_pbs_twitter_media_quality(direct)
    return raw


def _is_probable_image_url(url: str) -> bool:
    url = _normalize_nitter_media_url(url)
    try:
        p = urlsplit(url)
    except Exception:
        return False
    host = (p.netloc or "").lower()
    path = (p.path or "").lower()
    if host.endswith(("i.redd.it", "preview.redd.it", "external-preview.redd.it")):
        return True
    if host == "pbs.twimg.com":
        if path.startswith(("/media/", "/card_img/", "/amplify_video_thumb/", "/ext_tw_video_thumb/", "/profile_images/")):
            return True
    return path.endswith(_IMAGE_EXTS)


def _is_x_video_thumbnail_url(url: str) -> bool:
    """URL — это превью X-видео (amplify_video_thumb / ext_tw_video_thumb)?"""
    norm = _normalize_nitter_media_url(url)
    try:
        p = urlsplit(norm)
    except Exception:
        return False
    host = (p.netloc or "").lower()
    if host.startswith("www."):
        host = host[4:]
    path = (p.path or "").lower()
    if host == "pbs.twimg.com":
        return path.startswith(("/amplify_video_thumb/", "/ext_tw_video_thumb/"))
    return False


def _is_x_post_link(url: str) -> bool:
    """URL — это ссылка на пост X/Twitter (/user/status/…)?"""
    try:
        p = urlsplit((url or "").strip())
        host = (p.netloc or "").lower()
        if host.startswith("www."):
            host = host[4:]
        if host not in ("x.com", "twitter.com", "mobile.twitter.com"):
            if not (host == "nitter.net" or host.startswith("nitter.") or host.endswith(".nitter.net")):
                return False
        parts = [x for x in (p.path or "").split("/") if x]
        return len(parts) >= 3 and parts[1].lower() == "status"
    except Exception:
        return False


def _normalize_video_url(url: str) -> str:
    """Нормализация video URL для Telegram: Reddit short video -> прямой mp4."""
    try:
        p = urlsplit(url)
        host = (p.netloc or "").lower()
        path = (p.path or "").rstrip("/")
        if path.lower().endswith(".gifv"):
            path = f"{path[:-5]}.mp4"
            return urlunsplit((p.scheme or "https", host, path, "", ""))
        if host.endswith("v.redd.it"):
            leaf = (path.rsplit("/", 1)[-1] if path else "").lower()
            if not leaf or "." not in leaf or leaf in ("dashplaylist.mpd", "hlsplaylist.m3u8"):
                from reddit_video import preferred_reddit_video_url

                preferred = preferred_reddit_video_url(url)
                if preferred:
                    return preferred
                base_path = path if (not leaf or "." not in leaf) else path.rsplit("/", 1)[0]
                fallback = f"{base_path}/CMAF_720.mp4"
                return urlunsplit((p.scheme or "https", host, fallback, "", ""))
            return urlunsplit((p.scheme or "https", host, path, p.query, ""))
    except Exception:
        return url
    return url


def _html_media_candidates(entry) -> List[str]:
    """Собрать URL медиа из HTML summary/content (важно для Reddit video posts)."""
    blocks = []
    for key in ("summary", "description"):
        val = getattr(entry, key, None)
        if val:
            blocks.append(str(val))
    for c in getattr(entry, "content", []) or []:
        if isinstance(c, dict):
            val = c.get("value")
            if val:
                blocks.append(str(val))
    out = []
    seen = set()
    for b in blocks:
        for raw in _HTML_MEDIA_ATTR_RE.findall(b):
            u = _normalize_html_url(raw)
            if not u or u in seen:
                continue
            seen.add(u)
            out.append(u)
    return out


def _allow_html_media_fallback(entry) -> bool:
    """Некоторые сайты добавляют рекламные баннеры в RSS content; для них HTML-media fallback отключаем."""
    link = (getattr(entry, "link", None) or "").strip()
    if not link:
        return True
    try:
        host = (urlsplit(link).netloc or "").lower()
    except Exception:
        return True
    if host.startswith("www."):
        host = host[4:]
    return host not in _HTML_MEDIA_FALLBACK_BLOCKED_HOSTS


def _is_likely_listing_link(link: str, feed_url: str = "") -> bool:
    """Грубый фильтр листингов/категорий из sitemap, чтобы не публиковать index/category страницы."""
    if not (link or "").strip():
        return True
    try:
        parsed = urlparse((link or "").strip())
    except Exception:
        return False
    host = (parsed.netloc or "").strip().lower()
    if host.startswith("www."):
        host = host[4:]
    path = (parsed.path or "/").strip().lower()
    path = "/" + path.strip("/") if path.strip("/") else "/"
    segments = [s for s in path.strip("/").split("/") if s]
    if not segments:
        return True
    if any(seg in _LISTING_SEGMENTS for seg in segments):
        return True
    terminal = segments[-1]
    if terminal in _LISTING_TERMINALS:
        return True
    if terminal in _NOISE_TERMINALS:
        return True
    if any(seg == "forms" for seg in segments):
        return True
    # Доменные эвристики по реально шумным источникам.
    if host == "the-decoder.com" and segments[0] == "artificial-intelligence-news":
        return True
    if host == "the-decoder.com" and terminal in {"about", "the-decoder", "ki"}:
        return True
    if host in {"therundown.ai", "www.therundown.ai"} and segments[0] != "p":
        return True
    if host == "techcrunch.com" and segments[0] == "category":
        return True
    if host == "axios.com" and path == "/technology/automation-and-ai":
        return True
    if host == "api-docs.deepseek.com" and path == "/updates":
        return True
    if host == "windsurf.com" and path == "/changelog":
        return True
    if host == "docs.x.ai" and path.endswith("/release-notes"):
        return True
    # Минимальный anti-root guard для blog/news-like лент.
    if len(segments) <= 1 and host in {
        "stability.ai",
        "updates.midjourney.com",
        "mistral.ai",
        "huggingface.co",
        "techcrunch.com",
    }:
        return True
    return False


def _normalize_link_for_dedupe(link: str) -> str:
    """Один контент — один ключ: схема + хост + путь без query/fragment."""
    if not (link or "").strip():
        return (link or "").strip()
    try:
        p = urlparse(link.strip())
        host = (p.netloc or "").lower()
        if host.startswith("www."):
            host = host[4:]
        path = (p.path or "/").rstrip("/") or "/"
        m = re.match(r"^/([A-Za-z0-9_]+)/status/(\d+)$", path, flags=re.I)
        if m and (host == "nitter.net" or host.startswith("nitter.") or host.endswith(".nitter.net")):
            user = (m.group(1) or "").strip()
            sid = (m.group(2) or "").strip()
            if user and sid:
                return f"https://x.com/{user}/status/{sid}"
        if m and host in {"twitter.com", "mobile.twitter.com"}:
            user = (m.group(1) or "").strip()
            sid = (m.group(2) or "").strip()
            if user and sid:
                return f"https://x.com/{user}/status/{sid}"
        return urlunparse((p.scheme or "https", p.netloc, path, "", "", ""))
    except Exception:
        return link.strip()


def _media_from_entry(entry):
    """Из элемента фида: (список URL картинок, URL первого видео или None)."""
    images = []
    video_url = None
    seen = set()
    for enc in getattr(entry, "enclosures", []) or []:
        if not isinstance(enc, dict):
            continue
        t = (enc.get("type") or "").lower()
        u = _normalize_nitter_media_url((enc.get("href") or enc.get("url") or "").strip())
        if not u:
            continue
        if t.startswith("image/"):
            if u not in seen:
                seen.add(u)
                images.append(u)
        elif t.startswith("video/") and not video_url:
            video_url = u
    for m in getattr(entry, "media_content", []) or []:
        if not isinstance(m, dict):
            continue
        u = _normalize_nitter_media_url((m.get("url") or "").strip())
        if not u or u in seen:
            continue
        # media_content может быть без type — считаем картинкой, если не видео
        mt = (m.get("medium") or m.get("type") or "").lower()
        if "video" in mt or (m.get("type") or "").lower().startswith("video/"):
            if not video_url:
                video_url = u
        else:
            seen.add(u)
            images.append(u)
    for m in getattr(entry, "media_thumbnail", []) or []:
        if isinstance(m, dict):
            u = _normalize_nitter_media_url((m.get("url") or "").strip())
            if u and u not in seen:
                seen.add(u)
                images.append(u)
    # Reddit RSS часто содержит видео только в summary/content href (v.redd.it), без enclosures.
    if _allow_html_media_fallback(entry):
        for u in _html_media_candidates(entry):
            u = _normalize_nitter_media_url(u)
            if _is_probable_video_url(u):
                if not video_url:
                    video_url = _normalize_video_url(u)
                continue
            if _is_probable_image_url(u) and u not in seen:
                seen.add(u)
                images.append(u)
    # X video detection: if any image is an X video thumbnail and entry link is an X post → video_url = link
    if not video_url:
        entry_link = (getattr(entry, "link", None) or "").strip()
        if entry_link and _is_x_post_link(entry_link):
            for img_url in images:
                if _is_x_video_thumbnail_url(img_url):
                    video_url = entry_link
                    break
    return images, video_url


@dataclass
class RssItem:
    title: str
    link: str
    pub_date: str
    description: str
    dedupe_key: str
    callback_key: str
    pub_date_source: Optional[str] = None  # publication_date | lastmod | feed_published | api_date
    feed_url: Optional[str] = None
    media_url: Optional[str] = None  # первое фото (обратная совместимость)
    media_urls: List[str] = field(default_factory=list)  # все фото
    video_url: Optional[str] = None
    reddit_score: Optional[int] = None
    reddit_comments: Optional[int] = None
    reddit_metrics_source: Optional[str] = None  # json | comments_rss | unavailable


def _strip_html(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", s or "")).strip()


def _dedupe_key(link: str, title: str, pub_date: str) -> str:
    if (link or "").strip():
        return _normalize_link_for_dedupe(link)
    h = hashlib.sha1(f"{title}|{pub_date}".encode("utf-8")).hexdigest()
    return f"h_{h}"


def _short_callback_key(dedupe_key: str) -> str:
    if len(dedupe_key) <= 48:
        return dedupe_key
    h = hashlib.sha1(dedupe_key.encode("utf-8")).hexdigest()[:12]
    return f"s_{h}"


def _html_tag_attr(tag: str, attr: str) -> str:
    m = re.search(
        rf"""\b{re.escape(attr)}\s*=\s*(['"])(.*?)\1""",
        tag or "",
        flags=re.IGNORECASE | re.DOTALL,
    )
    return (m.group(2) if m else "").strip()


def _collect_json_pubdate_candidates(node, out: list[str]) -> None:
    if isinstance(node, dict):
        for key, value in node.items():
            k = str(key or "").strip().lower()
            if isinstance(value, str) and k in _PARSER_JSON_DATE_KEYS:
                out.append(value)
            elif isinstance(value, (dict, list)):
                _collect_json_pubdate_candidates(value, out)
    elif isinstance(node, list):
        for row in node:
            _collect_json_pubdate_candidates(row, out)


def _parse_pub_date_candidate_to_ts(raw_value: str) -> float:
    text = html.unescape(str(raw_value or "")).strip().strip("\"'")
    if not text:
        return 0.0
    text = text.replace("\\/", "/").replace('\\"', '"').strip("\\")
    text = re.sub(r"\s+", " ", text)
    if len(text) > 120:
        return 0.0
    ts = _parse_pub_date_to_ts(text)
    if ts > 0:
        return ts
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%B %d, %Y", "%b %d, %Y", "%d %B %Y"):
        try:
            dt = datetime.strptime(text, fmt).replace(tzinfo=timezone.utc)
            return dt.timestamp()
        except Exception:
            continue
    return 0.0


def _extract_pub_date_from_page_html(page_html: str) -> tuple[str, str]:
    html_text = page_html or ""
    if not html_text:
        return "", "empty_html"

    candidates: list[tuple[int, str, str]] = []
    json_candidates: list[str] = []

    for m in _PARSER_JSON_LD_RE.finditer(html_text):
        payload = html.unescape((m.group(1) or "").strip())
        if not payload:
            continue
        payload = re.sub(r"^\s*//<!\[CDATA\[", "", payload)
        payload = re.sub(r"//\]\]>\s*$", "", payload)
        try:
            data = json.loads(payload)
        except Exception:
            continue
        _collect_json_pubdate_candidates(data, json_candidates)
    for v in json_candidates:
        candidates.append((0, v, "jsonld"))

    for m in _PARSER_JS_PUBLISHED_RE.finditer(html_text):
        val = (m.group(1) or "").strip()
        if val:
            candidates.append((1, val, "js"))

    for m in _PARSER_META_TAG_RE.finditer(html_text):
        tag = m.group(0) or ""
        key = (
            _html_tag_attr(tag, "property")
            or _html_tag_attr(tag, "name")
            or _html_tag_attr(tag, "itemprop")
        ).strip().lower()
        content = (_html_tag_attr(tag, "content") or "").strip()
        if not key or not content:
            continue
        key_norm = key
        if key_norm in {"datepublished", "datecreated"}:
            key_norm = f"itemprop:{key_norm}"
        if key_norm in _PARSER_DATE_META_KEYS:
            candidates.append((0, content, f"meta:{key_norm}"))

    for m in _PARSER_TIME_TAG_RE.finditer(html_text):
        tag = m.group(0) or ""
        val = (_html_tag_attr(tag, "datetime") or _html_tag_attr(tag, "content")).strip()
        if val:
            candidates.append((2, val, "time:datetime"))

    if not candidates:
        return "", "not_found"

    best_ts = 0.0
    best_pr = 999
    best_source = "not_found"
    for pr, raw, source in candidates:
        ts = _parse_pub_date_candidate_to_ts(raw)
        if ts <= 0:
            continue
        if (pr < best_pr) or (pr == best_pr and (best_ts <= 0 or ts < best_ts)):
            best_pr = pr
            best_ts = ts
            best_source = source
    if best_ts <= 0:
        return "", "not_found"

    dt = datetime.fromtimestamp(best_ts, tz=timezone.utc)
    return dt.isoformat(), best_source


def _resolve_pub_date_from_page(link: str) -> tuple[str, str]:
    from page_fetcher import get_page_response_sync as get_page_response

    url = (link or "").strip()
    if not url:
        return "", "missing_link"
    cache_key = _normalize_link_for_dedupe(url)
    now_ts = time.time()
    cached = _PARSER_DATE_CACHE.get(cache_key)
    if cached and cached[1] > now_ts:
        return cached[0], cached[2]

    pub_date = ""
    source = "not_found"
    try:
        resp = get_page_response(url, timeout=_PARSER_DATE_ENRICH_TIMEOUT)
        if resp is None:
            source = "unavailable"
        elif int(getattr(resp, "status_code", 0) or 0) >= 400:
            source = f"http_{int(getattr(resp, 'status_code', 0) or 0)}"
        else:
            pub_date, source = _extract_pub_date_from_page_html(resp.text or "")
    except Exception as e:
        source = f"error:{e.__class__.__name__}"

    _PARSER_DATE_CACHE[cache_key] = (pub_date, now_ts + _PARSER_DATE_CACHE_TTL_SECONDS, source)
    return pub_date, source


FEED_USER_AGENT = PUBLIC_USER_AGENT
QWEN_NEWS_API_URL = "https://qwen.ai/api/page_config?code=news.news-list"
QWEN_NEWS_WEB_BASE = "https://qwen.ai/news"
QWEN_NEWS_REFERER = "https://qwen.ai/blog"


def _parse_feed_entries(feed, url: str) -> List[RssItem]:
    """Общая разборка feed.entries в список RssItem."""
    out = []
    for e in feed.entries:
        title = _strip_html(getattr(e, "title", "") or "")
        link = (getattr(e, "link", "") or getattr(e, "guid", "") or "").strip()
        pub = getattr(e, "published", "") or getattr(e, "updated", "") or ""
        try:
            from email.utils import parsedate_to_datetime
            pub_dt = parsedate_to_datetime(pub)
            pub_date = pub_dt.isoformat()
        except Exception:
            pub_date = str(pub)
        content_val = ""
        if getattr(e, "content", None) and len(e.content) > 0:
            content_val = e.content[0].get("value", "") if isinstance(e.content[0], dict) else ""
        desc = _strip_html(
            content_val or getattr(e, "description", "") or getattr(e, "summary", "") or ""
        )
        dedupe_key = _dedupe_key(link, title, pub_date)
        callback_key = "c_" + _short_callback_key(dedupe_key)
        media_urls, video_url = _media_from_entry(e)
        media_url = media_urls[0] if media_urls else None
        out.append(
            RssItem(
                title=title or "(без заголовка)",
                link=link,
                pub_date=pub_date,
                pub_date_source="feed_published",
                description=desc[:500],
                dedupe_key=dedupe_key,
                callback_key=callback_key,
                feed_url=url,
                media_url=media_url,
                media_urls=media_urls,
                video_url=video_url,
            )
        )
    return out


def parse_feed_to_items(feed, url: str) -> List[RssItem]:
    """По объекту feedparser (после parse) и URL фида вернуть список RssItem. Для использования с requests и т.п."""
    return _parse_feed_entries(feed, url)


def fetch_feed_with_headers(url: str, headers: dict, timeout: int = 15) -> List[RssItem]:
    """Загрузить фид по URL с произвольными HTTP-заголовками (для Reddit и т.п.)."""
    try:
        req = Request(url, headers=headers)
        resp = urlopen(req, timeout=timeout)
        data = resp.read()
    except Exception as e:
        logger.warning("fetch_feed_with_headers: ошибка загрузки %s: %s", (url or "")[:140], e)
        return []
    feed = feedparser.parse(data)
    if getattr(feed, "bozo", False):
        logger.warning("fetch_feed_with_headers: feedparser bozo для %s: %s", (url or "")[:140], getattr(feed, "bozo_exception", "unknown"))
    return _parse_feed_entries(feed, url)


def fetch_feed(url: str) -> List[RssItem]:
    for attempt in range(1, _FEED_RETRY_ATTEMPTS + 1):
        try:
            req = Request(url, headers={"User-Agent": FEED_USER_AGENT})
            resp = urlopen(req, timeout=15)
            data = resp.read()
            feed = feedparser.parse(data)
            if getattr(feed, "bozo", False):
                logger.warning("fetch_feed: feedparser bozo для %s: %s", (url or "")[:140], getattr(feed, "bozo_exception", "unknown"))
            return _parse_feed_entries(feed, url)
        except Exception as e:
            if attempt < _FEED_RETRY_ATTEMPTS:
                sleep_s = _FEED_RETRY_BACKOFF * (2 ** (attempt - 1))
                logger.info("fetch_feed: retry %d/%d for %s after %.1fs: %s", attempt, _FEED_RETRY_ATTEMPTS, (url or "")[:100], sleep_s, e)
                time.sleep(sleep_s)
            else:
                logger.warning("fetch_feed: ошибка загрузки %s (attempts=%d): %s", (url or "")[:140], _FEED_RETRY_ATTEMPTS, e)
    return []


_MAX_OG_IMAGE_FETCH = 6  # og:image на sitemap-источник: только верхние свежие посты
_MAX_OG_IMAGE_FETCH_ADAPTER = 4  # og:image для adapter-источников (RSS/API) при отсутствии медиа


def _sort_items_by_pub_date_desc(items: List["RssItem"]) -> List["RssItem"]:
    return sorted(
        items or [],
        key=lambda x: (
            _parse_pub_date_to_ts(getattr(x, "pub_date", None)),
            str(getattr(x, "pub_date", "") or ""),
        ),
        reverse=True,
    )


def _item_has_media(item: "RssItem") -> bool:
    if not item:
        return False
    if (getattr(item, "video_url", None) or "").strip():
        return True
    if (getattr(item, "media_url", None) or "").strip():
        return True
    return bool(getattr(item, "media_urls", None) or [])


def _enrich_items_with_og_image(
    items: List["RssItem"],
    *,
    max_fetches: int,
    timeout: int = 3,
) -> int:
    """Заполнить media_url/media_urls через og:image для самых приоритетных items без медиа."""
    from llm import fetch_og_image

    if max_fetches <= 0:
        return 0
    fetches = 0
    for item in items or []:
        if fetches >= max_fetches:
            break
        if _item_has_media(item):
            continue
        link = (getattr(item, "link", None) or "").strip()
        if not link:
            continue
        media_url = (fetch_og_image(link, timeout=timeout) or "").strip()
        fetches += 1
        if not media_url:
            continue
        item.media_url = media_url
        item.media_urls = [media_url]
    return fetches


def _raw_sitemap_to_rss_items(raw: List[dict], feed_url: str, *, fetch_og: bool = True) -> List[RssItem]:
    out = []
    for it in raw:
        link = (it.get("link") or "").strip()
        if _is_likely_listing_link(link, feed_url):
            continue
        title = (it.get("title") or "").strip() or "(без заголовка)"
        pub_date = (it.get("pub_date") or "").strip()
        pub_date_source = it.get("pub_date_source")
        if not pub_date and link:
            url_date = _extract_date_from_url(link)
            if url_date:
                pub_date = url_date
                pub_date_source = "url_path"
        dedupe_key = _dedupe_key(link, title, pub_date)
        callback_key = "c_" + _short_callback_key(dedupe_key)
        out.append(
            RssItem(
                title=title,
                link=link,
                pub_date=pub_date,
                pub_date_source=(pub_date_source or it.get("pub_date_source") or None),
                description=title,
                dedupe_key=dedupe_key,
                callback_key=callback_key,
                feed_url=feed_url,
                media_url=None,
                media_urls=[],
            )
        )
    out = _sort_items_by_pub_date_desc(out)
    if fetch_og:
        _enrich_items_with_og_image(out, max_fetches=_MAX_OG_IMAGE_FETCH, timeout=3)
    return out


def fetch_feed_blog_google(
    path_filter: Optional[str] = None,
    *,
    fetch_og: bool = True,
    max_age_days: Optional[int] = None,
) -> List[RssItem]:
    try:
        from blog_google_parser import DEFAULT_PATH_FILTER, fetch_news_sitemap, SITEMAP_URL
        raw = fetch_news_sitemap(SITEMAP_URL, path_filter or DEFAULT_PATH_FILTER, max_age_days=max_age_days)
    except Exception as e:
        logger.warning("fetch_feed_blog_google: ошибка (path_filter=%s): %s", path_filter, e)
        return []
    return _raw_sitemap_to_rss_items(raw, "https://blog.google/innovation-and-ai/", fetch_og=fetch_og)


def fetch_feed_from_sitemap(
    sitemap_url: str,
    path_filter: Optional[str] = None,
    *,
    fetch_og: bool = True,
    max_age_days: Optional[int] = None,
) -> List[RssItem]:
    try:
        from blog_google_parser import fetch_news_sitemap
        raw = fetch_news_sitemap(sitemap_url, path_filter, max_age_days=max_age_days)
    except Exception as e:
        logger.warning(
            "fetch_feed_from_sitemap: ошибка для %s (path_filter=%s): %s",
            (sitemap_url or "")[:140],
            path_filter,
            e,
        )
        return []
    return _raw_sitemap_to_rss_items(raw, sitemap_url, fetch_og=fetch_og)


def _qwen_token_link(raw_token_link) -> str:
    if isinstance(raw_token_link, str):
        return raw_token_link.strip()
    if isinstance(raw_token_link, list):
        for row in raw_token_link:
            if isinstance(row, str) and row.strip():
                return row.strip()
    return ""


def _qwen_public_link(entry: dict, article_id: str = "") -> str:
    article_id = (article_id or str(entry.get("id") or "")).strip()
    if article_id:
        return f"{QWEN_NEWS_REFERER}?id={article_id}"
    token_link = _qwen_token_link(entry.get("tokenLinks"))
    if token_link:
        m = re.search(r"/news/([^/?#]+)/index\.json", token_link, flags=re.I)
        if m:
            slug = (m.group(1) or "").strip().strip("/")
            if slug:
                return f"{QWEN_NEWS_WEB_BASE}/{slug}"
        return token_link
    return QWEN_NEWS_WEB_BASE


def fetch_feed_qwen_news(*, max_age_days: Optional[int] = None) -> List[RssItem]:
    """Qwen news from qwen.ai JSON API."""
    try:
        req = Request(
            QWEN_NEWS_API_URL,
            headers={
                "User-Agent": FEED_USER_AGENT,
                "Accept": "application/json, text/plain, */*",
                "Referer": QWEN_NEWS_REFERER,
            },
        )
        resp = urlopen(req, timeout=20)
        payload = json.loads(resp.read().decode("utf-8", errors="replace"))
    except Exception as e:
        logger.warning("fetch_feed_qwen_news: ошибка загрузки %s: %s", QWEN_NEWS_API_URL, e)
        return []
    if not isinstance(payload, list):
        logger.warning("fetch_feed_qwen_news: неожиданный формат payload type=%s", type(payload).__name__)
        return []

    out = []
    for row in payload:
        if not isinstance(row, dict):
            continue
        article_id = str(row.get("id") or "").strip()
        title = _strip_html((row.get("title") or "").strip())
        if not title:
            continue
        link = _qwen_public_link(row, article_id=article_id)
        pub_date = str(row.get("date") or "").strip()
        description_raw = row.get("description") or row.get("introduction") or ""
        description = _strip_html(description_raw if isinstance(description_raw, str) else str(description_raw))
        media_url = (row.get("cover") or row.get("cover_small") or "").strip() or None
        media_urls = [media_url] if media_url else []
        dedupe_key = f"qwen:{article_id.lower()}" if article_id else _dedupe_key(link, title, pub_date)
        callback_key = "c_" + _short_callback_key(dedupe_key)
        out.append(
            RssItem(
                title=title,
                link=link,
                pub_date=pub_date,
                pub_date_source="api_date",
                description=description[:500] or title,
                dedupe_key=dedupe_key,
                callback_key=callback_key,
                feed_url=QWEN_NEWS_API_URL,
                media_url=media_url,
                media_urls=media_urls,
            )
        )
    if max_age_days and int(max_age_days) > 0:
        cutoff_ts = time.time() - (int(max_age_days) * 86400)
        out = [i for i in out if _parse_pub_date_to_ts(i.pub_date) >= cutoff_ts]
    out.sort(key=lambda x: (x.pub_date or ""), reverse=True)
    return out


def _slugify_fragment(text: str) -> str:
    clean = re.sub(r"[^a-z0-9]+", "-", (text or "").strip().lower())
    clean = clean.strip("-")
    return clean[:72] if clean else "release-note"


def _parse_claude_release_date(value: str) -> str:
    raw = _strip_html(value or "")
    if not raw:
        return ""
    for fmt in ("%B %d, %Y", "%b %d, %Y"):
        try:
            dt = datetime.strptime(raw, fmt).replace(tzinfo=timezone.utc)
            return dt.isoformat()
        except Exception:
            continue
    return ""


def _block_text(block: dict) -> str:
    if not isinstance(block, dict):
        return ""
    text = block.get("text")
    if isinstance(text, str):
        return text
    if isinstance(text, list):
        parts = [str(x) for x in text if isinstance(x, (str, int, float))]
        return " ".join(parts)
    return ""


def _extract_claude_title(block_html: str) -> str:
    if not block_html:
        return ""
    m = _CLAUDE_BOLD_RE.search(block_html)
    if m:
        title = _strip_html(m.group(1) or "")
        if title:
            return title
    return _strip_html(block_html)


def fetch_feed_claude_release_notes(*, max_age_days: Optional[int] = None) -> List[RssItem]:
    """Release notes из support.claude.com (без sitemap), парсинг __NEXT_DATA__."""
    from page_fetcher import get_page_response_sync as get_page_response

    try:
        resp = get_page_response(_CLAUDE_RELEASE_NOTES_URL, timeout=20)
    except Exception as e:
        logger.warning("fetch_feed_claude_release_notes: ошибка загрузки %s: %s", _CLAUDE_RELEASE_NOTES_URL, e)
        return []
    if resp is None:
        logger.warning("fetch_feed_claude_release_notes: %s недоступен", _CLAUDE_RELEASE_NOTES_URL)
        return []
    html_text = getattr(resp, "text", "") or ""
    if not html_text:
        logger.warning("fetch_feed_claude_release_notes: пустой HTML")
        return []
    m = _CLAUDE_NEXT_DATA_RE.search(html_text)
    if not m:
        logger.warning("fetch_feed_claude_release_notes: __NEXT_DATA__ не найден")
        return []
    try:
        payload = json.loads(html.unescape((m.group(1) or "").strip()))
    except Exception as e:
        logger.warning("fetch_feed_claude_release_notes: __NEXT_DATA__ JSON decode failed: %s", e)
        return []
    blocks = (
        payload.get("props", {})
        .get("pageProps", {})
        .get("articleContent", {})
        .get("blocks", [])
    )
    if not isinstance(blocks, list):
        logger.warning("fetch_feed_claude_release_notes: invalid blocks payload type=%s", type(blocks).__name__)
        return []

    out: List[RssItem] = []
    seen_keys = set()
    current_pub_date = ""
    current_title = ""
    current_desc: List[str] = []

    def flush_event() -> None:
        nonlocal current_title, current_desc, current_pub_date
        title = _strip_html(current_title)
        if not title or not current_pub_date:
            current_title = ""
            current_desc = []
            return
        desc = _strip_html(" ".join(current_desc)).strip()
        if not desc:
            desc = title
        date_short = current_pub_date[:10]
        slug = _slugify_fragment(f"{date_short}-{title}")
        link = f"{_CLAUDE_RELEASE_NOTES_URL}#{slug}"
        dedupe_key = f"claude_release_notes:{date_short}:{hashlib.sha1(title.encode('utf-8')).hexdigest()[:12]}"
        if dedupe_key in seen_keys:
            current_title = ""
            current_desc = []
            return
        seen_keys.add(dedupe_key)
        callback_key = "c_" + _short_callback_key(dedupe_key)
        out.append(
            RssItem(
                title=title,
                link=link,
                pub_date=current_pub_date,
                pub_date_source="source_page:claude_release_notes",
                description=desc[:500],
                dedupe_key=dedupe_key,
                callback_key=callback_key,
                feed_url=_CLAUDE_RELEASE_NOTES_FEED_URL,
                media_url=None,
                media_urls=[],
            )
        )
        current_title = ""
        current_desc = []

    for block in blocks:
        block_type = (block.get("type") or "").strip().lower() if isinstance(block, dict) else ""
        block_html = _block_text(block)
        block_text = _strip_html(block_html)
        if block_type == "subheading3":
            flush_event()
            current_pub_date = _parse_claude_release_date(block_text)
            continue
        if not current_pub_date or not block_text:
            continue
        title_candidate = _extract_claude_title(block_html) if block_type == "paragraph" else ""
        if title_candidate and _CLAUDE_BOLD_RE.search(block_html):
            flush_event()
            current_title = title_candidate
            continue
        if not current_title:
            current_title = title_candidate or block_text
            continue
        current_desc.append(block_text)

    flush_event()
    if max_age_days and int(max_age_days) > 0:
        cutoff_ts = time.time() - (int(max_age_days) * 86400)
        out = [i for i in out if _parse_pub_date_to_ts(i.pub_date) >= cutoff_ts]
    out.sort(key=lambda x: (x.pub_date or ""), reverse=True)
    return out


def fetch_feed_openai_news(*, max_age_days: Optional[int] = None) -> List[RssItem]:
    """Official OpenAI news RSS (cleaner than sitemap for changelog/news routing)."""
    return _fetch_feed_with_marker_and_age(
        _OPENAI_NEWS_RSS_URL,
        _OPENAI_NEWS_FEED_URL,
        max_age_days=max_age_days,
    )


def fetch_feed_openai_codex_changelog(*, max_age_days: Optional[int] = None) -> List[RssItem]:
    """OpenAI Codex changelog RSS."""
    out = _fetch_feed_with_marker_and_age(
        _OPENAI_CODEX_CHANGELOG_RSS_URL,
        _OPENAI_CODEX_CHANGELOG_FEED_URL,
        max_age_days=max_age_days,
    )
    for item in out:
        link = (item.link or "").strip()
        if not link:
            continue
        # Codex changelog items share one page with anchor fragments; keep fragment in dedupe key.
        item.dedupe_key = link.lower()
        item.callback_key = "c_" + _short_callback_key(item.dedupe_key)
    return out


def fetch_feed_time_ai(*, max_age_days: Optional[int] = None) -> List[RssItem]:
    """TIME AI tag feed (via rss.app adapter)."""
    return _fetch_feed_with_marker_and_age(
        _TIME_AI_RSS_URL,
        _TIME_AI_FEED_URL,
        max_age_days=max_age_days,
    )


def fetch_feed_wsj_ai(*, max_age_days: Optional[int] = None) -> List[RssItem]:
    """WSJ AI section feed (via rss.app adapter)."""
    return _fetch_feed_with_marker_and_age(
        _WSJ_AI_RSS_URL,
        _WSJ_AI_FEED_URL,
        max_age_days=max_age_days,
    )


def _fetch_feed_with_marker_and_age(
    rss_url: str,
    feed_marker: str,
    *,
    max_age_days: Optional[int] = None,
) -> List[RssItem]:
    items = fetch_feed(rss_url) or []
    out: List[RssItem] = []
    for item in items:
        item.feed_url = feed_marker
        out.append(item)
    if max_age_days and int(max_age_days) > 0:
        cutoff_ts = time.time() - (int(max_age_days) * 86400)
        out = [i for i in out if _parse_pub_date_to_ts(i.pub_date) >= cutoff_ts]
    out.sort(key=lambda x: (x.pub_date or ""), reverse=True)
    return out


def _normalized_feed_host(url: str) -> str:
    try:
        host = (urlsplit((url or "").strip()).netloc or "").lower()
    except Exception:
        return ""
    if host.startswith("www."):
        host = host[4:]
    return host


def _host_matches_any(host: str, allowed_hosts: set[str]) -> bool:
    host_lc = (host or "").strip().lower()
    if not host_lc:
        return False
    return any(host_lc == base or host_lc.endswith("." + base) for base in allowed_hosts)


def _microsoft_source_item_is_ai(item: "RssItem") -> bool:
    link = (getattr(item, "link", None) or "").strip()
    host = _normalized_feed_host(link)
    if not host:
        return False
    if host == "linkedin.com" or host.endswith(".linkedin.com"):
        return False
    if not _host_matches_any(host, _MICROSOFT_SOURCE_ALLOWED_HOSTS):
        return False
    text = " ".join(
        [
            (getattr(item, "title", None) or "").strip(),
            (getattr(item, "description", None) or "").strip(),
            link,
        ]
    ).lower()
    tokens = set(re.findall(r"[a-z0-9]{2,}", text))
    return bool(tokens & _MICROSOFT_SOURCE_AI_TOKENS)


def fetch_feed_techcrunch_ai(*, max_age_days: Optional[int] = None) -> List[RssItem]:
    """TechCrunch AI category RSS (точечный источник вместо шумного sitemap)."""
    return _fetch_feed_with_marker_and_age(
        _TECHCRUNCH_AI_RSS_URL,
        _TECHCRUNCH_AI_FEED_URL,
        max_age_days=max_age_days,
    )


def fetch_feed_cnbc_ai(*, max_age_days: Optional[int] = None) -> List[RssItem]:
    """CNBC AI feed (через rss.app адаптер)."""
    return _fetch_feed_with_marker_and_age(
        _CNBC_AI_RSS_URL,
        _CNBC_AI_FEED_URL,
        max_age_days=max_age_days,
    )


def fetch_feed_ai_news(*, max_age_days: Optional[int] = None) -> List[RssItem]:
    """AI News RSS (категорийный редакционный фид)."""
    return _fetch_feed_with_marker_and_age(
        _AI_NEWS_RSS_URL,
        _AI_NEWS_FEED_URL,
        max_age_days=max_age_days,
    )


def fetch_feed_the_decoder(*, max_age_days: Optional[int] = None) -> List[RssItem]:
    """The Decoder RSS (точечный фид, меньше шума чем sitemap root)."""
    return _fetch_feed_with_marker_and_age(
        _THE_DECODER_RSS_URL,
        _THE_DECODER_FEED_URL,
        max_age_days=max_age_days,
    )


def fetch_feed_hf_blog(*, max_age_days: Optional[int] = None) -> List[RssItem]:
    """Hugging Face blog RSS."""
    return _fetch_feed_with_marker_and_age(
        _HF_BLOG_RSS_URL,
        _HF_BLOG_FEED_URL,
        max_age_days=max_age_days,
    )


def fetch_feed_midjourney_updates(*, max_age_days: Optional[int] = None) -> List[RssItem]:
    """Midjourney updates RSS."""
    return _fetch_feed_with_marker_and_age(
        _MIDJOURNEY_UPDATES_RSS_URL,
        _MIDJOURNEY_UPDATES_FEED_URL,
        max_age_days=max_age_days,
    )


def fetch_feed_windsurf_blog(*, max_age_days: Optional[int] = None) -> List[RssItem]:
    """Windsurf blog RSS."""
    return _fetch_feed_with_marker_and_age(
        _WINDSURF_BLOG_RSS_URL,
        _WINDSURF_BLOG_FEED_URL,
        max_age_days=max_age_days,
    )


def fetch_feed_stability_news(*, max_age_days: Optional[int] = None) -> List[RssItem]:
    """Stability news RSS."""
    return _fetch_feed_with_marker_and_age(
        _STABILITY_NEWS_RSS_URL,
        _STABILITY_NEWS_FEED_URL,
        max_age_days=max_age_days,
    )


def fetch_feed_aws_ml_blog(*, max_age_days: Optional[int] = None) -> List[RssItem]:
    """AWS Machine Learning Blog RSS."""
    return _fetch_feed_with_marker_and_age(
        _AWS_ML_BLOG_RSS_URL,
        _AWS_ML_BLOG_FEED_URL,
        max_age_days=max_age_days,
    )


def fetch_feed_azure_ai_blog(*, max_age_days: Optional[int] = None) -> List[RssItem]:
    """Azure AI Blog RSS."""
    return _fetch_feed_with_marker_and_age(
        _AZURE_AI_BLOG_RSS_URL,
        _AZURE_AI_BLOG_FEED_URL,
        max_age_days=max_age_days,
    )


def fetch_feed_microsoft_source(*, max_age_days: Optional[int] = None) -> List[RssItem]:
    """Microsoft Source RSS with cheap AI/noise filtering."""
    items = _fetch_feed_with_marker_and_age(
        _MICROSOFT_SOURCE_RSS_URL,
        _MICROSOFT_SOURCE_FEED_URL,
        max_age_days=max_age_days,
    )
    return [item for item in items if _microsoft_source_item_is_ai(item)]


def fetch_feed_replit_blog(*, max_age_days: Optional[int] = None) -> List[RssItem]:
    """Replit Blog RSS."""
    return _fetch_feed_with_marker_and_age(
        _REPLIT_BLOG_RSS_URL,
        _REPLIT_BLOG_FEED_URL,
        max_age_days=max_age_days,
    )


def fetch_feed_github_blog(*, max_age_days: Optional[int] = None) -> List[RssItem]:
    """GitHub Blog RSS."""
    return _fetch_feed_with_marker_and_age(
        _GITHUB_BLOG_RSS_URL,
        _GITHUB_BLOG_FEED_URL,
        max_age_days=max_age_days,
    )


# ---------------------------------------------------------------------------
# Adapter registries — добавление нового источника = одна строка в dict
# ---------------------------------------------------------------------------

_RSS_FEED_REGISTRY: dict[str, tuple[str, str]] = {
    "openai_news": (_OPENAI_NEWS_RSS_URL, _OPENAI_NEWS_FEED_URL),
    "time_ai_feed": (_TIME_AI_RSS_URL, _TIME_AI_FEED_URL),
    "wsj_ai_feed": (_WSJ_AI_RSS_URL, _WSJ_AI_FEED_URL),
    "lesswrong_feed": (_LESSWRONG_RSS_URL, _LESSWRONG_FEED_URL),
    "cnbc_ai_feed": (_CNBC_AI_RSS_URL, _CNBC_AI_FEED_URL),
    "techcrunch_ai_feed": (_TECHCRUNCH_AI_RSS_URL, _TECHCRUNCH_AI_FEED_URL),
    "ai_news_feed": (_AI_NEWS_RSS_URL, _AI_NEWS_FEED_URL),
    "the_decoder_feed": (_THE_DECODER_RSS_URL, _THE_DECODER_FEED_URL),
    "hf_blog_feed": (_HF_BLOG_RSS_URL, _HF_BLOG_FEED_URL),
    "midjourney_updates_feed": (_MIDJOURNEY_UPDATES_RSS_URL, _MIDJOURNEY_UPDATES_FEED_URL),
    "windsurf_blog_feed": (_WINDSURF_BLOG_RSS_URL, _WINDSURF_BLOG_FEED_URL),
    "stability_news_feed": (_STABILITY_NEWS_RSS_URL, _STABILITY_NEWS_FEED_URL),
    "aws_ml_blog_feed": (_AWS_ML_BLOG_RSS_URL, _AWS_ML_BLOG_FEED_URL),
    "azure_ai_blog_feed": (_AZURE_AI_BLOG_RSS_URL, _AZURE_AI_BLOG_FEED_URL),
    "microsoft_source_feed": (_MICROSOFT_SOURCE_RSS_URL, _MICROSOFT_SOURCE_FEED_URL),
    "replit_blog_feed": (_REPLIT_BLOG_RSS_URL, _REPLIT_BLOG_FEED_URL),
    "github_blog_feed": (_GITHUB_BLOG_RSS_URL, _GITHUB_BLOG_FEED_URL),
}


def _parse_pub_date_to_ts(pub_date: Optional[str]) -> float:
    """Вернуть timestamp или 0 если дата не распарсилась."""
    if not (pub_date or "").strip():
        return 0.0
    raw = (pub_date or "").strip().replace("Z", "+00:00")
    try:
        from datetime import datetime
        from zoneinfo import ZoneInfo
        dt = datetime.fromisoformat(raw)
        if getattr(dt, "tzinfo", None) is None:
            dt = dt.replace(tzinfo=ZoneInfo("UTC"))
        return dt.timestamp()
    except Exception:
        pass
    try:
        from email.utils import parsedate_to_datetime
        dt = parsedate_to_datetime(raw)
        return dt.timestamp() if dt else 0.0
    except Exception:
        return 0.0


_PARSER_FETCHER_REGISTRY: dict[str, str] = {
    "blog_google": "fetch_feed_blog_google",
    "qwen_news": "fetch_feed_qwen_news",
    "claude_release_notes": "fetch_feed_claude_release_notes",
    "openai_news": "fetch_feed_openai_news",
    "openai_codex_changelog": "fetch_feed_openai_codex_changelog",
    "time_ai_feed": "fetch_feed_time_ai",
    "wsj_ai_feed": "fetch_feed_wsj_ai",
    "lesswrong_feed": "fetch_feed_lesswrong",
    "cnbc_ai_feed": "fetch_feed_cnbc_ai",
    "techcrunch_ai_feed": "fetch_feed_techcrunch_ai",
    "ai_news_feed": "fetch_feed_ai_news",
    "the_decoder_feed": "fetch_feed_the_decoder",
    "hf_blog_feed": "fetch_feed_hf_blog",
    "midjourney_updates_feed": "fetch_feed_midjourney_updates",
    "windsurf_blog_feed": "fetch_feed_windsurf_blog",
    "stability_news_feed": "fetch_feed_stability_news",
    "aws_ml_blog_feed": "fetch_feed_aws_ml_blog",
    "azure_ai_blog_feed": "fetch_feed_azure_ai_blog",
    "microsoft_source_feed": "fetch_feed_microsoft_source",
    "replit_blog_feed": "fetch_feed_replit_blog",
    "github_blog_feed": "fetch_feed_github_blog",
}


def fetch_feed_lesswrong(*, max_age_days: Optional[int] = None) -> List[RssItem]:
    """LessWrong RSS."""
    return _fetch_feed_with_marker_and_age(
        _LESSWRONG_RSS_URL,
        _LESSWRONG_FEED_URL,
        max_age_days=max_age_days,
    )


def _fetch_one_parser_source(
    src: dict,
    *,
    fetch_og: bool,
    max_age: int,
) -> tuple[str, List[RssItem]]:
    """Один источник parser. Возвращает (label, items)."""
    src_type = (src.get("type") or "").strip().lower()
    items: List[RssItem] = []

    if src_type in _PARSER_FETCHER_REGISTRY:
        label = src_type
        fetcher = globals().get(_PARSER_FETCHER_REGISTRY[src_type])
        if not callable(fetcher):
            logger.warning("parser source fetcher is missing for type=%s", src_type)
            return label, []
        if src_type == "blog_google":
            items = fetcher(fetch_og=fetch_og, max_age_days=max_age)
        else:
            items = fetcher(max_age_days=max_age)
    elif src_type == "sitemap":
        label = src.get("url") or "sitemap"
        url = src.get("url", "").strip()
        if url:
            items = fetch_feed_from_sitemap(url, src.get("path_filter"), fetch_og=fetch_og, max_age_days=max_age)
    else:
        label = src.get("url") or src_type or "unknown"

    if fetch_og and src_type not in {"sitemap", "blog_google"} and items:
        items = _sort_items_by_pub_date_desc(items)
        _enrich_items_with_og_image(items, max_fetches=_MAX_OG_IMAGE_FETCH_ADAPTER, timeout=3)
    return label, items


def get_all_parser_items(
    *,
    fetch_og: bool = True,
    sources_override: Optional[List[dict]] = None,
) -> List[RssItem]:
    """Все посты из Website parser (blog_google + adapters + sitemap из config). Параллельно по источникам.
    Берём только посты за PARSER_MAX_AGE_DAYS — фильтрация на этапе sitemap."""
    from config import get_parser_sources, PARSER_MAX_AGE_DAYS
    max_age = max(1, int(PARSER_MAX_AGE_DAYS)) if PARSER_MAX_AGE_DAYS else 90
    sources = list(sources_override or get_parser_sources() or [])
    dropped_no_date = 0
    dropped_by_source = {}
    audit_events = []
    date_enriched = 0
    date_enrich_failed = 0
    page_date_fetches = 0
    by_key = {}
    with ThreadPoolExecutor(max_workers=min(_PARSER_SOURCES_MAX_WORKERS, len(sources) or 1)) as pool:
        futures = {
            pool.submit(_fetch_one_parser_source, src, fetch_og=fetch_og, max_age=max_age): src
            for src in sources
        }
        for future in as_completed(futures):
            try:
                label, items_this = future.result()
                label_short = (label or "unknown")[:80]
                for item in items_this:
                    ts = _parse_pub_date_to_ts(item.pub_date)
                    if ts <= 0 and (item.link or "").strip() and page_date_fetches < _PARSER_DATE_ENRICH_MAX_FETCH:
                        resolved_pub_date, resolved_source = _resolve_pub_date_from_page(item.link)
                        page_date_fetches += 1
                        if resolved_pub_date:
                            item.pub_date = resolved_pub_date
                            item.pub_date_source = f"source_page:{resolved_source}"
                            ts = _parse_pub_date_to_ts(item.pub_date)
                            if ts > 0:
                                date_enriched += 1
                        else:
                            date_enrich_failed += 1
                    if ts <= 0:
                        dropped_no_date += 1
                        dropped_by_source[label_short] = dropped_by_source.get(label_short, 0) + 1
                        audit_events.append({
                            "event": "parser_dropped_no_date",
                            "source": label_short,
                            "title": getattr(item, "title", "") or "",
                            "link": getattr(item, "link", "") or "",
                            "reason": "no_date",
                            "feed_url": getattr(item, "feed_url", "") or "",
                            "pub_date": "",
                            "dedupe_key": getattr(item, "dedupe_key", "") or "",
                        })
                        continue
                    if item.dedupe_key not in by_key:
                        by_key[item.dedupe_key] = item
                if items_this:
                    logger.info("Website parser: %s — %s постов", label, len(items_this))
                else:
                    logger.warning("Website parser: %s — 0 постов", label)
            except Exception as e:
                src = futures[future]
                label = (src.get("url") or src.get("type") or "unknown")[:120]
                logger.warning("Website parser: источник %s — %s", label, e)
                try:
                    from storage import record_fetch_incident
                    record_fetch_incident("parser_source_error", label, str(e)[:200])
                except Exception:
                    pass
    if dropped_no_date:
        logger.info("Website parser: отброшено без даты=%s", dropped_no_date)
    if page_date_fetches:
        logger.info(
            "Website parser: date enrichment fetches=%s enriched=%s failed=%s",
            page_date_fetches,
            date_enriched,
            date_enrich_failed,
        )
    if audit_events:
        try:
            from storage import record_event_audit_batch
            record_event_audit_batch(audit_events)
        except Exception:
            pass
    if dropped_by_source:
        try:
            from storage import set_runtime_state_json
            set_runtime_state_json("parser_last_dropped_no_date", {
                "ts": time.time(),
                "total": dropped_no_date,
                "by_source": dropped_by_source,
            })
        except Exception:
            pass
    out = list(by_key.values())
    out.sort(key=lambda x: (x.pub_date or ""), reverse=True)
    return out
