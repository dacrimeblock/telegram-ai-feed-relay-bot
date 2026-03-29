# -*- coding: utf-8 -*-
"""Shared mutable state, locks, caches, constants and compiled patterns for bot modules."""
import asyncio
import re
import time
from typing import Optional

from config import (
    ADMIN_IDS,
    CUSTOM_EMOJI_ID,
    INGEST_SEMAPHORE_GITHUB,
    INGEST_SEMAPHORE_HF,
    INGEST_SEMAPHORE_RSSAPP,
    INGEST_SEMAPHORE_WEBSITES_PARSER,
    PUBLIC_BLOG_HANDLE,
    PUBLIC_BLOG_URL,
    PUBLIC_CHANGELOG_HANDLE,
    PUBLIC_CHANGELOG_URL,
    PUBLIC_CHANNEL_HANDLE_EN,
    PUBLIC_CHANNEL_HANDLE_RU,
    PUBLIC_FOOTER_LINE_BLOG,
    PUBLIC_FOOTER_LINE_EN,
    PUBLIC_FOOTER_LINE_RU,
)
from x_api import XPublisher

RSS_POLL_LOCK = asyncio.Lock()
MOD_POLL_LOCK = asyncio.Lock()
PARSER_REFRESH_LOCK = asyncio.Lock()

_AUTO_PUBLISH_CACHE: dict = {}

_INGESTION_SOURCE_KEYS = ("rssapp", "github", "hf", "websites_parser")
_INGESTION_CACHE: dict[str, dict] = {
    key: {
        "items": [],
        "stats": {},
        "updated_at": 0.0,
        "last_success": 0.0,
        "last_error": "",
        "last_duration_ms": 0,
    }
    for key in _INGESTION_SOURCE_KEYS
}
_INGEST_FAST_TRIGGER_TS = 0.0
_INGESTION_SEMAPHORES: dict[str, asyncio.Semaphore] = {
    "rssapp": asyncio.Semaphore(max(1, int(INGEST_SEMAPHORE_RSSAPP))),
    "github": asyncio.Semaphore(max(1, int(INGEST_SEMAPHORE_GITHUB))),
    "hf": asyncio.Semaphore(max(1, int(INGEST_SEMAPHORE_HF))),
    "websites_parser": asyncio.Semaphore(max(1, int(INGEST_SEMAPHORE_WEBSITES_PARSER))),
}

BACKFILL_STOP_EVENT = asyncio.Event()
BACKFILL_TASK: Optional[asyncio.Task] = None
BACKFILL_STARTED_AT_TS = 0.0
BACKFILL_STARTED_DAYS = 0

RUNTIME_STATE_RSS_POLL_TS = "last_rss_poll_ts"
RUNTIME_STATE_RSS_POLL_CACHE_FALLBACK_TS = "last_rss_poll_cache_fallback_ts"
RUNTIME_STATE_MOD_POLL_TS = "last_mod_poll_ts"
RUNTIME_STATE_HF_MOD_DAY = "hf_papers_moderation_last_day"
RUNTIME_STATE_DIGEST_MOD_DAY = "digest_weekly_mod_last_day"
RUNTIME_STATE_X_WATCHDOG_LAST_ALERT_MID = "x_watchdog_last_alert_mid"
RUNTIME_STATE_INGEST_STATUS_JSON = "ingest_status_v2"
RUNTIME_STATE_PIPELINE_WATCHDOG_JSON = "pipeline_watchdog_v1"
RUNTIME_STATE_INGEST_LAST_SUCCESS_PREFIX = "last_ingest_success_"

_X_AUTOPUBLISH_DAILY_LIMIT_PREFIX = "x_autopublish"
_X_AUTOPUBLISH_PREFIX_REGULAR = "x_autopublish_regular"
_X_AUTOPUBLISH_PREFIX_DIGEST = "x_autopublish_digest"
_X_AUTOPUBLISH_PREFIX_HF = "x_autopublish_hf"
_X_PUBLISHER: Optional[XPublisher] = None
_X_AUTOPUBLISH_FROM_TS = time.time()
_X_AUTOPUBLISH_TS_SKEW_SECONDS = 15

