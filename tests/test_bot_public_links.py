# -*- coding: utf-8 -*-

import bot


def test_public_source_link_maps_nitter_status_to_x():
    got = bot._public_source_link("https://nitter.net/emollick/status/2028712251796967464#m")
    assert got == "https://x.com/emollick/status/2028712251796967464"


def test_public_source_link_maps_twitter_status_to_x():
    got = bot._public_source_link("https://twitter.com/emollick/status/2028712251796967464?s=20")
    assert got == "https://x.com/emollick/status/2028712251796967464"
