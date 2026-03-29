import asyncio
import time
from datetime import datetime, timezone
from types import SimpleNamespace

import bot


class _AlwaysFreeLock:
    def locked(self):
        return False

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False


class _AlwaysLocked:
    def locked(self):
        return True


def test_job_rss_poll_returns_early_when_lock_busy(monkeypatch):
    called = {"run_blocking": 0}

    async def fake_run_blocking(func, /, *args, **kwargs):
        called["run_blocking"] += 1
        return func(*args, **kwargs)

    monkeypatch.setattr(bot, "READY_CHAT_ID", "100")
    monkeypatch.setattr(bot, "RSS_POLL_LOCK", _AlwaysLocked())
    monkeypatch.setattr(bot, "_run_blocking", fake_run_blocking)

    asyncio.run(bot.job_rss_poll(context=object()))

    assert called["run_blocking"] == 0


def test_job_moderation_poll_uses_cache_loader_when_cache_enabled(monkeypatch):
    calls = {"cache": 0, "direct": 0}

    async def fake_run_blocking(func, /, *args, **kwargs):
        name = getattr(func, "__name__", "")
        if name == "get_runtime_state":
            return 0.0
        if name == "get_last_reddit_filter_stats":
            return {}
        return func(*args, **kwargs)

    async def fake_record_quality_count(*_args, **_kwargs):
        return None

    def fake_cache_loader(*_args, **_kwargs):
        calls["cache"] += 1
        return [], {}

    def fake_direct_loader(*_args, **_kwargs):
        calls["direct"] += 1
        return [], {}

    monkeypatch.setattr(bot, "MOD_CHAT_ID", "100")
    monkeypatch.setattr(bot, "AUTO_PUBLISH_CACHE_ENABLED", True)
    monkeypatch.setattr(bot, "MOD_POLL_LOCK", _AlwaysFreeLock())
    monkeypatch.setattr(bot, "_items_for_moderation_from_cache_with_stats", fake_cache_loader)
    monkeypatch.setattr(bot, "_items_for_moderation_with_stats", fake_direct_loader)
    monkeypatch.setattr(bot, "_record_quality_count", fake_record_quality_count)
    monkeypatch.setattr(bot, "_run_blocking", fake_run_blocking)

    asyncio.run(bot.job_moderation_poll(context=object()))

    assert calls["cache"] == 1
    assert calls["direct"] == 0


