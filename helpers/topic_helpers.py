# -*- coding: utf-8 -*-
"""Topic/dedup helper functions extracted from bot_helpers."""

import logging
import re
import time
from typing import Optional, Union
from urllib.parse import unquote, urlsplit

from config import (
    POST_REDIRECT_ENABLED,
    POST_REDIRECT_MIN_ANCHOR_SHARED,
    POST_REDIRECT_MIN_JACCARD,
    POST_REDIRECT_MIN_SHARED_TOKENS,
    POST_REDIRECT_WINDOW_HOURS,
    TOPIC_DUPLICATE_GUARD_ENABLED,
    TOPIC_DUPLICATE_ANCHOR_WINDOW_MINUTES,
    TOPIC_DUPLICATE_JACCARD_MIN,
    TOPIC_DUPLICATE_MAX_HISTORY_ITEMS,
    TOPIC_DUPLICATE_MIN_SHARED_TOKENS,
    TOPIC_DUPLICATE_RELAXED_ENABLED,
    TOPIC_DUPLICATE_RELAXED_MIN_JACCARD,
    TOPIC_DUPLICATE_RELAXED_MIN_SHARED_TOKENS,
    TOPIC_DUPLICATE_WINDOW_MINUTES,
    normalize_x_username,
)
from bot_state import (
    _STATUS_LINK_PATH_RE,
    _TOPIC_TOKEN_RE,
    _TOPIC_STOPWORDS,
    _TOPIC_RELAXED_GENERIC,
    _TOPIC_LINK_ANCHOR_GENERIC,
    _TOPIC_TOKEN_ALIASES,
    _TOPIC_ENTITY_TOKENS,
    _TOPIC_FINANCE_EVENT_TOKENS,
    _TOPIC_MONEY_RE,
    _POST_REDIRECT_LABEL_EN,
    _POST_REDIRECT_LABEL_RU,
)
from rss import RssItem, _normalize_link_for_dedupe
from storage import get_published_posts_since
from utils import _host_from_link, _pub_date_to_ts, _run_blocking

logger = logging.getLogger("rss-mod-bot")

_TOPIC_DUP_REASON_RE = re.compile(
    r"^topic_(?P<mode>[a-z_]+)\s+score=(?P<score>\d+(?:\.\d+)?)\s+shared=(?P<shared>\d+)\b",
    flags=re.I,
)
_TOPIC_DUP_REASON_LINK_RE = re.compile(r"\blink=(?P<link>\S+)")

_RELAXED_SAME_HOST_ALWAYS_HARD_HOSTS = {
    "x.com",
    "twitter.com",
    "github.com",
    "huggingface.co",
    "developers.openai.com",
}

_OFFICIAL_X_USERNAME_ENTITY_HINTS: dict[str, set[str]] = {
    "openai": {"openai"},
    "chatgpt": {"openai"},
    "anthropic": {"anthropic"},
    "anthropicai": {"anthropic"},
    "google": {"google"},
    "googleai": {"google"},
    "googledeepmind": {"google", "deepmind"},
    "deepmind": {"google", "deepmind"},
    "meta": {"meta"},
    "metaai": {"meta"},
    "nvidia": {"nvidia"},
    "nvidiaai": {"nvidia"},
    "mistral": {"mistral"},
    "mistralai": {"mistral"},
    "huggingface": {"huggingface"},
    "xai": {"xai"},
}
_OFFICIAL_SITE_HOST_ENTITY_HINTS: dict[str, set[str]] = {
    "openai.com": {"openai"},
    "developers.openai.com": {"openai"},
    "anthropic.com": {"anthropic"},
    "claude.ai": {"anthropic"},
    "support.claude.com": {"anthropic"},
    "blog.google": {"google"},
    "google.com": {"google"},
    "deepmind.google": {"google", "deepmind"},
    "ai.google.dev": {"google"},
    "mistral.ai": {"mistral"},
    "huggingface.co": {"huggingface"},
    "x.ai": {"xai"},
    "microsoft.com": {"microsoft"},
    "news.microsoft.com": {"microsoft"},
    "blogs.microsoft.com": {"microsoft"},
    "meta.com": {"meta"},
    "ai.meta.com": {"meta"},
    "about.fb.com": {"meta"},
    "engineering.fb.com": {"meta"},
    "nvidia.com": {"nvidia"},
    "amazon.com": {"amazon"},
    "aws.amazon.com": {"amazon"},
}
_TOPIC_WEAK_SINGLE_EVENT_ANCHORS = {
    "instant",
    "flash",
    "lite",
    "mini",
    "nano",
    "turbo",
    "ultra",
    "core",
    "studio",
    "search",
    "reasoning",
    "vision",
    "audio",
    "video",
    "image",
    "assistant",
    "copilot",
    "agent",
    "agents",
    "workspace",
    "workplace",
    "enterprise",
    "security",
    "safety",
}


