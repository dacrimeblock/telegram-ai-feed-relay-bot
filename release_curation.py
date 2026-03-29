# -*- coding: utf-8 -*-
import re
from dataclasses import dataclass


_VERSION_RE = re.compile(
    r"\b(?:v)?\d{1,4}(?:\.\d+){1,4}(?:-(?:alpha|beta|rc|hotfix|patch|preview)[a-z0-9.\-]*)?\b",
    flags=re.I,
)
_PRODUCT_SPLIT_RE = re.compile(r"\s*[:\-\u2014]\s*")
_NON_SLUG_RE = re.compile(r"[^a-z0-9]+")
_WS_RE = re.compile(r"\s+")

_MICRO_KEYWORDS = (
    "beta",
    "hotfix",
    "patch",
    "ci",
    "spellcheck",
    "docs",
    "documentation",
    "doc update",
    "typo",
    "lint",
    "internal",
    "chore",
    "cleanup",
    "refactor",
    "build pipeline",
    "workflow",
)
_MAJOR_KEYWORDS = (
    "security",
    "incident",
    "vulnerability",
    "funding",
    "raised",
    "series",
    "acquisition",
    "acquired",
    "partnership",
    "partnered",
    "launch",
    "released",
    "release notes",
    "general availability",
    "support",
)


@dataclass
class ReleaseCurationInfo:
    applicable: bool
    product: str
    product_slug: str
    version: str
    release_cycle: str
    group_key: str
    is_micro: bool
    is_major: bool
    reason: str = ""


def _strip_html_tags(text: str) -> str:
    return re.sub(r"<[^>]+>", " ", text or "")


def _clean_text(text: str) -> str:
    out = _strip_html_tags(text or "")
    out = _WS_RE.sub(" ", out).strip()
    return out


def _slugify(text: str) -> str:
    raw = (text or "").strip().lower()
    raw = _NON_SLUG_RE.sub("-", raw)
    return raw.strip("-")


def _extract_product(title: str, link: str = "") -> str:
    t = _clean_text(title)
    if not t:
        return ""
    parts = _PRODUCT_SPLIT_RE.split(t, maxsplit=1)
    if parts and parts[0]:
        left = parts[0].strip()
        m_ver = _VERSION_RE.search(left)
        if m_ver and m_ver.start() > 0:
            left = left[: m_ver.start()].strip()
        if left:
            # Cut trailing release verbs in loose titles: "OpenClaw docs update" -> "OpenClaw"
            left = re.sub(r"\b(released?|release|beta|docs?|update|patch|hotfix)\b.*$", "", left, flags=re.I).strip()
        if 2 <= len(left) <= 48:
            return left
    words = re.findall(r"[A-Za-z][A-Za-z0-9+._-]{1,30}", t)
    if words:
        return words[0]
    if link:
        host = re.sub(r"^https?://", "", link.strip(), flags=re.I).split("/", 1)[0]
        host = host.split(":")[0]
        host = host.replace("www.", "")
        if host:
            return host.split(".")[0]
    return ""


def _extract_version(text: str) -> str:
    found = _VERSION_RE.findall(_clean_text(text).lower())
    if not found:
        return ""
    # Prefer the longest token to keep rich forms (e.g. 2026.2.21-beta.1)
    found.sort(key=len, reverse=True)
    return found[0].lstrip("v")


def _normalize_release_cycle(version: str) -> str:
    raw = (version or "").strip().lower().lstrip("v")
    if not raw:
        return ""
    # beta/rc/alpha/hotfix/patch belong to the same main cycle
    raw = re.sub(r"-(?:alpha|beta|rc|hotfix|patch|preview)[a-z0-9.\-]*$", "", raw)
    # Releasebot often emits same event as vX.Y.Z-0, vX.Y.Z-1, ...; keep them in one merge cycle.
    raw = re.sub(r"-\d+(?:\.\d+)*$", "", raw)
    return raw


def _classify_micro_major(title: str, description: str) -> tuple[bool, bool, str]:
    hay = f"{_clean_text(title)} {_clean_text(description)}".lower()
    has_micro = any(k in hay for k in _MICRO_KEYWORDS)
    has_major = any(k in hay for k in _MAJOR_KEYWORDS)
    if has_micro and not has_major:
        return True, False, "kw:micro"
    if has_major and not has_micro:
        return False, True, "kw:major"
    if has_micro and has_major:
        # release + beta/etc in one item: treat as major to keep the event visible
        return False, True, "kw:mixed_major"
    # release-like default: treat as major if there is a version marker
    if _extract_version(hay):
        return False, True, "version_major"
    return False, True, "default_major"


def analyze_release_item(
    title: str,
    description: str,
    link: str,
    *,
    fallback_group_day: str = "",
) -> ReleaseCurationInfo:
    product = _extract_product(title, link)
    product_slug = _slugify(product)
    version = _extract_version(title) or _extract_version(description) or _extract_version(link)
    release_cycle = _normalize_release_cycle(version)
    if not product_slug:
        return ReleaseCurationInfo(
            applicable=False,
            product=product,
            product_slug=product_slug,
            version=version,
            release_cycle=release_cycle,
            group_key="",
            is_micro=False,
            is_major=False,
            reason="no_product",
        )
    suffix = release_cycle or (fallback_group_day or "")
    group_key = f"{product_slug}:{suffix}" if suffix else product_slug
    is_micro, is_major, reason = _classify_micro_major(title, description)
    return ReleaseCurationInfo(
        applicable=True,
        product=product,
        product_slug=product_slug,
        version=version,
        release_cycle=release_cycle,
        group_key=group_key,
        is_micro=is_micro,
        is_major=is_major,
        reason=reason,
    )


def _normalize_clause(text: str) -> str:
    out = _clean_text(text or "")
    out = re.sub(r"^[•▪\-\u2013\u2014🦞\s]+", "", out)
    out = out.strip(" .;")
    return out


def merge_release_oneliners(base: str, incoming: str, *, max_clauses: int = 3) -> str:
    first = _normalize_clause(base)
    second = _normalize_clause(incoming)
    if not first:
        return second
    if not second:
        return first
    n1 = _slugify(first)
    n2 = _slugify(second)
    if n2 and (n2 in n1 or n1 in n2):
        return first
    clauses = [c.strip() for c in re.split(r"\s*;\s*", first) if c.strip()]
    clauses.append(second)
    # keep the main first clause + latest tails
    max_keep = max(2, int(max_clauses or 3))
    if len(clauses) > max_keep:
        clauses = [clauses[0]] + clauses[-(max_keep - 1) :]
    return "; ".join(clauses)