def test_job_rss_poll_calls_x_fallback_after_success(monkeypatch):
    item = bot.RssItem(
        title="OpenAI update",
        link="https://example.com/post",
        pub_date=datetime.now(timezone.utc).isoformat(),
        description="desc",
        dedupe_key="dedupe_x_fallback",
        callback_key="cb_x_fallback",
        feed_url="https://rss.app/feeds/x.rss",
    )
    calls = {"x": 0}

    async def fake_run_blocking(func, /, *args, **kwargs):
        name = getattr(func, "__name__", "")
        if name == "get_runtime_state":
            return 0.0
        if name == "get_event_audit_since":
            return []
        if name == "claim_publish":
            return True
        if name == "is_already_published":
            return False
        if name in {
            "mark_model_seen",
            "record_quality_audit",
            "finalize_publish_claim",
            "set_runtime_state",
            "upsert_semantic_index_entry",
        }:
            return None
        return func(*args, **kwargs)

    async def fake_llm_gate_decision(current_item, semantic_history):
        return False, "", "", None, semantic_history

    async def fake_merge_release(*_args, **_kwargs):
        return False

    async def fake_publish_item(*_args, **_kwargs):
        return SimpleNamespace(
            status="published",
            one_liner="EN teaser",
            one_liner_ru="RU тизер",
            publish_refs={"en": {"chat_id": -100111, "message_id": 777, "edit_kind": "text"}},
        )

    async def fake_save_anchor(*_args, **_kwargs):
        return None

    async def fake_x_fallback(current_item, result, source="auto"):
        calls["x"] += 1
        calls["source"] = source
        calls["message_id"] = int((result.publish_refs or {}).get("en", {}).get("message_id", 0) or 0)
        calls["link"] = getattr(current_item, "link", "")

    monkeypatch.setattr(bot, "READY_CHAT_ID", "100")
    monkeypatch.setattr(bot, "RSS_POLL_LOCK", _AlwaysFreeLock())
    monkeypatch.setattr(bot, "LLM_GATE_ENABLED", False)
    monkeypatch.setattr(bot, "classify_x_autopublish_eligibility", lambda *_args, **_kwargs: (True, ""))
    monkeypatch.setattr(bot, "is_promo", lambda _item: (False, []))
    monkeypatch.setattr(
        bot,
        "is_model_duplicate",
        lambda _item, _model: (False, "", {"link_key": "lk", "title_fp": "tf"}),
    )
    monkeypatch.setattr(bot, "_llm_gate_decision", fake_llm_gate_decision)
    monkeypatch.setattr(bot, "_merge_release_update_if_possible", fake_merge_release)
    monkeypatch.setattr(bot, "_publish_item_to_ready_channels", fake_publish_item)
    monkeypatch.setattr(bot, "_save_release_merge_anchor", fake_save_anchor)
    monkeypatch.setattr(bot, "_maybe_autopost_to_x_from_publish_result", fake_x_fallback)
    now_ts = time.time()
    monkeypatch.setattr(
        bot,
        "_INGESTION_CACHE",
        {
            "rssapp": {
                "items": [item],
                "stats": {"source_rss": 1},
                "updated_at": now_ts,
                "last_success": now_ts,
                "last_error": "",
                "last_duration_ms": 10,
            },
            "github": {"items": [], "stats": {}, "updated_at": now_ts, "last_success": 0.0, "last_error": "", "last_duration_ms": 0},
            "hf": {"items": [], "stats": {}, "updated_at": now_ts, "last_success": 0.0, "last_error": "", "last_duration_ms": 0},
            "websites_parser": {"items": [], "stats": {}, "updated_at": now_ts, "last_success": 0.0, "last_error": "", "last_duration_ms": 0},
        },
    )
    monkeypatch.setattr(bot, "_run_blocking", fake_run_blocking)

    asyncio.run(bot.job_rss_poll(context=object()))

    assert calls["x"] == 1
    assert calls["source"] == "auto"
    assert calls["message_id"] == 777
    assert calls["link"] == "https://example.com/post"


