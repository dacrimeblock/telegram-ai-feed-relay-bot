# -*- coding: utf-8 -*-
import base64

import github_releases as gr
import pytest


class _Response:
    def __init__(self, status_code=200, payload=None, headers=None):
        self.status_code = status_code
        self._payload = payload if payload is not None else []
        self.headers = headers or {}

    def json(self):
        return self._payload


@pytest.fixture(autouse=True)
def _reset_github_release_caches(monkeypatch):
    monkeypatch.setattr(gr, "_GITHUB_HTTP_CACHE", {})
    monkeypatch.setattr(gr, "_GITHUB_CHANGELOG_PATH_CACHE", {})
    monkeypatch.setattr(gr, "_GITHUB_CHANGELOG_ITEM_CACHE", {})
    monkeypatch.setattr(gr, "_GITHUB_AWESOME_HEAD_CACHE", {})


def test_parse_github_repo_accepts_owner_repo_and_url():
    assert gr.parse_github_repo("openai/openai-python") == "openai/openai-python"
    assert gr.parse_github_repo("https://github.com/openai/openai-python") == "openai/openai-python"
    assert gr.parse_github_repo("https://github.com/openai/openai-python/releases") == "openai/openai-python"
    assert gr.parse_github_repo("not-a-repo") == ""
    assert gr.parse_github_repo("https://example.com/openai/openai-python") == ""


def test_fetch_repo_release_items_builds_rss_items_and_skips_prerelease(monkeypatch):
    payload = [
        {
            "html_url": "https://github.com/openai/openai-python/releases/tag/v2.1.0",
            "tag_name": "v2.1.0",
            "name": "OpenAI Python v2.1.0",
            "published_at": "2026-02-24T00:00:00Z",
            "prerelease": False,
            "draft": False,
            "body": "- Added async streaming improvements\n- Fixed retry behavior for 429\n- Improved typed responses",
        },
        {
            "html_url": "https://github.com/openai/openai-python/releases/tag/v2.2.0-rc1",
            "tag_name": "v2.2.0-rc1",
            "name": "v2.2.0-rc1",
            "published_at": "2026-02-24T01:00:00Z",
            "prerelease": True,
            "draft": False,
            "body": "- RC notes",
        },
    ]

    monkeypatch.setattr(gr.requests, "get", lambda *args, **kwargs: _Response(200, payload))
    items = gr.fetch_repo_release_items(
        "openai/openai-python",
        token="",
        limit=6,
        include_prerelease=False,
    )

    assert len(items) == 1
    item = items[0]
    assert item.link.endswith("/v2.1.0")
    assert item.feed_url == "github:openai/openai-python"
    assert "openai/openai-python released v2.1.0" in item.title.lower()
    assert "Added async streaming improvements" in item.description


def test_get_all_github_release_items_dedupes_by_link(monkeypatch):
    monkeypatch.setattr(
        gr,
        "get_github_repos",
        lambda: [{"repo": "openai/openai-python"}, {"repo": "anthropics/anthropic-sdk-python"}],
    )
    monkeypatch.setattr(gr, "get_awesome_github_repos", lambda: [])

    item_a = gr.RssItem(
        title="A",
        link="https://github.com/openai/openai-python/releases/tag/v2.1.0",
        pub_date="2026-02-24T00:00:00Z",
        description="a",
        dedupe_key="https://github.com/openai/openai-python/releases/tag/v2.1.0",
        callback_key="c_a",
        feed_url="github:openai/openai-python",
    )
    item_b = gr.RssItem(
        title="B",
        link="https://github.com/openai/openai-python/releases/tag/v2.1.0",
        pub_date="2026-02-24T00:01:00Z",
        description="b",
        dedupe_key="https://github.com/openai/openai-python/releases/tag/v2.1.0",
        callback_key="c_b",
        feed_url="github:anthropics/anthropic-sdk-python",
    )

    def _fake_fetch(repo, **_kwargs):
        if repo == "openai/openai-python":
            return [item_a]
        if repo == "anthropics/anthropic-sdk-python":
            return [item_b]
        return []

    monkeypatch.setattr(gr, "fetch_repo_release_items", _fake_fetch)
    monkeypatch.setattr(gr, "fetch_repo_changelog_item", lambda *_args, **_kwargs: None)

    items = gr.get_all_github_release_items()
    assert len(items) == 1
    assert items[0].description == "b"


