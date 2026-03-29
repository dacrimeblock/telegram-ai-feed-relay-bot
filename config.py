# -*- coding: utf-8 -*-
import ipaddress
import json
import logging
import os
import re
import socket
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple
from urllib.parse import urlparse

from dotenv import load_dotenv

load_dotenv()
logger = logging.getLogger("rss-mod-bot")


def is_safe_url(url: str) -> bool:
    """Reject URLs pointing to private/internal networks (SSRF protection)."""
    try:
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https"):
            return False
        hostname = (parsed.hostname or "").strip().lower()
        if not hostname:
            return False
        if hostname in ("localhost", "localhost.localdomain"):
            return False
        try:
            infos = socket.getaddrinfo(hostname, None, socket.AF_UNSPEC, socket.SOCK_STREAM)
            for _family, _type, _proto, _canonname, sockaddr in infos:
                ip = ipaddress.ip_address(sockaddr[0])
                if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
                    return False
        except socket.gaierror:
            return False
        return True
    except Exception:
        return False


def _env_bool(name: str, default: bool = False) -> bool:
    raw = (os.environ.get(name) or "").strip().lower()
    if not raw:
        return default
    return raw in ("1", "true", "yes", "on")


def _env_int(name: str, default: int) -> int:
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except (ValueError, TypeError):
        return default


def _env_float(name: str, default: float) -> float:
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except (ValueError, TypeError):
        return default


def _env_json_dict(name: str) -> Dict[str, str]:
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return {}
    try:
        payload = json.loads(raw)
    except Exception:
        logger.warning("config: %s must be a JSON object, ignoring invalid value", name)
        return {}
    if not isinstance(payload, dict):
        logger.warning("config: %s must be a JSON object, ignoring non-object value", name)
        return {}
    out: Dict[str, str] = {}
    for key_raw, val_raw in payload.items():
        key = (str(key_raw) if key_raw is not None else "").strip()
        val = (str(val_raw) if val_raw is not None else "").strip()
        if key and val:
            out[key] = val
    return out


def _env_button_style(name: str, default: str = "default") -> str:
    raw = (os.environ.get(name) or "").strip().lower()
    if raw in {"default", "primary", "danger", "success"}:
        return raw
    return default


def _env_first(*names: str, default: str = "") -> str:
    for name in names:
        if not name:
            continue
        val = (os.environ.get(name) or "").strip()
        if val:
            return val
    return default


def _parse_csv_tokens(raw: str) -> List[str]:
    out: List[str] = []
    seen: Set[str] = set()
    for token in (raw or "").replace("\n", ",").split(","):
        val = (token or "").strip()
        if not val:
            continue
        key = val.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(val)
    return out


def _parse_x_hashtag_rules(raw: str) -> List[Tuple[Tuple[str, ...], str]]:
    out: List[Tuple[Tuple[str, ...], str]] = []
    for row in (raw or "").replace("\n", ",").split(","):
        token = (row or "").strip()
        if not token or "=" not in token:
            continue
        keys_raw, hashtag_raw = token.split("=", 1)
        hashtag = (hashtag_raw or "").strip().replace(" ", "")
        if not hashtag:
            continue
        if not hashtag.startswith("#"):
            hashtag = f"#{hashtag.lstrip('#')}"
        if len(hashtag) < 2:
            continue
        keys = tuple(k.strip().lower() for k in (keys_raw or "").split("|") if k.strip())
        if not keys:
            continue
        out.append((keys, hashtag))
    return out


def _parse_chat_ids_set(raw: str) -> Set[str]:
    out = set()
    for token in (raw or "").replace(";", ",").split(","):
        chat_id = (token or "").strip()
        if chat_id:
            out.add(chat_id)
    return out


def _parse_feed_urls(raw: str, fallback: str = "") -> List[str]:
    out: List[str] = []
    seen: Set[str] = set()
    for token in (raw or "").replace("\n", ",").split(","):
        url = (token or "").strip()
        if not url or not url.startswith(("http://", "https://")):
            continue
        if url in seen:
            continue
        seen.add(url)
        out.append(url)
    fb = (fallback or "").strip()
    if not out and fb.startswith(("http://", "https://")):
        out.append(fb)
    return out


def _normalize_footer_text(raw: str) -> str:
    text = re.sub(r"\s*[•·]\s*", " • ", (raw or "").strip())
    text = re.sub(r"\s{2,}", " ", text).strip()
    return text.lower()


def _extract_public_handles(*values: str) -> Tuple[str, ...]:
    out: List[str] = []
    seen: Set[str] = set()
    for value in values:
        for token in re.findall(r"@([A-Za-z0-9_]+)", value or ""):
            key = token.lower()
            if key in seen:
                continue
            seen.add(key)
            out.append(key)
    return tuple(out)


# ---------------------------------------------------------------------------
# Core: Bot tokens, chat IDs, API keys
# ---------------------------------------------------------------------------
BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
BOT_USERNAME = (os.environ.get("BOT_USERNAME") or "").strip().lstrip("@")
MOD_CHAT_ID = os.environ.get("MOD_CHAT_ID", "").strip()
READY_CHAT_ID = os.environ.get("READY_CHAT_ID", "").strip() or MOD_CHAT_ID
READY_CHAT_ID_RU = os.environ.get("READY_CHAT_ID_RU", "").strip()
# Публичные хэндлы/ссылки. Переопредели их в `.env`, чтобы футеры и Telegraph
# по умолчанию указывали на твои каналы, а не на проект-образец.
PUBLIC_CHANGELOG_HANDLE = (os.environ.get("PUBLIC_CHANGELOG_HANDLE") or "@your_updates").strip()
PUBLIC_CHANGELOG_URL = (os.environ.get("PUBLIC_CHANGELOG_URL") or "https://t.me/your_updates").strip()
PUBLIC_CHANNEL_HANDLE_EN = (os.environ.get("PUBLIC_CHANNEL_HANDLE_EN") or "@your_channel_en").strip()
PUBLIC_CHANNEL_HANDLE_RU = (os.environ.get("PUBLIC_CHANNEL_HANDLE_RU") or "@your_channel_ru").strip()
PUBLIC_BLOG_HANDLE = (os.environ.get("PUBLIC_BLOG_HANDLE") or "@your_blog").strip()
PUBLIC_BLOG_URL = (os.environ.get("PUBLIC_BLOG_URL") or "https://t.me/your_blog").strip()
PUBLIC_CHANNEL_URL_EN = (os.environ.get("PUBLIC_CHANNEL_URL_EN") or "https://t.me/your_channel_en").strip()
PUBLIC_CHANNEL_URL_RU = (os.environ.get("PUBLIC_CHANNEL_URL_RU") or "https://t.me/your_channel_ru").strip()
PUBLIC_FOOTER_LINE_EN = (
    os.environ.get("PUBLIC_FOOTER_LINE_EN") or f"{PUBLIC_CHANGELOG_HANDLE} • {PUBLIC_CHANNEL_HANDLE_EN}"
).strip()
PUBLIC_FOOTER_LINE_RU = (
    os.environ.get("PUBLIC_FOOTER_LINE_RU") or f"{PUBLIC_CHANGELOG_HANDLE} • {PUBLIC_CHANNEL_HANDLE_RU}"
).strip()
PUBLIC_FOOTER_LINE_BLOG = (
    os.environ.get("PUBLIC_FOOTER_LINE_BLOG")
    or f"{PUBLIC_CHANGELOG_HANDLE} • {PUBLIC_CHANNEL_HANDLE_EN} • {PUBLIC_BLOG_HANDLE}"
).strip()
PUBLIC_USER_AGENT_NAME = (os.environ.get("PUBLIC_USER_AGENT_NAME") or "AIFeedRelayBot").strip() or "AIFeedRelayBot"
PUBLIC_USER_AGENT_URL = (os.environ.get("PUBLIC_USER_AGENT_URL") or PUBLIC_CHANNEL_URL_EN).strip() or "https://example.com"
PUBLIC_USER_AGENT = f"Mozilla/5.0 (compatible; {PUBLIC_USER_AGENT_NAME}/1.0; +{PUBLIC_USER_AGENT_URL})"
PUBLIC_CHANGELOG_USERNAME = PUBLIC_CHANGELOG_HANDLE.lstrip("@").lower()
PUBLIC_KNOWN_HANDLE_NAMES = _extract_public_handles(
    PUBLIC_CHANGELOG_HANDLE,
    PUBLIC_CHANNEL_HANDLE_EN,
    PUBLIC_CHANNEL_HANDLE_RU,
    PUBLIC_BLOG_HANDLE,
    PUBLIC_FOOTER_LINE_EN,
    PUBLIC_FOOTER_LINE_RU,
    PUBLIC_FOOTER_LINE_BLOG,
)
_PUBLIC_FOOTER_EXACT_LINES = {
    _normalize_footer_text(value)
    for value in (
        PUBLIC_CHANGELOG_HANDLE,
        PUBLIC_CHANNEL_HANDLE_EN,
        PUBLIC_CHANNEL_HANDLE_RU,
        PUBLIC_BLOG_HANDLE,
        PUBLIC_FOOTER_LINE_EN,
        PUBLIC_FOOTER_LINE_RU,
        PUBLIC_FOOTER_LINE_BLOG,
    )
    if (value or "").strip()
}
_PUBLIC_FOOTER_SUFFIXES = tuple(
    sorted(
        {
            (value or "").strip().lower()
            for value in (
                PUBLIC_CHANGELOG_HANDLE,
                PUBLIC_CHANNEL_HANDLE_EN,
                PUBLIC_CHANNEL_HANDLE_RU,
                PUBLIC_BLOG_HANDLE,
                PUBLIC_FOOTER_LINE_EN,
                PUBLIC_FOOTER_LINE_RU,
                PUBLIC_FOOTER_LINE_BLOG,
            )
            if (value or "").strip()
        },
        key=len,
        reverse=True,
    )
)


def is_public_footer_line(text: str) -> bool:
    normalized = _normalize_footer_text(text)
    return bool(normalized) and normalized in _PUBLIC_FOOTER_EXACT_LINES


def strip_public_footer_suffix(text: str) -> str:
    out = (text or "").strip()
    if not out:
        return ""
    lines = [line.strip() for line in out.splitlines() if line.strip()]
    while lines and is_public_footer_line(lines[-1]):
        lines.pop()
    out = "\n".join(lines).strip()
    lowered = out.lower()
    for token in _PUBLIC_FOOTER_SUFFIXES:
        if lowered.endswith(token):
            trimmed = out[: len(out) - len(token)].rstrip(" \t•·|-")
            if trimmed != out:
                out = trimmed.strip()
                lowered = out.lower()
    return out

# Основные RSS-фиды задаются пользователем; по умолчанию они пустые.
RSS_URL = (os.environ.get("RSS_URL") or "").strip()
RELEASEBOT_ENABLED = _env_bool("RELEASEBOT_ENABLED", bool(RSS_URL))
RSS_URL_X = (os.environ.get("RSS_URL_X") or "").strip()
WEBSITES_RSS_URL = (os.environ.get("WEBSITES_RSS_URL") or "").strip()
WEBSITES_RSS_URLS = _parse_feed_urls(
    os.environ.get("WEBSITES_RSS_URLS", ""),
    WEBSITES_RSS_URL,
)
if not WEBSITES_RSS_URL and WEBSITES_RSS_URLS:
    WEBSITES_RSS_URL = WEBSITES_RSS_URLS[0]
# ---------------------------------------------------------------------------
# LLM: OpenAI keys, models, retry
# ---------------------------------------------------------------------------
OPENAI_API_KEY = os.environ.get("OPENAI_API_KEY", "").strip()
OPENAI_API_KEY_RU = os.environ.get("OPENAI_API_KEY_RU", "").strip() or OPENAI_API_KEY
OPENAI_MODEL = os.environ.get("OPENAI_MODEL", "gpt-4o-mini").strip()
# RU Telegraph longread (optional): full RU rewrite + short channel post with "подробнее".
# ---------------------------------------------------------------------------
# Telegraph / RU Blog
# ---------------------------------------------------------------------------
RU_TELEGRAPH_REWRITE_ENABLED = _env_bool("RU_TELEGRAPH_REWRITE_ENABLED", False)
RU_TELEGRAPH_AUTOPUBLISH_ENABLED = _env_bool("RU_TELEGRAPH_AUTOPUBLISH_ENABLED", False)
RU_TELEGRAPH_BLOG_ENABLED = _env_bool("RU_TELEGRAPH_BLOG_ENABLED", False)
RU_TELEGRAPH_BLOG_CHAT_ID = (os.environ.get("RU_TELEGRAPH_BLOG_CHAT_ID") or "").strip()
RU_TELEGRAPH_BLOG_USE_USER_CLIENT = _env_bool("RU_TELEGRAPH_BLOG_USE_USER_CLIENT", False)
TELEGRAM_USER_API_ID = _env_int("TELEGRAM_USER_API_ID", 0)
TELEGRAM_USER_API_HASH = (os.environ.get("TELEGRAM_USER_API_HASH") or "").strip()
TELEGRAM_USER_SESSION_FILE = (
    os.environ.get("TELEGRAM_USER_SESSION_FILE")
    or f"{(os.environ.get('RUNTIME_DATA_DIR') or os.environ.get('DATA_DIR') or '/data').rstrip('/')}/telethon_user_session"
).strip()
TELEGRAPH_API_URL = _env_first("TELEGRAPH_API_URL", default="https://api.telegra.ph").rstrip("/")
if not TELEGRAPH_API_URL:
    TELEGRAPH_API_URL = "https://api.telegra.ph"