def test_job_rss_poll_blocks_item_by_signal_filter(monkeypatch):
    item = bot.RssItem(
        title="AI market overview this morning",
        link="https://example.com/market-overview",
        pub_date=datetime.now(timezone.utc).isoformat(),
        description="Quick recap and links",
        dedupe_key="dedupe_signal_block",
        callback_key="cb_signal_block",
        feed_url="https://rss.app/feeds/x.xml",
    )
    calls = {"mod": 0, "publish": 0}

    async def fake_run_blocking(func, /, *args, **kwargs):
        name = getattr(func, "__name__", "")
        if name == "get_runtime_state":
            return 0.0
        if name == "get_event_audit_since":
            return []
        if name == "claim_publish":
            return True
        if name == "is_already_published":
            return False
        if name in {
            "record_quality_audit",
            "finalize_publish_claim",
            "set_runtime_state",
            "upsert_semantic_index_entry",
        }:
            return None
        return func(*args, **kwargs)

    async def fake_send_to_mod(*_args, **_kwargs):
        calls["mod"] += 1

    async def fake_publish(*_args, **_kwargs):
        calls["publish"] += 1
        return SimpleNamespace(status="published", one_liner="x", one_liner_ru="y", publish_refs={})

    monkeypatch.setattr(bot, "READY_CHAT_ID", "100")
    monkeypatch.setattr(bot, "RSS_POLL_LOCK", _AlwaysFreeLock())
    monkeypatch.setattr(bot, "LLM_GATE_ENABLED", False)
    monkeypatch.setattr(bot, "classify_x_autopublish_eligibility", lambda *_args, **_kwargs: (True, ""))
    monkeypatch.setattr(bot, "is_promo", lambda _item: (False, []))
    monkeypatch.setattr(
        bot,
        "is_model_duplicate",
        lambda _item, _model: (False, "", {"link_key": "lk", "title_fp": "tf"}),
    )
    monkeypatch.setattr(bot, "AUTOPUBLISH_SIGNAL_FILTER_ENABLED", True)
    monkeypatch.setattr(bot, "AUTOPUBLISH_SIGNAL_ALLOWLIST", ["release"])
    monkeypatch.setattr(bot, "AUTOPUBLISH_SIGNAL_SOURCE_ALLOWLIST", ["x"])
    monkeypatch.setattr(bot, "AUTOPUBLISH_SIGNAL_STRICT", True)
    monkeypatch.setattr(bot, "AUTOPUBLISH_SIGNAL_TO_MODERATION", True)
    monkeypatch.setattr(bot, "RSS_URL_X", "https://rss.app/feeds/x.xml")
    now_ts = time.time()
    monkeypatch.setattr(
        bot,
        "_INGESTION_CACHE",
        {
            "rssapp": {
                "items": [item],
                "stats": {"source_rss": 1},
                "updated_at": now_ts,
                "last_success": now_ts,
                "last_error": "",
                "last_duration_ms": 10,
            },
            "github": {"items": [], "stats": {}, "updated_at": now_ts, "last_success": 0.0, "last_error": "", "last_duration_ms": 0},
            "hf": {"items": [], "stats": {}, "updated_at": now_ts, "last_success": 0.0, "last_error": "", "last_duration_ms": 0},
            "websites_parser": {"items": [], "stats": {}, "updated_at": now_ts, "last_success": 0.0, "last_error": "", "last_duration_ms": 0},
        },
    )
    monkeypatch.setattr(bot, "_send_to_moderation_with_reason", fake_send_to_mod)
    monkeypatch.setattr(bot, "_publish_item_to_ready_channels", fake_publish)
    monkeypatch.setattr(bot, "_run_blocking", fake_run_blocking)

    asyncio.run(bot.job_rss_poll(context=object()))

    assert calls["mod"] == 1
    assert calls["publish"] == 0


def test_job_rss_poll_allows_soft_topic_duplicate(monkeypatch):
    item = bot.RssItem(
        title="OpenAI adds GPT-5.4 to ChatGPT and API",
        link="https://openai.com/index/introducing-gpt-5-4",
        pub_date=datetime.now(timezone.utc).isoformat(),
        description="State-of-the-art coding, computer use, tool search, and 1M-token context.",
        dedupe_key="dedupe_soft_topic_dup",
        callback_key="cb_soft_topic_dup",
        feed_url="parser:openai_news",
    )
    calls = {"publish": 0, "soft_duplicate": 0}

    async def fake_run_blocking(func, /, *args, **kwargs):
        name = getattr(func, "__name__", "")
        if name == "get_runtime_state":
            return 0.0
        if name == "get_event_audit_since":
            return []
        if name == "get_published_posts_since":
            return []
        if name == "claim_publish":
            return True
        if name == "is_already_published":
            return False
        if name == "record_quality_audit":
            if args and args[0] == "soft_duplicate":
                calls["soft_duplicate"] += 1
            return None
        if name in {
            "mark_model_seen",
            "finalize_publish_claim",
            "set_runtime_state",
            "upsert_semantic_index_entry",
        }:
            return None
        return func(*args, **kwargs)

    async def fake_publish(*_args, **_kwargs):
        calls["publish"] += 1
        return SimpleNamespace(status="published", one_liner="EN", one_liner_ru="RU", publish_refs={})

    monkeypatch.setattr(bot, "READY_CHAT_ID", "100")
    monkeypatch.setattr(bot, "RSS_POLL_LOCK", _AlwaysFreeLock())
    monkeypatch.setattr(bot, "LLM_GATE_ENABLED", False)
    monkeypatch.setattr(bot, "is_promo", lambda _item: (False, []))
    monkeypatch.setattr(
        bot,
        "is_model_duplicate",
        lambda _item, _model: (False, "", {"link_key": "lk", "title_fp": "tf"}),
    )
    monkeypatch.setattr(
        bot,
        "_topic_duplicate_reason",
        lambda *_args, **_kwargs: (
            True,
            "topic_relaxed_cross_source score=0.18 shared=3 link=https://example.com/old anchors=openai,tool,context",
        ),
    )
    monkeypatch.setattr(bot, "_publish_item_to_ready_channels", fake_publish)
    now_ts = time.time()
    monkeypatch.setattr(
        bot,
        "_INGESTION_CACHE",
        {
            "rssapp": {
                "items": [item],
                "stats": {"source_rss": 1},
                "updated_at": now_ts,
                "last_success": now_ts,
                "last_error": "",
                "last_duration_ms": 10,
            },
            "github": {"items": [], "stats": {}, "updated_at": now_ts, "last_success": 0.0, "last_error": "", "last_duration_ms": 0},
            "hf": {"items": [], "stats": {}, "updated_at": now_ts, "last_success": 0.0, "last_error": "", "last_duration_ms": 0},
            "websites_parser": {"items": [], "stats": {}, "updated_at": now_ts, "last_success": 0.0, "last_error": "", "last_duration_ms": 0},
        },
    )
    monkeypatch.setattr(bot, "_run_blocking", fake_run_blocking)

    asyncio.run(bot.job_rss_poll(context=object()))

    assert calls["soft_duplicate"] == 1
    assert calls["publish"] == 1


