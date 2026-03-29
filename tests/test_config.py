# -*- coding: utf-8 -*-
"""Минимальные тесты config: get_parser_sources при отсутствии файла возвращает дефолт из env."""
import pytest

from config import (
    assert_runtime_safety,
    dedupe_parser_sources,
    get_feed_source_name,
    get_parser_sources,
    normalize_hf_org_token,
    parser_source_identity,
)


def test_get_parser_sources_without_file_uses_env_default(monkeypatch):
    """При отсутствии parser_sources.txt используется PARSER_SOURCES из env или 'blog_google'."""
    monkeypatch.delenv("PARSER_SOURCES", raising=False)
    sources = get_parser_sources()
    assert isinstance(sources, list)
    assert len(sources) >= 1
    assert sources[0].get("type") == "blog_google"


def test_assert_runtime_safety_blocks_protected_chat_ids():
    with pytest.raises(RuntimeError):
        assert_runtime_safety(
            app_env="staging",
            protected_chat_ids={"-100111", "-100222"},
            safety_block_on_protected_chats=True,
            targets={
                "MOD_CHAT_ID": "-100555",
                "READY_CHAT_ID": "-100222",
                "READY_CHAT_ID_RU": "-100777",
            },
        )


def test_assert_runtime_safety_allows_non_protected_targets():
    assert_runtime_safety(
        app_env="staging",
        protected_chat_ids={"-100111", "-100222"},
        safety_block_on_protected_chats=True,
        targets={
            "MOD_CHAT_ID": "-100555",
            "READY_CHAT_ID": "-100666",
            "READY_CHAT_ID_RU": "-100777",
        },
    )


def test_assert_runtime_safety_blocks_equal_ready_and_github_targets():
    with pytest.raises(RuntimeError):
        assert_runtime_safety(
            app_env="production",
            protected_chat_ids=set(),
            safety_block_on_protected_chats=True,
            targets={
                "READY_CHAT_ID": "-1003743041656",
                "GITHUB_READY_CHAT_ID": "-1003743041656",
            },
        )


def test_get_feed_source_name_for_github_release_source():
    name = get_feed_source_name("github:openai/openai-python")
    assert "GitHub Releases" in name
    assert "openai/openai-python" in name


def test_get_feed_source_name_for_awesome_github_source():
    name = get_feed_source_name("github_awesome:e2b-dev/awesome-ai-agents")
    assert "Awesome GitHub" in name
    assert "e2b-dev/awesome-ai-agents" in name


def test_get_feed_source_name_for_hf_source():
    name = get_feed_source_name("hf:Qwen")
    assert "Hugging Face Updates" in name
    assert "Qwen" in name


def test_normalize_hf_org_token_accepts_org_url():
    assert normalize_hf_org_token("Qwen") == "Qwen"
    assert normalize_hf_org_token("https://huggingface.co/Qwen") == "Qwen"
    assert normalize_hf_org_token("https://huggingface.co/organizations/Qwen") == "Qwen"
    assert normalize_hf_org_token("https://huggingface.co/models") == ""


def test_parser_source_identity_distinguishes_same_url_with_different_filters():
    s1 = {"type": "sitemap", "url": "https://example.com/sitemap.xml", "path_filter": "/news"}
    s2 = {"type": "sitemap", "url": "https://example.com/sitemap.xml", "path_filter": "/research"}
    assert parser_source_identity(s1) != parser_source_identity(s2)


def test_dedupe_parser_sources_removes_exact_duplicates_only():
    sources = [
        {"type": "claude_release_notes"},
        {"type": "claude_release_notes"},
        {"type": "sitemap", "url": "https://example.com/sitemap.xml", "path_filter": "/news"},
        {"type": "sitemap", "url": "https://example.com/sitemap.xml", "path_filter": "/research"},
        {"type": "sitemap", "url": "https://example.com/sitemap.xml", "path_filter": "/news"},
    ]
    out = dedupe_parser_sources(sources)
    assert len(out) == 3


def test_parser_source_identity_legacy_sitemap_equals_new_adapter_token():
    legacy = {"type": "sitemap", "url": "https://the-decoder.com/sitemap.xml", "path_filter": None}
    adapter = {"type": "the_decoder_feed"}
    assert parser_source_identity(legacy) == parser_source_identity(adapter)


def test_parser_source_identity_cnbc_listing_url_equals_cnbc_adapter_token():
    legacy = {"type": "sitemap", "url": "https://www.cnbc.com/ai-artificial-intelligence/", "path_filter": None}
    adapter = {"type": "cnbc_ai_feed"}
    assert parser_source_identity(legacy) == parser_source_identity(adapter)


def test_parser_source_identity_codex_changelog_url_equals_codex_adapter_token():
    legacy = {"type": "sitemap", "url": "https://developers.openai.com/codex/changelog/", "path_filter": None}
    adapter = {"type": "openai_codex_changelog"}
    assert parser_source_identity(legacy) == parser_source_identity(adapter)


def test_parser_source_identity_time_ai_url_equals_time_ai_adapter_token():
    legacy = {"type": "sitemap", "url": "https://time.com/tag/ai/", "path_filter": None}
    adapter = {"type": "time_ai_feed"}
    assert parser_source_identity(legacy) == parser_source_identity(adapter)


def test_parser_source_identity_wsj_ai_url_equals_wsj_ai_adapter_token():
    legacy = {"type": "sitemap", "url": "https://www.wsj.com/tech/ai/", "path_filter": None}
    adapter = {"type": "wsj_ai_feed"}
    assert parser_source_identity(legacy) == parser_source_identity(adapter)
