#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Отчёт: какие источники parser возвращают посты без даты.
Откуда берём дату: sitemap (publication_date/news, lastmod) или JSON API (date).
Без даты — отбрасываем; для восстановления можно: lastmod в sitemap, fetch HTML → meta/JSON-LD.

Запуск: python3 scripts/check_parser_sources_no_date.py
Или: PYTHONPATH=. python3 scripts/check_parser_sources_no_date.py
"""
import os
import sys
from pathlib import Path

root = Path(__file__).resolve().parent.parent
if str(root) not in sys.path:
    sys.path.insert(0, str(root))
env = root / ".env"
if env.is_file():
    try:
        from dotenv import load_dotenv
        load_dotenv(env)
    except ImportError:
        pass

from config import get_parser_sources
from blog_google_parser import (
    DEFAULT_PATH_FILTER,
    fetch_news_sitemap,
    SITEMAP_URL,
)
from rss import fetch_feed_qwen_news, _parse_pub_date_to_ts, _fetch_one_parser_source


def main():
    sources = get_parser_sources()
    if not sources:
        print("Нет parser sources.")
        return
    print("=" * 60)
    print("Источники без даты (parser)")
    print("=" * 60)
    results = []
    for src in sources:
        label = (src.get("url") or src.get("type") or "unknown").strip()
        if not label:
            label = src.get("type") or "unknown"
        try:
            _, items = _fetch_one_parser_source(src, fetch_og=False, max_age=90)
        except Exception as e:
            results.append((label, 0, 0, f"ERROR: {e}"))
            continue
            continue
        total = len(items)
        with_date = sum(1 for i in items if _parse_pub_date_to_ts(getattr(i, "pub_date", "") or "") > 0)
        no_date = total - with_date
        hint = ""
        if no_date > 0:
            if src.get("type") == "sitemap":
                hint = "→ Sitemap: <lastmod> или Google news. Fallback: дата из URL (/2024/01/15/) или fetch HTML → article:published_time"
            elif src.get("type") == "qwen_news":
                hint = "→ API: проверь поле date в JSON"
            elif src.get("type") == "blog_google":
                hint = "→ Google news sitemap — обычно есть publication_date"
        results.append((label, no_date, total, hint))
    for label, no_date, total, hint in sorted(results, key=lambda x: -x[1]):
        pct = (no_date / total * 100) if total else 0
        status = "❌ без даты" if no_date > 0 else "✓"
        print(f"\n{label[:70]}")
        print(f"  {status}: {no_date}/{total} ({pct:.0f}%) без pub_date")
        if hint:
            print(f"  {hint}")
    print("\n" + "=" * 60)
    no_date_sources = [r for r in results if r[1] > 0]
    if no_date_sources:
        print(f"Всего источников без даты: {len(no_date_sources)}")
        print("\nКак брать дату:")
        print("1. Sitemap: <lastmod> в каждом <url> — парсер уже использует")
        print("2. Google News sitemap: <news:publication_date> — парсер уже использует")
        print("3. HTML: fetch страницы → meta article:published_time, og:published_time,")
        print("   JSON-LD datePublished, <time datetime> — см. bot._extract_source_publication_ts_from_html")
        print("4. URL: парсить дату из /2024/01/15/ в path — требует доработки парсера")
    else:
        print("Все источники возвращают даты.")


if __name__ == "__main__":
    main()
