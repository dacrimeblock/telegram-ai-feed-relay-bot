# -*- coding: utf-8 -*-
"""Тесты enrichment linked-контекста в fetch_article_text."""

from typing import Optional

import llm
import llm_text


class _DummyResponse:
    def __init__(self, text: str, status_code: int = 200, headers: Optional[dict] = None):
        self.text = text
        self.status_code = status_code
        self.headers = headers or {"Content-Type": "text/html; charset=utf-8"}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


def test_fetch_article_text_enriches_from_linked_pages(monkeypatch):
    calls = []

    def fake_get_page_response(url, timeout=20, headers=None, stream=False, **kwargs):
        calls.append(url)
        if url == "https://example.com/post":
            return _DummyResponse(
                '<article><p>Main short text.</p><a href="https://example.com/details">details</a></article>'
            )
        if url == "https://example.com/details":
            return _DummyResponse(
                "<article><p>Linked source confirms a concrete fact: benchmark score reached 99 points.</p></article>"
            )
        raise RuntimeError("unexpected url")

    monkeypatch.setattr(llm, "get_page_response", fake_get_page_response)
    monkeypatch.setattr(llm, "ARTICLE_LINK_ENRICH_ENABLED", True)
    monkeypatch.setattr(llm, "ARTICLE_LINK_ENRICH_MAX_LINKS", 1)
    monkeypatch.setattr(llm, "ARTICLE_LINK_ENRICH_TIMEOUT", 2)
    monkeypatch.setattr(llm, "ARTICLE_LINK_ENRICH_MAX_TOTAL_CHARS", 180)
    monkeypatch.setattr(llm, "ARTICLE_LINK_ENRICH_TRIGGER_CHARS", 2000)

    text = llm.fetch_article_text("https://example.com/post", max_chars=420)
    assert len(text) <= 420
    assert "Linked context:" in text
    assert "benchmark score reached 99 points" in text
    assert calls == ["https://example.com/post", "https://example.com/details"]


def test_fetch_article_text_does_not_follow_links_when_primary_is_long(monkeypatch):
    long_primary = " ".join(["main"] * 700)
    calls = []

    def fake_get_page_response(url, timeout=20, headers=None, stream=False, **kwargs):
        calls.append(url)
        if url == "https://example.com/post":
            return _DummyResponse(
                f'<article><p>{long_primary}</p><a href="https://example.com/details">details</a></article>'
            )
        raise RuntimeError("linked page should not be called")

    monkeypatch.setattr(llm, "get_page_response", fake_get_page_response)
    monkeypatch.setattr(llm, "ARTICLE_LINK_ENRICH_ENABLED", True)
    monkeypatch.setattr(llm, "ARTICLE_LINK_ENRICH_MAX_LINKS", 1)
    monkeypatch.setattr(llm, "ARTICLE_LINK_ENRICH_TRIGGER_CHARS", 120)

    text = llm.fetch_article_text("https://example.com/post", max_chars=300)
    assert len(text) <= 300
    assert "Linked context:" not in text
    assert calls == ["https://example.com/post"]


def test_fetch_article_text_enriches_from_extra_text_links(monkeypatch):
    calls = []

    def fake_get_page_response(url, timeout=20, headers=None, stream=False, **kwargs):
        calls.append(url)
        if url == "https://example.com/post":
            return _DummyResponse("<article><p>Short primary text.</p></article>")
        if url == "https://external.example.com/release":
            return _DummyResponse("<article><p>Release note says rollout starts on Monday with 3 features.</p></article>")
        raise RuntimeError("unexpected url")

    monkeypatch.setattr(llm, "get_page_response", fake_get_page_response)
    monkeypatch.setattr(llm, "ARTICLE_LINK_ENRICH_ENABLED", True)
    monkeypatch.setattr(llm, "ARTICLE_LINK_ENRICH_MAX_LINKS", 2)
    monkeypatch.setattr(llm, "ARTICLE_LINK_ENRICH_TIMEOUT", 2)
    monkeypatch.setattr(llm, "ARTICLE_LINK_ENRICH_MAX_TOTAL_CHARS", 200)
    monkeypatch.setattr(llm, "ARTICLE_LINK_ENRICH_TRIGGER_CHARS", 2000)

    text = llm.fetch_article_text(
        "https://example.com/post",
        max_chars=420,
        extra_text_for_links="More in release notes: https://external.example.com/release",
    )
    assert len(text) <= 420
    assert "Linked context:" in text
    assert "rollout starts on Monday with 3 features" in text
    assert calls == ["https://example.com/post", "https://external.example.com/release"]


