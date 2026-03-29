# -*- coding: utf-8 -*-
"""Парсер Reddit: hot/top по подпискам через RSS (JSON API даёт 403)."""
import copy
import logging
import time
from datetime import datetime
from email.utils import parsedate_to_datetime
from typing import List, Optional, Tuple
from urllib.parse import parse_qs, urlparse, urlsplit, urlunsplit

import feedparser
import requests

from rss import RssItem, _normalize_link_for_dedupe, parse_feed_to_items

logger = logging.getLogger("rss-mod-bot")

# old.reddit.com отдаёт RSS; с полными браузерными заголовками (в т.ч. Referer) не даёт 403
REDDIT_BASE = "https://old.reddit.com"
REDDIT_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept": "application/rss+xml, application/xml, text/xml, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://old.reddit.com/",
}
REDDIT_JSON_HEADERS = {
    **REDDIT_HEADERS,
    "Accept": "application/json",
}
# Задержка между запросами .json к постам (чтобы не ловить rate limit)
REDDIT_JSON_DELAY = 0.25
# Макс постов, для которых запрашиваем score/comments за один вызов get_all_reddit_items
REDDIT_ENGAGEMENT_CHECK_LIMIT = 60
VALID_TOP_WINDOWS = {"hour", "day", "week", "month", "year", "all"}
REDDIT_MEME_FEED_PREFIX = "reddit_memes:"
_REDDIT_DEFAULT_LANE = "main"
_REDDIT_MEMES_LANE = "memes"
_LAST_REDDIT_FILTER_STATS = {
    _REDDIT_DEFAULT_LANE: {},
    _REDDIT_MEMES_LANE: {},
}
_REDDIT_CACHE = {
    _REDDIT_DEFAULT_LANE: {"ts": 0.0, "items": [], "stats": {}},
    _REDDIT_MEMES_LANE: {"ts": 0.0, "items": [], "stats": {}},
}


def _normalize_reddit_lane(lane: Optional[str]) -> str:
    raw = (lane or _REDDIT_DEFAULT_LANE).strip().lower()
    if raw == _REDDIT_MEMES_LANE:
        return _REDDIT_MEMES_LANE
    return _REDDIT_DEFAULT_LANE


def _cache_bucket(lane: Optional[str]) -> dict:
    lane_key = _normalize_reddit_lane(lane)
    bucket = _REDDIT_CACHE.get(lane_key)
    if bucket is None:
        bucket = {"ts": 0.0, "items": [], "stats": {}}
        _REDDIT_CACHE[lane_key] = bucket
    return bucket


def _stats_bucket(lane: Optional[str]) -> dict:
    lane_key = _normalize_reddit_lane(lane)
    bucket = _LAST_REDDIT_FILTER_STATS.get(lane_key)
    if bucket is None:
        bucket = {}
        _LAST_REDDIT_FILTER_STATS[lane_key] = bucket
    return bucket


def _reddit_source_lane(src: dict) -> str:
    raw = (src.get("lane") or _REDDIT_DEFAULT_LANE).strip().lower()
    if raw == _REDDIT_MEMES_LANE:
        return _REDDIT_MEMES_LANE
    return _REDDIT_DEFAULT_LANE


def _source_thresholds(src: dict) -> tuple[int, int]:
    from config import REDDIT_MIN_COMMENTS, REDDIT_MIN_UPVOTES

    min_upvotes = src.get("min_upvotes")
    min_comments = src.get("min_comments")
    try:
        min_upvotes = int(REDDIT_MIN_UPVOTES if min_upvotes is None else min_upvotes)
    except Exception:
        min_upvotes = int(REDDIT_MIN_UPVOTES)
    try:
        min_comments = int(REDDIT_MIN_COMMENTS if min_comments is None else min_comments)
    except Exception:
        min_comments = int(REDDIT_MIN_COMMENTS)
    return max(0, min_upvotes), max(0, min_comments)


def _meme_feed_marker(subreddit: str, sort: str, t: str) -> str:
    sub = _normalize_subreddit(subreddit)
    sort_part = (sort or "hot").strip().lower() or "hot"
    t_part = (t or "day").strip().lower() or "day"
    return f"{REDDIT_MEME_FEED_PREFIX}{sub}:{sort_part}:{t_part}"


