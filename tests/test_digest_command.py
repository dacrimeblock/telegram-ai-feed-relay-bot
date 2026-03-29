# -*- coding: utf-8 -*-
import asyncio
from types import SimpleNamespace

import commands.digest as digest_cmd
from commands.digest import _format_digest_preview_stats


def test_format_digest_preview_stats_distinguishes_compression_from_pipeline_loss():
    en_text = (
        '▪️ <b>OpenAI:</b> <a href="https://t.me/feedrelay/1">launched</a> Atlas workflow builder\n'
        '▪️ <b>Anthropic:</b> <a href="https://t.me/feedrelay/2">introduced</a> Beacon review agent'
    )
    ru_text = (
        '▪️ <b>OpenAI:</b> <a href="https://t.me/feedrelayru/1">запустила</a> Atlas workflow builder\n'
        '▪️ <b>Anthropic:</b> <a href="https://t.me/feedrelayru/2">представила</a> Beacon review-агента'
    )
    pipe = {
        "raw_en": 251,
        "raw_ru": 252,
        "usable_en": 249,
        "usable_ru": 250,
        "rejected_en": 2,
        "rejected_ru": 2,
        "deduped_exact_en": 0,
        "deduped_exact_ru": 0,
        "canonical_before_semantic": 255,
        "canonical_after_semantic": 247,
        "canonical": 247,
        "deduped_semantic": 8,
        "top_story_events": 28,
        "final_events": 28,
        "dropped_overflow": 0,
        "dropped_bad_clause": 0,
        "drop_reasons": {
            "overflow_impact": 0,
            "bad_clause": 0,
        },
    }

    text = _format_digest_preview_stats(251, 252, en_text, ru_text, pipe)

    assert "Digest output:" in text
    assert "Editorial compression EN/RU:" in text
    assert "Selected digest events: 28/247 canonical" in text
    assert "loss" not in text.lower()


def test_format_digest_preview_stats_shows_editorial_sections_and_omitted():
    en_text = '▪️ <b>Top stories:</b> <a href="https://t.me/feedrelay/1">released</a> GPT-5.4'
    ru_text = '▪️ <b>Главное:</b> <a href="https://t.me/feedrelayru/1">выпустила</a> GPT-5.4'
    pipe = {
        "render_mode": "editorial",
        "raw_en": 253,
        "raw_ru": 253,
        "usable_en": 252,
        "usable_ru": 252,
        "rejected_en": 1,
        "rejected_ru": 1,
        "deduped_exact_en": 0,
        "deduped_exact_ru": 0,
        "canonical_before_semantic": 257,
        "canonical_after_semantic": 249,
        "canonical": 249,
        "deduped_semantic": 8,
        "final_events": 14,
        "editorial_candidate_events": 120,
        "editorial_candidate_paired": 118,
        "editorial_candidate_single_lane": 2,
        "editorial_section_count_en": 5,
        "editorial_section_count_ru": 5,
        "editorial_section_counts": {
            "top_stories": 3,
            "releases_launches": 4,
            "research_benchmarks": 2,
            "policy_security": 2,
            "market_deals": 3,
        },
        "drop_reasons": {
            "overflow_impact": 0,
            "bad_clause": 0,
        },
        "editorial_omitted_candidates": [
            {"actor": "Apple", "score": 6.2, "text": "Apple introduced its cheapest MacBook."},
        ],
    }

    text = _format_digest_preview_stats(253, 253, en_text, ru_text, pipe)

    assert "Editorial candidates: 120/249 canonical" in text
    assert "Section counts: top=3, releases=4, research=2, policy=2, market=3" in text
    assert "Strong omitted candidates:" in text
    assert "Apple (6.2): Apple introduced its cheapest MacBook." in text


class _DummyMessage:
    def __init__(self, chat_id=777):
        self.chat_id = chat_id
        self.replies = []

    async def reply_text(self, text, **kwargs):
        self.replies.append((text, kwargs))
        return SimpleNamespace(message_id=len(self.replies))


