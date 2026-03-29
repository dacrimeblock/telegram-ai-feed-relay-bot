# -*- coding: utf-8 -*-
from datetime import datetime, timedelta, timezone

import bot
import pytest


@pytest.fixture(autouse=True)
def _disable_parser_seed_new_sources(monkeypatch):
    monkeypatch.setattr("helpers.ingest_helpers.PARSER_AUTOPUBLISH_SEED_NEW_SOURCES", False)


def _mk_item(
    key: str,
    pub_dt: datetime,
    feed_url: str,
    pub_date_source: str = "publication_date",
) -> bot.RssItem:
    return bot.RssItem(
        title=f"title-{key}",
        link=f"https://example.com/{key}",
        pub_date=pub_dt.isoformat(),
        description="desc",
        dedupe_key=f"dedupe-{key}",
        callback_key=f"cb-{key}",
        pub_date_source=pub_date_source,
        feed_url=feed_url,
    )


def test_parser_autopublish_disabled_ignores_parser_items(monkeypatch):
    called = {"parser": 0}

    def _parser_items():
        called["parser"] += 1
        return []

    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_ENABLED", False)
    monkeypatch.setattr(bot, "RSS_URL", "")
    monkeypatch.setattr(bot, "WEBSITES_RSS_URL", "")
    monkeypatch.setattr(bot, "WEBSITES_RSS_URLS", [])
    monkeypatch.setattr(bot, "get_all_github_release_items", lambda: [])
    monkeypatch.setattr(bot, "get_all_hf_hub_items", lambda: [])
    monkeypatch.setattr(bot, "get_all_parser_items", _parser_items)

    items, stats = bot._items_for_auto_publish_with_stats(lookback_days=2)

    assert items == []
    assert called["parser"] == 0
    assert stats.get("source_parser") == 0
    assert stats.get("parser_candidates_total") == 0


def test_parser_autopublish_safe_mode_applies_allowlist_age_and_limit(monkeypatch):
    now = datetime.now(timezone.utc)
    allowed_feed = "https://allowed.example/sitemap.xml"
    disallowed_feed = "https://noise.example/sitemap.xml"

    parser_items = [
        _mk_item("allowed-new", now - timedelta(hours=1), allowed_feed),
        _mk_item("allowed-second", now - timedelta(hours=2), allowed_feed),
        _mk_item("blocked-source", now - timedelta(hours=1), disallowed_feed),
        _mk_item("blocked-age", now - timedelta(hours=12), allowed_feed),
    ]

    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_ENABLED", True)
    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_ALLOWLIST", [allowed_feed])
    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_MAX_AGE_HOURS", 6)
    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_MAX_PER_RUN", 1)
    monkeypatch.setattr(bot, "RSS_URL", "")
    monkeypatch.setattr(bot, "WEBSITES_RSS_URL", "")
    monkeypatch.setattr(bot, "WEBSITES_RSS_URLS", [])
    monkeypatch.setattr(bot, "get_all_github_release_items", lambda: [])
    monkeypatch.setattr(bot, "get_all_hf_hub_items", lambda: [])
    monkeypatch.setattr(bot, "get_all_parser_items", lambda: list(parser_items))

    items, stats = bot._items_for_auto_publish_with_stats(lookback_days=7)

    assert len(items) == 1
    assert items[0].link.endswith("/allowed-new")
    assert stats.get("source_parser") == 1
    assert stats.get("parser_candidates_total") == 4
    assert stats.get("parser_dropped_allowlist") == 1
    assert stats.get("parser_dropped_source_date_missing") == 0
    assert stats.get("parser_dropped_age") == 1
    assert stats.get("parser_dropped_limit") == 1
    assert stats.get("parser_selected") == 1


