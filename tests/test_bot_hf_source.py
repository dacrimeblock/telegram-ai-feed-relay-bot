from datetime import datetime, timezone

import bot


def test_items_for_auto_publish_with_stats_includes_hf_source(monkeypatch):
    fresh_pub = datetime.now(timezone.utc).isoformat()
    item = bot.RssItem(
        title="Qwen updated Qwen3.5-35B-A3B (abcdef01) on Hugging Face",
        link="https://huggingface.co/Qwen/Qwen3.5-35B-A3B/tree/abcdef0123456789",
        pub_date=fresh_pub,
        description="HF model update",
        dedupe_key="hf:qwen/qwen3.5-35b-a3b:abcdef0123456789",
        callback_key="c_hf_1",
        feed_url="hf:Qwen",
    )

    monkeypatch.setattr(bot, "RSS_URL", "")
    monkeypatch.setattr(bot, "RSS_URL_X", "")
    monkeypatch.setattr(bot, "X_RSSAPP_ENABLED", False)
    monkeypatch.setattr(bot, "RELEASEBOT_ENABLED", False)
    monkeypatch.setattr(bot, "WEBSITES_RSS_ENABLED", False)
    monkeypatch.setattr(bot, "WEBSITES_RSS_AUTOPUBLISH_ENABLED", False)
    monkeypatch.setattr(bot, "WEBSITES_RSS_URLS", [])
    monkeypatch.setattr(bot, "WEBSITES_RSS_URL", "")
    monkeypatch.setattr(bot, "fetch_feed", lambda _url: [])
    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_ENABLED", False)
    monkeypatch.setattr(bot, "get_all_github_release_items", lambda: [])
    monkeypatch.setattr(bot, "get_all_hf_hub_items", lambda: [item])

    items, stats = bot._items_for_auto_publish_with_stats(lookback_days=2)

    assert len(items) == 1
    assert items[0].feed_url == "hf:Qwen"
    assert stats.get("source_hf") == 1


def test_resolve_ready_targets_for_hf_item_uses_github_overrides(monkeypatch):
    monkeypatch.setattr(bot, "READY_CHAT_ID", "-100111")
    monkeypatch.setattr(bot, "READY_CHAT_ID_RU", "-100222")
    monkeypatch.setattr(bot, "GITHUB_READY_CHAT_ID", "-100999")
    monkeypatch.setattr(bot, "GITHUB_READY_CHAT_ID_RU", "-100998")
    item = bot.RssItem(
        title="hf",
        link="https://huggingface.co/Qwen/Qwen3",
        pub_date="2026-02-24T00:00:00+00:00",
        description="desc",
        dedupe_key="k_hf",
        callback_key="c_hf",
        feed_url="hf:Qwen",
    )

    en, ru = bot._resolve_ready_targets_for_item(item)
    assert en == "-100999"
    assert ru == "-100998"


def test_resolve_ready_targets_for_hf_item_disables_ru_when_override_empty(monkeypatch):
    monkeypatch.setattr(bot, "READY_CHAT_ID", "-100111")
    monkeypatch.setattr(bot, "READY_CHAT_ID_RU", "-100222")
    monkeypatch.setattr(bot, "GITHUB_READY_CHAT_ID", "-100999")
    monkeypatch.setattr(bot, "GITHUB_READY_CHAT_ID_RU", "")
    item = bot.RssItem(
        title="hf",
        link="https://huggingface.co/deepseek-ai/DeepSeek-R1",
        pub_date="2026-02-24T00:00:00+00:00",
        description="desc",
        dedupe_key="k_hf2",
        callback_key="c_hf2",
        feed_url="hf:deepseek-ai",
    )

    en, ru = bot._resolve_ready_targets_for_item(item)
    assert en == "-100999"
    assert ru == ""


def test_prepare_oneliner_inputs_for_hf_focuses_on_functional_change():
    item = bot.RssItem(
        title="Qwen updated Qwen3.5-35B-A3B: README.md updated to add support for image-text-to-text tasks",
        link="https://huggingface.co/Qwen/Qwen3.5-35B-A3B/tree/abcdef0123456789",
        pub_date="2026-02-24T16:31:54+00:00",
        description=(
            "Model update in Qwen: Qwen/Qwen3.5-35B-A3B; "
            "change=README.md updated to add support for image-text-to-text tasks; "
            "task=image-text-to-text"
        ),
        dedupe_key="hf:qwen/qwen3.5-35b-a3b:abcdef0123456789",
        callback_key="c_hf_ctx",
        feed_url="hf:Qwen",
    )
    prepared_desc, prepared_article_text, style_hint = bot._prepare_oneliner_inputs_for_item(
        item,
        item.title,
        item.description,
        "README.md changed to describe image-text-to-text support",
    )

    assert prepared_article_text == ""
    assert style_hint == ""
    assert "functional_change=" in prepared_desc
    assert "image-text-to-text tasks" in prepared_desc.lower()
    assert "readme" not in prepared_desc.lower()


def test_prepare_oneliner_inputs_for_hf_blog_sets_style_hint():
    item = bot.RssItem(
        title="Mixture of Experts (MoEs) in Transformers",
        link="https://huggingface.co/blog/moe-transformers",
        pub_date="2026-02-26T00:00:00+00:00",
        description="A practical guide to MoE tradeoffs and serving speed.",
        dedupe_key="k_hf_blog",
        callback_key="c_hf_blog",
        feed_url="parser:hf_blog_feed",
    )
    prepared_desc, prepared_article_text, style_hint = bot._prepare_oneliner_inputs_for_item(
        item,
        item.title,
        item.description,
        "Long article text",
    )
    assert prepared_desc == item.description
    assert prepared_article_text == "Long article text"
    assert "external newsroom voice" in style_hint.lower()


def test_fetch_article_text_for_hf_item_skips_network(monkeypatch):
    item = bot.RssItem(
        title="hf",
        link="https://huggingface.co/Qwen/Qwen3",
        pub_date="2026-02-24T00:00:00+00:00",
        description="desc",
        dedupe_key="k_hf3",
        callback_key="c_hf3",
        feed_url="hf:Qwen",
    )
    called = {"fetch": 0}

    def _fake_fetch(*_args, **_kwargs):
        called["fetch"] += 1
        return "article text"

    monkeypatch.setattr(bot, "fetch_article_text", _fake_fetch)
    article_text = bot._fetch_article_text_for_item(item, item.link, 6000, item.description)

    assert article_text == ""
    assert called["fetch"] == 0