TELEGRAPH_ACCESS_TOKEN = (os.environ.get("TELEGRAPH_ACCESS_TOKEN") or "").strip()
TELEGRAPH_AUTHOR_NAME = (os.environ.get("TELEGRAPH_AUTHOR_NAME") or "AI Feed Relay").strip() or "AI Feed Relay"
TELEGRAPH_AUTHOR_URL = (os.environ.get("TELEGRAPH_AUTHOR_URL") or PUBLIC_CHANNEL_URL_RU).strip()
TELEGRAPH_CHANNEL_URL = (os.environ.get("TELEGRAPH_CHANNEL_URL") or PUBLIC_CHANNEL_URL_RU).strip()
TELEGRAPH_MAX_MEDIA_ITEMS = max(1, min(20, _env_int("TELEGRAPH_MAX_MEDIA_ITEMS", 8)))
# Режим публикации EN/RU: atomic = только пара (при сбое RU не публикуем ни один язык)
PUBLISH_PAIR_MODE = (os.environ.get("PUBLISH_PAIR_MODE") or "atomic").strip().lower() or "atomic"
if PUBLISH_PAIR_MODE not in ("atomic",):
    PUBLISH_PAIR_MODE = "atomic"
RU_TRANSLATION_REQUIRED = _env_bool("RU_TRANSLATION_REQUIRED", True)
LLM_RETRY_ATTEMPTS = max(1, _env_int("LLM_RETRY_ATTEMPTS", 4))
LLM_RETRY_BACKOFF_SECONDS = max(0.1, _env_float("LLM_RETRY_BACKOFF_SECONDS", 1.5))

# ---------------------------------------------------------------------------
# Timeouts, limits, caches
# ---------------------------------------------------------------------------
SOURCE_PREVIEW_TIMEOUT_SECONDS = _env_int("SOURCE_PREVIEW_TIMEOUT_SECONDS", 15)
TELEGRAPH_TIMEOUT_SECONDS = _env_int("TELEGRAPH_TIMEOUT_SECONDS", 20)
SOURCE_PAGE_HTML_MAX_CHARS = _env_int("SOURCE_PAGE_HTML_MAX_CHARS", 300_000)
ARTICLE_FETCH_TIMEOUT_SECONDS = _env_int("ARTICLE_FETCH_TIMEOUT_SECONDS", 20)
ARTICLE_FETCH_MAX_CHARS = _env_int("ARTICLE_FETCH_MAX_CHARS", 6000)
SOURCE_HTML_MAX_BYTES = _env_int("SOURCE_HTML_MAX_BYTES", 1_000_000)
CHANNEL_SHARE_BUTTONS_ENABLED = _env_bool("CHANNEL_SHARE_BUTTONS_ENABLED", True)
CHANNEL_SHARE_BUTTON_STYLE = _env_button_style("CHANNEL_SHARE_BUTTON_STYLE", "danger")
CHANNEL_SHARE_BUTTON_STYLE_AIRELEASES = _env_button_style("CHANNEL_SHARE_BUTTON_STYLE_AIRELEASES", "primary")
CHANNEL_SHARE_LABEL_EN = (os.environ.get("CHANNEL_SHARE_LABEL_EN") or "Share").strip() or "Share"
CHANNEL_SHARE_LABEL_RU = (os.environ.get("CHANNEL_SHARE_LABEL_RU") or "Поделиться").strip() or "Поделиться"
CHANNEL_SHARE_TEXT_EN = (
    os.environ.get("CHANNEL_SHARE_TEXT_EN") or "🦞 Read the update"
).strip() or "🦞 Read the update"
CHANNEL_SHARE_TEXT_RU = (
    os.environ.get("CHANNEL_SHARE_TEXT_RU") or "🦞 Читать обновление"
).strip() or "🦞 Читать обновление"
AXIOS_AUTH_COOKIE = (os.environ.get("AXIOS_AUTH_COOKIE") or "").strip()
AXIOS_AUTH_HEADERS = _env_json_dict("AXIOS_AUTH_HEADERS")
AXIOS_AUTH_HOSTS = _parse_csv_tokens(
    os.environ.get("AXIOS_AUTH_HOSTS", "axios.com,www.axios.com,api.axios.com")
)
DIGEST_BACKFILL_MAX_MESSAGES = _env_int("DIGEST_BACKFILL_MAX_MESSAGES", 1500)
NITTER_THREAD_FETCH_TIMEOUT_SECONDS = _env_int("NITTER_THREAD_FETCH_TIMEOUT_SECONDS", 12)
NITTER_THREAD_CACHE_TTL_SECONDS = _env_int("NITTER_THREAD_CACHE_TTL_SECONDS", 120)
NITTER_THREAD_CACHE_MAX_SIZE = _env_int("NITTER_THREAD_CACHE_MAX_SIZE", 256)
# ---------------------------------------------------------------------------
# Release curation / Quality / Promo
# ---------------------------------------------------------------------------
RELEASE_CURATION_ENABLED = _env_bool("RELEASE_CURATION_ENABLED", True)
RELEASE_CURATION_WINDOW_HOURS = max(1, _env_int("RELEASE_CURATION_WINDOW_HOURS", 24))
RELEASE_CURATION_MAX_CLAUSES = max(2, min(8, _env_int("RELEASE_CURATION_MAX_CLAUSES", 3)))
RELEASE_CURATION_BURST_WINDOW_MINUTES = max(
    0,
    min(30, _env_int("RELEASE_CURATION_BURST_WINDOW_MINUTES", 3)),
)
PROMO_FILTER_ENABLED = _env_bool("PROMO_FILTER_ENABLED", True)
PROMO_TO_MODERATION = _env_bool("PROMO_TO_MODERATION", True)
MODEL_ROUTING_ENABLED = _env_bool("MODEL_ROUTING_ENABLED", False)
MODEL_DEDUPE_WINDOW_HOURS = max(1, _env_int("MODEL_DEDUPE_WINDOW_HOURS", 48))
AUTOPUBLISH_SIGNAL_FILTER_ENABLED = _env_bool("AUTOPUBLISH_SIGNAL_FILTER_ENABLED", False)
AUTOPUBLISH_SIGNAL_ALLOWLIST = _parse_csv_tokens(
    os.environ.get("AUTOPUBLISH_SIGNAL_ALLOWLIST", "release,lifehack,statement,research")
)
AUTOPUBLISH_SIGNAL_SOURCE_ALLOWLIST = _parse_csv_tokens(
    os.environ.get(
        "AUTOPUBLISH_SIGNAL_SOURCE_ALLOWLIST",
        "x",
    )
)
AUTOPUBLISH_SIGNAL_STRICT = _env_bool("AUTOPUBLISH_SIGNAL_STRICT", True)
AUTOPUBLISH_SIGNAL_TO_MODERATION = _env_bool("AUTOPUBLISH_SIGNAL_TO_MODERATION", True)
AUTOPUBLISH_SIGNAL_PRIORITY_ENABLED = _env_bool("AUTOPUBLISH_SIGNAL_PRIORITY_ENABLED", False)
QUALITY_AUDIT_MAX_EVENTS = max(100, _env_int("QUALITY_AUDIT_MAX_EVENTS", 3000))
TRANSLATION_FAIL_ALERT_THRESHOLD = max(1, _env_int("TRANSLATION_FAIL_ALERT_THRESHOLD", 5))
TRANSLATION_FAIL_ALERT_WINDOW_MINUTES = max(1, _env_int("TRANSLATION_FAIL_ALERT_WINDOW_MINUTES", 15))
QUALITY_REPORT_CHAT_ID = (os.environ.get("QUALITY_REPORT_CHAT_ID") or "").strip() or MOD_CHAT_ID
# Куда слать отклонённые (Reject) кандидаты из модерации для наблюдения.
REJECTED_POSTS_CHAT_ID = (os.environ.get("REJECTED_POSTS_CHAT_ID") or "").strip()
# LLM quality gate (targeted for Releasebot + AI Feed Relay Websites).
LLM_GATE_ENABLED = _env_bool("LLM_GATE_ENABLED", True)
LLM_GATE_AI_RELEVANCE_ENABLED = _env_bool("LLM_GATE_AI_RELEVANCE_ENABLED", True)
LLM_GATE_AI_RELEVANCE_STRICT_FALLBACK = _env_bool("LLM_GATE_AI_RELEVANCE_STRICT_FALLBACK", True)
LLM_GATE_PROMO_ENABLED = _env_bool("LLM_GATE_PROMO_ENABLED", True)
LLM_GATE_DUPLICATE_ENABLED = _env_bool("LLM_GATE_DUPLICATE_ENABLED", True)
LLM_GATE_MODEL = (os.environ.get("LLM_GATE_MODEL") or "gpt-4o-mini").strip() or "gpt-4o-mini"
LLM_GATE_EMBEDDING_MODEL = (
    os.environ.get("LLM_GATE_EMBEDDING_MODEL") or "text-embedding-3-small"
).strip() or "text-embedding-3-small"
LLM_GATE_AI_RELEVANCE_CONFIDENCE_MIN = max(
    0.0,
    min(1.0, _env_float("LLM_GATE_AI_RELEVANCE_CONFIDENCE_MIN", 0.60)),
)
LLM_GATE_PROMO_CONFIDENCE_MIN = max(
    0.0,
    min(1.0, _env_float("LLM_GATE_PROMO_CONFIDENCE_MIN", 0.72)),
)
# 0.88 вместо 0.92: лучше ловит кросс-языковые дубли (EN фид vs RU one_liner в истории)
LLM_GATE_DUPLICATE_SIMILARITY = max(
    0.0,
    min(1.0, _env_float("LLM_GATE_DUPLICATE_SIMILARITY", 0.88)),
)
LLM_GATE_WINDOW_DAYS = max(1, _env_int("LLM_GATE_WINDOW_DAYS", 30))
LLM_GATE_MAX_HISTORY_ITEMS = max(20, _env_int("LLM_GATE_MAX_HISTORY_ITEMS", 200))
LLM_GATE_HISTORY_BACKFILL_PER_RUN = max(0, _env_int("LLM_GATE_HISTORY_BACKFILL_PER_RUN", 8))
# Backfill: восстановление пропущенного контента после простоев.
BACKFILL_GRACE_ENABLED = _env_bool("BACKFILL_GRACE_ENABLED", True)
BACKFILL_GRACE_MAX_DAYS = max(1, _env_int("BACKFILL_GRACE_MAX_DAYS", 14))
BACKFILL_MAX_DAYS = max(1, _env_int("BACKFILL_MAX_DAYS", 14))
BACKFILL_MAX_ITEMS_AUTO = max(1, _env_int("BACKFILL_MAX_ITEMS_AUTO", 120))
BACKFILL_MAX_ITEMS_MODERATION = max(1, _env_int("BACKFILL_MAX_ITEMS_MODERATION", 200))
APP_ENV = (os.environ.get("APP_ENV") or "production").strip().lower() or "production"
PROTECTED_CHAT_IDS = _parse_chat_ids_set(os.environ.get("PROTECTED_CHAT_IDS", ""))
SAFETY_BLOCK_ON_PROTECTED_CHATS = _env_bool(
    "SAFETY_BLOCK_ON_PROTECTED_CHATS",
    APP_ENV not in ("production", "prod"),
)


def _parse_model_channel_map(raw: str) -> dict[str, str]:
    out = {}
    for token in (raw or "").split(","):
        part = token.strip()
        if not part or ":" not in part:
            continue
        k, v = part.split(":", 1)
        k = (k or "").strip().lower()
        v = (v or "").strip()
        if not k or not v:
            continue
        if not v.startswith("@"):
            v = "@" + v
        out[k] = v
    return out


