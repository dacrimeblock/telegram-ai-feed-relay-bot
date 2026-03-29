# -*- coding: utf-8 -*-
import asyncio
from datetime import datetime as _Datetime

from telegram.error import BadRequest

import bot
import llm_digest


class _FakeBot:
    def __init__(self):
        self.calls = []

    async def send_message(self, **kwargs):
        self.calls.append(dict(kwargs))
        if kwargs.get("parse_mode") == "HTML":
            raise BadRequest("Can't parse entities: unexpected end tag")
        return True

    async def send_photo(self, **kwargs):
        self.calls.append({"_photo": True, **dict(kwargs)})
        return True


class _FakeContext:
    def __init__(self):
        self.bot = _FakeBot()


def test_send_digest_text_html_falls_back_to_plain_on_parse_error():
    ctx = _FakeContext()
    asyncio.run(bot._send_digest_text_html(ctx, 12345, "<b>Broken digest"))
    assert len(ctx.bot.calls) == 2
    assert ctx.bot.calls[0].get("parse_mode") == "HTML"
    assert "parse_mode" not in ctx.bot.calls[1]
    assert ctx.bot.calls[1].get("text") == "Broken digest"


class _FakeDmBot:
    def __init__(self):
        self.calls = []

    async def send_message(self, **kwargs):
        self.calls.append(dict(kwargs))
        return True

    async def send_photo(self, **kwargs):
        self.calls.append({"_photo": True, **dict(kwargs)})
        return True


class _FakeDmContext:
    def __init__(self):
        self.bot = _FakeDmBot()


def test_job_digest_weekly_dm_admins_sends_en_ru(monkeypatch):
    class _SundayDatetime(_Datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 2, 22, 0, 30, tzinfo=tz)

    async def _fake_run_blocking(func, /, *args, **kwargs):
        if func is bot.get_published_posts_since:
            return [{"published_at": 1.0}]
        if func is bot.build_digest_categorized_editorial:
            return ("<b>EN Digest</b>", "<b>RU Digest</b>")
        return None

    monkeypatch.setattr(bot, "datetime", _SundayDatetime)
    monkeypatch.setattr(bot, "DIGEST_WEEKLY_DM_ENABLED", True)
    monkeypatch.setattr(bot, "ADMIN_IDS", [123456789])
    monkeypatch.setattr(bot, "_run_blocking", _fake_run_blocking)
    monkeypatch.setattr(bot, "_split_posts_by_channel", lambda posts: ([{"x": 1}], [{"x": 1}]))

    ctx = _FakeDmContext()
    asyncio.run(bot.job_digest_weekly_dm_admins(ctx))

    texts = [c.get("text", "") for c in ctx.bot.calls]
    payloads = [c.get("text", "") or c.get("caption", "") for c in ctx.bot.calls]
    assert any("Weekly Digest" in t for t in texts)
    assert "<b>EN</b>" in texts
    assert "<b>RU</b>" in texts
    assert any("EN Digest" in t for t in payloads)
    assert any("RU Digest" in t for t in payloads)


def test_job_digest_weekly_moderation_sends_en_ru_once_per_day(monkeypatch):
    class _SundayDatetime(_Datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 3, 1, 0, 40, tzinfo=tz)

    state = {"last": 0.0}

    async def _fake_run_blocking(func, /, *args, **kwargs):
        if func is bot.get_runtime_state:
            return state["last"]
        if func is bot.set_runtime_state:
            state["last"] = args[1]
            return None
        if func is bot.get_published_posts_since:
            return [{"published_at": 1.0}]
        if func is bot.build_digest_categorized_editorial:
            return ("<b>EN Digest</b>", "<b>RU Digest</b>")
        return None

    monkeypatch.setattr(bot, "datetime", _SundayDatetime)
    monkeypatch.setattr(bot, "DIGEST_WEEKLY_MODERATION_ENABLED", True)
    monkeypatch.setattr(bot, "DIGEST_WEEKLY_MODERATION_CHAT_ID", "123456789")
    monkeypatch.setattr(bot, "_run_blocking", _fake_run_blocking)
    monkeypatch.setattr(bot, "_split_posts_by_channel", lambda posts: ([{"x": 1}], [{"x": 1}]))

    ctx = _FakeDmContext()
    asyncio.run(bot.job_digest_weekly_moderation(ctx))
    first_calls = len(ctx.bot.calls)
    assert first_calls > 0
    texts = [c.get("text", "") for c in ctx.bot.calls]
    payloads = [c.get("text", "") or c.get("caption", "") for c in ctx.bot.calls]
    assert any("moderation draft" in t for t in texts)
    assert any("EN Digest" in t for t in payloads)
    assert any("RU Digest" in t for t in payloads)

    # Second run in the same day should be skipped by runtime-state guard.
    asyncio.run(bot.job_digest_weekly_moderation(ctx))
    assert len(ctx.bot.calls) == first_calls


