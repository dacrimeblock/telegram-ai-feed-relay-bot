"""Тесты извлечения даты из URL path и интеграция в parser."""
import pytest

import rss
from rss import _extract_date_from_url, _raw_sitemap_to_rss_items, _parse_pub_date_to_ts


@pytest.mark.parametrize(
    "url,expected",
    [
        ("https://example.com/blog/2024/01/15/my-post", "2024-01-15"),
        ("https://example.com/2024/1/5/article", "2024-01-05"),
        ("https://site.com/2024-01-15/slug", "2024-01-15"),
        ("https://site.com/path/20240115/", "2024-01-15"),
        ("https://site.com/2024/12/", "2024-12-01"),
        ("https://site.com/archive/2023/06/30?ref=home", "2023-06-30"),
    ],
)
def test_extract_date_from_url(url: str, expected: str) -> None:
    assert _extract_date_from_url(url) == expected


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com/blog",
        "https://example.com/",
        "https://qwen.ai/blog?id=123",
        "https://site.com/2024",  # только год — не берём
    ],
)
def test_extract_date_from_url_no_match(url: str) -> None:
    assert _extract_date_from_url(url) is None


def test_raw_sitemap_fallback_date_from_url() -> None:
    """Когда sitemap не даёт pub_date, берём из URL path."""
    raw = [
        {"link": "https://example.com/2024/03/20/no-date-in-sitemap", "title": "Post", "pub_date": "", "pub_date_source": ""},
    ]
    items = _raw_sitemap_to_rss_items(raw, "https://example.com/sitemap.xml", fetch_og=False)
    assert len(items) == 1
    assert items[0].pub_date == "2024-03-20"
    assert getattr(items[0], "pub_date_source", None) == "url_path"
    assert _parse_pub_date_to_ts(items[0].pub_date) > 0


def test_raw_sitemap_fetch_og_prioritizes_newest_items(monkeypatch) -> None:
    calls = []

    def _fake_fetch_og_image(url: str, timeout: int = 3):
        calls.append(url)
        slug = url.rstrip("/").split("/")[-1]
        return f"https://img.example/{slug}.jpg"

    monkeypatch.setattr("llm.fetch_og_image", _fake_fetch_og_image)
    raw = [
        {
            "link": "https://example.com/2024/01/01/old-post",
            "title": "Old",
            "pub_date": "2024-01-01",
            "pub_date_source": "publication_date",
        },
        {
            "link": "https://example.com/2026/02/26/new-post",
            "title": "New",
            "pub_date": "2026-02-26",
            "pub_date_source": "publication_date",
        },
    ]

    items = _raw_sitemap_to_rss_items(raw, "https://example.com/sitemap.xml", fetch_og=True)

    assert len(items) == 2
    assert items[0].link.endswith("/new-post")
    assert calls and calls[0].endswith("/new-post")
    assert items[0].media_url == "https://img.example/new-post.jpg"


def test_parser_adapter_enriches_missing_media_with_og(monkeypatch) -> None:
    calls = []

    def _fake_fetch_feed_openai_news(*, max_age_days=None):
        return [
            rss.RssItem(
                title="Older",
                link="https://openai.com/news/2026/02/25/older",
                pub_date="2026-02-25T00:00:00+00:00",
                description="",
                dedupe_key="older",
                callback_key="cb_older",
                feed_url="parser:openai_news",
                media_url=None,
                media_urls=[],
            ),
            rss.RssItem(
                title="Newest",
                link="https://openai.com/news/2026/02/26/newest",
                pub_date="2026-02-26T00:00:00+00:00",
                description="",
                dedupe_key="newest",
                callback_key="cb_newest",
                feed_url="parser:openai_news",
                media_url=None,
                media_urls=[],
            ),
        ]

    def _fake_fetch_og_image(url: str, timeout: int = 3):
        calls.append(url)
        slug = url.rstrip("/").split("/")[-1]
        return f"https://img.example/{slug}.jpg"

    monkeypatch.setattr(rss, "fetch_feed_openai_news", _fake_fetch_feed_openai_news)
    monkeypatch.setattr("llm.fetch_og_image", _fake_fetch_og_image)

    _label, items = rss._fetch_one_parser_source(
        {"type": "openai_news"},
        fetch_og=True,
        max_age=30,
    )

    assert len(items) == 2
    assert items[0].link.endswith("/newest")
    assert calls and calls[0].endswith("/newest")
    assert items[0].media_url == "https://img.example/newest.jpg"
    assert items[1].media_url == "https://img.example/older.jpg"