# ---------------------------------------------------------------------------
# Small token helpers
# ---------------------------------------------------------------------------

def _topic_normalize_token(token: str) -> str:
    raw = (token or "").strip().lower()
    if not raw:
        return ""
    return _TOPIC_TOKEN_ALIASES.get(raw, raw)


def _topic_money_tokens(text: str) -> set[str]:
    raw = (text or "").lower()
    if not raw:
        return set()
    out: set[str] = set()
    for m in _TOPIC_MONEY_RE.finditer(raw):
        try:
            amount = float((m.group(1) or "").strip())
        except Exception:
            continue
        suffix = (m.group(2) or "").strip().lower()
        if suffix in {"t", "tn", "trillion"}:
            amount_b = amount * 1000.0
        else:
            amount_b = amount
        value = int(round(amount_b))
        if value <= 0 or value > 200000:
            continue
        out.add(f"amtb{value}")
    return out


# ---------------------------------------------------------------------------
# GitHub release URL helpers (used by topic dedup)
# ---------------------------------------------------------------------------

def _github_release_repo_tag(link: str) -> tuple[str, str]:
    raw = (link or "").strip()
    if not raw.startswith(("http://", "https://")):
        return "", ""
    try:
        p = urlsplit(raw)
    except Exception:
        return "", ""
    host = (p.netloc or "").lower()
    if host.startswith("www."):
        host = host[4:]
    if host != "github.com":
        return "", ""
    parts = [seg for seg in (p.path or "").split("/") if seg]
    if len(parts) < 5:
        return "", ""
    owner = (parts[0] or "").strip().lower()
    repo = (parts[1] or "").strip().lower()
    if (parts[2] or "").strip().lower() != "releases":
        return "", ""
    if (parts[3] or "").strip().lower() != "tag":
        return "", ""
    tag = unquote(parts[4] or "").strip().lower()
    if not owner or not repo or not tag:
        return "", ""
    return f"{owner}/{repo}", tag


def _github_repo_from_link(link: str) -> str:
    raw = (link or "").strip()
    if not raw.startswith(("http://", "https://")):
        return ""
    try:
        p = urlsplit(raw)
    except Exception:
        return ""
    host = (p.netloc or "").lower()
    if host.startswith("www."):
        host = host[4:]
    if host != "github.com":
        return ""
    parts = [seg for seg in (p.path or "").split("/") if seg]
    if len(parts) < 2:
        return ""
    owner = (parts[0] or "").strip().lower()
    repo = (parts[1] or "").strip().lower()
    if not owner or not repo:
        return ""
    return f"{owner}/{repo}"


def _is_distinct_github_release_tags_same_repo(link_a: str, link_b: str) -> bool:
    repo_a, tag_a = _github_release_repo_tag(link_a)
    repo_b, tag_b = _github_release_repo_tag(link_b)
    if not repo_a or not repo_b:
        return False
    if repo_a != repo_b:
        return False
    if not tag_a or not tag_b:
        return False
    return tag_a != tag_b


def _openai_codex_changelog_anchor_id(link: str) -> tuple[str, str]:
    raw = (link or "").strip()
    if not raw.startswith(("http://", "https://")):
        return "", ""
    try:
        p = urlsplit(raw)
    except Exception:
        return "", ""
    host = (p.netloc or "").lower()
    if host.startswith("www."):
        host = host[4:]
    path = (p.path or "").strip().rstrip("/").lower()
    if host != "developers.openai.com" or path != "/codex/changelog":
        return "", ""
    return f"{host}{path}", (p.fragment or "").strip().lower()


def _is_distinct_openai_codex_changelog_entries(link_a: str, link_b: str) -> bool:
    base_a, anchor_a = _openai_codex_changelog_anchor_id(link_a)
    base_b, anchor_b = _openai_codex_changelog_anchor_id(link_b)
    if not base_a or not base_b or base_a != base_b:
        return False
    if not anchor_a or not anchor_b:
        return False
    return anchor_a != anchor_b


# ---------------------------------------------------------------------------
# Link anchor tokens
# ---------------------------------------------------------------------------

