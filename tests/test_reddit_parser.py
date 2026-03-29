# -*- coding: utf-8 -*-
"""Тесты Reddit-парсера: URL parsing и фильтр engagement."""

import time

import requests
import pytest

import config
import reddit_parser
from rss import RssItem


def _mk_item(idx: str, link: str, pub_date: str) -> RssItem:
    return RssItem(
        title=f"title-{idx}",
        link=link,
        pub_date=pub_date,
        description=f"desc-{idx}",
        dedupe_key=link,
        callback_key=f"c_{idx}",
        feed_url="reddit:test",
    )


@pytest.fixture(autouse=True)
def _reset_reddit_runtime(monkeypatch):
    monkeypatch.setattr(config, "REDDIT_CACHE_TTL_SECONDS", 0, raising=False)
    monkeypatch.setattr(config, "REDDIT_RSS_FAST_FAIL_ON_429", False, raising=False)
    for lane in ("main", "memes"):
        reddit_parser._REDDIT_CACHE[lane]["ts"] = 0.0
        reddit_parser._REDDIT_CACHE[lane]["items"] = []
        reddit_parser._REDDIT_CACHE[lane]["stats"] = {}
        reddit_parser._LAST_REDDIT_FILTER_STATS[lane] = {}


def test_parse_reddit_url_top_time_window():
    parsed = reddit_parser.parse_reddit_url("https://www.reddit.com/r/OpenAI/top/?t=week")
    assert parsed == {"subreddit": "OpenAI", "sort": "top", "t": "week"}


def test_get_all_reddit_items_filters_by_score_and_comments(monkeypatch):
    items = [
        _mk_item(
            "pass",
            "https://www.reddit.com/r/OpenAI/comments/abc/pass_post/",
            "2026-02-21T10:00:00+00:00",
        ),
        _mk_item(
            "fail_comments",
            "https://www.reddit.com/r/OpenAI/comments/def/fail_comments/",
            "2026-02-21T09:00:00+00:00",
        ),
        _mk_item(
            "fail_score",
            "https://www.reddit.com/r/OpenAI/comments/ghi/fail_score/",
            "2026-02-21T08:00:00+00:00",
        ),
    ]
    stats = {
        items[0].link: (250, 12),
        items[1].link: (250, 2),
        items[2].link: (30, 40),
    }

    monkeypatch.setattr(config, "get_reddit_sources", lambda: [{"subreddit": "OpenAI", "sort": "hot", "t": "day"}])
    monkeypatch.setattr(config, "REDDIT_MIN_UPVOTES", 200)
    monkeypatch.setattr(config, "REDDIT_MIN_COMMENTS", 10)
    monkeypatch.setattr(reddit_parser, "fetch_reddit_feed", lambda *args, **kwargs: items)
    monkeypatch.setattr(reddit_parser, "_get_reddit_post_engagement", lambda link: stats.get(link, (None, None)))
    monkeypatch.setattr(reddit_parser.time, "sleep", lambda _sec: None)

    out = reddit_parser.get_all_reddit_items()
    assert [i.link for i in out] == [items[0].link]


def test_get_all_reddit_items_returns_all_when_filter_disabled(monkeypatch):
    items = [
        _mk_item(
            "a",
            "https://www.reddit.com/r/OpenAI/comments/aaa/post_a/",
            "2026-02-21T10:00:00+00:00",
        ),
        _mk_item(
            "b",
            "https://www.reddit.com/r/OpenAI/comments/bbb/post_b/",
            "2026-02-21T09:00:00+00:00",
        ),
    ]

    monkeypatch.setattr(config, "get_reddit_sources", lambda: [{"subreddit": "OpenAI", "sort": "hot", "t": "day"}])
    monkeypatch.setattr(config, "REDDIT_MIN_UPVOTES", 0)
    monkeypatch.setattr(config, "REDDIT_MIN_COMMENTS", 0)
    monkeypatch.setattr(reddit_parser, "fetch_reddit_feed", lambda *args, **kwargs: items)
    monkeypatch.setattr(reddit_parser.time, "sleep", lambda _sec: None)

    out = reddit_parser.get_all_reddit_items()
    assert [i.link for i in out] == [items[0].link, items[1].link]