def test_get_all_github_release_items_honors_main_and_awesome_flags(monkeypatch):
    monkeypatch.setattr(gr, "get_github_repos", lambda: [{"repo": "openai/openai-python"}])
    monkeypatch.setattr(gr, "get_awesome_github_repos", lambda: [{"repo": "e2b-dev/awesome-ai-agents"}])
    release_calls = []
    changelog_calls = []
    awesome_calls = []

    def _fake_fetch(repo, *, feed_prefix="github", **_kwargs):
        release_calls.append((repo, feed_prefix))
        return [
            gr.RssItem(
                title=f"{repo} ({feed_prefix})",
                link=f"https://github.com/{repo}/releases/tag/v1.0.0",
                pub_date="2026-02-24T00:00:00Z",
                description="desc",
                dedupe_key=f"{feed_prefix}:{repo}",
                callback_key=f"c_{feed_prefix}",
                feed_url=f"{feed_prefix}:{repo}",
            )
        ]

    def _fake_changelog(repo, *, feed_prefix="github", **_kwargs):
        changelog_calls.append((repo, feed_prefix))
        return None

    def _fake_awesome(repo, **_kwargs):
        awesome_calls.append(repo)
        return gr.RssItem(
            title=f"{repo} added new community resources",
            link=f"https://github.com/{repo}/compare/base...head",
            pub_date="2026-03-03T00:00:00Z",
            description="New community additions: Prompt packs",
            dedupe_key=f"github_awesome_commit:{repo}:head",
            callback_key="c_awesome",
            feed_url=f"github_awesome:{repo}",
        )

    monkeypatch.setattr(gr, "fetch_repo_release_items", _fake_fetch)
    monkeypatch.setattr(gr, "fetch_repo_changelog_item", _fake_changelog)
    monkeypatch.setattr(gr, "fetch_repo_awesome_commit_item", _fake_awesome)

    main_only = gr.get_all_github_release_items(include_main=True, include_awesome=False)
    assert len(main_only) == 1
    assert main_only[0].feed_url == "github:openai/openai-python"
    assert release_calls == [("openai/openai-python", "github")]
    assert changelog_calls == [("openai/openai-python", "github")]
    assert awesome_calls == []

    release_calls.clear()
    changelog_calls.clear()
    awesome_only = gr.get_all_github_release_items(include_main=False, include_awesome=True)
    assert len(awesome_only) == 1
    assert awesome_only[0].feed_url == "github_awesome:e2b-dev/awesome-ai-agents"
    assert release_calls == []
    assert changelog_calls == []
    assert awesome_calls == ["e2b-dev/awesome-ai-agents"]


def test_fetch_repo_changelog_item_builds_event_from_latest_changelog_commit(monkeypatch):
    repo = "anthropics/claude-code"
    commit_sha = "abc123def456"
    changelog_body = """
# Changelog

## 2.1.51
- Added quick MCP approvals
- Improved slash command completion
- Fixed streaming timeout edge case

## 2.1.50
- Previous release
""".strip()

    def _fake_get(url, headers=None, timeout=20):
        if "/commits?" in url and "path=CHANGELOG.md" in url:
            return _Response(
                200,
                [
                    {
                        "sha": commit_sha,
                        "commit": {"committer": {"date": "2026-02-24T03:11:00Z"}},
                    }
                ],
            )
        if f"/contents/CHANGELOG.md?ref={commit_sha}" in url:
            encoded = base64.b64encode(changelog_body.encode("utf-8")).decode("ascii")
            return _Response(200, {"encoding": "base64", "content": encoded})
        return _Response(404, {"message": "Not Found"})

    monkeypatch.setattr(gr.requests, "get", _fake_get)

    item = gr.fetch_repo_changelog_item(repo)
    assert item is not None
    assert item.feed_url == f"github:{repo}"
    assert item.title == "anthropics/claude-code released v2.1.51"
    assert "quick MCP approvals" in item.description
    assert item.description.startswith("Release highlights:")
    assert f"/blob/{commit_sha}/CHANGELOG.md" in item.link


