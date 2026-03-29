# -*- coding: utf-8 -*-
"""Минимальные тесты storage: дефолт, загрузка при отсутствии/битом файле, атомарная запись."""
import json
import threading
import time
from datetime import datetime, timedelta, timezone

import pytest
import storage as storage_module

from config import PUBLISHED_POSTS_PATH, STORAGE_PATH
from storage import (
    _default_storage,
    _load_published,
    _atomic_write_json,
    count_translation_failures_since,
    cleanup_pending,
    claim_publish,
    claim_runtime_daily_slot,
    finalize_publish_claim,
    find_model_duplicate,
    get_channel_sync_cursor,
    get_pending_stats,
    get_published_posts_since,
    get_quality_counters_since,
    get_release_merge_post,
    get_runtime_state,
    get_event_audit_since,
    get_hf_watch_seen_since,
    get_inline_share_events_since,
    get_semantic_index_since,
    get_x_identity_by_username,
    get_x_post_event_by_dedupe_key,
    get_x_post_events_since,
    is_already_published,
    is_seen,
    list_x_identities,
    mark_model_seen,
    mark_hf_watch_seen,
    mark_seen,
    record_quality_audit,
    record_event_audit,
    record_inline_share_event,
    record_translation_failure,
    record_x_post_event,
    release_runtime_daily_slot,
    remove_release_merge_post,
    save_channel_post,
    save_release_merge_post,
    seed_x_identities_from_sources,
    set_channel_sync_cursor,
    set_runtime_state,
    upsert_x_identity,
    upsert_semantic_index_entry,
)


def test_default_storage_structure():
    d = _default_storage()
    assert isinstance(d, dict)
    assert "seen" in d
    assert "seen_at" in d
    assert "pending" in d
    assert "callback_to_key" in d


def test_load_published_missing_file_returns_empty_list():
    out = _load_published()
    assert out == []


def test_atomic_write_json_and_load_roundtrip(tmp_path):
    path = tmp_path / "test.json"
    payload = {"posts": [{"link": "https://example.com", "published_at": 123}]}
    _atomic_write_json(path, payload)
    assert path.exists()
    with open(path, "r", encoding="utf-8") as f:
        loaded = json.load(f)
    assert loaded == payload


def test_is_seen_mark_seen_roundtrip():
    key = "test_dedupe_key_roundtrip_xyz"
    assert is_seen(key) is False
    mark_seen(key)
    assert is_seen(key) is True


def test_get_published_posts_since_empty():
    out = get_published_posts_since(0)
    assert isinstance(out, list)


def test_save_channel_post_and_get_published_posts_since():
    save_channel_post(chat_id=-100, one_liner="Test", link="https://t.co/abc", published_at=1000.0)
    out = get_published_posts_since(0)
    assert len(out) >= 1
    one = next((p for p in out if p.get("link") == "https://t.co/abc"), None)
    assert one is not None
    assert one.get("one_liner") == "Test"


def test_save_channel_post_duplicate_enriches_with_post_metadata():
    save_channel_post(chat_id=-100777, one_liner="Test", link="https://t.co/post", published_at=1000.0)
    save_channel_post(
        chat_id=-100777,
        one_liner="Test",
        link="https://t.co/post",
        published_at=1001.0,
        message_id=123,
        chat_username="feedrelay",
        post_url="https://t.me/feedrelay/123",
    )
    out = get_published_posts_since(0)
    one = next((p for p in out if p.get("chat_id") == -100777 and p.get("link") == "https://t.co/post"), None)
    assert one is not None
    assert one.get("message_id") == 123
    assert one.get("chat_username") == "feedrelay"
    assert one.get("post_url") == "https://t.me/feedrelay/123"


def test_save_channel_post_same_message_id_updates_existing_row_without_duplicate():
    stamp = time.time()
    save_channel_post(
        chat_id=-100779,
        one_liner="First line",
        link="https://example.com/first",
        published_at=stamp,
        message_id=777,
    )
    save_channel_post(
        chat_id=-100779,
        one_liner="Updated line",
        link="https://example.com/updated",
        published_at=stamp + 1.0,
        message_id=777,
        chat_username="aireleases",
        post_url="https://t.me/aireleases/777",
    )
    out = [p for p in get_published_posts_since(0) if p.get("chat_id") == -100779]
    assert len(out) == 1
    assert out[0].get("one_liner") == "Updated line"
    assert out[0].get("link") == "https://example.com/updated"
    assert out[0].get("chat_username") == "aireleases"
    assert out[0].get("post_url") == "https://t.me/aireleases/777"