def test_job_digest_weekly_channel_disabled_skips(monkeypatch):
    class _SundayDatetime(_Datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 2, 22, 10, 0, tzinfo=tz)

    async def _fake_run_blocking(func, /, *args, **kwargs):
        raise AssertionError("run_blocking should not be called when channel digest is disabled")

    monkeypatch.setattr(bot, "datetime", _SundayDatetime)
    monkeypatch.setattr(bot, "DIGEST_WEEKLY_CHANNEL_ENABLED", False)
    monkeypatch.setattr(bot, "_run_blocking", _fake_run_blocking)

    ctx = _FakeDmContext()
    asyncio.run(bot.job_digest_weekly(ctx))
    assert ctx.bot.calls == []


def test_job_digest_weekly_channel_uses_editorial_builder(monkeypatch):
    class _SundayDatetime(_Datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 3, 8, 11, 0, tzinfo=tz)

    calls = []

    async def _fake_collect(_days):
        return ([{"x": 1}], [{"x": 1}], "telethon")

    async def _fake_run_blocking(func, /, *args, **kwargs):
        calls.append(func)
        if func is bot.build_digest_categorized_editorial:
            return ("<b>Editorial EN</b>", "<b>Editorial RU</b>")
        return None

    monkeypatch.setattr(bot, "datetime", _SundayDatetime)
    monkeypatch.setattr(bot, "DIGEST_WEEKLY_CHANNEL_ENABLED", True)
    monkeypatch.setattr(bot, "READY_CHAT_ID", "123")
    monkeypatch.setattr(bot, "READY_CHAT_ID_RU", "456")
    monkeypatch.setattr(bot, "_collect_digest_posts", _fake_collect)
    monkeypatch.setattr(bot, "_run_blocking", _fake_run_blocking)

    ctx = _FakeDmContext()
    asyncio.run(bot.job_digest_weekly(ctx))

    assert bot.build_digest_categorized_editorial in calls
    payloads = [c.get("text", "") or c.get("caption", "") for c in ctx.bot.calls]
    assert any("Editorial EN" in t for t in payloads)
    assert any("Editorial RU" in t for t in payloads)


def test_job_digest_weekly_channel_falls_back_to_legacy_builder(monkeypatch):
    class _SundayDatetime(_Datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 3, 8, 11, 0, tzinfo=tz)

    calls = []

    async def _fake_collect(_days):
        return ([{"x": 1}], [{"x": 1}], "telethon")

    async def _fake_run_blocking(func, /, *args, **kwargs):
        calls.append(func)
        if func is bot.build_digest_categorized_editorial:
            raise RuntimeError("editorial failed")
        if func is bot.build_digest_categorized:
            return ("<b>Legacy EN</b>", "<b>Legacy RU</b>")
        return None

    monkeypatch.setattr(bot, "datetime", _SundayDatetime)
    monkeypatch.setattr(bot, "DIGEST_WEEKLY_CHANNEL_ENABLED", True)
    monkeypatch.setattr(bot, "READY_CHAT_ID", "123")
    monkeypatch.setattr(bot, "READY_CHAT_ID_RU", "456")
    monkeypatch.setattr(bot, "_collect_digest_posts", _fake_collect)
    monkeypatch.setattr(bot, "_run_blocking", _fake_run_blocking)

    ctx = _FakeDmContext()
    asyncio.run(bot.job_digest_weekly(ctx))

    assert bot.build_digest_categorized_editorial in calls
    assert bot.build_digest_categorized in calls
    payloads = [c.get("text", "") or c.get("caption", "") for c in ctx.bot.calls]
    assert any("Legacy EN" in t for t in payloads)
    assert any("Legacy RU" in t for t in payloads)