def test_parser_autopublish_lastmod_requires_source_page_date_when_strict(monkeypatch):
    now = datetime.now(timezone.utc)
    allowed_feed = "https://allowed.example/sitemap.xml"
    parser_items = [
        _mk_item(
            "lastmod-republished",
            now - timedelta(hours=1),
            allowed_feed,
            pub_date_source="lastmod",
        ),
    ]

    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_ENABLED", True)
    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_ALLOWLIST", [allowed_feed])
    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_MAX_AGE_HOURS", 24)
    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_MAX_PER_RUN", 5)
    monkeypatch.setattr(bot, "PARSER_SOURCE_DATE_STRICT", True)
    monkeypatch.setattr(bot, "SOURCE_DATE_CHECK_ENABLED", True)
    monkeypatch.setattr(bot, "_resolve_source_publication_ts_from_page", lambda _link: (0.0, "not_found"))
    monkeypatch.setattr(bot, "RSS_URL", "")
    monkeypatch.setattr(bot, "WEBSITES_RSS_URL", "")
    monkeypatch.setattr(bot, "WEBSITES_RSS_URLS", [])
    monkeypatch.setattr(bot, "get_all_github_release_items", lambda: [])
    monkeypatch.setattr(bot, "get_all_hf_hub_items", lambda: [])
    monkeypatch.setattr(bot, "get_all_parser_items", lambda: list(parser_items))

    items, stats = bot._items_for_auto_publish_with_stats(lookback_days=7)

    assert items == []
    assert stats.get("parser_dropped_source_date_missing") == 1


def test_parser_autopublish_lastmod_fail_opens_for_anthropic_timeout(monkeypatch):
    now = datetime.now(timezone.utc)
    allowed_feed = "https://www.anthropic.com/sitemap.xml"
    parser_items = [
        bot.RssItem(
            title="fresh-anthropic",
            link="https://www.anthropic.com/research/fresh-item",
            pub_date=(now - timedelta(hours=1)).isoformat(),
            description="desc",
            dedupe_key="dedupe-fresh-anthropic",
            callback_key="cb-fresh-anthropic",
            pub_date_source="lastmod",
            feed_url=allowed_feed,
        ),
    ]

    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_ENABLED", True)
    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_ALLOWLIST", [allowed_feed])
    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_MAX_AGE_HOURS", 24)
    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_MAX_PER_RUN", 5)
    monkeypatch.setattr(bot, "PARSER_SOURCE_DATE_STRICT", True)
    monkeypatch.setattr(bot, "SOURCE_DATE_CHECK_ENABLED", True)
    monkeypatch.setattr(bot, "RSS_URL", "")
    monkeypatch.setattr(bot, "WEBSITES_RSS_URL", "")
    monkeypatch.setattr(bot, "WEBSITES_RSS_URLS", [])
    monkeypatch.setattr(bot, "get_all_github_release_items", lambda: [])
    monkeypatch.setattr(bot, "get_all_hf_hub_items", lambda: [])
    monkeypatch.setattr(bot, "get_all_parser_items", lambda: list(parser_items))
    monkeypatch.setattr(bot, "_resolve_source_publication_ts_from_page", lambda _link: (0.0, "error:ReadTimeout"))

    items, stats = bot._items_for_auto_publish_with_stats(lookback_days=2)

    assert len(items) == 1
    assert items[0].link.endswith("/fresh-item")
    assert items[0].pub_date_source == "source_page:feed_fail_open"
    assert stats.get("parser_dropped_source_date_missing") == 0


def test_parser_autopublish_lastmod_uses_verified_source_date_when_available(monkeypatch):
    now = datetime.now(timezone.utc)
    allowed_feed = "https://allowed.example/sitemap.xml"
    parser_items = [
        _mk_item(
            "lastmod-needs-verify",
            now - timedelta(days=10),
            allowed_feed,
            pub_date_source="lastmod",
        ),
    ]
    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_ENABLED", True)
    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_ALLOWLIST", [allowed_feed])
    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_MAX_AGE_HOURS", 24)
    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_MAX_PER_RUN", 5)
    monkeypatch.setattr(bot, "PARSER_SOURCE_DATE_STRICT", True)
    monkeypatch.setattr(bot, "SOURCE_DATE_CHECK_ENABLED", True)
    monkeypatch.setattr(
        bot,
        "_resolve_source_publication_ts_from_page",
        lambda _link: ((now - timedelta(hours=1)).timestamp(), "meta:article:published_time"),
    )
    monkeypatch.setattr(bot, "RSS_URL", "")
    monkeypatch.setattr(bot, "WEBSITES_RSS_URL", "")
    monkeypatch.setattr(bot, "WEBSITES_RSS_URLS", [])
    monkeypatch.setattr(bot, "get_all_github_release_items", lambda: [])
    monkeypatch.setattr(bot, "get_all_hf_hub_items", lambda: [])
    monkeypatch.setattr(bot, "get_all_parser_items", lambda: list(parser_items))

    items, stats = bot._items_for_auto_publish_with_stats(lookback_days=2)

    assert len(items) == 1
    assert items[0].pub_date_source.startswith("source_page:")
    assert stats.get("parser_dropped_source_date_missing") == 0


