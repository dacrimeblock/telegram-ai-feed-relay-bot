# -*- coding: utf-8 -*-
import json
from datetime import datetime, timedelta, timezone

import config
import rss


def test_get_parser_sources_parses_qwen_news_token():
    config.PARSER_SOURCES_FILE.write_text(
        (
            "blog_google\nopenai_news\nqwen_news\nclaude_release_notes\nopenai_codex_changelog\n"
            "time_ai_feed\ntechcrunch_ai_feed\nai_news_feed\nthe_decoder_feed\nhf_blog_feed\n"
            "midjourney_updates_feed\nwindsurf_blog_feed\nstability_news_feed\nmicrosoft_source_feed\n"
            "https://example.com/sitemap.xml||/news\n"
        ),
        encoding="utf-8",
    )
    sources = config.get_parser_sources()
    assert {"type": "openai_news"} in sources
    assert {"type": "qwen_news"} in sources
    assert {"type": "claude_release_notes"} in sources
    assert {"type": "openai_codex_changelog"} in sources
    assert {"type": "time_ai_feed"} in sources
    assert {"type": "techcrunch_ai_feed"} in sources
    assert {"type": "ai_news_feed"} in sources
    assert {"type": "the_decoder_feed"} in sources
    assert {"type": "hf_blog_feed"} in sources
    assert {"type": "midjourney_updates_feed"} in sources
    assert {"type": "windsurf_blog_feed"} in sources
    assert {"type": "stability_news_feed"} in sources
    assert {"type": "microsoft_source_feed"} in sources


def test_save_parser_sources_writes_qwen_news_token():
    config.save_parser_sources(
        [
            {"type": "openai_news"},
            {"type": "qwen_news"},
            {"type": "claude_release_notes"},
            {"type": "openai_codex_changelog"},
            {"type": "time_ai_feed"},
            {"type": "ai_news_feed"},
            {"type": "the_decoder_feed"},
            {"type": "microsoft_source_feed"},
        ]
    )
    raw = config.PARSER_SOURCES_FILE.read_text(encoding="utf-8")
    assert "openai_news" in raw.splitlines()
    assert "qwen_news" in raw.splitlines()
    assert "claude_release_notes" in raw.splitlines()
    assert "openai_codex_changelog" in raw.splitlines()
    assert "time_ai_feed" in raw.splitlines()
    assert "ai_news_feed" in raw.splitlines()
    assert "the_decoder_feed" in raw.splitlines()
    assert "microsoft_source_feed" in raw.splitlines()


def test_get_parser_sources_maps_legacy_sitemaps_to_new_adapter_tokens():
    config.PARSER_SOURCES_FILE.write_text(
        (
            "https://the-decoder.com/sitemap.xml\n"
            "https://www.artificialintelligence-news.com/sitemap.xml\n"
            "https://time.com/tag/ai/\n"
            "https://techcrunch.com/sitemap.xml||artificial-intelligence\n"
            "https://huggingface.co/sitemap.xml||/blog\n"
            "https://updates.midjourney.com/sitemap.xml\n"
            "https://stability.ai/sitemap.xml||/news\n"
        ),
        encoding="utf-8",
    )
    sources = config.get_parser_sources()
    types = {s.get("type") for s in sources}
    assert "the_decoder_feed" in types
    assert "ai_news_feed" in types
    assert "time_ai_feed" in types
    assert "techcrunch_ai_feed" in types
    assert "hf_blog_feed" in types
    assert "midjourney_updates_feed" in types
    assert "stability_news_feed" in types


def test_fetch_feed_qwen_news_maps_items(monkeypatch):
    payload = [
        {
            "id": "abc123",
            "title": "Qwen 3.5",
            "date": "2026-02-24T19:10:00.000Z",
            "description": "Release: new model.",
            "cover": "https://cdn.example.com/qwen35.png",
            "tokenLinks": "https://docs.qwenlm.ai/news/qwen-3-5/index.json",
        }
    ]

    class _FakeResp:
        def __init__(self, data):
            self._data = data

        def read(self):
            return json.dumps(self._data).encode("utf-8")

    def _fake_urlopen(_request, timeout=0):
        assert timeout == 20
        return _FakeResp(payload)

    monkeypatch.setattr(rss, "urlopen", _fake_urlopen)
    items = rss.fetch_feed_qwen_news()

    assert len(items) == 1
    item = items[0]
    assert item.title == "Qwen 3.5"
    assert item.link == "https://qwen.ai/blog?id=abc123"
    assert item.feed_url == rss.QWEN_NEWS_API_URL
    assert item.media_url == "https://cdn.example.com/qwen35.png"
    assert item.callback_key.startswith("c_")