def _parse_approve_logo_emoji_map(raw: str) -> list[tuple[str, tuple[str, ...]]]:
    """
    Parse rules for approve-only logo emojis.

    Format:
      APPROVE_LOGO_EMOJI_MAP="claude|anthropic=5468123456789012345,openai|chatgpt=5468123456789012346"

    Left side: keywords separated by "|"
    Right side: Telegram custom emoji id
    """
    out: list[tuple[str, tuple[str, ...]]] = []
    for token in (raw or "").split(","):
        part = (token or "").strip()
        if not part or "=" not in part:
            continue
        keywords_raw, emoji_id_raw = part.split("=", 1)
        emoji_id = (emoji_id_raw or "").strip()
        if not emoji_id:
            continue
        keywords: list[str] = []
        for kw in (keywords_raw or "").split("|"):
            needle = (kw or "").strip().lower()
            if needle and needle not in keywords:
                keywords.append(needle)
        if not keywords:
            continue
        out.append((emoji_id, tuple(keywords)))
    return out


_MODEL_CHANNEL_MAP_RAW = (
    os.environ.get("MODEL_CHANNEL_MAP")
    or ""
)
MODEL_CHANNEL_MAP = _parse_model_channel_map(_MODEL_CHANNEL_MAP_RAW)
APPROVE_LOGO_EMOJI_ENABLED = _env_bool("APPROVE_LOGO_EMOJI_ENABLED", True)
APPROVE_LOGO_EMOJI_MAP = (os.environ.get("APPROVE_LOGO_EMOJI_MAP") or "").strip()
APPROVE_LOGO_EMOJI_RULES = _parse_approve_logo_emoji_map(APPROVE_LOGO_EMOJI_MAP)


def runtime_chat_targets() -> Dict[str, str]:
    out = {}
    for key, value in (
        ("MOD_CHAT_ID", MOD_CHAT_ID),
        ("READY_CHAT_ID", READY_CHAT_ID),
        ("READY_CHAT_ID_RU", READY_CHAT_ID_RU),
        ("GITHUB_READY_CHAT_ID", GITHUB_READY_CHAT_ID),
        ("GITHUB_READY_CHAT_ID_RU", GITHUB_READY_CHAT_ID_RU),
        ("GITHUB_AWESOME_READY_CHAT_ID", GITHUB_AWESOME_READY_CHAT_ID),
        ("RU_TELEGRAPH_BLOG_CHAT_ID", RU_TELEGRAPH_BLOG_CHAT_ID),
        ("QUALITY_REPORT_CHAT_ID", QUALITY_REPORT_CHAT_ID),
        ("PIPELINE_WATCHDOG_ALERT_CHAT_ID", PIPELINE_WATCHDOG_ALERT_CHAT_ID),
        ("REJECTED_POSTS_CHAT_ID", REJECTED_POSTS_CHAT_ID),
    ):
        chat_id = (value or "").strip()
        if chat_id:
            out[key] = chat_id
    for idx, chat_id in enumerate(sorted(X_AUTOPUBLISH_SOURCE_CHAT_IDS)):
        out[f"X_AUTOPUBLISH_SOURCE_CHAT_IDS[{idx}]"] = chat_id
    return out


def assert_runtime_safety(
    *,
    app_env: Optional[str] = None,
    protected_chat_ids: Optional[Set[str]] = None,
    safety_block_on_protected_chats: Optional[bool] = None,
    targets: Optional[Dict[str, str]] = None,
) -> None:
    """Fail-closed startup guard against accidental posting into protected chats."""
    env = ((app_env if app_env is not None else APP_ENV) or "production").strip().lower() or "production"
    protected = set(protected_chat_ids) if protected_chat_ids is not None else set(PROTECTED_CHAT_IDS)
    block = (
        bool(safety_block_on_protected_chats)
        if safety_block_on_protected_chats is not None
        else bool(SAFETY_BLOCK_ON_PROTECTED_CHATS)
    )

    active_targets = dict(targets or runtime_chat_targets())
    ready_chat = (active_targets.get("READY_CHAT_ID") or "").strip()
    github_ready_chat = (active_targets.get("GITHUB_READY_CHAT_ID") or "").strip()
    if ready_chat and github_ready_chat and ready_chat == github_ready_chat:
        raise RuntimeError(
            "Runtime safety guard blocked startup: READY_CHAT_ID and GITHUB_READY_CHAT_ID "
            "must be different to keep @aireleases restricted to GitHub/Hugging Face sources."
        )
    if not block or not protected:
        return
    conflicts = [
        f"{name}={chat_id}"
        for name, chat_id in active_targets.items()
        if (chat_id or "").strip() in protected
    ]
    if conflicts:
        raise RuntimeError(
            "Runtime safety guard blocked startup for "
            f"APP_ENV={env}: protected chat IDs matched ({', '.join(conflicts)}). "
            "Set test chat IDs or update PROTECTED_CHAT_IDS/SAFETY_BLOCK_ON_PROTECTED_CHATS."
        )
# Обогащение контекста статьи ссылками из контента (для one-liner)
# ---------------------------------------------------------------------------
# Article link enrichment
# ---------------------------------------------------------------------------
ARTICLE_LINK_ENRICH_ENABLED = _env_bool("ARTICLE_LINK_ENRICH_ENABLED", True)
ARTICLE_LINK_ENRICH_MAX_LINKS = max(0, int(os.environ.get("ARTICLE_LINK_ENRICH_MAX_LINKS", "2") or "2"))
ARTICLE_LINK_ENRICH_TIMEOUT = max(2, int(os.environ.get("ARTICLE_LINK_ENRICH_TIMEOUT", "8") or "8"))
ARTICLE_LINK_ENRICH_MAX_TOTAL_CHARS = max(0, int(os.environ.get("ARTICLE_LINK_ENRICH_MAX_TOTAL_CHARS", "1800") or "1800"))
ARTICLE_LINK_ENRICH_TRIGGER_CHARS = max(0, int(os.environ.get("ARTICLE_LINK_ENRICH_TRIGGER_CHARS", "2000") or "2000"))
# Интервал опроса RSS (мин). 1–2 = почти реальное время
POLL_INTERVAL_MINUTES = int(os.environ.get("POLL_INTERVAL_MINUTES", "2") or "2")
# ---------------------------------------------------------------------------
# Digest: отбор ключевых новостей + backfill + compact + weekly
# ---------------------------------------------------------------------------
DIGEST_KEY_SELECTION_ENABLED = _env_bool("DIGEST_KEY_SELECTION_ENABLED", True)
DIGEST_KEY_MAX_ITEMS = max(3, min(200, _env_int("DIGEST_KEY_MAX_ITEMS", 48)))
DIGEST_EN_RU_PARITY_ENABLED = _env_bool("DIGEST_EN_RU_PARITY_ENABLED", True)
DIGEST_MAX_POST_CHARS = max(1200, min(4096, _env_int("DIGEST_MAX_POST_CHARS", 3900)))
DIGEST_MAX_ITEMS_PER_CATEGORY = max(1, min(10, _env_int("DIGEST_MAX_ITEMS_PER_CATEGORY", 3)))
DIGEST_MIN_ITEMS_TARGET = max(3, min(30, _env_int("DIGEST_MIN_ITEMS_TARGET", 10)))
DIGEST_INCLUDE_ALL_EVENTS = _env_bool("DIGEST_INCLUDE_ALL_EVENTS", False)
DIGEST_COMPACT_SECTIONS_ENABLED = _env_bool("DIGEST_COMPACT_SECTIONS_ENABLED", True)
DIGEST_DROP_TO_FIT_ENABLED = _env_bool("DIGEST_DROP_TO_FIT_ENABLED", False)
DIGEST_OPENAI_MODEL = (os.environ.get("DIGEST_OPENAI_MODEL") or OPENAI_MODEL or "gpt-4o-mini").strip() or "gpt-4o-mini"
DIGEST_COMPACT_MAX_EVENTS_PER_SECTION = max(2, min(24, _env_int("DIGEST_COMPACT_MAX_EVENTS_PER_SECTION", 8)))
DIGEST_COMPACT_MAX_RELEASE_VERSIONS = max(2, min(20, _env_int("DIGEST_COMPACT_MAX_RELEASE_VERSIONS", 4)))
DIGEST_COMPACT_MAX_LINE_CHARS = max(240, min(1400, _env_int("DIGEST_COMPACT_MAX_LINE_CHARS", 360)))
DIGEST_COMPACT_MIN_SIGNAL_SCORE = max(-10.0, min(20.0, _env_float("DIGEST_COMPACT_MIN_SIGNAL_SCORE", 1.2)))
DIGEST_DISTINCT_ENABLED = _env_bool("DIGEST_DISTINCT_ENABLED", True)
DIGEST_DISTINCT_LLM_MIN_ITEMS = max(10, min(400, _env_int("DIGEST_DISTINCT_LLM_MIN_ITEMS", 30)))
DIGEST_DISTINCT_LLM_MAX_ITEMS = max(20, min(500, _env_int("DIGEST_DISTINCT_LLM_MAX_ITEMS", 140)))
DIGEST_DISTINCT_MAX_KEEP = max(10, min(300, _env_int("DIGEST_DISTINCT_MAX_KEEP", 120)))
_DIGEST_OVERFLOW_STRATEGY_RAW = (os.environ.get("DIGEST_OVERFLOW_STRATEGY") or "impact_first").strip().lower()
if _DIGEST_OVERFLOW_STRATEGY_RAW not in {"impact_first", "category_balance", "hybrid"}:
    _DIGEST_OVERFLOW_STRATEGY_RAW = "impact_first"
DIGEST_OVERFLOW_STRATEGY = _DIGEST_OVERFLOW_STRATEGY_RAW
DIGEST_INCLUDE_ALL_FIRST = _env_bool("DIGEST_INCLUDE_ALL_FIRST", True)
DIGEST_MAX_VISIBLE_CHARS = max(1200, min(4096, _env_int("DIGEST_MAX_VISIBLE_CHARS", 2048)))
_DIGEST_DROP_MODE_RAW = (os.environ.get("DIGEST_DROP_MODE") or "global_impact").strip().lower()
DIGEST_DROP_MODE = _DIGEST_DROP_MODE_RAW or "global_impact"
DIGEST_MAX_LLM_CALLS = max(0, min(20, _env_int("DIGEST_MAX_LLM_CALLS", 1)))
DIGEST_FORCE_PAST_TENSE = _env_bool("DIGEST_FORCE_PAST_TENSE", True)
# Digest cover images (URL/file_id/local path): EN for EN digest, RU for RU digest.
DIGEST_IMAGE_EN = _env_first("DIGEST_IMAGE_EN", default="")
DIGEST_IMAGE_RU = _env_first("DIGEST_IMAGE_RU", "DIGGST_IMAGE_RU", "DIGGEST_IMAGE_RU", default="")
DIGEST_WEEKLY_CHANNEL_ENABLED = _env_bool("DIGEST_WEEKLY_CHANNEL_ENABLED", False)
DIGEST_WEEKLY_DM_ENABLED = _env_bool("DIGEST_WEEKLY_DM_ENABLED", True)
DIGEST_WEEKLY_DM_HOUR_MSK = max(0, min(23, _env_int("DIGEST_WEEKLY_DM_HOUR_MSK", 0)))
DIGEST_WEEKLY_DM_MINUTE_MSK = max(0, min(59, _env_int("DIGEST_WEEKLY_DM_MINUTE_MSK", 0)))
DIGEST_WEEKLY_MODERATION_ENABLED = _env_bool("DIGEST_WEEKLY_MODERATION_ENABLED", True)
DIGEST_WEEKLY_MODERATION_CHAT_ID = (os.environ.get("DIGEST_WEEKLY_MODERATION_CHAT_ID") or MOD_CHAT_ID or "").strip()
DIGEST_WEEKLY_MODERATION_HOUR_MSK = max(0, min(23, _env_int("DIGEST_WEEKLY_MODERATION_HOUR_MSK", 0)))
DIGEST_WEEKLY_MODERATION_MINUTE_MSK = max(0, min(59, _env_int("DIGEST_WEEKLY_MODERATION_MINUTE_MSK", 10)))
DIGEST_WEEKLY_MISFIRE_GRACE_SECONDS = max(60, min(172800, _env_int("DIGEST_WEEKLY_MISFIRE_GRACE_SECONDS", 21600)))
DIGEST_BACKFILL_CHANNEL_EN = (os.environ.get("DIGEST_BACKFILL_CHANNEL_EN") or "").strip().lstrip("@")
DIGEST_BACKFILL_CHANNEL_RU = (os.environ.get("DIGEST_BACKFILL_CHANNEL_RU") or "").strip().lstrip("@")
DIGEST_BACKFILL_MAX_PAGES = max(1, min(500, _env_int("DIGEST_BACKFILL_MAX_PAGES", 80)))

