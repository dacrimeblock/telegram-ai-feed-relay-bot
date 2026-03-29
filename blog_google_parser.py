#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Парсер news-sitemap (Google-формат и обычный sitemap с lastmod). Используется в rss.get_all_parser_items."""
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import List, Optional

import requests

_PARSER_SITEMAP_MAX_WORKERS = 8

SITEMAP_URL = "https://blog.google/news-sitemap.xml"
DEFAULT_PATH_FILTER = "innovation-and-ai"
USER_AGENT = "Mozilla/5.0 (compatible; BlogGoogleParser/1.0)"
SM_NS = "https://www.sitemaps.org/schemas/sitemap/0.9"
NEWS_NS = "http://www.google.com/schemas/sitemap-news/0.9"


def _parse_date_to_ts(pub_date: str) -> float:
    """Распарсить дату в timestamp. 0 если не удалось."""
    if not (pub_date or "").strip():
        return 0.0
    raw = (pub_date or "").strip()
    # Большинство sitemap отдают ISO-8601 (например, 2026-02-26T00:11:44.764Z).
    # parsedate_to_datetime такие строки часто не понимает, поэтому сначала ISO-путь.
    try:
        from datetime import datetime, timezone
        iso = raw.replace("Z", "+00:00")
        dt = datetime.fromisoformat(iso)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except Exception:
        pass
    try:
        from email.utils import parsedate_to_datetime
        dt = parsedate_to_datetime(raw)
        return dt.timestamp() if dt else 0.0
    except Exception:
        return 0.0


def fetch_sitemap(url: str = SITEMAP_URL) -> str:
    r = requests.get(url, timeout=30, headers={"User-Agent": USER_AGENT})
    r.raise_for_status()
    return r.text


def fetch_news_sitemap(
    sitemap_url: str,
    path_filter: Optional[str] = None,
    *,
    max_age_days: Optional[int] = None,
) -> List[dict]:
    """Загрузить sitemap; если индекс — только дочерние sitemap с недавним lastmod.
    max_age_days: брать только посты за последние N дней (не скачивать/парсить старьё)."""
    cutoff_ts = 0.0
    if max_age_days and max_age_days > 0:
        cutoff_ts = time.time() - (max_age_days * 86400)
    try:
        xml = fetch_sitemap(sitemap_url)
        root = ET.fromstring(xml)
        sitemap_elems = root.findall(f".//{{{SM_NS}}}sitemap") or root.findall(".//sitemap") or root.findall(".//{*}sitemap")
        if sitemap_elems:
            child_urls = []
            for sm in sitemap_elems:
                if cutoff_ts > 0:
                    lastmod = sm.find(f"{{{SM_NS}}}lastmod") or sm.find("lastmod") or next((c for c in sm if (c.tag or "").endswith("}lastmod") or c.tag == "lastmod"), None)
                    if lastmod is not None:
                        lm_ts = _parse_date_to_ts(_elem_text(lastmod).strip())
                        if lm_ts > 0 and lm_ts < cutoff_ts:
                            continue  # Пропускаем старые дочерние sitemap
                loc = (
                    sm.find(f"{{{SM_NS}}}loc")
                    or sm.find("loc")
                    or next((c for c in sm if (c.tag or "").endswith("}loc") or c.tag == "loc"), None)
                )
                if loc is not None and _elem_text(loc).strip():
                    child_urls.append(_elem_text(loc).strip())
            out = []
            if child_urls:
                with ThreadPoolExecutor(max_workers=min(_PARSER_SITEMAP_MAX_WORKERS, len(child_urls))) as pool:
                    futures = {pool.submit(fetch_news_sitemap, u, path_filter, max_age_days=max_age_days): u for u in child_urls}
                    for future in as_completed(futures):
                        try:
                            out.extend(future.result() or [])
                        except Exception:
                            continue
            return out
        return parse_sitemap(xml, path_filter, cutoff_ts=cutoff_ts if cutoff_ts > 0 else None)
    except Exception:
        return []


def _find_any_ns(elem, path: str):
    """Найти первый элемент по пути; поддерживает подстановку namespace {*} (Python 3.8+)."""
    return elem.find(path) if path else None


def _elem_text(elem) -> str:
    """Текст элемента ( .text + текст дочерних), для совместимости с разными парсерами."""
    if elem is None:
        return ""
    return (elem.text or "") + "".join(_elem_text(c) for c in elem)


def parse_sitemap(xml: str, path_filter: Optional[str], *, cutoff_ts: Optional[float] = None) -> List[dict]:
    root = ET.fromstring(xml)
    items = []
    url_elems = root.findall(".//{*}url") or root.findall(f".//{{{SM_NS}}}url") or root.findall(".//url")
    for url_elem in url_elems:
        loc = (
            _find_any_ns(url_elem, ".//{*}loc")
            or url_elem.find(f"{{{SM_NS}}}loc")
            or url_elem.find("loc")
            or next((c for c in url_elem if (c.tag or "").endswith("}loc") or c.tag == "loc"), None)
        )
        if loc is None:
            continue
        link = _elem_text(loc).strip()
        if not link:
            continue
        if path_filter and path_filter not in link:
            continue
        news = url_elem.find(f"{{{NEWS_NS}}}news") or url_elem.find("news") or _find_any_ns(url_elem, ".//{*}news")
        title = ""
        pub_date = ""
        pub_date_source = ""
        if news is not None:
            t = news.find(f"{{{NEWS_NS}}}title") or news.find("title") or news.find(".//{*}title")
            if t is not None:
                title = _elem_text(t).strip()
            d = news.find(f"{{{NEWS_NS}}}publication_date") or news.find("publication_date") or news.find(".//{*}publication_date")
            if d is not None:
                pub_date = _elem_text(d).strip()
                if pub_date:
                    pub_date_source = "publication_date"
        if not pub_date:
            lastmod = url_elem.find(f"{{{SM_NS}}}lastmod") or url_elem.find("lastmod") or _find_any_ns(url_elem, ".//{*}lastmod")
            if lastmod is not None:
                pub_date = _elem_text(lastmod).strip()
                if pub_date:
                    pub_date_source = "lastmod"
        if cutoff_ts is not None and cutoff_ts > 0 and pub_date:
            ts = _parse_date_to_ts(pub_date)
            if ts <= 0 or ts < cutoff_ts:
                continue  # Пропускаем старые посты
        if not title and link:
            title = link.rstrip("/").split("/")[-1].replace("-", " ").title()
        items.append({
            "link": link,
            "title": title,
            "pub_date": pub_date,
            "pub_date_source": pub_date_source,
        })
    return items