def test_ingest_websites_parser_fail_opens_for_anthropic_timeout(monkeypatch):
    now = datetime.now(timezone.utc)
    allowed_feed = "https://www.anthropic.com/sitemap.xml"
    parser_items = [
        bot.RssItem(
            title="fresh-anthropic",
            link="https://www.anthropic.com/news/fresh-item",
            pub_date=(now - timedelta(minutes=30)).isoformat(),
            description="desc",
            dedupe_key="dedupe-fresh-anthropic-ingest",
            callback_key="cb-fresh-anthropic-ingest",
            pub_date_source="lastmod",
            feed_url=allowed_feed,
        ),
    ]

    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_ENABLED", True)
    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_ALLOWLIST", [allowed_feed])
    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_MAX_AGE_HOURS", 24)
    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_MAX_PER_RUN", 5)
    monkeypatch.setattr(bot, "PARSER_SOURCE_DATE_STRICT", True)
    monkeypatch.setattr(bot, "SOURCE_DATE_CHECK_ENABLED", True)
    monkeypatch.setattr(bot, "get_parser_sources", lambda: [{"type": "sitemap", "url": allowed_feed, "path_filter": "/news"}])
    monkeypatch.setattr(bot, "get_all_parser_items", lambda fetch_og=False, sources_override=None: list(parser_items))
    monkeypatch.setattr(bot, "_resolve_source_publication_ts_from_page", lambda _link: (0.0, "error:ReadTimeout"))

    items, stats = bot._ingest_fetch_websites_parser_items_with_stats(lookback_days=2)

    assert len(items) == 1
    assert items[0].link.endswith("/fresh-item")
    assert items[0].pub_date_source == "source_page:feed_fail_open"
    assert stats.get("parser_dropped_source_date_missing") == 0


def test_websites_rss_source_date_verification_blocks_old_item(monkeypatch):
    now = datetime.now(timezone.utc)
    websites_url = "https://rss.app/feeds/websites.xml"
    old_source_ts = (now - timedelta(days=8)).timestamp()
    rss_item = _mk_item(
        "websites-replayed",
        now - timedelta(hours=1),
        websites_url,
        pub_date_source="feed_published",
    )

    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_ENABLED", False)
    monkeypatch.setattr(bot, "WEBSITES_RSS_ENABLED", True)
    monkeypatch.setattr(bot, "WEBSITES_RSS_URL", websites_url)
    monkeypatch.setattr(bot, "WEBSITES_RSS_URLS", [websites_url])
    monkeypatch.setattr(bot, "WEBSITES_RSS_AUTOPUBLISH_ENABLED", True)
    monkeypatch.setattr(bot, "SOURCE_DATE_CHECK_ENABLED", True)
    monkeypatch.setattr(bot, "RSS_URL", "")
    monkeypatch.setattr(bot, "get_all_github_release_items", lambda: [])
    monkeypatch.setattr(bot, "get_all_hf_hub_items", lambda: [])
    monkeypatch.setattr(bot, "fetch_feed", lambda _url: [rss_item])
    monkeypatch.setattr(
        bot,
        "_resolve_source_publication_ts_from_page",
        lambda _link: (old_source_ts, "json:datepublished"),
    )

    items, stats = bot._items_for_auto_publish_with_stats(lookback_days=2)

    assert items == []
    assert stats.get("websites_dropped_source_date_old") == 1
    assert stats.get("websites_dropped_source_date_missing") == 0


def test_websites_rss_source_date_budget_limits_checks_per_feed(monkeypatch):
    now = datetime.now(timezone.utc)
    websites_url = "https://rss.app/feeds/websites.xml"
    rss_items = [
        _mk_item("first", now - timedelta(minutes=5), websites_url, pub_date_source="feed_published"),
        _mk_item("second", now - timedelta(minutes=6), websites_url, pub_date_source="feed_published"),
    ]

    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_ENABLED", False)
    monkeypatch.setattr(bot, "WEBSITES_RSS_ENABLED", True)
    monkeypatch.setattr(bot, "WEBSITES_RSS_URL", websites_url)
    monkeypatch.setattr(bot, "WEBSITES_RSS_URLS", [websites_url])
    monkeypatch.setattr(bot, "WEBSITES_RSS_AUTOPUBLISH_ENABLED", True)
    monkeypatch.setattr(bot, "WEBSITES_SOURCE_DATE_MAX_PER_FEED", 1)
    monkeypatch.setattr(bot, "SOURCE_DATE_CHECK_ENABLED", True)
    monkeypatch.setattr(bot, "RSS_URL", "")
    monkeypatch.setattr(bot, "get_all_github_release_items", lambda: [])
    monkeypatch.setattr(bot, "get_all_hf_hub_items", lambda: [])
    monkeypatch.setattr(bot, "fetch_feed", lambda _url: list(rss_items))
    monkeypatch.setattr(
        bot,
        "_resolve_source_publication_ts_from_page",
        lambda _link: (now.timestamp(), "json:datepublished"),
    )

    items, stats = bot._items_for_auto_publish_with_stats(lookback_days=2)

    assert len(items) == 1
    assert stats.get("websites_dropped_source_date_budget") == 1


