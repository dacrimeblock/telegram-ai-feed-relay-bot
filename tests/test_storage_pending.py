from pathlib import Path

import storage


def _set_temp_storage_paths(tmp_path: Path, monkeypatch):
    storage_path = tmp_path / "rss_moderation.json"
    published_path = tmp_path / "published_posts.json"

    monkeypatch.setattr(storage, "STORAGE_PATH", storage_path)
    monkeypatch.setattr(storage, "PUBLISHED_POSTS_PATH", published_path)
    monkeypatch.setattr(storage, "STORAGE_LOCK_PATH", storage_path.with_suffix(f"{storage_path.suffix}.lock"))
    monkeypatch.setattr(storage, "PUBLISHED_LOCK_PATH", published_path.with_suffix(f"{published_path.suffix}.lock"))


def test_pop_pending_is_atomic_claim(tmp_path, monkeypatch):
    _set_temp_storage_paths(tmp_path, monkeypatch)

    storage.mark_seen_and_store(
        dedupe_key="dedupe-1",
        callback_key="cb-1",
        payload={"title": "Hello", "link": "https://example.com"},
    )

    first = storage.pop_pending("cb-1")
    second = storage.pop_pending("cb-1")

    assert first is not None
    assert first.get("title") == "Hello"
    assert first.get("dedupe_key") == "dedupe-1"
    assert second is None
    assert storage.get_pending("cb-1") is None


def test_restore_pending_requeues_item(tmp_path, monkeypatch):
    _set_temp_storage_paths(tmp_path, monkeypatch)

    storage.mark_seen_and_store(
        dedupe_key="dedupe-2",
        callback_key="cb-2",
        payload={"title": "Retry", "link": "https://example.com/retry"},
    )

    payload = storage.pop_pending("cb-2")
    assert payload is not None

    storage.restore_pending("cb-2", payload)

    restored = storage.get_pending("cb-2")
    assert restored is not None
    assert restored.get("title") == "Retry"
    assert restored.get("dedupe_key") == "dedupe-2"