def test_fetch_article_text_follows_meta_refresh_link_in_enrichment(monkeypatch):
    calls = []

    def fake_get_page_response(url, timeout=20, headers=None, stream=False, **kwargs):
        calls.append(url)
        if url == "https://x.com/post":
            return _DummyResponse("<article><p>x page is blocked for scraping</p></article>")
        if url == "https://t.co/abc123":
            return _DummyResponse(
                '<head><meta http-equiv="refresh" content="0;URL=https://docs.example.com/full-article"></head>'
            )
        if url == "https://docs.example.com/full-article":
            return _DummyResponse(
                "<article><p>Full article explains detection and prevention workflow with concrete metrics.</p></article>"
            )
        raise RuntimeError("unexpected url")

    monkeypatch.setattr(llm, "get_page_response", fake_get_page_response)
    monkeypatch.setattr(llm, "ARTICLE_LINK_ENRICH_ENABLED", True)
    monkeypatch.setattr(llm, "ARTICLE_LINK_ENRICH_MAX_LINKS", 2)
    monkeypatch.setattr(llm, "ARTICLE_LINK_ENRICH_TIMEOUT", 2)
    monkeypatch.setattr(llm, "ARTICLE_LINK_ENRICH_MAX_TOTAL_CHARS", 260)
    monkeypatch.setattr(llm, "ARTICLE_LINK_ENRICH_TRIGGER_CHARS", 2000)

    text = llm.fetch_article_text(
        "https://x.com/post",
        max_chars=480,
        extra_text_for_links="Read more: https://t.co/abc123",
    )
    assert "Linked context:" in text
    assert "detection and prevention workflow with concrete metrics" in text
    assert calls == [
        "https://x.com/post",
        "https://t.co/abc123",
        "https://docs.example.com/full-article",
    ]


def test_fetch_article_text_builds_nitter_self_thread_context_from_rss(monkeypatch):
    calls = []
    rss_url = "https://nitter.net/emollick/rss"
    target_url = "https://x.com/emollick/status/2028712251796967464?s=46"
    rss_xml = """
<rss><channel>
<item>
  <title>R to @emollick: There was a two year long steady growth period from GPT-4 to the next big leap.</title>
  <link>https://nitter.net/emollick/status/2028712251796967464#m</link>
  <description><![CDATA[There was a two year long steady growth period from GPT-4 to the next big leap.]]></description>
</item>
<item>
  <title>From an AI user perspective, the four big leaps so far in ability include GPT-3.5, GPT-4, reasoners, and workable agentic systems.</title>
  <link>https://nitter.net/emollick/status/2028711087504326662#m</link>
  <description><![CDATA[From an AI user perspective, the four big leaps so far in ability include GPT-3.5, GPT-4, reasoners, and workable agentic systems.]]></description>
</item>
</channel></rss>
""".strip()

    def fake_get_page_response(url, timeout=20, headers=None, stream=False, **kwargs):
        calls.append(url)
        if url == rss_url:
            return _DummyResponse(rss_xml)
        raise RuntimeError("status page should not be fetched when thread context is available")

    monkeypatch.setattr(llm, "get_page_response", fake_get_page_response)
    monkeypatch.setattr(llm, "_NITTER_THREAD_CACHE", {})
    monkeypatch.setattr(llm, "NITTER_BASE_URLS", ["https://nitter.net"])
    monkeypatch.setattr(llm, "NITTER_BASE_URL", "")

    text = llm.fetch_article_text(target_url, max_chars=1200)
    assert text.startswith("Thread by @emollick:")
    assert "R to @emollick" not in text
    assert text.index("From an AI user perspective") < text.index("There was a two year long steady growth period")
    assert calls == [rss_url]


def test_fetch_article_text_nitter_falls_back_to_page_when_status_not_in_rss(monkeypatch):
    calls = []
    rss_url = "https://nitter.net/emollick/rss"
    target_url = "https://x.com/emollick/status/999999?s=46"
    rss_xml = """
<rss><channel>
<item>
  <title>Some other post</title>
  <link>https://nitter.net/emollick/status/111111#m</link>
  <description><![CDATA[Some other post]]></description>
</item>
</channel></rss>
""".strip()

    def fake_get_page_response(url, timeout=20, headers=None, stream=False, **kwargs):
        calls.append(url)
        if url == rss_url:
            return _DummyResponse(rss_xml)
        if url == target_url:
            return _DummyResponse("<article><p>Status page fallback content for target tweet.</p></article>")
        raise RuntimeError("unexpected url")

    monkeypatch.setattr(llm, "get_page_response", fake_get_page_response)
    monkeypatch.setattr(llm, "_NITTER_THREAD_CACHE", {})
    monkeypatch.setattr(llm, "NITTER_BASE_URLS", ["https://nitter.net"])
    monkeypatch.setattr(llm, "NITTER_BASE_URL", "")

    text = llm.fetch_article_text(target_url, max_chars=480)
    assert "Status page fallback content for target tweet." in text
    assert calls == [rss_url, target_url]


