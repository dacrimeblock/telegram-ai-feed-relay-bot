from datetime import datetime, timezone

from blog_google_parser import _parse_date_to_ts, parse_sitemap


def test_parse_date_to_ts_accepts_iso8601():
    ts = _parse_date_to_ts("2026-02-26T00:11:44.764Z")
    assert ts > 0


def test_parse_sitemap_cutoff_keeps_recent_iso_lastmod():
    xml = """<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="https://www.sitemaps.org/schemas/sitemap/0.9">
  <url>
    <loc>https://example.com/new</loc>
    <lastmod>2026-02-01T10:00:00Z</lastmod>
  </url>
  <url>
    <loc>https://example.com/old</loc>
    <lastmod>2025-01-01T10:00:00Z</lastmod>
  </url>
</urlset>
"""
    cutoff = datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp()
    items = parse_sitemap(xml, path_filter=None, cutoff_ts=cutoff)
    assert [i["link"] for i in items] == ["https://example.com/new"]
