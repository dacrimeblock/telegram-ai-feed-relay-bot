# -*- coding: utf-8 -*-
"""Парсер X (Twitter): Nitter RSS по списку аккаунтов."""

from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import re
import logging
from typing import List, Tuple
from urllib.parse import urlsplit, urlunsplit

from config import (
    NITTER_ACCOUNT_MAX_ITEMS,
    NITTER_BASE_URL,
    NITTER_BASE_URLS,
    NITTER_FETCH_WORKERS,
    NITTER_TIMEOUT_SECONDS,
    get_x_sources,
)
from rss import FEED_USER_AGENT, RssItem, fetch_feed_with_headers

logger = logging.getLogger("rss-mod-bot")
X_FEED_URL_PREFIX = "x:"
_NITTER_STATUS_PATH_RE = re.compile(r"^/([A-Za-z0-9_]+)/status/(\d+)(?:/|$)", flags=re.I)
_X_STATUS_PATH_RE = re.compile(r"^/([A-Za-z0-9_]+)/status/(\d+)(?:/|$)", flags=re.I)
_EXTERNAL_URL_RE = re.compile(r'https?://[^\s<>"\')\]]+')
_X_INTERNAL_HOSTS = {"x.com", "twitter.com", "t.co", "nitter.net", "pbs.twimg.com", "pic.twitter.com"}
_X_CONTENT_URL_RE = re.compile(r"https?://\S+")
_X_CONTENT_WS_RE = re.compile(r"\s+")


def _x_content_fingerprint(title: str, description: str) -> str:
    """Fingerprint контента X-поста для отсечения дублей в тредах (реплаи с одинаковым цитируемым текстом)."""
    raw = f"{(title or '').strip()} {(description or '').strip()}"
    raw = _X_CONTENT_URL_RE.sub("", raw)
    raw = _X_CONTENT_WS_RE.sub(" ", raw).strip().lower()
    if len(raw) < 10:
        return ""
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def extract_thread_source_links(description: str) -> list[str]:
    """Извлечь внешние (не X/Twitter) ссылки из описания поста — для thread following."""
    if not (description or "").strip():
        return []
    urls = _EXTERNAL_URL_RE.findall(description)
    external = []
    seen = set()
    for raw in urls:
        url = raw.rstrip(".,;:!?)>")
        try:
            host = (urlsplit(url).netloc or "").lower()
            if host.startswith("www."):
                host = host[4:]
        except Exception:
            continue
        if host in _X_INTERNAL_HOSTS or host.endswith(".nitter.net") or host.startswith("nitter."):
            continue
        if url not in seen:
            seen.add(url)
            external.append(url)
    return external


def _nitter_base_urls() -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for raw in list(NITTER_BASE_URLS or []) + [NITTER_BASE_URL]:
        base = (raw or "").strip().rstrip("/")
        if not base or base in seen:
            continue
        seen.add(base)
        out.append(base)
    return out


def _fetch_user_feed_with_mirrors(username: str, bases: list[str]) -> Tuple[str, list[RssItem]]:
    headers = {"User-Agent": FEED_USER_AGENT}
    for base in bases:
        url = f"{base}/{username}/rss"
        items = fetch_feed_with_headers(
            url,
            headers=headers,
            timeout=max(3, int(NITTER_TIMEOUT_SECONDS)),
        )
        if items:
            limit = max(1, int(NITTER_ACCOUNT_MAX_ITEMS))
            return base, list(items[:limit])
    return "", []


def _to_public_x_status_url(url: str) -> str:
    raw = (url or "").strip()
    if not raw:
        return raw
    try:
        p = urlsplit(raw)
    except Exception:
        return raw
    host = (p.netloc or "").strip().lower()
    if host.startswith("www."):
        host = host[4:]
    path = (p.path or "").strip()
    if not path:
        return raw

    m = _NITTER_STATUS_PATH_RE.match(path)
    if m and (host == "nitter.net" or host.startswith("nitter.") or host.endswith(".nitter.net")):
        user = (m.group(1) or "").strip()
        sid = (m.group(2) or "").strip()
        if user and sid:
            return f"https://x.com/{user}/status/{sid}"

    m = _X_STATUS_PATH_RE.match(path)
    if m and host in {"x.com", "twitter.com", "mobile.twitter.com"}:
        user = (m.group(1) or "").strip()
        sid = (m.group(2) or "").strip()
        if user and sid:
            return f"https://x.com/{user}/status/{sid}"
    if host in {"twitter.com", "mobile.twitter.com"}:
        return urlunsplit((p.scheme or "https", "x.com", p.path, "", ""))
    return raw


