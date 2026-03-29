# -*- coding: utf-8 -*-
import asyncio
from types import SimpleNamespace

from telegram.error import BadRequest

import bot


class _DummyMessage:
    def __init__(self, chat_id=555):
        self.chat_id = chat_id
        self.texts = []

    async def reply_text(self, text, **kwargs):
        self.texts.append((text, kwargs))


class _DummyUpdate:
    def __init__(self, user_id=777, chat_id=555):
        self.message = _DummyMessage(chat_id=chat_id)
        self.effective_chat = SimpleNamespace(id=chat_id)
        self.effective_user = SimpleNamespace(id=user_id)


class _DummyContext:
    def __init__(self, args=None, bot_obj=None):
        self.args = args or []
        self.bot = bot_obj or SimpleNamespace()


def test_parse_emoji_retag_args():
    assert bot._parse_emoji_retag_args([]) == (30, 200, False)
    assert bot._parse_emoji_retag_args(["14", "50", "apply"]) == (14, 50, True)
    assert bot._parse_emoji_retag_args(["apply", "limit=17"]) == (30, 17, True)


def test_build_emoji_retag_payload_for_en(monkeypatch):
    monkeypatch.setattr(bot, "READY_CHAT_ID", "-100101")
    monkeypatch.setattr(bot, "READY_CHAT_ID_RU", "-100202")
    monkeypatch.setattr(bot, "_select_approve_emoji_id", lambda **_kwargs: "emoji_runway")

    post = {
        "chat_id": -100101,
        "message_id": 88,
        "one_liner": "Runway ships a new feature",
        "link": "https://runwayml.com/blog/new-feature",
        "post_url": "https://t.me/feedrelay/88",
    }
    payload = bot._build_emoji_retag_payload(post)
    assert payload is not None
    assert payload["emoji_id"] == "emoji_runway"
    assert payload["is_ru"] is False
    assert payload["text"].startswith("🦞 Runway ships a new feature — link")
    assert payload["entities"][0].custom_emoji_id == "emoji_runway"
    assert payload["entities"][1].url == "https://runwayml.com/blog/new-feature"


def test_cmd_emoji_retag_dry_run(monkeypatch):
    posts = [
        {
            "chat_id": -100101,
            "message_id": 11,
            "one_liner": "Runway announces integration",
            "link": "https://runwayml.com/news",
            "published_at": 300.0,
            "post_url": "https://t.me/feedrelay/11",
        },
        {
            "chat_id": -100202,
            "message_id": 12,
            "one_liner": "Unknown project update",
            "link": "https://example.com/news",
            "published_at": 200.0,
        },
        {
            "chat_id": -100101,
            "message_id": 13,
            "one_liner": "Weekly digest of news",
            "link": "https://example.com/digest",
            "published_at": 100.0,
        },
        {
            "chat_id": -100303,
            "message_id": 14,
            "one_liner": "Runway outside target channel",
            "link": "https://runwayml.com/news2",
            "published_at": 90.0,
        },
    ]

    async def _fake_run_blocking(func, /, *args, **kwargs):
        if func is bot.get_published_posts_since:
            return posts
        return func(*args, **kwargs)

    def _fake_select(**kwargs):
        title = (kwargs.get("title") or "").lower()
        return "emoji_runway" if "runway" in title else bot.CUSTOM_EMOJI_ID

    monkeypatch.setattr(bot, "_is_admin", lambda _uid: True)
    monkeypatch.setattr(bot, "_run_blocking", _fake_run_blocking)
    monkeypatch.setattr(bot, "_select_approve_emoji_id", _fake_select)
    monkeypatch.setattr(bot, "APPROVE_LOGO_EMOJI_ENABLED", True)
    monkeypatch.setattr(bot, "APPROVE_LOGO_EMOJI_RULES", [("emoji_runway", ("runway",))])
    monkeypatch.setattr(bot, "READY_CHAT_ID", "-100101")
    monkeypatch.setattr(bot, "READY_CHAT_ID_RU", "-100202")

    update = _DummyUpdate()
    context = _DummyContext(args=["30", "100"])
    asyncio.run(bot.cmd_emoji_retag(update, context))

    assert len(update.message.texts) == 1
    reply = update.message.texts[0][0]
    assert "/emoji_retag dry-run" in reply
    assert "Кандидаты с logo-match: <b>1</b>" in reply
    assert "special=1" in reply
    assert "no_match=1" in reply
    assert "non-target=1" in reply


def test_cmd_emoji_retag_apply_edits_text_and_caption(monkeypatch):
    posts = [
        {
            "chat_id": -100101,
            "message_id": 11,
            "one_liner": "Runway ships release one",
            "link": "https://runwayml.com/r1",
            "published_at": 300.0,
        },
        {
            "chat_id": -100101,
            "message_id": 12,
            "one_liner": "Runway ships release two",
            "link": "https://runwayml.com/r2",
            "published_at": 200.0,
        },
        {
            "chat_id": -100101,
            "message_id": 13,
            "one_liner": "Runway ships release three",
            "link": "https://runwayml.com/r3",
            "published_at": 100.0,
        },
    ]

    class _ApplyBot:
        def __init__(self):
            self.text_calls = []
            self.caption_calls = []

        async def edit_message_text(self, **kwargs):
            self.text_calls.append(dict(kwargs))
            mid = int(kwargs.get("message_id") or 0)
            if mid == 12:
                raise BadRequest("There is no text in the message to edit")
            if mid == 13:
                raise BadRequest("Message is not modified")
            return True

        async def edit_message_caption(self, **kwargs):
            self.caption_calls.append(dict(kwargs))
            return True

    async def _fake_run_blocking(func, /, *args, **kwargs):
        if func is bot.get_published_posts_since:
            return posts
        return func(*args, **kwargs)

    monkeypatch.setattr(bot, "_is_admin", lambda _uid: True)
    monkeypatch.setattr(bot, "_run_blocking", _fake_run_blocking)
    monkeypatch.setattr(bot, "_select_approve_emoji_id", lambda **_kwargs: "emoji_runway")
    monkeypatch.setattr(bot, "APPROVE_LOGO_EMOJI_ENABLED", True)
    monkeypatch.setattr(bot, "APPROVE_LOGO_EMOJI_RULES", [("emoji_runway", ("runway",))])
    monkeypatch.setattr(bot, "READY_CHAT_ID", "-100101")
    monkeypatch.setattr(bot, "READY_CHAT_ID_RU", "-100202")

    update = _DummyUpdate()
    context = _DummyContext(args=["30", "10", "apply"], bot_obj=_ApplyBot())
    asyncio.run(bot.cmd_emoji_retag(update, context))

    assert len(update.message.texts) == 2
    summary = update.message.texts[-1][0]
    assert "/emoji_retag apply завершён" in summary
    assert "Обновлено text: <b>1</b>" in summary
    assert "Обновлено caption: <b>1</b>" in summary
    assert "Без изменений: <b>1</b>" in summary
    assert "Ошибки: <b>0</b>" in summary

