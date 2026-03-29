# -*- coding: utf-8 -*-
"""Тесты извлечения медиа из RSS entry (в т.ч. Reddit video из summary)."""

from types import SimpleNamespace

from rss import _media_from_entry


def test_media_from_entry_extracts_reddit_video_from_summary():
    entry = SimpleNamespace(
        enclosures=[],
        media_content=None,
        media_thumbnail=[{"url": "https://external-preview.redd.it/preview123.png"}],
        summary=(
            '<table><tr><td>'
            '<a href="https://old.reddit.com/r/singularity/comments/abc/post/">'
            '<img src="https://external-preview.redd.it/preview123.png" />'
            '</a></td><td>'
            '<a href="https://v.redd.it/rwul1w25qpkg1">[link]</a>'
            "</td></tr></table>"
        ),
        content=[],
        description="",
    )

    images, video_url = _media_from_entry(entry)

    assert video_url == "https://v.redd.it/rwul1w25qpkg1/CMAF_720.mp4"
    assert images
    assert images[0].startswith("https://external-preview.redd.it/")


def test_media_from_entry_keeps_direct_mp4_video_url():
    entry = SimpleNamespace(
        enclosures=[],
        media_content=None,
        media_thumbnail=[],
        summary='<a href="https://cdn.example.com/video/demo.mp4">video</a>',
        content=[],
        description="",
    )

    images, video_url = _media_from_entry(entry)

    assert images == []
    assert video_url == "https://cdn.example.com/video/demo.mp4"


def test_media_from_entry_skips_html_banner_fallback_for_ai_news_domain():
    entry = SimpleNamespace(
        enclosures=[],
        media_content=None,
        media_thumbnail=[],
        link="https://www.artificialintelligence-news.com/news/upgrading-agentic-ai-for-finance-workflows/",
        summary="",
        content=[
            {
                "value": (
                    '<p>body</p>'
                    '<figure><img src="https://www.artificialintelligence-news.com/wp-content/uploads/2026/01/image-3.png" /></figure>'
                )
            }
        ],
        description="",
    )

    images, video_url = _media_from_entry(entry)

    assert images == []
    assert video_url is None


def test_media_from_entry_normalizes_nitter_pic_to_pbs_large():
    entry = SimpleNamespace(
        enclosures=[],
        media_content=[
            {
                "url": "https://nitter.net/pic/media%2FFU5n4r9XEAQmA8Q.jpg%3Fformat%3Djpg%26name%3Dsmall",
            }
        ],
        media_thumbnail=[],
        summary="",
        content=[],
        description="",
    )

    images, video_url = _media_from_entry(entry)

    assert video_url is None
    assert images == [
        "https://pbs.twimg.com/media/FU5n4r9XEAQmA8Q.jpg?format=jpg&name=large"
    ]