def is_reddit_meme_feed_url(feed_url: Optional[str]) -> bool:
    return (feed_url or "").strip().lower().startswith(REDDIT_MEME_FEED_PREFIX)


def is_reddit_meme_item(item: Optional[RssItem]) -> bool:
    return is_reddit_meme_feed_url(getattr(item, "feed_url", None))


def parse_reddit_url(url: str) -> Optional[dict]:
    """Из ссылки вида https://www.reddit.com/r/OpenAI/hot/ или .../top/ извлечь subreddit, sort, t."""
    if not (url or "").strip():
        return None
    url = (url or "").strip().rstrip("/")
    try:
        parsed = urlparse(url)
        path = (parsed.path or "").strip().rstrip("/")
        if not path.startswith("/r/"):
            return None
        parts = path.split("/")
        if len(parts) < 3:
            return None
        subreddit = parts[2]
        if not subreddit or subreddit.lower() == "r":
            return None
        sort = "hot"
        t = "day"
        if len(parts) >= 4:
            sort_part = (parts[3] or "").lower()
            if sort_part in ("hot", "new", "rising", "controversial"):
                sort = sort_part
            elif sort_part == "top":
                sort = "top"
                q_t = (parse_qs(parsed.query or "").get("t") or ["day"])[0].strip().lower()
                t = q_t if q_t in VALID_TOP_WINDOWS else "day"
        out = {"subreddit": subreddit, "sort": sort, "t": t}
        return out
    except Exception as e:
        logger.warning("parse_reddit_url: %s — %s", (url or "")[:80], e)
        return None


def _reddit_proxies() -> Optional[dict]:
    """Прокси для запросов к Reddit, если задан REDDIT_PROXY (жилой IP обходит 403 на .json)."""
    from config import REDDIT_PROXY
    if not REDDIT_PROXY:
        return None
    return {"http": REDDIT_PROXY, "https": REDDIT_PROXY}


def get_last_reddit_filter_stats(*, lane: str = _REDDIT_DEFAULT_LANE) -> dict:
    """Последняя статистика фильтра Reddit для отчётов/мониторинга."""
    return dict(_stats_bucket(lane))


def _set_last_reddit_filter_stats(stats: dict, *, lane: str = _REDDIT_DEFAULT_LANE) -> None:
    bucket = _stats_bucket(lane)
    bucket.clear()
    bucket.update(stats or {})


def _get_reddit_cache(ttl_seconds: int, *, lane: str = _REDDIT_DEFAULT_LANE) -> Optional[List[RssItem]]:
    items, _stats = get_cached_reddit_items(ttl_seconds=ttl_seconds, allow_stale=False, lane=lane)
    return items or None


def _set_reddit_cache(items: List[RssItem], stats: dict, *, lane: str = _REDDIT_DEFAULT_LANE) -> None:
    bucket = _cache_bucket(lane)
    bucket["ts"] = time.time()
    bucket["items"] = [copy.copy(i) for i in (items or [])]
    bucket["stats"] = dict(stats or {})


def get_cached_reddit_items(
    *,
    ttl_seconds: Optional[int] = None,
    allow_stale: bool = False,
    lane: str = _REDDIT_DEFAULT_LANE,
) -> tuple[List[RssItem], dict]:
    """Return cached Reddit items without triggering a network refresh."""
    from config import REDDIT_CACHE_TTL_SECONDS

    ttl = int(REDDIT_CACHE_TTL_SECONDS if ttl_seconds is None else ttl_seconds)
    lane_key = _normalize_reddit_lane(lane)
    bucket = _cache_bucket(lane_key)
    stamp = float(bucket.get("ts") or 0.0)
    if stamp <= 0:
        return [], {"cache_available": False, "cache_age_s": -1, "cache_fresh": False}

    age_s = int(max(0.0, time.time() - stamp))
    fresh = ttl > 0 and age_s <= ttl
    if not fresh and not allow_stale:
        return [], {"cache_available": True, "cache_age_s": age_s, "cache_fresh": False}

    items = [copy.copy(i) for i in (bucket.get("items") or [])]
    stats = dict(bucket.get("stats") or {})
    stats["cache_available"] = True
    stats["cache_age_s"] = age_s
    stats["cache_fresh"] = fresh
    stats["lane"] = lane_key
    stats["cache_stale"] = not fresh
    if fresh:
        stats["cache_hit"] = True
        _set_last_reddit_filter_stats(stats, lane=lane_key)
        logger.info("Reddit cache hit: lane=%s age_s=%d items=%d", lane_key, age_s, len(items))
    elif allow_stale:
        stats["cache_stale_fallback"] = True
        logger.info("Reddit cache stale fallback: lane=%s age_s=%d items=%d", lane_key, age_s, len(items))
    return items, stats


