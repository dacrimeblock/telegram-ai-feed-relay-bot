# -*- coding: utf-8 -*-
import asyncio

import bot


def test_job_pipeline_watchdog_sends_alert_for_stale_ingest_and_publish_silence(monkeypatch):
    state = {"sent": [], "saved": []}
    now = 2_000_000.0
    ingest_status = {
        "rssapp": {
            "updated_at": now - 7200,
            "last_success": now - 7200,
            "last_error": "timeout>60s",
            "last_duration_ms": 60000,
            "item_count": 10,
            "head_pub_ts": now - 600,
            "cache_age_s": 7200,
            "cache_stale": True,
        },
        "github": {
            "updated_at": now - 60,
            "last_success": now - 60,
            "last_error": "",
            "last_duration_ms": 1000,
            "item_count": 5,
            "head_pub_ts": now - 300,
            "cache_age_s": 60,
            "cache_stale": False,
        },
    }
    published_posts = [
        {
            "chat_id": -100111,
            "message_id": 500,
            "published_at": now - 7200,
            "post_url": "https://t.me/feedrelay/500",
            "link": "https://example.com/old",
        }
    ]

    class _FakeBot:
        async def send_message(self, **kwargs):
            state["sent"].append(kwargs)

    class _FakeContext:
        bot = _FakeBot()

    async def _fake_run_blocking(func, /, *args, **kwargs):
        name = getattr(func, "__name__", "")
        if name == "get_runtime_state_json":
            key = args[0] if args else ""
            if key == bot.RUNTIME_STATE_INGEST_STATUS_JSON:
                return ingest_status
            if key == bot.RUNTIME_STATE_PIPELINE_WATCHDOG_JSON:
                return {}
            return {}
        if name == "get_published_posts_since":
            return list(published_posts)
        if name == "set_runtime_state_json":
            state["saved"].append(args)
            return None
        return func(*args, **kwargs)

    monkeypatch.setattr(bot, "PIPELINE_WATCHDOG_ENABLED", True)
    monkeypatch.setattr(bot, "PIPELINE_WATCHDOG_ALERT_CHAT_ID", "12345")
    monkeypatch.setattr(bot, "PIPELINE_WATCHDOG_ALERT_COOLDOWN_MINUTES", 30)
    monkeypatch.setattr(bot, "PIPELINE_WATCHDOG_CHECK_INTERVAL_MINUTES", 5)
    monkeypatch.setattr(bot, "PIPELINE_WATCHDOG_PUBLISH_SILENCE_MINUTES", 90)
    monkeypatch.setattr(bot, "PIPELINE_WATCHDOG_INGEST_STALE_MINUTES", 45)
    monkeypatch.setattr(bot, "READY_CHAT_ID", "-100111")
    monkeypatch.setattr(bot, "READY_CHAT_ID_RU", "")
    monkeypatch.setattr(bot, "GITHUB_READY_CHAT_ID", "")
    monkeypatch.setattr(bot, "GITHUB_READY_CHAT_ID_RU", "")
    monkeypatch.setattr(bot, "GITHUB_AWESOME_READY_CHAT_ID", "")
    monkeypatch.setattr(bot.time, "time", lambda: now)
    monkeypatch.setattr(bot, "_run_blocking", _fake_run_blocking)

    asyncio.run(bot.job_pipeline_watchdog(_FakeContext()))

    assert len(state["sent"]) == 1
    text = state["sent"][0]["text"]
    assert "Pipeline Watchdog" in text
    assert "ingest <code>rssapp</code> stale" in text
    assert "publish silence <code>feedrelay</code>" in text
    assert state["saved"]
    assert state["saved"][-1][0] == bot.RUNTIME_STATE_PIPELINE_WATCHDOG_JSON


def test_job_pipeline_watchdog_skips_publish_silence_without_newer_upstream(monkeypatch):
    state = {"sent": 0}
    now = 2_000_000.0
    ingest_status = {
        "rssapp": {
            "updated_at": now - 60,
            "last_success": now - 60,
            "last_error": "",
            "last_duration_ms": 1000,
            "item_count": 10,
            "head_pub_ts": now - 8000,
            "cache_age_s": 60,
            "cache_stale": False,
        }
    }
    published_posts = [
        {
            "chat_id": -100111,
            "message_id": 500,
            "published_at": now - 7200,
            "post_url": "https://t.me/feedrelay/500",
            "link": "https://example.com/old",
        }
    ]

    class _FakeBot:
        async def send_message(self, **kwargs):
            state["sent"] += 1

    class _FakeContext:
        bot = _FakeBot()

    async def _fake_run_blocking(func, /, *args, **kwargs):
        name = getattr(func, "__name__", "")
        if name == "get_runtime_state_json":
            key = args[0] if args else ""
            if key == bot.RUNTIME_STATE_INGEST_STATUS_JSON:
                return ingest_status
            if key == bot.RUNTIME_STATE_PIPELINE_WATCHDOG_JSON:
                return {}
            return {}
        if name == "get_published_posts_since":
            return list(published_posts)
        if name == "set_runtime_state_json":
            return None
        return func(*args, **kwargs)

    monkeypatch.setattr(bot, "PIPELINE_WATCHDOG_ENABLED", True)
    monkeypatch.setattr(bot, "PIPELINE_WATCHDOG_ALERT_CHAT_ID", "12345")
    monkeypatch.setattr(bot, "PIPELINE_WATCHDOG_ALERT_COOLDOWN_MINUTES", 30)
    monkeypatch.setattr(bot, "PIPELINE_WATCHDOG_CHECK_INTERVAL_MINUTES", 5)
    monkeypatch.setattr(bot, "PIPELINE_WATCHDOG_PUBLISH_SILENCE_MINUTES", 90)
    monkeypatch.setattr(bot, "PIPELINE_WATCHDOG_INGEST_STALE_MINUTES", 45)
    monkeypatch.setattr(bot, "READY_CHAT_ID", "-100111")
    monkeypatch.setattr(bot, "READY_CHAT_ID_RU", "")
    monkeypatch.setattr(bot, "GITHUB_READY_CHAT_ID", "")
    monkeypatch.setattr(bot, "GITHUB_READY_CHAT_ID_RU", "")
    monkeypatch.setattr(bot, "GITHUB_AWESOME_READY_CHAT_ID", "")
    monkeypatch.setattr(bot.time, "time", lambda: now)
    monkeypatch.setattr(bot, "_run_blocking", _fake_run_blocking)

    asyncio.run(bot.job_pipeline_watchdog(_FakeContext()))

    assert state["sent"] == 0