def test_parser_autopublish_feed_published_is_trusted_without_source_fetch(monkeypatch):
    now = datetime.now(timezone.utc)
    parser_items = [
        _mk_item(
            "openai-news",
            now - timedelta(hours=1),
            "parser:openai_news",
            pub_date_source="feed_published",
        ),
    ]
    called = {"resolve": 0}

    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_ENABLED", True)
    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_ALLOWLIST", ["openai_news"])
    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_MAX_AGE_HOURS", 24)
    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_MAX_PER_RUN", 5)
    monkeypatch.setattr(bot, "PARSER_SOURCE_DATE_STRICT", True)
    monkeypatch.setattr(bot, "SOURCE_DATE_CHECK_ENABLED", True)
    monkeypatch.setattr(bot, "RSS_URL", "")
    monkeypatch.setattr(bot, "WEBSITES_RSS_URL", "")
    monkeypatch.setattr(bot, "WEBSITES_RSS_URLS", [])
    monkeypatch.setattr(bot, "get_all_github_release_items", lambda: [])
    monkeypatch.setattr(bot, "get_all_hf_hub_items", lambda: [])
    monkeypatch.setattr(bot, "get_all_parser_items", lambda: list(parser_items))

    def _should_not_call(_link):
        called["resolve"] += 1
        raise AssertionError("source-date resolver must not run for feed_published")

    monkeypatch.setattr(bot, "_resolve_source_publication_ts_from_page", _should_not_call)

    items, stats = bot._items_for_auto_publish_with_stats(lookback_days=2)

    assert len(items) == 1
    assert stats.get("parser_dropped_source_date_missing") == 0
    assert called["resolve"] == 0


def test_parser_autopublish_respects_source_date_budget(monkeypatch):
    now = datetime.now(timezone.utc)
    allowed_feed = "https://allowed.example/sitemap.xml"
    parser_items = [
        _mk_item(
            "needs-source-date-budget",
            now - timedelta(hours=1),
            allowed_feed,
            pub_date_source="lastmod",
        ),
    ]

    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_ENABLED", True)
    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_ALLOWLIST", [allowed_feed])
    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_MAX_AGE_HOURS", 24)
    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_MAX_PER_RUN", 5)
    monkeypatch.setattr(bot, "PARSER_SOURCE_DATE_STRICT", True)
    monkeypatch.setattr(bot, "SOURCE_DATE_CHECK_ENABLED", True)
    monkeypatch.setattr(bot, "PARSER_SOURCE_DATE_MAX_CHECKS_TOTAL", 0)
    monkeypatch.setattr(bot, "PARSER_SOURCE_DATE_MAX_CHECKS_PER_SOURCE", 0)
    monkeypatch.setattr(bot, "RSS_URL", "")
    monkeypatch.setattr(bot, "WEBSITES_RSS_URL", "")
    monkeypatch.setattr(bot, "WEBSITES_RSS_URLS", [])
    monkeypatch.setattr(bot, "get_all_github_release_items", lambda: [])
    monkeypatch.setattr(bot, "get_all_hf_hub_items", lambda: [])
    monkeypatch.setattr(bot, "get_all_parser_items", lambda: list(parser_items))

    def _must_not_call(_link):
        raise AssertionError("source-date resolver must not be called when budget is exhausted")

    monkeypatch.setattr(bot, "_resolve_source_publication_ts_from_page", _must_not_call)

    items, stats = bot._items_for_auto_publish_with_stats(lookback_days=2)

    assert items == []
    assert stats.get("parser_dropped_source_date_budget") == 1