def _topic_anchor_tokens_from_link(link: str) -> set[str]:
    raw = (link or "").strip()
    if not raw.startswith(("http://", "https://")):
        return set()
    try:
        parsed = urlsplit(raw)
        path = (parsed.path or "").lower()
    except Exception:
        return set()
    if not path:
        return set()
    host = (parsed.netloc or "").lower()
    if host.startswith("www."):
        host = host[4:]
    path_parts = [seg for seg in path.split("/") if seg]
    out: set[str] = set()

    # Hugging Face model revision links are extremely noisy for topic anchors:
    # /{owner}/{model}/tree/{rev} or /commit/{rev}. Owner + host + "tree/commit"
    # creates false duplicates across different models in one org.
    if host == "huggingface.co" and len(path_parts) >= 3 and path_parts[2] in {"tree", "commit", "blob", "resolve"}:
        model_slug = (path_parts[1] or "").lower()
        for token in _TOPIC_TOKEN_RE.findall(model_slug):
            token = _topic_normalize_token(token)
            if not token:
                continue
            if token in _TOPIC_STOPWORDS:
                continue
            if token in _TOPIC_RELAXED_GENERIC:
                continue
            if token in _TOPIC_LINK_ANCHOR_GENERIC:
                continue
            if token.isdigit():
                continue
            out.add(token)
        out |= _topic_money_tokens(model_slug.replace("-", " "))
        return out

    if host:
        for entity in _TOPIC_ENTITY_TOKENS:
            if entity and entity in host:
                out.add(entity)
        # x.ai does not contain contiguous "xai", add explicit alias.
        if host == "x.ai" or host.endswith(".x.ai"):
            out.add("xai")
    # X/Twitter/Nitter status links do not carry stable topical anchors in path:
    # /{user}/status/{id} would otherwise produce generic "user,status" collisions.
    is_social_host = host in {"x.com", "twitter.com"} or ("nitter" in host)
    if is_social_host and _STATUS_LINK_PATH_RE.match(path):
        return out
    for token in _TOPIC_TOKEN_RE.findall(path):
        token = _topic_normalize_token(token)
        if not token:
            continue
        if token in _TOPIC_STOPWORDS:
            continue
        if token in _TOPIC_RELAXED_GENERIC:
            continue
        if token in _TOPIC_LINK_ANCHOR_GENERIC:
            continue
        if token.isdigit():
            continue
        out.add(token)
    out |= _topic_money_tokens(path.replace("/", " "))
    return out


def _x_status_username_from_link(link: str) -> str:
    raw = (link or "").strip()
    if not raw.startswith(("http://", "https://")):
        return ""
    try:
        parsed = urlsplit(raw)
    except Exception:
        return ""
    host = (parsed.netloc or "").lower()
    if host.startswith("www."):
        host = host[4:]
    if host not in {"x.com", "twitter.com", "mobile.twitter.com"} and "nitter" not in host:
        return ""
    match = _STATUS_LINK_PATH_RE.match((parsed.path or "").strip())
    if not match:
        return ""
    return normalize_x_username(match.group(1) or "")


def _topic_identity_entities_from_link(link: str) -> set[str]:
    raw = (link or "").strip()
    if not raw.startswith(("http://", "https://")):
        return set()
    out: set[str] = set()
    host = _host_from_link(raw)
    if host:
        for entity in _TOPIC_ENTITY_TOKENS:
            if entity and entity in host:
                out.add(entity)
        if host == "x.ai" or host.endswith(".x.ai"):
            out.add("xai")
    username = _x_status_username_from_link(raw)
    if not username:
        return out
    compact = re.sub(r"[^a-z0-9]+", "", username.lower())
    if not compact:
        return out
    hinted = _OFFICIAL_X_USERNAME_ENTITY_HINTS.get(compact)
    if hinted:
        out |= hinted
        return out
    for entity in _TOPIC_ENTITY_TOKENS:
        if not entity:
            continue
        if compact == entity:
            out.add(entity)
            continue
        if compact in {
            f"{entity}ai",
            f"{entity}labs",
            f"{entity}research",
            f"{entity}official",
        }:
            out.add(entity)
    return out


def _host_matches_base_domain(host: str, base: str) -> bool:
    host_lc = (host or "").strip().lower()
    base_lc = (base or "").strip().lower()
    if not host_lc or not base_lc:
        return False
    return host_lc == base_lc or host_lc.endswith("." + base_lc)


def _official_site_entities_from_link(link: str) -> set[str]:
    host = _host_from_link(link)
    if not host:
        return set()
    out: set[str] = set()
    for base, entities in _OFFICIAL_SITE_HOST_ENTITY_HINTS.items():
        if _host_matches_base_domain(host, base):
            out |= set(entities or set())
    return out


def _topic_is_distinctive_single_anchor(token: str) -> bool:
    raw = _topic_normalize_token(token)
    if len(raw) < 6:
        return False
    if raw in _TOPIC_ENTITY_TOKENS:
        return False
    if raw in _TOPIC_RELAXED_GENERIC:
        return False
    if raw in _TOPIC_LINK_ANCHOR_GENERIC:
        return False
    if raw in _TOPIC_WEAK_SINGLE_EVENT_ANCHORS:
        return False
    return bool(re.search(r"[a-z]", raw))


