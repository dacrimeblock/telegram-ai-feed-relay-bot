import asyncio
from types import SimpleNamespace

from handlers import inline_share as inline_share_handler
import commands.moderation as moderation_cmd


class _DummyInlineQuery:
    def __init__(self, query: str):
        self.query = query
        self.answers = []

    async def answer(self, results, **kwargs):
        self.answers.append((results, kwargs))


class _DummyChosenResult:
    def __init__(self, query: str, result_id: str = "rid123", user_id: int = 42, username: str = "alice"):
        self.query = query
        self.result_id = result_id
        self.from_user = SimpleNamespace(id=user_id, username=username)


class _DummyUpdate:
    def __init__(self, *, inline_query=None, chosen_inline_result=None):
        self.inline_query = inline_query
        self.chosen_inline_result = chosen_inline_result


class _DummyContext:
    def __init__(self, args=None):
        self.args = list(args or [])
        self.bot = None


class _DummyMessage:
    def __init__(self):
        self.replies = []

    async def reply_text(self, text, **kwargs):
        self.replies.append((text, kwargs))
        return SimpleNamespace(message_id=len(self.replies))


class _DummyCmdUpdate:
    def __init__(self, user_id: int = 1):
        self.message = _DummyMessage()
        self.effective_user = SimpleNamespace(id=user_id)


def test_inline_share_query_returns_exact_message_text():
    inline_query = _DummyInlineQuery("share ru feedrelayru 701")
    update = _DummyUpdate(inline_query=inline_query)

    asyncio.run(inline_share_handler._on_inline_share_query(update, _DummyContext()))

    assert len(inline_query.answers) == 1
    results, kwargs = inline_query.answers[0]
    assert kwargs["is_personal"] is True
    assert kwargs["cache_time"] == 0
    assert len(results) == 1
    result = results[0]
    assert result.title == "Поделиться постом"
    assert result.input_message_content.message_text == "🦞 Читать обновление:\nhttps://t.me/feedrelayru/701"
    assert result.input_message_content.link_preview_options.url == "https://t.me/feedrelayru/701"


def test_inline_share_chosen_records_share_event(monkeypatch):
    recorded = {}

    async def _fake_run_blocking(func, /, *args, **kwargs):
        recorded["func"] = func
        recorded["kwargs"] = kwargs
        return None

    monkeypatch.setattr(inline_share_handler, "_run_blocking", _fake_run_blocking)
    update = _DummyUpdate(
        chosen_inline_result=_DummyChosenResult("share en feedrelay 768", result_id="abc123", user_id=77, username="bob")
    )

    asyncio.run(inline_share_handler._on_inline_share_chosen(update, _DummyContext()))

    assert recorded["func"] is inline_share_handler.record_inline_share_event
    assert recorded["kwargs"]["query"] == "share en feedrelay 768"
    assert recorded["kwargs"]["post_url"] == "https://t.me/feedrelay/768"
    assert recorded["kwargs"]["share_lang"] == "en"
    assert recorded["kwargs"]["channel_username"] == "feedrelay"
    assert recorded["kwargs"]["message_id"] == 768
    assert recorded["kwargs"]["from_user_id"] == 77
    assert recorded["kwargs"]["from_username"] == "bob"


def test_cmd_share_stats_reports_count_and_top_posts(monkeypatch):
    update = _DummyCmdUpdate()
    context = _DummyContext(args=["7"])

    monkeypatch.setattr(moderation_cmd, "_is_admin", lambda _uid: True)

    async def _fake_run_blocking(func, /, *args, **kwargs):
        if func is moderation_cmd.get_inline_share_events_since:
            return [
                {
                    "share_lang": "en",
                    "from_user_id": 1,
                    "post_url": "https://t.me/feedrelay/768",
                },
                {
                    "share_lang": "ru",
                    "from_user_id": 2,
                    "post_url": "https://t.me/feedrelayru/701",
                },
                {
                    "share_lang": "en",
                    "from_user_id": 1,
                    "post_url": "https://t.me/feedrelay/768",
                },
            ]
        return None

    monkeypatch.setattr(moderation_cmd, "_run_blocking", _fake_run_blocking)

    asyncio.run(moderation_cmd.cmd_share_stats(update, context))

    assert len(update.message.replies) == 1
    text, kwargs = update.message.replies[0]
    assert "Share stats (7d)" in text
    assert "Successful shares: <b>3</b>" in text
    assert "Unique users: <b>2</b>" in text
    assert "EN/RU: <b>2/1</b>" in text
    assert "feedrelay/768" in text
    assert kwargs["parse_mode"] == "HTML"