def test_fetch_repo_awesome_commit_item_extracts_added_bullets_from_compare(monkeypatch):
    repo = "e2b-dev/awesome-ai-agents"
    head_sha = "abcdef123456"
    base_sha = "987654fedcba"

    def _fake_get(url, headers=None, timeout=20):
        if url.endswith("/commits?per_page=10"):
            return _Response(
                200,
                [
                    {
                        "sha": head_sha,
                        "html_url": f"https://github.com/{repo}/commit/{head_sha}",
                        "commit": {
                            "message": "Add new agent examples and prompt resources",
                            "author": {"date": "2026-03-03T00:00:00Z"},
                        },
                    },
                    {"sha": base_sha, "commit": {"message": "previous", "author": {"date": "2026-03-02T00:00:00Z"}}},
                ],
            )
        if url.endswith(f"/commits/{head_sha}"):
            return _Response(
                200,
                {
                    "files": [
                        {
                            "filename": "README.md",
                            "patch": "\n".join(
                                [
                                    "@@ -1,3 +1,5 @@",
                                    "+- Added Claude Code automation playbook",
                                    "+- New prompt templates for bug triage",
                                ]
                            ),
                        },
                        {
                            "filename": "scripts/build.sh",
                            "patch": "@@ -1 +1 @@\n+echo 'ignore non-doc changes'",
                        },
                    ]
                },
            )
        return _Response(404, {"message": "Not Found"})

    monkeypatch.setattr(gr.requests, "get", _fake_get)

    item = gr.fetch_repo_awesome_commit_item(repo)
    assert item is not None
    assert item.feed_url == f"github_awesome:{repo}"
    assert item.link.endswith(f"/commit/{head_sha}")
    assert "added new community" in item.title
    assert "Claude Code automation playbook" in item.description
    assert "commit" not in item.description.lower()
    assert "readme" not in item.description.lower()
    assert item.dedupe_key == f"github_awesome_commit:{repo}:{head_sha}"


def test_fetch_repo_awesome_commit_item_extracts_table_rows_with_prompt_agent_context(monkeypatch):
    repo = "youmind-openlab/awesome-nano-banana-pro-prompts"
    head_sha = "a1b2c3d4e5f6"
    base_sha = "001122334455"

    def _fake_get(url, headers=None, timeout=20):
        if url.endswith("/commits?per_page=10"):
            return _Response(
                200,
                [
                    {
                        "sha": head_sha,
                        "html_url": f"https://github.com/{repo}/commit/{head_sha}",
                        "commit": {
                            "message": "Add prompt workflows and agent resources",
                            "author": {"date": "2026-03-03T01:00:00Z"},
                        },
                    },
                    {"sha": base_sha, "commit": {"message": "previous", "author": {"date": "2026-03-02T01:00:00Z"}}},
                ],
            )
        if url.endswith(f"/commits/{head_sha}"):
            return _Response(
                200,
                {
                    "files": [
                        {
                            "filename": "README.md",
                            "patch": "\n".join(
                                [
                                    "@@ -10,0 +11,4 @@",
                                    "+## Prompt & Agent workflows",
                                    "+| Item | Description |",
                                    "+| --- | --- |",
                                    "+| [OpenClaw Sales Agent](https://github.com/openclaw/openclaw) | End-to-end agent workflow for lead qualification and outreach |",
                                ]
                            ),
                        }
                    ]
                },
            )
        return _Response(404, {"message": "Not Found"})

    monkeypatch.setattr(gr.requests, "get", _fake_get)

    item = gr.fetch_repo_awesome_commit_item(repo)
    assert item is not None
    assert "OpenClaw Sales Agent" in item.description
    assert "lead qualification and outreach" in item.description
    assert "readme" not in item.description.lower()
    assert "commit" not in item.description.lower()