def _merge_topic_history_row(
    history: list[dict],
    *,
    tokens: set[str],
    link: str,
    title: str,
    ts: float,
) -> None:
    merged_tokens = set(tokens or set())
    if not merged_tokens:
        return
    raw_link = (link or "").strip()
    link_key = _normalize_link_for_dedupe(raw_link)
    raw_title = (title or "").strip()
    row_ts = float(ts or 0.0)
    for row in history or []:
        if not isinstance(row, dict):
            continue
        row_link = (row.get("link") or "").strip()
        row_key = _normalize_link_for_dedupe(row_link)
        if link_key and row_key and link_key != row_key:
            continue
        if raw_link and row_link and not link_key and raw_link != row_link:
            continue
        existing_tokens = row.get("tokens") if isinstance(row.get("tokens"), set) else set(row.get("tokens") or [])
        row["tokens"] = set(existing_tokens) | merged_tokens
        if raw_title and len(raw_title) > len((row.get("title") or "").strip()):
            row["title"] = raw_title
        row["ts"] = max(float(row.get("ts") or 0.0), row_ts)
        if raw_link and not row_link:
            row["link"] = raw_link
        return
    history.append(
        {
            "tokens": merged_tokens,
            "link": raw_link,
            "title": raw_title,
            "ts": row_ts,
        }
    )


# ---------------------------------------------------------------------------
# Text / item token extraction
# ---------------------------------------------------------------------------

def _topic_tokens_from_text(text: str) -> set[str]:
    raw = (text or "").lower()
    if not raw:
        return set()
    out = set()
    for w in _TOPIC_TOKEN_RE.findall(raw):
        w = _topic_normalize_token(w)
        if not w:
            continue
        if w in _TOPIC_STOPWORDS:
            continue
        if w.isdigit():
            continue
        out.add(w)
    out |= _topic_money_tokens(raw)
    return out


def _topic_tokens_for_item(item: RssItem) -> set[str]:
    title = (getattr(item, "title", None) or "").strip()
    desc = (getattr(item, "description", None) or "").strip()
    text = f"{title} {desc[:220]}".strip()
    return _topic_tokens_from_text(text)


def _topic_tokens_for_published_post(row: dict) -> set[str]:
    one_liner = (row.get("one_liner") or "").strip()
    link = (row.get("link") or "").strip()
    text = f"{one_liner} {link}".strip()
    tokens = _topic_tokens_from_text(text)
    if link:
        tokens |= _topic_anchor_tokens_from_link(link)
    return tokens


def _topic_tokens_for_redirect_match(tokens: set[str]) -> set[str]:
    """Precision-first набор токенов для redirect: выкидываем шум, но сохраняем entity/финансы/суммы."""
    out: set[str] = set()
    for tok in set(tokens or set()):
        t = (tok or "").strip().lower()
        if not t:
            continue
        if (
            t.startswith("amtb")
            or t in _TOPIC_ENTITY_TOKENS
            or t in _TOPIC_FINANCE_EVENT_TOKENS
        ):
            out.add(t)
            continue
        if t in _TOPIC_RELAXED_GENERIC:
            continue
        if t in _TOPIC_LINK_ANCHOR_GENERIC:
            continue
        out.add(t)
    return out


# ---------------------------------------------------------------------------
# Post redirect
# ---------------------------------------------------------------------------

