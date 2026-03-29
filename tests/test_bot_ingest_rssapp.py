import asyncio
from datetime import datetime, timezone

import bot


def _mk_item(key: str, feed_url: str) -> bot.RssItem:
    return bot.RssItem(
        title=f"title-{key}",
        link=f"https://example.com/{key}",
        pub_date=datetime.now(timezone.utc).isoformat(),
        description="desc",
        dedupe_key=f"dedupe-{key}",
        callback_key=f"cb-{key}",
        feed_url=feed_url,
        pub_date_source="feed_published",
    )


def test_ingest_rssapp_excludes_x_feed_when_autopublish_disabled(monkeypatch):
    release_url = "https://release.example/feed.xml"
    x_url = "https://rss.app/feeds/x.xml"
    websites_url = "https://rss.app/feeds/sites.xml"
    called = []

    def _fake_fetch(url: str):
        called.append(url)
        if url == x_url:
            return [_mk_item("x", url)]
        return []

    monkeypatch.setattr(bot, "RELEASEBOT_ENABLED", True)
    monkeypatch.setattr(bot, "RSS_URL", release_url)
    monkeypatch.setattr(bot, "X_RSSAPP_ENABLED", True)
    monkeypatch.setattr(bot, "X_RSSAPP_AUTOPUBLISH_ENABLED", False)
    monkeypatch.setattr(bot, "RSS_URL_X", x_url)
    monkeypatch.setattr(bot, "WEBSITES_RSS_ENABLED", True)
    monkeypatch.setattr(bot, "WEBSITES_RSS_AUTOPUBLISH_ENABLED", True)
    monkeypatch.setattr(bot, "WEBSITES_RSS_URLS", [websites_url])
    monkeypatch.setattr(bot, "SOURCE_DATE_CHECK_ENABLED", False)
    monkeypatch.setattr(bot, "fetch_feed", _fake_fetch)

    items, _stats = bot._ingest_fetch_rssapp_items_with_stats(lookback_days=1)

    assert x_url not in called
    assert all("rss.app/feeds/x.xml" not in (i.feed_url or "") for i in items)


def test_ingest_rssapp_includes_x_feed_when_autopublish_enabled(monkeypatch):
    x_url = "https://rss.app/feeds/x.xml"
    called = []

    def _fake_fetch(url: str):
        called.append(url)
        if url == x_url:
            return [_mk_item("x", url)]
        return []

    monkeypatch.setattr(bot, "RELEASEBOT_ENABLED", False)
    monkeypatch.setattr(bot, "RSS_URL", "")
    monkeypatch.setattr(bot, "X_RSSAPP_ENABLED", True)
    monkeypatch.setattr(bot, "X_RSSAPP_AUTOPUBLISH_ENABLED", True)
    monkeypatch.setattr(bot, "RSS_URL_X", x_url)
    monkeypatch.setattr(bot, "WEBSITES_RSS_ENABLED", False)
    monkeypatch.setattr(bot, "WEBSITES_RSS_AUTOPUBLISH_ENABLED", False)
    monkeypatch.setattr(bot, "WEBSITES_RSS_URLS", [])
    monkeypatch.setattr(bot, "SOURCE_DATE_CHECK_ENABLED", False)
    monkeypatch.setattr(bot, "fetch_feed", _fake_fetch)

    items, _stats = bot._ingest_fetch_rssapp_items_with_stats(lookback_days=1)

    assert x_url in called
    assert any((i.feed_url or "") == x_url for i in items)


def test_ingest_rssapp_fail_open_for_axios_when_source_date_is_blocked(monkeypatch):
    websites_url = "https://rss.app/feeds/sites.xml"
    item = bot.RssItem(
        title="Axios story",
        link="https://www.axios.com/2026/02/27/altman-openai-anthropic-pentagon",
        pub_date=datetime.now(timezone.utc).isoformat(),
        description="desc",
        dedupe_key="https://www.axios.com/2026/02/27/altman-openai-anthropic-pentagon",
        callback_key="cb-axios",
        feed_url=websites_url,
        pub_date_source="feed_published",
    )

    monkeypatch.setattr(bot, "RELEASEBOT_ENABLED", False)
    monkeypatch.setattr(bot, "RSS_URL", "")
    monkeypatch.setattr(bot, "X_RSSAPP_ENABLED", False)
    monkeypatch.setattr(bot, "X_RSSAPP_AUTOPUBLISH_ENABLED", False)
    monkeypatch.setattr(bot, "RSS_URL_X", "")
    monkeypatch.setattr(bot, "WEBSITES_RSS_ENABLED", True)
    monkeypatch.setattr(bot, "WEBSITES_RSS_AUTOPUBLISH_ENABLED", True)
    monkeypatch.setattr(bot, "WEBSITES_RSS_URLS", [websites_url])
    monkeypatch.setattr(bot, "SOURCE_DATE_CHECK_ENABLED", True)
    monkeypatch.setattr(bot, "fetch_feed", lambda _url: [item])
    monkeypatch.setattr(
        bot,
        "_resolve_source_publication_ts_from_page",
        lambda _link: (0.0, "http_403"),
    )

    items, stats = bot._ingest_fetch_rssapp_items_with_stats(lookback_days=1)

    assert len(items) == 1
    assert items[0].link == item.link
    assert stats.get("websites_source_date_fail_open") == 1
    assert stats.get("websites_dropped_source_date_missing") == 0


