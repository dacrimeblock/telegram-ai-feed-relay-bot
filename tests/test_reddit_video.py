# -*- coding: utf-8 -*-

from reddit_video import (
    is_vreddit_video_url,
    reddit_audio_stream_candidates,
    reddit_video_stream_candidates,
)


def test_is_vreddit_video_url():
    assert is_vreddit_video_url("https://v.redd.it/rwul1w25qpkg1")
    assert is_vreddit_video_url("https://v.redd.it/rwul1w25qpkg1/CMAF_720.mp4")
    assert not is_vreddit_video_url("https://old.reddit.com/r/singularity/comments/abc")


def test_reddit_video_stream_candidates_include_dash_and_cmaf():
    cands = reddit_video_stream_candidates("https://v.redd.it/rwul1w25qpkg1")
    assert cands
    assert cands[0] == "https://v.redd.it/rwul1w25qpkg1"
    assert cands.index("https://v.redd.it/rwul1w25qpkg1/CMAF_720.mp4") < cands.index(
        "https://v.redd.it/rwul1w25qpkg1/DASH_720.mp4?source=fallback"
    )
    assert "https://v.redd.it/rwul1w25qpkg1/DASH_720.mp4?source=fallback" in cands
    assert "https://v.redd.it/rwul1w25qpkg1/CMAF_720.mp4" in cands


def test_reddit_audio_stream_candidates():
    cands = reddit_audio_stream_candidates("https://v.redd.it/rwul1w25qpkg1/CMAF_720.mp4")
    assert cands
    assert cands[0] == "https://v.redd.it/rwul1w25qpkg1/DASH_AUDIO_128.mp4"
    assert "https://v.redd.it/rwul1w25qpkg1/DASH_AUDIO_64.mp4" in cands