def test_save_channel_post_same_message_id_keeps_original_link_over_telegraph():
    stamp = time.time()
    save_channel_post(
        chat_id=-100780,
        one_liner="Original line",
        link="https://example.com/original",
        published_at=stamp,
        message_id=778,
    )
    save_channel_post(
        chat_id=-100780,
        one_liner="Original line",
        link="https://telegra.ph/original-line-03-08",
        published_at=stamp + 1.0,
        message_id=778,
        post_url="https://t.me/feedrelayru/778",
    )
    out = [p for p in get_published_posts_since(0) if p.get("chat_id") == -100780]
    assert len(out) == 1
    assert out[0].get("link") == "https://example.com/original"


def test_save_channel_post_repairs_telegraph_link_from_published_audit():
    stamp = time.time()
    record_event_audit(
        "published_ok",
        "auto",
        title="Digest source repair",
        link="https://example.com/repaired",
        dedupe_key=f"digest-repair-{stamp}",
    )
    save_channel_post(
        chat_id=-100781,
        one_liner="RU telegraph item",
        link="https://telegra.ph/repaired-item-03-08",
        published_at=stamp + 1.0,
        message_id=781,
    )
    out = [p for p in get_published_posts_since(0) if p.get("chat_id") == -100781]
    assert len(out) == 1
    assert out[0].get("link") == "https://example.com/repaired"


def test_record_inline_share_event_and_get_since():
    stamp = time.time()
    record_inline_share_event(
        ts=stamp,
        result_id="rid_1",
        query="share en feedrelay 768",
        from_user_id=123,
        from_username="alice",
        share_lang="en",
        post_url="https://t.me/feedrelay/768",
        channel_username="feedrelay",
        message_id=768,
    )
    out = get_inline_share_events_since(stamp - 1)
    row = next((item for item in out if item.get("result_id") == "rid_1"), None)
    assert row is not None
    assert row.get("from_user_id") == 123
    assert row.get("share_lang") == "en"
    assert row.get("post_url") == "https://t.me/feedrelay/768"


def test_record_inline_share_event_dedupes_quick_retry():
    stamp = time.time()
    record_inline_share_event(
        ts=stamp,
        result_id="rid_retry",
        query="share ru feedrelayru 701",
        from_user_id=777,
        from_username="bob",
        share_lang="ru",
        post_url="https://t.me/feedrelayru/701",
        channel_username="feedrelayru",
        message_id=701,
    )
    record_inline_share_event(
        ts=stamp + 5,
        result_id="rid_retry",
        query="share ru feedrelayru 701",
        from_user_id=777,
        from_username="bob",
        share_lang="ru",
        post_url="https://t.me/feedrelayru/701",
        channel_username="feedrelayru",
        message_id=701,
    )
    out = [
        row for row in get_inline_share_events_since(stamp - 1)
        if row.get("result_id") == "rid_retry" and row.get("from_user_id") == 777
    ]
    assert len(out) == 1


def test_channel_sync_cursor_roundtrip():
    assert get_channel_sync_cursor(-100123) == 0
    set_channel_sync_cursor(-100123, 456)
    assert get_channel_sync_cursor(-100123) == 456


def test_is_already_published_treats_anchor_links_as_distinct():
    save_channel_post(
        chat_id=-100778,
        one_liner="Codex app",
        link="https://developers.openai.com/codex/changelog/#codex-2026-02-17-app-mdx",
        published_at=1002.0,
    )
    assert is_already_published("https://developers.openai.com/codex/changelog/#codex-2026-02-17-app-mdx") is True
    assert is_already_published("https://developers.openai.com/codex/changelog/#codex-2026-02-12-app-mdx") is False


