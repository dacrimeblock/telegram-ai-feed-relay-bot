# -*- coding: utf-8 -*-
import base64
import hashlib
import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Optional
from urllib.parse import quote

import requests

from config import (
    GITHUB_API_TOKEN,
    GITHUB_RELEASES_FETCH_LIMIT,
    GITHUB_RELEASES_INCLUDE_PRERELEASE,
    get_awesome_github_repos,
    get_github_repos,
)
from rss import RssItem, _normalize_link_for_dedupe
from storage import record_fetch_incident

logger = logging.getLogger("rss-mod-bot")
_GITHUB_API_URL = "https://api.github.com"
_USER_AGENT = "AI Feed RelayBot/1.0 (+https://github.com)"
_MD_IMAGE_RE = re.compile(r"!\[[^\]]*\]\([^)]+\)")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\((?:[^)]*)\)")
_MD_INLINE_CODE_RE = re.compile(r"`([^`]+)`")
_MD_HTML_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")
_VERSION_RE = re.compile(r"\bv?\d+\.\d+\.\d+(?:[-.][A-Za-z0-9]+)?\b")
_HEADER_RE = re.compile(r"^\s*#{1,4}\s*(.+?)\s*$")
_RATE_LIMIT_MSG_RE = re.compile(r"rate\s+limit", flags=re.I)
_CHANGELOG_PATHS = (
    "CHANGELOG.md",
    "CHANGELOG",
    "docs/CHANGELOG.md",
    "docs/changelog.md",
)
_AWESOME_MD_PATH_RE = re.compile(
    r"(?i)(^readme\.md$|(^|/)docs/.+\.md$|(^|/)prompts?/.+\.md$|(^|/)awesome[^/]*\.md$|(^|/)guides?/.+\.md$)"
)
_LIST_MARKER_RE = re.compile(r"^(?:[-*]|\d+[.)])\s+")
_AWESOME_BULLET_RE = re.compile(r"^\+\s*(?:[-*]|\d+[.)])\s+(.+)$")
_AWESOME_HINT_RE = re.compile(r"\b(prompt|use[ -]?case|agent|workflow|guide|template|playbook|tool)\b", flags=re.I)
_AWESOME_TABLE_DIVIDER_RE = re.compile(r"^\|?[:\-\s|]+\|?$")
_AWESOME_TABLE_CELL_DIVIDER_RE = re.compile(r"^[:\-]+$")
_AWESOME_GENERIC_COMMIT_RE = re.compile(
    r"(?i)^(docs?:|chore:|style:|ci:|workflow updated|update readme|readme update|docs update)"
)
_AWESOME_SIGNAL_RE = re.compile(
    r"(?i)\b(add(?:ed|s)?|new|introduc(?:e|ed|es)|includ(?:e|ed|es)|support(?:s|ed)?|example|prompt|use[ -]?case|agent|workflow|template|playbook|tool|tips?|best practice|hack|recipe|automation|starter|boilerplate|snippet)\b"
)
_AWESOME_NOISE_RE = re.compile(
    r"(?i)\b(contact us|follow us|discord|x \(twitter\)|twitter|sponsor|advert|donat|license|copyright|badge|stars?|fork)\b"
)
_AWESOME_META_UPDATE_RE = re.compile(
    r"(?i)\b(readme(?:\.md)?|docs?|documentation|changelog|file|files|commit|commits|typo|format|formatting|whitespace|lint|ci|table of contents|toc)\b"
)
_GITHUB_RATE_LIMIT_COOLDOWN_SECONDS = 1800
_GITHUB_RATE_LIMIT_COOLDOWN_UNTIL = 0.0
_AWESOME_COMMITS_SCAN_LIMIT = 10
_GITHUB_REQUEST_RETRY_ATTEMPTS = 3
_GITHUB_REQUEST_RETRY_BACKOFF = 1.0
_GITHUB_RETRYABLE_STATUSES = {429, 500, 502, 503, 504}
_GITHUB_PARALLEL_WORKERS = 8
_GITHUB_RATE_LIMIT_REMAINING: Optional[int] = None
_GITHUB_RATE_LIMIT_RESET_TS = 0.0
_GITHUB_HTTP_CACHE: dict[str, dict] = {}
_GITHUB_CHANGELOG_PATH_CACHE: dict[str, tuple[str, float]] = {}
_GITHUB_CHANGELOG_ITEM_CACHE: dict[str, tuple[str, Optional[RssItem]]] = {}
_GITHUB_AWESOME_HEAD_CACHE: dict[str, tuple[str, Optional[RssItem]]] = {}
_GITHUB_CHANGELOG_PATH_TTL_SECONDS = 86400
_GITHUB_CHANGELOG_NEGATIVE_PATH_TTL_SECONDS = 1800


