# -*- coding: utf-8 -*-
"""Тесты универсального слоя загрузки страниц: retry при 429/5xx, таймаут."""
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest
import requests

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import page_fetcher
from page_fetcher import get_page_response_sync as get_page_response


def _mock_session(fake_get):
    """Build a mock requests.Session whose .get delegates to fake_get."""
    session = Mock()
    session.get = Mock(side_effect=fake_get)
    return session


def test_get_page_response_returns_none_for_invalid_url():
    assert get_page_response("") is None
    assert get_page_response("ftp://example.com") is None
    assert get_page_response("not-a-url") is None


def test_get_page_response_200(monkeypatch):
    resp = Mock(spec=requests.Response)
    resp.status_code = 200
    resp.raise_for_status = Mock()
    resp.iter_content = None

    def fake_get(url, timeout=None, headers=None, cookies=None, stream=False, allow_redirects=True):
        return resp

    monkeypatch.setattr(page_fetcher, "_get_sync_session", lambda: _mock_session(fake_get))
    out = get_page_response("https://example.com/page", timeout=10)
    assert out is not None
    assert out.status_code == 200
    resp.raise_for_status.assert_called_once()


def test_get_page_response_429_retry_then_success(monkeypatch):
    calls = []

    def fake_get(url, timeout=None, headers=None, cookies=None, stream=False, allow_redirects=True):
        calls.append(1)
        resp = Mock(spec=requests.Response)
        resp.status_code = 429 if len(calls) == 1 else 200
        resp.raise_for_status = Mock()
        return resp

    monkeypatch.setattr(page_fetcher, "_get_sync_session", lambda: _mock_session(fake_get))
    monkeypatch.setattr("page_fetcher.time.sleep", lambda _: None)
    out = get_page_response("https://example.com/", timeout=5, max_retries=2, backoff_seconds=0.01)
    assert out is not None
    assert out.status_code == 200
    assert len(calls) == 2


def test_get_page_response_timeout_returns_none(monkeypatch):
    def fake_get(url, timeout=None, headers=None, cookies=None, stream=False, allow_redirects=True):
        raise requests.exceptions.Timeout()

    monkeypatch.setattr(page_fetcher, "_get_sync_session", lambda: _mock_session(fake_get))
    out = get_page_response("https://example.com/", timeout=1, max_retries=1)
    assert out is None


def test_get_page_response_404_returns_after_raise(monkeypatch):
    resp = Mock(spec=requests.Response)
    resp.status_code = 404
    resp.raise_for_status = Mock(side_effect=requests.exceptions.HTTPError(response=resp))

    def fake_get(url, timeout=None, headers=None, cookies=None, stream=False, allow_redirects=True):
        return resp

    monkeypatch.setattr(page_fetcher, "_get_sync_session", lambda: _mock_session(fake_get))
    out = get_page_response("https://example.com/missing", timeout=5, max_retries=2)
    assert out is None


def test_get_page_response_applies_axios_auth_only_to_axios_hosts(monkeypatch):
    captured = {}
    resp = Mock(spec=requests.Response)
    resp.status_code = 200
    resp.raise_for_status = Mock()
    resp.iter_content = None

    def fake_get(url, timeout=None, headers=None, cookies=None, stream=False, allow_redirects=True):
        captured["url"] = url
        captured["headers"] = headers or {}
        captured["cookies"] = cookies
        return resp

    monkeypatch.setattr(page_fetcher, "_get_sync_session", lambda: _mock_session(fake_get))
    monkeypatch.setattr(page_fetcher, "AXIOS_AUTH_HOSTS", ["axios.com", "www.axios.com", "api.axios.com"])
    monkeypatch.setattr(page_fetcher, "AXIOS_AUTH_COOKIE", "sessionid=abc123; logged_in=yes")
    monkeypatch.setattr(
        page_fetcher,
        "AXIOS_AUTH_HEADERS",
        {"X-Axios-Auth": "enabled", "X-Csrf-Token": "csrf-123"},
    )

    out = get_page_response("https://www.axios.com/2026/03/09/test", timeout=10)

    assert out is not None
    assert captured["url"] == "https://www.axios.com/2026/03/09/test"
    assert captured["headers"]["X-Axios-Auth"] == "enabled"
    assert captured["headers"]["X-Csrf-Token"] == "csrf-123"
    assert captured["headers"]["Referer"] == "https://api.axios.com/login/"
    assert captured["cookies"] == {"sessionid": "abc123", "logged_in": "yes"}


def test_get_page_response_does_not_apply_axios_auth_to_other_hosts(monkeypatch):
    captured = {}
    resp = Mock(spec=requests.Response)
    resp.status_code = 200
    resp.raise_for_status = Mock()
    resp.iter_content = None

    def fake_get(url, timeout=None, headers=None, cookies=None, stream=False, allow_redirects=True):
        captured["headers"] = headers or {}
        captured["cookies"] = cookies
        return resp

    monkeypatch.setattr(page_fetcher, "_get_sync_session", lambda: _mock_session(fake_get))
    monkeypatch.setattr(page_fetcher, "AXIOS_AUTH_HOSTS", ["axios.com"])
    monkeypatch.setattr(page_fetcher, "AXIOS_AUTH_COOKIE", "sessionid=abc123")
    monkeypatch.setattr(page_fetcher, "AXIOS_AUTH_HEADERS", {"X-Axios-Auth": "enabled"})

    out = get_page_response("https://example.com/test", timeout=10)

    assert out is not None
    assert "X-Axios-Auth" not in captured["headers"]
    assert "Referer" not in captured["headers"]
    assert captured["cookies"] is None