_SOCIAL_PREFIX_RE = re.compile(
    r"^(?:(?:RT\s+by|RT|Repost(?:ed)?\s+by)\s+@[A-Za-z0-9_.-]+:\s*)+",
    flags=re.I,
)
_X_DIGEST_RE = re.compile(r"(weekly digest of news|еженедельный дайджест новостей)", flags=re.I)
_X_HF_PAPERS_RE = re.compile(r"(latest hf papers|papers to watch)", flags=re.I)
_X_HF_PAPERS_PERIOD_RE = re.compile(r"papers to watch\s*\(([^)]+)\)", flags=re.I)
_X_HF_WATCH_CATEGORY_RE = re.compile(r"^(agents|reasoning|efficiency|production oss)$", flags=re.I)
_X_SOURCE_WORD_RE = re.compile(r"^(link|ссылка|source|источник)$", flags=re.I)
_X_TWEET_TOO_LONG_RE = re.compile(r"(too long|280|characters?)", flags=re.I)
_STATUS_LINK_PATH_RE = re.compile(r"^/([A-Za-z0-9_]+)/status/(\d+)(?:/|$)", flags=re.I)
_X_REPLY_RESTRICTED_RE = re.compile(
    r"(reply to this conversation is not allowed|not been mentioned|otherwise engaged by the author)",
    flags=re.I,
)
_HF_MODEL_LINE_RE = re.compile(r"^\s*(Model update in [^;\n]+)", flags=re.I)
_HF_DESC_FIELD_RE = re.compile(r"(?:^|[;\n])\s*([a-z_]+)\s*=\s*([^;\n]+)", flags=re.I)
_HF_DOC_FILE_WORD_RE = re.compile(
    r"\b(readme(?:\.md)?|docs?|documentation|model\s*card|changelog|file|files|commit|commits)\b",
    flags=re.I,
)
_HF_CHANGE_SIGNAL_RE = re.compile(
    r"\b("
    r"add|added|support|supported|enable|enabled|introduce|introduced|"
    r"improve|improved|enhance|enhanced|increase|increased|reduce|reduced|"
    r"fix|fixed|optimi[sz]e[sd]?|quantiz|vision|image|multimodal|tool|function|"
    r"reasoning|benchmark|latency|context|token|safety|alignment|code|math|"
    r"weights?|tokenizer|adapter|template|config"
    r")\b",
    flags=re.I,
)
_EMOJI_RETAG_SKIP_RE = re.compile(
    r"(weekly digest|еженедельный дайджест|latest hf papers|papers to watch)",
    flags=re.I,
)

_EN_CHANNEL_HANDLE_LINE = PUBLIC_FOOTER_LINE_EN
_RU_CHANNEL_HANDLE_LINE = PUBLIC_FOOTER_LINE_RU
_RU_BLOG_CHANNEL_HANDLE_LINE = PUBLIC_FOOTER_LINE_BLOG
_RU_BLOG_SOURCE_TOKEN = "Источник"
_RU_BLOG_TEXT_MAX_CHARS = 3900
_RU_BLOG_USER_CAPTION_MAX_CHARS = 3900
_RU_BLOG_USER_MEDIA_MAX_BYTES = 18_000_000
_PUBLIC_CHANGELOG_HANDLE = PUBLIC_CHANGELOG_HANDLE
_PUBLIC_EN_CHANNEL_HANDLE = PUBLIC_CHANNEL_HANDLE_EN
_PUBLIC_RU_CHANNEL_HANDLE = PUBLIC_CHANNEL_HANDLE_RU
_PUBLIC_BLOG_HANDLE = PUBLIC_BLOG_HANDLE
_AIRELEASES_PUBLIC_URL = PUBLIC_CHANGELOG_URL
_FEEDRELAYBLOG_PUBLIC_URL = PUBLIC_BLOG_URL
_WEBSITES_SOURCE_DATE_FAIL_OPEN_HOSTS = {"axios.com"}