def _short_callback_key(dedupe_key: str) -> str:
    if len(dedupe_key) <= 48:
        return dedupe_key
    digest = hashlib.sha1(dedupe_key.encode("utf-8")).hexdigest()[:12]
    return f"s_{digest}"


def parse_github_repo(token: str) -> str:
    raw = (token or "").strip()
    if not raw:
        return ""
    if raw.startswith(("https://", "http://")):
        try:
            parsed = requests.utils.urlparse(raw)
            host = (parsed.netloc or "").lower()
            if host not in {"github.com", "www.github.com"}:
                return ""
            parts = [part.strip() for part in (parsed.path or "").split("/") if part.strip()]
            if len(parts) < 2:
                return ""
            raw = f"{parts[0]}/{parts[1]}"
        except Exception:
            return ""
    raw = raw.strip().strip("/")
    if raw.endswith(".git"):
        raw = raw[:-4]
    if raw.count("/") != 1:
        return ""
    owner, repo = raw.split("/", 1)
    owner = owner.strip()
    repo = repo.strip()
    if not owner or not repo:
        return ""
    valid = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
    out = f"{owner}/{repo}"
    return out if valid.match(out) else ""


def _markdown_to_text(text: str) -> str:
    out = (text or "").replace("\r", "\n")
    out = re.sub(r"```[\s\S]*?```", " ", out)
    out = _MD_IMAGE_RE.sub(" ", out)
    out = _MD_LINK_RE.sub(r"\1", out)
    out = _MD_INLINE_CODE_RE.sub(r"\1", out)
    out = _MD_HTML_RE.sub(" ", out)
    out = out.replace("- [x]", "- ").replace("- [X]", "- ").replace("- [ ]", "- ")
    out = _WS_RE.sub(" ", out)
    return out.strip()


def _extract_release_highlights(body: str, max_points: int = 5) -> list[str]:
    if not (body or "").strip():
        return []
    points = []
    seen = set()
    for raw_line in (body or "").splitlines():
        line = (raw_line or "").strip()
        if not line:
            continue
        if not re.match(r"^\s*[-*+]\s+", line):
            continue
        line = re.sub(r"^\s*[-*+]\s+", "", line)
        line = _markdown_to_text(line).strip(" .;:-")
        if len(line) < 12:
            continue
        key = line.lower()
        if key in seen:
            continue
        seen.add(key)
        points.append(line)
        if len(points) >= max_points:
            return points
    clean_body = _markdown_to_text(body)
    for sentence in re.split(r"(?<=[.!?])\s+", clean_body):
        line = (sentence or "").strip(" .;:-")
        if len(line) < 24:
            continue
        key = line.lower()
        if key in seen:
            continue
        seen.add(key)
        points.append(line)
        if len(points) >= max_points:
            break
    return points


def _build_description(repo: str, tag: str, body: str) -> str:
    points = _extract_release_highlights(body, max_points=5)
    if points:
        prefix = f"Release notes for {repo} {tag}: " if tag else f"Release notes for {repo}: "
        summary = "; ".join(points)
        return (prefix + summary)[:1200]
    clean = _markdown_to_text(body)
    if clean:
        return clean[:1200]
    return ""


def _extract_version_token(text: str) -> str:
    m = _VERSION_RE.search((text or "").strip())
    if not m:
        return ""
    token = (m.group(0) or "").strip()
    if not token:
        return ""
    return token if token.lower().startswith("v") else f"v{token}"