def _get_reddit_post_engagement(link: str) -> Tuple[Optional[int], Optional[int]]:
    """По ссылке на пост запросить .json, вернуть (score, num_comments) или (None, None) при ошибке/403."""
    if not (link or "").strip():
        return (None, None)
    url = _reddit_post_json_url(link)
    if not url:
        return (None, None)
    try:
        r = requests.get(url, headers=REDDIT_JSON_HEADERS, timeout=8, proxies=_reddit_proxies())
        if r.status_code != 200:
            logger.debug("Reddit .json status=%s url=%s", r.status_code, url[:120])
            return (None, None)
        data = r.json()
        if not isinstance(data, list) or len(data) < 1:
            return (None, None)
        children = data[0].get("data", {}).get("children", [])
        if not children:
            return (None, None)
        post_data = children[0].get("data", {})
        score = post_data.get("score")
        num_comments = post_data.get("num_comments")
        if score is not None and num_comments is not None:
            return (int(score), int(num_comments))
        return (None, None)
    except Exception as e:
        logger.debug("Reddit .json %s: %s", url[:60], e)
        return (None, None)


def _get_reddit_post_comments_rss(link: str) -> Optional[int]:
    """Fallback: оценить число комментариев через post/.rss (entries-1)."""
    raw = (link or "").strip()
    if not raw:
        return None
    try:
        url = f"{raw.rstrip('/')}/.rss"
        r = requests.get(url, headers=REDDIT_HEADERS, timeout=12, proxies=_reddit_proxies())
        if r.status_code != 200:
            return None
        feed = feedparser.parse(r.content)
        entries = list(getattr(feed, "entries", []) or [])
        if not entries:
            return 0
        # В post/.rss первый entry обычно сам пост, остальные — комментарии.
        first_link = (entries[0].get("link") or "").strip() if isinstance(entries[0], dict) else ""
        if first_link and _normalize_link_for_dedupe(first_link) == _normalize_link_for_dedupe(raw):
            return max(0, len(entries) - 1)
        return len(entries)
    except Exception:
        return None


def _normalize_subreddit(subreddit: str) -> str:
    s = (subreddit or "").strip()
    if s.lower().startswith("r/"):
        return s[2:]
    return s.lstrip("/")


def _reddit_post_json_url(link: str) -> Optional[str]:
    raw = (link or "").strip()
    if not raw:
        return None
    try:
        parsed = urlsplit(raw)
        path = (parsed.path or "").rstrip("/")
        if "/comments/" not in path:
            return None
        netloc = (parsed.netloc or "").lower()
        if netloc == "old.reddit.com":
            netloc = "www.reddit.com"
        if not path.endswith(".json"):
            path = f"{path}.json"
        scheme = parsed.scheme or "https"
        return urlunsplit((scheme, netloc, path, "", ""))
    except Exception:
        return None