# HuggingFace Papers: команды /lasthug* и weekly рубрика Papers to Watch.
HF_PAPERS_CACHE_TTL_SECONDS = max(60, _env_int("HF_PAPERS_CACHE_TTL_SECONDS", 1200))
HF_PAPERS_TIMEOUT_SECONDS = max(5, _env_int("HF_PAPERS_TIMEOUT_SECONDS", 15))
HF_PAPERS_DEFAULT_LIMIT = max(1, min(50, _env_int("HF_PAPERS_DEFAULT_LIMIT", 5)))
HF_PAPERS_MAX_LOOKBACK_DAYS = max(1, min(60, _env_int("HF_PAPERS_MAX_LOOKBACK_DAYS", 14)))
HF_PAPERS_WEEKLY_ENABLED = _env_bool("HF_PAPERS_WEEKLY_ENABLED", True)
HF_PAPERS_WEEKLY_HOUR_UTC = max(0, min(23, _env_int("HF_PAPERS_WEEKLY_HOUR_UTC", 1)))
HF_PAPERS_WEEKLY_MINUTE_UTC = max(0, min(59, _env_int("HF_PAPERS_WEEKLY_MINUTE_UTC", 10)))
HF_PAPERS_WEEKLY_CHANNEL_CHAT_ID = (
    os.environ.get("HF_PAPERS_WEEKLY_CHANNEL_CHAT_ID") or READY_CHAT_ID or ""
).strip()
HF_PAPERS_WEEKLY_MAX_ITEMS = max(3, min(8, _env_int("HF_PAPERS_WEEKLY_MAX_ITEMS", 4)))
# Latest HF Papers -> moderation queue schedule (Wednesday midday, Moscow time)
HF_PAPERS_MODERATION_ENABLED = _env_bool("HF_PAPERS_MODERATION_ENABLED", True)
# Python weekday: Monday=0 ... Sunday=6; Wednesday default => 2
HF_PAPERS_MODERATION_WEEKDAY_MSK = max(0, min(6, _env_int("HF_PAPERS_MODERATION_WEEKDAY_MSK", 2)))
HF_PAPERS_MODERATION_HOUR_MSK = max(0, min(23, _env_int("HF_PAPERS_MODERATION_HOUR_MSK", 13)))
HF_PAPERS_MODERATION_MINUTE_MSK = max(0, min(59, _env_int("HF_PAPERS_MODERATION_MINUTE_MSK", 0)))
HF_PAPERS_MODERATION_CHAT_ID = (os.environ.get("HF_PAPERS_MODERATION_CHAT_ID") or MOD_CHAT_ID or "").strip()
HF_PAPERS_MODERATION_ITEMS = max(3, min(20, _env_int("HF_PAPERS_MODERATION_ITEMS", 5)))
HF_PAPERS_MODERATION_REPEAT_WINDOW_DAYS = max(1, min(365, _env_int("HF_PAPERS_MODERATION_REPEAT_WINDOW_DAYS", 28)))

# X autoposting: replicate EN channel posts to X account.
X_AUTOPUBLISH_ENABLED = _env_bool("X_AUTOPUBLISH_ENABLED", False)
X_AUTOPUBLISH_DRY_RUN = _env_bool("X_AUTOPUBLISH_DRY_RUN", False)
# Лимиты (легко менять через env):
# - обычные посты из канала: X_AUTOPUBLISH_MAX_REGULAR_PER_DAY (по умолчанию 3)
# - еженедельный дайджест: X_AUTOPUBLISH_MAX_DIGEST_PER_DAY (1 = до 1 в день, 0 = отключить)
# - Papers to Watch: X_AUTOPUBLISH_MAX_HF_PER_DAY (1 = до 1 в день, 0 = отключить)
_X_MAX_REGULAR_RAW = _env_int("X_AUTOPUBLISH_MAX_REGULAR_PER_DAY", 0)
X_AUTOPUBLISH_MAX_REGULAR_PER_DAY = (
    _X_MAX_REGULAR_RAW if _X_MAX_REGULAR_RAW > 0
    else max(1, _env_int("X_AUTOPUBLISH_MAX_POSTS_PER_DAY", 3))
)
X_AUTOPUBLISH_MAX_DIGEST_PER_DAY = max(0, _env_int("X_AUTOPUBLISH_MAX_DIGEST_PER_DAY", 1))
X_AUTOPUBLISH_MAX_HF_PER_DAY = max(0, _env_int("X_AUTOPUBLISH_MAX_HF_PER_DAY", 1))
X_AUTOPUBLISH_MAX_POSTS_PER_DAY = X_AUTOPUBLISH_MAX_REGULAR_PER_DAY  # backward compat
X_AUTOPUBLISH_SOURCE_CHAT_ID = (os.environ.get("X_AUTOPUBLISH_SOURCE_CHAT_ID") or READY_CHAT_ID or "").strip()
X_AUTOPUBLISH_SOURCE_CHAT_IDS = _parse_chat_ids_set(
    os.environ.get("X_AUTOPUBLISH_SOURCE_CHAT_IDS", "")
)
if X_AUTOPUBLISH_SOURCE_CHAT_ID:
    X_AUTOPUBLISH_SOURCE_CHAT_IDS.add(X_AUTOPUBLISH_SOURCE_CHAT_ID)
X_API_BASE_URL = (os.environ.get("X_API_BASE_URL") or "https://api.x.com").strip() or "https://api.x.com"
X_OAUTH2_TOKEN_URL = (
    os.environ.get("X_OAUTH2_TOKEN_URL") or f"{X_API_BASE_URL.rstrip('/')}/2/oauth2/token"
).strip()
X_CLIENT_ID = (os.environ.get("X_CLIENT_ID") or "").strip()
X_CLIENT_SECRET = (os.environ.get("X_CLIENT_SECRET") or "").strip()
X_ACCESS_TOKEN = (os.environ.get("X_ACCESS_TOKEN") or "").strip()
X_REFRESH_TOKEN = (os.environ.get("X_REFRESH_TOKEN") or "").strip()
X_OAUTH1_CONSUMER_KEY = (os.environ.get("X_OAUTH1_CONSUMER_KEY") or "").strip()
X_OAUTH1_CONSUMER_SECRET = (os.environ.get("X_OAUTH1_CONSUMER_SECRET") or "").strip()
X_OAUTH1_ACCESS_TOKEN = (os.environ.get("X_OAUTH1_ACCESS_TOKEN") or "").strip()
X_OAUTH1_ACCESS_TOKEN_SECRET = (os.environ.get("X_OAUTH1_ACCESS_TOKEN_SECRET") or "").strip()
X_REQUEST_TIMEOUT_SECONDS = max(5, _env_int("X_REQUEST_TIMEOUT_SECONDS", 20))
X_HASHTAG_AB_ENABLED = _env_bool("X_HASHTAG_AB_ENABLED", False)
X_HASHTAG_AB_RATIO = max(0.0, min(1.0, _env_float("X_HASHTAG_AB_RATIO", 0.3)))
X_HASHTAG_RULES = _parse_x_hashtag_rules(
    os.environ.get(
        "X_HASHTAG_RULES",
        (
            "openai|chatgpt|gpt=#OpenAI,"
            "anthropic|claude=#Anthropic,"
            "gemini|google ai=#Gemini,"
            "meta ai|llama=#Llama,"
            "mistral=#MistralAI,"
            "sora=#Sora,"
            "runway=#Runway"
        ),
    )
)
X_MENTION_ENABLED = _env_bool("X_MENTION_ENABLED", True)
X_MENTION_MIN_ALIAS_CHARS = max(4, min(32, _env_int("X_MENTION_MIN_ALIAS_CHARS", 5)))
X_IDENTITY_BOOTSTRAP_ENABLED = _env_bool("X_IDENTITY_BOOTSTRAP_ENABLED", True)
X_AB_REPORT_DEFAULT_DAYS = max(1, min(90, _env_int("X_AB_REPORT_DEFAULT_DAYS", 7)))
X_AUTOPUBLISH_ALERT_ENABLED = _env_bool("X_AUTOPUBLISH_ALERT_ENABLED", False)
X_AUTOPUBLISH_ALERT_WINDOW_MINUTES = max(5, _env_int("X_AUTOPUBLISH_ALERT_WINDOW_MINUTES", 20))
X_AUTOPUBLISH_ALERT_CHECK_INTERVAL_MINUTES = max(1, _env_int("X_AUTOPUBLISH_ALERT_CHECK_INTERVAL_MINUTES", 5))
X_AUTOPUBLISH_ALERT_LOOKBACK_DAYS = max(1, min(60, _env_int("X_AUTOPUBLISH_ALERT_LOOKBACK_DAYS", 14)))
# Weekly digest -> X thread (EN channel only). 1 = включить, 0 = отключить.
X_AUTOPUBLISH_DIGEST_THREAD_ENABLED = _env_bool("X_AUTOPUBLISH_DIGEST_THREAD_ENABLED", True)
X_AUTOPUBLISH_DIGEST_THREAD_DAYS = max(1, min(30, _env_int("X_AUTOPUBLISH_DIGEST_THREAD_DAYS", 7)))
X_AUTOPUBLISH_DIGEST_THREAD_MAX_ITEMS = max(3, min(30, _env_int("X_AUTOPUBLISH_DIGEST_THREAD_MAX_ITEMS", 12)))
# Papers to Watch (HF highlights) -> X thread. 1 = включить, 0 = отключить.
X_AUTOPUBLISH_HF_THREAD_ENABLED = _env_bool("X_AUTOPUBLISH_HF_THREAD_ENABLED", True)
X_AUTOPUBLISH_HF_THREAD_MAX_ITEMS = max(2, min(20, _env_int("X_AUTOPUBLISH_HF_THREAD_MAX_ITEMS", 8)))
# GitHub releases source (owner/repo list).
GITHUB_API_TOKEN = (os.environ.get("GITHUB_API_TOKEN") or os.environ.get("GITHUB_TOKEN") or "").strip()
GITHUB_RELEASES_FETCH_LIMIT = max(1, min(20, _env_int("GITHUB_RELEASES_FETCH_LIMIT", 6)))
GITHUB_RELEASES_INCLUDE_PRERELEASE = _env_bool("GITHUB_RELEASES_INCLUDE_PRERELEASE", False)
# Optional: route GitHub EN/RU posts to a separate chat (for safe testing).
GITHUB_READY_CHAT_ID = (os.environ.get("GITHUB_READY_CHAT_ID") or "").strip()
GITHUB_READY_CHAT_ID_RU = (os.environ.get("GITHUB_READY_CHAT_ID_RU") or "").strip()
# Optional: route Awesome GitHub EN posts to a separate chat.
GITHUB_AWESOME_READY_CHAT_ID = (os.environ.get("GITHUB_AWESOME_READY_CHAT_ID") or "").strip()
# Hugging Face hub org activity source.
HF_HUB_ENABLED = _env_bool("HF_HUB_ENABLED", True)
HF_HUB_FETCH_LIMIT = max(1, min(30, _env_int("HF_HUB_FETCH_LIMIT", 8)))
HF_HUB_API_TOKEN = (
    (os.environ.get("HF_HUB_API_TOKEN") or "").strip()
    or (os.environ.get("HUGGINGFACE_API_TOKEN") or "").strip()
)


# ---------------------------------------------------------------------------
# Data directory & file paths
# ---------------------------------------------------------------------------
def _default_local_data_dir() -> Path:
    return Path(__file__).resolve().parent / "data"


def _resolve_dir(var_name: str, fallback: Path) -> Path:
    raw = (os.environ.get(var_name) or "").strip()
    candidate = Path(raw) if raw else fallback
    try:
        candidate.mkdir(parents=True, exist_ok=True)
        return candidate
    except Exception as e:
        try:
            fallback.mkdir(parents=True, exist_ok=True)
            logger.warning(
                "config: %s=%s недоступен (%s), используем fallback %s",
                var_name,
                candidate,
                e,
                fallback,
            )
            return fallback
        except Exception as e2:
            logger.warning(
                "config: %s=%s недоступен (%s), fallback %s тоже недоступен (%s)",
                var_name,
                candidate,
                e,
                fallback,
                e2,
            )
            return candidate