def test_job_rss_poll_respects_autopublish_max_per_run(monkeypatch):
    items = [
        bot.RssItem(
            title=f"OpenAI update {idx}",
            link=f"https://example.com/post-{idx}",
            pub_date=datetime.now(timezone.utc).isoformat(),
            description="desc",
            dedupe_key=f"dedupe_limit_{idx}",
            callback_key=f"cb_limit_{idx}",
            feed_url="https://rss.app/feeds/sites.xml",
        )
        for idx in range(3)
    ]
    calls = {"publish": 0, "quality": []}

    async def fake_run_blocking(func, /, *args, **kwargs):
        name = getattr(func, "__name__", "")
        if name == "get_runtime_state":
            return 0.0
        if name == "get_event_audit_since":
            return []
        if name == "get_published_posts_since":
            return []
        if name == "claim_publish":
            return True
        if name == "is_already_published":
            return False
        if name == "record_quality_audit":
            calls["quality"].append(args[0] if args else "")
            return None
        if name in {
            "mark_model_seen",
            "finalize_publish_claim",
            "set_runtime_state",
            "upsert_semantic_index_entry",
            "_record_event_for_item",
            "_save_release_merge_anchor",
            "_record_quality_count",
        }:
            return None
        return func(*args, **kwargs)

    async def fake_publish(*_args, **_kwargs):
        calls["publish"] += 1
        return SimpleNamespace(
            status="published",
            one_liner="EN",
            one_liner_ru="RU",
            publish_refs={},
        )

    async def fake_noop(*_args, **_kwargs):
        return None

    monkeypatch.setattr(bot, "READY_CHAT_ID", "100")
    monkeypatch.setattr(bot, "RSS_POLL_LOCK", _AlwaysFreeLock())
    monkeypatch.setattr(bot, "LLM_GATE_ENABLED", False)
    monkeypatch.setitem(bot.job_rss_poll.__globals__, "AUTOPUBLISH_MAX_PER_RUN", 2)
    monkeypatch.setattr(bot, "is_promo", lambda _item: (False, []))
    monkeypatch.setattr(
        bot,
        "is_model_duplicate",
        lambda _item, _model: (False, "", {"link_key": "lk", "title_fp": "tf"}),
    )
    monkeypatch.setattr(bot, "_topic_duplicate_reason", lambda *_args, **_kwargs: (False, ""))
    monkeypatch.setattr(bot, "_publish_item_to_ready_channels", fake_publish)
    monkeypatch.setattr(bot, "_merge_release_update_if_possible", fake_noop)
    monkeypatch.setattr(bot, "_maybe_autopost_to_x_from_publish_result", fake_noop)
    now_ts = time.time()
    monkeypatch.setattr(
        bot,
        "_INGESTION_CACHE",
        {
            "rssapp": {
                "items": items,
                "stats": {"source_rss": len(items)},
                "updated_at": now_ts,
                "last_success": now_ts,
                "last_error": "",
                "last_duration_ms": 10,
            },
            "github": {"items": [], "stats": {}, "updated_at": now_ts, "last_success": 0.0, "last_error": "", "last_duration_ms": 0},
            "hf": {"items": [], "stats": {}, "updated_at": now_ts, "last_success": 0.0, "last_error": "", "last_duration_ms": 0},
            "websites_parser": {"items": [], "stats": {}, "updated_at": now_ts, "last_success": 0.0, "last_error": "", "last_duration_ms": 0},
        },
    )
    monkeypatch.setattr(bot, "_run_blocking", fake_run_blocking)

    asyncio.run(bot.job_rss_poll(context=object()))

    assert calls["publish"] == 2


