import asyncio
from types import SimpleNamespace

import bot


class DummyMessage:
    def __init__(self, text: str):
        self.text = text
        self.replies = []

    async def reply_text(self, text: str, **kwargs):
        self.replies.append({"text": text, "kwargs": kwargs})


class DummyUpdate:
    def __init__(self, text: str, *, user_id: int = 777, chat_type: str = "private"):
        self.message = DummyMessage(text)
        self.effective_user = SimpleNamespace(id=user_id)
        self.effective_chat = SimpleNamespace(type=chat_type)


class DummyContext:
    def __init__(self, args=None):
        self.args = args or []
        self.bot = object()


def test_queue_manual_url_candidate_sends_to_pending_and_mod(monkeypatch):
    calls = {"stored": [], "sent": []}

    async def fake_run_blocking(func, /, *args, **kwargs):
        return func(*args, **kwargs)

    monkeypatch.setattr(bot, "_run_blocking", fake_run_blocking)
    monkeypatch.setattr(
        bot,
        "_fetch_source_preview_for_url",
        lambda _u: (
            "Manual title",
            "Manual description",
            ["https://cdn.example.com/a.jpg"],
            "https://example.com/news/1",
        ),
    )

    def fake_mark_seen_and_store(dedupe_key, callback_key, payload):
        calls["stored"].append((dedupe_key, callback_key, payload))

    async def fake_send_mod_message(_context, _chat_id, item):
        calls["sent"].append(item)

    monkeypatch.setattr(bot, "mark_seen_and_store", fake_mark_seen_and_store)
    monkeypatch.setattr(bot, "_send_mod_message", fake_send_mod_message)
    monkeypatch.setattr(bot, "MOD_CHAT_ID", "47284045")

    result = asyncio.run(
        bot._queue_manual_url_candidate(
            context=DummyContext(),
            source_url="https://example.com/news/1",
        )
    )

    assert result["callback_key"].startswith("murl_")
    assert result["resolved_url"] == "https://example.com/news/1"
    assert len(calls["stored"]) == 1
    assert len(calls["sent"]) == 1
    sent_item = calls["sent"][0]
    assert sent_item.link == "https://example.com/news/1"
    assert sent_item.title == "Manual title"


def test_queue_manual_url_candidate_enriches_x_video_thumbnail(monkeypatch):
    calls = {"stored": [], "sent": []}
    status_url = "https://x.com/gdb/status/2031535461483614628"
    thumb_url = "https://pbs.twimg.com/ext_tw_video_thumb/2031535300000000000/pu/img/thumb.jpg?name=large"

    async def fake_run_blocking(func, /, *args, **kwargs):
        return func(*args, **kwargs)

    monkeypatch.setattr(bot, "_run_blocking", fake_run_blocking)
    monkeypatch.setattr(
        bot,
        "_fetch_source_preview_for_url",
        lambda _u: (
            "Quoted X post",
            "Quoted X description",
            [],
            status_url,
        ),
    )
    monkeypatch.setattr(bot, "fetch_all_images_from_page", lambda *_args, **_kwargs: [thumb_url])

    def fake_mark_seen_and_store(dedupe_key, callback_key, payload):
        calls["stored"].append((dedupe_key, callback_key, payload))

    async def fake_send_mod_message(_context, _chat_id, item):
        calls["sent"].append(item)

    monkeypatch.setattr(bot, "mark_seen_and_store", fake_mark_seen_and_store)
    monkeypatch.setattr(bot, "_send_mod_message", fake_send_mod_message)
    monkeypatch.setattr(bot, "MOD_CHAT_ID", "47284045")

    result = asyncio.run(
        bot._queue_manual_url_candidate(
            context=DummyContext(),
            source_url=status_url,
        )
    )

    assert result["resolved_url"] == status_url
    assert len(calls["stored"]) == 1
    stored_payload = calls["stored"][0][2]
    assert stored_payload["media_url"] == thumb_url
    assert stored_payload["video_url"] == status_url
    sent_item = calls["sent"][0]
    assert sent_item.media_url == thumb_url
    assert sent_item.video_url == status_url


def test_cmd_mod_url_accepts_link_and_replies_success(monkeypatch):
    monkeypatch.setattr(bot, "_is_admin", lambda _uid: True)
    monkeypatch.setattr(bot, "MOD_CHAT_ID", "47284045")

    async def fake_queue(_context, _source_url):
        return {
            "callback_key": "murl_test123",
            "resolved_url": "https://example.com/news/1",
        }

    monkeypatch.setattr(bot, "_queue_manual_url_candidate", fake_queue)

    update = DummyUpdate("/mod_url https://example.com/news/1")
    context = DummyContext(args=["https://example.com/news/1"])

    asyncio.run(bot.cmd_mod_url(update, context))

    assert len(update.message.replies) == 2
    assert "Отправляю ссылку в модерацию" in update.message.replies[0]["text"]
    assert "Ссылка отправлена в модерацию" in update.message.replies[1]["text"]
    assert "murl_test123" in update.message.replies[1]["text"]


def test_private_manual_url_handler_auto_routes_plain_url(monkeypatch):
    monkeypatch.setattr(bot, "_is_admin", lambda _uid: True)
    monkeypatch.setattr(bot, "MOD_CHAT_ID", "47284045")
    calls = []

    async def fake_queue(_context, source_url):
        calls.append(source_url)
        return {"callback_key": "murl_auto"}

    monkeypatch.setattr(bot, "_queue_manual_url_candidate", fake_queue)

    update = DummyUpdate("https://example.com/news/2")
    context = DummyContext()

    asyncio.run(bot._handle_private_manual_url(update, context))

    assert calls == ["https://example.com/news/2"]
    assert len(update.message.replies) == 2
    assert "Отправляю ссылку в модерацию" in update.message.replies[0]["text"]
    assert "В модерации" in update.message.replies[1]["text"]


def test_private_manual_url_handler_ignores_non_private(monkeypatch):
    monkeypatch.setattr(bot, "_is_admin", lambda _uid: True)
    monkeypatch.setattr(bot, "MOD_CHAT_ID", "47284045")
    called = {"queue": 0}

    async def fake_queue(_context, _source_url):
        called["queue"] += 1
        return {"callback_key": "murl_auto"}

    monkeypatch.setattr(bot, "_queue_manual_url_candidate", fake_queue)

    update = DummyUpdate("https://example.com/news/2", chat_type="group")
    context = DummyContext()

    asyncio.run(bot._handle_private_manual_url(update, context))

    assert called["queue"] == 0
    assert update.message.replies == []
