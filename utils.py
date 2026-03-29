# -*- coding: utf-8 -*-
"""Pure utility functions: text, URL, date, async helpers. No project-specific imports."""

import asyncio
import html
import re
import unicodedata
from datetime import datetime
from typing import Optional
from urllib.parse import unquote, urlsplit, urlunsplit
from zoneinfo import ZoneInfo

from telegram import MessageEntity

logger = __import__("logging").getLogger("rss-mod-bot")

# ---------------------------------------------------------------------------
# Regex constants
# ---------------------------------------------------------------------------
_CYRILLIC_RE = re.compile(r"[А-Яа-яЁё]")
_MANUAL_NEWS_URL_RE = re.compile(r"^https?://[^\s]{8,}$", flags=re.I)
_HTML_TITLE_RE = re.compile(r"<title[^>]*>([^<]+)</title>", flags=re.I | re.DOTALL)

# ---------------------------------------------------------------------------
# Text utilities
# ---------------------------------------------------------------------------

def _esc(s: str) -> str:
    return html.escape(str(s or ""), quote=False)


def _paragraphize(text: str, max_chars_per_paragraph: int = 320) -> str:
    """Если текст длинный и без абзацев — разбить по предложениям на абзацы."""
    if not text or len(text) <= max_chars_per_paragraph:
        return text
    if "\n\n" in text:
        return text
    sentences = re.split(r"(?<=[.!?])\s+", text)
    if len(sentences) <= 1:
        return text
    chunks = []
    current = []
    current_len = 0
    for s in sentences:
        s = s.strip()
        if not s:
            continue
        if current and current_len + len(s) + 1 > max_chars_per_paragraph:
            chunks.append(" ".join(current))
            current = [s]
            current_len = len(s)
        else:
            current.append(s)
            current_len += len(s) + (1 if current else 0)
    if current:
        chunks.append(" ".join(current))
    return "\n\n".join(chunks)


def _utf16_len(s: str) -> int:
    return len((s or "").encode("utf-16-le")) // 2


def _utf16_slice(text: str, offset: int, length: int) -> str:
    if not text:
        return ""
    try:
        raw = text.encode("utf-16-le")
        start = max(0, int(offset)) * 2
        end = start + max(0, int(length)) * 2
        return raw[start:end].decode("utf-16-le", errors="ignore")
    except Exception:
        return ""


def _has_cyrillic(text: str) -> bool:
    return bool(_CYRILLIC_RE.search(text or ""))


def _html_tag_attr(tag: str, attr: str) -> str:
    m = re.search(
        rf"""\b{re.escape(attr)}\s*=\s*(['"])(.*?)\1""",
        tag or "",
        flags=re.IGNORECASE,
    )
    return (m.group(2) if m else "").strip()


def _line_index_by_utf16_offset(text: str, offset_u16: int) -> Optional[int]:
    if offset_u16 < 0:
        return None
    cur = 0
    lines = (text or "").splitlines()
    for idx, line in enumerate(lines):
        start = cur
        end = start + _utf16_len(line)
        if start <= offset_u16 <= end:
            return idx
        cur = end + 1  # "\n"
    return None


# ---------------------------------------------------------------------------
# URL utilities
# ---------------------------------------------------------------------------

def _extract_first_http_url(raw_text: str) -> str:
    text = (raw_text or "").strip()
    if not text:
        return ""
    m = _MANUAL_NEWS_URL_RE.search(text)
    if not m:
        return ""
    url = (m.group(0) or "").strip().rstrip(").,;!?'\"")
    if url.lower().startswith(("http://", "https://")):
        return url
    return ""


def _fallback_title_from_link(link: str) -> str:
    raw = (link or "").strip()
    if not raw:
        return "AI update"
    try:
        p = urlsplit(raw)
        slug = (p.path or "/").rstrip("/").split("/")[-1]
        slug = re.sub(r"\.[a-z0-9]{2,6}$", "", slug, flags=re.I)
        slug = re.sub(r"[-_]+", " ", slug).strip()
        if len(slug) >= 4:
            return slug[:180]
        host = (p.netloc or "").lower().removeprefix("www.")
        return host[:120] if host else "AI update"
    except Exception:
        return "AI update"


def _is_tg_link(url: str) -> bool:
    parsed = urlsplit((url or "").strip())
    host = (parsed.netloc or "").lower()
    return host in {"t.me", "telegram.me", "telegram.dog"}


def _host_from_link(link: str) -> str:
    raw = (link or "").strip()
    if not raw.startswith(("http://", "https://")):
        return ""
    try:
        host = (urlsplit(raw).netloc or "").lower()
    except Exception:
        return ""
    if host.startswith("www."):
        host = host[4:]
    return host


def _source_label_from_url(url: str) -> str:
    host = (urlsplit((url or "").strip()).netloc or "").lower()
    if host.startswith("www."):
        host = host[4:]
    return host or "источник"


def _normalize_feed_marker(url: str) -> str:
    raw = (url or "").strip().lower()
    if not raw:
        return ""
    try:
        p = urlsplit(raw)
        path = (p.path or "/").rstrip("/") or "/"
        return urlunsplit((p.scheme, p.netloc, path, "", ""))
    except Exception:
        return raw


# ---------------------------------------------------------------------------
# Entity utilities
# ---------------------------------------------------------------------------

