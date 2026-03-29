import asyncio
from types import SimpleNamespace

import bot


class DummyQuery:
    def __init__(self, data="APPROVE::cb_1", user_id=777):
        self.data = data
        self.from_user = SimpleNamespace(id=user_id)
        self.answers = []
        self.edits = 0
        self.last_reply_markup = None

    async def answer(self, *args, **kwargs):
        self.answers.append((args, kwargs))

    async def edit_message_reply_markup(self, reply_markup=None):
        self.edits += 1
        self.last_reply_markup = reply_markup


class DummyUpdate:
    def __init__(self, query):
        self.callback_query = query


class RecordingBot:
    def __init__(self):
        self.photos = []
        self.videos = []
        self.messages = []
        self.edits = []
        self.edited_texts = []
        self.edited_captions = []
        self._mid = 100

    async def send_photo(self, **kwargs):
        self.photos.append(kwargs)
        self._mid += 1
        return SimpleNamespace(photo=[SimpleNamespace(file_id="photo_file_id")], message_id=self._mid)

    async def send_video(self, **kwargs):
        self.videos.append(kwargs)
        self._mid += 1
        return SimpleNamespace(video=SimpleNamespace(file_id="video_file_id"), message_id=self._mid)

    async def send_message(self, **kwargs):
        self.messages.append(kwargs)
        self._mid += 1
        return SimpleNamespace(message_id=self._mid)

    async def edit_message_reply_markup(self, **kwargs):
        self.edits.append(kwargs)

    async def edit_message_text(self, **kwargs):
        self.edited_texts.append(kwargs)
        return SimpleNamespace()

    async def edit_message_caption(self, **kwargs):
        self.edited_captions.append(kwargs)
        return SimpleNamespace()


class FileIdRequiredForSecondPhotoBot(RecordingBot):
    def __init__(self, source_url, reusable_file_id="photo_file_id_ru"):
        super().__init__()
        self.source_url = source_url
        self.reusable_file_id = reusable_file_id

    async def send_photo(self, **kwargs):
        self.photos.append(kwargs)
        photo = kwargs.get("photo")
        if len(self.photos) == 1:
            if photo != self.source_url:
                raise RuntimeError("first send must use source media_url")
            self._mid += 1
            return SimpleNamespace(photo=[SimpleNamespace(file_id=self.reusable_file_id)], message_id=self._mid)
        if photo != self.reusable_file_id:
            raise RuntimeError("second send must reuse file_id from EN message")
        self._mid += 1
        return SimpleNamespace(photo=[SimpleNamespace(file_id=self.reusable_file_id)], message_id=self._mid)


class FailingBot:
    async def send_photo(self, **kwargs):
        raise RuntimeError("send_photo failed")

    async def send_video(self, **kwargs):
        raise RuntimeError("send_video failed")

    async def send_message(self, **kwargs):
        raise RuntimeError("send_message failed")


class FirstVideoFailsBot(RecordingBot):
    async def send_video(self, **kwargs):
        self.videos.append(kwargs)
        if kwargs.get("video") == "https://bad.example/video.mp4":
            raise RuntimeError("first candidate failed")
        return SimpleNamespace(video=SimpleNamespace(file_id="video_file_id_ok"))


class LocalFileFailsThenUrlBot(RecordingBot):
    async def send_video(self, **kwargs):
        self.videos.append(kwargs)
        video = kwargs.get("video")
        if hasattr(video, "read"):
            raise RuntimeError("local file send failed")
        return SimpleNamespace(video=SimpleNamespace(file_id="video_file_id_ok"))


class DummyContext:
    def __init__(self, bot_obj):
        self.bot = bot_obj


def _mock_common(monkeypatch, payload):
    restored = []

    monkeypatch.setattr(bot, "_is_admin", lambda _uid: True)
    monkeypatch.setattr(bot, "RU_TELEGRAPH_REWRITE_ENABLED", False)
    monkeypatch.setattr(bot, "pop_pending", lambda cb: payload if cb == "cb_1" else None)
    monkeypatch.setattr(bot, "restore_pending", lambda cb, p: restored.append((cb, p)))

    async def fake_run_blocking(func, /, *args, **kwargs):
        if func is bot.fetch_article_text:
            return "article text"
        if func is bot._fetch_article_text_for_item:
            return "article text"
        if func is bot.generate_oneliner:
            return "EN teaser"
        if func is bot.generate_oneliner_ru:
            return "RU тизер"
        return func(*args, **kwargs)

    monkeypatch.setattr(bot, "_run_blocking", fake_run_blocking)
    return restored


def test_callback_handler_reject_sends_audit_message(monkeypatch):
    payload = {
        "title": "Title",
        "link": "https://example.com/post",
        "description": "Desc",
        "pub_date": "2026-02-23T20:00:00+00:00",
        "feed_url": "https://releasebot.io/feed/test.rss",
    }
    monkeypatch.setattr(bot, "_is_admin", lambda _uid: True)
    monkeypatch.setattr(bot, "REJECTED_POSTS_CHAT_ID", "-1003403617590")
    monkeypatch.setattr(bot, "pop_pending", lambda cb: payload if cb == "cb_1" else None)

    async def fake_run_blocking(func, /, *args, **kwargs):
        return func(*args, **kwargs)

    monkeypatch.setattr(bot, "_run_blocking", fake_run_blocking)

    query = DummyQuery(data="REJECT::cb_1")
    update = DummyUpdate(query)
    bot_obj = RecordingBot()
    context = DummyContext(bot_obj)

    asyncio.run(bot.callback_handler(update, context))

    assert query.edits == 1
    assert any((args and args[0] == "Отклонено") for args, _kwargs in query.answers)
    assert len(bot_obj.messages) == 1
    assert str(bot_obj.messages[0].get("chat_id")) == "-1003403617590"
    assert "Кандидат отклонён" in (bot_obj.messages[0].get("text") or "")
    assert "cb_1" in (bot_obj.messages[0].get("text") or "")


def test_send_to_moderation_with_reason_also_sends_audit_to_rejected_chat(monkeypatch):
    item = bot.RssItem(
        title="Title",
        link="https://example.com/post",
        pub_date="2026-02-24T20:00:00+00:00",
        description="Desc",
        dedupe_key="d_quality_block",
        callback_key="cb_quality_block",
        feed_url="https://rss.app/feeds/sites.xml",
    )
    monkeypatch.setattr(bot, "MOD_CHAT_ID", "1001")
    monkeypatch.setattr(bot, "REJECTED_POSTS_CHAT_ID", "-1003403617590")

    async def fake_send_mod_message(context, chat_id, _item):
        context.bot.messages.append({"chat_id": str(chat_id), "text": "mod_candidate"})

    monkeypatch.setattr(bot, "_send_mod_message", fake_send_mod_message)

    async def fake_run_blocking(func, /, *args, **kwargs):
        if func is bot.mark_seen_and_store:
            return None
        return func(*args, **kwargs)

    monkeypatch.setattr(bot, "_run_blocking", fake_run_blocking)
    context = DummyContext(RecordingBot())

    asyncio.run(
        bot._send_to_moderation_with_reason(
            context=context,
            item=item,
            reason_code="AI_RELEVANCE_BLOCKED",
            reason_text="llm:ai_relevance conf=0.94 telecom_operations",
            source="auto",
            model_id="other",
        )
    )

    messages = context.bot.messages
    assert len(messages) == 3
    assert str(messages[0].get("chat_id")) == "1001"
    assert str(messages[1].get("chat_id")) == "1001"
    assert "Quality Gate" in (messages[1].get("text") or "")
    assert str(messages[2].get("chat_id")) == "-1003403617590"
    assert "Кандидат отклонён" in (messages[2].get("text") or "")
    assert "AI_RELEVANCE_BLOCKED" in (messages[2].get("text") or "")


def test_callback_handler_manual_mode_sends_media_for_ru(monkeypatch):
    payload = {
        "title": "Title",
        "link": "https://example.com/post",
        "description": "Desc",
        "media_url": "https://example.com/image.jpg",
        "video_url": None,
        "auto_publish": False,
        "dedupe_key": "d_manual_media",
    }
    restored = _mock_common(monkeypatch, payload)

    query = DummyQuery()
    update = DummyUpdate(query)
    bot_obj = RecordingBot()
    context = DummyContext(bot_obj)

    asyncio.run(bot.callback_handler(update, context))

    assert restored == []
    assert len(bot_obj.photos) == 2
    assert "@feedrelay" in (bot_obj.photos[0].get("caption") or "")
    assert "@aireleases • @feedrelayru" in (bot_obj.photos[1].get("caption") or "")
    assert query.edits == 1
    assert any((args and args[0] == "Approved ✅") for args, _kwargs in query.answers)


def test_callback_handler_manual_mode_sends_telegraph_button_in_bot_chat(monkeypatch):
    payload = {
        "title": "Title",
        "link": "https://example.com/post",
        "description": "Desc",
        "media_url": None,
        "video_url": None,
        "auto_publish": False,
        "dedupe_key": "d_manual_tgh_button",
    }
    restored = _mock_common(monkeypatch, payload)
    monkeypatch.setattr(bot, "RU_TELEGRAPH_REWRITE_ENABLED", True)
    monkeypatch.setattr(bot, "TELEGRAPH_ACCESS_TOKEN", "token")
    monkeypatch.setattr(bot, "_ru_telegraph_callback_key", lambda _seed: "tgh_manual_btn")

    query = DummyQuery()
    update = DummyUpdate(query)
    bot_obj = RecordingBot()
    context = DummyContext(bot_obj)

    asyncio.run(bot.callback_handler(update, context))

    assert restored and restored[0][0] == "tgh_manual_btn"
    assert int(restored[0][1].get("ru_post_chat_id") or 0) == 777
    assert int(restored[0][1].get("ru_post_message_id") or 0) > 0
    assert (restored[0][1].get("ru_post_edit_kind") or "").strip() in {"text", "caption"}
    assert (restored[0][1].get("ru_post_text") or "").strip().startswith("🦞 ")
    assert len(bot_obj.messages) >= 3
    markup = bot_obj.messages[-1].get("reply_markup")
    assert markup is not None
    button = markup.inline_keyboard[0][0]
    assert button.text == "Перевести статью"
    assert button.callback_data == "TGHRU::tgh_manual_btn"
    assert query.edits == 1


def test_callback_handler_manual_mode_reuses_file_id_for_ru(monkeypatch):
    media_url = "https://example.com/image.jpg"
    payload = {
        "title": "Title",
        "link": "https://example.com/post",
        "description": "Desc",
        "media_url": media_url,
        "video_url": None,
        "auto_publish": False,
        "dedupe_key": "d_manual_media_file_id",
    }
    restored = _mock_common(monkeypatch, payload)

    query = DummyQuery()
    update = DummyUpdate(query)
    bot_obj = FileIdRequiredForSecondPhotoBot(source_url=media_url, reusable_file_id="photo_file_from_en")
    context = DummyContext(bot_obj)

    asyncio.run(bot.callback_handler(update, context))

    assert restored == []
    assert len(bot_obj.photos) == 2
    assert bot_obj.photos[0].get("photo") == media_url
    assert bot_obj.photos[1].get("photo") == "photo_file_from_en"
    assert query.edits == 1
    assert any((args and args[0] == "Approved ✅") for args, _kwargs in query.answers)


