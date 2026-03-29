# -*- coding: utf-8 -*-
from datetime import datetime, timezone

import bot


def _iso_date(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")


def test_extract_source_publication_ts_from_html_reads_jsonld_datepublished():
    html = """
    <html><head>
      <script type="application/ld+json">
        {"@type":"NewsArticle","datePublished":"2026-02-17T18:00:00.000Z"}
      </script>
    </head></html>
    """
    ts, source = bot._extract_source_publication_ts_from_html(html)
    assert ts > 0
    assert _iso_date(ts) == "2026-02-17"
    assert source.startswith("json:")


def test_extract_source_publication_ts_from_html_reads_published_on_js_field():
    html = """
    <html><head>
      <script>
        window.__ARTICLE__ = {"publishedOn":"2026-02-24T22:22:03.000Z"};
      </script>
    </head></html>
    """
    ts, source = bot._extract_source_publication_ts_from_html(html)
    assert ts > 0
    assert _iso_date(ts) == "2026-02-24"
    assert source in {"js:published", "json:publishedon"}


def test_extract_source_publication_ts_from_html_reads_escaped_js_blob():
    html = r"""
    <script>
      window.__DATA__ = {\"publishedOn\":\"2026-02-17T18:00:00.000Z\"};
    </script>
    """
    ts, source = bot._extract_source_publication_ts_from_html(html)
    assert ts > 0
    assert _iso_date(ts) == "2026-02-17"
    assert source == "js:published"


def test_extract_source_publication_ts_from_html_returns_zero_when_missing():
    ts, source = bot._extract_source_publication_ts_from_html("<html><body>No dates</body></html>")
    assert ts == 0.0
    assert source == "not_found"


def test_extract_source_publication_ts_from_html_prefers_visible_h1_date_over_related_js_dates():
    html = r"""
    <html><body>
      <article>
        <h1>Labor market impacts of AI: A new measure and early evidence</h1>
        <div class="body-3 agate">Mar 5, 2026</div>
      </article>
      <script>
        window.__DATA__ = {
          "publishedOn":"2026-03-05T19:59:21.508Z",
          "relatedPosts":[
            {"publishedOn":"2026-02-23T11:52:00.000Z","title":"Older related post"}
          ]
        };
      </script>
    </body></html>
    """
    ts, source = bot._extract_source_publication_ts_from_html(html)
    assert ts > 0
    assert _iso_date(ts) == "2026-03-05"
    assert source == "visible:h1_date"
