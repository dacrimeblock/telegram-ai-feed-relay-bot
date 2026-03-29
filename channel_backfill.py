# -*- coding: utf-8 -*-
import html
import logging
import re
import time
from datetime import datetime
from typing import Dict, List, Optional

import requests

from config import strip_public_footer_suffix

logger = logging.getLogger("rss-mod-bot")

_TG_BASE = "https://t.me/s/{channel}"
_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; rv:124.0) Gecko/20100101 Firefox/124.0",
    "Accept-Language": "en-US,en;q=0.9,ru;q=0.8",
}
_MESSAGE_ID_RE = re.compile(r'data-post="(?P<channel>[A-Za-z0-9_]+)/(?P<msg_id>\d+)"')
_TEXT_HTML_RE = re.compile(
    r'<div class="tgme_widget_message_text js-message_text" dir="auto">(?P<html>.*?)</div>',
    flags=re.S,
)
_TIME_RE = re.compile(r'<time datetime="(?P<dt>[^"]+)"')
_A_RE = re.compile(r'<a [^>]*href="(?P<href>[^"]+)"[^>]*>(?P<label>.*?)</a>', flags=re.S)
_TAG_RE = re.compile(r"<[^>]+>")
_BR_RE = re.compile(r"<br\s*/?>", flags=re.I)


def _html_to_text(fragment: str) -> str:
    txt = _BR_RE.sub("\n", fragment or "")
    txt = _TAG_RE.sub(" ", txt)
    txt = html.unescape(txt)
    txt = re.sub(r"[ \t\r\f\v]+", " ", txt)
    txt = re.sub(r"\n{2,}", "\n\n", txt)
    return txt.strip()


def _extract_one_liner(text: str) -> str:
    raw = (text or "").strip()
    if not raw:
        return ""
    first = next((ln.strip() for ln in raw.splitlines() if ln.strip()), "")
    if not first:
        return ""
    first = re.sub(r"^[^\wА-Яа-яЁёA-Za-z0-9]+", "", first)
    first = re.sub(r"\s*[—-]\s*(link|ссылка)\s*$", "", first, flags=re.I).strip()
    first = strip_public_footer_suffix(first)
    return first


def _extract_source_link(text_html: str, channel_username: str) -> str:
    anchors = []
    for m in _A_RE.finditer(text_html or ""):
        href = html.unescape((m.group("href") or "").strip())
        label = _html_to_text(m.group("label") or "").strip().lower()
        if not href or not href.startswith("http"):
            continue
        anchors.append((href, label))
    if not anchors:
        return ""

    tg_host_markers = (
        f"t.me/{channel_username}",
        f"t.me/s/{channel_username}",
        f"old.reddit.com/r/{channel_username.lower()}",
    )
    for href, label in anchors:
        if label in ("link", "ссылка") and not any(marker in href for marker in tg_host_markers):
            return href
    for href, _label in anchors:
        if "t.me/" not in href:
            return href
    for href, _label in anchors:
        if not any(marker in href for marker in tg_host_markers):
            return href
    return ""


def _parse_datetime_to_ts(raw_dt: str) -> Optional[float]:
    try:
        val = (raw_dt or "").strip()
        if not val:
            return None
        if val.endswith("Z"):
            val = val[:-1] + "+00:00"
        return datetime.fromisoformat(val).timestamp()
    except Exception:
        return None


def parse_public_channel_page(channel_username: str, page_html: str) -> List[dict]:
    matches = list(_MESSAGE_ID_RE.finditer(page_html or ""))
    out = []
    for idx, m in enumerate(matches):
        if (m.group("channel") or "").strip().lower() != (channel_username or "").strip().lower():
            continue
        start = m.start()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(page_html or "")
        chunk = (page_html or "")[start:end]

        msg_id = int(m.group("msg_id"))
        text_m = _TEXT_HTML_RE.search(chunk)
        if not text_m:
            continue
        text_html = text_m.group("html") or ""
        plain = _html_to_text(text_html)
        one_liner = _extract_one_liner(plain)
        if not one_liner:
            continue

        t_m = _TIME_RE.search(chunk)
        ts = _parse_datetime_to_ts((t_m.group("dt") if t_m else "")) or time.time()
        source_link = _extract_source_link(text_html, channel_username)
        post_url = f"https://t.me/{channel_username}/{msg_id}"
        out.append(
            {
                "message_id": msg_id,
                "one_liner": one_liner,
                "link": source_link,
                "post_url": post_url,
                "published_at": ts,
                "chat_username": channel_username,
            }
        )
    out.sort(key=lambda x: x.get("published_at") or 0)
    return out


def fetch_public_channel_posts(
    channel_username: str,
    days: int = 30,
    max_pages: int = 80,
    timeout: int = 20,
) -> List[dict]:
    """Собрать историю постов из публичного канала t.me/s/<channel>?before=<id>."""
    channel = (channel_username or "").strip().lstrip("@")
    if not channel:
        return []
    cutoff = time.time() - max(1, int(days)) * 86400

    before: Optional[int] = None
    out_by_id: Dict[int, dict] = {}

    for _ in range(max(1, int(max_pages))):
        url = _TG_BASE.format(channel=channel)
        if before is not None:
            url += f"?before={before}"
        try:
            r = requests.get(url, headers=_HEADERS, timeout=timeout)
            if r.status_code != 200:
                logger.warning("digest backfill: channel=%s status=%s url=%s", channel, r.status_code, url)
                break
            page_html = r.text or ""
        except Exception as e:
            logger.warning("digest backfill: channel=%s fetch error: %s", channel, e)
            break

        ids = [int(x) for x in re.findall(rf'data-post="{re.escape(channel)}/(\d+)"', page_html)]
        if not ids:
            break

        page_posts = parse_public_channel_page(channel, page_html)
        if not page_posts:
            break
        oldest_ts = None
        for p in page_posts:
            ts = p.get("published_at") or 0
            if oldest_ts is None or ts < oldest_ts:
                oldest_ts = ts
            if ts < cutoff:
                continue
            out_by_id[int(p["message_id"])] = p

        if oldest_ts is not None and oldest_ts < cutoff:
            break

        next_before = min(ids)
        if before is not None and next_before >= before:
            break
        before = next_before

    out = list(out_by_id.values())
    out.sort(key=lambda x: x.get("published_at") or 0)
    return out
