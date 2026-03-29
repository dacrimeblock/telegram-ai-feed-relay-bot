import asyncio
from types import SimpleNamespace

import bot


class DummyMessage:
    def __init__(self, text="/ru_article", chat_id=777):
        self.text = text
        self.chat_id = chat_id
        self.replies = []

    async def reply_text(self, text, **kwargs):
        self.replies.append((text, kwargs))
        return SimpleNamespace(message_id=len(self.replies))


class DummyUpdate:
    def __init__(self, text="/ru_article", user_id=777, chat_id=777):
        self.message = DummyMessage(text=text, chat_id=chat_id)
        self.effective_user = SimpleNamespace(id=user_id)


class DummyContext:
    def __init__(self, args=None):
        self.args = list(args or [])
        self.bot = SimpleNamespace()


def test_cmd_ru_article_success(monkeypatch):
    async def fake_run_blocking(func, /, *args, **kwargs):
        return func(*args, **kwargs)

    async def fake_build_link(**kwargs):
        return "https://telegra.ph/manual-ru-article"

    monkeypatch.setattr(bot, "_is_admin", lambda _uid: True)
    monkeypatch.setattr(bot, "RU_TELEGRAPH_REWRITE_ENABLED", True)
    monkeypatch.setattr(bot, "TELEGRAPH_ACCESS_TOKEN", "token")
    monkeypatch.setattr(bot, "_run_blocking", fake_run_blocking)
    monkeypatch.setattr(
        bot,
        "_fetch_source_preview_for_url",
        lambda _url: (
            "Anthropic ships Claude update",
            "Anthropic announced a new Claude capability.",
            ["https://example.com/cover.jpg"],
            "https://example.com/news",
        ),
    )
    monkeypatch.setattr(bot, "_fetch_article_text_for_item", lambda *_args, **_kwargs: "Full article body")
    monkeypatch.setattr(bot, "_maybe_build_ru_telegraph_link", fake_build_link)

    update = DummyUpdate(text="/ru_article https://example.com/news")
    context = DummyContext(args=["https://example.com/news"])
    asyncio.run(bot.cmd_ru_article(update, context))

    assert len(update.message.replies) == 2
    assert "Готовлю RU Telegraph-статью" in update.message.replies[0][0]

    final_text, final_kwargs = update.message.replies[1]
    assert "RU Telegraph-статья готова" in final_text
    assert "https://telegra.ph/manual-ru-article" in final_text
    markup = final_kwargs.get("reply_markup")
    assert markup is not None
    button = markup.inline_keyboard[0][0]
    assert button.text == "Открыть статью"
    assert button.url == "https://telegra.ph/manual-ru-article"


def test_cmd_ru_article_requires_url(monkeypatch):
    monkeypatch.setattr(bot, "_is_admin", lambda _uid: True)
    monkeypatch.setattr(bot, "RU_TELEGRAPH_REWRITE_ENABLED", True)
    monkeypatch.setattr(bot, "TELEGRAPH_ACCESS_TOKEN", "token")

    update = DummyUpdate(text="/ru_article")
    context = DummyContext(args=[])
    asyncio.run(bot.cmd_ru_article(update, context))

    assert len(update.message.replies) == 1
    assert "Формат: /ru_article" in update.message.replies[0][0]


def test_cmd_ru_article_disabled_mode(monkeypatch):
    monkeypatch.setattr(bot, "_is_admin", lambda _uid: True)
    monkeypatch.setattr(bot, "RU_TELEGRAPH_REWRITE_ENABLED", False)

    update = DummyUpdate(text="/ru_article https://example.com/news")
    context = DummyContext(args=["https://example.com/news"])
    asyncio.run(bot.cmd_ru_article(update, context))

    assert len(update.message.replies) == 1
    assert "RU Telegraph режим выключен" in update.message.replies[0][0]


def test_cmd_ru_article_creation_failure(monkeypatch):
    async def fake_run_blocking(func, /, *args, **kwargs):
        return func(*args, **kwargs)

    async def fake_build_link(**kwargs):
        return ""

    monkeypatch.setattr(bot, "_is_admin", lambda _uid: True)
    monkeypatch.setattr(bot, "RU_TELEGRAPH_REWRITE_ENABLED", True)
    monkeypatch.setattr(bot, "TELEGRAPH_ACCESS_TOKEN", "token")
    monkeypatch.setattr(bot, "_run_blocking", fake_run_blocking)
    monkeypatch.setattr(
        bot,
        "_fetch_source_preview_for_url",
        lambda _url: ("Title", "Desc", [], "https://example.com/news"),
    )
    monkeypatch.setattr(bot, "_fetch_article_text_for_item", lambda *_args, **_kwargs: "body")
    monkeypatch.setattr(bot, "_maybe_build_ru_telegraph_link", fake_build_link)

    update = DummyUpdate(text="/ru_article https://example.com/news")
    context = DummyContext(args=["https://example.com/news"])
    asyncio.run(bot.cmd_ru_article(update, context))

    assert len(update.message.replies) == 2
    assert "Не удалось создать Telegraph-статью" in update.message.replies[1][0]
