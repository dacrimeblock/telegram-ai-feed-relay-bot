import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace
from urllib.parse import quote

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

import bot
from handlers import channel_post as channel_post_handler


class _FakeBot:
    def __init__(self):
        self.calls = []

    async def edit_message_reply_markup(self, **kwargs):
        self.calls.append(dict(kwargs))
        return True


class _FakeContext:
    def __init__(self):
        self.bot = _FakeBot()


def _make_message(
    *,
    chat_id: int,
    message_id: int,
    username: str,
    text: str = "Test post",
    reply_markup=None,
):
    return SimpleNamespace(
        chat_id=chat_id,
        message_id=message_id,
        text=text,
        caption=None,
        entities=[],
        caption_entities=[],
        reply_markup=reply_markup,
        chat=SimpleNamespace(id=chat_id, username=username),
        date=datetime(2026, 3, 10, 12, 0, tzinfo=timezone.utc),
        link=f"https://t.me/{username}/{message_id}",
    )


def test_channel_post_handler_attaches_share_button_and_preserves_existing_markup(monkeypatch):
    saved = []
    autopost_calls = []

    monkeypatch.setattr(channel_post_handler, "_tracked_channel_ids", lambda: {"123"})
    monkeypatch.setattr(channel_post_handler, "_extract_source_link_from_message", lambda text, entities: "https://example.com/source")
    monkeypatch.setattr(channel_post_handler, "_extract_channel_one_liner", lambda text: "Manual one-liner")
    monkeypatch.setattr(channel_post_handler, "_share_lang_for_chat_id", lambda chat_id: "en")
    monkeypatch.setattr(
        channel_post_handler,
        "save_channel_post",
        lambda *args: saved.append(args),
    )

    async def _fake_autopost(**kwargs):
        autopost_calls.append(kwargs)

    monkeypatch.setattr(channel_post_handler, "_maybe_autopost_to_x", _fake_autopost)

    existing_markup = InlineKeyboardMarkup(
        [[InlineKeyboardButton(text="Open", url="https://example.com/open")]]
    )
    msg = _make_message(
        chat_id=123,
        message_id=77,
        username="feedrelay",
        reply_markup=existing_markup,
    )
    update = SimpleNamespace(channel_post=msg, edited_channel_post=None)
    context = _FakeContext()

    asyncio.run(channel_post_handler._on_channel_post(update, context))

    assert len(saved) == 1
    assert len(autopost_calls) == 1
    assert len(context.bot.calls) == 1
    markup = context.bot.calls[0]["reply_markup"]
    assert len(markup.inline_keyboard) == 2
    assert markup.inline_keyboard[0][0].to_dict()["text"] == "Open"
    share_button = markup.inline_keyboard[1][0].to_dict()
    assert share_button["text"] == "Share"
    assert share_button["style"] == "danger"
    assert share_button["url"] == f"https://t.me/share/url?url={quote('https://t.me/feedrelay/77', safe='')}"


def test_channel_post_handler_skips_edit_when_share_button_already_present(monkeypatch):
    saved = []

    monkeypatch.setattr(channel_post_handler, "_tracked_channel_ids", lambda: {"456"})
    monkeypatch.setattr(channel_post_handler, "_extract_source_link_from_message", lambda text, entities: "https://example.com/source")
    monkeypatch.setattr(channel_post_handler, "_extract_channel_one_liner", lambda text: "RU one-liner")
    monkeypatch.setattr(channel_post_handler, "_share_lang_for_chat_id", lambda chat_id: "ru")
    monkeypatch.setattr(
        channel_post_handler,
        "save_channel_post",
        lambda *args: saved.append(args),
    )

    async def _fail_autopost(**kwargs):
        raise AssertionError("autopost must not run for edited channel posts")

    monkeypatch.setattr(channel_post_handler, "_maybe_autopost_to_x", _fail_autopost)

    existing_markup = bot._merge_channel_share_markup(None, "https://t.me/feedrelayru/88", share_lang="ru")
    msg = _make_message(
        chat_id=456,
        message_id=88,
        username="feedrelayru",
        reply_markup=existing_markup,
    )
    update = SimpleNamespace(channel_post=None, edited_channel_post=msg)
    context = _FakeContext()

    asyncio.run(channel_post_handler._on_channel_post(update, context))

    assert len(saved) == 1
    assert context.bot.calls == []