def test_job_rss_poll_falls_back_to_direct_fetch_when_ingest_cache_is_empty(monkeypatch):
    item = bot.RssItem(
        title="Recovered from direct fetch",
        link="https://example.com/direct-fallback",
        pub_date=datetime.now(timezone.utc).isoformat(),
        description="desc",
        dedupe_key="dedupe_direct_fallback",
        callback_key="cb_direct_fallback",
        feed_url="https://rss.app/feeds/sites.xml",
    )
    calls = {"publish": 0, "runtime_set": []}

    async def fake_run_blocking(func, /, *args, **kwargs):
        name = getattr(func, "__name__", "")
        if name == "get_runtime_state":
            return 0.0
        if name == "get_event_audit_since":
            return []
        if name == "get_published_posts_since":
            return []
        if name == "claim_publish":
            return True
        if name == "is_already_published":
            return False
        if name == "set_runtime_state":
            calls["runtime_set"].append(args)
            return None
        if name in {
            "mark_model_seen",
            "finalize_publish_claim",
            "upsert_semantic_index_entry",
            "_record_event_for_item",
            "_save_release_merge_anchor",
            "_record_quality_count",
            "record_quality_audit",
        }:
            return None
        return func(*args, **kwargs)

    async def fake_publish(*_args, **_kwargs):
        calls["publish"] += 1
        return SimpleNamespace(
            status="published",
            one_liner="EN",
            one_liner_ru="RU",
            publish_refs={},
        )

    async def fake_noop(*_args, **_kwargs):
        return None

    monkeypatch.setattr(bot, "READY_CHAT_ID", "100")
    monkeypatch.setattr(bot, "RSS_POLL_LOCK", _AlwaysFreeLock())
    monkeypatch.setattr(bot, "LLM_GATE_ENABLED", False)
    monkeypatch.setattr(bot, "AUTO_PUBLISH_CACHE_FALLBACK_ENABLED", True)
    monkeypatch.setattr(bot, "AUTO_PUBLISH_CACHE_FALLBACK_COOLDOWN_SECONDS", 0)
    monkeypatch.setattr(bot, "is_promo", lambda _item: (False, []))
    monkeypatch.setattr(
        bot,
        "is_model_duplicate",
        lambda _item, _model: (False, "", {"link_key": "lk", "title_fp": "tf"}),
    )
    monkeypatch.setattr(bot, "_topic_duplicate_reason", lambda *_args, **_kwargs: (False, ""))
    monkeypatch.setattr(bot, "_items_for_auto_publish_with_stats", lambda _days: ([item], {"source_rss": 1}))
    monkeypatch.setattr(bot, "_publish_item_to_ready_channels", fake_publish)
    monkeypatch.setattr(bot, "_merge_release_update_if_possible", fake_noop)
    monkeypatch.setattr(bot, "_maybe_autopost_to_x_from_publish_result", fake_noop)
    stale_ts = time.time() - 7200
    monkeypatch.setattr(
        bot,
        "_INGESTION_CACHE",
        {
            "rssapp": {"items": [], "stats": {}, "updated_at": stale_ts, "last_success": stale_ts, "last_error": "timeout>60s", "last_duration_ms": 60000},
            "github": {"items": [], "stats": {}, "updated_at": stale_ts, "last_success": stale_ts, "last_error": "", "last_duration_ms": 0},
            "hf": {"items": [], "stats": {}, "updated_at": stale_ts, "last_success": stale_ts, "last_error": "", "last_duration_ms": 0},
            "websites_parser": {"items": [], "stats": {}, "updated_at": stale_ts, "last_success": stale_ts, "last_error": "", "last_duration_ms": 0},
        },
    )
    monkeypatch.setattr(bot, "_run_blocking", fake_run_blocking)

    asyncio.run(bot.job_rss_poll(context=object()))

    assert calls["publish"] == 1
    assert any(args and args[0] == bot.RUNTIME_STATE_RSS_POLL_CACHE_FALLBACK_TS for args in calls["runtime_set"])


