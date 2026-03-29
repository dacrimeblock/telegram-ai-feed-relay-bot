# -*- coding: utf-8 -*-
import html
import json
from datetime import datetime, timezone

import huggingface_papers as hf


class _Resp:
    def __init__(self, text: str):
        self.text = text

    def raise_for_status(self):
        return None


def test_fetch_papers_for_date_parses_daily_props(monkeypatch):
    payload = {
        "dateString": "2026-02-20",
        "dailyPapers": [
            {
                "publishedAt": "2026-02-20T13:00:00.000Z",
                "numComments": 7,
                "paper": {
                    "id": "2602.12345",
                    "title": "Agent Memory Planner",
                    "summary": "A practical agent memory and planning stack.",
                    "upvotes": 21,
                    "projectPage": "https://github.com/example/a",
                    "publishedAt": "2026-02-10T01:00:00.000Z",
                }
            },
            {
                "paper": {
                    "id": "2602.54321",
                    "title": "Inference Quantization in Production",
                    "summary": "Quantization strategy for faster inference.",
                    "upvotes": 15,
                }
            },
        ],
    }
    props = html.escape(json.dumps(payload), quote=True)
    body = f'<div data-target="DailyPapers" data-props="{props}"></div>'

    monkeypatch.setattr(hf.requests, "get", lambda *a, **k: _Resp(body))
    hf._day_cache.clear()

    out = hf.fetch_papers_for_date("2026-02-20", timeout_seconds=5, cache_ttl_seconds=60)

    assert len(out) == 2
    assert out[0].paper_id == "2602.12345"
    assert out[0].url.endswith("/papers/2602.12345")
    assert out[0].upvotes == 21
    assert out[0].num_comments == 7
    assert out[0].published_at == "2026-02-20T13:00:00.000Z"


def test_select_papers_to_watch_filters_to_high_signal(monkeypatch):
    papers = [
        hf.HFPaper(
            paper_id="a",
            title="Tool-use Agents with Long-term Memory",
            summary="Agents can plan and call tools in production.",
            url="https://huggingface.co/papers/a",
            date="2026-02-20",
            upvotes=30,
        ),
        hf.HFPaper(
            paper_id="b",
            title="Long-context reasoning under test-time compute",
            summary="Inference strategy improves reasoning quality.",
            url="https://huggingface.co/papers/b",
            date="2026-02-20",
            upvotes=25,
        ),
        hf.HFPaper(
            paper_id="c",
            title="Sparse quantization for inference acceleration",
            summary="Efficiency and latency wins in serving.",
            url="https://huggingface.co/papers/c",
            date="2026-02-20",
            upvotes=22,
        ),
        hf.HFPaper(
            paper_id="d",
            title="Optimizer theorem for synthetic dataset",
            summary="Purely theoretical proof with niche dataset.",
            url="https://huggingface.co/papers/d",
            date="2026-02-20",
            upvotes=99,
        ),
    ]
    monkeypatch.setattr(hf, "fetch_recent_papers", lambda **_kwargs: papers)

    picks = hf.select_papers_to_watch(week_days=7, max_items=4)

    ids = {paper.paper_id for _cat, paper in picks}
    assert "d" not in ids
    assert "a" in ids
    assert "b" in ids
    assert "c" in ids


def test_select_papers_to_watch_prefers_recent_hot_item_within_category(monkeypatch):
    class FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            base = datetime(2026, 2, 24, 12, 0, 0, tzinfo=timezone.utc)
            if tz is not None:
                return base.astimezone(tz)
            return base

    monkeypatch.setattr(hf, "datetime", FixedDateTime)
    papers = [
        hf.HFPaper(
            paper_id="eff_old",
            title="Sparse quantization serving stack",
            summary="Efficiency gains for inference serving in production.",
            url="https://huggingface.co/papers/eff_old",
            date="2026-02-10",
            upvotes=180,
            published_at="2026-02-10T08:00:00.000Z",
        ),
        hf.HFPaper(
            paper_id="eff_fresh",
            title="Sparse quantization for real-time serving",
            summary="Fast inference acceleration for production latency targets.",
            url="https://huggingface.co/papers/eff_fresh",
            date="2026-02-24",
            upvotes=44,
            published_at="2026-02-24T09:00:00.000Z",
            num_comments=12,
        ),
        hf.HFPaper(
            paper_id="agent",
            title="Tool-use Agents with Memory Planning",
            summary="Agents plan workflow steps and automate practical tasks.",
            url="https://huggingface.co/papers/agent",
            date="2026-02-24",
            upvotes=25,
            published_at="2026-02-24T08:00:00.000Z",
        ),
    ]
    monkeypatch.setattr(hf, "fetch_recent_papers", lambda **_kwargs: papers)

    picks = hf.select_papers_to_watch(week_days=7, max_items=2)

    picked_by_category = {category: paper.paper_id for category, paper in picks}
    assert picked_by_category["Efficiency"] == "eff_fresh"
    assert "eff_old" not in picked_by_category.values()


def test_format_last_papers_message_has_required_shape():
    papers = [
        hf.HFPaper(
            paper_id="x",
            title="Production-ready OSS agent framework",
            summary="Code released with deployment docs.",
            url="https://huggingface.co/papers/x",
            date="2026-02-20",
            upvotes=10,
        )
    ]

    text = hf.format_last_papers_message(papers, title="Latest")

    assert text.startswith("Latest")
    assert "• Production-ready OSS agent framework" in text
    assert "📄 https://huggingface.co/papers/x" in text
