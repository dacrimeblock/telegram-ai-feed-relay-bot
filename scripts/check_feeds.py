#!/usr/bin/env python3
"""Проверить, что все RSS-фиды отдают посты. Запуск: python3 scripts/check_feeds.py"""
import os
import sys
from pathlib import Path

root = Path(__file__).resolve().parent.parent
env = root / ".env"
if env.is_file():
    from dotenv import load_dotenv
    load_dotenv(env)

# Импорт после load_dotenv
sys.path.insert(0, str(root))
from config import RSS_URL, RSS_URL_X, WEBSITES_RSS_URL
from rss import fetch_feed

def check(name: str, url: str) -> int:
    if not url:
        print(f"  {name}: не задан")
        return 0
    items = fetch_feed(url)
    print(f"  {name}: {len(items)} постов — {url[:60]}...")
    return len(items)

print("Проверка фидов:")
n_release = check("Releasebot (RSS_URL)", RSS_URL)
n_x = check("X feed (RSS_URL_X)", RSS_URL_X)
n_wb = check("Websites feed (WEBSITES_RSS_URL)", WEBSITES_RSS_URL)

if n_x == 0 and RSS_URL_X:
    print("\n⚠ Фид X пустой или недоступен. Проверь RSS_URL_X в .env и статус rss.app.")
if n_release == 0 and RSS_URL:
    print("\n⚠ Releasebot пустой или недоступен.")
if n_wb == 0 and WEBSITES_RSS_URL:
    print("\n⚠ Websites feed пустой или недоступен.")