def test_job_rss_poll_sends_same_author_x_duplicate_to_moderation(monkeypatch):
    item = bot.RssItem(
        title="Rohan Paul reports that GPT-5.4 Pro achieved a record on FrontierMath with the hardest Tier 4 benchmark problems",
        link="https://x.com/rohanpaul_ai/status/2029673349853630490",
        pub_date=datetime.now(timezone.utc).isoformat(),
        description="Same benchmark recap with nearly identical content.",
        dedupe_key="dedupe_x_same_author_dup",
        callback_key="cb_x_same_author_dup",
        feed_url="x:nitter:rohanpaul_ai",
    )
    calls = {"mod": 0, "publish": 0}

    async def fake_run_blocking(func, /, *args, **kwargs):
        name = getattr(func, "__name__", "")
        if name == "get_runtime_state":
            return 0.0
        if name == "get_event_audit_since":
            return [{
                "ts": time.time() - 600,
                "event": "published_ok",
                "source": "auto",
                "title": "GPT-5.4 Pro achieved a record on FrontierMath by solving the first three difficulty levels and the hardest Tier 4 benchmark problems",
                "link": "https://x.com/rohanpaul_ai/status/2029660168074801522",
            }]
        if name == "get_published_posts_since":
            return [{
                "published_at": time.time() - 600,
                "chat_id": -100123,
                "one_liner": "GPT-5.4 Pro achieved a record by solving FrontierMath problems across the first three difficulty levels and the hardest Tier 4 benchmark.",
                "link": "https://x.com/rohanpaul_ai/status/2029660168074801522",
                "post_url": "https://t.me/feedrelay/1",
            }]
        if name == "claim_publish":
            return True
        if name == "is_already_published":
            return False
        if name in {
            "record_quality_audit",
            "finalize_publish_claim",
            "set_runtime_state",
            "upsert_semantic_index_entry",
        }:
            return None
        return func(*args, **kwargs)

    async def fake_send_to_mod(*_args, **_kwargs):
        calls["mod"] += 1

    async def fake_publish(*_args, **_kwargs):
        calls["publish"] += 1
        return SimpleNamespace(status="published", one_liner="EN", one_liner_ru="RU", publish_refs={})

    monkeypatch.setattr(bot, "READY_CHAT_ID", "100")
    monkeypatch.setattr(bot, "RSS_POLL_LOCK", _AlwaysFreeLock())
    monkeypatch.setattr(bot, "LLM_GATE_ENABLED", False)
    monkeypatch.setattr(bot, "classify_x_autopublish_eligibility", lambda *_args, **_kwargs: (True, ""))
    monkeypatch.setattr(bot, "is_promo", lambda _item: (False, []))
    monkeypatch.setattr(
        bot,
        "is_model_duplicate",
        lambda _item, _model: (False, "", {"link_key": "lk", "title_fp": "tf"}),
    )
    now_ts = time.time()
    monkeypatch.setattr(
        bot,
        "_INGESTION_CACHE",
        {
            "rssapp": {
                "items": [item],
                "stats": {"source_rss": 1},
                "updated_at": now_ts,
                "last_success": now_ts,
                "last_error": "",
                "last_duration_ms": 10,
            },
            "github": {"items": [], "stats": {}, "updated_at": now_ts, "last_success": 0.0, "last_error": "", "last_duration_ms": 0},
            "hf": {"items": [], "stats": {}, "updated_at": now_ts, "last_success": 0.0, "last_error": "", "last_duration_ms": 0},
            "websites_parser": {"items": [], "stats": {}, "updated_at": now_ts, "last_success": 0.0, "last_error": "", "last_duration_ms": 0},
        },
    )
    monkeypatch.setattr(bot, "_send_to_moderation_with_reason", fake_send_to_mod)
    monkeypatch.setattr(bot, "_publish_item_to_ready_channels", fake_publish)
    monkeypatch.setattr(bot, "_run_blocking", fake_run_blocking)

    asyncio.run(bot.job_rss_poll(context=object()))

    assert calls["mod"] == 1
    assert calls["publish"] == 0


