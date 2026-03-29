# -*- coding: utf-8 -*-
import html
import json
import logging
import math
import re
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple
from urllib.parse import urlencode

import requests

logger = logging.getLogger("rss-mod-bot")

_HF_PAPERS_URL = "https://huggingface.co/papers"
_DAILY_PROPS_RE = re.compile(r'data-target="DailyPapers"[^>]*data-props="([^"]+)"', re.S)
_WS_RE = re.compile(r"\s+")

_CATEGORY_ORDER = ("Agents", "Reasoning", "Efficiency", "Production OSS")
_CATEGORY_EMOJI = {
    "Agents": "🧠",
    "Reasoning": "🚀",
    "Efficiency": "⚙️",
    "Production OSS": "🧩",
}
_CATEGORY_KEYWORDS = {
    "Agents": (
        "agent",
        "agents",
        "tool-use",
        "tool use",
        "memory",
        "planning",
        "multi-agent",
        "workflow",
        "autonomous",
    ),
    "Reasoning": (
        "reasoning",
        "chain-of-thought",
        "chain of thought",
        "long-context",
        "long context",
        "inference strategy",
        "inference-time",
        "test-time",
        "self-consistency",
    ),
    "Efficiency": (
        "quantization",
        "compression",
        "distillation",
        "sparse",
        "latency",
        "throughput",
        "inference optimization",
        "acceleration",
        "memory-efficient",
        "serving",
    ),
    "Production OSS": (
        "open-source",
        "open source",
        "github",
        "repo",
        "code released",
        "production",
        "deployment",
        "benchmark suite",
        "demo",
    ),
}
_NEGATIVE_KEYWORDS = (
    "theorem",
    "proof",
    "optimizer",
    "loss function",
    "purely theoretical",
    "dataset",
    "benchmark dataset",
)


@dataclass
class HFPaper:
    paper_id: str
    title: str
    summary: str
    url: str
    date: str
    upvotes: int = 0
    project_page: str = ""
    num_comments: int = 0
    published_at: str = ""


_cache_lock = threading.Lock()
_day_cache: Dict[str, Tuple[float, List[HFPaper]]] = {}
_recent_cache: Dict[str, Tuple[float, List[HFPaper]]] = {}


def _clean_text(text: str) -> str:
    out = _WS_RE.sub(" ", (text or "").strip())
    return out