def _extract_changelog_snapshot(body: str, max_points: int = 5) -> tuple[str, list[str]]:
    if not (body or "").strip():
        return "", []
    lines = (body or "").splitlines()
    version = ""
    start_idx = -1
    end_idx = len(lines)
    for idx, line in enumerate(lines):
        m = _HEADER_RE.match(line or "")
        if not m:
            continue
        heading = (m.group(1) or "").strip()
        token = _extract_version_token(heading)
        if not token:
            continue
        version = token
        start_idx = idx + 1
        for j in range(start_idx, len(lines)):
            if _HEADER_RE.match(lines[j] or ""):
                end_idx = j
                break
        break
    section = "\n".join(lines[start_idx:end_idx]) if start_idx >= 0 else body
    highlights = _extract_release_highlights(section, max_points=max_points)
    if not version:
        version = _extract_version_token(body)
    return version, highlights


def _changelog_dedupe_key(repo: str, path: str, version: str, link: str) -> str:
    """Stable dedupe for changelog items.

    If a version is detected, dedupe by (repo, path, version) so repeated edits of the
    same release section do not generate new moderation candidates.
    """
    repo_norm = parse_github_repo(repo)
    path_norm = (path or "").strip().lstrip("/")
    version_norm = (version or "").strip().lower()
    if repo_norm and path_norm and version_norm:
        return f"github_changelog:{repo_norm.lower()}:{path_norm.lower()}:{version_norm}"
    return _normalize_link_for_dedupe(link)


def _release_to_item(repo: str, release: dict, *, feed_prefix: str = "github") -> Optional[RssItem]:
    link = (release.get("html_url") or "").strip()
    if not link:
        return None
    tag = (release.get("tag_name") or "").strip()
    name = (release.get("name") or "").strip()
    pub_date = (release.get("published_at") or release.get("created_at") or "").strip()
    body = (release.get("body") or "").strip()
    if tag and name and tag.lower() != name.lower():
        title = f"{repo} released {tag}: {name}"
    elif tag:
        title = f"{repo} released {tag}"
    elif name:
        title = f"{repo} released {name}"
    else:
        title = f"{repo} published a new release"
    description = _build_description(repo, tag or name, body)
    dedupe_key = _normalize_link_for_dedupe(link)
    callback_key = "c_" + _short_callback_key(dedupe_key)
    return RssItem(
        title=title,
        link=link,
        pub_date=pub_date,
        description=description,
        dedupe_key=dedupe_key,
        callback_key=callback_key,
        feed_url=f"{feed_prefix}:{repo}",
        media_url=None,
        media_urls=[],
        video_url=None,
    )