def test_get_all_reddit_items_overrides_top_day_to_week(monkeypatch):
    items = [
        _mk_item(
            "a",
            "https://www.reddit.com/r/OpenAI/comments/aaa/post_a/",
            "2026-02-21T10:00:00+00:00",
        )
    ]
    calls = []

    def fake_fetch(subreddit, sort="hot", t="day", limit=25):
        calls.append((subreddit, sort, t, limit))
        return items

    monkeypatch.setattr(config, "get_reddit_sources", lambda: [{"subreddit": "OpenAI", "sort": "top", "t": "day"}])
    monkeypatch.setattr(config, "REDDIT_TOP_TIME_WINDOW", "week")
    monkeypatch.setattr(config, "REDDIT_MIN_UPVOTES", 0)
    monkeypatch.setattr(config, "REDDIT_MIN_COMMENTS", 0)
    monkeypatch.setattr(reddit_parser, "fetch_reddit_feed", fake_fetch)

    out = reddit_parser.get_all_reddit_items()
    assert out
    assert calls and calls[0][2] == "week"


def test_get_all_reddit_items_excludes_memes_lane_sources(monkeypatch):
    main_item = _mk_item(
        "main",
        "https://www.reddit.com/r/OpenAI/comments/aaa/main_post/",
        "2026-02-21T10:00:00+00:00",
    )
    meme_item = _mk_item(
        "meme",
        "https://www.reddit.com/r/AIDankmemes/comments/bbb/meme_post/",
        "2026-02-21T11:00:00+00:00",
    )

    def fake_fetch(subreddit, **_kwargs):
        if subreddit == "AIDankmemes":
            return [meme_item]
        return [main_item]

    monkeypatch.setattr(
        config,
        "get_reddit_sources",
        lambda: [
            {"subreddit": "OpenAI", "sort": "hot", "t": "day"},
            {"subreddit": "AIDankmemes", "sort": "hot", "t": "day", "lane": "memes", "min_upvotes": 100, "min_comments": 0},
        ],
    )
    monkeypatch.setattr(config, "REDDIT_MIN_UPVOTES", 0)
    monkeypatch.setattr(config, "REDDIT_MIN_COMMENTS", 0)
    monkeypatch.setattr(reddit_parser, "fetch_reddit_feed", fake_fetch)

    main_out = reddit_parser.get_all_reddit_items()
    meme_out = reddit_parser.get_all_reddit_meme_items()

    assert [i.link for i in main_out] == [main_item.link]
    assert [i.link for i in meme_out] == [meme_item.link]
    assert reddit_parser.is_reddit_meme_item(meme_out[0]) is True
    assert str(meme_out[0].feed_url).startswith("reddit_memes:AIDankmemes:")


def test_get_all_reddit_items_fallbacks_to_rss_top_when_json_unavailable(monkeypatch):
    top_item = _mk_item(
        "top",
        "https://www.reddit.com/r/OpenAI/comments/top/post_top/",
        "2026-02-21T10:00:00+00:00",
    )
    top_item.feed_url = "https://old.reddit.com/r/OpenAI/top/.rss?t=week"
    hot_item = _mk_item(
        "hot",
        "https://www.reddit.com/r/OpenAI/comments/hot/post_hot/",
        "2026-02-21T09:00:00+00:00",
    )
    hot_item.feed_url = "https://old.reddit.com/r/OpenAI/hot/.rss"
    items = [top_item, hot_item]

    monkeypatch.setattr(config, "get_reddit_sources", lambda: [{"subreddit": "OpenAI", "sort": "hot", "t": "day"}])
    monkeypatch.setattr(config, "REDDIT_MIN_UPVOTES", 200)
    monkeypatch.setattr(config, "REDDIT_MIN_COMMENTS", 10)
    monkeypatch.setattr(config, "REDDIT_JSON_FAIL_OPEN", True)
    monkeypatch.setattr(config, "REDDIT_RSS_FALLBACK_MAX_ITEMS", 30)
    monkeypatch.setattr(reddit_parser, "fetch_reddit_feed", lambda *args, **kwargs: items)
    monkeypatch.setattr(reddit_parser, "_get_reddit_post_engagement", lambda _link: (None, None))
    monkeypatch.setattr(reddit_parser.time, "sleep", lambda _sec: None)

    out = reddit_parser.get_all_reddit_items()
    assert [i.link for i in out] == [top_item.link]