def test_collect_digest_posts_prefers_telethon(monkeypatch):
    async def _fake_fetch(*, days, chat_id, chat_username="", max_messages=1500):
        if str(chat_id) == str(bot.READY_CHAT_ID):
            return [
                {
                    "chat_id": int(chat_id),
                    "one_liner": "OpenAI launched shared feature",
                    "link": "https://example.com/shared",
                    "source_link": "https://example.com/shared",
                    "post_url": "https://t.me/feedrelay/701",
                    "message_id": 701,
                    "published_at": 1.0,
                    "chat_username": "feedrelay",
                }
            ]
        if str(chat_id) == str(bot.READY_CHAT_ID_RU):
            return [
                {
                    "chat_id": int(chat_id),
                    "one_liner": "OpenAI запустила общую функцию",
                    "link": "https://example.com/shared",
                    "source_link": "https://example.com/shared",
                    "post_url": "https://t.me/feedrelayru/702",
                    "message_id": 702,
                    "published_at": 1.0,
                    "chat_username": "feedrelayru",
                }
            ]
        return []

    async def _fake_run_blocking(func, /, *args, **kwargs):
        if func is bot.get_published_posts_since:
            return []
        return None

    monkeypatch.setattr(bot, "_fetch_digest_channel_posts_via_telethon", _fake_fetch)
    monkeypatch.setattr(bot, "_run_blocking", _fake_run_blocking)
    posts_en, posts_ru, source = asyncio.run(bot._collect_digest_posts(7))
    assert source == "telethon"
    assert len(posts_en) == 1
    assert len(posts_ru) == 1


def test_collect_digest_posts_repairs_ru_telegraph_link_from_en_pair(monkeypatch):
    async def _fake_fetch(*, days, chat_id, chat_username="", max_messages=1500):
        if str(chat_id) == str(bot.READY_CHAT_ID):
            return [
                {
                    "chat_id": int(chat_id),
                    "one_liner": "OpenAI launched shared feature",
                    "link": "https://example.com/shared",
                    "source_link": "https://example.com/shared",
                    "post_url": "https://t.me/feedrelay/701",
                    "message_id": 701,
                    "published_at": 1000.0,
                    "chat_username": "feedrelay",
                }
            ]
        if str(chat_id) == str(bot.READY_CHAT_ID_RU):
            return [
                {
                    "chat_id": int(chat_id),
                    "one_liner": "OpenAI запустила общую функцию",
                    "link": "https://telegra.ph/shared-feature-03-08",
                    "source_link": "https://telegra.ph/shared-feature-03-08",
                    "post_url": "https://t.me/feedrelayru/702",
                    "message_id": 702,
                    "published_at": 1000.4,
                    "chat_username": "feedrelayru",
                }
            ]
        return []

    async def _fake_run_blocking(func, /, *args, **kwargs):
        if func is bot.get_published_posts_since:
            return []
        if func is bot.get_event_audit_since:
            return []
        return None

    monkeypatch.setattr(bot, "_fetch_digest_channel_posts_via_telethon", _fake_fetch)
    monkeypatch.setattr(bot, "_run_blocking", _fake_run_blocking)

    posts_en, posts_ru, source = asyncio.run(bot._collect_digest_posts(7))
    assert source == "telethon"
    assert posts_en[0]["source_link"] == "https://example.com/shared"
    assert posts_ru[0]["source_link"] == "https://example.com/shared"


def test_collect_digest_posts_repairs_placeholder_link_from_published_audit(monkeypatch):
    async def _fake_fetch(*, days, chat_id, chat_username="", max_messages=1500):
        if str(chat_id) == str(bot.READY_CHAT_ID_RU):
            return [
                {
                    "chat_id": int(chat_id),
                    "one_liner": "Anthropic запустила новую функцию",
                    "link": "https://telegra.ph/anthropic-feature-03-08",
                    "source_link": "https://telegra.ph/anthropic-feature-03-08",
                    "post_url": "https://t.me/feedrelayru/702",
                    "message_id": 702,
                    "published_at": 1000.0,
                    "chat_username": "feedrelayru",
                }
            ]
        return []

    async def _fake_run_blocking(func, /, *args, **kwargs):
        if func is bot.get_published_posts_since:
            return []
        if func is bot.get_event_audit_since:
            return [{"ts": 1001.2, "link": "https://example.com/original"}]
        return None

    monkeypatch.setattr(bot, "_fetch_digest_channel_posts_via_telethon", _fake_fetch)
    monkeypatch.setattr(bot, "_run_blocking", _fake_run_blocking)

    posts_en, posts_ru, source = asyncio.run(bot._collect_digest_posts(7))
    assert source == "telethon"
    assert posts_en == []
    assert posts_ru[0]["source_link"] == "https://example.com/original"