def test_parser_autopublish_precheck_drops_old_item_without_source_date_fetch(monkeypatch):
    now = datetime.now(timezone.utc)
    allowed_feed = "https://allowed.example/sitemap.xml"
    parser_items = [
        _mk_item(
            "old-lastmod-item",
            now - timedelta(days=3),
            allowed_feed,
            pub_date_source="url_path",
        ),
    ]

    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_ENABLED", True)
    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_ALLOWLIST", [allowed_feed])
    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_MAX_AGE_HOURS", 24)
    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_MAX_PER_RUN", 5)
    monkeypatch.setattr(bot, "PARSER_SOURCE_DATE_STRICT", True)
    monkeypatch.setattr(bot, "SOURCE_DATE_CHECK_ENABLED", True)
    monkeypatch.setattr(bot, "RSS_URL", "")
    monkeypatch.setattr(bot, "WEBSITES_RSS_URL", "")
    monkeypatch.setattr(bot, "WEBSITES_RSS_URLS", [])
    monkeypatch.setattr(bot, "get_all_github_release_items", lambda: [])
    monkeypatch.setattr(bot, "get_all_hf_hub_items", lambda: [])
    monkeypatch.setattr(bot, "get_all_parser_items", lambda: list(parser_items))

    def _must_not_call(_link):
        raise AssertionError("source-date resolver must not run for clearly old item")

    monkeypatch.setattr(bot, "_resolve_source_publication_ts_from_page", _must_not_call)

    items, stats = bot._items_for_auto_publish_with_stats(lookback_days=2)

    assert items == []
    assert stats.get("parser_dropped_age") == 1


def test_parser_autopublish_legacy_allowlist_url_matches_new_adapter_marker(monkeypatch):
    now = datetime.now(timezone.utc)
    parser_items = [
        _mk_item(
            "techcrunch-adapter",
            now - timedelta(hours=1),
            "parser:techcrunch_ai_feed",
            pub_date_source="feed_published",
        ),
    ]

    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_ENABLED", True)
    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_ALLOWLIST", ["https://techcrunch.com/sitemap.xml"])
    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_MAX_AGE_HOURS", 24)
    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_MAX_PER_RUN", 5)
    monkeypatch.setattr(bot, "PARSER_SOURCE_DATE_STRICT", True)
    monkeypatch.setattr(bot, "SOURCE_DATE_CHECK_ENABLED", True)
    monkeypatch.setattr(bot, "RSS_URL", "")
    monkeypatch.setattr(bot, "WEBSITES_RSS_URL", "")
    monkeypatch.setattr(bot, "WEBSITES_RSS_URLS", [])
    monkeypatch.setattr(bot, "get_all_github_release_items", lambda: [])
    monkeypatch.setattr(bot, "get_all_hf_hub_items", lambda: [])
    monkeypatch.setattr(bot, "get_all_parser_items", lambda: list(parser_items))

    def _should_not_call(_link):
        raise AssertionError("source-date resolver must not run for feed_published")

    monkeypatch.setattr(bot, "_resolve_source_publication_ts_from_page", _should_not_call)

    items, stats = bot._items_for_auto_publish_with_stats(lookback_days=2)

    assert len(items) == 1
    assert items[0].feed_url == "parser:techcrunch_ai_feed"
    assert stats.get("parser_dropped_allowlist") == 0


def test_parser_autopublish_cnbc_legacy_allowlist_url_matches_adapter_marker(monkeypatch):
    now = datetime.now(timezone.utc)
    parser_items = [
        _mk_item(
            "cnbc-adapter",
            now - timedelta(hours=1),
            "parser:cnbc_ai_feed",
            pub_date_source="feed_published",
        ),
    ]

    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_ENABLED", True)
    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_ALLOWLIST", ["https://www.cnbc.com/ai-artificial-intelligence/"])
    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_MAX_AGE_HOURS", 24)
    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_MAX_PER_RUN", 5)
    monkeypatch.setattr(bot, "PARSER_SOURCE_DATE_STRICT", True)
    monkeypatch.setattr(bot, "SOURCE_DATE_CHECK_ENABLED", True)
    monkeypatch.setattr(bot, "RSS_URL", "")
    monkeypatch.setattr(bot, "WEBSITES_RSS_URL", "")
    monkeypatch.setattr(bot, "WEBSITES_RSS_URLS", [])
    monkeypatch.setattr(bot, "get_all_github_release_items", lambda: [])
    monkeypatch.setattr(bot, "get_all_hf_hub_items", lambda: [])
    monkeypatch.setattr(bot, "get_all_parser_items", lambda: list(parser_items))

    def _should_not_call(_link):
        raise AssertionError("source-date resolver must not run for feed_published")

    monkeypatch.setattr(bot, "_resolve_source_publication_ts_from_page", _should_not_call)

    items, stats = bot._items_for_auto_publish_with_stats(lookback_days=2)

    assert len(items) == 1
    assert items[0].feed_url == "parser:cnbc_ai_feed"
    assert stats.get("parser_dropped_allowlist") == 0


