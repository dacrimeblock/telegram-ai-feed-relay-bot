# -*- coding: utf-8 -*-
import hashlib
import html
import logging
import re
import time
import difflib
from typing import Optional

import requests

from config import (
    HF_HUB_API_TOKEN,
    HF_HUB_ENABLED,
    HF_HUB_FETCH_LIMIT,
    get_hf_hub_orgs,
    normalize_hf_org_token,
)
from rss import RssItem
from storage import record_fetch_incident

logger = logging.getLogger("rss-mod-bot")
_HF_MODELS_API_URL = "https://huggingface.co/api/models"
_HF_MODEL_COMMITS_URL = "https://huggingface.co/api/models/{model_id}/commits/{revision}"
_HF_MODEL_TREE_URL = "https://huggingface.co/api/models/{model_id}/tree/{revision}"
_HF_MODEL_README_URL = "https://huggingface.co/{model_id}/resolve/{revision}/README.md"
_USER_AGENT = "AI Feed RelayBot/1.0 (+https://huggingface.co)"
_HF_REQUEST_RETRY_STATUSES = {429, 500, 502, 503, 504}
_HF_REQUEST_MAX_RETRIES = 2
_HF_REQUEST_BACKOFF_SECONDS = 1.0
_WS_RE = re.compile(r"\s+")
_LEAD_UPDATE_RE = re.compile(r"^\s*update\s+(.+?)\s*$", flags=re.I)
_LEAD_ADD_RE = re.compile(r"^\s*add\s+(.+?)\s*$", flags=re.I)
_LEAD_DELETE_RE = re.compile(r"^\s*(?:delete|remove)\s+(.+?)\s*$", flags=re.I)
_COMMIT_DOC_RE = re.compile(r"\b(readme|docs?|documentation|changelog|card)\b", flags=re.I)
_COMMIT_GENERIC_RE = re.compile(r"\b(upload|sync|refresh|update files?|misc|cleanup)\b", flags=re.I)
_DOC_SEMANTIC_RE = [
    re.compile(
        r"^\s*(?:update|edit|revise|refresh|improve|enhance|fix)\s+(?:the\s+)?"
        r"(?:readme(?:\.md)?|docs?|documentation|model\s*card)\s*(?:file)?\s*"
        r"(?:[:\-]\s*|\bto\b\s+|\bwith\b\s+)(.+)$",
        flags=re.I,
    ),
    re.compile(
        r"^\s*(?:readme(?:\.md)?|docs?|documentation|model\s*card)\s*(?:[:\-]\s+)(.+)$",
        flags=re.I,
    ),
]
_CHANGE_SIGNAL_RE = re.compile(
    r"\b("
    r"add|added|support|supported|enable|enabled|introduce|introduced|"
    r"improve|improved|enhance|enhanced|increase|increased|reduce|reduced|"
    r"fix|fixed|optimi[sz]e[sd]?|quantiz|vision|image|multimodal|tool|function|"
    r"reasoning|benchmark|latency|context|token|safety|alignment|code|math|feature|features|tools"
    r")\b",
    flags=re.I,
)
_LOW_SIGNAL_DOC_RE = re.compile(r"\b(typo|format(?:ting)?|spelling|grammar|wording|punctuation|lint)\b", flags=re.I)
_MARKDOWN_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_HF_COMMIT_PROBE_PER_ORG = 5
_HF_COMMIT_CACHE_TTL_SECONDS = 6 * 3600
_HF_COMMIT_CHANGE_CACHE: dict[str, tuple[float, str, bool]] = {}
_HF_TREE_CACHE: dict[str, tuple[float, dict[str, str]]] = {}
_WEIGHTS_EXTS = (".safetensors", ".bin", ".gguf", ".pt", ".pth", ".onnx", ".ckpt")
_CODE_EXTS = (".py", ".cu", ".cpp", ".cc", ".c", ".h", ".rs", ".go", ".js", ".ts")


