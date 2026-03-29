# -*- coding: utf-8 -*-
import huggingface_hub_updates as hf


class _Response:
    def __init__(self, status_code=200, payload=None, url="https://huggingface.co/api/models", text=""):
        self.status_code = status_code
        self._payload = payload if payload is not None else []
        self.url = url
        self.text = text

    def json(self):
        return self._payload


def test_parse_hf_org_accepts_slug_and_url():
    assert hf.parse_hf_org("Qwen") == "Qwen"
    assert hf.parse_hf_org("@deepseek-ai") == "deepseek-ai"
    assert hf.parse_hf_org("https://huggingface.co/Qwen") == "Qwen"
    assert hf.parse_hf_org("https://huggingface.co/organizations/Qwen") == "Qwen"
    assert hf.parse_hf_org("https://example.com/Qwen") == ""
    assert hf.parse_hf_org("https://huggingface.co/models") == ""


def test_fetch_hf_org_model_items_builds_rss_items(monkeypatch):
    payload = [
        {
            "id": "Qwen/Qwen3.5-35B-A3B",
            "lastModified": "2026-02-24T16:31:54.000Z",
            "sha": "abcdef0123456789",
            "pipeline_tag": "text-generation",
            "likes": 121,
            "downloads": 8201,
            "tags": ["text-generation", "qwen", "license:apache-2.0"],
        }
    ]

    payload_commits = [
        {
            "id": "abcdef0123456789",
            "title": "Update config.json",
            "message": "",
            "date": "2026-02-24T16:31:54.000Z",
        }
    ]

    def _fake_get(url, **_kwargs):
        if "/commits/" in url:
            return _Response(200, payload_commits, url=url)
        return _Response(200, payload, url=url)

    monkeypatch.setattr(hf, "_HF_COMMIT_CHANGE_CACHE", {})
    monkeypatch.setattr(hf.requests, "get", _fake_get)
    items = hf.fetch_hf_org_model_items("Qwen", token="", limit=5)

    assert len(items) == 1
    item = items[0]
    assert item.feed_url == "hf:Qwen"
    assert item.link.endswith("/tree/abcdef0123456789")
    assert item.dedupe_key.startswith("hf:qwen/qwen3.5-35b-a3b:")
    assert item.media_url == "https://cdn-thumbnails.huggingface.co/social-thumbnails/models/Qwen/Qwen3.5-35B-A3B.png"
    assert item.media_urls == [item.media_url]
    assert "on hugging face" not in item.title.lower()
    assert "config.json updated" in item.title.lower()
    assert "Model update in Qwen" in item.description
    assert "likes=" not in item.description.lower()
    assert "downloads=" not in item.description.lower()


def test_fetch_hf_org_model_items_extracts_semantic_change_from_readme_message(monkeypatch):
    payload_models = [
        {
            "id": "Qwen/Qwen3.5-35B-A3B",
            "lastModified": "2026-02-24T16:31:54.000Z",
            "sha": "abcdef0123456789",
            "pipeline_tag": "image-text-to-text",
        }
    ]
    payload_commits = [
        {
            "id": "abcdef0123456789",
            "title": "",
            "message": "Update README.md to add support for image-text-to-text tasks",
            "date": "2026-02-24T16:31:54.000Z",
        }
    ]

    def _fake_get(url, **_kwargs):
        if "/commits/" in url:
            return _Response(200, payload_commits, url=url)
        return _Response(200, payload_models, url=url)

    monkeypatch.setattr(hf, "_HF_COMMIT_CHANGE_CACHE", {})
    monkeypatch.setattr(hf.requests, "get", _fake_get)

    items = hf.fetch_hf_org_model_items("Qwen", token="", limit=5)
    assert len(items) == 1
    item = items[0]
    assert "readme" not in item.title.lower()
    assert "image-text-to-text" in item.title.lower()
    assert "change=" in item.description
    assert "readme" not in item.description.lower()