def test_parser_autopublish_codex_legacy_allowlist_url_matches_adapter_marker(monkeypatch):
    now = datetime.now(timezone.utc)
    parser_items = [
        _mk_item(
            "codex-adapter",
            now - timedelta(hours=1),
            "parser:openai_codex_changelog",
            pub_date_source="feed_published",
        ),
    ]

    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_ENABLED", True)
    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_ALLOWLIST", ["https://developers.openai.com/codex/changelog/"])
    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_MAX_AGE_HOURS", 24)
    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_MAX_PER_RUN", 5)
    monkeypatch.setattr(bot, "PARSER_SOURCE_DATE_STRICT", True)
    monkeypatch.setattr(bot, "SOURCE_DATE_CHECK_ENABLED", True)
    monkeypatch.setattr(bot, "RSS_URL", "")
    monkeypatch.setattr(bot, "WEBSITES_RSS_URL", "")
    monkeypatch.setattr(bot, "WEBSITES_RSS_URLS", [])
    monkeypatch.setattr(bot, "get_all_github_release_items", lambda: [])
    monkeypatch.setattr(bot, "get_all_hf_hub_items", lambda: [])
    monkeypatch.setattr(bot, "get_all_parser_items", lambda: list(parser_items))

    def _should_not_call(_link):
        raise AssertionError("source-date resolver must not run for feed_published")

    monkeypatch.setattr(bot, "_resolve_source_publication_ts_from_page", _should_not_call)

    items, stats = bot._items_for_auto_publish_with_stats(lookback_days=2)

    assert len(items) == 1
    assert items[0].feed_url == "parser:openai_codex_changelog"
    assert stats.get("parser_dropped_allowlist") == 0


def test_parser_autopublish_time_legacy_allowlist_url_matches_adapter_marker(monkeypatch):
    now = datetime.now(timezone.utc)
    parser_items = [
        _mk_item(
            "time-adapter",
            now - timedelta(hours=1),
            "parser:time_ai_feed",
            pub_date_source="feed_published",
        ),
    ]

    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_ENABLED", True)
    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_ALLOWLIST", ["https://time.com/tag/ai/"])
    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_MAX_AGE_HOURS", 24)
    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_MAX_PER_RUN", 5)
    monkeypatch.setattr(bot, "PARSER_SOURCE_DATE_STRICT", True)
    monkeypatch.setattr(bot, "SOURCE_DATE_CHECK_ENABLED", True)
    monkeypatch.setattr(bot, "RSS_URL", "")
    monkeypatch.setattr(bot, "WEBSITES_RSS_URL", "")
    monkeypatch.setattr(bot, "WEBSITES_RSS_URLS", [])
    monkeypatch.setattr(bot, "get_all_github_release_items", lambda: [])
    monkeypatch.setattr(bot, "get_all_hf_hub_items", lambda: [])
    monkeypatch.setattr(bot, "get_all_parser_items", lambda: list(parser_items))

    def _should_not_call(_link):
        raise AssertionError("source-date resolver must not run for feed_published")

    monkeypatch.setattr(bot, "_resolve_source_publication_ts_from_page", _should_not_call)

    items, stats = bot._items_for_auto_publish_with_stats(lookback_days=2)

    assert len(items) == 1
    assert items[0].feed_url == "parser:time_ai_feed"
    assert stats.get("parser_dropped_allowlist") == 0