def _entity_kind(entity) -> str:
    kind = str(getattr(entity, "type", "") or "").strip().lower()
    if kind:
        return kind
    name = entity.__class__.__name__.strip().lower()
    if "texturl" in name or name.endswith("text_link"):
        return "text_link"
    if name.endswith("url") or "entityurl" in name:
        return "url"
    return name


def _append_text_link_entities(
    line_text: str,
    entities: list,
    token_links: Optional[list[tuple[str, str]]],
) -> None:
    if not token_links:
        return
    used_ranges: list[tuple[int, int]] = []
    for row in token_links:
        if not isinstance(row, tuple) or len(row) != 2:
            continue
        token = (row[0] or "").strip()
        url = (row[1] or "").strip()
        if not token or not url:
            continue
        start = line_text.find(token)
        while start >= 0:
            end = start + len(token)
            overlap = any(not (end <= s or start >= e) for s, e in used_ranges)
            if not overlap:
                break
            start = line_text.find(token, start + 1)
        if start < 0:
            continue
        end = start + len(token)
        used_ranges.append((start, end))
        entities.append(
            MessageEntity(
                type=MessageEntity.TEXT_LINK,
                offset=_utf16_len(line_text[:start]),
                length=_utf16_len(token),
                url=url,
            )
        )


# ---------------------------------------------------------------------------
# Date utilities
# ---------------------------------------------------------------------------

def _pub_date_to_ts(pub_date: Optional[str]) -> float:
    """Единый парсинг даты в timestamp для корректной сортировки (ISO, только дата, RFC 2822)."""
    if not (pub_date or "").strip():
        return 0.0
    raw = (pub_date or "").strip().replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(raw)
    except Exception:
        try:
            from email.utils import parsedate_to_datetime
            dt = parsedate_to_datetime(pub_date)
        except Exception:
            return 0.0
    if getattr(dt, "tzinfo", None) is None:
        dt = dt.replace(tzinfo=ZoneInfo("UTC"))
    return dt.timestamp()


def _format_date_moscow(pub_date: str) -> str:
    """Перевести дату в московское время. pub_date — ISO, только дата или RFC 2822."""
    if not (pub_date or "").strip():
        return pub_date or "—"
    raw = (pub_date or "").strip().replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(raw)
    except Exception:
        try:
            from email.utils import parsedate_to_datetime
            dt = parsedate_to_datetime(pub_date)
        except Exception:
            return pub_date
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=ZoneInfo("UTC"))
    moscow = dt.astimezone(ZoneInfo("Europe/Moscow"))
    return moscow.strftime("%Y-%m-%d %H:%M МСК")


# ---------------------------------------------------------------------------
# Async utilities
# ---------------------------------------------------------------------------

async def _run_blocking(func, /, *args, **kwargs):
    """Выполнить блокирующую функцию в worker-thread, не блокируя event loop."""
    return await asyncio.to_thread(func, *args, **kwargs)


# ---------------------------------------------------------------------------
# Media utilities
# ---------------------------------------------------------------------------

def _extract_photo_file_id(sent_message) -> Optional[str]:
    photos = getattr(sent_message, "photo", None) or []
    if not photos:
        return None
    return getattr(photos[-1], "file_id", None)


def _extract_video_file_id(sent_message) -> Optional[str]:
    video = getattr(sent_message, "video", None)
    if not video:
        return None
    return getattr(video, "file_id", None)


# ---------------------------------------------------------------------------
# Parse argument utilities
# ---------------------------------------------------------------------------

def _parse_positive_int_arg(args: list, index: int, default: int, min_v: int, max_v: int) -> int:
    try:
        val = int(args[index])
    except (IndexError, ValueError, TypeError):
        return default
    return max(min_v, min(max_v, val))


def _parse_digest_days(args: list, default: int = 7) -> int:
    return _parse_positive_int_arg(args, 0, default, 1, 90)


def _parse_backfill_days(args: list, default: int = 3) -> int:
    return _parse_positive_int_arg(args, 0, default, 1, 120)


def _parse_backfill_mode(args: list) -> str:
    for raw in args or []:
        s = str(raw or "").strip().lower()
        if s in {"mod", "moderation"}:
            return "mod"
    return "default"


# ---------------------------------------------------------------------------
# Message split utilities
# ---------------------------------------------------------------------------

def _split_message_by_lines(text: str, max_len: int = 4090) -> list:
    if not text:
        return []
    if len(text) <= max_len:
        return [text]
    chunks = []
    lines = text.splitlines(keepends=True)
    current = []
    current_len = 0
    for line in lines:
        if current and current_len + len(line) > max_len:
            chunks.append("".join(current))
            current = [line]
            current_len = len(line)
        else:
            current.append(line)
            current_len += len(line)
    if current:
        chunks.append("".join(current))
    return [c for c in chunks if c.strip()]


def _count_digest_events(text: str) -> int:
    count = 0
    for line in (text or "").splitlines():
        line = line.strip()
        if not line:
            continue
        if re.match(r"^[•▪●◦\-\*\d\.\)\s]*\S", line):
            count += 1
    return count


def _visible_digest_len(text: str) -> int:
    out = re.sub(r"<[^>]+>", "", text or "")
    return len(out.strip())


# ---------------------------------------------------------------------------
# Misc utilities
# ---------------------------------------------------------------------------

def _x_metric_int(payload: dict, key: str) -> int:
    try:
        return int(payload.get(key) or 0)
    except Exception:
        return 0