def test_corrupted_storage_json_falls_back_to_default():
    """Повреждённый JSON в rss_moderation.json не должен валить бота; _load возвращает default."""
    import storage
    storage.STORAGE_PATH.parent.mkdir(parents=True, exist_ok=True)
    storage.STORAGE_PATH.write_text("not valid json {", encoding="utf-8")
    assert is_seen("any_key") is False

def test_claim_publish_and_finalize_success_marks_seen():
    key = "claim_success_key"
    assert claim_publish(key) is True
    assert claim_publish(key) is False

    finalize_publish_claim(key, success=True)

    assert is_seen(key) is True
    assert claim_publish(key) is False


def test_finalize_publish_claim_failure_releases_claim():
    key = "claim_failure_key"
    assert claim_publish(key) is True

    finalize_publish_claim(key, success=False)

    assert is_seen(key) is False
    assert claim_publish(key) is True


def test_write_transactions_wait_instead_of_crashing_under_concurrency():
    entered = threading.Event()
    release = threading.Event()
    errors = []

    def _hold_transaction():
        try:
            with storage_module._tx() as conn:
                conn.execute(
                    "INSERT OR REPLACE INTO runtime_state(key,value) VALUES(?,?)",
                    ("hold", "1"),
                )
                entered.set()
                assert release.wait(timeout=2.0)
        except Exception as e:
            errors.append(e)

    def _concurrent_write():
        try:
            set_runtime_state("second", 2)
        except Exception as e:
            errors.append(e)

    t1 = threading.Thread(target=_hold_transaction)
    t2 = threading.Thread(target=_concurrent_write)
    t1.start()
    assert entered.wait(timeout=2.0)
    t2.start()
    time.sleep(0.1)
    release.set()
    t1.join(timeout=2.0)
    t2.join(timeout=2.0)

    assert errors == []
    assert get_runtime_state("second", 0) == 2


def test_model_seen_duplicate_detection_by_link_and_title():
    model_id = "openai"
    link_key = "https://example.com/news/openai"
    title_fp = "abc123"
    assert find_model_duplicate(model_id, link_key, title_fp, window_hours=48) is None
    mark_model_seen(model_id, link_key=link_key, title_fp=title_fp)
    assert find_model_duplicate(model_id, link_key, "", window_hours=48) == "same_link"
    assert find_model_duplicate(model_id, "", title_fp, window_hours=48) == "same_title"


def test_model_seen_duplicate_detection_by_hf_change_family():
    model_id = "huggingface"
    first_link = "https://huggingface.co/unsloth/LTX-2.3-GGUF/tree/a1bddd5966950ed7f99d20347906cd81405ad4cd"
    second_link = "https://huggingface.co/unsloth/LTX-2.3-GGUF/tree/80009422c99bf20ff3292ab8ec55423d509af5b7"
    family_fp = "hfchg:unsloth/ltx-2.3-gguf:weights"
    assert find_model_duplicate(
        model_id,
        second_link,
        "raw-two",
        extra_title_fps=[family_fp],
        window_hours=48,
    ) is None
    mark_model_seen(
        model_id,
        link_key=first_link,
        title_fp="raw-one",
        extra_title_fps=[family_fp],
    )
    assert find_model_duplicate(
        model_id,
        second_link,
        "raw-two",
        extra_title_fps=[family_fp],
        window_hours=48,
    ) == "same_hf_change_family"
    assert find_model_duplicate(
        model_id,
        second_link,
        "raw-two",
        extra_title_fps=["hfchg:unsloth/ltx-2.3-gguf:tokenizer"],
        window_hours=48,
    ) is None


def test_quality_audit_and_translation_failure_counters():
    now = 10_000.0
    record_quality_audit("published_ok", model_id="openai", dedupe_key="k1", source="test")
    record_quality_audit("blocked_promo", reason="ticket", model_id="gemini", dedupe_key="k2", source="test")
    record_translation_failure("RU_TRANSLATION_FAILED", "429 insufficient_quota")

    counters = get_quality_counters_since(0)
    assert counters["published_ok"] >= 1
    assert counters["blocked_promo"] >= 1
    assert count_translation_failures_since(0, "429") >= 1