def _request_json(url: str, token: str, timeout: int = 20, *, quiet_404: bool = False):
    global _GITHUB_RATE_LIMIT_COOLDOWN_UNTIL, _GITHUB_RATE_LIMIT_REMAINING, _GITHUB_RATE_LIMIT_RESET_TS
    now = time.time()
    if now < _GITHUB_RATE_LIMIT_COOLDOWN_UNTIL:
        return None
    if _GITHUB_RATE_LIMIT_REMAINING is not None and _GITHUB_RATE_LIMIT_REMAINING <= 5:
        if _GITHUB_RATE_LIMIT_RESET_TS > now:
            pause_s = max(1, int(_GITHUB_RATE_LIMIT_RESET_TS - now))
            logger.warning(
                "github_releases: pre-check rate-limit remaining=%d, pausing until reset in %ss",
                _GITHUB_RATE_LIMIT_REMAINING,
                pause_s,
            )
            _GITHUB_RATE_LIMIT_COOLDOWN_UNTIL = max(_GITHUB_RATE_LIMIT_COOLDOWN_UNTIL, _GITHUB_RATE_LIMIT_RESET_TS)
            return None
        _GITHUB_RATE_LIMIT_REMAINING = None
        _GITHUB_RATE_LIMIT_RESET_TS = 0.0
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": _USER_AGENT,
    }
    cache_row = _GITHUB_HTTP_CACHE.get(url) or {}
    etag = (cache_row.get("etag") or "").strip()
    if etag:
        headers["If-None-Match"] = etag
    if token:
        headers["Authorization"] = f"Bearer {token}"

    for attempt in range(1, _GITHUB_REQUEST_RETRY_ATTEMPTS + 1):
        try:
            response = requests.get(url, headers=headers, timeout=timeout)
        except Exception as e:
            if attempt < _GITHUB_REQUEST_RETRY_ATTEMPTS:
                sleep_s = _GITHUB_REQUEST_RETRY_BACKOFF * (2 ** (attempt - 1))
                logger.info("github_releases: retry %d/%d for %s after %.1fs: %s", attempt, _GITHUB_REQUEST_RETRY_ATTEMPTS, (url or "")[:100], sleep_s, e)
                time.sleep(sleep_s)
                continue
            logger.warning("github_releases: request failed url=%s attempts=%d err=%s", (url or "")[:160], _GITHUB_REQUEST_RETRY_ATTEMPTS, e)
            return None

        remaining_hdr = (response.headers.get("X-RateLimit-Remaining") or "").strip()
        if remaining_hdr.isdigit():
            _GITHUB_RATE_LIMIT_REMAINING = int(remaining_hdr)
        reset_hdr = (response.headers.get("X-RateLimit-Reset") or "").strip()
        if reset_hdr.isdigit():
            _GITHUB_RATE_LIMIT_RESET_TS = float(reset_hdr)

        if response.status_code == 304:
            cached_data = cache_row.get("data")
            if cached_data is not None:
                return cached_data
            return None

        if response.status_code < 400:
            try:
                data = response.json()
            except Exception as e:
                logger.warning("github_releases: invalid json from %s: %s", (url or "")[:160], e)
                return None
            resp_etag = (response.headers.get("ETag") or "").strip()
            if resp_etag:
                _GITHUB_HTTP_CACHE[url] = {
                    "etag": resp_etag,
                    "data": data,
                }
            return data

        if quiet_404 and response.status_code == 404:
            return None

        if response.status_code in _GITHUB_RETRYABLE_STATUSES and attempt < _GITHUB_REQUEST_RETRY_ATTEMPTS:
            sleep_s = _GITHUB_REQUEST_RETRY_BACKOFF * (2 ** (attempt - 1))
            logger.info("github_releases: retry %d/%d status=%d for %s", attempt, _GITHUB_REQUEST_RETRY_ATTEMPTS, response.status_code, (url or "")[:100])
            time.sleep(sleep_s)
            continue

        if response.status_code == 403:
            message = ""
            try:
                payload = response.json()
                if isinstance(payload, dict):
                    message = str(payload.get("message") or "")
            except Exception:
                message = ""
            if remaining_hdr == "0" or _RATE_LIMIT_MSG_RE.search(message or ""):
                now = time.time()
                reset_ts = _GITHUB_RATE_LIMIT_RESET_TS if _GITHUB_RATE_LIMIT_RESET_TS > now else 0.0
                _GITHUB_RATE_LIMIT_COOLDOWN_UNTIL = max(
                    _GITHUB_RATE_LIMIT_COOLDOWN_UNTIL,
                    reset_ts or (now + _GITHUB_RATE_LIMIT_COOLDOWN_SECONDS),
                )
                _GITHUB_RATE_LIMIT_REMAINING = 0
                logger.warning(
                    "github_releases: rate-limit cooldown enabled until %s",
                    int(_GITHUB_RATE_LIMIT_COOLDOWN_UNTIL),
                )
                try:
                    record_fetch_incident("github_rate_limit", url[:120], message or "403 rate limit")
                except Exception:
                    pass
                return None

        logger.warning(
            "github_releases: request failed status=%s url=%s",
            response.status_code,
            (url or "")[:160],
        )
        return None
    return None


def _fetch_latest_commit_for_path(repo: str, path: str, token: str) -> tuple[str, str]:
    safe_path = quote((path or "").strip().lstrip("/"), safe="/")
    if not safe_path:
        return "", ""
    url = f"{_GITHUB_API_URL}/repos/{repo}/commits?path={safe_path}&per_page=1"
    data = _request_json(url, token, quiet_404=True)
    if not isinstance(data, list) or not data:
        return "", ""
    first = data[0] if isinstance(data[0], dict) else {}
    sha = (first.get("sha") or "").strip()
    commit = first.get("commit") if isinstance(first.get("commit"), dict) else {}
    committer = commit.get("committer") if isinstance(commit.get("committer"), dict) else {}
    author = commit.get("author") if isinstance(commit.get("author"), dict) else {}
    stamp = (committer.get("date") or author.get("date") or "").strip()
    return sha, stamp