def test_fetch_feed_qwen_news_uses_article_id_for_dedupe(monkeypatch):
    payload = [
        {
            "id": "id-one",
            "title": "Qwen update one",
            "date": "2026-02-24T19:10:00.000Z",
            "description": "Release 1",
        },
        {
            "id": "id-two",
            "title": "Qwen update two",
            "date": "2026-02-24T19:20:00.000Z",
            "description": "Release 2",
        },
    ]

    class _FakeResp:
        def __init__(self, data):
            self._data = data

        def read(self):
            return json.dumps(self._data).encode("utf-8")

    monkeypatch.setattr(rss, "urlopen", lambda _request, timeout=0: _FakeResp(payload))
    items = rss.fetch_feed_qwen_news()

    assert len(items) == 2
    assert len({i.dedupe_key for i in items}) == 2
    assert {i.dedupe_key for i in items} == {"qwen:id-one", "qwen:id-two"}


def test_fetch_feed_qwen_news_respects_max_age(monkeypatch):
    now = datetime.now(timezone.utc)
    payload = [
        {
            "id": "fresh",
            "title": "Qwen fresh",
            "date": now.isoformat().replace("+00:00", "Z"),
            "description": "Fresh update",
        },
        {
            "id": "old",
            "title": "Qwen old",
            "date": (now - timedelta(days=40)).isoformat().replace("+00:00", "Z"),
            "description": "Old update",
        },
    ]

    class _FakeResp:
        def __init__(self, data):
            self._data = data

        def read(self):
            return json.dumps(self._data).encode("utf-8")

    monkeypatch.setattr(rss, "urlopen", lambda _request, timeout=0: _FakeResp(payload))
    items = rss.fetch_feed_qwen_news(max_age_days=7)

    assert len(items) == 1
    assert items[0].dedupe_key == "qwen:fresh"


def test_fetch_feed_openai_news_relabels_feed_and_respects_age(monkeypatch):
    now = datetime.now(timezone.utc)
    fresh = rss.RssItem(
        title="OpenAI fresh",
        link="https://openai.com/index/fresh",
        pub_date=now.isoformat(),
        pub_date_source="feed_published",
        description="fresh",
        dedupe_key="fresh",
        callback_key="c_fresh",
        feed_url="https://openai.com/news/rss.xml",
    )
    old = rss.RssItem(
        title="OpenAI old",
        link="https://openai.com/index/old",
        pub_date=(now - timedelta(days=40)).isoformat(),
        pub_date_source="feed_published",
        description="old",
        dedupe_key="old",
        callback_key="c_old",
        feed_url="https://openai.com/news/rss.xml",
    )

    monkeypatch.setattr(rss, "fetch_feed", lambda _url: [fresh, old])
    items = rss.fetch_feed_openai_news(max_age_days=7)

    assert len(items) == 1
    assert items[0].dedupe_key == "fresh"
    assert items[0].feed_url == "parser:openai_news"


def test_fetch_feed_techcrunch_ai_relabels_feed(monkeypatch):
    now = datetime.now(timezone.utc)
    fresh = rss.RssItem(
        title="TechCrunch AI fresh",
        link="https://techcrunch.com/2026/02/26/example",
        pub_date=now.isoformat(),
        pub_date_source="feed_published",
        description="fresh",
        dedupe_key="fresh_tc",
        callback_key="c_fresh_tc",
        feed_url="https://techcrunch.com/category/artificial-intelligence/feed/",
    )

    monkeypatch.setattr(rss, "fetch_feed", lambda _url: [fresh])
    items = rss.fetch_feed_techcrunch_ai(max_age_days=7)

    assert len(items) == 1
    assert items[0].feed_url == "parser:techcrunch_ai_feed"


def test_fetch_feed_microsoft_source_filters_noise_and_relabels_feed(monkeypatch):
    now = datetime.now(timezone.utc)
    keep = rss.RssItem(
        title="Copilot Cowork: A new way of getting work done",
        link="https://www.microsoft.com/en-us/microsoft-365/blog/2026/03/09/copilot-cowork-a-new-way-of-getting-work-done/",
        pub_date=now.isoformat(),
        pub_date_source="feed_published",
        description="Tags: AI, Microsoft 365, Work",
        dedupe_key="ms_keep",
        callback_key="c_ms_keep",
        feed_url="https://news.microsoft.com/source/feed/",
    )
    linkedin_noise = rss.RssItem(
        title="LinkedIn post from Microsoft leader",
        link="https://www.linkedin.com/posts/example",
        pub_date=now.isoformat(),
        pub_date_source="feed_published",
        description="Tags: AI, LinkedIn Post",
        dedupe_key="ms_li",
        callback_key="c_ms_li",
        feed_url="https://news.microsoft.com/source/feed/",
    )
    non_ai = rss.RssItem(
        title="Microsoft opens a new office campus",
        link="https://news.microsoft.com/2026/03/09/microsoft-opens-campus/",
        pub_date=now.isoformat(),
        pub_date_source="feed_published",
        description="Tags: Corporate News",
        dedupe_key="ms_non_ai",
        callback_key="c_ms_non_ai",
        feed_url="https://news.microsoft.com/source/feed/",
    )

    monkeypatch.setattr(rss, "fetch_feed", lambda _url: [keep, linkedin_noise, non_ai])
    items = rss.fetch_feed_microsoft_source(max_age_days=7)

    assert len(items) == 1
    assert items[0].title == keep.title
    assert items[0].feed_url == "parser:microsoft_source_feed"