def test_fetch_repo_changelog_item_dedupe_is_stable_for_same_version_across_commits(monkeypatch):
    repo = "openclaw/openclaw"
    changelog_body = """
# Changelog

## 2026.2.25
- Android/Chat: improve streaming delivery handling
""".strip()

    state = {"sha": "aaa111"}

    def _fake_get(url, headers=None, timeout=20):
        if "/commits?" in url and "path=CHANGELOG.md" in url:
            return _Response(
                200,
                [
                    {
                        "sha": state["sha"],
                        "commit": {"committer": {"date": "2026-02-26T04:00:00Z"}},
                    }
                ],
            )
        if f"/contents/CHANGELOG.md?ref={state['sha']}" in url:
            encoded = base64.b64encode(changelog_body.encode("utf-8")).decode("ascii")
            return _Response(200, {"encoding": "base64", "content": encoded})
        return _Response(404, {"message": "Not Found"})

    monkeypatch.setattr(gr.requests, "get", _fake_get)

    first = gr.fetch_repo_changelog_item(repo)
    assert first is not None
    first_dedupe = first.dedupe_key
    first_callback = first.callback_key
    assert first_dedupe == "github_changelog:openclaw/openclaw:changelog.md:v2026.2.25"

    state["sha"] = "bbb222"
    second = gr.fetch_repo_changelog_item(repo)
    assert second is not None
    assert second.dedupe_key == first_dedupe
    assert second.callback_key == first_callback


def test_request_json_uses_etag_cache_on_304(monkeypatch):
    calls = {"count": 0, "if_none_match": []}

    def _fake_get(_url, headers=None, timeout=20):
        calls["count"] += 1
        calls["if_none_match"].append((headers or {}).get("If-None-Match"))
        if calls["count"] == 1:
            return _Response(200, [{"id": 1}], headers={"ETag": '"abc123"'})
        return _Response(304, None, headers={"ETag": '"abc123"'})

    monkeypatch.setattr(gr.requests, "get", _fake_get)

    first = gr._request_json("https://api.github.com/repos/openai/openai-python/releases?per_page=6", token="tok")
    second = gr._request_json("https://api.github.com/repos/openai/openai-python/releases?per_page=6", token="tok")

    assert first == [{"id": 1}]
    assert second == [{"id": 1}]
    assert calls["if_none_match"] == [None, '"abc123"']


def test_fetch_repo_changelog_item_reuses_cached_item_when_sha_unchanged(monkeypatch):
    repo = "anthropics/claude-code"
    commit_sha = "abc123def456"
    calls = {"contents": 0}
    changelog_body = "# Changelog\n\n## 2.1.51\n- Added quick MCP approvals"

    def _fake_get(url, headers=None, timeout=20):
        if "/commits?" in url and "path=CHANGELOG.md" in url:
            return _Response(
                200,
                [{"sha": commit_sha, "commit": {"committer": {"date": "2026-02-24T03:11:00Z"}}}],
                headers={"ETag": '"commit-etag"'},
            )
        if f"/contents/CHANGELOG.md?ref={commit_sha}" in url:
            calls["contents"] += 1
            encoded = base64.b64encode(changelog_body.encode("utf-8")).decode("ascii")
            return _Response(200, {"encoding": "base64", "content": encoded}, headers={"ETag": '"content-etag"'})
        return _Response(404, {"message": "Not Found"})

    monkeypatch.setattr(gr.requests, "get", _fake_get)

    first = gr.fetch_repo_changelog_item(repo)
    second = gr.fetch_repo_changelog_item(repo)

    assert first is not None
    assert second is not None
    assert first.link == second.link
    assert calls["contents"] == 1