def _fetch_file_content(repo: str, path: str, ref: str, token: str) -> str:
    safe_path = quote((path or "").strip().lstrip("/"), safe="/")
    if not safe_path:
        return ""
    ref_q = quote((ref or "").strip())
    url = f"{_GITHUB_API_URL}/repos/{repo}/contents/{safe_path}?ref={ref_q}"
    data = _request_json(url, token, quiet_404=True)
    if not isinstance(data, dict):
        return ""
    encoding = (data.get("encoding") or "").strip().lower()
    content = (data.get("content") or "")
    if encoding == "base64" and content:
        try:
            return base64.b64decode(content.encode("utf-8"), validate=False).decode("utf-8", errors="ignore")
        except Exception as e:
            logger.warning(
                "github_releases: failed to decode base64 content repo=%s path=%s err=%s",
                repo,
                path,
                e,
            )
            return ""
    if isinstance(content, str):
        return content
    return ""


def _fetch_latest_commits(repo: str, token: str, per_page: int = 2) -> list[dict]:
    n = max(1, min(10, int(per_page or 2)))
    url = f"{_GITHUB_API_URL}/repos/{repo}/commits?per_page={n}"
    data = _request_json(url, token, quiet_404=True)
    if isinstance(data, list):
        return [row for row in data if isinstance(row, dict)]
    return []


def _fetch_commit_details(repo: str, sha: str, token: str) -> dict:
    commit_sha = (sha or "").strip()
    if not commit_sha:
        return {}
    safe_sha = quote(commit_sha, safe="")
    url = f"{_GITHUB_API_URL}/repos/{repo}/commits/{safe_sha}"
    data = _request_json(url, token, quiet_404=True)
    return data if isinstance(data, dict) else {}


def _is_awesome_doc_path(path: str) -> bool:
    p = (path or "").strip().lstrip("./")
    return bool(p and _AWESOME_MD_PATH_RE.search(p))


def _clean_added_line(text: str) -> str:
    raw = (text or "").strip()
    if not raw:
        return ""
    if raw.startswith("|") and raw.count("|") >= 2:
        cells = []
        for cell in raw.strip("|").split("|"):
            normalized = _markdown_to_text(cell).strip(" .;:-")
            if not normalized or _AWESOME_TABLE_CELL_DIVIDER_RE.match(normalized):
                continue
            cells.append(normalized)
        if len(cells) >= 2:
            raw = f"{cells[0]} - {cells[1]}"
        elif cells:
            raw = cells[0]
        else:
            return ""
    raw = _LIST_MARKER_RE.sub("", raw)
    raw = _markdown_to_text(raw)
    raw = raw.strip(" .;:-\"'`")
    if len(raw) < 16:
        return ""
    if raw.lower().startswith(("http://", "https://")):
        return ""
    return raw[:220]


def _is_actionable_awesome_point(point: str, *, raw_line: str = "", section_hint: str = "") -> bool:
    text = (point or "").strip()
    if not text:
        return False
    if _AWESOME_NOISE_RE.search(text):
        return False
    has_signal = bool(_AWESOME_SIGNAL_RE.search(text))
    has_hint = bool(_AWESOME_HINT_RE.search(text))
    section_has_hint = bool(_AWESOME_HINT_RE.search(section_hint or ""))
    line_l = (raw_line or "").lower()
    has_link = bool(_MD_LINK_RE.search(raw_line or "") or "http://" in line_l or "https://" in line_l)
    if _AWESOME_META_UPDATE_RE.search(text) and not (has_hint or section_has_hint):
        return False
    if has_signal:
        return True
    if has_link and (has_hint or section_has_hint):
        return True
    if has_link and len(text) >= 60 and (" - " in text or " | " in text):
        return True
    return False


def _extract_awesome_added_bullets(patch: str, max_points: int = 6) -> list[str]:
    if not (patch or "").strip():
        return []
    out: list[str] = []
    seen = set()
    section_hint = ""
    for line in (patch or "").splitlines():
        raw_line = (line or "")
        if raw_line and raw_line[0] in {"+", "-", " "}:
            context = raw_line[1:].strip()
        else:
            context = raw_line.strip()
        if context.startswith("#"):
            section_hint = _markdown_to_text(re.sub(r"^#+\s*", "", context))
        m = _AWESOME_BULLET_RE.match(line or "")
        if not m:
            continue
        bullet_raw = (m.group(1) or "").strip()
        point = _clean_added_line(bullet_raw)
        if not point:
            continue
        if not _is_actionable_awesome_point(point, raw_line=bullet_raw, section_hint=section_hint):
            continue
        key = point.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(point)
        if len(out) >= max_points:
            break
    return out