def test_get_all_reddit_meme_items_use_lane_threshold_override(monkeypatch):
    items = [
        _mk_item(
            "pass",
            "https://www.reddit.com/r/AIDankmemes/comments/pass/meme_pass/",
            "2026-02-21T10:00:00+00:00",
        ),
        _mk_item(
            "fail",
            "https://www.reddit.com/r/AIDankmemes/comments/fail/meme_fail/",
            "2026-02-21T09:00:00+00:00",
        ),
    ]
    stats = {
        items[0].link: (150, 1),
        items[1].link: (99, 40),
    }

    monkeypatch.setattr(
        config,
        "get_reddit_sources",
        lambda: [{"subreddit": "AIDankmemes", "sort": "hot", "t": "day", "lane": "memes", "min_upvotes": 100, "min_comments": 0}],
    )
    monkeypatch.setattr(config, "REDDIT_MIN_UPVOTES", 200)
    monkeypatch.setattr(config, "REDDIT_MIN_COMMENTS", 10)
    monkeypatch.setattr(reddit_parser, "fetch_reddit_feed", lambda *args, **kwargs: items)
    monkeypatch.setattr(reddit_parser, "_get_reddit_post_engagement", lambda link: stats.get(link, (None, None)))
    monkeypatch.setattr(reddit_parser.time, "sleep", lambda _sec: None)

    out = reddit_parser.get_all_reddit_meme_items()
    assert [i.link for i in out] == [items[0].link]
    assert out[0].reddit_score == 150
    assert out[0].reddit_comments == 1


def test_get_all_reddit_meme_items_skip_comment_rss_when_comments_threshold_zero(monkeypatch):
    item = _mk_item(
        "meme_rss_skip",
        "https://www.reddit.com/r/AIDankmemes/comments/rssskip/post/",
        "2026-02-21T10:00:00+00:00",
    )

    monkeypatch.setattr(
        config,
        "get_reddit_sources",
        lambda: [{"subreddit": "AIDankmemes", "sort": "hot", "t": "day", "lane": "memes", "min_upvotes": 100, "min_comments": 0}],
    )
    monkeypatch.setattr(config, "REDDIT_JSON_FAIL_OPEN", True)
    monkeypatch.setattr(config, "REDDIT_COMMENT_RSS_FALLBACK_ENABLED", True)
    monkeypatch.setattr(config, "REDDIT_COMMENT_RSS_CHECK_LIMIT", 5)
    monkeypatch.setattr(config, "REDDIT_COMMENT_RSS_DELAY_SECONDS", 0.0)
    monkeypatch.setattr(reddit_parser, "fetch_reddit_feed", lambda *_args, **_kwargs: [item])
    monkeypatch.setattr(reddit_parser, "_get_reddit_post_engagement", lambda _link: (None, None))

    comments_rss_calls = {"n": 0}

    def fake_comments_rss(_link):
        comments_rss_calls["n"] += 1
        return 99

    monkeypatch.setattr(reddit_parser, "_get_reddit_post_comments_rss", fake_comments_rss)
    monkeypatch.setattr(reddit_parser.time, "sleep", lambda _sec: None)

    out = reddit_parser.get_all_reddit_meme_items()
    assert [i.link for i in out] == [item.link]
    assert comments_rss_calls["n"] == 0


def test_get_all_reddit_items_comments_rss_fallback_and_stats(monkeypatch):
    item = _mk_item(
        "comments_rss",
        "https://www.reddit.com/r/OpenAI/comments/zzz/post/",
        "2026-02-21T10:00:00+00:00",
    )

    monkeypatch.setattr(config, "get_reddit_sources", lambda: [{"subreddit": "OpenAI", "sort": "hot", "t": "day"}])
    monkeypatch.setattr(config, "REDDIT_MIN_UPVOTES", 200)
    monkeypatch.setattr(config, "REDDIT_MIN_COMMENTS", 10)
    monkeypatch.setattr(config, "REDDIT_JSON_FAIL_OPEN", True)
    monkeypatch.setattr(config, "REDDIT_COMMENT_RSS_FALLBACK_ENABLED", True)
    monkeypatch.setattr(config, "REDDIT_COMMENT_RSS_CHECK_LIMIT", 5)
    monkeypatch.setattr(config, "REDDIT_COMMENT_RSS_DELAY_SECONDS", 0.0)
    monkeypatch.setattr(reddit_parser, "fetch_reddit_feed", lambda *_args, **_kwargs: [item])
    monkeypatch.setattr(reddit_parser, "_get_reddit_post_engagement", lambda _link: (None, None))
    monkeypatch.setattr(reddit_parser, "_get_reddit_post_comments_rss", lambda _link: 15)
    monkeypatch.setattr(reddit_parser.time, "sleep", lambda _sec: None)

    out = reddit_parser.get_all_reddit_items()
    assert [i.link for i in out] == [item.link]
    assert out[0].reddit_comments == 15
    assert out[0].reddit_metrics_source == "comments_rss"

    stats = reddit_parser.get_last_reddit_filter_stats()
    assert stats.get("checked") == 1
    assert stats.get("comments_rss_success") == 1
    assert stats.get("comments_only_passed") == 1
    assert stats.get("returned_items") == 1


