#!/usr/bin/env python3
"""Lightweight audit for the sanitized open-source copy."""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BLOCKED_PATHS = {
    ".env",
    ".env.staging",
    "AGENTS.md",
    "CODEX.md",
    "CLAUDE.md",
    "CURSOR.md",
    "PROJECT_STATE.md",
    "PARALLEL_WORKFLOW.md",
    "dolbaeb.md",
    ".cursor",
    "reports",
    "tmp",
    "data",
    "data-staging",
}
BLOCKED_SUFFIXES = (
    ".db",
    ".db-shm",
    ".db-wal",
    ".sqlite",
    ".sqlite-shm",
    ".sqlite-wal",
    ".session",
    ".pem",
    ".key",
    ".crt",
)
ABSOLUTE_PATH_RE = re.compile(r"/Users/[A-Za-z0-9._-]+/")
ASSISTANT_RE = re.compile(r"\b(?:CURSOR\.md|PROJECT_STATE\.md|CODEX\.md|CLAUDE\.md|sync_cursor_context|context-refresh)\b")
BRAND_RE = re.compile(r"releasebot\.io/feed|rss\.app/feeds", flags=re.I)


def iter_files():
    for path in ROOT.rglob("*"):
        rel = path.relative_to(ROOT)
        if ".git" in rel.parts or "__pycache__" in rel.parts:
            continue
        yield path, rel.as_posix()


def main() -> int:
    blocking = []
    warnings = []
    for path, rel in iter_files():
        if rel == "scripts/open_source_audit.py":
            continue
        if rel in BLOCKED_PATHS or any(rel.startswith(prefix + "/") for prefix in BLOCKED_PATHS):
            blocking.append(rel)
            continue
        if path.is_file() and rel.endswith(BLOCKED_SUFFIXES):
            blocking.append(rel)
            continue
        if not path.is_file():
            continue
        text = ""
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        if ABSOLUTE_PATH_RE.search(text):
            blocking.append(f"{rel}: absolute local path")
        if ASSISTANT_RE.search(text):
            warnings.append(f"{rel}: assistant-specific reference")
        if rel.endswith((".md", ".env.example", ".env.staging.example")) and BRAND_RE.search(text):
            warnings.append(f"{rel}: brand/source-specific default")

    print("Open-source audit")
    print(f"Root: {ROOT}")
    if blocking:
        print("\nBlocking")
        for item in sorted(set(blocking)):
            print(f"- {item}")
    if warnings:
        print("\nWarnings")
        for item in sorted(set(warnings)):
            print(f"- {item}")
    print("\nSummary")
    print(f"- blocking: {len(set(blocking))}")
    print(f"- warnings: {len(set(warnings))}")
    if blocking:
        print("- status: not ready")
        return 1
    print("- status: ready for review")
    return 0


if __name__ == "__main__":
    sys.exit(main())
