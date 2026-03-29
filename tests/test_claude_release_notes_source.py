# -*- coding: utf-8 -*-
import html
import json

import page_fetcher
import rss


class _FakeResp:
    def __init__(self, text: str):
        self.text = text
        self.status_code = 200


def _make_claude_html() -> str:
    payload = {
        "props": {
            "pageProps": {
                "articleContent": {
                    "blocks": [
                        {"type": "subheading", "text": "February 2026"},
                        {"type": "subheading3", "text": "February 25, 2026"},
                        {"type": "paragraph", "text": "<b>Scheduled tasks in Cowork</b>"},
                        {"type": "paragraph", "text": "Recurring and on-demand tasks are now available."},
                        {"type": "subheading3", "text": "February 24, 2026"},
                        {"type": "paragraph", "text": "<b>Cowork plugins and admin controls</b>"},
                        {"type": "paragraph", "text": "Plugin marketplace and enterprise controls launched."},
                    ]
                }
            }
        }
    }
    script_json = html.escape(json.dumps(payload, ensure_ascii=False))
    return f"<html><body><script id=\"__NEXT_DATA__\" type=\"application/json\">{script_json}</script></body></html>"


def test_fetch_feed_claude_release_notes_parses_items(monkeypatch):
    monkeypatch.setattr(page_fetcher, "get_page_response_sync", lambda *_args, **_kwargs: _FakeResp(_make_claude_html()))
    items = rss.fetch_feed_claude_release_notes(max_age_days=365)
    assert len(items) == 2
    assert items[0].feed_url == "parser:claude_release_notes"
    assert items[0].pub_date.startswith("2026-02-25")
    assert "Scheduled tasks in Cowork" in items[0].title
    assert "Recurring and on-demand tasks" in items[0].description


def test_fetch_feed_claude_release_notes_handles_invalid_payload(monkeypatch):
    monkeypatch.setattr(page_fetcher, "get_page_response_sync", lambda *_args, **_kwargs: _FakeResp("<html><body>No data</body></html>"))
    assert rss.fetch_feed_claude_release_notes(max_age_days=365) == []


def test_is_likely_listing_link_filters_known_noise():
    assert rss._is_likely_listing_link("https://the-decoder.com/artificial-intelligence-news/ai-research/")
    assert rss._is_likely_listing_link("https://techcrunch.com/category/artificial-intelligence/")
    assert rss._is_likely_listing_link("https://www.therundown.ai/archive")
    assert not rss._is_likely_listing_link(
        "https://the-decoder.com/google-releases-gemini-3-1-pro-with-improved-reasoning-capabilities/"
    )
    assert not rss._is_likely_listing_link("https://www.therundown.ai/p/example-major-ai-launch")
