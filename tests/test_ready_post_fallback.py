import asyncio
from types import SimpleNamespace
from urllib.parse import quote

from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import BadRequest

import bot
import bot_helpers


class _Msg:
    def __init__(self, message_id: int, chat_id: int = 123, chat_username: str = "feedrelay"):
        self.message_id = message_id
        self.chat_id = chat_id
        self.chat = SimpleNamespace(id=chat_id, username=chat_username)


class _FakeBotPhotoFails:
    def __init__(self):
        self.calls = []

    async def send_photo(self, **kwargs):
        self.calls.append(("photo", dict(kwargs)))
        raise BadRequest("Wrong type of the web page content")

    async def send_message(self, **kwargs):
        self.calls.append(("message", dict(kwargs)))
        return _Msg(777)

    async def edit_message_reply_markup(self, **kwargs):
        self.calls.append(("edit_reply_markup", dict(kwargs)))
        return True


class _FakeContext:
    def __init__(self):
        self.bot = _FakeBotPhotoFails()


class _FakeBotPhotoFailsNoDocument:
    def __init__(self):
        self.calls = []

    async def send_photo(self, **kwargs):
        self.calls.append(("photo", dict(kwargs)))
        raise BadRequest("Wrong type of the web page content")

    async def send_document(self, **kwargs):
        self.calls.append(("document", dict(kwargs)))
        raise AssertionError("send_document must not be used for image posts")

    async def send_message(self, **kwargs):
        self.calls.append(("message", dict(kwargs)))
        return _Msg(999)

    async def edit_message_reply_markup(self, **kwargs):
        self.calls.append(("edit_reply_markup", dict(kwargs)))
        return True


class _FakeContextDoc:
    def __init__(self):
        self.bot = _FakeBotPhotoFailsNoDocument()


def test_send_ready_post_photo_fallbacks_to_text():
    ctx = _FakeContext()
    ref = asyncio.run(
        bot._send_ready_post_to_channel(
            context=ctx,
            chat_id=123,
            ready_text="hello",
            entities=[],
            media_url="https://bad.example/image.png",
            video_url=None,
            log_prefix="test: ",
        )
    )
    assert ref["edit_kind"] == "text"
    assert ref["message_id"] == 777
    assert [k for k, _ in ctx.bot.calls] == ["photo", "message", "edit_reply_markup"]
    assert ctx.bot.calls[1][1]["disable_web_page_preview"] is True
    markup = ctx.bot.calls[2][1]["reply_markup"]
    button = markup.inline_keyboard[0][0].to_dict()
    assert button["text"] == "Share"
    assert button["style"] == "danger"
    assert button["url"] == f"https://t.me/share/url?url={quote('https://t.me/feedrelay/777', safe='')}"


def test_send_ready_post_video_and_photo_fail_then_text(monkeypatch):
    async def _video_fail(*args, **kwargs):
        raise BadRequest("video unavailable")

    monkeypatch.setattr(bot, "_send_video_with_fallbacks", _video_fail)

    ctx = _FakeContext()
    ref = asyncio.run(
        bot._send_ready_post_to_channel(
            context=ctx,
            chat_id=123,
            ready_text="hello",
            entities=[],
            media_url="https://bad.example/image.png",
            video_url="https://bad.example/video.mp4",
            log_prefix="test: ",
        )
    )
    assert ref["edit_kind"] == "text"
    assert ref["message_id"] == 777
    assert [k for k, _ in ctx.bot.calls] == ["photo", "message", "edit_reply_markup"]
    assert ctx.bot.calls[1][1]["disable_web_page_preview"] is True


def test_send_ready_post_photo_never_falls_back_to_document(monkeypatch):
    class _Resp:
        status_code = 200
        headers = {"Content-Type": "image/png"}

        def raise_for_status(self):
            return None

        def iter_content(self, chunk_size=65536):
            yield b"\x89PNG\r\n\x1a\n" + b"x" * 256

    monkeypatch.setattr(bot.requests, "get", lambda *args, **kwargs: _Resp())

    ctx = _FakeContextDoc()
    ref = asyncio.run(
        bot._send_ready_post_to_channel(
            context=ctx,
            chat_id=123,
            ready_text="hello",
            entities=[],
            media_url="https://example.com/image.png",
            video_url=None,
            log_prefix="test: ",
        )
    )
    assert ref["edit_kind"] == "text"
    assert ref["message_id"] == 999
    kinds = [k for k, _ in ctx.bot.calls]
    assert kinds.count("photo") >= 2
    assert "document" not in kinds
    assert "message" in kinds
    assert "edit_reply_markup" in kinds


