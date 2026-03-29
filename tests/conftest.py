# -*- coding: utf-8 -*-
"""Pytest fixtures: изолируем DATA_DIR в tmp для тестов storage/config."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


@pytest.fixture(autouse=True)
def isolate_data_dir(tmp_path, monkeypatch):
    """Подменяем пути в config и storage — тесты не трогают реальные данные."""
    data_dir = tmp_path / "data"
    runtime_dir = tmp_path / "runtime"
    data_dir.mkdir(parents=True, exist_ok=True)
    runtime_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("DATA_DIR", str(data_dir))
    monkeypatch.setenv("RUNTIME_DATA_DIR", str(runtime_dir))
    monkeypatch.delenv("BOT_TOKEN", raising=False)
    import config
    import storage
    storage_path = data_dir / "rss_moderation.json"
    published_path = data_dir / "published_posts.json"
    monkeypatch.setattr(config, "DATA_DIR", data_dir)
    monkeypatch.setattr(config, "RUNTIME_DATA_DIR", runtime_dir)
    monkeypatch.setattr(config, "HEARTBEAT_PATH", runtime_dir / "heartbeat")
    monkeypatch.setattr(config, "STORAGE_PATH", storage_path)
    monkeypatch.setattr(config, "PUBLISHED_POSTS_PATH", published_path)
    monkeypatch.setattr(config, "PARSER_SOURCES_FILE", data_dir / "parser_sources.txt")
    monkeypatch.setattr(config, "GITHUB_REPOS_FILE", data_dir / "github_repos.json")
    monkeypatch.setattr(config, "HF_HUB_ORGS_FILE", data_dir / "hf_hub_orgs.json")
    monkeypatch.setattr(storage, "STORAGE_PATH", storage_path)
    monkeypatch.setattr(storage, "PUBLISHED_POSTS_PATH", published_path)
    monkeypatch.setattr(storage, "STORAGE_LOCK_PATH", storage_path.with_suffix(".json.lock"))
    monkeypatch.setattr(storage, "PUBLISHED_LOCK_PATH", published_path.with_suffix(".json.lock"))

    # SQLite: fresh DB per test
    if storage._conn is not None:
        try:
            storage._conn.close()
        except Exception:
            pass
    storage._conn = None
    thread_conn = getattr(storage._thread_conn, "conn", None)
    if thread_conn is not None:
        try:
            thread_conn.close()
        except Exception:
            pass
    storage._thread_conn = __import__("threading").local()
    storage._db_initialized = False
    db_path = runtime_dir / "feedrelay.db"
    monkeypatch.setattr(storage, "DB_PATH", db_path)
    monkeypatch.setattr(storage, "DATA_DIR", runtime_dir)
    monkeypatch.setattr(storage, "LEGACY_DATA_DIR", data_dir)
    monkeypatch.setattr(storage, "LEGACY_DB_PATH", data_dir / "feedrelay.db")

    return data_dir
