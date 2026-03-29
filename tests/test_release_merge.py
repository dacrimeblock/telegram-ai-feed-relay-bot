# -*- coding: utf-8 -*-
import asyncio
import time
from types import SimpleNamespace

import bot
from rss import RssItem


class _EditFallbackBot:
    def __init__(self):
        self.replies = []

    async def edit_message_text(self, **_kwargs):
        raise RuntimeError("edit failed")

    async def edit_message_caption(self, **_kwargs):
        raise RuntimeError("edit failed")

    async def send_message(self, **kwargs):
        self.replies.append(kwargs)


def test_edit_or_reply_release_post_fallback_reply():
    ctx = SimpleNamespace(bot=_EditFallbackBot())

    ok = asyncio.run(
        bot._edit_or_reply_release_post(
            context=ctx,
            post_ref={"chat_id": -100123, "message_id": 77, "edit_kind": "text"},
            text="new text",
            entities=[],
            fallback_reply_text="update reply",
        )
    )

    assert ok is True
    assert len(ctx.bot.replies) == 1
    assert ctx.bot.replies[0]["reply_to_message_id"] == 77


def test_build_ready_texts_adds_inline_version_links():
    _one_en, _one_ru, _ready_en, entities_en, _ready_ru, entities_ru = asyncio.run(
        bot._build_ready_texts(
            title="Copilot update",
            link="https://example.com/v2",
            description="",
            article_text="",
            one_liner_en="Copilot CLI released v2.0; Versions: v1.0, v2.0",
            one_liner_ru="Copilot CLI выпустил v2.0; Версии: v1.0, v2.0",
            extra_links_en=[("v1.0", "https://example.com/v1"), ("v2.0", "https://example.com/v2")],
            extra_links_ru=[("v1.0", "https://example.com/v1"), ("v2.0", "https://example.com/v2")],
        )
    )

    en_urls = sorted({getattr(e, "url", "") for e in entities_en if getattr(e, "type", "") == "text_link"})
    ru_urls = sorted({getattr(e, "url", "") for e in entities_ru if getattr(e, "type", "") == "text_link"})
    assert en_urls == ["https://example.com/v1", "https://example.com/v2"]
    assert ru_urls == ["https://example.com/v1", "https://example.com/v2"]


