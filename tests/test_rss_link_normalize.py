# -*- coding: utf-8 -*-

from rss import _normalize_link_for_dedupe


def test_normalize_link_for_dedupe_maps_nitter_status_to_x():
    got = _normalize_link_for_dedupe("https://nitter.net/emollick/status/2028712251796967464#m")
    assert got == "https://x.com/emollick/status/2028712251796967464"


def test_normalize_link_for_dedupe_maps_twitter_status_to_x():
    got = _normalize_link_for_dedupe("https://twitter.com/emollick/status/2028712251796967464?s=20")
    assert got == "https://x.com/emollick/status/2028712251796967464"