def test_signal_filter_source_enabled_for_group_and_specific_feed(monkeypatch):
    now_iso = datetime.now(timezone.utc).isoformat()
    x_item = bot.RssItem(
        title="X signal",
        link="https://x.com/some/status/1",
        pub_date=now_iso,
        description="desc",
        dedupe_key="dedupe_x_signal",
        callback_key="cb_x_signal",
        feed_url="x:nitter:some",
    )
    parser_item = bot.RssItem(
        title="Website parser item",
        link="https://blog.google/some-news",
        pub_date=now_iso,
        description="desc",
        dedupe_key="dedupe_parser_signal",
        callback_key="cb_parser_signal",
        feed_url="parser:blog_google",
    )
    lesswrong_item = bot.RssItem(
        title="LessWrong item",
        link="https://www.lesswrong.com/posts/example",
        pub_date=now_iso,
        description="desc",
        dedupe_key="dedupe_lesswrong_signal",
        callback_key="cb_lesswrong_signal",
        feed_url="parser:lesswrong_feed",
    )

    monkeypatch.setattr(bot, "AUTOPUBLISH_SIGNAL_SOURCE_ALLOWLIST", ["x", "websites_parser"])
    assert bot._is_signal_filter_source_enabled(x_item) is True
    assert bot._is_signal_filter_source_enabled(parser_item) is True
    assert bot._is_signal_filter_source_enabled(lesswrong_item) is True

    monkeypatch.setattr(bot, "AUTOPUBLISH_SIGNAL_SOURCE_ALLOWLIST", ["x", "parser:lesswrong_feed"])
    assert bot._is_signal_filter_source_enabled(x_item) is True
    assert bot._is_signal_filter_source_enabled(parser_item) is False
    assert bot._is_signal_filter_source_enabled(lesswrong_item) is True

    monkeypatch.setattr(bot, "AUTOPUBLISH_SIGNAL_SOURCE_ALLOWLIST", ["*"])
    assert bot._is_signal_filter_source_enabled(x_item) is True
    assert bot._is_signal_filter_source_enabled(parser_item) is True
    assert bot._is_signal_filter_source_enabled(lesswrong_item) is True


def test_job_rss_poll_skips_when_parser_refresh_in_progress_and_cache_empty(monkeypatch):
    called = {"items": 0}

    async def fake_run_blocking(func, /, *args, **kwargs):
        name = getattr(func, "__name__", "")
        if name == "get_runtime_state":
            return 0.0
        if name == "get_event_audit_since":
            return []
        if name == "_items_for_auto_publish_with_stats":
            called["items"] += 1
            return [], {}
        if name == "set_runtime_state":
            return None
        return func(*args, **kwargs)

    monkeypatch.setattr(bot, "READY_CHAT_ID", "100")
    monkeypatch.setattr(bot, "RSS_POLL_LOCK", _AlwaysFreeLock())
    monkeypatch.setattr(bot, "AUTO_PUBLISH_CACHE_ENABLED", True)
    monkeypatch.setattr(bot, "PARSER_REFRESH_LOCK", _AlwaysLocked())
    monkeypatch.setattr(bot, "_AUTO_PUBLISH_CACHE", {})
    monkeypatch.setattr(bot, "_run_blocking", fake_run_blocking)

    asyncio.run(bot.job_rss_poll(context=object()))

    assert called["items"] == 0