def _find_topic_redirect_post_url(
    item: RssItem,
    history_posts: list[dict],
    target_chat_id: Optional[int],
    now_ts: Optional[float] = None,
) -> tuple[str, str]:
    """Найти в истории канала релевантный ранний пост для context-redirect."""
    if not POST_REDIRECT_ENABLED:
        return "", ""
    try:
        chat_id = int(target_chat_id or 0)
    except Exception:
        chat_id = 0
    if chat_id == 0:
        return "", ""
    candidate_link = (getattr(item, "link", None) or "").strip()
    candidate_tokens = _topic_tokens_for_item(item)
    candidate_link_tokens = _topic_anchor_tokens_from_link(candidate_link)
    candidate_tokens |= candidate_link_tokens
    candidate_tokens = _topic_tokens_for_redirect_match(candidate_tokens)
    if not candidate_tokens:
        return "", ""

    from helpers.hf_helpers import (  # noqa: E402 — lazy to avoid circular imports
        _is_distinct_hf_model_revisions_same_model,
        _is_distinct_hf_models_same_org,
    )

    now = float(now_ts or time.time())
    window_seconds = max(24, int(POST_REDIRECT_WINDOW_HOURS)) * 3600
    candidate_host = _host_from_link(candidate_link)
    candidate_github_repo = _github_repo_from_link(candidate_link)
    best_score = 0.0
    best_ts = 0.0
    best_url = ""
    best_reason = ""

    for row in history_posts:
        if not isinstance(row, dict):
            continue
        try:
            row_chat_id = int(row.get("chat_id") or 0)
        except Exception:
            continue
        if row_chat_id != chat_id:
            continue
        post_url = (row.get("post_url") or "").strip()
        if not post_url:
            continue
        row_ts = float(row.get("published_at") or row.get("ts") or 0.0)
        if row_ts > 0 and (now - row_ts) > window_seconds:
            continue

        hist_link = (row.get("link") or "").strip()
        if hist_link and hist_link == candidate_link:
            continue
        if _is_distinct_openai_codex_changelog_entries(candidate_link, hist_link):
            # Different entries on the same Codex changelog page are distinct events.
            continue
        if _is_distinct_github_release_tags_same_repo(candidate_link, hist_link):
            continue
        if _is_distinct_hf_model_revisions_same_model(candidate_link, hist_link):
            continue
        if _is_distinct_hf_models_same_org(candidate_link, hist_link):
            continue
        hist_github_repo = _github_repo_from_link(hist_link)
        if candidate_github_repo:
            if not hist_github_repo:
                # Keep GitHub release streams isolated from non-GitHub history.
                continue
            if candidate_github_repo != hist_github_repo:
                # Do not collapse unrelated GitHub repos into one topic stream.
                continue
        elif hist_github_repo:
            continue

        hist_tokens = _topic_tokens_for_published_post(row)
        hist_tokens = _topic_tokens_for_redirect_match(hist_tokens)
        if not hist_tokens:
            continue
        inter = candidate_tokens & hist_tokens
        if not inter:
            continue
        union = candidate_tokens | hist_tokens
        if not union:
            continue

        shared = len(inter)
        score = shared / float(len(union))
        mode = ""
        mode_tokens: list[str] = []
        shared_entities = sorted(t for t in inter if t in _TOPIC_ENTITY_TOKENS)
        shared_amount = sorted(t for t in inter if t.startswith("amtb"))
        shared_finance = sorted(t for t in inter if t in _TOPIC_FINANCE_EVENT_TOKENS)
        has_entity_signal = bool(shared_entities)
        if (
            has_entity_signal
            and
            shared >= int(POST_REDIRECT_MIN_SHARED_TOKENS)
            and score >= float(POST_REDIRECT_MIN_JACCARD)
        ):
            mode = "strict"
            mode_tokens = shared_entities[:4]

        hist_link_tokens = _topic_anchor_tokens_from_link(hist_link)
        shared_anchor = sorted(
            t for t in (candidate_link_tokens & hist_link_tokens)
            if len(t) >= 4 and t not in _TOPIC_RELAXED_GENERIC
        )
        anchor_min = max(2, int(POST_REDIRECT_MIN_ANCHOR_SHARED))
        if not mode and len(shared_anchor) >= anchor_min:
            anchor_union = candidate_link_tokens | hist_link_tokens
            anchor_score = len(shared_anchor) / float(len(anchor_union) or len(shared_anchor))
            strong_anchor_only = len(shared_anchor) >= (anchor_min + 2)
            if (
                anchor_score >= max(0.14, float(POST_REDIRECT_MIN_JACCARD) * 0.75)
                and (has_entity_signal or strong_anchor_only)
            ):
                score = anchor_score
                shared = len(shared_anchor)
                mode = "anchor_same_host" if candidate_host and candidate_host == _host_from_link(hist_link) else "anchor"
                mode_tokens = shared_anchor[:6]

        if not mode and candidate_host and hist_link:
            hist_host = _host_from_link(hist_link)
            if hist_host and hist_host != candidate_host:
                if shared_amount and shared_entities and shared_finance:
                    money_shared = len(shared_amount) + len(shared_entities) + len(shared_finance)
                    money_score = money_shared / float(len(union) or money_shared)
                    if money_score >= max(0.12, float(POST_REDIRECT_MIN_JACCARD) * 0.65):
                        score = money_score
                        shared = money_shared
                        mode = "money_cross_source"
                        mode_tokens = (shared_entities + shared_amount + shared_finance)[:6]

        if not mode:
            continue
        if score < best_score:
            continue
        if score == best_score and row_ts < best_ts:
            continue
        best_score = score
        best_ts = row_ts
        best_url = post_url
        best_reason = (
            f"redirect_{mode} score={score:.2f} shared={shared} "
            f"hist_link={hist_link or '-'}"
        )
        if mode_tokens:
            best_reason += f" anchors={','.join(mode_tokens)}"
    return best_url, best_reason


async def _resolve_topic_redirect_urls_for_publish(
    item: Optional[RssItem],
    chat_id_en: Optional[Union[int, str]],
    chat_id_ru: Optional[Union[int, str]],
) -> tuple[str, str]:
    if not POST_REDIRECT_ENABLED or item is None:
        return "", ""

    def _to_int(raw: Optional[Union[int, str]]) -> Optional[int]:
        try:
            val = int(raw) if raw is not None and str(raw).strip() else 0
        except Exception:
            return None
        return val or None

    en_chat = _to_int(chat_id_en)
    ru_chat = _to_int(chat_id_ru)
    if not en_chat and not ru_chat:
        return "", ""

    cutoff_ts = time.time() - max(24, int(POST_REDIRECT_WINDOW_HOURS)) * 3600
    history_posts = await _run_blocking(get_published_posts_since, cutoff_ts)
    if not history_posts:
        return "", ""

    dedupe = (getattr(item, "dedupe_key", None) or "").strip()
    en_url, en_reason = _find_topic_redirect_post_url(item, history_posts, en_chat)
    ru_url, ru_reason = _find_topic_redirect_post_url(item, history_posts, ru_chat)
    if en_url:
        logger.info("post redirect EN dedupe=%s chat=%s reason=%s", dedupe, en_chat, en_reason)
    if ru_url:
        logger.info("post redirect RU dedupe=%s chat=%s reason=%s", dedupe, ru_chat, ru_reason)
    return en_url, ru_url