def test_parser_autopublish_wsj_legacy_allowlist_url_matches_adapter_marker(monkeypatch):
    now = datetime.now(timezone.utc)
    parser_items = [
        _mk_item(
            "wsj-adapter",
            now - timedelta(hours=1),
            "parser:wsj_ai_feed",
            pub_date_source="feed_published",
        ),
    ]

    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_ENABLED", True)
    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_ALLOWLIST", ["https://www.wsj.com/tech/ai/"])
    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_MAX_AGE_HOURS", 24)
    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_MAX_PER_RUN", 5)
    monkeypatch.setattr(bot, "PARSER_SOURCE_DATE_STRICT", True)
    monkeypatch.setattr(bot, "SOURCE_DATE_CHECK_ENABLED", True)
    monkeypatch.setattr(bot, "RSS_URL", "")
    monkeypatch.setattr(bot, "WEBSITES_RSS_URL", "")
    monkeypatch.setattr(bot, "WEBSITES_RSS_URLS", [])
    monkeypatch.setattr(bot, "get_all_github_release_items", lambda: [])
    monkeypatch.setattr(bot, "get_all_hf_hub_items", lambda: [])
    monkeypatch.setattr(bot, "get_all_parser_items", lambda: list(parser_items))

    def _should_not_call(_link):
        raise AssertionError("source-date resolver must not run for feed_published")

    monkeypatch.setattr(bot, "_resolve_source_publication_ts_from_page", _should_not_call)

    items, stats = bot._items_for_auto_publish_with_stats(lookback_days=2)

    assert len(items) == 1
    assert items[0].feed_url == "parser:wsj_ai_feed"
    assert stats.get("parser_dropped_allowlist") == 0


def test_parser_autopublish_limit_does_not_spend_slot_on_seen(monkeypatch):
    now = datetime.now(timezone.utc)
    parser_items = [
        _mk_item(
            "seen-first",
            now - timedelta(minutes=5),
            "parser:openai_news",
            pub_date_source="feed_published",
        ),
        _mk_item(
            "unseen-second",
            now - timedelta(minutes=10),
            "parser:openai_news",
            pub_date_source="feed_published",
        ),
    ]

    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_ENABLED", True)
    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_ALLOWLIST", ["openai_news"])
    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_MAX_AGE_HOURS", 24)
    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_MAX_PER_RUN", 1)
    monkeypatch.setattr(bot, "PARSER_SOURCE_DATE_STRICT", True)
    monkeypatch.setattr(bot, "SOURCE_DATE_CHECK_ENABLED", True)
    monkeypatch.setattr(bot, "RSS_URL", "")
    monkeypatch.setattr(bot, "WEBSITES_RSS_URL", "")
    monkeypatch.setattr(bot, "WEBSITES_RSS_URLS", [])
    monkeypatch.setattr(bot, "get_all_github_release_items", lambda: [])
    monkeypatch.setattr(bot, "get_all_hf_hub_items", lambda: [])
    monkeypatch.setattr(bot, "get_all_parser_items", lambda: list(parser_items))
    monkeypatch.setattr(bot, "is_seen", lambda key: key == "dedupe-seen-first")
    monkeypatch.setattr(bot, "is_already_published", lambda _key: False)

    items, stats = bot._items_for_auto_publish_with_stats(lookback_days=2)

    assert len(items) == 1
    assert items[0].link.endswith("/unseen-second")
    assert stats.get("parser_selected") == 1
    assert stats.get("parser_dropped_limit") == 0


def test_ingest_parser_limit_does_not_spend_slot_on_seen(monkeypatch):
    now = datetime.now(timezone.utc)
    parser_items = [
        _mk_item(
            "seen-first",
            now - timedelta(minutes=5),
            "parser:openai_news",
            pub_date_source="feed_published",
        ),
        _mk_item(
            "unseen-second",
            now - timedelta(minutes=10),
            "parser:openai_news",
            pub_date_source="feed_published",
        ),
    ]

    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_ENABLED", True)
    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_ALLOWLIST", ["openai_news"])
    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_MAX_AGE_HOURS", 24)
    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_MAX_PER_RUN", 1)
    monkeypatch.setattr(bot, "PARSER_SOURCE_DATE_STRICT", True)
    monkeypatch.setattr(bot, "SOURCE_DATE_CHECK_ENABLED", True)
    monkeypatch.setattr(bot, "get_parser_sources", lambda: ["openai_news"])
    monkeypatch.setattr(bot, "get_all_parser_items", lambda *args, **kwargs: list(parser_items))
    monkeypatch.setattr(bot, "is_seen", lambda key: key == "dedupe-seen-first")
    monkeypatch.setattr(bot, "is_already_published", lambda _key: False)
    monkeypatch.setattr(bot, "fetch_og_image", lambda *_args, **_kwargs: "")

    items, stats = bot._ingest_fetch_websites_parser_items_with_stats(lookback_days=2)

    assert len(items) == 1
    assert items[0].link.endswith("/unseen-second")
    assert stats.get("parser_selected") == 1
    assert stats.get("parser_dropped_limit") == 0