def _extract_awesome_added_hints(patch: str, max_points: int = 6) -> list[str]:
    if not (patch or "").strip():
        return []
    out: list[str] = []
    seen = set()
    section_hint = ""
    for line in (patch or "").splitlines():
        raw_line = (line or "")
        line_body = raw_line[1:] if raw_line and raw_line[0] in {"+", "-", " "} else raw_line
        stripped_body = line_body.strip()
        if stripped_body.startswith("#"):
            section_hint = _markdown_to_text(re.sub(r"^#+\s*", "", stripped_body))
        if not raw_line.startswith("+") or raw_line.startswith("+++"):
            continue
        raw = stripped_body
        if not raw:
            continue
        if raw.startswith(("#", ">", "<!--", "```")):
            continue
        if _AWESOME_TABLE_DIVIDER_RE.match(raw):
            continue
        clean = _clean_added_line(raw)
        if not clean:
            continue
        if not _is_actionable_awesome_point(clean, raw_line=raw, section_hint=section_hint):
            continue
        key = clean.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(clean)
        if len(out) >= max_points:
            break
    return out


def _awesome_focus_from_points(points: list[str], files: list[str]) -> str:
    text = " ".join(points or []).lower()
    labels: list[str] = []
    if "prompt" in text:
        labels.append("prompts")
    if "use case" in text or "use-case" in text or "usecase" in text:
        labels.append("use cases")
    if "agent" in text:
        labels.append("agents")
    if "workflow" in text or "playbook" in text:
        labels.append("workflows")
    if "guide" in text:
        labels.append("guides")
    if not labels:
        if any("prompt" in f.lower() for f in files):
            labels.append("prompts")
        elif any("readme" in f.lower() or "/docs/" in f.lower() for f in files):
            labels.append("documentation")
    if not labels:
        return "resources"
    uniq = []
    for label in labels:
        if label not in uniq:
            uniq.append(label)
    return ", ".join(uniq[:3])


def fetch_repo_awesome_commit_item(
    repo: str,
    *,
    token: Optional[str] = None,
) -> Optional[RssItem]:
    parsed_repo = parse_github_repo(repo)
    if not parsed_repo:
        return None
    repo_key = parsed_repo.lower()
    use_token = (token if token is not None else GITHUB_API_TOKEN) or ""
    commits = _fetch_latest_commits(parsed_repo, use_token, per_page=_AWESOME_COMMITS_SCAN_LIMIT)
    if not commits:
        return None
    latest_head_sha = (commits[0].get("sha") or "").strip() if isinstance(commits[0], dict) else ""
    cached_head = _GITHUB_AWESOME_HEAD_CACHE.get(repo_key)
    if latest_head_sha and cached_head and cached_head[0] == latest_head_sha:
        return cached_head[1]
    for head in commits:
        head_sha = (head.get("sha") or "").strip()
        if not head_sha:
            continue
        head_commit = head.get("commit") if isinstance(head.get("commit"), dict) else {}
        head_msg = ((head_commit.get("message") or "") if isinstance(head_commit, dict) else "").strip()
        head_author = head_commit.get("author") if isinstance(head_commit.get("author"), dict) else {}
        head_date = ((head_author.get("date") or "") if isinstance(head_author, dict) else "").strip()
        commit_details = _fetch_commit_details(parsed_repo, head_sha, use_token)

        points: list[str] = []
        points_seen: set[str] = set()
        touched_files: list[str] = []
        files = (commit_details.get("files") if isinstance(commit_details, dict) else None) or []
        if isinstance(files, list):
            for row in files:
                if not isinstance(row, dict):
                    continue
                filename = (row.get("filename") or "").strip()
                if not _is_awesome_doc_path(filename):
                    continue
                touched_files.append(filename)
                patch = (row.get("patch") or "").strip()
                if not patch:
                    continue
                for point in _extract_awesome_added_bullets(patch, max_points=6):
                    key = point.lower()
                    if key in points_seen:
                        continue
                    points_seen.add(key)
                    points.append(point)
                    if len(points) >= 6:
                        break
                if len(points) < 6:
                    for point in _extract_awesome_added_hints(patch, max_points=6 - len(points)):
                        key = point.lower()
                        if key in points_seen:
                            continue
                        points_seen.add(key)
                        points.append(point)
                        if len(points) >= 6:
                            break
                if len(points) >= 6:
                    break

        # Если в markdown-diff нет явных пунктов, но commit message выглядит полезно — используем её как fallback.
        if (
            not points
            and _AWESOME_HINT_RE.search(head_msg or "")
            and not _AWESOME_GENERIC_COMMIT_RE.search((head_msg or "").strip())
        ):
            clean_msg = _clean_added_line(head_msg)
            if clean_msg and _is_actionable_awesome_point(clean_msg, raw_line=head_msg, section_hint=""):
                points = [clean_msg]

        if not points:
            continue

        focus = _awesome_focus_from_points(points, touched_files)
        title = f"{parsed_repo} added new community {focus}"
        highlights = "; ".join(points[:5]) if points else _markdown_to_text(head_msg)[:240]
        description = (f"New community additions: {highlights}").strip()[:1200]
        dedupe_key = f"github_awesome_commit:{parsed_repo.lower()}:{head_sha.lower()}"
        callback_key = "c_" + _short_callback_key(dedupe_key)
        link = (
            (head.get("html_url") or "").strip()
            or (commit_details.get("html_url") or "").strip()
            or f"https://github.com/{parsed_repo}/commit/{head_sha}"
        )
        item = RssItem(
            title=title,
            link=link,
            pub_date=head_date,
            description=description,
            dedupe_key=dedupe_key,
            callback_key=callback_key,
            feed_url=f"github_awesome:{parsed_repo}",
            media_url=None,
            media_urls=[],
            video_url=None,
        )
        if latest_head_sha:
            _GITHUB_AWESOME_HEAD_CACHE[repo_key] = (latest_head_sha, item)
        return item
    if latest_head_sha:
        _GITHUB_AWESOME_HEAD_CACHE[repo_key] = (latest_head_sha, None)
    return None