def test_job_digest_weekly_dm_admins_skips_moderation_chat_target(monkeypatch):
    class _SundayDatetime(_Datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 3, 8, 0, 30, tzinfo=tz)

    async def _fake_collect(days):
        return ([{"x": 1}], [{"x": 1}], "telethon")

    async def _fake_run_blocking(func, /, *args, **kwargs):
        if func is bot.build_digest_categorized_editorial:
            return ("<b>EN Digest</b>", "<b>RU Digest</b>")
        return None

    monkeypatch.setattr(bot, "datetime", _SundayDatetime)
    monkeypatch.setattr(bot, "DIGEST_WEEKLY_DM_ENABLED", True)
    monkeypatch.setattr(bot, "DIGEST_WEEKLY_MODERATION_ENABLED", True)
    monkeypatch.setattr(bot, "DIGEST_WEEKLY_MODERATION_CHAT_ID", "123456789")
    monkeypatch.setattr(bot, "ADMIN_IDS", [123456789, 987654321])
    monkeypatch.setattr(bot, "_collect_digest_posts", _fake_collect)
    monkeypatch.setattr(bot, "_run_blocking", _fake_run_blocking)

    ctx = _FakeDmContext()
    asyncio.run(bot.job_digest_weekly_dm_admins(ctx))

    target_chat_ids = {call["chat_id"] for call in ctx.bot.calls}
    assert target_chat_ids == {987654321}


def test_render_digest_from_events_respects_compact_category_cap():
    events = []
    for idx in range(6):
        url = f"https://example.com/openai-{idx}"
        events.append(
            {
                "event_id": f"evt:{idx}",
                "category": "OpenAI",
                "impact_score": float(100 - idx),
                "order_idx": idx,
                "en_post": {
                    "one_liner": f"OpenAI launched feature number {idx}",
                    "source_link": url,
                    "post_url": f"https://t.me/feedrelay/{700 + idx}",
                },
                "ru_post": {
                    "one_liner": f"OpenAI запустила функцию номер {idx}",
                    "source_link": url,
                    "post_url": f"https://t.me/feedrelayru/{800 + idx}",
                },
            }
        )

    text = llm_digest._render_digest_from_events(events, 7, "en", max_clause_chars=72)
    openai_line = next(line for line in text.splitlines() if "<b>OpenAI:</b>" in line)
    assert openai_line.count('https://t.me/feedrelay/') <= llm_digest.DIGEST_COMPACT_MAX_EVENTS_PER_SECTION


def test_fit_clause_words_trims_ru_dangling_conjunction():
    clause = "получила обязательства от более чем дюжины глобальных операторов и"
    assert llm_digest._fit_clause_words(clause, "ru", 110) == "получила обязательства от более чем дюжины глобальных операторов"


def test_compact_clause_text_strips_openclaw_publisher_prefix():
    raw = "Компания Every выпустила подробное руководство для начинающих по OpenClaw, подчеркивая его влияние."
    clause = llm_digest._compact_clause_text(raw, "OpenClaw", "ru", max_chars=110)
    assert clause.startswith("выпустила подробное руководство")
    assert "Every" not in clause


def test_compact_clause_text_strips_leading_ru_while_prefix():
    raw = "В то время как Google запустила предварительную версию Gemini 3."
    clause = llm_digest._compact_clause_text(raw, "Gemini", "ru", max_chars=110)
    assert clause.startswith("Google запустила")
    assert "В то время как" not in clause


def test_strip_leading_clause_bridge_removes_ru_while_prefix():
    clause = llm_digest._strip_leading_clause_bridge(
        "в то время как Google запустила предварительную версию Gemini 3.1 Flash Lite",
        "ru",
    )
    assert clause.startswith("Google запустила")
    assert "в то время как" not in clause.lower()


def test_digest_clause_has_forbidden_tail_on_ru_infinitive():
    assert llm_digest._digest_clause_has_forbidden_tail("объявил о планах оспорить", "ru") is True


def test_fit_clause_words_trims_ru_dangling_reflexive_tail():
    clause = "создает новую организацию по прикладному ИИ в своем"
    assert llm_digest._fit_clause_words(clause, "ru", 110) == "создает новую организацию по прикладному ИИ"


def test_digest_clause_has_forbidden_tail_on_ru_gerund():
    assert llm_digest._digest_clause_has_forbidden_tail("Mozilla устранила 22 уязвимости, демонстрируя", "ru") is True


