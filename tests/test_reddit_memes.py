from types import SimpleNamespace

import bot
import helpers.moderation_helpers as moderation_helpers


def _mk_item(idx: str, *, feed_url: str, link: str) -> bot.RssItem:
    return bot.RssItem(
        title=f"title-{idx}",
        link=link,
        pub_date="2026-03-10T10:00:00+00:00",
        description=f"desc-{idx}",
        dedupe_key=f"d_{idx}",
        callback_key=f"cb_{idx}",
        feed_url=feed_url,
        reddit_score=123,
        reddit_comments=4,
        reddit_metrics_source="json",
    )


def test_items_for_moderation_with_stats_include_memes_lane(monkeypatch):
    main_item = _mk_item(
        "main",
        feed_url="https://old.reddit.com/r/OpenAI/hot/.rss",
        link="https://www.reddit.com/r/OpenAI/comments/main/post/",
    )
    meme_item = _mk_item(
        "meme",
        feed_url="reddit_memes:AIDankmemes:hot:day",
        link="https://www.reddit.com/r/AIDankmemes/comments/meme/post/",
    )

    monkeypatch.setattr(bot, "X_RSSAPP_ENABLED", False)
    monkeypatch.setattr(bot, "PARSER_EXTRA_TO_MOD_ENABLED", False)
    monkeypatch.setattr(bot, "get_all_x_items", lambda: [])
    monkeypatch.setattr(bot, "get_all_reddit_items", lambda: [main_item])
    monkeypatch.setattr(bot, "get_all_reddit_meme_items", lambda: [meme_item])

    items, stats = bot._items_for_moderation_with_stats()

    assert [i.link for i in items] == [main_item.link, meme_item.link]
    assert stats.get("source_reddit") == 1
    assert stats.get("source_reddit_memes") == 1


def test_build_mod_message_uses_meme_header(monkeypatch):
    item = _mk_item(
        "meme",
        feed_url="reddit_memes:AIDankmemes:hot:day",
        link="https://www.reddit.com/r/AIDankmemes/comments/meme/post/",
    )

    monkeypatch.setattr(moderation_helpers, "_lazy_bot_helpers", lambda: SimpleNamespace(
        _esc=lambda value: value,
        _format_date_moscow=lambda value: value,
        _is_reddit_item=lambda _item: True,
        _reddit_engagement_html=lambda _item: "123 ups • 4 comments",
    ))

    text, keyboard = bot._build_mod_message(item)

    assert text.startswith("😂 <b>Кандидат на мем</b>")
    assert "Memes (r/AIDankmemes)" in text
    assert "123 ups" in text
    assert keyboard.inline_keyboard[0][0].callback_data == "APPROVE::cb_meme"
