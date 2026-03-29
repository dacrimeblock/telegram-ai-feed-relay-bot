# -*- coding: utf-8 -*-
from release_curation import analyze_release_item


def test_release_cycle_strips_numeric_build_suffix_for_releasebot_bursts():
    first = analyze_release_item(
        "Copilot CLI v0.0.415-1 introduced show_file",
        "Release notes for build -1.",
        "https://example.com/copilot/v0.0.415-1",
        fallback_group_day="2026-02-24",
    )
    second = analyze_release_item(
        "Copilot CLI v0.0.415-0 introduced show_file",
        "Release notes for build -0.",
        "https://example.com/copilot/v0.0.415-0",
        fallback_group_day="2026-02-24",
    )

    assert first.applicable is True
    assert second.applicable is True
    assert first.release_cycle == "0.0.415"
    assert second.release_cycle == "0.0.415"
    assert first.group_key == second.group_key