def test_callback_handler_manual_mode_falls_back_to_photo_when_video_send_fails(monkeypatch):
    payload = {
        "title": "Title",
        "link": "https://x.com/gdb/status/2031535461483614628",
        "description": "Desc",
        "media_url": "https://example.com/fallback.jpg",
        "video_url": "https://x.com/gdb/status/2031535461483614628",
        "auto_publish": False,
        "dedupe_key": "d_manual_video_fallback",
    }
    restored = _mock_common(monkeypatch, payload)

    async def _video_fail(*args, **kwargs):
        raise RuntimeError("video unavailable")

    monkeypatch.setattr(bot, "_send_video_with_fallbacks", _video_fail)

    query = DummyQuery()
    update = DummyUpdate(query)
    bot_obj = RecordingBot()
    context = DummyContext(bot_obj)

    asyncio.run(bot.callback_handler(update, context))

    assert restored == []
    assert len(bot_obj.videos) == 0
    assert len(bot_obj.photos) == 2
    assert bot_obj.photos[0].get("photo") == "https://example.com/fallback.jpg"
    assert bot_obj.photos[1].get("photo") == "photo_file_id"
    assert query.edits == 1
    assert any((args and args[0] == "Approved ✅") for args, _kwargs in query.answers)


def test_callback_handler_meme_approve_skips_llm_and_sends_handle_only_captions(monkeypatch):
    payload = {
        "title": "Dank meme",
        "link": "https://www.reddit.com/r/AIDankmemes/comments/abc/dank_meme/",
        "description": "Desc",
        "media_url": "https://example.com/meme.jpg",
        "video_url": None,
        "auto_publish": False,
        "feed_url": "reddit_memes:AIDankmemes:hot:day",
        "dedupe_key": "d_meme_manual",
    }
    restored = []

    monkeypatch.setattr(bot, "_is_admin", lambda _uid: True)
    monkeypatch.setattr(bot, "pop_pending", lambda cb: payload if cb == "cb_1" else None)
    monkeypatch.setattr(bot, "restore_pending", lambda cb, p: restored.append((cb, p)))
    monkeypatch.setattr(bot, "_build_ready_texts", lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("LLM path must not run")))
    monkeypatch.setattr(bot, "_fetch_article_text_for_item", lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("fetch path must not run")))

    async def fake_run_blocking(func, /, *args, **kwargs):
        return func(*args, **kwargs)

    monkeypatch.setattr(bot, "_run_blocking", fake_run_blocking)

    query = DummyQuery()
    update = DummyUpdate(query)
    bot_obj = RecordingBot()
    context = DummyContext(bot_obj)

    asyncio.run(bot.callback_handler(update, context))

    assert restored == []
    assert len(bot_obj.photos) == 2
    assert bot_obj.photos[0].get("caption") == "@aireleases • @feedrelay"
    assert bot_obj.photos[1].get("caption") == "@aireleases • @feedrelayru"
    assert bot_obj.messages == []
    assert query.edits == 1
    assert any((args and args[0] == "Approved ✅") for args, _kwargs in query.answers)


def test_callback_handler_restores_pending_on_manual_send_failure(monkeypatch):
    payload = {
        "title": "Title",
        "link": "https://example.com/post",
        "description": "Desc",
        "media_url": None,
        "video_url": None,
        "auto_publish": False,
        "dedupe_key": "d_manual_fail",
    }
    restored = _mock_common(monkeypatch, payload)

    query = DummyQuery()
    update = DummyUpdate(query)
    context = DummyContext(FailingBot())

    asyncio.run(bot.callback_handler(update, context))

    assert restored == [("cb_1", payload)]
    assert query.edits == 0
    assert any((args and args[0] == "Ошибка отправки.") for args, _kwargs in query.answers)


def test_callback_handler_restores_pending_on_auto_publish_failure(monkeypatch):
    payload = {
        "title": "Title",
        "link": "https://example.com/post",
        "description": "Desc",
        "media_url": None,
        "video_url": None,
        "auto_publish": True,
        "dedupe_key": "d_auto_fail",
    }
    restored = _mock_common(monkeypatch, payload)

    monkeypatch.setattr(bot, "READY_CHAT_ID", "100")
    monkeypatch.setattr(bot, "READY_CHAT_ID_RU", "")

    query = DummyQuery()
    update = DummyUpdate(query)
    context = DummyContext(FailingBot())

    asyncio.run(bot.callback_handler(update, context))

    assert restored == [("cb_1", payload)]
    assert query.edits == 0
    assert any((args and args[0] == "Ошибка отправки.") for args, _kwargs in query.answers)


def test_callback_handler_auto_publish_atomic_block_on_ru_failure(monkeypatch):
    payload = {
        "title": "Title",
        "link": "https://example.com/post",
        "description": "Desc",
        "media_url": None,
        "video_url": None,
        "auto_publish": True,
        "dedupe_key": "d_auto_ru_block",
    }
    restored = _mock_common(monkeypatch, payload)
    monkeypatch.setattr(bot, "READY_CHAT_ID", "100")
    monkeypatch.setattr(bot, "READY_CHAT_ID_RU", "200")
    monkeypatch.setattr(bot, "is_promo", lambda _item: (False, []))
    monkeypatch.setattr(bot, "is_model_duplicate", lambda _item, _model: (False, "", {"link_key": "lk", "title_fp": "tf"}))
    monkeypatch.setattr(
        bot,
        "publish_pair_strict",
        lambda **_kwargs: asyncio.sleep(0, result=SimpleNamespace(status="blocked", reason_code="RU_TRANSLATION_FAILED", reason_text="quota")),
    )
    alerted = {"called": False}

    async def fake_alert(_context):
        alerted["called"] = True

    monkeypatch.setattr(bot, "_maybe_send_translation_alert", fake_alert)

    query = DummyQuery()
    update = DummyUpdate(query)
    context = DummyContext(RecordingBot())

    asyncio.run(bot.callback_handler(update, context))

    assert restored == []
    assert alerted["called"] is True
    assert any((args and "заблокирована" in str(args[0]).lower()) for args, _kwargs in query.answers)