def test_ingest_rssapp_keeps_strict_drop_for_non_allowlisted_host(monkeypatch):
    websites_url = "https://rss.app/feeds/sites.xml"
    item = bot.RssItem(
        title="Other host story",
        link="https://news.example.com/2026/02/27/story",
        pub_date=datetime.now(timezone.utc).isoformat(),
        description="desc",
        dedupe_key="https://news.example.com/2026/02/27/story",
        callback_key="cb-other",
        feed_url=websites_url,
        pub_date_source="feed_published",
    )

    monkeypatch.setattr(bot, "RELEASEBOT_ENABLED", False)
    monkeypatch.setattr(bot, "RSS_URL", "")
    monkeypatch.setattr(bot, "X_RSSAPP_ENABLED", False)
    monkeypatch.setattr(bot, "X_RSSAPP_AUTOPUBLISH_ENABLED", False)
    monkeypatch.setattr(bot, "RSS_URL_X", "")
    monkeypatch.setattr(bot, "WEBSITES_RSS_ENABLED", True)
    monkeypatch.setattr(bot, "WEBSITES_RSS_AUTOPUBLISH_ENABLED", True)
    monkeypatch.setattr(bot, "WEBSITES_RSS_URLS", [websites_url])
    monkeypatch.setattr(bot, "SOURCE_DATE_CHECK_ENABLED", True)
    monkeypatch.setattr(bot, "fetch_feed", lambda _url: [item])
    monkeypatch.setattr(
        bot,
        "_resolve_source_publication_ts_from_page",
        lambda _link: (0.0, "http_403"),
    )

    items, stats = bot._ingest_fetch_rssapp_items_with_stats(lookback_days=1)

    assert items == []
    assert stats.get("websites_source_date_fail_open") == 0
    assert stats.get("websites_dropped_source_date_missing") == 1


def test_ingest_rssapp_merges_nitter_when_enabled(monkeypatch):
    x_url = "https://rss.app/feeds/x.xml"
    rss_item = _mk_item("rss-x", x_url)
    nitter_item = _mk_item("nitter-x", "x:nitter:sama")

    monkeypatch.setattr(bot, "RELEASEBOT_ENABLED", False)
    monkeypatch.setattr(bot, "RSS_URL", "")
    monkeypatch.setattr(bot, "X_RSSAPP_ENABLED", True)
    monkeypatch.setattr(bot, "X_RSSAPP_AUTOPUBLISH_ENABLED", True)
    monkeypatch.setattr(bot, "X_RSSAPP_MERGE_NITTER_ENABLED", True)
    monkeypatch.setattr(bot, "RSS_URL_X", x_url)
    monkeypatch.setattr(bot, "WEBSITES_RSS_ENABLED", False)
    monkeypatch.setattr(bot, "WEBSITES_RSS_AUTOPUBLISH_ENABLED", False)
    monkeypatch.setattr(bot, "WEBSITES_RSS_URLS", [])
    monkeypatch.setattr(bot, "SOURCE_DATE_CHECK_ENABLED", False)
    monkeypatch.setattr(bot, "fetch_feed", lambda _url: [rss_item])
    monkeypatch.setattr(bot, "get_all_x_items", lambda: [nitter_item])

    items, stats = bot._ingest_fetch_rssapp_items_with_stats(lookback_days=1)

    dedupe_keys = {i.dedupe_key for i in items}
    assert rss_item.dedupe_key in dedupe_keys
    assert nitter_item.dedupe_key in dedupe_keys
    assert stats.get("source_x_nitter") == 1