def get_all_x_items() -> List[RssItem]:
    """
    Посты из X через Nitter RSS (по одному фиду на аккаунт, с mirror-failover).
    Требует NITTER_BASE_URL или NITTER_BASE_URLS в .env.
    """
    bases = _nitter_base_urls()
    if not bases:
        logger.warning("X parser: NITTER_BASE_URL/S не задан. Задай в .env для парсинга X без rssapp.")
        return []

    sources = get_x_sources()
    if not sources:
        logger.warning("X parser: нет аккаунтов в x_sources.json. Добавь через /x_add.")
        return []

    by_key = {}
    usernames: list[str] = []
    for src in sources:
        username = (src.get("username") or "").strip()
        if username:
            usernames.append(username)
    if not usernames:
        return []

    workers = min(max(1, int(NITTER_FETCH_WORKERS)), len(usernames))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {
            pool.submit(_fetch_user_feed_with_mirrors, username, bases): username
            for username in usernames
        }
        for future in as_completed(futures):
            username = futures[future]
            try:
                base_used, items = future.result()
            except Exception as e:
                logger.warning("X parser: @%s — %s", username, e)
                continue
            feed_url = f"{X_FEED_URL_PREFIX}nitter:{username}"
            for item in items or []:
                i = _with_x_feed_url(item, feed_url)
                if i.dedupe_key not in by_key:
                    by_key[i.dedupe_key] = i
            if items:
                if base_used:
                    logger.info("X parser: @%s — %s постов (%s)", username, len(items), base_used)
                else:
                    logger.info("X parser: @%s — %s постов", username, len(items))

    # Secondary content-based dedup: отсечение репостов и дублей-реплаев в тредах.
    # При коллизии fingerprint оставляем пост с более ранней pub_date (первоисточник).
    content_seen: dict[str, str] = {}  # fp -> dedupe_key победителя
    deduped: dict[str, RssItem] = {}
    for dk, item in by_key.items():
        fp = _x_content_fingerprint(item.title, item.description)
        if fp and fp in content_seen:
            prev_dk = content_seen[fp]
            prev_item = deduped.get(prev_dk)
            if prev_item and (item.pub_date or "") < (prev_item.pub_date or ""):
                logger.info(
                    "X parser: content-dedup replace %s → %s (earlier pub_date)",
                    prev_dk, dk,
                )
                del deduped[prev_dk]
                content_seen[fp] = dk
                deduped[dk] = item
            else:
                logger.info(
                    "X parser: content-dedup drop %s (same content as %s)",
                    dk, content_seen[fp],
                )
            continue
        if fp:
            content_seen[fp] = dk
        deduped[dk] = item

    out = list(deduped.values())
    out.sort(key=lambda x: (x.pub_date or ""), reverse=True)
    return out


def _with_x_feed_url(item: RssItem, feed_url: str) -> RssItem:
    """Клонировать item с feed_url для X. Извлекает внешние ссылки из thread."""
    public_link = _to_public_x_status_url(item.link)
    dedupe_key = item.dedupe_key
    if public_link:
        dedupe_key = public_link
    desc = item.description or ""
    source_links = extract_thread_source_links(desc)
    if source_links:
        source_suffix = " | Sources: " + " ".join(source_links[:3])
        desc = (desc + source_suffix)[:500]
    return RssItem(
        title=item.title,
        link=public_link or item.link,
        pub_date=item.pub_date,
        description=desc,
        dedupe_key=dedupe_key,
        callback_key=item.callback_key,
        pub_date_source=getattr(item, "pub_date_source", None),
        feed_url=feed_url,
        media_url=getattr(item, "media_url", None),
        media_urls=getattr(item, "media_urls", None) or [],
        video_url=getattr(item, "video_url", None),
    )