def fetch_reddit_feed(subreddit: str, sort: str = "hot", t: str = "day", limit: int = 25) -> List[RssItem]:
    """Загрузить посты из сабреддита через RSS. requests + Referer обходят 403 от Reddit."""
    from config import (
        REDDIT_RSS_FAST_FAIL_ON_429,
        REDDIT_RSS_RETRY_ATTEMPTS,
        REDDIT_RSS_RETRY_BACKOFF_SECONDS,
    )

    if not subreddit:
        return []
    subreddit = _normalize_subreddit(subreddit)
    rss_url = f"{REDDIT_BASE}/r/{subreddit}/{sort}/.rss"
    if sort == "top":
        rss_url += f"?t={t}"
    attempts = max(1, int(REDDIT_RSS_RETRY_ATTEMPTS))
    backoff_base = max(0.0, float(REDDIT_RSS_RETRY_BACKOFF_SECONDS))
    for attempt in range(1, attempts + 1):
        try:
            r = requests.get(rss_url, headers=REDDIT_HEADERS, timeout=15, proxies=_reddit_proxies())
            if r.status_code == 429 and REDDIT_RSS_FAST_FAIL_ON_429:
                logger.warning(
                    "Reddit RSS %s/%s: status=429 fast-fail enabled",
                    subreddit,
                    sort,
                )
                return []
            if r.status_code == 429 and attempt < attempts:
                sleep_for = backoff_base * (2 ** (attempt - 1))
                logger.warning(
                    "Reddit RSS %s/%s: status=429 retry %d/%d in %.1fs",
                    subreddit,
                    sort,
                    attempt,
                    attempts,
                    sleep_for,
                )
                if sleep_for > 0:
                    time.sleep(sleep_for)
                continue
            r.raise_for_status()
            feed = feedparser.parse(r.content)
            if getattr(feed, "bozo", False):
                logger.warning("Reddit RSS %s/%s: bozo %s", subreddit, sort, getattr(feed, "bozo_exception", ""))
            items = parse_feed_to_items(feed, rss_url)
            return items[:limit] if items else []
        except Exception as e:
            status_code = getattr(getattr(e, "response", None), "status_code", None)
            if status_code == 429 and REDDIT_RSS_FAST_FAIL_ON_429:
                logger.warning(
                    "Reddit RSS %s/%s: status=429 fast-fail enabled",
                    subreddit,
                    sort,
                )
                return []
            retryable = status_code in {429, 500, 502, 503, 504}
            if retryable and attempt < attempts:
                sleep_for = backoff_base * (2 ** (attempt - 1))
                logger.warning(
                    "Reddit RSS %s/%s: status=%s retry %d/%d in %.1fs",
                    subreddit,
                    sort,
                    status_code,
                    attempt,
                    attempts,
                    sleep_for,
                )
                if sleep_for > 0:
                    time.sleep(sleep_for)
                continue
            logger.warning("Reddit RSS %s/%s: %s", subreddit, sort, e)
            return []
    return []