def fetch_repo_changelog_item(
    repo: str,
    *,
    token: Optional[str] = None,
    feed_prefix: str = "github",
) -> Optional[RssItem]:
    parsed_repo = parse_github_repo(repo)
    if not parsed_repo:
        return None
    repo_key = parsed_repo.lower()
    use_token = (token if token is not None else GITHUB_API_TOKEN) or ""
    now_ts = time.time()
    cached_path_row = _GITHUB_CHANGELOG_PATH_CACHE.get(repo_key)
    candidate_paths = list(_CHANGELOG_PATHS)
    had_cached_path = False
    if cached_path_row:
        cached_path, expires_at = cached_path_row
        if expires_at > now_ts:
            had_cached_path = bool(cached_path)
            if not cached_path:
                return None
            candidate_paths = [cached_path] + [p for p in _CHANGELOG_PATHS if p != cached_path]
        else:
            _GITHUB_CHANGELOG_PATH_CACHE.pop(repo_key, None)

    for path in candidate_paths:
        sha, stamp = _fetch_latest_commit_for_path(parsed_repo, path, use_token)
        if not sha:
            continue
        _GITHUB_CHANGELOG_PATH_CACHE[repo_key] = (path, now_ts + _GITHUB_CHANGELOG_PATH_TTL_SECONDS)
        cache_key = f"{repo_key}:{path.lower()}"
        cached_item_row = _GITHUB_CHANGELOG_ITEM_CACHE.get(cache_key)
        if cached_item_row and cached_item_row[0] == sha:
            return cached_item_row[1]
        body = _fetch_file_content(parsed_repo, path, sha, use_token)
        version, points = _extract_changelog_snapshot(body, max_points=5)
        if version:
            title = f"{parsed_repo} released {version}"
        else:
            title = f"{parsed_repo} changelog updated"
        if points:
            desc = ("Release highlights: " + "; ".join(points))[:1200]
        else:
            flat = _markdown_to_text(body)
            desc = (f"Release details from {path}: {flat}" if flat else f"Release details from {path}")[:1200]
        link = f"https://github.com/{parsed_repo}/blob/{sha}/{path}"
        dedupe_key = _changelog_dedupe_key(parsed_repo, path, version, link)
        callback_key = "c_" + _short_callback_key(dedupe_key)
        item = RssItem(
            title=title,
            link=link,
            pub_date=stamp,
            description=desc,
            dedupe_key=dedupe_key,
            callback_key=callback_key,
            feed_url=f"{feed_prefix}:{parsed_repo}",
            media_url=None,
            media_urls=[],
            video_url=None,
        )
        _GITHUB_CHANGELOG_ITEM_CACHE[cache_key] = (sha, item)
        return item
    if not had_cached_path:
        _GITHUB_CHANGELOG_PATH_CACHE[repo_key] = ("", now_ts + _GITHUB_CHANGELOG_NEGATIVE_PATH_TTL_SECONDS)
    return None