def test_fetch_hf_org_model_items_uses_commit_change_summary(monkeypatch):
    payload_models = [
        {
            "id": "Qwen/Qwen3.5-35B-A3B",
            "lastModified": "2026-02-24T16:31:54.000Z",
            "sha": "abcdef0123456789",
            "pipeline_tag": "image-text-to-text",
        }
    ]
    payload_commits = [
        {
            "id": "abcdef0123456789",
            "title": "Update README.md",
            "message": "",
            "date": "2026-02-24T16:31:54.000Z",
        },
        {
            "id": "0011223344556677",
            "title": "Update README.md",
            "message": "",
            "date": "2026-02-24T15:31:54.000Z",
        }
    ]

    def _fake_get(url, **_kwargs):
        if "/commits/" in url:
            return _Response(200, payload_commits, url=url)
        if "/tree/abcdef0123456789" in url:
            return _Response(
                200,
                [
                    {"path": "README.md", "oid": "r2"},
                    {"path": "config.json", "oid": "c2"},
                ],
                url=url,
            )
        if "/tree/0011223344556677" in url:
            return _Response(
                200,
                [
                    {"path": "README.md", "oid": "r1"},
                    {"path": "config.json", "oid": "c1"},
                ],
                url=url,
            )
        return _Response(200, payload_models, url=url)

    monkeypatch.setattr(hf, "_HF_COMMIT_CHANGE_CACHE", {})
    monkeypatch.setattr(hf.requests, "get", _fake_get)

    items = hf.fetch_hf_org_model_items("Qwen", token="", limit=5)
    assert len(items) == 1
    item = items[0]
    assert "runtime config updated" in item.title
    assert "change=runtime config updated" in item.description


def test_fetch_hf_org_model_items_skips_docs_only_update(monkeypatch):
    payload_models = [
        {
            "id": "Qwen/Qwen3.5-35B-A3B",
            "lastModified": "2026-02-24T16:31:54.000Z",
            "sha": "abcdef0123456789",
            "pipeline_tag": "image-text-to-text",
        }
    ]
    payload_commits = [
        {
            "id": "abcdef0123456789",
            "title": "Update README.md",
            "message": "",
            "date": "2026-02-24T16:31:54.000Z",
        },
        {
            "id": "0011223344556677",
            "title": "Update README.md",
            "message": "",
            "date": "2026-02-24T15:31:54.000Z",
        },
    ]

    def _fake_get(url, **_kwargs):
        if "/commits/" in url:
            return _Response(200, payload_commits, url=url)
        if "/tree/abcdef0123456789" in url:
            return _Response(200, [{"path": "README.md", "oid": "r2"}], url=url)
        if "/tree/0011223344556677" in url:
            return _Response(200, [{"path": "README.md", "oid": "r1"}], url=url)
        return _Response(200, payload_models, url=url)

    monkeypatch.setattr(hf, "_HF_COMMIT_CHANGE_CACHE", {})
    monkeypatch.setattr(hf, "_HF_TREE_CACHE", {})
    monkeypatch.setattr(hf.requests, "get", _fake_get)

    items = hf.fetch_hf_org_model_items("Qwen", token="", limit=5)
    assert items == []


def test_fetch_hf_org_model_items_uses_readme_diff_semantic_summary(monkeypatch):
    payload_models = [
        {
            "id": "Qwen/Qwen3.5-35B-A3B",
            "lastModified": "2026-02-24T16:31:54.000Z",
            "sha": "abcdef0123456789",
            "pipeline_tag": "image-text-to-text",
        }
    ]
    payload_commits = [
        {
            "id": "abcdef0123456789",
            "title": "Update README.md",
            "message": "",
            "date": "2026-02-24T16:31:54.000Z",
        },
        {
            "id": "0011223344556677",
            "title": "Update README.md",
            "message": "",
            "date": "2026-02-24T15:31:54.000Z",
        },
    ]
    readme_prev = """
## Qwen3.5-35B-A3B
This model is available on Hugging Face.
"""
    readme_curr = """
## Qwen3.5-35B-A3B
This model is available on Hugging Face.
In particular, Qwen3.5-Flash corresponding to Qwen3.5-35B-A3B now supports 1M context length by default and official built-in tools.
"""

    def _fake_get(url, **_kwargs):
        if "/commits/" in url:
            return _Response(200, payload_commits, url=url)
        if "/tree/abcdef0123456789" in url:
            return _Response(200, [{"path": "README.md", "oid": "r2"}], url=url)
        if "/tree/0011223344556677" in url:
            return _Response(200, [{"path": "README.md", "oid": "r1"}], url=url)
        if "/resolve/abcdef0123456789/README.md" in url:
            return _Response(200, payload=[], url=url, text=readme_curr)
        if "/resolve/0011223344556677/README.md" in url:
            return _Response(200, payload=[], url=url, text=readme_prev)
        return _Response(200, payload_models, url=url)

    monkeypatch.setattr(hf, "_HF_COMMIT_CHANGE_CACHE", {})
    monkeypatch.setattr(hf, "_HF_TREE_CACHE", {})
    monkeypatch.setattr(hf.requests, "get", _fake_get)

    items = hf.fetch_hf_org_model_items("Qwen", token="", limit=5)
    assert len(items) == 1
    item = items[0]
    assert "context length" in item.title.lower()
    assert "built-in tools" in item.title.lower()
    assert "readme" not in item.title.lower()