DATA_DIR = _resolve_dir("DATA_DIR", _default_local_data_dir())
RUNTIME_DATA_DIR = _resolve_dir("RUNTIME_DATA_DIR", DATA_DIR)
HEARTBEAT_PATH = RUNTIME_DATA_DIR / "heartbeat"
STORAGE_PATH = DATA_DIR / "rss_moderation.json"
PUBLISHED_POSTS_PATH = DATA_DIR / "published_posts.json"
PUBLISHED_POSTS_MAX_AGE_DAYS = 60
MAX_SEEN_KEYS = 1000
MAX_AGE_DAYS = 30
# Срок хранения pending-кандидатов (очистка исторического мусора).
PENDING_MAX_AGE_DAYS = max(1, int(os.environ.get("PENDING_MAX_AGE_DAYS", "14") or "14"))
PENDING_MAX_ITEMS = max(100, int(os.environ.get("PENDING_MAX_ITEMS", "2000") or "2000"))
# В модерацию (X, Website parser, Reddit) — только посты не старше N дней
MODERATION_MAX_AGE_DAYS = int(os.environ.get("MODERATION_MAX_AGE_DAYS", "3") or "3")
# За один запуск job_moderation_poll — не более N новых кандидатов в чат (чтобы не слать сотни при первом прогоне)
MODERATION_MAX_PER_RUN = int(os.environ.get("MODERATION_MAX_PER_RUN", "20") or "20")
# В автопостинг (Releasebot + RSS Websites) — только посты не старше N дней (на старте не заливать старый бэклог)
AUTOPUBLISH_MAX_AGE_DAYS = int(os.environ.get("AUTOPUBLISH_MAX_AGE_DAYS", "1") or "1")
# За один запуск job_rss_poll — не более N автопостов в канал, чтобы после простоя/рестарта
# не заливать ленту длинным recovery-burst из одного окна.
AUTOPUBLISH_MAX_PER_RUN = max(1, _env_int("AUTOPUBLISH_MAX_PER_RUN", 2))
# Автопостинг из AI Feed Relay Websites (rss.app) можно выключить отдельно, оставив source в ручных /lastwb командах.
WEBSITES_RSS_AUTOPUBLISH_ENABLED = _env_bool("WEBSITES_RSS_AUTOPUBLISH_ENABLED", True)
# Строгая проверка даты публикации из первоисточника (HTML/meta/JSON-LD) для авто-пайплайна Websites RSS.
SOURCE_DATE_CHECK_ENABLED = _env_bool("SOURCE_DATE_CHECK_ENABLED", True)
SOURCE_DATE_CHECK_TIMEOUT_SECONDS = max(3, _env_int("SOURCE_DATE_CHECK_TIMEOUT_SECONDS", 10))
SOURCE_DATE_CHECK_CACHE_TTL_SECONDS = max(60, _env_int("SOURCE_DATE_CHECK_CACHE_TTL_SECONDS", 21600))
SOURCE_DATE_CHECK_MISS_TTL_SECONDS = max(30, _env_int("SOURCE_DATE_CHECK_MISS_TTL_SECONDS", 1800))
# Ограничение source-date проверок для каждого Websites RSS фида за один прогон (чтобы scheduler не залипал на сотнях ссылок).
WEBSITES_SOURCE_DATE_MAX_PER_FEED = max(1, _env_int("WEBSITES_SOURCE_DATE_MAX_PER_FEED", 6))
# Safe mode для Website parser в автопостинге:
# включается отдельно, только по allowlist, с жёстким age-window и лимитом за прогон.
PARSER_AUTOPUBLISH_ENABLED = _env_bool("PARSER_AUTOPUBLISH_ENABLED", False)
PARSER_AUTOPUBLISH_MAX_PER_RUN = max(0, _env_int("PARSER_AUTOPUBLISH_MAX_PER_RUN", 3))
PARSER_AUTOPUBLISH_MAX_AGE_HOURS = max(1, _env_int("PARSER_AUTOPUBLISH_MAX_AGE_HOURS", 24))
PARSER_AUTOPUBLISH_ALLOWLIST = _parse_csv_tokens(
    os.environ.get("PARSER_AUTOPUBLISH_ALLOWLIST", "")
)
# Строгая валидация source-date для parser safe-mode:
# lastmod/url_path/empty требуют подтверждения даты из страницы.
PARSER_SOURCE_DATE_STRICT = _env_bool("PARSER_SOURCE_DATE_STRICT", True)
# Budget source-date проверок в одном прогоне parser safe-mode (чтобы не блокировать scheduler на шумных sitemap).
PARSER_SOURCE_DATE_MAX_CHECKS_TOTAL = max(10, _env_int("PARSER_SOURCE_DATE_MAX_CHECKS_TOTAL", 250))
PARSER_SOURCE_DATE_MAX_CHECKS_PER_SOURCE = max(5, _env_int("PARSER_SOURCE_DATE_MAX_CHECKS_PER_SOURCE", 40))
# Когда * в allowlist: items из «дополнительных» источников (не в явном списке) идут в модерацию, не в автопост.
PARSER_EXTRA_TO_MOD_ENABLED = _env_bool("PARSER_EXTRA_TO_MOD_ENABLED", False)
# Pre-fetch кэш: парсинг выносится в отдельный job, poll читает из кэша — без очереди и без потери тиков.
AUTO_PUBLISH_CACHE_ENABLED = _env_bool("AUTO_PUBLISH_CACHE_ENABLED", True)
# Если ingest-кэши пусты/просрочены, poll может один раз за cooldown сходить в прямой fetch,
# чтобы не молчать часами из-за застрявшего ingestion-контура.
AUTO_PUBLISH_CACHE_FALLBACK_ENABLED = _env_bool("AUTO_PUBLISH_CACHE_FALLBACK_ENABLED", True)
AUTO_PUBLISH_CACHE_FALLBACK_COOLDOWN_SECONDS = max(
    30,
    _env_int("AUTO_PUBLISH_CACHE_FALLBACK_COOLDOWN_SECONDS", 300),
)
# Макс. возраст кэша (сек): если старше — poll делает прямой fetch.
AUTO_PUBLISH_CACHE_MAX_AGE_SECONDS = max(60, _env_int("AUTO_PUBLISH_CACHE_MAX_AGE_SECONDS", 300))
# Ingestion v2: отдельные контуры источников с собственными интервалами/таймаутами.
INGEST_RSSAPP_INTERVAL_MINUTES = max(
    1,
    _env_int("INGEST_RSSAPP_INTERVAL_MINUTES", POLL_INTERVAL_MINUTES),
)
INGEST_GITHUB_INTERVAL_MINUTES = max(
    1,
    _env_int("INGEST_GITHUB_INTERVAL_MINUTES", max(3, POLL_INTERVAL_MINUTES)),
)
INGEST_HF_INTERVAL_MINUTES = max(
    1,
    _env_int("INGEST_HF_INTERVAL_MINUTES", max(3, POLL_INTERVAL_MINUTES)),
)
INGEST_WEBSITES_PARSER_INTERVAL_MINUTES = max(
    1,
    _env_int("INGEST_WEBSITES_PARSER_INTERVAL_MINUTES", 5),
)
INGEST_TIMEOUT_RSSAPP_SECONDS = max(10, _env_int("INGEST_TIMEOUT_RSSAPP_SECONDS", 120))
INGEST_TIMEOUT_GITHUB_SECONDS = max(10, _env_int("INGEST_TIMEOUT_GITHUB_SECONDS", 120))
INGEST_TIMEOUT_HF_SECONDS = max(10, _env_int("INGEST_TIMEOUT_HF_SECONDS", 120))
INGEST_TIMEOUT_WEBSITES_PARSER_SECONDS = max(
    20,
    _env_int("INGEST_TIMEOUT_WEBSITES_PARSER_SECONDS", 300),
)
INGEST_SEMAPHORE_RSSAPP = max(1, _env_int("INGEST_SEMAPHORE_RSSAPP", 1))
INGEST_SEMAPHORE_GITHUB = max(1, _env_int("INGEST_SEMAPHORE_GITHUB", 1))
INGEST_SEMAPHORE_HF = max(1, _env_int("INGEST_SEMAPHORE_HF", 1))
INGEST_SEMAPHORE_WEBSITES_PARSER = max(1, _env_int("INGEST_SEMAPHORE_WEBSITES_PARSER", 1))
# Допуск по возрасту кэша в poll: stale кэш используем, но помечаем как stale в статистике.
INGEST_CACHE_STALE_SECONDS = max(60, _env_int("INGEST_CACHE_STALE_SECONDS", 1800))
# Fast lane: после ingest можно сразу триггерить publish poll, не дожидаясь следующего интервала.
INGEST_TRIGGER_AUTOPUBLISH_ENABLED = _env_bool("INGEST_TRIGGER_AUTOPUBLISH_ENABLED", True)
INGEST_TRIGGER_AUTOPUBLISH_MIN_INTERVAL_SECONDS = max(
    0,
    _env_int("INGEST_TRIGGER_AUTOPUBLISH_MIN_INTERVAL_SECONDS", 20),
)
INGEST_TRIGGER_AUTOPUBLISH_SOURCES = _parse_csv_tokens(
    os.environ.get("INGEST_TRIGGER_AUTOPUBLISH_SOURCES", "rssapp,github,hf,websites_parser")
)
PIPELINE_WATCHDOG_ENABLED = _env_bool("PIPELINE_WATCHDOG_ENABLED", True)
PIPELINE_WATCHDOG_ALERT_CHAT_ID = (
    os.environ.get("PIPELINE_WATCHDOG_ALERT_CHAT_ID") or ""
).strip() or QUALITY_REPORT_CHAT_ID
PIPELINE_WATCHDOG_CHECK_INTERVAL_MINUTES = max(
    1,
    _env_int("PIPELINE_WATCHDOG_CHECK_INTERVAL_MINUTES", 5),
)
PIPELINE_WATCHDOG_ALERT_COOLDOWN_MINUTES = max(
    5,
    _env_int("PIPELINE_WATCHDOG_ALERT_COOLDOWN_MINUTES", 30),
)
PIPELINE_WATCHDOG_PUBLISH_SILENCE_MINUTES = max(
    30,
    _env_int("PIPELINE_WATCHDOG_PUBLISH_SILENCE_MINUTES", 90),
)
PIPELINE_WATCHDOG_INGEST_STALE_MINUTES = max(
    15,
    _env_int(
        "PIPELINE_WATCHDOG_INGEST_STALE_MINUTES",
        max(30, int(INGEST_CACHE_STALE_SECONDS // 60)),
    ),
)
# Кастомный эмодзи (лобстер). Анимация работает только если у владельца бота есть Telegram Premium.
CUSTOM_EMOJI_ID = "5397772549511717747"
# Автопост: перемешивать кандидаты по источникам (round-robin), чтобы не шли пачки из одного домена.
AUTO_SOURCE_MIX_ENABLED = _env_bool("AUTO_SOURCE_MIX_ENABLED", True)
# Требовать наличие медиа (фото/видео) в автопостинге.
# Если медиа отсутствует даже после OG-enrichment, пост уходит в модерацию, а не в канал.
AUTO_PUBLISH_REQUIRE_MEDIA = _env_bool("AUTO_PUBLISH_REQUIRE_MEDIA", False)
# Защита от «заливки» при добавлении нового parser-source:
# в первый прогон новые источники seed-ятся (existing items помечаются seen), без мгновенного автопоста.
PARSER_AUTOPUBLISH_SEED_NEW_SOURCES = _env_bool("PARSER_AUTOPUBLISH_SEED_NEW_SOURCES", False)
# Короткое анти-дублирование по теме (поверх link-dedupe и semantic/model gate):
# блокирует очень похожие заголовки в коротком окне, направляя их в модерацию.
TOPIC_DUPLICATE_GUARD_ENABLED = _env_bool("TOPIC_DUPLICATE_GUARD_ENABLED", True)
TOPIC_DUPLICATE_WINDOW_MINUTES = max(10, _env_int("TOPIC_DUPLICATE_WINDOW_MINUTES", 240))
# Расширенное окно для anchor-дублей (slug/event anchors), чтобы ловить "официальный анонс -> пересказ в медиа"
# на следующий день. Не может быть меньше базового topic-окна.
TOPIC_DUPLICATE_ANCHOR_WINDOW_MINUTES = max(
    TOPIC_DUPLICATE_WINDOW_MINUTES,
    _env_int("TOPIC_DUPLICATE_ANCHOR_WINDOW_MINUTES", 2880),
)
TOPIC_DUPLICATE_JACCARD_MIN = max(
    0.30,
    min(0.95, _env_float("TOPIC_DUPLICATE_JACCARD_MIN", 0.58)),
)
TOPIC_DUPLICATE_MIN_SHARED_TOKENS = max(
    3,
    _env_int("TOPIC_DUPLICATE_MIN_SHARED_TOKENS", 6),
)
TOPIC_DUPLICATE_RELAXED_ENABLED = _env_bool("TOPIC_DUPLICATE_RELAXED_ENABLED", True)
TOPIC_DUPLICATE_RELAXED_MIN_SHARED_TOKENS = max(
    2,
    _env_int("TOPIC_DUPLICATE_RELAXED_MIN_SHARED_TOKENS", 4),
)
TOPIC_DUPLICATE_RELAXED_MIN_JACCARD = max(
    0.08,
    min(0.60, _env_float("TOPIC_DUPLICATE_RELAXED_MIN_JACCARD", 0.16)),
)
TOPIC_DUPLICATE_MAX_HISTORY_ITEMS = max(
    20,
    _env_int("TOPIC_DUPLICATE_MAX_HISTORY_ITEMS", 300),
)
# Контекстный redirect в посте на более раннее упоминание той же темы.
POST_REDIRECT_ENABLED = _env_bool("POST_REDIRECT_ENABLED", True)
POST_REDIRECT_WINDOW_HOURS = max(24, _env_int("POST_REDIRECT_WINDOW_HOURS", 72))
POST_REDIRECT_MIN_SHARED_TOKENS = max(2, _env_int("POST_REDIRECT_MIN_SHARED_TOKENS", 5))
POST_REDIRECT_MIN_JACCARD = max(
    0.05,
    min(0.90, _env_float("POST_REDIRECT_MIN_JACCARD", 0.30)),
)
POST_REDIRECT_MIN_ANCHOR_SHARED = max(1, _env_int("POST_REDIRECT_MIN_ANCHOR_SHARED", 3))

# Website parser: отбрасывать посты старше N дней (по pub_date из sitemap). Без даты — отбрасываем.
PARSER_MAX_AGE_DAYS = max(1, int(os.environ.get("PARSER_MAX_AGE_DAYS", "14") or "14"))
# Website parser: источники хранятся в parser_sources.txt (редактируются через /parser_add, /parser_remove).
# При первом запуске бот создаёт parser_sources.txt с набором дефолтных источников (adapters + sitemap).
# Новостные RSS (VentureBeat AI, Synced, Marktechpost, Last Week in AI) добавляй через rss.app в WEBSITES_RSS_URL.
PARSER_SOURCES_FILE = DATA_DIR / "parser_sources.txt"
WEBSITE_PARSER_LABEL = "Website parser"
# GitHub releases: список репозиториев (owner/repo) хранится в github_repos.json.
GITHUB_REPOS_FILE = DATA_DIR / "github_repos.json"
GITHUB_RELEASES_LABEL = "GitHub Releases"
# Awesome GitHub: отдельный список репозиториев (owner/repo).
AWESOME_GITHUB_REPOS_FILE = DATA_DIR / "awesome_github_repos.json"
AWESOME_GITHUB_LABEL = "Awesome GitHub"
# Hugging Face hub orgs: список организаций (slug) хранится в hf_hub_orgs.json.
HF_HUB_ORGS_FILE = DATA_DIR / "hf_hub_orgs.json"
HF_HUB_LABEL = "Hugging Face Updates"

# X (Twitter): список аккаунтов (usernames). Парсинг через Nitter RSS или rssapp.
X_SOURCES_FILE = DATA_DIR / "x_sources.json"
X_LABEL = (os.environ.get("X_LABEL") or "X Feed").strip() or "X Feed"
# X_RSSAPP_ENABLED: True = использовать RSS_URL_X (rssapp). False = свой парсер (Nitter RSS по x_sources).
X_RSSAPP_ENABLED = _env_bool("X_RSSAPP_ENABLED", True)
# X_RSSAPP_AUTOPUBLISH_ENABLED: True = включать X rssapp в автопостинг; False = только модерация (/lastx + job_moderation_poll).
X_RSSAPP_AUTOPUBLISH_ENABLED = _env_bool("X_RSSAPP_AUTOPUBLISH_ENABLED", False)
# Когда X_RSSAPP_ENABLED=1: опционально подмешивать быстрый Nitter-поток к rssapp (для меньшей задержки).
X_RSSAPP_MERGE_NITTER_ENABLED = _env_bool("X_RSSAPP_MERGE_NITTER_ENABLED", False)
# X auto quality guard:
# - только посты с медиа,
# - только high-signal темы (release/lifehack/research/резкие statement),
# - блок "book praise / reading list" шума.
X_AUTOPUBLISH_REQUIRE_MEDIA = _env_bool("X_AUTOPUBLISH_REQUIRE_MEDIA", True)
X_AUTOPUBLISH_REQUIRE_STRONG_SIGNAL = _env_bool("X_AUTOPUBLISH_REQUIRE_STRONG_SIGNAL", True)
X_AUTOPUBLISH_BLOCK_BOOKISH = _env_bool("X_AUTOPUBLISH_BLOCK_BOOKISH", True)
# Базовый URL Nitter (для своего парсера): https://nitter.net или self-hosted.
_NITTER_BASE_SINGLE = (os.environ.get("NITTER_BASE_URL") or "").strip().rstrip("/")
# Дополнительно можно задать несколько mirror-URL через запятую.
NITTER_BASE_URLS = [u.rstrip("/") for u in _parse_feed_urls(os.environ.get("NITTER_BASE_URLS", ""), _NITTER_BASE_SINGLE)]
NITTER_BASE_URL = NITTER_BASE_URLS[0] if NITTER_BASE_URLS else ""
NITTER_FETCH_WORKERS = max(1, _env_int("NITTER_FETCH_WORKERS", 8))
NITTER_TIMEOUT_SECONDS = max(3, _env_int("NITTER_TIMEOUT_SECONDS", 10))
NITTER_ACCOUNT_MAX_ITEMS = max(1, _env_int("NITTER_ACCOUNT_MAX_ITEMS", 8))
# WEBSITES_RSS_ENABLED: True = использовать WEBSITES_RSS_URL (rssapp). False = только Website parser (adapters/sitemap).
WEBSITES_RSS_ENABLED = _env_bool("WEBSITES_RSS_ENABLED", True)

# Reddit: список источников (subreddit + sort hot/top). Добавление по ссылке: /reddit_add https://www.reddit.com/r/OpenAI/hot/
REDDIT_SOURCES_FILE = DATA_DIR / "reddit_sources.json"
REDDIT_LABEL = "Reddit"
# В модерацию — только посты с минимум N upvotes и M комментариев (0 = не фильтровать по этому полю)
REDDIT_MIN_UPVOTES = int(os.environ.get("REDDIT_MIN_UPVOTES", "200") or "200")
REDDIT_MIN_COMMENTS = int(os.environ.get("REDDIT_MIN_COMMENTS", "10") or "10")
# Окно возраста для Reddit в модерации (дни). Нужен больший горизонт, чтобы посты успели набрать engagement.
REDDIT_MODERATION_MAX_AGE_DAYS = int(os.environ.get("REDDIT_MODERATION_MAX_AGE_DAYS", "10") or "10")
# Если источник top/day, использовать это окно по умолчанию для хайповых постов (week/month/year/all).
REDDIT_TOP_TIME_WINDOW = (os.environ.get("REDDIT_TOP_TIME_WINDOW") or "week").strip().lower() or "week"
if REDDIT_TOP_TIME_WINDOW not in {"hour", "day", "week", "month", "year", "all"}:
    REDDIT_TOP_TIME_WINDOW = "week"
# Если Reddit .json недоступен (403), fallback: возвращать RSS top-посты вместо пустого результата.
REDDIT_JSON_FAIL_OPEN = _env_bool("REDDIT_JSON_FAIL_OPEN", True)
REDDIT_RSS_FALLBACK_MAX_ITEMS = int(os.environ.get("REDDIT_RSS_FALLBACK_MAX_ITEMS", "30") or "30")
# Fallback по метрикам Reddit: если .json недоступен, пробуем достать число комментариев через post/.rss.
REDDIT_COMMENT_RSS_FALLBACK_ENABLED = _env_bool("REDDIT_COMMENT_RSS_FALLBACK_ENABLED", True)
REDDIT_COMMENT_RSS_CHECK_LIMIT = int(os.environ.get("REDDIT_COMMENT_RSS_CHECK_LIMIT", "20") or "20")
REDDIT_COMMENT_RSS_DELAY_SECONDS = float(
    os.environ.get("REDDIT_COMMENT_RSS_DELAY_SECONDS", "0.2") or "0.2"
)
# RSS rate-limit защита: пауза между источниками + retry/backoff при 429/5xx.
REDDIT_RSS_REQUEST_DELAY_SECONDS = float(
    os.environ.get("REDDIT_RSS_REQUEST_DELAY_SECONDS", "0.3") or "0.3"
)
REDDIT_RSS_RETRY_ATTEMPTS = int(os.environ.get("REDDIT_RSS_RETRY_ATTEMPTS", "4") or "4")
REDDIT_RSS_RETRY_BACKOFF_SECONDS = float(
    os.environ.get("REDDIT_RSS_RETRY_BACKOFF_SECONDS", "1.5") or "1.5"
)
# Быстрый отказ при 429: не тратить retries, если Reddit уже душит лимитами.
REDDIT_RSS_FAST_FAIL_ON_429 = _env_bool("REDDIT_RSS_FAST_FAIL_ON_429", False)
# TTL кэша Reddit-кандидатов (сек). 0 = кэш выключен.
REDDIT_CACHE_TTL_SECONDS = max(0, _env_int("REDDIT_CACHE_TTL_SECONDS", 0))
# Попытка локально собрать Reddit-видео со звуком (v.redd.it) через ffmpeg.
REDDIT_VIDEO_MUX_ENABLED = _env_bool("REDDIT_VIDEO_MUX_ENABLED", True)
REDDIT_VIDEO_MUX_TIMEOUT_SECONDS = max(8, _env_int("REDDIT_VIDEO_MUX_TIMEOUT_SECONDS", 45))
REDDIT_VIDEO_MAX_DOWNLOAD_MB = max(5, _env_int("REDDIT_VIDEO_MAX_DOWNLOAD_MB", 120))
# X/Twitter video download via yt-dlp (for posts with amplify_video_thumb / ext_tw_video_thumb).
X_VIDEO_DOWNLOAD_ENABLED = _env_bool("X_VIDEO_DOWNLOAD_ENABLED", True)
X_VIDEO_DOWNLOAD_TIMEOUT_SECONDS = max(10, _env_int("X_VIDEO_DOWNLOAD_TIMEOUT_SECONDS", 60))
X_VIDEO_MAX_DOWNLOAD_MB = max(5, _env_int("X_VIDEO_MAX_DOWNLOAD_MB", 100))
if REDDIT_RSS_REQUEST_DELAY_SECONDS < 0:
    REDDIT_RSS_REQUEST_DELAY_SECONDS = 0.0
if REDDIT_RSS_RETRY_ATTEMPTS < 1:
    REDDIT_RSS_RETRY_ATTEMPTS = 1
if REDDIT_RSS_RETRY_BACKOFF_SECONDS < 0:
    REDDIT_RSS_RETRY_BACKOFF_SECONDS = 0.0
if REDDIT_COMMENT_RSS_CHECK_LIMIT < 0:
    REDDIT_COMMENT_RSS_CHECK_LIMIT = 0
if REDDIT_COMMENT_RSS_DELAY_SECONDS < 0:
    REDDIT_COMMENT_RSS_DELAY_SECONDS = 0.0
# Опционально: HTTP(S) прокси для всех запросов к Reddit (RSS + .json). Если с сервера Reddit даёт 403 — задай прокси с жилым IP, например REDDIT_PROXY=http://user:pass@host:port
REDDIT_PROXY = (os.environ.get("REDDIT_PROXY") or "").strip() or None
_DEF_PARSER_LINE = (
    "blog_google\n"
    "openai_news\n"
    "claude_release_notes\n"
    "openai_codex_changelog\n"
    "time_ai_feed\n"
    "wsj_ai_feed\n"
    "https://www.anthropic.com/sitemap.xml||/news\n"
    "https://www.anthropic.com/sitemap.xml||/research\n"
    "hf_blog_feed"
)
_GITHUB_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_HF_ORG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
_HF_RESERVED_PATHS = {
    "models",
    "datasets",
    "spaces",
    "tasks",
    "collections",
    "blog",
    "docs",
    "api",
    "join",
    "pricing",
    "enterprise",
    "new",
}


# ---------------------------------------------------------------------------
# Generic JSON source CRUD
# ---------------------------------------------------------------------------
class _JsonSourceStore:
    """Reusable read/get/save for JSON source lists (github repos, hf orgs, x usernames, etc.)."""

    def __init__(
        self,
        *,
        file_path: Path,
        json_key: str,
        entry_key: str,
        normalizer,
        env_var: str = "",
    ):
        self._file_path = file_path
        self._json_key = json_key
        self._entry_key = entry_key
        self._normalizer = normalizer
        self._env_var = env_var

    def _read_raw(self) -> list:
        if self._file_path.exists():
            try:
                data = json.loads(self._file_path.read_text(encoding="utf-8"))
                if isinstance(data, list):
                    return data
                if isinstance(data, dict):
                    items = data.get(self._json_key)
                    if isinstance(items, list):
                        return items
            except Exception as e:
                logger.warning("config: не удалось прочитать %s: %s", self._file_path, e)
        raw_env = (os.environ.get(self._env_var) or "").strip() if self._env_var else ""
        if not raw_env:
            return []
        return [token.strip() for token in raw_env.replace("\n", ",").split(",") if token.strip()]

    def get(self) -> list:
        out: list = []
        seen: set = set()
        for entry in self._read_raw():
            raw = ""
            if isinstance(entry, dict):
                raw = (entry.get(self._entry_key) or "").strip()
            else:
                raw = str(entry).strip()
            normalized = self._normalizer(raw)
            if not normalized or normalized.lower() in seen:
                continue
            seen.add(normalized.lower())
            out.append({self._entry_key: normalized})
        return out

    def save(self, items: list) -> None:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        normalized: list = []
        seen: set = set()
        for entry in items or []:
            raw = ""
            if isinstance(entry, dict):
                raw = (entry.get(self._entry_key) or "").strip()
            else:
                raw = str(entry).strip()
            val = self._normalizer(raw)
            if not val or val.lower() in seen:
                continue
            seen.add(val.lower())
            normalized.append({self._entry_key: val})
        self._file_path.write_text(
            json.dumps({self._json_key: normalized}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )


# ---------------------------------------------------------------------------
# Source CRUD: parser, github, awesome-github, hf, reddit, x
# ---------------------------------------------------------------------------
def _read_parser_sources_raw() -> str:
    if PARSER_SOURCES_FILE.exists():
        try:
            return PARSER_SOURCES_FILE.read_text(encoding="utf-8").strip()
        except Exception as e:
            logger.warning("config: не удалось прочитать %s: %s", PARSER_SOURCES_FILE, e)
    return os.environ.get("PARSER_SOURCES", "blog_google").strip()


def _normalize_github_repo_token(token: str) -> str:
    raw = (token or "").strip()
    if not raw:
        return ""
    if raw.startswith(("http://", "https://")):
        try:
            p = urlparse(raw)
            host = (p.netloc or "").strip().lower()
            if host not in {"github.com", "www.github.com"}:
                return ""
            parts = [part.strip() for part in (p.path or "").split("/") if part.strip()]
            if len(parts) < 2:
                return ""
            raw = f"{parts[0]}/{parts[1]}"
        except Exception as e:
            logger.warning("config: не удалось распарсить github repo URL %r: %s", raw[:140], e)
            return ""
    raw = raw.strip().strip("/")
    if raw.endswith(".git"):
        raw = raw[:-4]
    if raw.count("/") != 1:
        return ""
    owner, repo = raw.split("/", 1)
    owner = owner.strip()
    repo = repo.strip()
    out = f"{owner}/{repo}" if owner and repo else ""
    if out and _GITHUB_REPO_RE.match(out):
        return out
    return ""


def normalize_hf_org_token(token: str) -> str:
    raw = (token or "").strip()
    if not raw:
        return ""
    if raw.startswith(("http://", "https://")):
        try:
            p = urlparse(raw)
            host = (p.netloc or "").strip().lower()
            if host not in {"huggingface.co", "www.huggingface.co"}:
                return ""
            parts = [part.strip() for part in (p.path or "").split("/") if part.strip()]
            if not parts:
                return ""
            first = (parts[0] or "").strip()
            first_l = first.lower()
            if first_l in {"organizations", "orgs"}:
                raw = (parts[1] if len(parts) > 1 else "").strip()
            elif first_l in _HF_RESERVED_PATHS:
                return ""
            else:
                raw = first
        except Exception as e:
            logger.warning("config: не удалось распарсить hf org URL %r: %s", raw[:140], e)
            return ""
    raw = raw.strip().strip("/").lstrip("@")
    if not raw:
        return ""
    return raw if _HF_ORG_RE.match(raw) else ""


def _read_github_repos_raw() -> list:
    if GITHUB_REPOS_FILE.exists():
        try:
            data = json.loads(GITHUB_REPOS_FILE.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return data
            if isinstance(data, dict):
                repos = data.get("repos")
                if isinstance(repos, list):
                    return repos
        except Exception as e:
            logger.warning("config: не удалось прочитать %s: %s", GITHUB_REPOS_FILE, e)
    raw_env = (os.environ.get("GITHUB_REPOS") or "").strip()
    if not raw_env:
        return []
    return [token.strip() for token in raw_env.replace("\n", ",").split(",") if token.strip()]


def get_github_repos() -> list:
    """Список GitHub репозиториев: [{"repo": "owner/repo"}]."""
    out = []
    seen = set()
    for entry in _read_github_repos_raw():
        repo_raw = ""
        if isinstance(entry, dict):
            repo_raw = (entry.get("repo") or "").strip()
        else:
            repo_raw = str(entry).strip()
        repo = _normalize_github_repo_token(repo_raw)
        if not repo or repo.lower() in seen:
            continue
        seen.add(repo.lower())
        out.append({"repo": repo})
    return out


def save_github_repos(repos: list) -> None:
    """Сохранить список GitHub репозиториев owner/repo в файл."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    normalized = []
    seen = set()
    for entry in repos or []:
        repo_raw = ""
        if isinstance(entry, dict):
            repo_raw = (entry.get("repo") or "").strip()
        else:
            repo_raw = str(entry).strip()
        repo = _normalize_github_repo_token(repo_raw)
        if not repo or repo.lower() in seen:
            continue
        seen.add(repo.lower())
        normalized.append({"repo": repo})
    GITHUB_REPOS_FILE.write_text(
        json.dumps({"repos": normalized}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def _read_awesome_github_repos_raw() -> list:
    if AWESOME_GITHUB_REPOS_FILE.exists():
        try:
            data = json.loads(AWESOME_GITHUB_REPOS_FILE.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return data
            if isinstance(data, dict):
                repos = data.get("repos")
                if isinstance(repos, list):
                    return repos
        except Exception as e:
            logger.warning("config: не удалось прочитать %s: %s", AWESOME_GITHUB_REPOS_FILE, e)
    raw_env = (os.environ.get("AWESOME_GITHUB_REPOS") or "").strip()
    if not raw_env:
        return []
    return [token.strip() for token in raw_env.replace("\n", ",").split(",") if token.strip()]


def get_awesome_github_repos() -> list:
    """Список Awesome GitHub репозиториев: [{"repo": "owner/repo"}]."""
    out = []
    seen = set()
    for entry in _read_awesome_github_repos_raw():
        repo_raw = ""
        if isinstance(entry, dict):
            repo_raw = (entry.get("repo") or "").strip()
        else:
            repo_raw = str(entry).strip()
        repo = _normalize_github_repo_token(repo_raw)
        if not repo or repo.lower() in seen:
            continue
        seen.add(repo.lower())
        out.append({"repo": repo})
    return out


def save_awesome_github_repos(repos: list) -> None:
    """Сохранить список Awesome GitHub репозиториев owner/repo в файл."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    normalized = []
    seen = set()
    for entry in repos or []:
        repo_raw = ""
        if isinstance(entry, dict):
            repo_raw = (entry.get("repo") or "").strip()
        else:
            repo_raw = str(entry).strip()
        repo = _normalize_github_repo_token(repo_raw)
        if not repo or repo.lower() in seen:
            continue
        seen.add(repo.lower())
        normalized.append({"repo": repo})
    AWESOME_GITHUB_REPOS_FILE.write_text(
        json.dumps({"repos": normalized}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def _read_hf_hub_orgs_raw() -> list:
    if HF_HUB_ORGS_FILE.exists():
        try:
            data = json.loads(HF_HUB_ORGS_FILE.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return data
            if isinstance(data, dict):
                orgs = data.get("orgs")
                if isinstance(orgs, list):
                    return orgs
        except Exception as e:
            logger.warning("config: не удалось прочитать %s: %s", HF_HUB_ORGS_FILE, e)
    raw_env = (os.environ.get("HF_HUB_ORGS") or "").strip()
    if not raw_env:
        return []
    return [token.strip() for token in raw_env.replace("\n", ",").split(",") if token.strip()]


def get_hf_hub_orgs() -> list:
    """Список HF организаций: [{\"org\": \"Qwen\"}, ...]."""
    out = []
    seen = set()
    for entry in _read_hf_hub_orgs_raw():
        org_raw = ""
        if isinstance(entry, dict):
            org_raw = (entry.get("org") or "").strip()
        else:
            org_raw = str(entry).strip()
        org = normalize_hf_org_token(org_raw)
        if not org or org.lower() in seen:
            continue
        seen.add(org.lower())
        out.append({"org": org})
    return out


def save_hf_hub_orgs(orgs: list) -> None:
    """Сохранить список HF организаций в файл."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    normalized = []
    seen = set()
    for entry in orgs or []:
        org_raw = ""
        if isinstance(entry, dict):
            org_raw = (entry.get("org") or "").strip()
        else:
            org_raw = str(entry).strip()
        org = normalize_hf_org_token(org_raw)
        if not org or org.lower() in seen:
            continue
        seen.add(org.lower())
        normalized.append({"org": org})
    HF_HUB_ORGS_FILE.write_text(
        json.dumps({"orgs": normalized}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


_PARSER_SPECIAL_SOURCE_MARKERS = {
    "blog_google": "https://blog.google/innovation-and-ai/",
    "openai_news": "parser:openai_news",
    "qwen_news": "https://qwen.ai/api/page_config?code=news.news-list",
    "claude_release_notes": "parser:claude_release_notes",
    "openai_codex_changelog": "parser:openai_codex_changelog",
    "time_ai_feed": "parser:time_ai_feed",
    "wsj_ai_feed": "parser:wsj_ai_feed",
    "lesswrong_feed": "parser:lesswrong_feed",
    "cnbc_ai_feed": "parser:cnbc_ai_feed",
    "techcrunch_ai_feed": "parser:techcrunch_ai_feed",
    "ai_news_feed": "parser:ai_news_feed",
    "the_decoder_feed": "parser:the_decoder_feed",
    "hf_blog_feed": "parser:hf_blog_feed",
    "midjourney_updates_feed": "parser:midjourney_updates_feed",
    "windsurf_blog_feed": "parser:windsurf_blog_feed",
    "stability_news_feed": "parser:stability_news_feed",
    "aws_ml_blog_feed": "parser:aws_ml_blog_feed",
    "azure_ai_blog_feed": "parser:azure_ai_blog_feed",
    "microsoft_source_feed": "parser:microsoft_source_feed",
    "replit_blog_feed": "parser:replit_blog_feed",
    "github_blog_feed": "parser:github_blog_feed",
}

_PARSER_LEGACY_SITEMAP_ALIASES = {
    ("https://developers.openai.com/codex/changelog", ""): "openai_codex_changelog",
    ("https://time.com/tag/ai", ""): "time_ai_feed",
    ("https://www.wsj.com/tech/ai", ""): "wsj_ai_feed",
    ("https://www.cnbc.com/ai-artificial-intelligence", ""): "cnbc_ai_feed",
    ("https://techcrunch.com/sitemap.xml", "artificial-intelligence"): "techcrunch_ai_feed",
    ("https://www.artificialintelligence-news.com/sitemap.xml", ""): "ai_news_feed",
    ("https://the-decoder.com/sitemap.xml", ""): "the_decoder_feed",
    ("https://huggingface.co/sitemap.xml", "/blog"): "hf_blog_feed",
    ("https://huggingface.co/sitemap-blog.xml", ""): "hf_blog_feed",
    ("https://updates.midjourney.com/sitemap.xml", ""): "midjourney_updates_feed",
    ("https://stability.ai/sitemap.xml", "/news"): "stability_news_feed",
    ("https://windsurf.com/sitemap.xml", "/blog"): "windsurf_blog_feed",
}


def _legacy_parser_alias_type(url: str, path_filter: Optional[str]) -> str:
    u = (url or "").strip().rstrip("/").lower()
    if not u:
        return ""
    pf = (path_filter or "").strip().lower()
    return _PARSER_LEGACY_SITEMAP_ALIASES.get((u, pf), "")


def parser_source_identity(source: dict) -> str:
    """Стабильный ключ источника parser для дедупа (type + url + path_filter)."""
    if not isinstance(source, dict):
        return ""
    source_type = (source.get("type") or "").strip().lower()
    if not source_type:
        return ""
    if source_type in _PARSER_SPECIAL_SOURCE_MARKERS:
        return source_type
    if source_type != "sitemap":
        return source_type
    url = (source.get("url") or "").strip().rstrip("/")
    if not url:
        return ""
    alias = _legacy_parser_alias_type(url, source.get("path_filter"))
    if alias:
        return alias
    path_filter = (source.get("path_filter") or "").strip()
    if path_filter:
        return f"sitemap:{url.lower()}||{path_filter.lower()}"
    return f"sitemap:{url.lower()}"


def dedupe_parser_sources(sources: list) -> list:
    out = []
    seen = set()
    for source in sources or []:
        if not isinstance(source, dict):
            raw = str(source or "").strip()
            if not raw:
                continue
            low = raw.lower()
            if low in _PARSER_SPECIAL_SOURCE_MARKERS:
                source = {"type": low}
            elif raw.startswith("http://") or raw.startswith("https://"):
                source = {"type": "sitemap", "url": raw, "path_filter": None}
            else:
                continue
        identity = parser_source_identity(source)
        if not identity or identity in seen:
            continue
        seen.add(identity)
        out.append(source)
    return out


def get_parser_sources() -> list:
    """Список parser-источников: adapters (tokens) + sitemap."""
    raw = _read_parser_sources_raw()
    out = []
    for line in raw.replace(",", "\n").splitlines():
        token = line.strip()
        if not token:
            continue
        if token.lower() in _PARSER_SPECIAL_SOURCE_MARKERS:
            out.append({"type": token.lower()})
        elif token.startswith("http://") or token.startswith("https://"):
            path_filter = None
            if "||" in token:
                token, path_filter = token.split("||", 1)
                token = token.strip()
                path_filter = path_filter.strip() or None
            alias = _legacy_parser_alias_type(token, path_filter)
            if alias:
                out.append({"type": alias})
            else:
                out.append({"type": "sitemap", "url": token, "path_filter": path_filter})
    return dedupe_parser_sources(out)


def save_parser_sources(sources: list) -> None:
    """Сохранить список parser-источников (tokens + sitemap URL) в файл."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    lines = []
    for s in dedupe_parser_sources(sources):
        if isinstance(s, dict):
            stype = (s.get("type") or "").strip().lower()
            if stype in _PARSER_SPECIAL_SOURCE_MARKERS:
                lines.append(stype)
            elif stype == "sitemap":
                u = (s.get("url") or "").strip()
                if u:
                    pf = s.get("path_filter")
                    lines.append(f"{u}||{pf}" if pf else u)
        else:
            lines.append(str(s).strip())
    PARSER_SOURCES_FILE.write_text("\n".join(l for l in lines if l), encoding="utf-8")


def get_parser_feed_urls() -> list:
    """Все feed_url постов из парсеров (для отображения как Website parser)."""
    urls = list(_PARSER_SPECIAL_SOURCE_MARKERS.values())
    for s in get_parser_sources():
        marker = _PARSER_SPECIAL_SOURCE_MARKERS.get((s.get("type") or "").strip().lower())
        if marker:
            urls.append(marker)
            continue
        if s.get("type") == "sitemap" and s.get("url"):
            urls.append((s["url"] or "").strip())
    # Стабильный порядок + удаление дублей
    out = []
    seen = set()
    for u in urls:
        key = (u or "").strip().rstrip("/")
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(u)
    return out


def _is_website_parser_source(url: str) -> bool:
    if not url:
        return False
    u = (url or "").strip().rstrip("/")
    for base in get_parser_feed_urls():
        base = (base or "").strip().rstrip("/")
        if u == base or u.startswith(base + "/") or base.startswith(u + "/"):
            return True
    return False


def get_reddit_sources() -> list:
    """Список источников Reddit: [{"subreddit": "OpenAI", "sort": "hot"}, {"subreddit": "OpenAI", "sort": "top", "t": "day"}]."""
    if not REDDIT_SOURCES_FILE.exists():
        return []
    try:
        data = json.loads(REDDIT_SOURCES_FILE.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return data
        return data.get("sources", data.get("items", []))
    except Exception as e:
        logger.warning("config: не удалось прочитать %s: %s", REDDIT_SOURCES_FILE, e)
        return []


def save_reddit_sources(sources: list) -> None:
    """Сохранить список источников Reddit (dict с subreddit, sort, t)."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    REDDIT_SOURCES_FILE.write_text(
        json.dumps({"sources": sources}, ensure_ascii=False, indent=0),
        encoding="utf-8",
    )


def _read_x_sources_raw() -> list:
    """Сырой список username'ов X."""
    if not X_SOURCES_FILE.exists():
        return []
    try:
        data = json.loads(X_SOURCES_FILE.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return data
        usernames = data.get("usernames", data.get("sources", []))
        if isinstance(usernames, list):
            return [u.get("username", u) if isinstance(u, dict) else str(u) for u in usernames]
    except Exception as e:
        logger.warning("config: не удалось прочитать %s: %s", X_SOURCES_FILE, e)
    return []


def normalize_x_username(raw: str) -> str:
    """Извлечь username из @username или x.com/username."""
    s = (raw or "").strip().strip("/").lstrip("@")
    if not s:
        return ""
    if "x.com/" in s.lower() or "twitter.com/" in s.lower():
        try:
            p = urlparse(s if s.startswith("http") else f"https://{s}")
            parts = [x for x in (p.path or "").split("/") if x.strip()]
            if parts:
                return parts[0].strip()
        except Exception:
            pass
    return s


def get_x_sources() -> list:
    """Список username'ов X для парсера: [{"username": "sama"}, ...]."""
    out = []
    seen = set()
    for entry in _read_x_sources_raw():
        raw = (entry.get("username", entry) if isinstance(entry, dict) else str(entry)).strip()
        username = normalize_x_username(raw)
        if not username or username.lower() in seen:
            continue
        seen.add(username.lower())
        out.append({"username": username})
    return out


def save_x_sources(sources: list) -> None:
    """Сохранить список X аккаунтов."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    normalized = []
    seen = set()
    for entry in sources or []:
        raw = (entry.get("username", entry) if isinstance(entry, dict) else str(entry)).strip()
        username = normalize_x_username(raw)
        if not username or username.lower() in seen:
            continue
        seen.add(username.lower())
        normalized.append({"username": username})
    X_SOURCES_FILE.write_text(
        json.dumps({"usernames": [u["username"] for u in normalized]}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def get_feed_source_name(url: str) -> str:
    if not url:
        return "—"
    u = (url or "").strip()
    if u.startswith("reddit_memes:"):
        raw = (u.split(":", 1)[1] if ":" in u else "").strip()
        parts = [p for p in raw.split(":") if p]
        subreddit = (parts[0] if parts else "").strip()
        if subreddit:
            return f"Memes (r/{subreddit})"
        return "Memes"
    if u.startswith("github_awesome:"):
        repo = (u.split(":", 1)[1] if ":" in u else "").strip().strip("/")
        if repo:
            return f"{AWESOME_GITHUB_LABEL} ({repo})"
        return AWESOME_GITHUB_LABEL
    if u.startswith("github:"):
        repo = (u.split(":", 1)[1] if ":" in u else "").strip().strip("/")
        if repo:
            return f"{GITHUB_RELEASES_LABEL} ({repo})"
        return GITHUB_RELEASES_LABEL
    if u.startswith("hf:"):
        org = (u.split(":", 1)[1] if ":" in u else "").strip().strip("/")
        if org:
            return f"{HF_HUB_LABEL} ({org})"
        return HF_HUB_LABEL
    if u.startswith("reddit:") or ("reddit.com" in u and "/r/" in u):
        return REDDIT_LABEL
    if _is_website_parser_source(url):
        return WEBSITE_PARSER_LABEL
    u = (url or "").strip()
    if "releasebot.io" in u.lower():
        return "Releasebot"
    if RSS_URL_X and (u == RSS_URL_X or u.startswith(RSS_URL_X.split("?")[0])):
        return X_LABEL
    if u.startswith("x:"):
        parts = u.split(":")
        uname = (parts[-1] if parts else "").strip()
        return f"{X_LABEL} (@{uname})" if uname else X_LABEL
    if "/nitter" in u.lower() and "/rss" in u.lower():
        try:
            parts = [p for p in (urlparse(u).path or "").split("/") if p and p != "rss"]
            if parts:
                return f"{X_LABEL} (@{parts[0]})"
        except Exception:
            pass
        return X_LABEL
    for websites_url in WEBSITES_RSS_URLS:
        if websites_url and (u == websites_url or u.startswith(websites_url.split("?")[0])):
            return "Websites RSS"
    try:
        host = urlparse(url).netloc or ""
        if host:
            return host
    except Exception as e:
        logger.warning("config: не удалось распарсить source url %r: %s", (url or "")[:140], e)
    return (url or "")[:50]


# ---------------------------------------------------------------------------
# Convenience stores (use existing get_*/save_* functions, or store.get()/store.save() directly)
# ---------------------------------------------------------------------------
_github_store = _JsonSourceStore(
    file_path=GITHUB_REPOS_FILE, json_key="repos", entry_key="repo",
    normalizer=_normalize_github_repo_token, env_var="GITHUB_REPOS",
)
_awesome_github_store = _JsonSourceStore(
    file_path=AWESOME_GITHUB_REPOS_FILE, json_key="repos", entry_key="repo",
    normalizer=_normalize_github_repo_token, env_var="AWESOME_GITHUB_REPOS",
)
_hf_hub_store = _JsonSourceStore(
    file_path=HF_HUB_ORGS_FILE, json_key="orgs", entry_key="org",
    normalizer=normalize_hf_org_token, env_var="HF_HUB_ORGS",
)


# ---------------------------------------------------------------------------
# Admin / Permissions
# ---------------------------------------------------------------------------
def _admin_ids() -> list[int]:
    raw = os.environ.get("ADMIN_IDS", "").strip()
    if not raw:
        return []
    out = []
    for s in raw.replace("，", ",").split(","):
        s = s.strip()
        if s.isdigit():
            out.append(int(s))
    return out


ADMIN_IDS = _admin_ids()


def validate_config() -> list[str]:
    """Validate critical configuration at startup. Returns list of warnings (empty = OK)."""
    warnings: list[str] = []
    if not BOT_TOKEN:
        warnings.append("BOT_TOKEN is not set — bot cannot start")
    if not MOD_CHAT_ID:
        warnings.append("MOD_CHAT_ID is not set — moderation will not work")
    if not OPENAI_API_KEY:
        warnings.append("OPENAI_API_KEY is not set — LLM features disabled")
    if not RSS_URL and RELEASEBOT_ENABLED:
        warnings.append("RSS_URL is empty but RELEASEBOT_ENABLED=true — Releasebot feed will be skipped")
    if not RSS_URL_X and X_RSSAPP_ENABLED:
        warnings.append("RSS_URL_X is empty but X_RSSAPP_ENABLED=true — X rssapp feed will be skipped")
    if not WEBSITES_RSS_URL and WEBSITES_RSS_ENABLED:
        warnings.append("WEBSITES_RSS_URL is empty but WEBSITES_RSS_ENABLED=true — Websites RSS feed will be skipped")
    if X_AUTOPUBLISH_ENABLED and not (X_ACCESS_TOKEN or X_OAUTH1_ACCESS_TOKEN):
        warnings.append("X_AUTOPUBLISH_ENABLED=true but no X credentials set")
    if RU_TELEGRAPH_REWRITE_ENABLED and not TELEGRAPH_ACCESS_TOKEN:
        warnings.append("RU_TELEGRAPH_REWRITE_ENABLED=true but TELEGRAPH_ACCESS_TOKEN is empty")
    if not DATA_DIR.exists():
        warnings.append(f"DATA_DIR={DATA_DIR} does not exist")
    if not RUNTIME_DATA_DIR.exists():
        warnings.append(f"RUNTIME_DATA_DIR={RUNTIME_DATA_DIR} does not exist")
    return warnings