def test_fetch_repo_awesome_commit_item_skips_commit_details_when_head_unchanged(monkeypatch):
    repo = "e2b-dev/awesome-ai-agents"
    head_sha = "abcdef123456"
    calls = {"details": 0}

    def _fake_get(url, headers=None, timeout=20):
        if url.endswith("/commits?per_page=10"):
            return _Response(
                200,
                [
                    {
                        "sha": head_sha,
                        "html_url": f"https://github.com/{repo}/commit/{head_sha}",
                        "commit": {
                            "message": "Add new agent examples and prompt resources",
                            "author": {"date": "2026-03-03T00:00:00Z"},
                        },
                    }
                ],
                headers={"ETag": '"awesome-head-etag"'},
            )
        if url.endswith(f"/commits/{head_sha}"):
            calls["details"] += 1
            return _Response(
                200,
                {
                    "files": [
                        {
                            "filename": "README.md",
                            "patch": "@@ -1,0 +1,1 @@\n+- Added Claude Code automation playbook",
                        }
                    ]
                },
                headers={"ETag": '"awesome-detail-etag"'},
            )
        return _Response(404, {"message": "Not Found"})

    monkeypatch.setattr(gr.requests, "get", _fake_get)

    first = gr.fetch_repo_awesome_commit_item(repo)
    second = gr.fetch_repo_awesome_commit_item(repo)

    assert first is not None
    assert second is not None
    assert first.link == second.link
    assert calls["details"] == 1


def test_request_json_rate_limit_enables_cooldown_and_skips_subsequent_calls(monkeypatch):
    calls = {"count": 0}

    def _fake_get(*_args, **_kwargs):
        calls["count"] += 1
        return _Response(
            403,
            {"message": "API rate limit exceeded"},
            headers={"X-RateLimit-Remaining": "0"},
        )

    monkeypatch.setattr(gr.requests, "get", _fake_get)
    monkeypatch.setattr(gr, "_GITHUB_RATE_LIMIT_COOLDOWN_UNTIL", 0.0)
    monkeypatch.setattr(gr, "_GITHUB_RATE_LIMIT_COOLDOWN_SECONDS", 9999)
    monkeypatch.setattr(gr, "_GITHUB_RATE_LIMIT_RESET_TS", 0.0)
    monkeypatch.setattr(gr, "_GITHUB_RATE_LIMIT_REMAINING", None)

    first = gr.fetch_repo_release_items("openai/openai-python")
    second = gr.fetch_repo_release_items("anthropics/anthropic-sdk-python")

    assert first == []
    assert second == []
    assert calls["count"] == 1


def test_request_json_recovers_after_rate_limit_reset(monkeypatch):
    calls = {"count": 0}
    now = {"value": 100.0}

    def _fake_time():
        return now["value"]

    def _fake_get(*_args, **_kwargs):
        calls["count"] += 1
        if calls["count"] == 1:
            return _Response(
                403,
                {"message": "API rate limit exceeded"},
                headers={"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "105"},
            )
        return _Response(
            200,
            [],
            headers={"X-RateLimit-Remaining": "4999", "X-RateLimit-Reset": "3600"},
        )

    monkeypatch.setattr(gr.requests, "get", _fake_get)
    monkeypatch.setattr(gr.time, "time", _fake_time)
    monkeypatch.setattr(gr, "_GITHUB_RATE_LIMIT_COOLDOWN_UNTIL", 0.0)
    monkeypatch.setattr(gr, "_GITHUB_RATE_LIMIT_COOLDOWN_SECONDS", 9999)
    monkeypatch.setattr(gr, "_GITHUB_RATE_LIMIT_RESET_TS", 0.0)
    monkeypatch.setattr(gr, "_GITHUB_RATE_LIMIT_REMAINING", None)

    first = gr.fetch_repo_release_items("openai/openai-python")
    now["value"] = 101.0
    second = gr.fetch_repo_release_items("anthropics/anthropic-sdk-python")
    now["value"] = 106.0
    third = gr.fetch_repo_release_items("openai/openai-node")

    assert first == []
    assert second == []
    assert third == []
    assert calls["count"] == 2
    assert gr._GITHUB_RATE_LIMIT_REMAINING == 4999