def _short_summary(text: str, max_chars: int = 100) -> str:
    s = _clean_text(text)
    if not s:
        return "no summary"
    parts = re.split(r"(?<=[.!?])\s+", s)
    first = (parts[0] or "").strip()
    if len(first) >= 18:
        s = first
    if len(s) <= max_chars:
        return s
    cut = s[: max_chars + 1]
    for sep in (". ", "; ", ", ", " "):
        pos = cut.rfind(sep)
        if pos >= max(40, max_chars // 2):
            cut = cut[:pos]
            break
    cut = cut.rstrip(" ,;:-")
    if not cut.endswith((".", "!", "?")):
        cut += "."
    return cut


def _build_day_url(date_str: str) -> str:
    if not date_str:
        return _HF_PAPERS_URL
    query = urlencode({"date": date_str})
    return f"{_HF_PAPERS_URL}?{query}"


def _parse_daily_payload(html_text: str) -> Optional[dict]:
    m = _DAILY_PROPS_RE.search(html_text or "")
    if not m:
        return None
    raw = html.unescape(m.group(1))
    try:
        data = json.loads(raw)
        if isinstance(data, dict):
            return data
    except Exception as e:
        logger.warning("HF papers: failed to parse daily payload: %s", e)
    return None


def _paper_from_row(row: dict, fallback_date: str) -> Optional[HFPaper]:
    if not isinstance(row, dict):
        return None
    paper = row.get("paper") if isinstance(row.get("paper"), dict) else {}
    pid = str((paper.get("id") or row.get("id") or "")).strip()
    title = _clean_text(str(paper.get("title") or row.get("title") or ""))
    summary = _clean_text(str(paper.get("summary") or row.get("summary") or ""))
    if not pid or not title:
        return None
    upvotes_raw = paper.get("upvotes")
    try:
        upvotes = int(upvotes_raw or 0)
    except Exception:
        upvotes = 0
    comments_raw = row.get("numComments")
    if comments_raw is None:
        comments_raw = paper.get("numComments")
    try:
        num_comments = int(comments_raw or 0)
    except Exception:
        num_comments = 0
    project_page = str(paper.get("projectPage") or "").strip()
    published_at = str(
        (
            row.get("publishedAt")
            or paper.get("submittedOnDailyAt")
            or paper.get("publishedAt")
            or ""
        )
    ).strip()
    date = (published_at[:10] or fallback_date).strip() or fallback_date
    return HFPaper(
        paper_id=pid,
        title=title,
        summary=summary,
        url=f"https://huggingface.co/papers/{pid}",
        date=date,
        upvotes=upvotes,
        project_page=project_page,
        num_comments=num_comments,
        published_at=published_at,
    )


def _parse_iso_utc(value: str) -> Optional[datetime]:
    raw = (value or "").strip()
    if not raw:
        return None
    if len(raw) == 10:
        raw = f"{raw}T00:00:00+00:00"
    elif raw.endswith("Z"):
        raw = f"{raw[:-1]}+00:00"
    try:
        dt = datetime.fromisoformat(raw)
    except Exception:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _paper_age_hours(paper: HFPaper) -> float:
    # For "hot papers" we prioritize when it surfaced in HF Daily feed.
    dt = _parse_iso_utc(paper.published_at) or _parse_iso_utc(paper.date)
    if dt is None:
        return 72.0
    age_hours = (datetime.now(timezone.utc) - dt).total_seconds() / 3600.0
    return max(0.0, age_hours)


def fetch_papers_for_date(
    date_str: str,
    *,
    timeout_seconds: int = 15,
    cache_ttl_seconds: int = 1200,
) -> List[HFPaper]:
    date_norm = (date_str or "").strip()
    with _cache_lock:
        cached = _day_cache.get(date_norm)
        if cached and (time.time() - cached[0]) <= max(1, int(cache_ttl_seconds)):
            return list(cached[1])

    url = _build_day_url(date_norm)
    resp = requests.get(
        url,
        timeout=max(5, int(timeout_seconds or 15)),
        headers={"User-Agent": "Mozilla/5.0 (AI Feed RelayBot/1.0)"},
    )
    resp.raise_for_status()
    payload = _parse_daily_payload(resp.text)
    if not payload:
        raise RuntimeError("DailyPapers payload not found")

    rows = payload.get("dailyPapers") if isinstance(payload.get("dailyPapers"), list) else []
    out = []
    seen = set()
    fallback_date = str(payload.get("dateString") or date_norm)
    for row in rows:
        paper = _paper_from_row(row, fallback_date)
        if not paper or paper.paper_id in seen:
            continue
        seen.add(paper.paper_id)
        out.append(paper)

    with _cache_lock:
        _day_cache[date_norm] = (time.time(), list(out))
    return out


def fetch_recent_papers(
    limit: int = 5,
    *,
    lookback_days: int = 14,
    timeout_seconds: int = 15,
    cache_ttl_seconds: int = 1200,
) -> List[HFPaper]:
    wanted = max(1, int(limit or 1))
    lookback = max(1, int(lookback_days or 1))
    cache_key = f"recent:{wanted}:{lookback}"

    with _cache_lock:
        cached = _recent_cache.get(cache_key)
        if cached and (time.time() - cached[0]) <= max(1, int(cache_ttl_seconds)):
            return list(cached[1])

    out = []
    seen = set()
    today = datetime.now(timezone.utc).date()
    for i in range(lookback):
        day = today - timedelta(days=i)
        day_str = day.isoformat()
        try:
            day_items = fetch_papers_for_date(
                day_str,
                timeout_seconds=timeout_seconds,
                cache_ttl_seconds=cache_ttl_seconds,
            )
        except Exception as e:
            logger.warning("HF papers fetch failed for %s: %s", day_str, e)
            continue
        for p in day_items:
            if p.paper_id in seen:
                continue
            seen.add(p.paper_id)
            out.append(p)
            if len(out) >= wanted:
                with _cache_lock:
                    _recent_cache[cache_key] = (time.time(), list(out))
                return out

    with _cache_lock:
        _recent_cache[cache_key] = (time.time(), list(out))
    return out


def _classify_category(paper: HFPaper) -> str:
    text = f"{paper.title} {paper.summary}".lower()
    matched = []
    for category in _CATEGORY_ORDER:
        if any(k in text for k in _CATEGORY_KEYWORDS[category]):
            matched.append(category)

    if not matched:
        return ""

    neg = sum(1 for k in _NEGATIVE_KEYWORDS if k in text)
    if neg >= 2 and "Production OSS" not in matched:
        return ""

    return matched[0]


def _paper_score(paper: HFPaper, category: str) -> float:
    text = f"{paper.title} {paper.summary}".lower()
    upvotes = float(max(0, paper.upvotes))
    comments = float(max(0, paper.num_comments))
    age_hours = _paper_age_hours(paper)
    hot_velocity = upvotes / math.pow(max(2.0, age_hours + 2.0), 0.65)
    popularity = (math.log1p(upvotes) * 2.0) + (math.log1p(comments) * 1.5)
    freshness = max(0.0, 16.0 - min(age_hours, 192.0) * 0.08)
    score = (hot_velocity * 6.0) + popularity + freshness
    if category:
        score += 2.0
    if paper.project_page or "github" in text or "open-source" in text or "open source" in text:
        score += 3.0
    if "production" in text or "deploy" in text:
        score += 1.2
    return score


def select_papers_to_watch(
    *,
    week_days: int = 7,
    max_items: int = 4,
    timeout_seconds: int = 15,
    cache_ttl_seconds: int = 1200,
) -> List[Tuple[str, HFPaper]]:
    lookback = max(1, int(week_days or 7))
    max_keep = max(1, int(max_items or 4))
    recent = fetch_recent_papers(
        limit=120,
        lookback_days=lookback,
        timeout_seconds=timeout_seconds,
        cache_ttl_seconds=cache_ttl_seconds,
    )
    candidates = []
    for paper in recent:
        category = _classify_category(paper)
        if not category:
            continue
        candidates.append((category, _paper_score(paper, category), paper))
    if not candidates:
        return []

    # Step 1: keep the best paper per category.
    per_category = {}
    for category, score, paper in candidates:
        prev = per_category.get(category)
        if prev is None or score > prev[0]:
            per_category[category] = (score, paper)

    selected: List[Tuple[str, HFPaper]] = []
    seen = set()
    for category in _CATEGORY_ORDER:
        if category not in per_category:
            continue
        score, paper = per_category[category]
        selected.append((category, paper))
        seen.add(paper.paper_id)
        if len(selected) >= max_keep:
            return selected[:max_keep]

    # Step 2: fill the remaining slots by score.
    candidates.sort(key=lambda x: x[1], reverse=True)
    for category, _score, paper in candidates:
        if paper.paper_id in seen:
            continue
        selected.append((category, paper))
        seen.add(paper.paper_id)
        if len(selected) >= max_keep:
            break
    return selected[:max_keep]


def format_last_papers_message(papers: List[HFPaper], title: str = "🔬 Latest HF Papers") -> str:
    lines = [title]
    for paper in papers:
        lines.append(f"• {paper.title} — {_short_summary(paper.summary, 95)}")
        lines.append(f"📄 {paper.url}")
    return "\n".join(lines).strip()


def format_papers_to_watch_message(
    picks: List[Tuple[str, HFPaper]],
    *,
    week_start: Optional[datetime] = None,
    week_end: Optional[datetime] = None,
) -> str:
    if week_start is None or week_end is None:
        now = datetime.now(timezone.utc).date()
        week_end = datetime.combine(now, datetime.min.time(), tzinfo=timezone.utc)
        week_start = week_end - timedelta(days=6)

    header = (
        f"🔬 Papers to Watch ({week_start.strftime('%d.%m')}–{week_end.strftime('%d.%m')})"
    )
    if not picks:
        return header + "\n\nNo high-signal papers found this week."

    by_category: Dict[str, List[HFPaper]] = {}
    for category, paper in picks:
        by_category.setdefault(category, []).append(paper)

    lines = [header]
    for category in _CATEGORY_ORDER:
        rows = by_category.get(category) or []
        if not rows:
            continue
        lines.append(f"{_CATEGORY_EMOJI.get(category, '•')} {category}")
        for paper in rows:
            lines.append(
                f"▪️ {paper.title} — {_short_summary(paper.summary, 105)} → {paper.url}"
            )
    return "\n".join(lines).strip()