def test_fit_clause_words_trims_ru_incomplete_valuation_tail():
    clause = "собирает 70 миллионов долларов при оценке в 700"
    assert llm_digest._fit_clause_words(clause, "ru", 110) == "собирает 70 миллионов долларов"


def test_fit_clause_words_trims_ru_incomplete_numeric_tail():
    clause = "Gemini 3 Pro от Google следует за ним с 2"
    assert llm_digest._fit_clause_words(clause, "ru", 110) == "Gemini 3 Pro от Google следует за ним"


def test_fit_clause_words_trims_ru_preposition_noun_tail():
    clause = "Mozilla устранила 22 уязвимости безопасности, выявленные ИИ компании Anthropic, демонстрируя эффективность технологии в повышении"
    assert llm_digest._fit_clause_words(clause, "ru", 110) == "Mozilla устранила 22 уязвимости безопасности, выявленные ИИ компании Anthropic, демонстрируя эффективность технологии"


def test_fit_canonical_events_prefers_dropping_low_impact_before_tiny_clause_caps(monkeypatch):
    monkeypatch.setattr(llm_digest, "DIGEST_MAX_VISIBLE_CHARS", 256)
    monkeypatch.setattr(llm_digest, "DIGEST_MAX_POST_CHARS", 256)

    def _fake_filter(events, max_clause_chars):
        return list(events), 0

    def _fake_render(events, days, lang, max_clause_chars):
        count = len(events)
        if count >= 3:
            size = 270 if max_clause_chars == 110 else 260
        elif count == 2:
            size = 210 if max_clause_chars == 110 else 205
        else:
            size = 120
        return f"L{max_clause_chars}-N{count}-" + ("x" * size)

    monkeypatch.setattr(llm_digest, "_filter_events_by_clause_quality", _fake_filter)
    monkeypatch.setattr(llm_digest, "_render_digest_from_events", _fake_render)
    monkeypatch.setattr(llm_digest, "_drop_candidate_index", lambda events, strategy, protected_categories: len(events) - 1)

    final_events, dropped, en_text, ru_text = llm_digest._fit_canonical_events_to_visible_limit(
        [{"id": 1}, {"id": 2}, {"id": 3}],
        days=7,
    )

    assert len(final_events) == 2
    assert dropped["overflow_impact"] == 1
    assert en_text.startswith("L110-N2-")
    assert ru_text.startswith("L110-N2-")


def test_select_top_story_events_prefers_global_score_before_category_packing(monkeypatch):
    monkeypatch.setattr(llm_digest, "DIGEST_EN_RU_PARITY_ENABLED", False)
    events = [
        {
            "event_id": "evt:1",
            "category": "OpenAI",
            "content_category": "release",
            "impact_score": 15.0,
            "order_idx": 0,
            "en_post": {"one_liner": "OpenAI released frontier model"},
            "ru_post": {"one_liner": "OpenAI выпустила frontier-модель"},
        },
        {
            "event_id": "evt:2",
            "category": "Other",
            "content_category": "other",
            "impact_score": 6.0,
            "order_idx": 1,
            "en_post": {"one_liner": "Small ecosystem note"},
            "ru_post": {"one_liner": "Мелкая заметка экосистемы"},
        },
        {
            "event_id": "evt:3",
            "category": "OpenAI",
            "content_category": "investment",
            "impact_score": 14.0,
            "order_idx": 2,
            "en_post": {"one_liner": "OpenAI raised $10 billion"},
            "ru_post": {"one_liner": "OpenAI привлекла $10 млрд"},
        },
    ]

    selected, stats = llm_digest._select_top_story_events(events, max_items=2)

    assert [row["event_id"] for row in selected] == ["evt:1", "evt:3"]
    assert stats["top_story_events"] == 2