class _DummyUpdate:
    def __init__(self, user_id=777, chat_id=777):
        self.message = _DummyMessage(chat_id=chat_id)
        self.effective_user = SimpleNamespace(id=user_id)
        self.effective_chat = SimpleNamespace(id=chat_id)


class _DummyBot:
    def __init__(self):
        self.messages = []

    async def send_message(self, **kwargs):
        self.messages.append(dict(kwargs))
        return SimpleNamespace(message_id=len(self.messages))


class _DummyContext:
    def __init__(self, args=None):
        self.args = list(args or [])
        self.bot = _DummyBot()


def test_cmd_digest_preview_uses_editorial_builder(monkeypatch):
    calls = []

    async def _fake_collect(_days):
        return ([{"one_liner": "EN"}], [{"one_liner": "RU"}], "telethon")

    async def _fake_run_blocking(func, /, *args, **kwargs):
        calls.append(func)
        if func is digest_cmd.build_digest_categorized_editorial:
            return ("<b>EN editorial</b>", "<b>RU editorial</b>")
        if func is digest_cmd.get_last_digest_pipeline_stats:
            return {"render_mode": "editorial", "canonical_after_semantic": 2, "final_events": 2}
        return None

    async def _fake_send_digest_with_image(context, chat_id, text, *, lang, **kwargs):
        context.bot.messages.append({"chat_id": chat_id, "text": text, "lang": lang})

    monkeypatch.setattr(digest_cmd, "_is_admin", lambda _uid: True)
    monkeypatch.setattr(digest_cmd, "_collect_digest_posts", _fake_collect)
    monkeypatch.setattr(digest_cmd, "_run_blocking", _fake_run_blocking)
    monkeypatch.setattr(digest_cmd, "_send_digest_with_image", _fake_send_digest_with_image)

    update = _DummyUpdate()
    context = _DummyContext(args=["7"])
    asyncio.run(digest_cmd.cmd_digest_preview(update, context))

    assert digest_cmd.build_digest_categorized_editorial in calls
    assert digest_cmd.build_digest_categorized not in calls
    assert any("EN editorial" in (m.get("text") or "") for m in context.bot.messages)
    assert any("RU editorial" in (m.get("text") or "") for m in context.bot.messages)


def test_cmd_digest_publish_uses_editorial_builder(monkeypatch):
    calls = []

    async def _fake_collect(_days):
        return ([{"one_liner": "EN"}], [{"one_liner": "RU"}], "telethon")

    async def _fake_run_blocking(func, /, *args, **kwargs):
        calls.append(func)
        if func is digest_cmd.build_digest_categorized_editorial:
            return ("<b>EN editorial</b>", "<b>RU editorial</b>")
        return None

    async def _fake_send_digest_with_image(context, chat_id, text, *, lang, **kwargs):
        context.bot.messages.append({"chat_id": chat_id, "text": text, "lang": lang})

    monkeypatch.setattr(digest_cmd, "_is_admin", lambda _uid: True)
    monkeypatch.setattr(digest_cmd, "READY_CHAT_ID", "123")
    monkeypatch.setattr(digest_cmd, "READY_CHAT_ID_RU", "456")
    monkeypatch.setattr(digest_cmd, "_collect_digest_posts", _fake_collect)
    monkeypatch.setattr(digest_cmd, "_run_blocking", _fake_run_blocking)
    monkeypatch.setattr(digest_cmd, "_send_digest_with_image", _fake_send_digest_with_image)

    update = _DummyUpdate()
    context = _DummyContext(args=["7"])
    asyncio.run(digest_cmd.cmd_digest_publish(update, context))

    assert digest_cmd.build_digest_categorized_editorial in calls
    assert digest_cmd.build_digest_categorized not in calls
    assert any("EN editorial" in (m.get("text") or "") for m in context.bot.messages)
    assert any("RU editorial" in (m.get("text") or "") for m in context.bot.messages)
