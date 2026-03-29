# -*- coding: utf-8 -*-
"""Structured JSON logging setup.

When LOG_FORMAT=json (env), emits newline-delimited JSON.
Otherwise falls back to the standard human-readable format.
"""
import json
import logging
import os
import time


class _JsonFormatter(logging.Formatter):
    """Emit one JSON object per log record (no pretty-print, one line per event)."""

    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": self.formatTime(record, self.datefmt),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        if record.exc_info and record.exc_info[0] is not None:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


_TEXT_FORMAT = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"


def setup_logging() -> None:
    """Call once at process start (before any logger is used)."""
    log_format = (os.environ.get("LOG_FORMAT") or "text").strip().lower()
    root = logging.getLogger()
    root.setLevel(logging.INFO)

    if root.handlers:
        return

    handler = logging.StreamHandler()
    if log_format == "json":
        handler.setFormatter(_JsonFormatter())
    else:
        handler.setFormatter(logging.Formatter(_TEXT_FORMAT))
    root.addHandler(handler)