def test_quality_audit_count_is_summed():
    record_quality_audit("reddit_no_engagement", source="test", count=3)
    record_quality_audit("reddit_no_engagement", source="test", count=2)

    counters = get_quality_counters_since(0)
    assert counters["reddit_no_engagement"] >= 5


def test_event_audit_dedup_is_json_safe():
    record_event_audit(
        "parser_dropped_no_date",
        source="parser",
        title="T",
        link="https://example.com/a",
        dedupe_key="https://example.com/a",
    )
    record_event_audit(
        "parser_dropped_no_date",
        source="parser",
        title="T",
        link="https://example.com/a",
        dedupe_key="https://example.com/a",
    )

    events = get_event_audit_since(0, ["parser_dropped_no_date"], limit=20)
    assert len(events) == 1


def test_runtime_state_roundtrip():
    assert get_runtime_state("rss_poll_ts", 0.0) == 0.0
    set_runtime_state("rss_poll_ts", 1234.5)
    assert get_runtime_state("rss_poll_ts", 0.0) == pytest.approx(1234.5)


def test_hf_watch_seen_roundtrip_with_window():
    now = datetime.now(timezone.utc).timestamp()
    old_key = f"hf-old-{int(now)}"
    new_key = f"hf-new-{int(now)}"
    mark_hf_watch_seen([old_key], ts=now - 40 * 86400)
    mark_hf_watch_seen([new_key], ts=now - 3600)

    seen_recent = get_hf_watch_seen_since(now - 28 * 86400)
    assert new_key in seen_recent
    assert old_key not in seen_recent


def test_runtime_daily_slot_claim_and_release():
    prefix = "x_autopublish_test"
    day = 20260222
    ok1, used1 = claim_runtime_daily_slot(prefix, day, 2)
    ok2, used2 = claim_runtime_daily_slot(prefix, day, 2)
    ok3, used3 = claim_runtime_daily_slot(prefix, day, 2)
    assert ok1 is True and used1 == 1
    assert ok2 is True and used2 == 2
    assert ok3 is False and used3 == 2
    left = release_runtime_daily_slot(prefix, day)
    assert left == 1
    ok4, used4 = claim_runtime_daily_slot(prefix, day, 2)
    assert ok4 is True and used4 == 2


def test_x_post_event_roundtrip():
    now = datetime.now(timezone.utc).timestamp()
    record_x_post_event(
        "2026000000000000001",
        dedupe_key="xpost:-100123:1",
        ab_group="B",
        hashtag="#OpenAI",
        mention="@OpenAI",
        identity_key="openai",
        chat_id=-100123,
        message_id=1,
        source_url="https://example.com/news",
        text="🦞 Test post",
        ts=now,
    )
    events = get_x_post_events_since(now - 60)
    one = next((e for e in events if e.get("tweet_id") == "2026000000000000001"), None)
    assert one is not None
    assert one.get("ab_group") == "B"
    assert one.get("hashtag") == "#OpenAI"
    assert one.get("mention") == "@OpenAI"
    assert one.get("identity_key") == "openai"
    assert one.get("chat_id") == -100123
    assert is_seen("xpost:-100123:1") is True
    by_key = get_x_post_event_by_dedupe_key("xpost:-100123:1")
    assert by_key is not None
    assert by_key.get("tweet_id") == "2026000000000000001"


def test_x_identity_registry_upsert_and_seed():
    upsert_x_identity(
        entity_key="unit test founder",
        kind="person",
        display_name="Unit Test Founder",
        aliases=["Unit Test Founder", "Example Founder"],
        x_username="unit_test_founder",
        verified=True,
        confidence=1.0,
        source="test",
    )
    one = get_x_identity_by_username("unit_test_founder")
    assert one is not None
    assert one.get("entity_key") == "unit test founder"
    assert "Unit Test Founder" in (one.get("aliases") or [])

    seeded = seed_x_identities_from_sources([{"username": "OpenAI"}, {"username": "DarioAmodei"}])
    assert seeded == 2
    rows = list_x_identities(verified_only=True)
    usernames = {str(row.get("x_username") or "").lower() for row in rows}
    assert "openai" in usernames
    assert "darioamodei" in usernames