_TELETHON_USER_CLIENT = None
_TELETHON_USER_CLIENT_LOCK = asyncio.Lock()
_HF_LATEST_EMOJI_ID = "5379679518740978720"
_HF_WATCH_CATEGORY_ORDER = ("Agents", "Reasoning", "Efficiency", "Production OSS")
_HF_WATCH_CATEGORY_RU = {
    "Agents": "Агенты",
    "Reasoning": "Рассуждение",
    "Efficiency": "Эффективность",
    "Production OSS": "Production OSS",
}

_RELEASE_VERSION_SUFFIX_TAIL_RE = re.compile(
    r"\s*;\s*(?:versions|версии)\s*:\s*v[0-9a-z.\-]+(?:\s*,\s*v[0-9a-z.\-]+)*\s*$",
    flags=re.I,
)
_RELEASE_VERSION_PRERELEASE_RE = re.compile(r"(alpha|beta|rc|preview|hotfix|patch)", flags=re.I)
_RELEASE_INLINE_VERSION_LINKS_MAX = 6

_TOPIC_TOKEN_RE = re.compile(r"[a-z0-9]{3,}")
_TOPIC_STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "into", "over", "after",
    "amid", "while", "about", "their", "they", "were", "been", "are", "has", "have",
    "had", "its", "his", "her", "she", "him", "you", "your", "our", "ours", "but",
    "not", "out", "new", "more", "most", "than", "just", "also", "will", "would",
    "can", "could", "may", "might", "today", "yesterday", "week", "month", "year",
    "reported", "report", "says", "said", "announced", "announce", "update", "updated",
    "news", "breaking", "record",
}
_TOPIC_RELAXED_GENERIC = {
    "launch", "launched", "introduce", "introduced", "announce", "announced",
    "new", "update", "updated", "integration", "features", "feature", "users",
    "using", "teams", "market", "markets", "revenue", "quarterly",
    # High-frequency boilerplate tokens from HF/GitHub update snippets that
    # create false topic duplicates across unrelated repos/models.
    "updates", "release", "released", "releases",
    "model", "models", "weight", "weights", "file", "files",
    "github", "https", "http",
}
_TOPIC_LINK_ANCHOR_GENERIC = {
    "technology", "innovation", "developers", "developer", "tools", "products",
    "platforms", "platform", "models", "model", "research", "company",
    "news", "blog", "index", "article", "stories", "story", "press", "release",
    "announcements", "announcement", "guide", "build", "launch", "launches",
    "introduced", "introduces", "google", "deepmind", "openai", "anthropic",
}
_TOPIC_TOKEN_ALIASES = {
    "raises": "raise",
    "raised": "raise",
    "raising": "raise",
    "invests": "invest",
    "invested": "invest",
    "investing": "invest",
    "funds": "fund",
    "funded": "fund",
    "acquires": "acquire",
    "acquired": "acquire",
    "acquiring": "acquire",
    "acquisition": "acquire",
    "openais": "openai",
}
_TOPIC_ENTITY_TOKENS = {
    "openai", "anthropic", "google", "deepmind", "meta", "microsoft",
    "amazon", "nvidia", "softbank", "apple", "tesla", "xai", "mistral", "huggingface",
}
_TOPIC_FINANCE_EVENT_TOKENS = {
    "raise", "funding", "fund", "invest", "investment", "valuation", "cash", "burn",
}
_TOPIC_MONEY_RE = re.compile(
    r"(?<![a-z0-9])(?:usd|\$)?\s*(\d{1,4}(?:\.\d{1,2})?)\s*(?:-|\s)*(b|bn|billion|t|tn|trillion)\b",
    flags=re.I,
)
_POST_REDIRECT_LABEL_EN = "context"
_POST_REDIRECT_LABEL_RU = "контекст"


def _is_admin(user_id: Optional[int]) -> bool:
    if user_id is None:
        return False
    return bool(ADMIN_IDS and user_id in ADMIN_IDS)