def test_job_channel_history_sync_imports_new_posts_and_updates_cursors(monkeypatch):
    monkeypatch.setattr(bot, "READY_CHAT_ID", "-100111")
    monkeypatch.setattr(bot, "READY_CHAT_ID_RU", "-100222")
    monkeypatch.setattr(bot, "GITHUB_READY_CHAT_ID", "-100999")
    monkeypatch.setattr(bot, "GITHUB_READY_CHAT_ID_RU", "")
    monkeypatch.setattr(bot, "GITHUB_AWESOME_READY_CHAT_ID", "")

    async def _fake_fetch(*, days, chat_id, chat_username="", max_messages=1500):
        mapping = {
            "-100111": [
                {
                    "chat_id": -100111,
                    "one_liner": "EN sync item",
                    "link": "https://example.com/en",
                    "post_url": "https://t.me/feedrelay/701",
                    "message_id": 701,
                    "published_at": 1001.0,
                    "chat_username": "feedrelay",
                }
            ],
            "-100222": [
                {
                    "chat_id": -100222,
                    "one_liner": "RU sync item",
                    "link": "https://example.com/ru",
                    "post_url": "https://t.me/feedrelayru/702",
                    "message_id": 702,
                    "published_at": 1002.0,
                    "chat_username": "feedrelayru",
                }
            ],
            "-100999": [
                {
                    "chat_id": -100999,
                    "one_liner": "GH sync item",
                    "link": "https://example.com/gh",
                    "post_url": "https://t.me/aireleases/703",
                    "message_id": 703,
                    "published_at": 1003.0,
                    "chat_username": "aireleases",
                }
            ],
        }
        return list(mapping.get(str(chat_id), []))

    cursors = {}
    saved = []

    def _fake_get_cursor(chat_id):
        return 0

    def _fake_set_cursor(chat_id, message_id, synced_at=None):
        cursors[int(chat_id)] = int(message_id)

    def _fake_save_channel_post(chat_id, one_liner, link, published_at, message_id=None, chat_username="", post_url=""):
        saved.append(
            {
                "chat_id": int(chat_id),
                "one_liner": one_liner,
                "link": link,
                "published_at": published_at,
                "message_id": message_id,
                "chat_username": chat_username,
                "post_url": post_url,
            }
        )

    async def _fake_run_blocking(func, /, *args, **kwargs):
        return func(*args, **kwargs)

    monkeypatch.setattr(bot, "_fetch_digest_channel_posts_via_telethon", _fake_fetch)
    monkeypatch.setattr(bot, "get_channel_sync_cursor", _fake_get_cursor)
    monkeypatch.setattr(bot, "set_channel_sync_cursor", _fake_set_cursor)
    monkeypatch.setattr(bot, "save_channel_post", _fake_save_channel_post)
    monkeypatch.setattr(bot, "_run_blocking", _fake_run_blocking)

    ctx = type("Ctx", (), {"job": type("Job", (), {"data": {"days": 7, "max_messages": 50}})()})()
    asyncio.run(bot.job_channel_history_sync(ctx))

    assert len(saved) == 3
    assert {row["chat_id"] for row in saved} == {-100111, -100222, -100999}
    assert cursors == {-100111: 701, -100222: 702, -100999: 703}


class _PhotoTestBot:
    def __init__(self):
        self.calls = []

    async def send_photo(self, **kwargs):
        self.calls.append({"kind": "photo", **dict(kwargs)})
        return True

    async def send_message(self, **kwargs):
        self.calls.append({"kind": "message", **dict(kwargs)})
        return True


class _PhotoTestContext:
    def __init__(self):
        self.bot = _PhotoTestBot()


def test_send_digest_with_image_caption_when_text_short(monkeypatch):
    monkeypatch.setattr(bot, "DIGEST_IMAGE_EN", "https://example.com/en.png")
    monkeypatch.setattr(bot, "DIGEST_IMAGE_RU", "https://example.com/ru.png")
    ctx = _PhotoTestContext()
    asyncio.run(bot._send_digest_with_image(ctx, 123, "<b>Weekly digest</b>", lang="en"))
    assert len(ctx.bot.calls) == 1
    call = ctx.bot.calls[0]
    assert call.get("kind") == "photo"
    assert call.get("photo") == "https://example.com/en.png"
    assert call.get("caption") == "<b>Weekly digest</b>"
    assert call.get("parse_mode") == "HTML"


def test_send_digest_with_image_splits_when_text_long(monkeypatch):
    monkeypatch.setattr(bot, "DIGEST_IMAGE_EN", "https://example.com/en.png")
    ctx = _PhotoTestContext()
    long_text = "A" * 1400
    asyncio.run(bot._send_digest_with_image(ctx, 123, long_text, lang="en"))
    assert len(ctx.bot.calls) == 2
    assert ctx.bot.calls[0].get("kind") == "photo"
    assert ctx.bot.calls[0].get("caption") is None
    assert ctx.bot.calls[1].get("kind") == "message"
    assert ctx.bot.calls[1].get("text") == long_text