def test_ingest_parser_seed_new_source_marks_seen_and_skips_initial_backlog(monkeypatch):
    now = datetime.now(timezone.utc)
    parser_items = [
        _mk_item(
            "seed-first",
            now - timedelta(minutes=4),
            "parser:lesswrong_feed",
            pub_date_source="feed_published",
        ),
        _mk_item(
            "seed-second",
            now - timedelta(minutes=6),
            "parser:lesswrong_feed",
            pub_date_source="feed_published",
        ),
    ]

    seeded = []
    saved_state = {}

    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_ENABLED", True)
    monkeypatch.setattr("helpers.ingest_helpers.PARSER_AUTOPUBLISH_SEED_NEW_SOURCES", True)
    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_ALLOWLIST", ["lesswrong_feed"])
    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_MAX_AGE_HOURS", 24)
    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_MAX_PER_RUN", 5)
    monkeypatch.setattr(bot, "PARSER_SOURCE_DATE_STRICT", True)
    monkeypatch.setattr(bot, "SOURCE_DATE_CHECK_ENABLED", True)
    monkeypatch.setattr(bot, "get_parser_sources", lambda: [{"type": "lesswrong_feed"}])
    monkeypatch.setattr(bot, "get_all_parser_items", lambda *args, **kwargs: list(parser_items))
    monkeypatch.setattr(bot, "is_seen", lambda _key: False)
    monkeypatch.setattr(bot, "is_already_published", lambda _key: False)
    monkeypatch.setattr(bot, "mark_seen", lambda key: seeded.append(key))
    monkeypatch.setattr(bot, "get_runtime_state_json", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(
        bot,
        "set_runtime_state_json",
        lambda key, value: saved_state.update({"key": key, "value": value}),
    )
    monkeypatch.setattr(bot, "fetch_og_image", lambda *_args, **_kwargs: "")

    items, stats = bot._ingest_fetch_websites_parser_items_with_stats(lookback_days=2)

    assert items == []
    assert seeded == ["dedupe-seed-first", "dedupe-seed-second"]
    assert stats.get("parser_seeded_new_source_items") == 2
    assert stats.get("parser_seeded_new_sources") == 1
    assert saved_state.get("key") == "parser_autopublish_seed_state_v1"
    assert "parser:lesswrong_feed" in ((saved_state.get("value") or {}).get("markers") or {})


def test_ingest_parser_seed_known_source_keeps_items(monkeypatch):
    now = datetime.now(timezone.utc)
    parser_items = [
        _mk_item(
            "known-source-item",
            now - timedelta(minutes=3),
            "parser:lesswrong_feed",
            pub_date_source="feed_published",
        ),
    ]

    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_ENABLED", True)
    monkeypatch.setattr("helpers.ingest_helpers.PARSER_AUTOPUBLISH_SEED_NEW_SOURCES", True)
    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_ALLOWLIST", ["lesswrong_feed"])
    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_MAX_AGE_HOURS", 24)
    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_MAX_PER_RUN", 5)
    monkeypatch.setattr(bot, "PARSER_SOURCE_DATE_STRICT", True)
    monkeypatch.setattr(bot, "SOURCE_DATE_CHECK_ENABLED", True)
    monkeypatch.setattr(bot, "get_parser_sources", lambda: [{"type": "lesswrong_feed"}])
    monkeypatch.setattr(bot, "get_all_parser_items", lambda *args, **kwargs: list(parser_items))
    monkeypatch.setattr(
        bot,
        "get_runtime_state_json",
        lambda *_args, **_kwargs: {"markers": {"parser:lesswrong_feed": now.timestamp()}},
    )
    monkeypatch.setattr(bot, "set_runtime_state_json", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        bot,
        "mark_seen",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("mark_seen should not be called")),
    )
    monkeypatch.setattr(bot, "is_seen", lambda _key: False)
    monkeypatch.setattr(bot, "is_already_published", lambda _key: False)
    monkeypatch.setattr(bot, "fetch_og_image", lambda *_args, **_kwargs: "")

    items, stats = bot._ingest_fetch_websites_parser_items_with_stats(lookback_days=2)

    assert len(items) == 1
    assert items[0].link.endswith("/known-source-item")
    assert stats.get("parser_seeded_new_source_items") == 0
    assert stats.get("parser_seeded_new_sources") == 0