def test_send_ready_post_ru_share_button_uses_ru_label_and_text():
    ctx = _FakeContext()
    ref = asyncio.run(
        bot._send_ready_post_to_channel(
            context=ctx,
            chat_id=123,
            ready_text="privet",
            entities=[],
            media_url=None,
            video_url=None,
            share_lang="ru",
        )
    )
    assert ref["message_id"] == 777
    assert [k for k, _ in ctx.bot.calls] == ["message", "edit_reply_markup"]
    markup = ctx.bot.calls[1][1]["reply_markup"]
    button = markup.inline_keyboard[0][0].to_dict()
    assert button["text"] == "Поделиться"
    assert button["url"] == f"https://t.me/share/url?url={quote('https://t.me/feedrelay/777', safe='')}"


def test_merge_channel_share_markup_replaces_old_share_row_without_duplication():
    post_url = "https://t.me/feedrelay/768"
    old_share_url = "https://t.me/share/url?url=https%3A%2F%2Ft.me%2Ffeedrelay%2F768&text=%F0%9F%A6%9E+Read+on+AI+Feed+Relay"
    existing = InlineKeyboardMarkup(
        [[InlineKeyboardButton(text="Share", url=old_share_url, api_kwargs={"style": "danger"})]]
    )

    merged = bot._merge_channel_share_markup(existing, post_url, share_lang="en")

    assert merged is not None
    assert len(merged.inline_keyboard) == 1
    button = merged.inline_keyboard[0][0].to_dict()
    assert button["text"] == "Share"
    assert button["style"] == "danger"
    assert button["url"] == f"https://t.me/share/url?url={quote(post_url, safe='')}"


def test_merge_channel_share_markup_replaces_old_deeplink_row_without_duplication(monkeypatch):
    monkeypatch.setattr(bot_helpers, "BOT_USERNAME", "mdpg1337bot")
    post_url = "https://t.me/feedrelay/768"
    existing = InlineKeyboardMarkup(
        [[InlineKeyboardButton(text="Share", url="https://t.me/mdpg1337bot?start=sh_en_feedrelay_768", api_kwargs={"style": "danger"})]]
    )

    merged = bot._merge_channel_share_markup(existing, post_url, share_lang="en")

    assert merged is not None
    assert len(merged.inline_keyboard) == 1
    button = merged.inline_keyboard[0][0].to_dict()
    assert button["text"] == "Share"
    assert button["style"] == "danger"
    assert button["url"] == f"https://t.me/share/url?url={quote(post_url, safe='')}"


def test_merge_channel_share_markup_collapses_duplicate_share_rows():
    post_url = "https://t.me/feedrelay/731"
    share_url = f"https://t.me/share/url?url={quote(post_url, safe='')}"
    existing = InlineKeyboardMarkup(
        [
            [InlineKeyboardButton(text="Share", url=share_url, api_kwargs={"style": "danger"})],
            [InlineKeyboardButton(text="Share", url=share_url, api_kwargs={"style": "danger"})],
        ]
    )

    merged = bot._merge_channel_share_markup(existing, post_url, share_lang="en")

    assert merged is not None
    assert len(merged.inline_keyboard) == 1
    button = merged.inline_keyboard[0][0].to_dict()
    assert button["text"] == "Share"
    assert button["url"] == share_url


def test_build_channel_share_markup_uses_primary_style_for_aireleases(monkeypatch):
    monkeypatch.setattr(bot_helpers, "CHANNEL_SHARE_BUTTON_STYLE_AIRELEASES", "primary")
    monkeypatch.setattr(bot_helpers, "PUBLIC_CHANGELOG_USERNAME", "aireleases")

    markup = bot._build_channel_share_markup("https://t.me/aireleases/292", share_lang="en")

    assert markup is not None
    button = markup.inline_keyboard[0][0].to_dict()
    assert button["text"] == "Share"
    assert button["style"] == "primary"
    assert button["url"] == f"https://t.me/share/url?url={quote('https://t.me/aireleases/292', safe='')}"
