# -*- coding: utf-8 -*-
import config
import rss
from rss import RssItem


def _item_no_date() -> RssItem:
    return RssItem(
        title="Example title",
        link="https://example.com/news/alpha",
        pub_date="",
        description="desc",
        dedupe_key="https://example.com/news/alpha",
        callback_key="c_example_alpha",
        feed_url="https://example.com/sitemap.xml",
    )


def test_get_all_parser_items_enriches_missing_date_from_page(monkeypatch):
    monkeypatch.setattr(config, "PARSER_MAX_AGE_DAYS", 90)
    monkeypatch.setattr(config, "get_parser_sources", lambda: [{"type": "sitemap", "url": "https://example.com/sitemap.xml"}])
    monkeypatch.setattr(rss, "_fetch_one_parser_source", lambda src, fetch_og, max_age: ("example", [_item_no_date()]))
    monkeypatch.setattr(
        rss,
        "_resolve_pub_date_from_page",
        lambda link: ("2026-02-25T10:00:00+00:00", "meta:article:published_time"),
    )

    out = rss.get_all_parser_items(fetch_og=False)

    assert len(out) == 1
    assert out[0].pub_date == "2026-02-25T10:00:00+00:00"
    assert out[0].pub_date_source == "source_page:meta:article:published_time"


def test_get_all_parser_items_drops_item_when_no_date_after_enrichment(monkeypatch):
    monkeypatch.setattr(config, "PARSER_MAX_AGE_DAYS", 90)
    monkeypatch.setattr(config, "get_parser_sources", lambda: [{"type": "sitemap", "url": "https://example.com/sitemap.xml"}])
    monkeypatch.setattr(rss, "_fetch_one_parser_source", lambda src, fetch_og, max_age: ("example", [_item_no_date()]))
    monkeypatch.setattr(rss, "_resolve_pub_date_from_page", lambda link: ("", "not_found"))

    out = rss.get_all_parser_items(fetch_og=False)

    assert out == []


def test_fetch_one_parser_source_labels_qwen_and_passes_max_age(monkeypatch):
    called = {"max_age": None}

    def _fake_qwen(*, max_age_days=None):
        called["max_age"] = max_age_days
        return []

    monkeypatch.setattr(rss, "fetch_feed_qwen_news", _fake_qwen)
    label, items = rss._fetch_one_parser_source({"type": "qwen_news"}, fetch_og=False, max_age=37)

    assert label == "qwen_news"
    assert items == []
    assert called["max_age"] == 37


def test_fetch_one_parser_source_labels_openai_news_and_passes_max_age(monkeypatch):
    called = {"max_age": None}

    def _fake_openai(*, max_age_days=None):
        called["max_age"] = max_age_days
        return []

    monkeypatch.setattr(rss, "fetch_feed_openai_news", _fake_openai)
    label, items = rss._fetch_one_parser_source({"type": "openai_news"}, fetch_og=False, max_age=19)

    assert label == "openai_news"
    assert items == []
    assert called["max_age"] == 19


def test_fetch_one_parser_source_labels_techcrunch_feed_and_passes_max_age(monkeypatch):
    called = {"max_age": None}

    def _fake_tc(*, max_age_days=None):
        called["max_age"] = max_age_days
        return []

    monkeypatch.setattr(rss, "fetch_feed_techcrunch_ai", _fake_tc)
    label, items = rss._fetch_one_parser_source({"type": "techcrunch_ai_feed"}, fetch_og=False, max_age=11)

    assert label == "techcrunch_ai_feed"
    assert items == []
    assert called["max_age"] == 11


def test_fetch_one_parser_source_labels_cnbc_feed_and_passes_max_age(monkeypatch):
    called = {"max_age": None}

    def _fake_cnbc(*, max_age_days=None):
        called["max_age"] = max_age_days
        return []

    monkeypatch.setattr(rss, "fetch_feed_cnbc_ai", _fake_cnbc)
    label, items = rss._fetch_one_parser_source({"type": "cnbc_ai_feed"}, fetch_og=False, max_age=13)

    assert label == "cnbc_ai_feed"
    assert items == []
    assert called["max_age"] == 13


def test_fetch_one_parser_source_labels_openai_codex_changelog_and_passes_max_age(monkeypatch):
    called = {"max_age": None}

    def _fake_codex(*, max_age_days=None):
        called["max_age"] = max_age_days
        return []

    monkeypatch.setattr(rss, "fetch_feed_openai_codex_changelog", _fake_codex)
    label, items = rss._fetch_one_parser_source({"type": "openai_codex_changelog"}, fetch_og=False, max_age=9)

    assert label == "openai_codex_changelog"
    assert items == []
    assert called["max_age"] == 9


def test_fetch_one_parser_source_labels_time_ai_feed_and_passes_max_age(monkeypatch):
    called = {"max_age": None}

    def _fake_time(*, max_age_days=None):
        called["max_age"] = max_age_days
        return []

    monkeypatch.setattr(rss, "fetch_feed_time_ai", _fake_time)
    label, items = rss._fetch_one_parser_source({"type": "time_ai_feed"}, fetch_og=False, max_age=8)

    assert label == "time_ai_feed"
    assert items == []
    assert called["max_age"] == 8


def test_fetch_one_parser_source_labels_wsj_ai_feed_and_passes_max_age(monkeypatch):
    called = {"max_age": None}

    def _fake_wsj(*, max_age_days=None):
        called["max_age"] = max_age_days
        return []

    monkeypatch.setattr(rss, "fetch_feed_wsj_ai", _fake_wsj)
    label, items = rss._fetch_one_parser_source({"type": "wsj_ai_feed"}, fetch_og=False, max_age=10)

    assert label == "wsj_ai_feed"
    assert items == []
    assert called["max_age"] == 10


def test_fetch_feed_openai_codex_changelog_uses_anchor_in_dedupe_key(monkeypatch):
    items = [
        RssItem(
            title="Codex app",
            link="https://developers.openai.com/codex/changelog/#codex-2026-02-17-app-mdx",
            pub_date="2026-02-17T00:00:00+00:00",
            description="d1",
            dedupe_key="https://developers.openai.com/codex/changelog",
            callback_key="c1",
            feed_url="https://example.com",
        ),
        RssItem(
            title="Codex app",
            link="https://developers.openai.com/codex/changelog/#codex-2026-02-12-app-mdx",
            pub_date="2026-02-12T00:00:00+00:00",
            description="d2",
            dedupe_key="https://developers.openai.com/codex/changelog",
            callback_key="c2",
            feed_url="https://example.com",
        ),
    ]

    monkeypatch.setattr(rss, "fetch_feed", lambda _url: list(items))
    out = rss.fetch_feed_openai_codex_changelog(max_age_days=365)

    keys = [i.dedupe_key for i in out]
    assert len(set(keys)) == 2
    assert any(k.endswith("#codex-2026-02-17-app-mdx") for k in keys)
    assert any(k.endswith("#codex-2026-02-12-app-mdx") for k in keys)