def _short_callback_key(dedupe_key: str) -> str:
    if len(dedupe_key) <= 48:
        return dedupe_key
    digest = hashlib.sha1(dedupe_key.encode("utf-8")).hexdigest()[:12]
    return f"s_{digest}"


def parse_hf_org(token: str) -> str:
    return normalize_hf_org_token(token)


def _request_json(
    url: str,
    *,
    params: Optional[dict] = None,
    token: str = "",
    timeout: int = 20,
    quiet_statuses: Optional[set[int]] = None,
):
    headers = {
        "Accept": "application/json",
        "User-Agent": _USER_AGENT,
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    quiet = set(quiet_statuses or set())
    attempts = max(0, int(_HF_REQUEST_MAX_RETRIES))
    for attempt in range(attempts + 1):
        try:
            response = requests.get(url, headers=headers, params=params or {}, timeout=timeout)
        except requests.exceptions.RequestException as e:
            if attempt < attempts:
                time.sleep(_HF_REQUEST_BACKOFF_SECONDS * (2 ** attempt))
                continue
            logger.warning("hf_hub_updates: request error url=%s err=%s", (url or "")[:180], e)
            return None
        status = int(getattr(response, "status_code", 0) or 0)
        if status >= 400:
            if status in quiet:
                return None
            if status in _HF_REQUEST_RETRY_STATUSES and attempt < attempts:
                time.sleep(_HF_REQUEST_BACKOFF_SECONDS * (2 ** attempt))
                continue
            logger.warning(
                "hf_hub_updates: request failed status=%s url=%s",
                status,
                (response.url or url or "")[:180],
            )
            return None
        try:
            return response.json()
        except Exception as e:
            logger.warning("hf_hub_updates: invalid json url=%s err=%s", (url or "")[:180], e)
            return None
    return None


def _request_text(
    url: str,
    *,
    token: str = "",
    timeout: int = 20,
    quiet_statuses: Optional[set[int]] = None,
) -> str:
    headers = {
        "Accept": "text/plain,text/markdown,*/*",
        "User-Agent": _USER_AGENT,
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    quiet = set(quiet_statuses or set())
    attempts = max(0, int(_HF_REQUEST_MAX_RETRIES))
    for attempt in range(attempts + 1):
        try:
            response = requests.get(url, headers=headers, timeout=timeout)
        except requests.exceptions.RequestException:
            if attempt < attempts:
                time.sleep(_HF_REQUEST_BACKOFF_SECONDS * (2 ** attempt))
                continue
            return ""
        status = int(getattr(response, "status_code", 0) or 0)
        if status >= 400:
            if status in quiet:
                return ""
            if status in _HF_REQUEST_RETRY_STATUSES and attempt < attempts:
                time.sleep(_HF_REQUEST_BACKOFF_SECONDS * (2 ** attempt))
                continue
            logger.warning(
                "hf_hub_updates: text request failed status=%s url=%s",
                status,
                (getattr(response, "url", None) or url or "")[:180],
            )
            return ""
        text = getattr(response, "text", "") or ""
        return text[:200000]
    return ""


def _clean_text(text: str) -> str:
    return _WS_RE.sub(" ", str(text or "")).strip()


def _normalize_commit_change(text: str) -> str:
    raw = _clean_text(text).strip(" .;:")
    if not raw:
        return ""
    m_update = _LEAD_UPDATE_RE.match(raw)
    if m_update:
        return f"{_clean_text(m_update.group(1))} updated"
    m_add = _LEAD_ADD_RE.match(raw)
    if m_add:
        return f"{_clean_text(m_add.group(1))} added"
    m_delete = _LEAD_DELETE_RE.match(raw)
    if m_delete:
        return f"{_clean_text(m_delete.group(1))} removed"
    return raw


def _is_doc_like_commit_title(text: str) -> bool:
    return bool(_COMMIT_DOC_RE.search(_clean_text(text).lower()))


def _is_generic_commit_title(text: str) -> bool:
    return bool(_COMMIT_GENERIC_RE.search(_clean_text(text).lower()))


def _extract_doc_semantic_change(*texts: str) -> str:
    for raw in texts:
        text = _clean_text(raw).strip(" .;:")
        if not text:
            continue
        for pattern in _DOC_SEMANTIC_RE:
            m = pattern.match(text)
            if not m:
                continue
            tail = _clean_text(m.group(1) or "").strip(" .;:")
            tail = re.sub(r"^\s*(?:for|with)\s+", "", tail, flags=re.I)
            if not tail:
                continue
            if _is_doc_like_commit_title(tail):
                continue
            if _LOW_SIGNAL_DOC_RE.search(tail) and not _CHANGE_SIGNAL_RE.search(tail):
                continue
            if (not _CHANGE_SIGNAL_RE.search(tail)) and (len(tail.split()) < 4):
                continue
            return tail
    return ""


def _clean_readme_line(text: str) -> str:
    out = html.unescape(str(text or ""))
    out = re.sub(r"<[^>]+>", " ", out)
    out = _MARKDOWN_LINK_RE.sub(r"\1", out)
    out = re.sub(r"`([^`]+)`", r"\1", out)
    out = re.sub(r"^\s{0,3}(?:[#>*-]|\d+\.)\s*", "", out)
    out = re.sub(r"\s+", " ", out).strip(" .;:-")
    return out


def _extract_semantic_from_readme_diff(previous_text: str, current_text: str) -> str:
    before = (previous_text or "").splitlines()
    after = (current_text or "").splitlines()
    if not before or not after:
        return ""
    added_raw = [ln[2:] for ln in difflib.ndiff(before, after) if ln.startswith("+ ")]
    candidates = []
    for raw in added_raw:
        line = _clean_readme_line(raw)
        if not line:
            continue
        if len(line) < 18:
            continue
        if _LOW_SIGNAL_DOC_RE.search(line) and not _CHANGE_SIGNAL_RE.search(line):
            continue
        if _is_doc_like_commit_title(line):
            continue
        score = 0
        if _CHANGE_SIGNAL_RE.search(line):
            score += 4
        if re.search(r"\b\d[\d,.]*\b", line):
            score += 1
        if re.search(r"\b(context|token|tool|function|feature|support|benchmark|latency|reasoning|vision|image|multimodal)\b", line, flags=re.I):
            score += 2
        if score < 3:
            continue
        if len(line) > 220:
            line = line[:220].rsplit(" ", 1)[0].strip(" ,;:-")
        if line:
            candidates.append((score, line))
    if not candidates:
        return ""
    candidates.sort(key=lambda x: (x[0], len(x[1])), reverse=True)
    best = candidates[0][1]
    best = re.sub(r"\s+", " ", best).strip(" .;:-")
    if len(best.split()) < 4 and not _CHANGE_SIGNAL_RE.search(best):
        return ""
    return best


def _derive_readme_semantic_change(model_id: str, curr_revision: str, prev_revision: str, token: str) -> str:
    mid = _clean_text(model_id).strip("/")
    cur = _clean_text(curr_revision).strip()
    prev = _clean_text(prev_revision).strip()
    if not mid or not cur or not prev:
        return ""
    current_url = _HF_MODEL_README_URL.format(model_id=mid, revision=cur)
    previous_url = _HF_MODEL_README_URL.format(model_id=mid, revision=prev)
    current_text = _request_text(current_url, token=token, timeout=20, quiet_statuses={401, 403, 404})
    previous_text = _request_text(previous_url, token=token, timeout=20, quiet_statuses={401, 403, 404})
    return _extract_semantic_from_readme_diff(previous_text, current_text)


def _fetch_tree_map(model_id: str, revision: str, token: str) -> dict[str, str]:
    mid = _clean_text(model_id).strip("/")
    rev = _clean_text(revision).strip()
    if not mid or not rev:
        return {}
    cache_key = f"{mid}@tree:{rev}"
    now = time.time()
    cached = _HF_TREE_CACHE.get(cache_key)
    if cached:
        ts, cached_value = cached
        if (now - float(ts or 0.0)) < _HF_COMMIT_CACHE_TTL_SECONDS:
            return dict(cached_value or {})
    url = _HF_MODEL_TREE_URL.format(model_id=mid, revision=rev)
    data = _request_json(
        url,
        params={"recursive": 1},
        token=token,
        timeout=20,
        quiet_statuses={401, 403, 404},
    )
    if not isinstance(data, list):
        _HF_TREE_CACHE[cache_key] = (now, {})
        return {}
    out: dict[str, str] = {}
    for row in data:
        if not isinstance(row, dict):
            continue
        path = _clean_text(row.get("path") or "")
        if not path:
            continue
        out[path] = _clean_text(row.get("oid") or "")
    _HF_TREE_CACHE[cache_key] = (now, out)
    return out


def _diff_changed_paths(curr_tree: dict[str, str], prev_tree: dict[str, str]) -> list[str]:
    out = []
    keys = set(curr_tree.keys()) | set(prev_tree.keys())
    for path in sorted(keys):
        if (curr_tree.get(path) or "") != (prev_tree.get(path) or ""):
            out.append(path)
    return out


def _path_change_category(path: str) -> str:
    raw = _clean_text(path).lower()
    if not raw:
        return "other"
    name = raw.rsplit("/", 1)[-1]
    if (
        "tokenizer" in raw
        or name in {"vocab.json", "vocab.txt", "merges.txt", "spiece.model", "tokenizer.model"}
    ):
        return "tokenizer"
    if raw.endswith(_WEIGHTS_EXTS):
        return "weights"
    if "adapter" in raw or "lora" in raw:
        return "adapter"
    if "chat_template" in raw or raw.endswith(".jinja"):
        return "template"
    if (
        name in {
            "config.json",
            "generation_config.json",
            "preprocessor_config.json",
            "processor_config.json",
            "special_tokens_map.json",
            "model_index.json",
            "params.json",
        }
        or name.endswith("_config.json")
    ):
        return "config"
    if raw.endswith(_CODE_EXTS):
        return "code"
    if (
        raw.endswith((".md", ".rst", ".txt", ".adoc"))
        or name in {"license", "notice", "citation.cff", ".gitattributes", ".gitignore"}
    ):
        return "docs"
    return "other"


def _summarize_changed_paths(paths: list[str]) -> str:
    if not paths:
        return ""
    categories = []
    seen = set()
    for path in paths:
        cat = _path_change_category(path)
        if cat in seen:
            continue
        seen.add(cat)
        categories.append(cat)
    priority = ["weights", "tokenizer", "config", "adapter", "template", "code", "other", "docs"]
    ordered = [c for c in priority if c in categories]
    informative = [c for c in ordered if c != "docs"]
    if not informative:
        return ""
    label_map = {
        "weights": "model weights",
        "tokenizer": "tokenizer files",
        "config": "runtime config",
        "adapter": "adapter artifacts",
        "template": "chat template",
        "code": "inference code",
        "other": "model files",
    }
    labels = [label_map.get(c, c) for c in informative[:2]]
    if not labels:
        return ""
    if len(labels) == 1:
        return f"{labels[0]} updated"
    return f"{labels[0]} and {labels[1]} updated"


def _derive_latest_change_summary(model_id: str, revision: str, token: str) -> tuple[str, bool]:
    mid = _clean_text(model_id).strip("/")
    rev = _clean_text(revision).strip() or "main"
    if not mid:
        return "", False
    cache_key = f"{mid}@{rev}"
    now = time.time()
    cached = _HF_COMMIT_CHANGE_CACHE.get(cache_key)
    if cached:
        ts, cached_value, cached_skip = cached
        if (now - float(ts or 0.0)) < _HF_COMMIT_CACHE_TTL_SECONDS:
            return cached_value or "", bool(cached_skip)
    url = _HF_MODEL_COMMITS_URL.format(model_id=mid, revision=rev)
    data = _request_json(url, token=token, timeout=14, quiet_statuses={401, 403, 404})
    if not isinstance(data, list) or not data:
        _HF_COMMIT_CHANGE_CACHE[cache_key] = (now, "", False)
        return "", False
    first = data[0] if isinstance(data[0], dict) else {}
    first_title = _clean_text(first.get("title") or "")
    first_message = _clean_text(first.get("message") or "")
    normalized = _normalize_commit_change(first_title) or _normalize_commit_change(first_message)
    source_text = _clean_text(f"{first_title} {first_message}")
    first_commit_id = _clean_text(first.get("id") or "") or rev
    prev_commit_id = ""
    if len(data) > 1 and isinstance(data[1], dict):
        prev_commit_id = _clean_text(data[1].get("id") or "")

    doc_semantic = _extract_doc_semantic_change(first_title, first_message)
    if doc_semantic:
        doc_summary = _normalize_commit_change(doc_semantic)[:220]
        if doc_summary and (not _is_doc_like_commit_title(doc_summary)) and (not _is_generic_commit_title(doc_summary)):
            _HF_COMMIT_CHANGE_CACHE[cache_key] = (now, doc_summary, False)
            return doc_summary, False

    need_diff = _is_doc_like_commit_title(source_text) or _is_generic_commit_title(source_text)
    if need_diff and first_commit_id and prev_commit_id:
        curr_tree = _fetch_tree_map(mid, first_commit_id, token)
        prev_tree = _fetch_tree_map(mid, prev_commit_id, token)
        if curr_tree and prev_tree:
            changed_paths = _diff_changed_paths(curr_tree, prev_tree)
            summary = _summarize_changed_paths(changed_paths)
            if summary:
                _HF_COMMIT_CHANGE_CACHE[cache_key] = (now, summary, False)
                return summary, False
            if "README.md" in changed_paths:
                readme_summary = _derive_readme_semantic_change(mid, first_commit_id, prev_commit_id, token)
                readme_summary = _normalize_commit_change(readme_summary)[:220]
                if readme_summary and (not _is_doc_like_commit_title(readme_summary)):
                    _HF_COMMIT_CHANGE_CACHE[cache_key] = (now, readme_summary, False)
                    return readme_summary, False
            _HF_COMMIT_CHANGE_CACHE[cache_key] = (now, "", True)
            return "", True
    elif need_diff:
        _HF_COMMIT_CHANGE_CACHE[cache_key] = (now, "", True)
        return "", True

    if _is_doc_like_commit_title(source_text):
        _HF_COMMIT_CHANGE_CACHE[cache_key] = (now, "", True)
        return "", True

    out = (normalized or "")[:220]
    if _is_generic_commit_title(out) or _is_doc_like_commit_title(out):
        _HF_COMMIT_CHANGE_CACHE[cache_key] = (now, "", True)
        return "", True
    _HF_COMMIT_CHANGE_CACHE[cache_key] = (now, out, False)
    return out, False


def _model_link(model_id: str, sha: str) -> str:
    mid = _clean_text(model_id).strip("/")
    if not mid:
        return "https://huggingface.co/models"
    rev = _clean_text(sha)
    if rev:
        return f"https://huggingface.co/{mid}/tree/{rev}"
    return f"https://huggingface.co/{mid}"


def _model_preview_image(model_id: str) -> str:
    mid = _clean_text(model_id).strip("/")
    if not mid or "/" not in mid:
        return ""
    return f"https://cdn-thumbnails.huggingface.co/social-thumbnails/models/{mid}.png"


def _description_from_model(org: str, model: dict, change_summary: str) -> str:
    model_id = _clean_text(model.get("id") or "")
    pipeline_tag = _clean_text(model.get("pipeline_tag") or "")
    parts = [f"Model update in {org}: {model_id}"]
    if change_summary:
        parts.append(f"change={change_summary}")
    if pipeline_tag:
        parts.append(f"task={pipeline_tag}")
    return "; ".join(parts)[:1200]


def _dedupe_key(model_id: str, last_modified: str, sha: str) -> str:
    mid = _clean_text(model_id).lower()
    marker = _clean_text(sha or last_modified).lower()
    if len(marker) > 40:
        marker = marker[:40]
    if not marker:
        marker = hashlib.sha1(mid.encode("utf-8")).hexdigest()[:12]
    return f"hf:{mid}:{marker}"


def _model_to_item(org: str, model: dict, token: str, *, enrich_commit: bool = True) -> Optional[RssItem]:
    if not isinstance(model, dict):
        return None
    model_id = _clean_text(model.get("id") or "")
    if not model_id:
        return None
    last_modified = _clean_text(model.get("lastModified") or model.get("createdAt") or "")
    sha = _clean_text(model.get("sha") or "")
    use_token = (token or "").strip()
    if not enrich_commit:
        return None
    change_summary, skip_as_docs_only = _derive_latest_change_summary(
        model_id,
        sha or "main",
        use_token,
    )
    if skip_as_docs_only or not change_summary:
        return None
    short = model_id.split("/", 1)[1] if "/" in model_id else model_id
    title = f"{org} updated {short}"
    if change_summary:
        title = f"{title}: {change_summary}"
    link = _model_link(model_id, sha)
    preview_image = _model_preview_image(model_id)
    dedupe_key = _dedupe_key(model_id, last_modified, sha)
    callback_key = "c_" + _short_callback_key(dedupe_key)
    return RssItem(
        title=title,
        link=link,
        pub_date=last_modified,
        description=_description_from_model(org, model, change_summary),
        dedupe_key=dedupe_key,
        callback_key=callback_key,
        feed_url=f"hf:{org}",
        media_url=preview_image or None,
        media_urls=[preview_image] if preview_image else [],
        video_url=None,
    )


def fetch_hf_org_model_items(
    org: str,
    *,
    token: Optional[str] = None,
    limit: Optional[int] = None,
    enrich_commit: bool = True,
) -> list[RssItem]:
    parsed_org = parse_hf_org(org)
    if not parsed_org:
        return []
    use_token = (token if token is not None else HF_HUB_API_TOKEN) or ""
    per_page = int(limit if limit is not None else HF_HUB_FETCH_LIMIT)
    per_page = max(1, min(30, per_page))
    data = _request_json(
        _HF_MODELS_API_URL,
        params={
            "author": parsed_org,
            "sort": "lastModified",
            "direction": -1,
            "limit": per_page,
            "full": "true",
        },
        token=use_token,
        timeout=20,
    )
    if not isinstance(data, list):
        return []
    out = []
    for idx, model in enumerate(data):
        model_id = _clean_text((model or {}).get("id") or "") if isinstance(model, dict) else ""
        try:
            item = _model_to_item(
                parsed_org,
                model,
                use_token,
                enrich_commit=(enrich_commit and idx < _HF_COMMIT_PROBE_PER_ORG),
            )
        except Exception as e:
            logger.warning(
                "hf_hub_updates: model probe failed org=%s model=%s err=%s",
                parsed_org,
                model_id or "-",
                e,
            )
            continue
        if item:
            out.append(item)
    return out


def get_all_hf_hub_items(*, enrich_commit: bool = True) -> list[RssItem]:
    if not HF_HUB_ENABLED:
        return []
    orgs = get_hf_hub_orgs()
    if not orgs:
        return []
    by_key = {}
    for row in orgs:
        org = parse_hf_org((row.get("org") if isinstance(row, dict) else str(row)) or "")
        if not org:
            continue
        try:
            items = fetch_hf_org_model_items(org, enrich_commit=enrich_commit)
        except Exception as e:
            logger.warning("hf_hub_updates: failed org=%s err=%s", org, e)
            try:
                record_fetch_incident("hf_fetch_error", org, str(e)[:200])
            except Exception:
                pass
            continue
        for item in items:
            by_key[item.dedupe_key] = item
    out = list(by_key.values())
    out.sort(key=lambda x: (x.pub_date or ""), reverse=True)
    return out