def test_job_rss_poll_uses_stale_cache_when_refresh_running(monkeypatch):
    called = {"items": 0}

    async def fake_run_blocking(func, /, *args, **kwargs):
        name = getattr(func, "__name__", "")
        if name == "get_runtime_state":
            return 0.0
        if name == "get_event_audit_since":
            return []
        if name == "_items_for_auto_publish_with_stats":
            called["items"] += 1
            return [], {}
        if name == "set_runtime_state":
            return None
        return func(*args, **kwargs)

    monkeypatch.setattr(bot, "READY_CHAT_ID", "100")
    monkeypatch.setattr(bot, "RSS_POLL_LOCK", _AlwaysFreeLock())
    monkeypatch.setattr(bot, "AUTO_PUBLISH_CACHE_ENABLED", True)
    now_ts = time.time()
    monkeypatch.setattr(
        bot,
        "_INGESTION_CACHE",
        {
            "rssapp": {"items": [], "stats": {}, "updated_at": now_ts - 3600, "last_success": 0.0, "last_error": "", "last_duration_ms": 0},
            "github": {"items": [], "stats": {}, "updated_at": now_ts - 3600, "last_success": 0.0, "last_error": "", "last_duration_ms": 0},
            "hf": {"items": [], "stats": {}, "updated_at": now_ts - 3600, "last_success": 0.0, "last_error": "", "last_duration_ms": 0},
            "websites_parser": {
                "items": [],
                "stats": {"source_parser": 1},
                "updated_at": now_ts - 3600,
                "last_success": now_ts - 3600,
                "last_error": "",
                "last_duration_ms": 10,
            },
        },
    )
    monkeypatch.setattr(bot, "_run_blocking", fake_run_blocking)
    monkeypatch.setattr(bot, "LLM_GATE_ENABLED", False)
    monkeypatch.setattr(bot, "_is_llm_gate_target_item", lambda _item: False)

    asyncio.run(bot.job_rss_poll(context=object()))

    assert called["items"] == 0


def test_job_rss_poll_uses_list_filter_for_topic_history(monkeypatch):
    item = bot.RssItem(
        title="Anthropic acquires Vercept",
        link="https://example.com/anthropic-vercept",
        pub_date=datetime.now(timezone.utc).isoformat(),
        description="desc",
        dedupe_key="dedupe_topic_filter",
        callback_key="cb_topic_filter",
        feed_url="https://rss.app/feeds/sites.xml",
    )
    captured = {"event_types": None}

    async def fake_run_blocking(func, /, *args, **kwargs):
        name = getattr(func, "__name__", "")
        if name == "get_runtime_state":
            return 0.0
        if name == "get_event_audit_since":
            captured["event_types"] = args[1] if len(args) > 1 else None
            return []
        if name == "claim_publish":
            return False
        if name in {"set_runtime_state"}:
            return None
        return func(*args, **kwargs)

    monkeypatch.setattr(bot, "READY_CHAT_ID", "100")
    monkeypatch.setattr(bot, "RSS_POLL_LOCK", _AlwaysFreeLock())
    monkeypatch.setattr(bot, "LLM_GATE_ENABLED", False)
    now_ts = time.time()
    monkeypatch.setattr(
        bot,
        "_INGESTION_CACHE",
        {
            "rssapp": {
                "items": [item],
                "stats": {"source_rss": 1},
                "updated_at": now_ts,
                "last_success": now_ts,
                "last_error": "",
                "last_duration_ms": 10,
            },
            "github": {"items": [], "stats": {}, "updated_at": now_ts, "last_success": 0.0, "last_error": "", "last_duration_ms": 0},
            "hf": {"items": [], "stats": {}, "updated_at": now_ts, "last_success": 0.0, "last_error": "", "last_duration_ms": 0},
            "websites_parser": {"items": [], "stats": {}, "updated_at": now_ts, "last_success": 0.0, "last_error": "", "last_duration_ms": 0},
        },
    )
    monkeypatch.setattr(bot, "_run_blocking", fake_run_blocking)

    asyncio.run(bot.job_rss_poll(context=object()))

    assert captured["event_types"] == ["published_ok"]
