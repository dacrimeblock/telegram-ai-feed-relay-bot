#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Проверка доступности страниц из пула Website parser.
Запуск: из корня проекта: python3 scripts/check_parser_urls.py
Или: PYTHONPATH=. python3 scripts/check_parser_urls.py
CHECK_PARSER_MAX_URLS=2 — быстрый прогон (по 2 URL на источник).
"""
import os
import re
import sys
import time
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
from rss import _fetch_one_parser_source
from page_fetcher import get_page_response_sync as get_page_response

TIMEOUT = 15
MAX_URLS_PER_SOURCE = int(os.environ.get("CHECK_PARSER_MAX_URLS", "5"))
MIN_TEXT_LEN = 200

# Проверка наличия контента в HTML (без импорта _extract_primary_block)
_BLOCK_PATTERNS = (
    r"<article[^>]*>[\s\S]*?</article>",
    r"<main[^>]*>[\s\S]*?</main>",
    r'class="[^"]*markdown-body[^"]*"[\s\S]*?</div>',
    r'class="[^"]*content[^"]*"[\s\S]*?</div>',
)


def _html_to_text_len(html: str) -> int:
    txt = re.sub(r"<[^>]+>", " ", html or "")
    txt = re.sub(r"\s+", " ", txt).strip()
    return len(txt)


def has_content_in_html(html: str) -> bool:
    """Есть ли в HTML блок article/main/markdown-body или текст >= MIN_TEXT_LEN."""
    if not (html or "").strip():
        return False
    for pat in _BLOCK_PATTERNS:
        if re.search(pat, html, re.I):
            return True
    return _html_to_text_len(html) >= MIN_TEXT_LEN


def collect_urls_from_sources():
    """Собрать до MAX_URLS_PER_SOURCE URL на каждый источник из get_parser_sources()."""
    out = []  # list of (source_label, url)
    sources = get_parser_sources()
    for src in sources:
        stype = src.get("type")
        label = (src.get("url") or stype or "unknown").strip()
        if not label:
            label = stype or "unknown"
        urls = []
        try:
            _label, items = _fetch_one_parser_source(src, fetch_og=False, max_age=90)
            urls = [(getattr(i, "link", "") or "").strip() for i in items if getattr(i, "link", None)]
            for u in urls[:MAX_URLS_PER_SOURCE]:
                if u:
                    out.append((label, u))
        except Exception as e:
            print(f"  [ERROR] {label}: не удалось получить URL: {e}", file=sys.stderr)
    return out


def check_url(source_label: str, url: str) -> dict:
    """GET через get_page_response (те же заголовки и обход 403 для openai.com). Вернуть status_code, time_sec, body_size, content_ok."""
    result = {
        "status_code": None,
        "time_sec": None,
        "body_size": 0,
        "content_ok": False,
        "error": None,
    }
    start = time.perf_counter()
    try:
        r = get_page_response(url, timeout=TIMEOUT)
        result["time_sec"] = round(time.perf_counter() - start, 2)
        if r is None:
            result["error"] = "unavailable"
            return result
        result["status_code"] = r.status_code
        result["body_size"] = len(r.content)
        if r.status_code == 200 and r.text:
            result["content_ok"] = has_content_in_html((r.text or "")[:500_000])
    except Exception as e:
        result["time_sec"] = round(time.perf_counter() - start, 2)
        result["error"] = str(e)[:80]
    return result


def main():
    print("Проверка пула Website parser (источник | URL | status | время | размер | контент)")
    print("-" * 100)
    rows = collect_urls_from_sources()
    if not rows:
        print("Нет URL для проверки. Проверь parser_sources и доступность sitemap/qwen API.")
        return 1

    summary = {"200": 0, "4xx": 0, "5xx": 0, "timeout": 0, "error": 0, "content_ok": 0, "content_empty": 0}
    for label, url in rows:
        r = check_url(label, url)
        status = r["status_code"]
        if status == 200:
            summary["200"] += 1
        elif status and 400 <= status < 500:
            summary["4xx"] += 1
        elif status and status >= 500:
            summary["5xx"] += 1
        if r.get("error") == "timeout":
            summary["timeout"] += 1
        elif r.get("error"):
            summary["error"] += 1
        if r["content_ok"]:
            summary["content_ok"] += 1
        elif status == 200:
            summary["content_empty"] += 1

        status_str = str(status) if status is not None else (r.get("error") or "?")
        time_str = f"{r['time_sec']}s" if r["time_sec"] is not None else "-"
        size_str = str(r["body_size"]) if r["body_size"] else "-"
        content_str = "да" if r["content_ok"] else "нет"
        short_url = (url[:70] + "...") if len(url) > 70 else url
        print(f"  {label[:40]:40} | {short_url:72} | {status_str:>5} | {time_str:>6} | {size_str:>8} | {content_str}")

    print("-" * 100)
    print("Сводка: 200 OK:", summary["200"], "| 4xx:", summary["4xx"], "| 5xx:", summary["5xx"],
          "| timeout:", summary["timeout"], "| error:", summary["error"])
    print("Контент извлечён (article/main/текст>=200):", summary["content_ok"],
          "| 200 но пустой контент:", summary["content_empty"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