def fetch_repo_release_items(
    repo: str,
    *,
    token: Optional[str] = None,
    limit: Optional[int] = None,
    include_prerelease: Optional[bool] = None,
    feed_prefix: str = "github",
) -> list[RssItem]:
    parsed_repo = parse_github_repo(repo)
    if not parsed_repo:
        return []
    use_token = (token if token is not None else GITHUB_API_TOKEN) or ""
    per_page = int(limit if limit is not None else GITHUB_RELEASES_FETCH_LIMIT)
    per_page = max(1, min(20, per_page))
    allow_prerelease = (
        bool(include_prerelease)
        if include_prerelease is not None
        else bool(GITHUB_RELEASES_INCLUDE_PRERELEASE)
    )
    url = f"{_GITHUB_API_URL}/repos/{parsed_repo}/releases?per_page={per_page}"
    data = _request_json(url, use_token)
    if not isinstance(data, list):
        return []
    out = []
    for release in data:
        if not isinstance(release, dict):
            continue
        if bool(release.get("draft")):
            continue
        if bool(release.get("prerelease")) and not allow_prerelease:
            continue
        item = _release_to_item(parsed_repo, release, feed_prefix=feed_prefix)
        if item:
            out.append(item)
    return out


def _fetch_one_repo(repo: str, feed_prefix: str, include_changelog: bool) -> list[RssItem]:
    """Fetch releases + changelog for a single repo (designed for ThreadPoolExecutor)."""
    results = []
    if feed_prefix != "github_awesome":
        try:
            items = fetch_repo_release_items(repo, feed_prefix=feed_prefix)
            results.extend(items)
        except Exception as e:
            logger.warning("github_releases: failed repo=%s err=%s", repo, e)
        if include_changelog:
            try:
                changelog_item = fetch_repo_changelog_item(repo, feed_prefix=feed_prefix)
                if changelog_item:
                    results.append(changelog_item)
            except Exception as e:
                logger.warning("github_releases: changelog probe failed repo=%s err=%s", repo, e)
    else:
        try:
            awesome_item = fetch_repo_awesome_commit_item(repo)
            if awesome_item:
                results.append(awesome_item)
        except Exception as e:
            logger.warning("github_releases: awesome commit probe failed repo=%s err=%s", repo, e)
    return results


def get_all_github_release_items(
    *,
    include_changelog: bool = True,
    include_main: bool = True,
    include_awesome: bool = True,
) -> list[RssItem]:
    repo_groups: list[tuple[str, list]] = []
    if include_main:
        repo_groups.append(("github", get_github_repos()))
    if include_awesome:
        repo_groups.append(("github_awesome", get_awesome_github_repos()))
    if not any(group for _, group in repo_groups):
        return []

    tasks: list[tuple[str, str]] = []
    for feed_prefix, repos in repo_groups:
        for row in repos:
            repo = parse_github_repo((row.get("repo") if isinstance(row, dict) else str(row)) or "")
            if repo:
                tasks.append((repo, feed_prefix))

    by_key: dict[str, RssItem] = {}
    workers = min(_GITHUB_PARALLEL_WORKERS, len(tasks) or 1)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {
            pool.submit(_fetch_one_repo, repo, fp, include_changelog): repo
            for repo, fp in tasks
        }
        for future in as_completed(futures):
            try:
                items = future.result()
                for item in items:
                    prev = by_key.get(item.dedupe_key)
                    if prev is None or (item.pub_date or "") > (getattr(prev, "pub_date", None) or ""):
                        by_key[item.dedupe_key] = item
            except Exception as e:
                repo = futures[future]
                logger.warning("github_releases: parallel fetch failed repo=%s err=%s", repo, e)

    out = list(by_key.values())
    out.sort(key=lambda x: (x.pub_date or ""), reverse=True)
    return out