# ---------------------------------------------------------------------------
# Topic duplicate guard
# ---------------------------------------------------------------------------

def _topic_duplicate_reason(
    candidate_tokens: set[str],
    candidate_link: str,
    history: list[dict],
    now_ts: Optional[float] = None,
) -> tuple[bool, str]:
    if not TOPIC_DUPLICATE_GUARD_ENABLED:
        return False, ""
    if not candidate_tokens:
        return False, ""

    from helpers.hf_helpers import (  # noqa: E402 — lazy to avoid circular imports
        _is_distinct_hf_model_revisions_same_model,
        _is_distinct_hf_models_same_org,
    )

    best_score = 0.0
    best_link = ""
    best_shared = 0
    best_mode = ""
    best_anchor_tokens: list[str] = []
    candidate_host = _host_from_link(candidate_link)
    candidate_github_repo = _github_repo_from_link(candidate_link)
    candidate_link_tokens = _topic_anchor_tokens_from_link(candidate_link)
    candidate_x_username = _x_status_username_from_link(candidate_link)
    now = float(now_ts or time.time())
    strict_window_seconds = max(10, int(TOPIC_DUPLICATE_WINDOW_MINUTES)) * 60
    anchor_window_seconds = max(
        max(10, int(TOPIC_DUPLICATE_WINDOW_MINUTES)),
        int(TOPIC_DUPLICATE_ANCHOR_WINDOW_MINUTES),
    ) * 60
    for row in history:
        if not isinstance(row, dict):
            continue
        row_ts = float(row.get("ts") or 0.0)
        strict_row_ok = row_ts <= 0 or (now - row_ts) <= strict_window_seconds
        anchor_row_ok = row_ts <= 0 or (now - row_ts) <= anchor_window_seconds
        hist_link = (row.get("link") or "").strip()
        if hist_link and hist_link == candidate_link:
            continue
        if _is_distinct_openai_codex_changelog_entries(candidate_link, hist_link):
            # Different entries on the same Codex changelog page are distinct events.
            continue
        if _is_distinct_github_release_tags_same_repo(candidate_link, hist_link):
            # Different release tags of the same repo are distinct changelog events.
            continue
        if _is_distinct_hf_model_revisions_same_model(candidate_link, hist_link):
            # Different HF revisions of the same model are distinct update events.
            continue
        if _is_distinct_hf_models_same_org(candidate_link, hist_link):
            # Different models in the same HF org are distinct update streams.
            continue
        hist_github_repo = _github_repo_from_link(hist_link)
        if candidate_github_repo:
            if not hist_github_repo:
                # Keep GitHub release streams isolated from non-GitHub history.
                continue
            if candidate_github_repo != hist_github_repo:
                # Distinct repos should not be blocked by relaxed/anchor overlap.
                continue
        elif hist_github_repo:
            continue
        hist_host = _host_from_link(hist_link)
        hist_tokens = row.get("tokens") if isinstance(row.get("tokens"), set) else set(row.get("tokens") or [])
        if not hist_tokens:
            continue
        hist_link_tokens = _topic_anchor_tokens_from_link(hist_link)
        inter = candidate_tokens & hist_tokens
        shared = len(inter)
        union = candidate_tokens | hist_tokens
        if not union:
            continue
        score = shared / float(len(union))
        shared_entities = sorted(t for t in inter if t in _TOPIC_ENTITY_TOKENS)
        shared_amount = sorted(t for t in inter if t.startswith("amtb"))
        shared_precise = sorted(
            t for t in inter
            if len(t) >= 6
            and t not in _TOPIC_RELAXED_GENERIC
            and t not in _TOPIC_LINK_ANCHOR_GENERIC
        )
        hist_x_username = _x_status_username_from_link(hist_link)
        if (
            strict_row_ok
            and candidate_x_username
            and hist_x_username
            and candidate_x_username == hist_x_username
        ):
            shared_strong = sorted(set(shared_entities + shared_amount + shared_precise))
            if (
                score >= max(0.34, float(TOPIC_DUPLICATE_RELAXED_MIN_JACCARD) + 0.18)
                and len(shared_strong) >= max(5, int(TOPIC_DUPLICATE_RELAXED_MIN_SHARED_TOKENS) + 2)
                and (len(shared_entities) >= 1 or len(shared_precise) >= 5)
            ):
                if score > best_score or (score == best_score and len(shared_strong) > best_shared):
                    best_score = score
                    best_link = hist_link
                    best_shared = len(shared_strong)
                    best_mode = "x_same_author"
                    best_anchor_tokens = shared_strong[:6]
                continue
        if strict_row_ok and bool(candidate_x_username) != bool(hist_x_username):
            x_link = candidate_link if candidate_x_username else hist_link
            site_link = hist_link if candidate_x_username else candidate_link
            x_entities = _topic_identity_entities_from_link(x_link)
            site_entities = _topic_identity_entities_from_link(site_link)
            shared_identity = sorted(x_entities & site_entities)
            if shared_identity:
                official_anchor_tokens = set(shared_precise)
                if candidate_x_username:
                    official_anchor_tokens |= (candidate_tokens & hist_link_tokens)
                else:
                    official_anchor_tokens |= (hist_tokens & candidate_link_tokens)
                official_anchor_tokens = {
                    t for t in official_anchor_tokens
                    if len(t) >= 4
                    and t not in _TOPIC_ENTITY_TOKENS
                    and t not in _TOPIC_RELAXED_GENERIC
                    and t not in _TOPIC_LINK_ANCHOR_GENERIC
                }
                strong_anchor_tokens = sorted(official_anchor_tokens)
                shared_distinctive_link_anchors = sorted(
                    t for t in (candidate_link_tokens & hist_link_tokens)
                    if t in official_anchor_tokens and _topic_is_distinctive_single_anchor(t)
                )
                strong_anchor_ok = len(strong_anchor_tokens) >= 2 or bool(shared_distinctive_link_anchors)
                if strong_anchor_ok:
                    official_union = (
                        candidate_tokens
                        | hist_tokens
                        | candidate_link_tokens
                        | hist_link_tokens
                    )
                    official_shared = len(shared_identity) + min(4, len(strong_anchor_tokens))
                    official_score = official_shared / float(len(official_union) or official_shared)
                    if (
                        official_score > best_score
                        or (
                            official_score == best_score
                            and official_shared > best_shared
                        )
                    ):
                        best_score = official_score
                        best_link = hist_link
                        best_shared = official_shared
                        best_mode = "official_x_cross_source"
                        best_anchor_tokens = (shared_identity + strong_anchor_tokens)[:6]
                    continue
        candidate_official_entities = _official_site_entities_from_link(candidate_link)
        hist_official_entities = _official_site_entities_from_link(hist_link)
        if (
            strict_row_ok
            and not candidate_x_username
            and not hist_x_username
            and bool(candidate_official_entities) != bool(hist_official_entities)
        ):
            official_entities = candidate_official_entities | hist_official_entities
            shared_identity = sorted(set(shared_entities) & official_entities)
            if shared_identity:
                official_anchor_tokens = set(shared_precise)
                official_anchor_tokens |= (candidate_tokens & hist_link_tokens)
                official_anchor_tokens |= (hist_tokens & candidate_link_tokens)
                official_anchor_tokens = {
                    t for t in official_anchor_tokens
                    if len(t) >= 4
                    and t not in _TOPIC_ENTITY_TOKENS
                    and t not in _TOPIC_RELAXED_GENERIC
                    and t not in _TOPIC_LINK_ANCHOR_GENERIC
                }
                strong_anchor_tokens = sorted(official_anchor_tokens)
                shared_distinctive_link_anchors = sorted(
                    t for t in (candidate_link_tokens & hist_link_tokens)
                    if t in official_anchor_tokens and _topic_is_distinctive_single_anchor(t)
                )
                strong_anchor_ok = len(strong_anchor_tokens) >= 2 or bool(shared_distinctive_link_anchors)
                if strong_anchor_ok:
                    official_union = (
                        candidate_tokens
                        | hist_tokens
                        | candidate_link_tokens
                        | hist_link_tokens
                    )
                    official_shared = len(shared_identity) + min(4, len(strong_anchor_tokens))
                    official_score = official_shared / float(len(official_union) or official_shared)
                    if (
                        official_score > best_score
                        or (
                            official_score == best_score
                            and official_shared > best_shared
                        )
                    ):
                        best_score = official_score
                        best_link = hist_link
                        best_shared = official_shared
                        best_mode = "official_site_cross_source"
                        best_anchor_tokens = (shared_identity + strong_anchor_tokens)[:6]
                    continue
        if (
            strict_row_ok
            and
            shared >= TOPIC_DUPLICATE_MIN_SHARED_TOKENS
            and score >= float(TOPIC_DUPLICATE_JACCARD_MIN)
            and score >= best_score
        ):
            best_score = score
            best_link = hist_link
            best_shared = shared
            best_mode = "strict"
            best_anchor_tokens = []
            continue
        shared_link_anchor = sorted(
            t for t in (candidate_link_tokens & hist_link_tokens)
            if len(t) >= 4 and t not in _TOPIC_RELAXED_GENERIC
        )
        if anchor_row_ok and len(shared_link_anchor) >= 2:
            anchor_union = candidate_link_tokens | hist_link_tokens
            anchor_score = len(shared_link_anchor) / float(len(anchor_union) or len(shared_link_anchor))
            mode = "anchor_same_host" if candidate_host and hist_host and candidate_host == hist_host else "anchor_cross_source"
            if (
                anchor_score > best_score
                or (
                    anchor_score == best_score
                    and len(shared_link_anchor) > best_shared
                )
            ):
                best_score = anchor_score
                best_link = hist_link
                best_shared = len(shared_link_anchor)
                best_mode = mode
                best_anchor_tokens = shared_link_anchor[:6]
            continue
        if strict_row_ok and candidate_host and hist_host and candidate_host != hist_host:
            if shared_amount:
                shared_finance = sorted(t for t in inter if t in _TOPIC_FINANCE_EVENT_TOKENS)
                if shared_entities and shared_finance:
                    money_shared = len(shared_entities) + len(shared_finance) + len(shared_amount)
                    money_score = money_shared / float(len(union) or money_shared)
                    if money_score >= max(0.08, best_score):
                        best_score = money_score
                        best_link = hist_link
                        best_shared = money_shared
                        best_mode = "money_cross_source"
                        best_anchor_tokens = (shared_entities + shared_amount + shared_finance)[:6]
                        continue
        if not TOPIC_DUPLICATE_RELAXED_ENABLED:
            continue
        # Relaxed mode should guard "same theme" over the full topic horizon (1-2 days),
        # not only strict short window, otherwise near-day repeats leak through.
        if not anchor_row_ok:
            continue
        if not candidate_host or not hist_host:
            continue
        shared_anchor = sorted(
            t for t in inter
            if len(t) >= 4 and t not in _TOPIC_RELAXED_GENERIC
        )
        shared_entities = sorted(t for t in inter if t in _TOPIC_ENTITY_TOKENS)
        if candidate_host and hist_host and candidate_host != hist_host and not shared_entities:
            # Cross-source relaxed dedup without shared entity is too noisy
            # (e.g. generic capability words like coding/context/tool).
            continue
        shared_relaxed = sorted(set(shared_anchor + shared_entities))
        # Targeted same-theme guard: even 2-token overlap can be enough when it contains
        # a strong entity (e.g. anthropic/openai) + one concrete topic token (e.g. pentagon).
        relaxed_entity_combo_ok = len(shared_entities) >= 1 and len(shared_anchor) >= 2
        if (
            (
                len(shared_relaxed) >= TOPIC_DUPLICATE_RELAXED_MIN_SHARED_TOKENS
                or relaxed_entity_combo_ok
            )
            and score >= float(TOPIC_DUPLICATE_RELAXED_MIN_JACCARD)
            and score >= best_score
        ):
            best_score = score
            best_link = hist_link
            best_shared = len(shared_relaxed)
            best_mode = "relaxed_same_host" if candidate_host == hist_host else "relaxed_cross_source"
            best_anchor_tokens = shared_relaxed[:6]
    if best_score <= 0:
        return False, ""
    reason = f"topic_{best_mode or 'strict'} score={best_score:.2f} shared={best_shared} link={best_link or '-'}"
    if best_anchor_tokens:
        reason += f" anchors={','.join(best_anchor_tokens)}"
    return True, reason


