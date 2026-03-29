import bot
from datetime import datetime, timezone


def test_items_for_auto_publish_with_stats_includes_github_source(monkeypatch):
    fresh_pub_date = datetime.now(timezone.utc).isoformat()
    item = bot.RssItem(
        title="openai/openai-python released v2.1.0",
        link="https://github.com/openai/openai-python/releases/tag/v2.1.0",
        pub_date=fresh_pub_date,
        description="Release notes",
        dedupe_key="https://github.com/openai/openai-python/releases/tag/v2.1.0",
        callback_key="c_gh_1",
        feed_url="github:openai/openai-python",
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
    monkeypatch.setattr(bot, "get_all_hf_hub_items", lambda: [])
    monkeypatch.setattr(bot, "PARSER_AUTOPUBLISH_ENABLED", False)
    monkeypatch.setattr(bot, "get_all_github_release_items", lambda: [item])

    items, stats = bot._items_for_auto_publish_with_stats(lookback_days=2)

    assert len(items) == 1
    assert items[0].link.endswith("/v2.1.0")
    assert stats.get("source_github") == 1


def test_resolve_ready_targets_for_github_item_uses_github_overrides(monkeypatch):
    monkeypatch.setattr(bot, "READY_CHAT_ID", "-100111")
    monkeypatch.setattr(bot, "READY_CHAT_ID_RU", "-100222")
    monkeypatch.setattr(bot, "GITHUB_READY_CHAT_ID", "-100999")
    monkeypatch.setattr(bot, "GITHUB_READY_CHAT_ID_RU", "-100998")
    item = bot.RssItem(
        title="gh",
        link="https://github.com/anthropics/claude-code/releases/tag/v1.0.0",
        pub_date="2026-02-24T00:00:00+00:00",
        description="desc",
        dedupe_key="k",
        callback_key="c",
        feed_url="github:anthropics/claude-code",
    )

    en, ru = bot._resolve_ready_targets_for_item(item)
    assert en == "-100999"
    assert ru == "-100998"


def test_resolve_ready_targets_for_github_item_disables_ru_when_github_ru_empty(monkeypatch):
    monkeypatch.setattr(bot, "READY_CHAT_ID", "-100111")
    monkeypatch.setattr(bot, "READY_CHAT_ID_RU", "-100222")
    monkeypatch.setattr(bot, "GITHUB_READY_CHAT_ID", "-100999")
    monkeypatch.setattr(bot, "GITHUB_READY_CHAT_ID_RU", "")
    item = bot.RssItem(
        title="gh",
        link="https://github.com/openai/openai-python/releases/tag/v1.0.0",
        pub_date="2026-02-24T00:00:00+00:00",
        description="desc",
        dedupe_key="k2",
        callback_key="c2",
        feed_url="github:openai/openai-python",
    )

    en, ru = bot._resolve_ready_targets_for_item(item)
    assert en == "-100999"
    assert ru == ""


def test_resolve_ready_targets_for_awesome_github_item_uses_aireleases_en_only(monkeypatch):
    """Awesome GitHub posts go to aireleases (GITHUB_READY_CHAT_ID), not GITHUB_AWESOME_READY_CHAT_ID."""
    monkeypatch.setattr(bot, "READY_CHAT_ID", "-100111")
    monkeypatch.setattr(bot, "READY_CHAT_ID_RU", "-100222")
    monkeypatch.setattr(bot, "GITHUB_READY_CHAT_ID", "-100999")
    monkeypatch.setattr(bot, "GITHUB_READY_CHAT_ID_RU", "-100998")
    monkeypatch.setattr(bot, "GITHUB_AWESOME_READY_CHAT_ID", "-100777")
    item = bot.RssItem(
        title="awesome",
        link="https://github.com/e2b-dev/awesome-ai-agents/releases/tag/v1.6",
        pub_date="2026-02-24T00:00:00+00:00",
        description="desc",
        dedupe_key="k_awesome",
        callback_key="c_awesome",
        feed_url="github_awesome:e2b-dev/awesome-ai-agents",
    )

    en, ru = bot._resolve_ready_targets_for_item(item)
    assert en == "-100999"
    assert ru == ""


def test_resolve_ready_targets_for_non_github_item_keeps_default_channels(monkeypatch):
    monkeypatch.setattr(bot, "READY_CHAT_ID", "-100111")
    monkeypatch.setattr(bot, "READY_CHAT_ID_RU", "-100222")
    monkeypatch.setattr(bot, "GITHUB_READY_CHAT_ID", "-100999")
    monkeypatch.setattr(bot, "GITHUB_READY_CHAT_ID_RU", "-100998")
    item = bot.RssItem(
        title="rss",
        link="https://example.com/post",
        pub_date="2026-02-24T00:00:00+00:00",
        description="desc",
        dedupe_key="k3",
        callback_key="c3",
        feed_url="https://releasebot.io/feed/sample.rss",
    )

    en, ru = bot._resolve_ready_targets_for_item(item)
    assert en == "-100111"
    assert ru == "-100222"


def test_resolve_ready_targets_for_claude_release_notes_item_keeps_default_channels(monkeypatch):
    monkeypatch.setattr(bot, "READY_CHAT_ID", "-100111")
    monkeypatch.setattr(bot, "READY_CHAT_ID_RU", "-100222")
    monkeypatch.setattr(bot, "GITHUB_READY_CHAT_ID", "-100999")
    monkeypatch.setattr(bot, "GITHUB_READY_CHAT_ID_RU", "")
    item = bot.RssItem(
        title="Claude release notes",
        link="https://support.claude.com/en/articles/12138966-release-notes#2026-02-25",
        pub_date="2026-02-25T00:00:00+00:00",
        description="desc",
        dedupe_key="k4",
        callback_key="c4",
        feed_url="parser:claude_release_notes",
    )
    en, ru = bot._resolve_ready_targets_for_item(item)
    assert en == "-100111"
    assert ru == "-100222"


def test_resolve_ready_targets_for_openai_codex_changelog_item_uses_github_overrides(monkeypatch):
    monkeypatch.setattr(bot, "READY_CHAT_ID", "-100111")
    monkeypatch.setattr(bot, "READY_CHAT_ID_RU", "-100222")
    monkeypatch.setattr(bot, "GITHUB_READY_CHAT_ID", "-100999")
    monkeypatch.setattr(bot, "GITHUB_READY_CHAT_ID_RU", "")
    item = bot.RssItem(
        title="OpenAI Codex changelog",
        link="https://developers.openai.com/codex/changelog/",
        pub_date="2026-02-27T00:00:00+00:00",
        description="desc",
        dedupe_key="k5",
        callback_key="c5",
        feed_url="parser:openai_codex_changelog",
    )
    en, ru = bot._resolve_ready_targets_for_item(item)
    assert en == "-100999"
    assert ru == ""