def test_extract_semantic_from_readme_diff_ignores_html_table_noise():
    prev = "score row"
    curr = 'score row\n<td style="padding:7px;text-align:center">70.4</td>'
    summary = hf._extract_semantic_from_readme_diff(prev, curr)
    assert summary == ""


def test_get_all_hf_hub_items_dedupes_by_dedupe_key(monkeypatch):
    monkeypatch.setattr(hf, "HF_HUB_ENABLED", True)
    monkeypatch.setattr(hf, "get_hf_hub_orgs", lambda: [{"org": "Qwen"}, {"org": "deepseek-ai"}])

    item_a = hf.RssItem(
        title="A",
        link="https://huggingface.co/Qwen/Qwen3",
        pub_date="2026-02-24T10:00:00Z",
        description="a",
        dedupe_key="hf:qwen/qwen3:abc",
        callback_key="c_a",
        feed_url="hf:Qwen",
    )
    item_b = hf.RssItem(
        title="B",
        link="https://huggingface.co/Qwen/Qwen3",
        pub_date="2026-02-24T10:01:00Z",
        description="b",
        dedupe_key="hf:qwen/qwen3:abc",
        callback_key="c_b",
        feed_url="hf:deepseek-ai",
    )

    def _fake_fetch(org, **_kwargs):
        if org == "Qwen":
            return [item_a]
        if org == "deepseek-ai":
            return [item_b]
        return []

    monkeypatch.setattr(hf, "fetch_hf_org_model_items", _fake_fetch)

    items = hf.get_all_hf_hub_items()
    assert len(items) == 1
    assert items[0].description == "b"


def test_request_json_retries_after_timeout(monkeypatch):
    calls = {"n": 0}

    def _fake_get(url, **_kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise hf.requests.exceptions.Timeout("read timeout")
        return _Response(200, {"ok": True}, url=url)

    monkeypatch.setattr(hf.requests, "get", _fake_get)
    monkeypatch.setattr(hf.time, "sleep", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(hf, "_HF_REQUEST_MAX_RETRIES", 2)

    payload = hf._request_json("https://huggingface.co/api/models", token="", timeout=1)
    assert payload == {"ok": True}
    assert calls["n"] == 2


def test_fetch_hf_org_model_items_continues_when_single_model_probe_fails(monkeypatch):
    payload_models = [
        {"id": "Qwen/bad-model", "lastModified": "2026-02-27T00:00:00Z", "sha": "badsha"},
        {"id": "Qwen/good-model", "lastModified": "2026-02-27T00:01:00Z", "sha": "goodsha"},
    ]

    monkeypatch.setattr(hf, "_request_json", lambda *_args, **_kwargs: payload_models)

    def _fake_model_to_item(org, model, token, enrich_commit=True):
        model_id = (model or {}).get("id") or ""
        if model_id.endswith("bad-model"):
            raise RuntimeError("probe failed")
        return hf.RssItem(
            title=f"{org} updated good-model",
            link="https://huggingface.co/Qwen/good-model/tree/goodsha",
            pub_date="2026-02-27T00:01:00Z",
            description="desc",
            dedupe_key="hf:qwen/good-model:goodsha",
            callback_key="c_good",
            feed_url=f"hf:{org}",
            media_url="https://cdn-thumbnails.huggingface.co/social-thumbnails/models/Qwen/good-model.png",
            media_urls=["https://cdn-thumbnails.huggingface.co/social-thumbnails/models/Qwen/good-model.png"],
            video_url=None,
        )

    monkeypatch.setattr(hf, "_model_to_item", _fake_model_to_item)

    items = hf.fetch_hf_org_model_items("Qwen", token="", limit=5)
    assert len(items) == 1
    assert items[0].dedupe_key == "hf:qwen/good-model:goodsha"