def _is_topic_duplicate_hard_block(reason: str) -> bool:
    """Only exact-ish / high-confidence same-event topic matches should block autopublish."""
    raw = (reason or "").strip()
    if not raw.startswith("topic_"):
        return False
    m = _TOPIC_DUP_REASON_RE.match(raw)
    if not m:
        return False
    mode = (m.group("mode") or "").strip().lower()
    try:
        score = float(m.group("score") or 0.0)
    except Exception:
        score = 0.0
    try:
        shared = int(m.group("shared") or 0)
    except Exception:
        shared = 0

    link = ""
    link_match = _TOPIC_DUP_REASON_LINK_RE.search(raw)
    if link_match:
        link = (link_match.group("link") or "").strip()
    host = _host_from_link(link)

    if mode == "strict":
        return True
    if mode == "x_same_author":
        return True
    if mode == "official_x_cross_source":
        return True
    if mode == "official_site_cross_source":
        return True
    if mode == "anchor_same_host":
        return True
    if mode == "anchor_cross_source":
        return shared >= 3 or score >= 0.34
    if mode == "relaxed_same_host":
        if host in _RELAXED_SAME_HOST_ALWAYS_HARD_HOSTS:
            return True
        # Broad news sites often publish multiple distinct stories about the same company/topic.
        # Keep low-confidence same-host relaxed matches as soft duplicates there, and only hard-block
        # when overlap is materially stronger.
        return shared >= 5 or score >= 0.24
    return False