def test_fetch_article_text_nitter_thread_enriches_linked_urls(monkeypatch):
    calls = []
    rss_url = "https://nitter.net/emollick/rss"
    target_url = "https://x.com/emollick/status/2028712251796967464?s=46"
    linked_url = "https://example.com/analysis"
    rss_xml = f"""
<rss><channel>
<item>
  <title>R to @emollick: The benchmark discussion is in detail at {linked_url}</title>
  <link>https://nitter.net/emollick/status/2028712251796967464#m</link>
  <description><![CDATA[The benchmark discussion is in detail at <a href="{linked_url}">{linked_url}</a>.]]></description>
</item>
<item>
  <title>Root tweet about benchmark framing.</title>
  <link>https://nitter.net/emollick/status/2028711087504326662#m</link>
  <description><![CDATA[Root tweet about benchmark framing.]]></description>
</item>
</channel></rss>
""".strip()

    def fake_get_page_response(url, timeout=20, headers=None, stream=False, **kwargs):
        calls.append(url)
        if url == rss_url:
            return _DummyResponse(rss_xml)
        if url == linked_url:
            return _DummyResponse(
                "<article><p>Linked page confirms concrete benchmark context and evaluation criteria.</p></article>"
            )
        raise RuntimeError("unexpected url")

    monkeypatch.setattr(llm, "get_page_response", fake_get_page_response)
    monkeypatch.setattr(llm, "_NITTER_THREAD_CACHE", {})
    monkeypatch.setattr(llm, "NITTER_BASE_URLS", ["https://nitter.net"])
    monkeypatch.setattr(llm, "NITTER_BASE_URL", "")
    monkeypatch.setattr(llm, "ARTICLE_LINK_ENRICH_ENABLED", True)
    monkeypatch.setattr(llm, "ARTICLE_LINK_ENRICH_MAX_LINKS", 2)
    monkeypatch.setattr(llm, "ARTICLE_LINK_ENRICH_TIMEOUT", 2)
    monkeypatch.setattr(llm, "ARTICLE_LINK_ENRICH_MAX_TOTAL_CHARS", 200)
    monkeypatch.setattr(llm, "ARTICLE_LINK_ENRICH_TRIGGER_CHARS", 1)

    text = llm.fetch_article_text(target_url, max_chars=720)
    assert "Thread by @emollick:" in text
    assert "Linked context:" in text
    assert "benchmark context and evaluation criteria" in text
    assert calls == [rss_url, linked_url]


def test_fetch_article_text_uses_microsoft_source_fallback_for_blocked_page(monkeypatch):
    calls = []
    blocked_url = "https://www.axios.com/2026/03/09/microsoft-copilot-cowork-anthropic"

    def fake_get_page_response(url, timeout=20, headers=None, stream=False, **kwargs):
        calls.append(url)
        if url == blocked_url:
            return None
        raise RuntimeError("unexpected url")

    monkeypatch.setattr(llm, "get_page_response", fake_get_page_response)
    monkeypatch.setattr(llm, "ARTICLE_LINK_ENRICH_ENABLED", False)
    monkeypatch.setattr(llm_text, "_MICROSOFT_SOURCE_ENRICH_CACHE", {})
    monkeypatch.setattr(
        llm_text,
        "_fetch_microsoft_source_enrichment_items",
        lambda: [
            {
                "title": "How Phi-4 AI model learns to see, reason and stay efficient",
                "link": "https://news.microsoft.com/source/features/ai/how-phi-4-ai-model-learns-to-see-reason-and-stay-efficient/",
                "description": "Tags: AI",
                "tokens": {"phi", "model", "ai", "reason", "efficient", "microsoft"},
            },
            {
                "title": "Copilot Cowork: A new way of getting work done",
                "link": "https://www.microsoft.com/en-us/microsoft-365/blog/2026/03/09/copilot-cowork-a-new-way-of-getting-work-done/",
                "description": "Tags: AI, Microsoft 365, Work",
                "tokens": {"copilot", "cowork", "microsoft", "getting", "work", "done"},
            }
        ],
    )

    text = llm.fetch_article_text(
        blocked_url,
        max_chars=240,
        extra_text_for_links="Anthropic invented the product that threatened Microsoft's software business, then Microsoft turned it into a Copilot feature.",
    )

    assert "Primary source title: Copilot Cowork: A new way of getting work done." in text
    assert calls == [blocked_url]


def test_fetch_article_text_does_not_attach_wrong_microsoft_source_title(monkeypatch):
    calls = []
    blocked_url = "https://www.axios.com/2026/03/09/microsoft-opens-new-campus"

    def fake_get_page_response(url, timeout=20, headers=None, stream=False, **kwargs):
        calls.append(url)
        if url == blocked_url:
            return None
        raise RuntimeError("unexpected url")

    monkeypatch.setattr(llm, "get_page_response", fake_get_page_response)
    monkeypatch.setattr(llm, "ARTICLE_LINK_ENRICH_ENABLED", False)
    monkeypatch.setattr(llm_text, "_MICROSOFT_SOURCE_ENRICH_CACHE", {})
    monkeypatch.setattr(
        llm_text,
        "_fetch_microsoft_source_enrichment_items",
        lambda: [
            {
                "title": "Copilot Cowork: A new way of getting work done",
                "link": "https://www.microsoft.com/en-us/microsoft-365/blog/2026/03/09/copilot-cowork-a-new-way-of-getting-work-done/",
                "description": "Tags: AI, Microsoft 365, Work",
                "tokens": {"copilot", "cowork", "microsoft", "getting", "work", "done"},
            }
        ],
    )

    text = llm.fetch_article_text(
        blocked_url,
        max_chars=240,
        extra_text_for_links="Microsoft announced a new real-estate expansion and office opening.",
    )

    assert text == ""
    assert calls == [blocked_url]