def test_run_ingest_source_fast_trigger_fires_only_on_head_change(monkeypatch):
    class _Unlocked:
        def locked(self):
            return False

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

    item = _mk_item("fresh", "https://rss.app/feeds/x.xml")
    poll_calls = {"count": 0}

    async def fake_job_rss_poll(_context):
        poll_calls["count"] += 1

    async def fake_run_blocking(func, /, *args, **kwargs):
        return func(*args, **kwargs)

    async def fake_store_snapshot():
        return None

    monkeypatch.setattr(bot, "_INGESTION_SEMAPHORES", {"rssapp": _Unlocked()})
    monkeypatch.setattr(
        bot,
        "_INGESTION_CACHE",
        {
            "rssapp": {
                "items": [],
                "stats": {},
                "updated_at": 0.0,
                "last_success": 0.0,
                "last_error": "",
                "last_duration_ms": 0,
            }
        },
    )
    monkeypatch.setattr(bot, "_run_blocking", fake_run_blocking)
    monkeypatch.setattr(bot, "_ingest_fetch_source_items_with_stats", lambda _key: ([item], {"source_rss": 1}))
    monkeypatch.setattr(bot, "_store_ingestion_status_snapshot", fake_store_snapshot)
    monkeypatch.setattr(bot, "set_runtime_state", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(bot, "record_fetch_incident", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(bot, "job_rss_poll", fake_job_rss_poll)
    monkeypatch.setattr(bot, "INGEST_TRIGGER_AUTOPUBLISH_ENABLED", True)
    monkeypatch.setattr(bot, "INGEST_TRIGGER_AUTOPUBLISH_SOURCES", ["rssapp"])
    monkeypatch.setattr(bot, "INGEST_TRIGGER_AUTOPUBLISH_MIN_INTERVAL_SECONDS", 0)
    monkeypatch.setattr(bot, "READY_CHAT_ID", "100")
    monkeypatch.setattr(bot, "RSS_POLL_LOCK", _Unlocked())
    monkeypatch.setattr(bot, "_INGEST_FAST_TRIGGER_TS", 0.0)

    asyncio.run(bot._run_ingest_source("rssapp", context=object()))
    asyncio.run(bot._run_ingest_source("rssapp", context=object()))

    assert poll_calls["count"] == 1


def test_run_ingest_source_github_keeps_previous_cache_on_empty_result(monkeypatch):
    class _Unlocked:
        def locked(self):
            return False

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

    old_item = _mk_item("cached", "github:openai/openai-python")
    incidents = []
    state_updates = []

    async def fake_run_blocking(func, /, *args, **kwargs):
        return func(*args, **kwargs)

    async def fake_store_snapshot():
        return None

    monkeypatch.setattr(bot, "_INGESTION_SEMAPHORES", {"github": _Unlocked()})
    monkeypatch.setattr(
        bot,
        "_INGESTION_CACHE",
        {
            "github": {
                "items": [old_item],
                "stats": {"source_github": 1},
                "updated_at": 123.0,
                "last_success": 123.0,
                "last_error": "",
                "last_duration_ms": 0,
                "head_sig": [old_item.dedupe_key],
            }
        },
    )
    monkeypatch.setattr(bot, "_run_blocking", fake_run_blocking)
    monkeypatch.setattr(bot, "_ingest_fetch_source_items_with_stats", lambda _key: ([], {"source_github": 0}))
    monkeypatch.setattr(bot, "_store_ingestion_status_snapshot", fake_store_snapshot)
    monkeypatch.setattr(bot, "record_fetch_incident", lambda *args, **_kwargs: incidents.append(args))
    monkeypatch.setattr(bot, "set_runtime_state", lambda *args, **_kwargs: state_updates.append(args))
    monkeypatch.setattr(bot, "get_github_repos", lambda: [{"repo": "openai/openai-python"}])
    monkeypatch.setattr(bot, "get_awesome_github_repos", lambda: [])
    monkeypatch.setattr(bot, "INGEST_TRIGGER_AUTOPUBLISH_ENABLED", True)
    monkeypatch.setattr(bot, "INGEST_TRIGGER_AUTOPUBLISH_SOURCES", ["github"])
    monkeypatch.setattr(bot, "INGEST_TRIGGER_AUTOPUBLISH_MIN_INTERVAL_SECONDS", 0)
    monkeypatch.setattr(bot, "READY_CHAT_ID", "100")
    monkeypatch.setattr(bot, "RSS_POLL_LOCK", _Unlocked())
    monkeypatch.setattr(bot, "_INGEST_FAST_TRIGGER_TS", 0.0)

    asyncio.run(bot._run_ingest_source("github", context=object()))

    cache_row = bot._INGESTION_CACHE["github"]
    assert cache_row["items"] == [old_item]
    assert cache_row["last_success"] == 123.0
    assert cache_row["last_error"] == "empty_result_with_configured_sources"
    assert state_updates == []
    assert incidents == [("ingest_empty", "github", "empty_result_with_configured_sources")]