def get_all_reddit_items(*, lane: str = _REDDIT_DEFAULT_LANE) -> List[RssItem]:
    """Все посты из настроенных Reddit-источников (hot/top), дедуп по ссылке. При REDDIT_MIN_UPVOTES/REDDIT_MIN_COMMENTS > 0 — только посты с достаточным score и числом комментариев."""
    from config import (
        REDDIT_COMMENT_RSS_CHECK_LIMIT,
        REDDIT_COMMENT_RSS_DELAY_SECONDS,
        REDDIT_COMMENT_RSS_FALLBACK_ENABLED,
        REDDIT_JSON_FAIL_OPEN,
        REDDIT_CACHE_TTL_SECONDS,
        REDDIT_RSS_FALLBACK_MAX_ITEMS,
        REDDIT_RSS_REQUEST_DELAY_SECONDS,
        REDDIT_TOP_TIME_WINDOW,
        get_reddit_sources,
    )

    lane_key = _normalize_reddit_lane(lane)
    cached_items = _get_reddit_cache(int(REDDIT_CACHE_TTL_SECONDS), lane=lane_key)
    if cached_items is not None:
        return cached_items

    sources = [src for src in get_reddit_sources() if _reddit_source_lane(src) == lane_key]
    by_key = {}
    thresholds_by_key = {}
    for idx, src in enumerate(sources):
        sub = (src.get("subreddit") or "").strip()
        sort = (src.get("sort") or "hot").strip().lower() or "hot"
        t = (src.get("t") or "day").strip().lower() or "day"
        min_upvotes, min_comments = _source_thresholds(src)
        if sort == "top" and t in ("", "day"):
            t = REDDIT_TOP_TIME_WINDOW
        if not sub:
            continue
        try:
            for i in fetch_reddit_feed(sub, sort=sort, t=t):
                existing = by_key.get(i.dedupe_key)
                if existing is None:
                    by_key[i.dedupe_key] = i
                    thresholds_by_key[i.dedupe_key] = {
                        "min_upvotes": min_upvotes,
                        "min_comments": min_comments,
                        "subreddit": sub,
                        "sort": sort,
                        "t": t,
                    }
                    continue
                prev_ts = _pub_ts(existing.pub_date)
                cur_ts = _pub_ts(i.pub_date)
                if cur_ts > prev_ts:
                    by_key[i.dedupe_key] = i
                meta = thresholds_by_key.setdefault(
                    i.dedupe_key,
                    {
                        "min_upvotes": min_upvotes,
                        "min_comments": min_comments,
                        "subreddit": sub,
                        "sort": sort,
                        "t": t,
                    },
                )
                meta["min_upvotes"] = min(int(meta.get("min_upvotes", min_upvotes)), min_upvotes)
                meta["min_comments"] = min(int(meta.get("min_comments", min_comments)), min_comments)
        except Exception as e:
            logger.warning("Reddit %s/%s lane=%s: %s", sub, sort, lane_key, e)
        if idx < len(sources) - 1 and REDDIT_RSS_REQUEST_DELAY_SECONDS > 0:
            time.sleep(REDDIT_RSS_REQUEST_DELAY_SECONDS)
    out = list(by_key.values())
    out.sort(key=lambda x: (x.pub_date or ""), reverse=True)
    logger.info("Reddit: lane=%s sources=%d unique_posts=%d", lane_key, len(sources), len(out))

    filter_required = any(
        int(meta.get("min_upvotes", 0) or 0) > 0 or int(meta.get("min_comments", 0) or 0) > 0
        for meta in thresholds_by_key.values()
    )
    if not filter_required:
        logger.info("Reddit filter disabled: lane=%s", lane_key)
        if lane_key == _REDDIT_MEMES_LANE:
            for item in out:
                meta = thresholds_by_key.get(item.dedupe_key) or {}
                item.feed_url = _meme_feed_marker(
                    meta.get("subreddit", ""),
                    meta.get("sort", "hot"),
                    meta.get("t", "day"),
                )
        stats = {
            "ts": time.time(),
            "lane": lane_key,
            "sources": len(sources),
            "unique_posts": len(by_key),
            "checked": 0,
            "passed": len(out),
            "no_engagement": 0,
            "below_threshold": 0,
            "comments_rss_checked": 0,
            "comments_rss_success": 0,
            "comments_only_passed": 0,
            "fallback_used": False,
            "fallback_items": 0,
            "returned_items": len(out),
        }
        _set_last_reddit_filter_stats(stats, lane=lane_key)
        _set_reddit_cache(out, stats, lane=lane_key)
        return out

    filtered = []
    checked = 0
    skipped_no_engagement = 0
    skipped_threshold = 0
    comments_rss_checked = 0
    comments_rss_success = 0
    comments_only_passed = 0
    for item in out:
        meta = thresholds_by_key.get(item.dedupe_key) or {}
        min_upvotes = int(meta.get("min_upvotes", 0) or 0)
        min_comments = int(meta.get("min_comments", 0) or 0)
        if min_upvotes <= 0 and min_comments <= 0:
            filtered.append(item)
            continue
        if checked >= REDDIT_ENGAGEMENT_CHECK_LIMIT:
            break
        score, num_comments = _get_reddit_post_engagement(item.link)
        time.sleep(REDDIT_JSON_DELAY)
        checked += 1
        item.reddit_score = score
        item.reddit_comments = num_comments
        item.reddit_metrics_source = "json" if (score is not None and num_comments is not None) else "unavailable"

        if (
            min_comments > 0
            and (score is None or num_comments is None)
            and REDDIT_COMMENT_RSS_FALLBACK_ENABLED
        ):
            if comments_rss_checked < max(0, int(REDDIT_COMMENT_RSS_CHECK_LIMIT)):
                comments_rss_checked += 1
                comments_rss = _get_reddit_post_comments_rss(item.link)
                if REDDIT_COMMENT_RSS_DELAY_SECONDS > 0:
                    time.sleep(REDDIT_COMMENT_RSS_DELAY_SECONDS)
                if comments_rss is not None:
                    num_comments = int(comments_rss)
                    item.reddit_comments = num_comments
                    item.reddit_metrics_source = "comments_rss"
                    comments_rss_success += 1

        if score is not None and num_comments is not None:
            if score >= min_upvotes and num_comments >= min_comments:
                filtered.append(item)
            else:
                skipped_threshold += 1
            continue

        # Fail-safe: если upvotes недоступны, но комментарии известны — применяем комментарный порог.
        if score is None and num_comments is not None and min_comments > 0:
            if num_comments >= min_comments:
                filtered.append(item)
                comments_only_passed += 1
            else:
                skipped_threshold += 1
            continue

        skipped_no_engagement += 1
    logger.info(
        "Reddit filter: lane=%s checked=%d passed=%d no_engagement=%d below_threshold=%d comments_rss_checked=%d comments_rss_success=%d comments_only_passed=%d unchecked=%d limit=%d",
        lane_key,
        checked,
        len(filtered),
        skipped_no_engagement,
        skipped_threshold,
        comments_rss_checked,
        comments_rss_success,
        comments_only_passed,
        max(0, len(out) - checked),
        REDDIT_ENGAGEMENT_CHECK_LIMIT,
    )
    fallback_used = False
    fallback_items_count = 0
    if checked > 0 and skipped_no_engagement == checked and not filtered and REDDIT_JSON_FAIL_OPEN:
        # На части IP Reddit блокирует .json (403). Чтобы не терять весь поток, fallback на RSS-ранжирование.
        top_items = [i for i in out if "/top/.rss" in ((getattr(i, "feed_url", "") or "").lower())]
        fallback = top_items or out
        fallback = fallback[: max(1, int(REDDIT_RSS_FALLBACK_MAX_ITEMS))]
        logger.warning(
            "Reddit .json unavailable (lane=%s checked=%d no_engagement=%d). Fallback to RSS ranking: items=%d (top_items=%d)",
            lane_key,
            checked,
            skipped_no_engagement,
            len(fallback),
            len(top_items),
        )
        out = fallback
        fallback_used = True
        fallback_items_count = len(fallback)
    else:
        out = filtered
    out.sort(key=lambda x: (x.pub_date or ""), reverse=True)

    if lane_key == _REDDIT_MEMES_LANE:
        for item in out:
            meta = thresholds_by_key.get(item.dedupe_key) or {}
            item.feed_url = _meme_feed_marker(
                meta.get("subreddit", ""),
                meta.get("sort", "hot"),
                meta.get("t", "day"),
            )

    # На выдаче стараемся заполнить хотя бы комментарии для видимых Reddit-кандидатов.
    if REDDIT_COMMENT_RSS_FALLBACK_ENABLED and out:
        budget = max(0, int(REDDIT_COMMENT_RSS_CHECK_LIMIT))
        checked_out = 0
        for item in out:
            if checked_out >= budget:
                break
            meta = thresholds_by_key.get(item.dedupe_key) or {}
            if int(meta.get("min_comments", 0) or 0) <= 0:
                continue
            if getattr(item, "reddit_comments", None) is not None:
                continue
            comments_rss = _get_reddit_post_comments_rss(item.link)
            if REDDIT_COMMENT_RSS_DELAY_SECONDS > 0:
                time.sleep(REDDIT_COMMENT_RSS_DELAY_SECONDS)
            checked_out += 1
            if comments_rss is None:
                continue
            item.reddit_comments = int(comments_rss)
            if not getattr(item, "reddit_metrics_source", None) or item.reddit_metrics_source == "unavailable":
                item.reddit_metrics_source = "comments_rss"

    stats = {
        "ts": time.time(),
        "lane": lane_key,
        "sources": len(sources),
        "unique_posts": len(by_key),
        "checked": checked,
        "passed": len(filtered),
        "no_engagement": skipped_no_engagement,
        "below_threshold": skipped_threshold,
        "comments_rss_checked": comments_rss_checked,
        "comments_rss_success": comments_rss_success,
        "comments_only_passed": comments_only_passed,
        "fallback_used": fallback_used,
        "fallback_items": fallback_items_count,
        "returned_items": len(out),
    }
    _set_last_reddit_filter_stats(stats, lane=lane_key)
    _set_reddit_cache(out, stats, lane=lane_key)
    return out


def get_all_reddit_meme_items() -> List[RssItem]:
    return get_all_reddit_items(lane=_REDDIT_MEMES_LANE)


def _pub_ts(pub_date: Optional[str]) -> float:
    if not (pub_date or "").strip():
        return 0.0
    try:
        return float(parsedate_to_datetime(pub_date).timestamp())
    except Exception:
        pass
    try:
        return float(datetime.fromisoformat(pub_date.replace("Z", "+00:00")).timestamp())
    except Exception:
        return 0.0
