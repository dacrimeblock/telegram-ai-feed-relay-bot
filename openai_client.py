# -*- coding: utf-8 -*-
"""Shared lazy-singleton OpenAI client factory + retry helpers.

Used by llm_*.py and llm_gate.py to avoid duplicating client management code.
"""
import asyncio
import logging
import time

from openai import OpenAI
from openai import (
    APIConnectionError as _APIConnectionError,
    APITimeoutError as _APITimeoutError,
    InternalServerError as _InternalServerError,
    RateLimitError as _RateLimitError,
)

from config import LLM_RETRY_ATTEMPTS, LLM_RETRY_BACKOFF_SECONDS, OPENAI_API_KEY, OPENAI_API_KEY_RU

logger = logging.getLogger("rss-mod-bot")
_LLM_RETRYABLE = (_RateLimitError, _APITimeoutError, _APIConnectionError, _InternalServerError)

_cached_client_en = None
_cached_client_en_key = ""
_cached_client_en_cls = None
_cached_client_ru = None
_cached_client_ru_key = ""
_cached_client_ru_cls = None


def get_client_en():
    """Lazy singleton for the EN OpenAI client. Recreated if API key or class changes."""
    global _cached_client_en, _cached_client_en_key, _cached_client_en_cls
    key = OPENAI_API_KEY or ""
    cls = OpenAI
    if _cached_client_en is None or key != _cached_client_en_key or cls is not _cached_client_en_cls:
        _cached_client_en = cls(api_key=key)
        _cached_client_en_key = key
        _cached_client_en_cls = cls
    return _cached_client_en


def get_client_ru():
    """Lazy singleton for the RU OpenAI client. Recreated if API key or class changes."""
    global _cached_client_ru, _cached_client_ru_key, _cached_client_ru_cls
    key = OPENAI_API_KEY_RU or ""
    cls = OpenAI
    if _cached_client_ru is None or key != _cached_client_ru_key or cls is not _cached_client_ru_cls:
        _cached_client_ru = cls(api_key=key)
        _cached_client_ru_key = key
        _cached_client_ru_cls = cls
    return _cached_client_ru


def reset_cached_clients():
    """For testing only: force client re-creation on next call."""
    global _cached_client_en, _cached_client_en_key, _cached_client_en_cls
    global _cached_client_ru, _cached_client_ru_key, _cached_client_ru_cls
    _cached_client_en = None
    _cached_client_en_key = ""
    _cached_client_en_cls = None
    _cached_client_ru = None
    _cached_client_ru_key = ""
    _cached_client_ru_cls = None


def llm_completion_with_retry(
    client: OpenAI,
    *,
    model: str,
    messages: list,
    temperature: float = 0.2,
    max_tokens: int = 200,
    max_attempts: int = 0,
    backoff_seconds: float = 0.0,
):
    """Sync retry wrapper for OpenAI chat completions."""
    attempts = max(1, max_attempts or LLM_RETRY_ATTEMPTS)
    backoff = max(0.1, backoff_seconds or LLM_RETRY_BACKOFF_SECONDS)
    last_error = None
    for attempt in range(1, attempts + 1):
        try:
            return client.chat.completions.create(
                model=model,
                messages=messages,
                temperature=temperature,
                max_tokens=max_tokens,
            )
        except _LLM_RETRYABLE as e:
            last_error = e
            if attempt < attempts:
                wait = backoff * attempt
                logger.warning(
                    "llm retry %s/%s model=%s: %s (wait %.1fs)",
                    attempt, attempts, model, type(e).__name__, wait,
                )
                time.sleep(wait)
            else:
                logger.warning("llm retry exhausted %s/%s model=%s: %s", attempt, attempts, model, e)
        except Exception:
            raise
    raise last_error  # type: ignore[misc]


async def llm_completion_with_retry_async(
    client: OpenAI,
    *,
    model: str,
    messages: list,
    temperature: float = 0.2,
    max_tokens: int = 200,
    max_attempts: int = 0,
    backoff_seconds: float = 0.0,
):
    """Async retry wrapper — uses ``asyncio.sleep`` instead of ``time.sleep``."""
    attempts = max(1, max_attempts or LLM_RETRY_ATTEMPTS)
    backoff = max(0.1, backoff_seconds or LLM_RETRY_BACKOFF_SECONDS)
    last_error = None
    for attempt in range(1, attempts + 1):
        try:
            return await asyncio.to_thread(
                client.chat.completions.create,
                model=model,
                messages=messages,
                temperature=temperature,
                max_tokens=max_tokens,
            )
        except _LLM_RETRYABLE as e:
            last_error = e
            if attempt < attempts:
                wait = backoff * attempt
                logger.warning(
                    "llm async retry %s/%s model=%s: %s (wait %.1fs)",
                    attempt, attempts, model, type(e).__name__, wait,
                )
                await asyncio.sleep(wait)
            else:
                logger.warning("llm async retry exhausted %s/%s model=%s: %s", attempt, attempts, model, e)
        except Exception:
            raise
    raise last_error  # type: ignore[misc]