def test_callback_handler_auto_publish_calls_x_fallback_after_publish(monkeypatch):
    payload = {
        "title": "Title",
        "link": "https://example.com/post",
        "description": "Desc",
        "media_url": None,
        "video_url": None,
        "auto_publish": True,
        "dedupe_key": "d_auto_x_fallback",
    }
    restored = _mock_common(monkeypatch, payload)
    monkeypatch.setattr(bot, "READY_CHAT_ID", "100")
    monkeypatch.setattr(bot, "READY_CHAT_ID_RU", "200")
    monkeypatch.setattr(bot, "LLM_GATE_DUPLICATE_ENABLED", False)
    monkeypatch.setattr(bot, "is_promo", lambda _item: (False, []))
    monkeypatch.setattr(
        bot,
        "is_model_duplicate",
        lambda _item, _model: (False, "", {"link_key": "lk", "title_fp": "tf"}),
    )
    monkeypatch.setattr(bot, "is_already_published", lambda _dedupe: False)
    monkeypatch.setattr(bot, "mark_model_seen", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(bot, "record_quality_audit", lambda *_args, **_kwargs: None)

    async def fake_llm_gate_decision(item, semantic_history):
        return False, "", "", None, semantic_history

    async def fake_save_release_merge_anchor(*_args, **_kwargs):
        return None

    x_calls = []

    async def fake_x_fallback(item, result, source="auto"):
        x_calls.append(
            {
                "source": source,
                "link": getattr(item, "link", ""),
                "message_id": int(
                    (
                        (result.publish_refs or {})
                        .get("en", {})
                        .get("message_id", 0)
                    )
                    or 0
                ),
            }
        )

    async def fake_publish_pair_strict(**_kwargs):
        return SimpleNamespace(
            status="published",
            one_liner="EN teaser",
            one_liner_ru="RU тизер",
            publish_refs={
                "en": {"chat_id": -100111, "message_id": 321, "edit_kind": "text"},
                "ru": {"chat_id": -100222, "message_id": 654, "edit_kind": "text"},
            },
        )

    monkeypatch.setattr(bot, "_llm_gate_decision", fake_llm_gate_decision)
    monkeypatch.setattr(bot, "_save_release_merge_anchor", fake_save_release_merge_anchor)
    monkeypatch.setattr(bot, "_maybe_autopost_to_x_from_publish_result", fake_x_fallback)
    monkeypatch.setattr(bot, "publish_pair_strict", fake_publish_pair_strict)

    query = DummyQuery()
    update = DummyUpdate(query)
    context = DummyContext(RecordingBot())

    asyncio.run(bot.callback_handler(update, context))

    assert restored == []
    assert len(x_calls) == 1
    assert x_calls[0]["source"] == "approve_auto"
    assert x_calls[0]["message_id"] == 321
    assert x_calls[0]["link"] == "https://example.com/post"
    assert any((args and args[0] == "Approved ✅") for args, _kwargs in query.answers)


def test_callback_handler_auto_publish_github_uses_github_target_chats(monkeypatch):
    payload = {
        "title": "GH Title",
        "link": "https://github.com/anthropics/claude-code/releases/tag/v2.1.51",
        "description": "Desc",
        "media_url": None,
        "video_url": None,
        "auto_publish": True,
        "dedupe_key": "d_auto_github_route",
        "feed_url": "github:anthropics/claude-code",
    }
    restored = _mock_common(monkeypatch, payload)
    monkeypatch.setattr(bot, "READY_CHAT_ID", "-100111")
    monkeypatch.setattr(bot, "READY_CHAT_ID_RU", "-100222")
    monkeypatch.setattr(bot, "GITHUB_READY_CHAT_ID", "-100999")
    monkeypatch.setattr(bot, "GITHUB_READY_CHAT_ID_RU", "-100998")
    monkeypatch.setattr(bot, "LLM_GATE_DUPLICATE_ENABLED", False)
    monkeypatch.setattr(bot, "is_promo", lambda _item: (False, []))
    monkeypatch.setattr(
        bot,
        "is_model_duplicate",
        lambda _item, _model: (False, "", {"link_key": "lk", "title_fp": "tf"}),
    )
    monkeypatch.setattr(bot, "is_already_published", lambda _dedupe: False)

    used = {}

    async def fake_publish_pair_strict(**kwargs):
        used["ready_chat_id"] = kwargs.get("ready_chat_id")
        used["ready_chat_id_ru"] = kwargs.get("ready_chat_id_ru")
        return SimpleNamespace(status="blocked", reason_code="PROMO_BLOCKED", reason_text="blocked")

    monkeypatch.setattr(bot, "publish_pair_strict", fake_publish_pair_strict)

    query = DummyQuery()
    update = DummyUpdate(query)
    context = DummyContext(RecordingBot())

    asyncio.run(bot.callback_handler(update, context))

    assert restored == []
    assert used["ready_chat_id"] == "-100999"
    assert used["ready_chat_id_ru"] == "-100998"


def test_callback_handler_auto_publish_github_ru_disabled_when_target_empty(monkeypatch):
    payload = {
        "title": "GH Title",
        "link": "https://github.com/anthropics/claude-code/releases/tag/v2.1.51",
        "description": "Desc",
        "media_url": None,
        "video_url": None,
        "auto_publish": True,
        "dedupe_key": "d_auto_github_ru_off",
        "feed_url": "github:anthropics/claude-code",
    }
    restored = _mock_common(monkeypatch, payload)
    monkeypatch.setattr(bot, "READY_CHAT_ID", "-100111")
    monkeypatch.setattr(bot, "READY_CHAT_ID_RU", "-100222")
    monkeypatch.setattr(bot, "GITHUB_READY_CHAT_ID", "-100999")
    monkeypatch.setattr(bot, "GITHUB_READY_CHAT_ID_RU", "")
    monkeypatch.setattr(bot, "LLM_GATE_DUPLICATE_ENABLED", False)
    monkeypatch.setattr(bot, "is_promo", lambda _item: (False, []))
    monkeypatch.setattr(
        bot,
        "is_model_duplicate",
        lambda _item, _model: (False, "", {"link_key": "lk", "title_fp": "tf"}),
    )
    monkeypatch.setattr(bot, "is_already_published", lambda _dedupe: False)

    used = {}

    async def fake_publish_pair_strict(**kwargs):
        used["ready_chat_id"] = kwargs.get("ready_chat_id")
        used["ready_chat_id_ru"] = kwargs.get("ready_chat_id_ru")
        used["ru_translation_required"] = kwargs.get("ru_translation_required")
        return SimpleNamespace(status="blocked", reason_code="PROMO_BLOCKED", reason_text="blocked")

    monkeypatch.setattr(bot, "publish_pair_strict", fake_publish_pair_strict)

    query = DummyQuery()
    update = DummyUpdate(query)
    context = DummyContext(RecordingBot())

    asyncio.run(bot.callback_handler(update, context))

    assert restored == []
    assert used["ready_chat_id"] == "-100999"
    assert used["ready_chat_id_ru"] == ""
    assert used["ru_translation_required"] is False


def test_callback_handler_auto_publish_blocks_topic_duplicate_from_target_channel_history(monkeypatch):
    recent_ts = bot.time.time() - 60
    payload = {
        "title": (
            "Rohan Paul introduces KISS Sorcar, an open-source local IDE that operates as a "
            "browser-based VSCode environment and requires only LLM API keys, rejecting heavy "
            "abstractions for a simpler multi-agent orchestration approach."
        ),
        "link": "https://x.com/rohanpaul_ai/status/2029717728081367429",
        "description": "",
        "media_url": None,
        "video_url": None,
        "auto_publish": True,
        "dedupe_key": "d_auto_topic_dup",
    }
    restored = _mock_common(monkeypatch, payload)
    monkeypatch.setattr(bot, "READY_CHAT_ID", "-100111")
    monkeypatch.setattr(bot, "READY_CHAT_ID_RU", "-100222")
    monkeypatch.setattr(bot, "LLM_GATE_DUPLICATE_ENABLED", False)
    monkeypatch.setattr(bot, "is_promo", lambda _item: (False, []))
    monkeypatch.setattr(
        bot,
        "is_model_duplicate",
        lambda _item, _model: (False, "", {"link_key": "lk", "title_fp": "tf"}),
    )
    monkeypatch.setattr(bot, "is_already_published", lambda _dedupe: False)
    monkeypatch.setattr(
        bot,
        "get_published_posts_since",
        lambda _cutoff: [
            {
                "chat_id": -100111,
                "one_liner": (
                    "UC Berkeley Professor launches KISS Sorcar, an open-source local IDE that "
                    "operates as a browser-based VSCode environment and requires only LLM API keys, "
                    "rejecting heavy abstractions in favor of standard Python function composition."
                ),
                "link": "https://x.com/rohanpaul_ai/status/2029712420357427378",
                "published_at": recent_ts,
                "post_url": "https://t.me/feedrelay/600",
            }
        ],
    )
    monkeypatch.setattr(bot, "record_quality_audit", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        bot,
        "publish_pair_strict",
        lambda **_kwargs: (_ for _ in ()).throw(AssertionError("publish should be blocked by topic duplicate")),
    )

    blocked = []

    async def fake_send_to_moderation_with_reason(context, item, reason_code, reason_text, source, model_id):
        blocked.append(
            {
                "reason_code": reason_code,
                "reason_text": reason_text,
                "source": source,
                "model_id": model_id,
                "link": getattr(item, "link", ""),
            }
        )

    monkeypatch.setattr(bot, "_send_to_moderation_with_reason", fake_send_to_moderation_with_reason)

    query = DummyQuery()
    update = DummyUpdate(query)
    context = DummyContext(RecordingBot())

    asyncio.run(bot.callback_handler(update, context))

    assert restored == []
    assert blocked and blocked[0]["reason_code"] == "TOPIC_DUPLICATE_BLOCKED"
    assert blocked[0]["source"] == "approve_auto"
    assert any("topic duplicate" in str(args[0]).lower() for args, _kwargs in query.answers)


def test_callback_handler_auto_publish_blocks_topic_duplicate_in_github_target_history(monkeypatch):
    recent_ts = bot.time.time() - 60
    payload = {
        "title": (
            "OpenAI released Codex CLI version 0.111.1 with GPT-5.4 support, faster tool use, "
            "and improved large-context reliability."
        ),
        "link": "https://example.com/changelog/codex-cli-1111",
        "description": "",
        "media_url": None,
        "video_url": None,
        "auto_publish": True,
        "dedupe_key": "d_auto_topic_dup_github",
        "feed_url": "github:openai/codex",
    }
    restored = _mock_common(monkeypatch, payload)
    monkeypatch.setattr(bot, "READY_CHAT_ID", "-100111")
    monkeypatch.setattr(bot, "READY_CHAT_ID_RU", "-100222")
    monkeypatch.setattr(bot, "GITHUB_READY_CHAT_ID", "-100999")
    monkeypatch.setattr(bot, "GITHUB_READY_CHAT_ID_RU", "")
    monkeypatch.setattr(bot, "LLM_GATE_DUPLICATE_ENABLED", False)
    monkeypatch.setattr(bot, "is_promo", lambda _item: (False, []))
    monkeypatch.setattr(
        bot,
        "is_model_duplicate",
        lambda _item, _model: (False, "", {"link_key": "lk", "title_fp": "tf"}),
    )
    monkeypatch.setattr(bot, "is_already_published", lambda _dedupe: False)
    monkeypatch.setattr(
        bot,
        "get_published_posts_since",
        lambda _cutoff: [
            {
                "chat_id": -100999,
                "one_liner": (
                    "OpenAI released Codex CLI version 0.111.0 with GPT-5.4 support, faster tool "
                    "use, and improved large-context reliability."
                ),
                "link": "https://example.com/changelog/codex-cli-1110",
                "published_at": recent_ts,
                "post_url": "https://t.me/aireleases/610",
            }
        ],
    )
    monkeypatch.setattr(bot, "record_quality_audit", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        bot,
        "publish_pair_strict",
        lambda **_kwargs: (_ for _ in ()).throw(AssertionError("publish should be blocked by github target duplicate")),
    )

    blocked = []

    async def fake_send_to_moderation_with_reason(context, item, reason_code, reason_text, source, model_id):
        blocked.append(
            {
                "reason_code": reason_code,
                "reason_text": reason_text,
                "source": source,
                "model_id": model_id,
                "link": getattr(item, "link", ""),
            }
        )

    monkeypatch.setattr(bot, "_send_to_moderation_with_reason", fake_send_to_moderation_with_reason)

    query = DummyQuery()
    update = DummyUpdate(query)
    context = DummyContext(RecordingBot())

    asyncio.run(bot.callback_handler(update, context))

    assert restored == []
    assert blocked and blocked[0]["reason_code"] == "TOPIC_DUPLICATE_BLOCKED"
    assert blocked[0]["link"] == "https://example.com/changelog/codex-cli-1111"
    assert any("topic duplicate" in str(args[0]).lower() for args, _kwargs in query.answers)


def test_callback_handler_quality_blocked_payload_goes_manual_not_channels(monkeypatch):
    payload = {
        "title": "Blocked title",
        "link": "https://example.com/blocked",
        "description": "Blocked desc",
        "media_url": None,
        "video_url": None,
        "auto_publish": True,
        "quality_reason_code": "PROMO_BLOCKED",
        "dedupe_key": "d_quality_manual",
    }
    restored = _mock_common(monkeypatch, payload)
    monkeypatch.setattr(
        bot,
        "publish_pair_strict",
        lambda **_kwargs: (_ for _ in ()).throw(AssertionError("quality-blocked payload must not use channel publish")),
    )

    query = DummyQuery()
    update = DummyUpdate(query)
    bot_obj = RecordingBot()
    context = DummyContext(bot_obj)

    asyncio.run(bot.callback_handler(update, context))

    assert restored == []
    assert len(bot_obj.messages) == 2
    assert "@feedrelay" in (bot_obj.messages[0].get("text") or "")
    assert "@aireleases • @feedrelayru" in (bot_obj.messages[1].get("text") or "")
    assert query.edits == 1
    assert any((args and args[0] == "Approved ✅") for args, _kwargs in query.answers)


def test_video_url_candidates_for_reddit_short_url():
    cands = bot._video_url_candidates("https://v.redd.it/rwul1w25qpkg1")
    assert cands[0] == "https://v.redd.it/rwul1w25qpkg1"
    assert cands.index("https://v.redd.it/rwul1w25qpkg1/CMAF_720.mp4") < cands.index(
        "https://v.redd.it/rwul1w25qpkg1/DASH_720.mp4?source=fallback"
    )
    assert "https://v.redd.it/rwul1w25qpkg1/DASH_720.mp4?source=fallback" in cands
    assert "https://v.redd.it/rwul1w25qpkg1/DASH_240.mp4?source=fallback" in cands
    assert "https://v.redd.it/rwul1w25qpkg1/CMAF_480.mp4" in cands
    assert "https://v.redd.it/rwul1w25qpkg1/CMAF_220.mp4" in cands


def test_send_video_with_fallbacks_tries_next_candidate(monkeypatch):
    bot_obj = FirstVideoFailsBot()
    context = DummyContext(bot_obj)
    monkeypatch.setattr(bot, "REDDIT_VIDEO_MUX_ENABLED", False)
    monkeypatch.setattr(
        bot,
        "_video_url_candidates",
        lambda _url: ["https://bad.example/video.mp4", "https://good.example/video.mp4"],
    )

    sent = asyncio.run(
        bot._send_video_with_fallbacks(
            context=context,
            chat_id=123,
            video_url="https://v.redd.it/rwul1w25qpkg1",
            caption="caption",
            caption_entities=[],
        )
    )

    assert len(bot_obj.videos) == 2
    assert bot_obj.videos[0]["video"] == "https://bad.example/video.mp4"
    assert bot_obj.videos[1]["video"] == "https://good.example/video.mp4"
    assert sent.video.file_id == "video_file_id_ok"


def test_send_video_with_fallbacks_uses_reddit_mux_first(monkeypatch, tmp_path):
    bot_obj = RecordingBot()
    context = DummyContext(bot_obj)
    local_file = tmp_path / "reddit_mux.mp4"
    local_file.write_bytes(b"fake-mp4")

    monkeypatch.setattr(bot, "REDDIT_VIDEO_MUX_ENABLED", True)
    monkeypatch.setattr(bot, "is_vreddit_video_url", lambda _url: True)
    monkeypatch.setattr(
        bot,
        "prepare_reddit_video_file",
        lambda *_args, **_kwargs: {
            "path": str(local_file),
            "temp_dir": str(tmp_path / "tmpdir"),
            "video_stream_url": "https://v.redd.it/abc/DASH_720.mp4?source=fallback",
            "audio_stream_url": "https://v.redd.it/abc/DASH_AUDIO_128.mp4",
            "muxed": True,
        },
    )
    cleaned = []
    monkeypatch.setattr(bot, "cleanup_prepared_video", lambda prepared: cleaned.append(prepared))

    async def fake_run_blocking(func, /, *args, **kwargs):
        return func(*args, **kwargs)

    monkeypatch.setattr(bot, "_run_blocking", fake_run_blocking)
    monkeypatch.setattr(bot, "_video_url_candidates", lambda _url: ["https://bad.example/video.mp4"])

    sent = asyncio.run(
        bot._send_video_with_fallbacks(
            context=context,
            chat_id=123,
            video_url="https://v.redd.it/rwul1w25qpkg1",
            caption="caption",
            caption_entities=[],
        )
    )

    assert len(bot_obj.videos) == 1
    assert hasattr(bot_obj.videos[0]["video"], "read")
    assert sent.video.file_id == "video_file_id"
    assert cleaned and cleaned[0]["path"] == str(local_file)


def test_send_video_with_fallbacks_reddit_mux_fail_falls_back_to_urls(monkeypatch, tmp_path):
    bot_obj = LocalFileFailsThenUrlBot()
    context = DummyContext(bot_obj)
    local_file = tmp_path / "reddit_mux.mp4"
    local_file.write_bytes(b"fake-mp4")

    monkeypatch.setattr(bot, "REDDIT_VIDEO_MUX_ENABLED", True)
    monkeypatch.setattr(bot, "is_vreddit_video_url", lambda _url: True)
    monkeypatch.setattr(
        bot,
        "prepare_reddit_video_file",
        lambda *_args, **_kwargs: {
            "path": str(local_file),
            "temp_dir": str(tmp_path / "tmpdir"),
            "video_stream_url": "https://v.redd.it/abc/DASH_720.mp4?source=fallback",
            "audio_stream_url": "https://v.redd.it/abc/DASH_AUDIO_128.mp4",
            "muxed": True,
        },
    )
    cleaned = []
    monkeypatch.setattr(bot, "cleanup_prepared_video", lambda prepared: cleaned.append(prepared))
    monkeypatch.setattr(bot, "_video_url_candidates", lambda _url: ["https://good.example/video.mp4"])

    async def fake_run_blocking(func, /, *args, **kwargs):
        return func(*args, **kwargs)

    monkeypatch.setattr(bot, "_run_blocking", fake_run_blocking)

    sent = asyncio.run(
        bot._send_video_with_fallbacks(
            context=context,
            chat_id=123,
            video_url="https://v.redd.it/rwul1w25qpkg1",
        )
    )

    assert len(bot_obj.videos) == 2
    assert hasattr(bot_obj.videos[0]["video"], "read")
    assert bot_obj.videos[1]["video"] == "https://good.example/video.mp4"
    assert sent.video.file_id == "video_file_id_ok"
    assert cleaned and cleaned[0]["path"] == str(local_file)


def test_build_ready_texts_adds_relevant_model_channel(monkeypatch):
    monkeypatch.setattr(bot, "MODEL_ROUTING_ENABLED", True)

    async def fake_run_blocking(func, /, *args, **kwargs):
        if func is bot.generate_oneliner:
            return "RT by @steipete: EN teaser"
        if func is bot.generate_oneliner_ru:
            return "RU тизер"
        return func(*args, **kwargs)

    monkeypatch.setattr(bot, "_run_blocking", fake_run_blocking)

    _, _, ready_text, _, ready_text_ru, _ = asyncio.run(
        bot._build_ready_texts(
            title="T",
            link="https://example.com",
            description="D",
            article_text="A",
            model_channel="@mpgemini",
        )
    )
    assert "@mpgemini" in ready_text
    assert "@mpgemini" in ready_text_ru
    assert "RT by @" not in ready_text


def test_build_ready_texts_ignores_model_channel_when_routing_disabled(monkeypatch):
    monkeypatch.setattr(bot, "MODEL_ROUTING_ENABLED", False)

    async def fake_run_blocking(func, /, *args, **kwargs):
        if func is bot.generate_oneliner:
            return "EN teaser"
        if func is bot.generate_oneliner_ru:
            return "RU тизер"
        return func(*args, **kwargs)

    monkeypatch.setattr(bot, "_run_blocking", fake_run_blocking)

    _, _, ready_text, _, ready_text_ru, _ = asyncio.run(
        bot._build_ready_texts(
            title="T",
            link="https://example.com",
            description="D",
            article_text="A",
            model_channel="@mpgemini",
        )
    )
    assert "@mpgemini" not in ready_text
    assert "@mpgemini" not in ready_text_ru
    assert "@aireleases • @feedrelay" in ready_text
    assert "@aireleases • @feedrelayru" in ready_text_ru


def test_build_ready_texts_adds_context_redirect_links(monkeypatch):
    async def fake_run_blocking(func, /, *args, **kwargs):
        if func is bot.generate_oneliner:
            return "EN teaser"
        if func is bot.generate_oneliner_ru:
            return "RU тизер"
        return func(*args, **kwargs)

    monkeypatch.setattr(bot, "_run_blocking", fake_run_blocking)

    _, _, ready_text, entities, ready_text_ru, entities_ru = asyncio.run(
        bot._build_ready_texts(
            title="T",
            link="https://example.com",
            description="D",
            article_text="A",
            redirect_url_en="https://t.me/feedrelay/123",
            redirect_url_ru="https://t.me/feedrelayru/456",
        )
    )

    assert "| context" in ready_text
    assert "| контекст" in ready_text_ru
    en_urls = [getattr(e, "url", "") for e in entities if getattr(e, "url", "")]
    ru_urls = [getattr(e, "url", "") for e in entities_ru if getattr(e, "url", "")]
    assert "https://t.me/feedrelay/123" in en_urls
    assert "https://t.me/feedrelayru/456" in ru_urls


def test_build_ready_texts_use_logo_emoji_by_keyword(monkeypatch):
    monkeypatch.setattr(bot, "APPROVE_LOGO_EMOJI_ENABLED", True)
    monkeypatch.setattr(
        bot,
        "APPROVE_LOGO_EMOJI_RULES",
        [("555000111222333444", ("claude", "anthropic"))],
    )
    monkeypatch.setattr(bot, "CUSTOM_EMOJI_ID", "5397772549511717747")

    _, _, _ready_text, entities, _ready_text_ru, entities_ru = asyncio.run(
        bot._build_ready_texts(
            title="Claude update",
            link="https://example.com/claude",
            description="Anthropic released",
            article_text="article",
            one_liner_en="Claude ships new features",
            one_liner_ru="Claude получил обновление",
            use_logo_emoji=True,
        )
    )

    assert entities[0].custom_emoji_id == "555000111222333444"
    assert entities_ru[0].custom_emoji_id == "555000111222333444"


def test_build_ready_texts_logo_fallback_to_lobster(monkeypatch):
    monkeypatch.setattr(bot, "APPROVE_LOGO_EMOJI_ENABLED", True)
    monkeypatch.setattr(bot, "APPROVE_LOGO_EMOJI_RULES", [("777111222333444555", ("gemini",))])
    monkeypatch.setattr(bot, "CUSTOM_EMOJI_ID", "5397772549511717747")

    _, _, _ready_text, entities, _ready_text_ru, entities_ru = asyncio.run(
        bot._build_ready_texts(
            title="Neutral title",
            link="https://example.com/neutral",
            description="No mapped keywords",
            article_text="article",
            one_liner_en="General AI update",
            one_liner_ru="Общее обновление AI",
            use_logo_emoji=True,
        )
    )

    assert entities[0].custom_emoji_id == "5397772549511717747"
    assert entities_ru[0].custom_emoji_id == "5397772549511717747"


def test_build_ready_texts_logo_uses_first_mentioned_model(monkeypatch):
    monkeypatch.setattr(bot, "APPROVE_LOGO_EMOJI_ENABLED", True)
    monkeypatch.setattr(
        bot,
        "APPROVE_LOGO_EMOJI_RULES",
        [
            ("1111111111111111111", ("claude", "anthropic")),
            ("2222222222222222222", ("chatgpt", "openai")),
        ],
    )
    monkeypatch.setattr(bot, "CUSTOM_EMOJI_ID", "5397772549511717747")

    _, _, _ready_text, entities, _ready_text_ru, entities_ru = asyncio.run(
        bot._build_ready_texts(
            title="OpenAI and Anthropic announcement",
            link="https://example.com/compare",
            description="Claude vs ChatGPT update",
            article_text="article",
            one_liner_en="Anthropic and OpenAI released updates",
            one_liner_ru="Anthropic и OpenAI выпустили обновления",
            use_logo_emoji=True,
        )
    )

    assert entities[0].custom_emoji_id == "2222222222222222222"
    assert entities_ru[0].custom_emoji_id == "2222222222222222222"


def test_build_ready_texts_logo_uses_link_when_it_contains_first_match(monkeypatch):
    monkeypatch.setattr(bot, "APPROVE_LOGO_EMOJI_ENABLED", True)
    monkeypatch.setattr(
        bot,
        "APPROVE_LOGO_EMOJI_RULES",
        [
            ("1111111111111111111", ("runway",)),
            ("2222222222222222222", ("kling",)),
            ("3333333333333333333", ("gpt-image", "openai")),
        ],
    )
    monkeypatch.setattr(bot, "CUSTOM_EMOJI_ID", "5397772549511717747")

    _, _, _ready_text, entities, _ready_text_ru, entities_ru = asyncio.run(
        bot._build_ready_texts(
            title="AI release notes",
            link="https://runwayml.com/changelog",
            description="Includes Kling and OpenAI image model",
            article_text="article",
            one_liner_en="Adds Kling and GPT-Image-1.5",
            one_liner_ru="Добавляет Kling и GPT-Image-1.5",
            use_logo_emoji=True,
        )
    )

    assert entities[0].custom_emoji_id == "1111111111111111111"
    assert entities_ru[0].custom_emoji_id == "1111111111111111111"


def test_build_ready_texts_hf_passes_functional_change_context(monkeypatch):
    captured = {}

    async def fake_run_blocking(func, /, *args, **kwargs):
        if func is bot.generate_oneliner:
            captured["title"] = args[0]
            captured["link"] = args[1]
            captured["description"] = args[2]
            captured["article_text"] = args[3]
            return "EN teaser"
        if func is bot.generate_oneliner_ru:
            return "RU тизер"
        return func(*args, **kwargs)

    monkeypatch.setattr(bot, "_run_blocking", fake_run_blocking)
    hf_item = bot.RssItem(
        title="Qwen updated Qwen3.5-35B-A3B: README.md updated to add support for image-text-to-text tasks",
        link="https://huggingface.co/Qwen/Qwen3.5-35B-A3B/tree/abcdef0123456789",
        pub_date="2026-02-24T16:31:54+00:00",
        description=(
            "Model update in Qwen: Qwen/Qwen3.5-35B-A3B; "
            "change=README.md updated to add support for image-text-to-text tasks; "
            "task=image-text-to-text"
        ),
        dedupe_key="hf:qwen/qwen3.5-35b-a3b:abcdef0123456789",
        callback_key="c_hf_ready",
        feed_url="hf:Qwen",
    )

    asyncio.run(
        bot._build_ready_texts(
            title=hf_item.title,
            link=hf_item.link,
            description=hf_item.description,
            article_text="README.md changed with docs details",
            item=hf_item,
        )
    )

    assert captured["article_text"] == ""
    assert "functional_change=" in captured["description"]
    assert "readme" not in captured["description"].lower()


def test_build_ready_texts_ru_uses_telegraph_link_when_enabled(monkeypatch):
    monkeypatch.setattr(bot, "RU_TELEGRAPH_REWRITE_ENABLED", True)
    monkeypatch.setattr(bot, "TELEGRAPH_ACCESS_TOKEN", "token")

    async def fake_run_blocking(func, /, *args, **kwargs):
        if func is bot.generate_oneliner:
            return "EN teaser"
        if func is bot.generate_oneliner_ru:
            return "RU тизер"
        if func is bot.fetch_all_images_from_page:
            return []
        if func is bot.rewrite_ru_article_for_telegraph:
            return ("RU Longread title", ["Первый абзац новости.", "Второй абзац новости."])
        if func is bot.create_telegra_ph_page:
            return "https://telegra.ph/feedrelay-ru-02-24"
        return func(*args, **kwargs)

    monkeypatch.setattr(bot, "_run_blocking", fake_run_blocking)
    item = bot.RssItem(
        title="Title",
        link="https://example.com/post",
        pub_date="2026-02-24T20:00:00+00:00",
        description="Desc",
        dedupe_key="d_ru_telegraph",
        callback_key="c_ru_telegraph",
        media_url="https://example.com/cover.jpg",
        media_urls=["https://example.com/cover.jpg", "https://example.com/extra.jpg"],
    )

    _, _, ready_text_en, _entities_en, ready_text_ru, entities_ru = asyncio.run(
        bot._build_ready_texts(
            title=item.title,
            link=item.link,
            description=item.description,
            article_text="Article text",
            item=item,
            use_ru_telegraph=True,
        )
    )

    assert "— link" in ready_text_en
    assert "— подробнее" in ready_text_ru
    ru_links = [getattr(e, "url", "") for e in entities_ru if getattr(e, "url", "")]
    assert "https://telegra.ph/feedrelay-ru-02-24" in ru_links


def test_build_ready_texts_ru_telegraph_failure_falls_back_to_original_link(monkeypatch):
    monkeypatch.setattr(bot, "RU_TELEGRAPH_REWRITE_ENABLED", True)
    monkeypatch.setattr(bot, "TELEGRAPH_ACCESS_TOKEN", "token")

    async def fake_run_blocking(func, /, *args, **kwargs):
        if func is bot.generate_oneliner:
            return "EN teaser"
        if func is bot.generate_oneliner_ru:
            return "RU тизер"
        if func is bot.fetch_all_images_from_page:
            return []
        if func is bot.rewrite_ru_article_for_telegraph:
            return ("RU Longread title", ["Первый абзац новости."])
        if func is bot.create_telegra_ph_page:
            raise RuntimeError("telegraph api failed")
        return func(*args, **kwargs)

    monkeypatch.setattr(bot, "_run_blocking", fake_run_blocking)
    item = bot.RssItem(
        title="Title",
        link="https://example.com/post",
        pub_date="2026-02-24T20:00:00+00:00",
        description="Desc",
        dedupe_key="d_ru_telegraph_fallback",
        callback_key="c_ru_telegraph_fallback",
    )

    _, _, _ready_text_en, _entities_en, ready_text_ru, entities_ru = asyncio.run(
        bot._build_ready_texts(
            title=item.title,
            link=item.link,
            description=item.description,
            article_text="Article text",
            item=item,
            use_ru_telegraph=True,
        )
    )

    assert "— ссылка" in ready_text_ru
    ru_links = [getattr(e, "url", "") for e in entities_ru if getattr(e, "url", "")]
    assert "https://example.com/post" in ru_links


def test_build_ru_telegraph_nodes_puts_lead_image_source_and_footer_link():
    first_paragraph = "Первый абзац текста достаточно длинный для Telegraph."
    second_paragraph = "Второй абзац текста тоже длинный и информативный."
    nodes = bot._build_ru_telegraph_nodes(
        paragraphs=[first_paragraph, second_paragraph],
        original_url="https://example.com/news/1",
        media_urls=["https://cdn.example.com/cover.jpg", "https://cdn.example.com/extra.jpg"],
        video_url="https://cdn.example.com/video.mp4",
        channel_url="https://dzen.ru/feedrelay",
    )

    assert nodes[0]["tag"] == "figure"
    assert nodes[0]["children"][0]["tag"] == "img"
    assert nodes[0]["children"][0]["attrs"]["src"] == "https://cdn.example.com/cover.jpg"
    assert nodes[0]["children"][1]["tag"] == "figcaption"
    caption_children = nodes[0]["children"][1]["children"]
    assert any(
        isinstance(ch, dict) and ch.get("attrs", {}).get("href") == "https://example.com/news/1"
        for ch in caption_children
    )
    image_figures = [
        n for n in nodes
        if n.get("tag") == "figure"
        and isinstance(n.get("children"), list)
        and any(isinstance(ch, dict) and ch.get("tag") == "img" for ch in n["children"])
    ]
    assert len(image_figures) == 1

    first_para_idx = next(i for i, n in enumerate(nodes) if n.get("tag") == "p" and n.get("children") == [first_paragraph])
    second_para_idx = next(i for i, n in enumerate(nodes) if n.get("tag") == "p" and n.get("children") == [second_paragraph])
    video_idx = next(
        i
        for i, n in enumerate(nodes)
        if n.get("tag") == "figure"
        and isinstance(n.get("children"), list)
        and any(isinstance(ch, dict) and ch.get("tag") == "video" for ch in n["children"])
    )
    assert first_para_idx < video_idx < second_para_idx

    footer_children = nodes[-1]["children"]
    assert any(
        isinstance(ch, dict)
        and ch.get("attrs", {}).get("href") == "https://t.me/aireleases"
        and ch.get("children") == ["@aireleases"]
        for ch in footer_children
    )
    assert any(
        isinstance(ch, dict)
        and ch.get("attrs", {}).get("href") == "https://dzen.ru/feedrelay"
        and ch.get("children") == ["@feedrelay"]
        for ch in footer_children
    )
    assert any(
        isinstance(ch, dict)
        and ch.get("attrs", {}).get("href") == "https://t.me/feedrelayblog"
        and ch.get("children") == ["@feedrelayblog"]
        for ch in footer_children
    )


def test_build_ru_telegraph_nodes_embeds_direct_video():
    first_paragraph = "Первый абзац текста достаточно длинный для Telegraph."
    nodes = bot._build_ru_telegraph_nodes(
        paragraphs=[first_paragraph],
        original_url="https://example.com/news/1",
        media_urls=["https://cdn.example.com/cover.jpg"],
        video_url="https://cdn.example.com/video.mp4",
        channel_url="https://t.me/feedrelayru",
    )
    video_figures = [
        n for n in nodes
        if n.get("tag") == "figure"
        and isinstance(n.get("children"), list)
        and any(isinstance(ch, dict) and ch.get("tag") == "video" for ch in n["children"])
    ]
    assert len(video_figures) == 1
    video_node = next(ch for ch in video_figures[0]["children"] if isinstance(ch, dict) and ch.get("tag") == "video")
    assert video_node["attrs"]["src"] == "https://cdn.example.com/video.mp4"
    first_para_idx = next(i for i, n in enumerate(nodes) if n.get("tag") == "p" and n.get("children") == [first_paragraph])
    video_idx = next(i for i, n in enumerate(nodes) if n is video_figures[0])
    assert video_idx == first_para_idx + 1


def test_maybe_build_ru_telegraph_link_merges_page_media(monkeypatch):
    monkeypatch.setattr(bot, "RU_TELEGRAPH_REWRITE_ENABLED", True)
    monkeypatch.setattr(bot, "TELEGRAPH_ACCESS_TOKEN", "token")
    captured = {}

    async def fake_run_blocking(func, /, *args, **kwargs):
        if func is bot.fetch_all_images_from_page:
            return [
                "https://cdn.example.com/page-1.jpg",
                "https://cdn.example.com/page-2.jpg",
            ]
        if func is bot.rewrite_ru_article_for_telegraph:
            return ("Заголовок", ["Первый русский абзац новости длиной больше лимита."])
        if func is bot.create_telegra_ph_page:
            captured["title_ru"] = args[0]
            captured["paragraphs"] = list(args[1])
            captured["media_urls"] = list(args[3])
            return "https://telegra.ph/feedrelay-ru-media"
        return func(*args, **kwargs)

    monkeypatch.setattr(bot, "_run_blocking", fake_run_blocking)
    item = bot.RssItem(
        title="Title",
        link="https://example.com/post",
        pub_date="2026-03-05T00:00:00+00:00",
        description="Desc",
        dedupe_key="d_tgh_media",
        callback_key="c_tgh_media",
        media_url="https://cdn.example.com/cover.jpg",
        media_urls=["https://cdn.example.com/cover.jpg"],
    )

    out_payload = {}
    page_url = asyncio.run(
        bot._maybe_build_ru_telegraph_link(
            item=item,
            title=item.title,
            link=item.link,
            description=item.description,
            article_text="Article",
            one_liner_ru="RU тизер",
            out_payload=out_payload,
        )
    )

    assert page_url == "https://telegra.ph/feedrelay-ru-media"
    assert captured["media_urls"] == [
        "https://cdn.example.com/cover.jpg",
        "https://cdn.example.com/page-1.jpg",
        "https://cdn.example.com/page-2.jpg",
    ]
    assert out_payload["media_urls"] == captured["media_urls"]


def test_maybe_build_ru_telegraph_link_skips_page_media_for_x_links(monkeypatch):
    monkeypatch.setattr(bot, "RU_TELEGRAPH_REWRITE_ENABLED", True)
    monkeypatch.setattr(bot, "TELEGRAPH_ACCESS_TOKEN", "token")
    captured = {}
    calls = {"fetch_page_media": 0}

    async def fake_run_blocking(func, /, *args, **kwargs):
        if func is bot.fetch_all_images_from_page:
            calls["fetch_page_media"] += 1
            return ["https://abs-0.twimg.com/emoji/v2/svg/26a0.svg"]
        if func is bot.rewrite_ru_article_for_telegraph:
            return ("Заголовок", ["Первый русский абзац новости длиной больше лимита."])
        if func is bot.create_telegra_ph_page:
            captured["media_urls"] = list(args[3])
            return "https://telegra.ph/feedrelay-ru-media-x"
        return func(*args, **kwargs)

    monkeypatch.setattr(bot, "_run_blocking", fake_run_blocking)
    item = bot.RssItem(
        title="Title",
        link="https://x.com/rohanpaul_ai/status/2029529373649563657",
        pub_date="2026-03-05T00:00:00+00:00",
        description="Desc",
        dedupe_key="d_tgh_media_x",
        callback_key="c_tgh_media_x",
        media_url="https://pbs.twimg.com/media/HCpVDB3bsAAFXiR.png",
        media_urls=["https://pbs.twimg.com/media/HCpVDB3bsAAFXiR.png"],
    )

    page_url = asyncio.run(
        bot._maybe_build_ru_telegraph_link(
            item=item,
            title=item.title,
            link=item.link,
            description=item.description,
            article_text="Article",
            one_liner_ru="RU тизер",
            out_payload={},
        )
    )

    assert page_url == "https://telegra.ph/feedrelay-ru-media-x"
    assert calls["fetch_page_media"] == 0
    assert captured["media_urls"] == ["https://pbs.twimg.com/media/HCpVDB3bsAAFXiR.png"]


def test_maybe_build_ru_telegraph_link_replaces_english_rewrite_with_ru_placeholder(monkeypatch):
    monkeypatch.setattr(bot, "RU_TELEGRAPH_REWRITE_ENABLED", True)
    monkeypatch.setattr(bot, "TELEGRAPH_ACCESS_TOKEN", "token")
    captured = {}

    async def fake_run_blocking(func, /, *args, **kwargs):
        if func is bot.fetch_all_images_from_page:
            return []
        if func is bot.rewrite_ru_article_for_telegraph:
            return ("English title only", ["This paragraph is long enough but stays in English language."])
        if func is bot.create_telegra_ph_page:
            captured["title_ru"] = args[0]
            captured["paragraphs"] = list(args[1])
            return "https://telegra.ph/feedrelay-ru-sanitized"
        return func(*args, **kwargs)

    monkeypatch.setattr(bot, "_run_blocking", fake_run_blocking)
    item = bot.RssItem(
        title="Title",
        link="https://example.com/post",
        pub_date="2026-03-05T00:00:00+00:00",
        description="Desc",
        dedupe_key="d_tgh_lang",
        callback_key="c_tgh_lang",
    )

    page_url = asyncio.run(
        bot._maybe_build_ru_telegraph_link(
            item=item,
            title=item.title,
            link=item.link,
            description=item.description,
            article_text="Article",
            one_liner_ru="",
            out_payload={},
        )
    )

    assert page_url == "https://telegra.ph/feedrelay-ru-sanitized"
    assert captured["title_ru"] == "Новость"
    assert captured["paragraphs"] == ["Подробнее см. оригинал по ссылке ниже."]


def test_build_ru_blog_channel_post_text_uses_source_and_new_footer():
    text, entities = bot._build_ru_blog_channel_post_text(
        title_ru="Anthropic обновила Claude",
        paragraphs=["Первый абзац о релизе.", "Второй абзац с деталями."],
        source_url="https://example.com/news/1",
    )
    assert text.startswith("✨ Anthropic обновила Claude")
    assert "Источник" in text
    assert "\nИсточник\n@aireleases • @feedrelay • @feedrelayblog" in text
    assert "\nИсточник\n\n@aireleases • @feedrelay • @feedrelayblog" not in text
    assert text.endswith("@aireleases • @feedrelay • @feedrelayblog")
    assert "Оригинальная статья:" not in text
    has_bold = any(str(getattr(e, "type", "")).lower() == "bold" for e in entities)
    assert has_bold
    links = [getattr(e, "url", "") for e in entities if getattr(e, "url", "")]
    assert links == ["https://example.com/news/1"]


def test_build_ru_blog_channel_post_html_has_bold_title_and_source_link():
    html_text = bot._build_ru_blog_channel_post_html(
        title_ru="Anthropic обновила Claude",
        paragraphs=["Первый абзац о релизе.", "Второй абзац с деталями."],
        source_url="https://example.com/news/1",
    )
    assert html_text.startswith("✨ <b>Anthropic обновила Claude</b>")
    assert '<a href="https://example.com/news/1">Источник</a>' in html_text
    assert "@aireleases • @feedrelay • @feedrelayblog" in html_text


def test_maybe_publish_ru_telegraph_blog_post_publishes_to_configured_chat(monkeypatch):
    monkeypatch.setattr(bot, "RU_TELEGRAPH_BLOG_ENABLED", True)
    monkeypatch.setattr(bot, "RU_TELEGRAPH_BLOG_CHAT_ID", "-1003840342386")
    monkeypatch.setattr(bot, "RU_TELEGRAPH_BLOG_USE_USER_CLIENT", False)
    item = bot.RssItem(
        title="Title",
        link="https://example.com/post",
        pub_date="2026-02-24T20:00:00+00:00",
        description="Desc",
        dedupe_key="d_ru_blog_post",
        callback_key="c_ru_blog_post",
    )
    setattr(
        item,
        "_ru_telegraph_runtime_payload",
        {
            "title_ru": "Anthropic обновила Claude",
            "paragraphs": ["Первый абзац о релизе.", "Второй абзац с деталями."],
            "original_url": "https://example.com/news/1",
            "media_urls": [],
            "video_url": "",
        },
    )
    context = DummyContext(RecordingBot())

    ref = asyncio.run(
        bot._maybe_publish_ru_telegraph_blog_post(
            context=context,
            item=item,
            source="auto",
        )
    )

    assert int(ref.get("chat_id") or 0) == -1003840342386
    assert len(context.bot.messages) == 1
    assert len(context.bot.photos) == 0
    msg = context.bot.messages[0]
    assert str(msg.get("chat_id")) == "-1003840342386"
    assert "Источник" in (msg.get("text") or "")
    assert "@aireleases • @feedrelay • @feedrelayblog" in (msg.get("text") or "")
    links = [getattr(e, "url", "") for e in (msg.get("entities") or []) if getattr(e, "url", "")]
    assert "https://example.com/news/1" in links


def test_maybe_publish_ru_telegraph_blog_post_user_mode_uses_user_sender(monkeypatch):
    monkeypatch.setattr(bot, "RU_TELEGRAPH_BLOG_ENABLED", True)
    monkeypatch.setattr(bot, "RU_TELEGRAPH_BLOG_CHAT_ID", "-1003840342386")
    monkeypatch.setattr(bot, "RU_TELEGRAPH_BLOG_USE_USER_CLIENT", True)
    item = bot.RssItem(
        title="Title",
        link="https://example.com/post",
        pub_date="2026-02-24T20:00:00+00:00",
        description="Desc",
        dedupe_key="d_ru_blog_user_mode",
        callback_key="c_ru_blog_user_mode",
    )
    setattr(
        item,
        "_ru_telegraph_runtime_payload",
        {
            "title_ru": "Anthropic обновила Claude",
            "paragraphs": ["Первый абзац о релизе.", "Второй абзац с деталями."],
            "original_url": "https://example.com/news/1",
            "media_urls": ["https://cdn.example.com/cover.jpg"],
            "video_url": "",
        },
    )

    calls = []

    async def fake_user_sender(*, chat_id, post_html, media_url="", video_url=""):
        calls.append(
            {
                "chat_id": chat_id,
                "post_html": post_html,
                "media_url": media_url,
                "video_url": video_url,
            }
        )
        return {"chat_id": chat_id, "message_id": 777, "edit_kind": "caption"}

    monkeypatch.setattr(bot, "_send_ru_blog_post_via_user_client", fake_user_sender)
    context = DummyContext(RecordingBot())

    ref = asyncio.run(
        bot._maybe_publish_ru_telegraph_blog_post(
            context=context,
            item=item,
            source="auto",
        )
    )

    assert ref.get("message_id") == 777
    assert len(calls) == 1
    assert calls[0]["chat_id"] == -1003840342386
    assert calls[0]["media_url"] == "https://cdn.example.com/cover.jpg"
    assert "<b>Anthropic обновила Claude</b>" in calls[0]["post_html"]
    assert context.bot.photos == []
    assert context.bot.messages == []


def test_maybe_publish_ru_telegraph_blog_post_uses_single_media_caption(monkeypatch):
    monkeypatch.setattr(bot, "RU_TELEGRAPH_BLOG_ENABLED", True)
    monkeypatch.setattr(bot, "RU_TELEGRAPH_BLOG_CHAT_ID", "-1003840342386")
    monkeypatch.setattr(bot, "RU_TELEGRAPH_BLOG_USE_USER_CLIENT", False)
    item = bot.RssItem(
        title="Title",
        link="https://example.com/post",
        pub_date="2026-02-24T20:00:00+00:00",
        description="Desc",
        dedupe_key="d_ru_blog_media",
        callback_key="c_ru_blog_media",
    )
    setattr(
        item,
        "_ru_telegraph_runtime_payload",
        {
            "title_ru": "Anthropic обновила Claude",
            "paragraphs": ["Первый абзац о релизе.", "Второй абзац с деталями."],
            "original_url": "https://example.com/news/1",
            "telegraph_url": "https://telegra.ph/example-1",
            "media_urls": ["https://cdn.example.com/cover.jpg"],
            "video_url": "",
        },
    )
    context = DummyContext(RecordingBot())

    ref = asyncio.run(
        bot._maybe_publish_ru_telegraph_blog_post(
            context=context,
            item=item,
            source="auto",
        )
    )

    assert int(ref.get("chat_id") or 0) == -1003840342386
    assert len(context.bot.photos) == 1
    assert len(context.bot.messages) == 0
    photo = context.bot.photos[0]
    assert photo.get("photo") == "https://cdn.example.com/cover.jpg"
    caption = photo.get("caption") or ""
    assert caption.startswith("✨ Anthropic обновила Claude")
    assert "Источник\n@aireleases • @feedrelay • @feedrelayblog" in caption


def test_maybe_publish_ru_telegraph_blog_post_skips_backfill(monkeypatch):
    monkeypatch.setattr(bot, "RU_TELEGRAPH_BLOG_ENABLED", True)
    monkeypatch.setattr(bot, "RU_TELEGRAPH_BLOG_CHAT_ID", "-1003840342386")
    monkeypatch.setattr(bot, "RU_TELEGRAPH_BLOG_USE_USER_CLIENT", False)
    item = bot.RssItem(
        title="Title",
        link="https://example.com/post",
        pub_date="2026-02-24T20:00:00+00:00",
        description="Desc",
        dedupe_key="d_ru_blog_skip",
        callback_key="c_ru_blog_skip",
    )
    setattr(
        item,
        "_ru_telegraph_runtime_payload",
        {
            "title_ru": "RU title",
            "paragraphs": ["Первый абзац о релизе."],
            "original_url": "https://example.com/news/1",
            "media_urls": [],
            "video_url": "",
        },
    )
    context = DummyContext(RecordingBot())

    ref = asyncio.run(
        bot._maybe_publish_ru_telegraph_blog_post(
            context=context,
            item=item,
            source="backfill_auto",
        )
    )

    assert ref == {}
    assert context.bot.messages == []


def test_attach_ru_telegraph_button_for_publish_result(monkeypatch):
    monkeypatch.setattr(bot, "RU_TELEGRAPH_REWRITE_ENABLED", True)
    monkeypatch.setattr(bot, "TELEGRAPH_ACCESS_TOKEN", "token")
    monkeypatch.setattr(bot, "_ru_telegraph_callback_key", lambda _seed: "tgh_fixed")
    captured = {}

    def fake_restore_pending(callback_key, payload):
        captured["callback_key"] = callback_key
        captured["payload"] = dict(payload or {})

    async def fake_run_blocking(func, /, *args, **kwargs):
        if func is bot.restore_pending:
            return fake_restore_pending(*args, **kwargs)
        return func(*args, **kwargs)

    monkeypatch.setattr(bot, "_run_blocking", fake_run_blocking)

    item = bot.RssItem(
        title="Title",
        link="https://example.com/post",
        pub_date="2026-02-24T20:00:00+00:00",
        description="Desc",
        dedupe_key="d_tgh_button",
        callback_key="c_tgh_button",
    )
    result = SimpleNamespace(
        publish_refs={"ru": {"chat_id": 200, "message_id": 301}},
        one_liner_ru="RU тизер",
    )
    context = DummyContext(RecordingBot())

    asyncio.run(
        bot._attach_ru_telegraph_button_for_publish_result(
            context=context,
            item=item,
            result=result,
            chat_id=777,
            source="auto",
        )
    )

    assert captured["callback_key"] == "tgh_fixed"
    assert captured["payload"]["kind"] == "ru_telegraph"
    assert captured["payload"]["one_liner_ru"] == "RU тизер"
    assert len(context.bot.messages) == 1
    assert int(context.bot.messages[0]["chat_id"]) == 777
    markup = context.bot.messages[0]["reply_markup"]
    button = markup.inline_keyboard[0][0]
    assert button.text == "Перевести статью"
    assert button.callback_data == "TGHRU::tgh_fixed"


def test_callback_handler_tghru_success_replaces_button_with_url(monkeypatch):
    payload = {
        "kind": "ru_telegraph",
        "title": "Title",
        "link": "https://example.com/post",
        "description": "Desc",
        "pub_date": "2026-02-24T20:00:00+00:00",
        "feed_url": "https://rss.example/feed.xml",
        "dedupe_key": "ru_telegraph:d1:200:301",
        "media_url": "https://example.com/cover.jpg",
        "media_urls": ["https://example.com/cover.jpg"],
        "video_url": None,
        "one_liner_ru": "RU тизер",
    }
    restored = []

    monkeypatch.setattr(bot, "_is_admin", lambda _uid: True)
    monkeypatch.setattr(bot, "pop_pending", lambda cb: payload if cb == "cb_tgh" else None)
    monkeypatch.setattr(bot, "restore_pending", lambda cb, p: restored.append((cb, p)))

    async def fake_run_blocking(func, /, *args, **kwargs):
        if func is bot._fetch_article_text_for_item:
            return "article text"
        return func(*args, **kwargs)

    monkeypatch.setattr(bot, "_run_blocking", fake_run_blocking)

    async def fake_build_link(**kwargs):
        return "https://telegra.ph/feedrelay-ru-ready"

    monkeypatch.setattr(bot, "_maybe_build_ru_telegraph_link", fake_build_link)

    query = DummyQuery(data="TGHRU::cb_tgh")
    update = DummyUpdate(query)
    context = DummyContext(RecordingBot())

    asyncio.run(bot.callback_handler(update, context))

    assert restored and restored[0][0] == "cb_tgh"
    assert (restored[0][1].get("telegraph_url") or "").strip() == "https://telegra.ph/feedrelay-ru-ready"
    assert len(context.bot.edits) == 0
    assert query.edits == 1
    markup = query.last_reply_markup
    assert markup is not None
    assert len(markup.inline_keyboard) == 3
    assert markup.inline_keyboard[0][0].text == "Открыть перевод"
    assert markup.inline_keyboard[0][0].url == "https://telegra.ph/feedrelay-ru-ready"
    assert markup.inline_keyboard[1][0].text == "Перерайтить"
    assert markup.inline_keyboard[1][0].callback_data == "TGHRU::cb_tgh"
    assert markup.inline_keyboard[2][0].text == "Добавить в пост"
    assert markup.inline_keyboard[2][0].callback_data == "TGHRU_APPLY::cb_tgh"
    assert any("Telegraph-статья готова" in (args[0] if args else "") for args, _ in query.answers)


def test_callback_handler_tghru_failure_restores_pending(monkeypatch):
    payload = {
        "kind": "ru_telegraph",
        "title": "Title",
        "link": "https://example.com/post",
        "description": "Desc",
        "pub_date": "2026-02-24T20:00:00+00:00",
        "feed_url": "https://rss.example/feed.xml",
        "dedupe_key": "ru_telegraph:d1:200:301",
        "one_liner_ru": "RU тизер",
    }
    restored = []

    monkeypatch.setattr(bot, "_is_admin", lambda _uid: True)
    monkeypatch.setattr(bot, "pop_pending", lambda cb: payload if cb == "cb_tgh_fail" else None)
    monkeypatch.setattr(bot, "restore_pending", lambda cb, p: restored.append((cb, p)))

    async def fake_run_blocking(func, /, *args, **kwargs):
        if func is bot._fetch_article_text_for_item:
            return "article text"
        return func(*args, **kwargs)

    monkeypatch.setattr(bot, "_run_blocking", fake_run_blocking)

    async def fake_build_link(**kwargs):
        return ""

    monkeypatch.setattr(bot, "_maybe_build_ru_telegraph_link", fake_build_link)

    query = DummyQuery(data="TGHRU::cb_tgh_fail")
    update = DummyUpdate(query)
    context = DummyContext(RecordingBot())

    asyncio.run(bot.callback_handler(update, context))

    assert restored and restored[0][0] == "cb_tgh_fail"
    assert len(context.bot.edits) == 0
    assert query.edits == 0
    assert any("Не удалось создать Telegraph-статью." in (args[0] if args else "") for args, _ in query.answers)


def test_callback_handler_tghru_apply_updates_ru_post(monkeypatch):
    payload = {
        "kind": "ru_telegraph",
        "title": "Title",
        "link": "https://example.com/post",
        "description": "Desc",
        "one_liner_ru": "RU тизер",
        "telegraph_url": "https://telegra.ph/feedrelay-ru-ready",
        "ru_post_chat_id": 777,
        "ru_post_message_id": 123,
        "ru_post_edit_kind": "text",
        "ru_post_text": "🦞 RU тизер — ссылка\n\n@aireleases • @feedrelayru",
        "ru_post_emoji_id": "5397772549511717747",
    }
    restored = []

    monkeypatch.setattr(bot, "_is_admin", lambda _uid: True)
    monkeypatch.setattr(bot, "pop_pending", lambda cb: payload if cb == "cb_apply" else None)
    monkeypatch.setattr(bot, "restore_pending", lambda cb, p: restored.append((cb, p)))

    async def fake_run_blocking(func, /, *args, **kwargs):
        return func(*args, **kwargs)

    monkeypatch.setattr(bot, "_run_blocking", fake_run_blocking)

    query = DummyQuery(data="TGHRU_APPLY::cb_apply")
    update = DummyUpdate(query)
    ctx_bot = RecordingBot()
    context = DummyContext(ctx_bot)

    asyncio.run(bot.callback_handler(update, context))

    assert restored and restored[0][0] == "cb_apply"
    assert "— подробнее" in (restored[0][1].get("ru_post_text") or "")
    assert len(ctx_bot.edited_texts) == 1
    edited = ctx_bot.edited_texts[0]
    assert int(edited.get("chat_id")) == 777
    assert int(edited.get("message_id")) == 123
    assert "— подробнее" in (edited.get("text") or "")
    urls = [getattr(e, "url", "") for e in (edited.get("entities") or []) if getattr(e, "url", "")]
    assert "https://telegra.ph/feedrelay-ru-ready" in urls
    assert any("в пост добавлено" in (args[0] if args else "") for args, _ in query.answers)


def test_callback_handler_tghru_apply_requires_telegraph_first(monkeypatch):
    payload = {
        "kind": "ru_telegraph",
        "title": "Title",
        "link": "https://example.com/post",
        "description": "Desc",
        "one_liner_ru": "RU тизер",
    }
    restored = []
    monkeypatch.setattr(bot, "_is_admin", lambda _uid: True)
    monkeypatch.setattr(bot, "pop_pending", lambda cb: payload if cb == "cb_apply_no_url" else None)
    monkeypatch.setattr(bot, "restore_pending", lambda cb, p: restored.append((cb, p)))

    async def fake_run_blocking(func, /, *args, **kwargs):
        return func(*args, **kwargs)

    monkeypatch.setattr(bot, "_run_blocking", fake_run_blocking)

    query = DummyQuery(data="TGHRU_APPLY::cb_apply_no_url")
    update = DummyUpdate(query)
    context = DummyContext(RecordingBot())

    asyncio.run(bot.callback_handler(update, context))

    assert restored and restored[0][0] == "cb_apply_no_url"
    assert any("Сначала нажми" in (args[0] if args else "") for args, _ in query.answers)


def test_callback_handler_auto_publish_uses_logo_emoji_mapping(monkeypatch):
    payload = {
        "title": "Anthropic update",
        "link": "https://example.com/anthropic",
        "description": "Claude release",
        "media_url": None,
        "video_url": None,
        "auto_publish": True,
        "dedupe_key": "d_auto_logo",
    }
    restored = _mock_common(monkeypatch, payload)
    monkeypatch.setattr(bot, "READY_CHAT_ID", "100")
    monkeypatch.setattr(bot, "READY_CHAT_ID_RU", "200")
    monkeypatch.setattr(bot, "is_promo", lambda _item: (False, []))
    monkeypatch.setattr(bot, "is_model_duplicate", lambda _item, _model: (False, "", {"link_key": "lk", "title_fp": "tf"}))
    monkeypatch.setattr(bot, "is_already_published", lambda _dedupe: False)
    monkeypatch.setattr(bot, "APPROVE_LOGO_EMOJI_ENABLED", True)
    monkeypatch.setattr(bot, "APPROVE_LOGO_EMOJI_RULES", [("1234567890123456789", ("anthropic", "claude"))])
    monkeypatch.setattr(bot, "CUSTOM_EMOJI_ID", "5397772549511717747")
    monkeypatch.setattr(bot, "RU_TELEGRAPH_REWRITE_ENABLED", True)
    monkeypatch.setattr(bot, "RU_TELEGRAPH_AUTOPUBLISH_ENABLED", False)

    used = {}

    async def fake_publish_pair_strict(**kwargs):
        fn = kwargs["build_ready_texts_fn"]
        _one, _one_ru, _txt_en, ent_en, txt_ru, ent_ru = await fn(
            title="Anthropic ships Claude",
            link="https://example.com/anthropic",
            description="desc",
            article_text="article",
            one_liner_en="Anthropic updates Claude",
            one_liner_ru="Anthropic обновила Claude",
            model_channel=None,
            item=None,
        )
        used["en"] = ent_en[0].custom_emoji_id
        used["ru"] = ent_ru[0].custom_emoji_id
        used["ru_text"] = txt_ru
        return SimpleNamespace(status="blocked", reason_code="PROMO_BLOCKED", reason_text="blocked")

    monkeypatch.setattr(bot, "publish_pair_strict", fake_publish_pair_strict)

    query = DummyQuery()
    update = DummyUpdate(query)
    context = DummyContext(RecordingBot())

    asyncio.run(bot.callback_handler(update, context))

    assert restored == []
    assert used["en"] == "1234567890123456789"
    assert used["ru"] == "1234567890123456789"
    assert "— ссылка" in used["ru_text"]
    assert "— подробнее" not in used["ru_text"]


def test_callback_handler_auto_publish_uses_telegraph_when_enabled(monkeypatch):
    payload = {
        "title": "Anthropic update",
        "link": "https://example.com/anthropic",
        "description": "Claude release",
        "media_url": None,
        "video_url": None,
        "auto_publish": True,
        "dedupe_key": "d_auto_tgh_on",
    }
    restored = _mock_common(monkeypatch, payload)
    monkeypatch.setattr(bot, "READY_CHAT_ID", "100")
    monkeypatch.setattr(bot, "READY_CHAT_ID_RU", "200")
    monkeypatch.setattr(bot, "is_promo", lambda _item: (False, []))
    monkeypatch.setattr(bot, "is_model_duplicate", lambda _item, _model: (False, "", {"link_key": "lk", "title_fp": "tf"}))
    monkeypatch.setattr(bot, "is_already_published", lambda _dedupe: False)
    monkeypatch.setattr(bot, "APPROVE_LOGO_EMOJI_ENABLED", True)
    monkeypatch.setattr(bot, "APPROVE_LOGO_EMOJI_RULES", [("1234567890123456789", ("anthropic", "claude"))])
    monkeypatch.setattr(bot, "CUSTOM_EMOJI_ID", "5397772549511717747")
    monkeypatch.setattr(bot, "RU_TELEGRAPH_REWRITE_ENABLED", True)
    monkeypatch.setattr(bot, "RU_TELEGRAPH_AUTOPUBLISH_ENABLED", True)

    async def fake_telegraph_link(**kwargs):
        return "https://telegra.ph/anthropic-ru"

    monkeypatch.setattr(bot, "_maybe_build_ru_telegraph_link", fake_telegraph_link)

    used = {}

    async def fake_publish_pair_strict(**kwargs):
        fn = kwargs["build_ready_texts_fn"]
        _one, _one_ru, _txt_en, ent_en, txt_ru, ent_ru = await fn(
            title="Anthropic ships Claude",
            link="https://example.com/anthropic",
            description="desc",
            article_text="article",
            one_liner_en="Anthropic updates Claude",
            one_liner_ru="Anthropic обновила Claude",
            model_channel=None,
            item=None,
        )
        used["en"] = ent_en[0].custom_emoji_id
        used["ru"] = ent_ru[0].custom_emoji_id
        used["ru_text"] = txt_ru
        return SimpleNamespace(status="blocked", reason_code="PROMO_BLOCKED", reason_text="blocked")

    monkeypatch.setattr(bot, "publish_pair_strict", fake_publish_pair_strict)

    query = DummyQuery()
    update = DummyUpdate(query)
    context = DummyContext(RecordingBot())

    asyncio.run(bot.callback_handler(update, context))

    assert restored == []
    assert used["en"] == "1234567890123456789"
    assert used["ru"] == "1234567890123456789"
    assert "— подробнее" in used["ru_text"]


def test_callback_handler_auto_publish_does_not_use_telegraph_without_ru_target(monkeypatch):
    payload = {
        "title": "Anthropic update",
        "link": "https://example.com/anthropic",
        "description": "Claude release",
        "media_url": None,
        "video_url": None,
        "auto_publish": True,
        "dedupe_key": "d_auto_tgh_ru_missing",
    }
    restored = _mock_common(monkeypatch, payload)
    monkeypatch.setattr(bot, "RU_TELEGRAPH_REWRITE_ENABLED", True)
    monkeypatch.setattr(bot, "RU_TELEGRAPH_AUTOPUBLISH_ENABLED", True)
    monkeypatch.setattr(bot, "is_promo", lambda _item: (False, []))
    monkeypatch.setattr(
        bot,
        "is_model_duplicate",
        lambda _item, _model: (False, "", {"link_key": "lk", "title_fp": "tf"}),
    )
    monkeypatch.setattr(bot, "is_already_published", lambda _dedupe: False)
    monkeypatch.setattr(bot, "_resolve_ready_targets_for_item", lambda _item: ("100", ""))

    telegraph_calls = {"count": 0}

    async def fake_telegraph_link(**kwargs):
        telegraph_calls["count"] += 1
        return "https://telegra.ph/should-not-be-called"

    monkeypatch.setattr(bot, "_maybe_build_ru_telegraph_link", fake_telegraph_link)

    used = {}

    async def fake_publish_pair_strict(**kwargs):
        fn = kwargs["build_ready_texts_fn"]
        _one, _one_ru, _txt_en, _ent_en, txt_ru, _ent_ru = await fn(
            title="Anthropic ships Claude",
            link="https://example.com/anthropic",
            description="desc",
            article_text="article",
            one_liner_en="Anthropic updates Claude",
            one_liner_ru="Anthropic обновила Claude",
            model_channel=None,
            item=kwargs.get("item"),
        )
        used["ru_text"] = txt_ru
        return SimpleNamespace(status="blocked", reason_code="PROMO_BLOCKED", reason_text="blocked")

    monkeypatch.setattr(bot, "publish_pair_strict", fake_publish_pair_strict)

    query = DummyQuery()
    update = DummyUpdate(query)
    context = DummyContext(RecordingBot())

    asyncio.run(bot.callback_handler(update, context))

    assert restored == []
    assert telegraph_calls["count"] == 0
    assert "— ссылка" in used["ru_text"]
    assert "— подробнее" not in used["ru_text"]


def test_publish_item_to_ready_channels_skips_ru_telegraph_and_blog_without_ru_target(monkeypatch):
    monkeypatch.setattr(bot, "RU_TELEGRAPH_REWRITE_ENABLED", True)
    monkeypatch.setattr(bot, "RU_TELEGRAPH_AUTOPUBLISH_ENABLED", True)
    monkeypatch.setattr(bot, "_resolve_ready_targets_for_item", lambda _item: ("100", ""))

    telegraph_calls = {"count": 0}
    blog_calls = {"count": 0}
    used = {}

    async def fake_telegraph_link(**kwargs):
        telegraph_calls["count"] += 1
        return "https://telegra.ph/should-not-be-called"

    async def fake_blog_publish(context, item, *, source):
        blog_calls["count"] += 1
        return {"chat_id": -100, "message_id": 1}

    async def fake_publish_pair_strict(**kwargs):
        fn = kwargs["build_ready_texts_fn"]
        _one, _one_ru, _txt_en, _ent_en, txt_ru, _ent_ru = await fn(
            title="Changelog title",
            link="https://example.com/changelog",
            description="desc",
            article_text="article",
            one_liner_en="Release notes updated",
            one_liner_ru="Обновлены release notes",
            model_channel=None,
            item=kwargs.get("item"),
        )
        used["ru_text"] = txt_ru
        return SimpleNamespace(status="published", one_liner="EN", one_liner_ru="RU", publish_refs={})

    monkeypatch.setattr(bot, "_maybe_build_ru_telegraph_link", fake_telegraph_link)
    monkeypatch.setattr(bot, "_maybe_publish_ru_telegraph_blog_post", fake_blog_publish)
    monkeypatch.setattr(bot, "publish_pair_strict", fake_publish_pair_strict)

    item = bot.RssItem(
        title="Open source changelog",
        link="https://example.com/changelog",
        pub_date="2026-02-26T20:00:00+00:00",
        description="Desc",
        dedupe_key="d_changelog_ru_missing",
        callback_key="c_changelog_ru_missing",
        feed_url="github:owner/repo",
        media_url="https://example.com/image.jpg",
    )
    context = DummyContext(RecordingBot())

    result = asyncio.run(
        bot._publish_item_to_ready_channels(
            context=context,
            item=item,
            model_id="other",
            source="auto",
        )
    )

    assert result.status == "published"
    assert telegraph_calls["count"] == 0
    assert blog_calls["count"] == 0
    assert "— ссылка" in used["ru_text"]
    assert "— подробнее" not in used["ru_text"]


def test_publish_item_to_ready_channels_blocks_auto_without_media_when_required(monkeypatch):
    monkeypatch.setattr("helpers.moderation_helpers.AUTO_PUBLISH_REQUIRE_MEDIA", True)
    monkeypatch.setattr(bot, "RU_TELEGRAPH_REWRITE_ENABLED", False)
    monkeypatch.setattr(bot, "RU_TELEGRAPH_AUTOPUBLISH_ENABLED", False)
    monkeypatch.setattr(bot, "_resolve_ready_targets_for_item", lambda _item: ("100", ""))
    monkeypatch.setattr(bot, "_preview_probe_urls_for_item", lambda _item: [])

    async def fake_redirects(*_args, **_kwargs):
        return "", ""

    monkeypatch.setattr(bot, "_resolve_topic_redirect_urls_for_publish", fake_redirects)

    captured = {}

    async def fake_send_to_mod(**kwargs):
        captured.update(kwargs)

    monkeypatch.setattr(bot, "_send_to_moderation_with_reason", fake_send_to_mod)

    async def _must_not_publish(**_kwargs):
        raise AssertionError("publish_pair_strict should not be called without required media")

    monkeypatch.setattr(bot, "publish_pair_strict", _must_not_publish)

    item = bot.RssItem(
        title="No media candidate",
        link="https://example.com/no-media",
        pub_date="2026-03-05T11:00:00+00:00",
        description="Desc",
        dedupe_key="d_no_media",
        callback_key="c_no_media",
        feed_url="https://rss.app/feeds/test.xml",
    )

    result = asyncio.run(
        bot._publish_item_to_ready_channels(
            context=DummyContext(RecordingBot()),
            item=item,
            model_id="other",
            source="auto",
        )
    )

    assert result.status == "blocked"
    assert result.reason_code == "MEDIA_REQUIRED"
    assert captured.get("reason_code") == "MEDIA_REQUIRED"
    assert captured.get("source") == "auto"


def test_blocked_audit_event_maps_media_required():
    assert bot._blocked_audit_event("MEDIA_REQUIRED") == "blocked_no_media"