def test_fetch_reddit_feed_retries_on_429(monkeypatch):
    atom_xml = b"""<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <entry>
    <title>retry-ok</title>
    <link href="https://old.reddit.com/r/OpenAI/comments/retry/post/" />
    <updated>2026-02-21T10:00:00+00:00</updated>
    <id>t3_retry</id>
    <summary>ok</summary>
  </entry>
</feed>"""

    class _Resp:
        def __init__(self, status_code: int, content: bytes = b""):
            self.status_code = status_code
            self.content = content

        def raise_for_status(self):
            if self.status_code >= 400:
                err = requests.HTTPError(f"status={self.status_code}")
                err.response = self
                raise err

    calls = {"n": 0}

    def fake_get(*_args, **_kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            return _Resp(429, b"")
        return _Resp(200, atom_xml)

    monkeypatch.setattr(config, "REDDIT_RSS_RETRY_ATTEMPTS", 2)
    monkeypatch.setattr(config, "REDDIT_RSS_RETRY_BACKOFF_SECONDS", 0.0)
    monkeypatch.setattr(reddit_parser.requests, "get", fake_get)
    monkeypatch.setattr(reddit_parser.time, "sleep", lambda _sec: None)

    out = reddit_parser.fetch_reddit_feed("OpenAI", sort="top", t="week", limit=5)
    assert calls["n"] == 2
    assert len(out) == 1
    assert out[0].title == "retry-ok"


def test_get_cached_reddit_items_returns_stale_cache_when_allowed(monkeypatch):
    item = _mk_item(
        "stale",
        "https://www.reddit.com/r/OpenAI/comments/stale/post/",
        "2026-02-21T10:00:00+00:00",
    )
    reddit_parser._set_reddit_cache([item], {"returned_items": 1})
    reddit_parser._REDDIT_CACHE["main"]["ts"] = time.time() - 600

    items, stats = reddit_parser.get_cached_reddit_items(ttl_seconds=60, allow_stale=True)

    assert [i.link for i in items] == [item.link]
    assert stats["cache_available"] is True
    assert stats["cache_fresh"] is False
    assert stats["cache_stale"] is True


def test_fetch_reddit_feed_fast_fails_on_429(monkeypatch):
    class _Resp:
        def __init__(self, status_code: int):
            self.status_code = status_code
            self.content = b""

        def raise_for_status(self):
            if self.status_code >= 400:
                err = requests.HTTPError(f"status={self.status_code}")
                err.response = self
                raise err

    calls = {"n": 0}

    def fake_get(*_args, **_kwargs):
        calls["n"] += 1
        return _Resp(429)

    monkeypatch.setattr(config, "REDDIT_RSS_FAST_FAIL_ON_429", True)
    monkeypatch.setattr(config, "REDDIT_RSS_RETRY_ATTEMPTS", 4)
    monkeypatch.setattr(config, "REDDIT_RSS_RETRY_BACKOFF_SECONDS", 0.0)
    monkeypatch.setattr(reddit_parser.requests, "get", fake_get)
    monkeypatch.setattr(reddit_parser.time, "sleep", lambda _sec: None)

    out = reddit_parser.fetch_reddit_feed("OpenAI", sort="hot", t="day", limit=5)
    assert out == []
    assert calls["n"] == 1


def test_get_all_reddit_items_uses_cache_with_ttl(monkeypatch):
    reddit_parser._REDDIT_CACHE["main"]["ts"] = 0.0
    reddit_parser._REDDIT_CACHE["main"]["items"] = []
    reddit_parser._REDDIT_CACHE["main"]["stats"] = {}
    calls = {"n": 0}

    item = _mk_item(
        "cached",
        "https://www.reddit.com/r/OpenAI/comments/cache/post/",
        "2026-02-21T10:00:00+00:00",
    )

    def fake_fetch(*_args, **_kwargs):
        calls["n"] += 1
        return [item]

    monkeypatch.setattr(config, "REDDIT_CACHE_TTL_SECONDS", 300)
    monkeypatch.setattr(config, "get_reddit_sources", lambda: [{"subreddit": "OpenAI", "sort": "hot", "t": "day"}])
    monkeypatch.setattr(config, "REDDIT_MIN_UPVOTES", 0)
    monkeypatch.setattr(config, "REDDIT_MIN_COMMENTS", 0)
    monkeypatch.setattr(reddit_parser, "fetch_reddit_feed", fake_fetch)
    monkeypatch.setattr(reddit_parser.time, "sleep", lambda _sec: None)

    out_first = reddit_parser.get_all_reddit_items()
    out_second = reddit_parser.get_all_reddit_items()

    assert [i.link for i in out_first] == [item.link]
    assert [i.link for i in out_second] == [item.link]
    assert calls["n"] == 1
