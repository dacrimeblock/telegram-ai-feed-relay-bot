# -*- coding: utf-8 -*-
from datetime import datetime, timezone

from rss import RssItem
import x_parser


def _mk_item(key: str) -> RssItem:
    return RssItem(
        title=f"title-{key}",
        link=f"https://x.example/{key}",
        pub_date=datetime.now(timezone.utc).isoformat(),
        description="desc",
        dedupe_key=f"dedupe-{key}",
        callback_key=f"cb-{key}",
        feed_url="https://x.example/rss",
        pub_date_source="feed_published",
    )


def test_x_parser_uses_mirror_failover_and_applies_per_account_limit(monkeypatch):
    calls = []
    item_a = _mk_item("a")
    item_b = _mk_item("b")

    def fake_fetch(url: str, headers: dict, timeout: int = 15):
        calls.append((url, timeout, headers.get("User-Agent", "")))
        if url.startswith("https://nitter.one"):
            return []
        return [item_a, item_b]

    monkeypatch.setattr(x_parser, "NITTER_BASE_URLS", ["https://nitter.one", "https://nitter.two"])
    monkeypatch.setattr(x_parser, "NITTER_BASE_URL", "")
    monkeypatch.setattr(x_parser, "NITTER_FETCH_WORKERS", 4)
    monkeypatch.setattr(x_parser, "NITTER_TIMEOUT_SECONDS", 9)
    monkeypatch.setattr(x_parser, "NITTER_ACCOUNT_MAX_ITEMS", 1)
    monkeypatch.setattr(x_parser, "get_x_sources", lambda: [{"username": "sama"}])
    monkeypatch.setattr(x_parser, "fetch_feed_with_headers", fake_fetch)

    items = x_parser.get_all_x_items()

    assert len(items) == 1
    assert (items[0].feed_url or "").startswith("x:nitter:sama")
    assert calls[0][0] == "https://nitter.one/sama/rss"
    assert calls[1][0] == "https://nitter.two/sama/rss"
    assert calls[1][1] == 9


def test_x_parser_returns_empty_when_no_nitter_base(monkeypatch):
    monkeypatch.setattr(x_parser, "NITTER_BASE_URLS", [])
    monkeypatch.setattr(x_parser, "NITTER_BASE_URL", "")
    monkeypatch.setattr(x_parser, "get_x_sources", lambda: [{"username": "sama"}])

    items = x_parser.get_all_x_items()

    assert items == []


def test_with_x_feed_url_converts_nitter_status_link_to_public_x():
    item = RssItem(
        title="t",
        link="https://nitter.net/emollick/status/2028712251796967464#m",
        pub_date=datetime.now(timezone.utc).isoformat(),
        description="d",
        dedupe_key="https://nitter.net/emollick/status/2028712251796967464",
        callback_key="cb",
        feed_url="x:nitter:emollick",
    )
    out = x_parser._with_x_feed_url(item, "x:nitter:emollick")
    assert out.link == "https://x.com/emollick/status/2028712251796967464"
    assert out.dedupe_key == "https://x.com/emollick/status/2028712251796967464"