def test_merge_release_update_if_possible_edits_existing(monkeypatch):
    item = RssItem(
        title="OpenClaw v2026.2.21-beta.1 docs spellcheck update",
        link="https://example.com/release/beta",
        pub_date="2026-02-22T12:00:00+00:00",
        description="Removed docs spellcheck step in CI",
        dedupe_key="release-beta",
        callback_key="cb-release-beta",
        feed_url=bot.RSS_URL,
    )

    existing = {
        "group_key": "openclaw:2026.2.21",
        "created_at": 1.0,
        "last_updated_at": 2.0,
        "main_link": "https://example.com/release/main",
        "one_liner_en": "OpenClaw released v2026.2.21 with routing and security updates",
        "one_liner_ru": "OpenClaw выпустил v2026.2.21 с улучшениями маршрутизации и безопасности",
        "en_chat_id": -1001,
        "en_message_id": 101,
        "en_edit_kind": "text",
        "ru_chat_id": -1002,
        "ru_message_id": 202,
        "ru_edit_kind": "text",
    }
    saved = {}
    edits = []

    async def fake_run_blocking(func, /, *args, **kwargs):
        return func(*args, **kwargs)

    async def fake_build_ready_texts(**kwargs):
        return (
            kwargs["one_liner_en"],
            kwargs["one_liner_ru"],
            f"EN::{kwargs['one_liner_en']}",
            [],
            f"RU::{kwargs['one_liner_ru']}",
            [],
        )

    async def fake_edit_or_reply(*_args, **kwargs):
        edits.append(kwargs)
        return True

    monkeypatch.setattr(bot, "RELEASE_CURATION_ENABLED", True)
    monkeypatch.setattr(bot, "RELEASEBOT_ENABLED", True)
    monkeypatch.setattr(bot, "READY_CHAT_ID_RU", "-1002")
    monkeypatch.setattr(bot, "_run_blocking", fake_run_blocking)
    monkeypatch.setattr(bot, "get_release_merge_post", lambda *_args, **_kwargs: dict(existing))
    monkeypatch.setattr(bot, "save_release_merge_post", lambda group, payload: saved.update({"group": group, "payload": payload}))
    monkeypatch.setattr(bot, "remove_release_merge_post", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(bot, "fetch_article_text", lambda *_args, **_kwargs: "article")
    monkeypatch.setattr(bot, "generate_oneliner", lambda *_args, **_kwargs: "beta build removed docs spellcheck step")
    monkeypatch.setattr(bot, "generate_oneliner_ru_strict", lambda *_args, **_kwargs: "бета-сборка убрала шаг проверки орфографии документации")
    monkeypatch.setattr(bot, "_build_ready_texts", fake_build_ready_texts)
    monkeypatch.setattr(bot, "_edit_or_reply_release_post", fake_edit_or_reply)

    merged = asyncio.run(
        bot._merge_release_update_if_possible(
            context=SimpleNamespace(bot=object()),
            item=item,
            model_id="openclaw",
            source="auto",
        )
    )

    assert merged is True
    assert len(edits) == 2  # EN + RU
    assert saved["group"] in {"openclaw:2026.2.21", "openclaw:burst"}
    assert "beta build removed docs spellcheck step" in saved["payload"]["one_liner_en"]
    assert "бета-сборка" in saved["payload"]["one_liner_ru"]


def test_merge_release_update_if_possible_burst_merges_non_micro(monkeypatch):
    item = RssItem(
        title="Copilot CLI v2.0 introduced show_file and improved navigation",
        link="https://example.com/v2",
        pub_date="2026-02-24T20:03:00+00:00",
        description="Introduced show_file and local path support.",
        dedupe_key="copilot-v2",
        callback_key="cb-copilot-v2",
        feed_url=bot.RSS_URL,
    )
    existing = {
        "group_key": "copilot-cli:burst",
        "created_at": time.time() - 120.0,
        "last_updated_at": time.time() - 30.0,
        "main_link": "https://example.com/v1",
        "latest_pub_ts": time.time() - 120.0,
        "one_liner_en": "Copilot CLI released v1.0 with show_file support",
        "one_liner_ru": "Copilot CLI выпустил v1.0 с поддержкой show_file",
        "version_links": [{"version": "v1.0", "url": "https://example.com/v1", "ts": time.time() - 120.0}],
        "en_chat_id": -1001,
        "en_message_id": 901,
        "en_edit_kind": "text",
        "ru_chat_id": 0,
        "ru_message_id": 0,
        "ru_edit_kind": "text",
    }
    saved_calls = []
    edit_calls = []
    build_calls = []

    async def fake_run_blocking(func, /, *args, **kwargs):
        return func(*args, **kwargs)

    def fake_get_release_merge_post(group_key, *_args, **_kwargs):
        if str(group_key).endswith(":burst"):
            return dict(existing)
        return None

    async def fake_build_ready_texts(**kwargs):
        build_calls.append(kwargs)
        return (
            kwargs["one_liner_en"],
            kwargs["one_liner_ru"],
            f"EN::{kwargs['one_liner_en']}",
            [],
            f"RU::{kwargs['one_liner_ru']}",
            [],
        )

    async def fake_edit_or_reply(*_args, **kwargs):
        edit_calls.append(kwargs)
        return True

    monkeypatch.setattr(bot, "RELEASE_CURATION_ENABLED", True)
    monkeypatch.setattr(bot, "RELEASEBOT_ENABLED", True)
    monkeypatch.setattr(bot, "RELEASE_CURATION_BURST_WINDOW_MINUTES", 3)
    monkeypatch.setattr(bot, "READY_CHAT_ID_RU", "")
    monkeypatch.setattr(bot, "_run_blocking", fake_run_blocking)
    monkeypatch.setattr(bot, "get_release_merge_post", fake_get_release_merge_post)
    monkeypatch.setattr(
        bot,
        "save_release_merge_post",
        lambda group, payload: saved_calls.append((group, dict(payload))),
    )
    monkeypatch.setattr(bot, "remove_release_merge_post", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(bot, "fetch_article_text", lambda *_args, **_kwargs: "article")
    monkeypatch.setattr(
        bot,
        "generate_oneliner",
        lambda *_args, **_kwargs: "Copilot CLI released v2.0 with local path support",
    )
    monkeypatch.setattr(
        bot,
        "generate_oneliner_ru_strict",
        lambda *_args, **_kwargs: "Copilot CLI выпустил v2.0 с поддержкой локальных путей",
    )
    monkeypatch.setattr(bot, "_build_ready_texts", fake_build_ready_texts)
    monkeypatch.setattr(bot, "_edit_or_reply_release_post", fake_edit_or_reply)

    merged = asyncio.run(
        bot._merge_release_update_if_possible(
            context=SimpleNamespace(bot=object()),
            item=item,
            model_id="openai",
            source="auto",
        )
    )

    assert merged is True
    assert len(edit_calls) == 1
    assert build_calls
    last_build = build_calls[-1]
    assert ("v1.0", "https://example.com/v1") in last_build["extra_links_en"]
    assert ("v2.0", "https://example.com/v2") in last_build["extra_links_en"]
    saved_payloads = [payload for _group, payload in saved_calls]
    assert saved_payloads
    assert any(str(group).endswith(":burst") for group, _payload in saved_calls)
    assert any("Versions: v1.0, v2.0" in p.get("one_liner_en", "") for p in saved_payloads)
    assert any(p.get("main_link") == "https://example.com/v2" for p in saved_payloads)