def test_cleanup_pending_removes_old_and_caps_size():
    now = datetime.now(timezone.utc)
    old_dt = now - timedelta(days=20)
    state = storage_module._default_storage()
    state["pending"]["cb-old-1"] = {
        "title": "old",
        "link": "https://example.com/old",
        "pub_date": old_dt.isoformat(),
        "dedupe_key": "old-1",
    }
    state["callback_to_key"]["cb-old-1"] = "old-1"
    state["seen_at"]["old-1"] = old_dt.timestamp()
    for idx in range(120):
        fresh_dt = now - timedelta(hours=idx + 1)
        key = f"fresh-{idx}"
        cb = f"cb-fresh-{idx}"
        state["pending"][cb] = {
            "title": f"fresh-{idx}",
            "link": f"https://example.com/fresh-{idx}",
            "pub_date": fresh_dt.isoformat(),
            "dedupe_key": key,
        }
        state["callback_to_key"][cb] = key
        state["seen_at"][key] = fresh_dt.timestamp()
    storage_module._save(state)

    stats = cleanup_pending(max_age_days=10, max_items=100)
    pending_stats = get_pending_stats(max_age_days=10)

    assert stats["removed_by_age"] >= 1
    assert stats["removed_by_limit"] >= 20
    assert stats["pending_total"] == 100
    assert pending_stats["pending_total"] == 100
    assert pending_stats["pending_old"] == 0


def test_cleanup_pending_prefers_pending_added_at_over_old_pub_date():
    now = datetime.now(timezone.utc).timestamp()
    state = storage_module._default_storage()
    state["pending"]["cb-legacy-old-date"] = {
        "title": "old pub date but fresh queue",
        "link": "https://example.com/legacy",
        "pub_date": "2020-01-01T00:00:00+00:00",
        "dedupe_key": "legacy-key",
        "pending_added_at": now,
    }
    state["callback_to_key"]["cb-legacy-old-date"] = "legacy-key"
    state["seen_at"]["legacy-key"] = now
    storage_module._save(state)

    stats = cleanup_pending(max_age_days=14, max_items=2000)
    pending_stats = get_pending_stats(max_age_days=14)

    assert stats["removed_by_age"] == 0
    assert pending_stats["pending_total"] == 1
    assert pending_stats["pending_old"] == 0


def test_semantic_index_upsert_and_get_since():
    now = datetime.now(timezone.utc).timestamp()
    upsert_semantic_index_entry(
        link_key="https://example.com/a",
        text="post a",
        embedding=[0.1, 0.2, 0.3],
        source="auto",
        ts=now - 200,
    )
    upsert_semantic_index_entry(
        link_key="https://example.com/b",
        text="post b",
        embedding=[0.2, 0.1, 0.4],
        source="auto",
        ts=now - 100,
    )
    # upsert by same link replaces old entry
    upsert_semantic_index_entry(
        link_key="https://example.com/a",
        text="post a new",
        embedding=[0.9, 0.8, 0.7],
        source="auto",
        ts=now - 10,
    )

    out = get_semantic_index_since(now - 3600, limit=10)
    assert len(out) == 2
    links = {e["link_key"] for e in out}
    assert "https://example.com/a" in links
    assert "https://example.com/b" in links
    a = next(e for e in out if e["link_key"] == "https://example.com/a")
    assert a["text"] == "post a new"
    assert a["embedding"][0] == pytest.approx(0.9)


def test_release_merge_post_roundtrip_and_window():
    key = "openclaw:2026.2.21"
    now = datetime.now(timezone.utc).timestamp()
    save_release_merge_post(
        key,
        {
            "group_key": key,
            "created_at": now,
            "last_updated_at": now,
            "main_link": "https://example.com/main",
            "one_liner_en": "EN",
            "one_liner_ru": "RU",
            "en_chat_id": -1001,
            "en_message_id": 111,
            "en_edit_kind": "text",
        },
    )
    found = get_release_merge_post(key, window_hours=24, now_ts=now + 60)
    assert found is not None
    assert found.get("en_message_id") == 111

    stale = get_release_merge_post(key, window_hours=1, now_ts=now + 7200)
    assert stale is None

    remove_release_merge_post(key)
    assert get_release_merge_post(key, window_hours=24, now_ts=now + 60) is None
