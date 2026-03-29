# -*- coding: utf-8 -*-
"""Универсальный async-слой загрузки HTML-страниц: единые заголовки, таймауты, retry при 429/5xx.
При 403 для openai.com опционально пробуем curl_cffi (имитация TLS Chrome) — ставится отдельно: pip install curl_cffi.

Публичный API:
  async get_page_response(url, ...) -> Optional[aiohttp.ClientResponse]
  get_page_response_sync(url, ...) -> Optional[requests.Response]  (legacy sync wrapper)
"""
import asyncio
from http.cookies import SimpleCookie
import logging
import time
from typing import Optional
from urllib.parse import urlparse

import aiohttp
from config import AXIOS_AUTH_COOKIE, AXIOS_AUTH_HEADERS, AXIOS_AUTH_HOSTS

logger = logging.getLogger("rss-mod-bot")

_CURL_CFFI_REQUESTS = None


def _curl_cffi_get(url: str, timeout: int, headers: dict, stream: bool):
    """Один GET через curl_cffi (impersonate Chrome TLS). Синхронный fallback."""
    global _CURL_CFFI_REQUESTS
    if _CURL_CFFI_REQUESTS is None:
        try:
            import curl_cffi.requests as cc
            _CURL_CFFI_REQUESTS = cc
        except ImportError:
            return None
    try:
        kw = {
            "url": url,
            "impersonate": "chrome120",
            "timeout": timeout,
            "allow_redirects": True,
            "stream": bool(stream),
        }
        if headers:
            kw["headers"] = headers
        r = _CURL_CFFI_REQUESTS.get(**kw)
        return r
    except Exception as e:
        logger.debug("get_page_response: curl_cffi fallback failed %s: %s", url[:80], e)
        return None


DEFAULT_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; rv:121.0) Gecko/20100101 Firefox/121.0",
    "Accept": "text/html,application/xhtml+xml",
    "Accept-Language": "en-US,en;q=0.9,ru;q=0.8",
    "Accept-Encoding": "gzip, deflate, br",
}

_CHROME_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
DOMAIN_EXTRA_HEADERS = {
    "openai.com": {
        "User-Agent": _CHROME_UA,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Referer": "https://openai.com/",
        "Origin": "https://openai.com",
        "Sec-Fetch-Dest": "document",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Site": "same-origin",
        "Upgrade-Insecure-Requests": "1",
    },
    "www.openai.com": {
        "User-Agent": _CHROME_UA,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Referer": "https://openai.com/",
        "Origin": "https://openai.com",
        "Sec-Fetch-Dest": "document",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Site": "same-origin",
        "Upgrade-Insecure-Requests": "1",
    },
}

RETRY_STATUSES = {429, 502, 503, 504}
CONDITIONAL_403_RETRY_DOMAINS = frozenset({"openai.com", "www.openai.com"})
DEFAULT_MAX_RETRIES = 2
DEFAULT_BACKOFF_SECONDS = 1.0
CURL_CFFI_MAX_ATTEMPTS = 3
CURL_CFFI_BACKOFF_SECONDS = 1.5
GOOGLEBOT_UA = "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)"

_SESSION: Optional[aiohttp.ClientSession] = None


async def _get_session() -> aiohttp.ClientSession:
    global _SESSION
    if _SESSION is not None and not _SESSION.closed:
        return _SESSION
    connector = aiohttp.TCPConnector(limit=20, limit_per_host=10, ttl_dns_cache=300)
    _SESSION = aiohttp.ClientSession(connector=connector)
    return _SESSION


async def close_session() -> None:
    """Gracefully close the shared aiohttp session."""
    global _SESSION
    if _SESSION is not None and not _SESSION.closed:
        await _SESSION.close()
        _SESSION = None


def _headers_for_url(url: str, base_headers: dict) -> dict:
    h = dict(base_headers)
    try:
        host = ((urlparse(url).netloc or "").strip().lower()).split(":", 1)[0]
        if host in DOMAIN_EXTRA_HEADERS:
            h.update(DOMAIN_EXTRA_HEADERS[host])
    except Exception:
        pass
    return h


def _parse_cookie_header(raw: str) -> dict:
    cookie_raw = (raw or "").strip()
    if not cookie_raw:
        return {}
    simple = SimpleCookie()
    try:
        simple.load(cookie_raw)
    except Exception:
        simple = SimpleCookie()
    out = {
        morsel.key: morsel.value
        for morsel in simple.values()
        if getattr(morsel, "key", "") and getattr(morsel, "value", "")
    }
    if out:
        return out
    # Fallback for slightly malformed browser-export strings.
    for token in cookie_raw.split(";"):
        part = (token or "").strip()
        if "=" not in part:
            continue
        key, value = part.split("=", 1)
        key = (key or "").strip()
        value = (value or "").strip()
        if key and value:
            out[key] = value
    return out


def _host_matches_base_domain(host: str, base: str) -> bool:
    host_s = (host or "").strip().lower()
    base_s = (base or "").strip().lower()
    if not host_s or not base_s:
        return False
    return host_s == base_s or host_s.endswith(f".{base_s}")


def _axios_auth_for_url(url: str) -> tuple[dict, Optional[dict]]:
    try:
        host = ((urlparse(url).netloc or "").strip().lower()).split(":", 1)[0]
    except Exception:
        host = ""
    if not host:
        return {}, None
    if not any(_host_matches_base_domain(host, base) for base in AXIOS_AUTH_HOSTS):
        return {}, None

    headers: dict = {}
    cookies: dict = {}

    for key, value in (AXIOS_AUTH_HEADERS or {}).items():
        key_s = (key or "").strip()
        value_s = (value or "").strip()
        if not key_s or not value_s:
            continue
        if key_s.lower() == "cookie":
            cookies.update(_parse_cookie_header(value_s))
            continue
        headers[key_s] = value_s
    if AXIOS_AUTH_COOKIE:
        cookies.update(_parse_cookie_header(AXIOS_AUTH_COOKIE))

    if cookies:
        lower_headers = {k.lower() for k in headers}
        if "referer" not in lower_headers:
            headers["Referer"] = "https://api.axios.com/login/"
    return headers, (cookies or None)


class _AsyncResponseWrapper:
    """Thin wrapper to provide .text, .status_code, .headers, .url on aiohttp response."""

    def __init__(self, resp: aiohttp.ClientResponse, body: Optional[bytes] = None):
        self._resp = resp
        self._body = body
        self.status_code = resp.status
        self.headers = resp.headers
        self.url = str(resp.url)

    @property
    def text(self) -> str:
        if self._body is not None:
            encoding = self._resp.get_encoding()
            return self._body.decode(encoding or "utf-8", errors="replace")
        return ""

    @property
    def content(self) -> bytes:
        return self._body or b""

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise aiohttp.ClientResponseError(
                request_info=self._resp.request_info,
                history=self._resp.history,
                status=self.status_code,
                message=f"HTTP {self.status_code}",
                headers=self._resp.headers,
            )


async def get_page_response(
    url: str,
    timeout: int = 20,
    stream: bool = False,
    headers: Optional[dict] = None,
    max_retries: int = DEFAULT_MAX_RETRIES,
    backoff_seconds: float = DEFAULT_BACKOFF_SECONDS,
    allow_domain_fallbacks: bool = True,
    require_html: bool = False,
) -> Optional[_AsyncResponseWrapper]:
    """Async GET url с едиными заголовками; при 429/5xx — до max_retries повторов с backoff.
    Возвращает _AsyncResponseWrapper или None при ошибке/таймауте после всех попыток.
    """
    if not url or not url.startswith("http"):
        return None
    h = _headers_for_url(url, headers or DEFAULT_HEADERS)
    auth_headers, auth_cookies = _axios_auth_for_url(url)
    if auth_headers:
        h.update(auth_headers)
    last_exc = None
    last_status = None
    tried_googlebot = False
    session = await _get_session()
    client_timeout = aiohttp.ClientTimeout(total=timeout)

    for attempt in range(max(1, max_retries) + 1):
        try:
            async with session.get(
                url,
                headers=h,
                cookies=auth_cookies,
                timeout=client_timeout,
                allow_redirects=True,
            ) as resp:
                if str(resp.url) != url:
                    logger.debug("get_page_response: redirect %s -> %s", url[:80], str(resp.url)[:80])

                if allow_domain_fallbacks and resp.status == 403 and not tried_googlebot:
                    try:
                        netloc = (urlparse(url).netloc or "").strip().lower()
                        if netloc in CONDITIONAL_403_RETRY_DOMAINS:
                            h = dict(h)
                            h["User-Agent"] = GOOGLEBOT_UA
                            tried_googlebot = True
                            await asyncio.sleep(backoff_seconds)
                            continue
                    except Exception:
                        pass

                if resp.status in RETRY_STATUSES and attempt < max_retries - 1:
                    sleep_for = backoff_seconds * (2 ** attempt)
                    logger.debug(
                        "get_page_response: %s status=%s retry %s/%s in %.1fs",
                        url[:80], resp.status, attempt + 1, max_retries, sleep_for,
                    )
                    last_status = resp.status
                    await asyncio.sleep(sleep_for)
                    continue

                if resp.status >= 400:
                    last_status = resp.status
                    last_exc = aiohttp.ClientResponseError(
                        request_info=resp.request_info,
                        history=resp.history,
                        status=resp.status,
                        message=f"HTTP {resp.status}",
                        headers=resp.headers,
                    )
                    if resp.status not in RETRY_STATUSES:
                        break
                    if attempt < max_retries - 1:
                        sleep_for = backoff_seconds * (2 ** attempt)
                        await asyncio.sleep(sleep_for)
                        continue
                    break

                if require_html:
                    ct = resp.headers.get("Content-Type", "")
                    if "html" not in ct.lower():
                        logger.debug(
                            "get_page_response: non-HTML Content-Type '%s' for %s, skipping",
                            ct, url[:80],
                        )
                        return None

                body = await resp.read() if not stream else None
                return _AsyncResponseWrapper(resp, body)

        except asyncio.TimeoutError:
            last_exc = asyncio.TimeoutError(f"Timeout fetching {url[:80]}")
            if attempt < max_retries - 1:
                sleep_for = backoff_seconds * (2 ** attempt)
                logger.debug("get_page_response: timeout %s retry %s/%s", url[:80], attempt + 1, max_retries)
                await asyncio.sleep(sleep_for)
                continue
        except aiohttp.ClientError as e:
            last_exc = e
            if attempt < max_retries - 1:
                sleep_for = backoff_seconds * (2 ** attempt)
                await asyncio.sleep(sleep_for)
                continue
            break

    if last_exc and allow_domain_fallbacks:
        try:
            status_403 = last_status == 403
            netloc = (urlparse(url).netloc or "").strip().lower()
            if status_403 and netloc in CONDITIONAL_403_RETRY_DOMAINS:
                for curl_attempt in range(CURL_CFFI_MAX_ATTEMPTS):
                    r2 = await asyncio.to_thread(_curl_cffi_get, url, timeout, None, stream)
                    if r2 is not None and getattr(r2, "status_code", None) == 200:
                        logger.info(
                            "get_page_response: 403 обойдён через curl_cffi для %s (попытка %s)",
                            url[:80], curl_attempt + 1,
                        )
                        return r2
                    if curl_attempt < CURL_CFFI_MAX_ATTEMPTS - 1:
                        await asyncio.sleep(CURL_CFFI_BACKOFF_SECONDS * (1 + curl_attempt * 0.5))
        except Exception as e:
            logger.warning("get_page_response: curl_cffi fallback error %s: %s", url[:80], e)
        logger.debug("get_page_response: %s %s", url[:80], last_exc)
    return None


import requests as _requests_mod
from requests.adapters import HTTPAdapter as _HTTPAdapter
import threading as _threading

_sync_session_lock = _threading.Lock()
_sync_session = None


def _get_sync_session():
    global _sync_session
    if _sync_session is not None:
        return _sync_session
    with _sync_session_lock:
        if _sync_session is None:
            s = _requests_mod.Session()
            adapter = _HTTPAdapter(pool_connections=10, pool_maxsize=20, max_retries=0)
            s.mount("http://", adapter)
            s.mount("https://", adapter)
            _sync_session = s
    return _sync_session


def get_page_response_sync(
    url: str,
    timeout: int = 20,
    stream: bool = False,
    headers: Optional[dict] = None,
    max_retries: int = DEFAULT_MAX_RETRIES,
    backoff_seconds: float = DEFAULT_BACKOFF_SECONDS,
    allow_domain_fallbacks: bool = True,
    require_html: bool = False,
):
    """Legacy synchronous wrapper using a persistent requests.Session.
    Use the async get_page_response() directly when inside an async context.
    """
    if not url or not url.startswith("http"):
        return None
    h = _headers_for_url(url, headers or DEFAULT_HEADERS)
    auth_headers, auth_cookies = _axios_auth_for_url(url)
    if auth_headers:
        h.update(auth_headers)
    session = _get_sync_session()
    last_exc = None
    tried_googlebot = False
    for attempt in range(max(1, max_retries) + 1):
        try:
            r = session.get(
                url,
                timeout=timeout,
                headers=h,
                cookies=auth_cookies,
                stream=stream,
                allow_redirects=True,
            )
            if getattr(r, "url", None) and r.url != url:
                logger.debug("get_page_response_sync: redirect %s -> %s", url[:80], r.url[:80])
            if allow_domain_fallbacks and r.status_code == 403 and not tried_googlebot:
                try:
                    netloc = (urlparse(url).netloc or "").strip().lower()
                    if netloc in CONDITIONAL_403_RETRY_DOMAINS:
                        h = dict(h)
                        h["User-Agent"] = GOOGLEBOT_UA
                        tried_googlebot = True
                        time.sleep(backoff_seconds)
                        continue
                except Exception:
                    pass
            if r.status_code in RETRY_STATUSES and attempt < max_retries - 1:
                sleep_for = backoff_seconds * (2 ** attempt)
                logger.debug(
                    "get_page_response_sync: %s status=%s retry %s/%s in %.1fs",
                    url[:80], r.status_code, attempt + 1, max_retries, sleep_for,
                )
                time.sleep(sleep_for)
                continue
            r.raise_for_status()
            if require_html:
                ct = r.headers.get("Content-Type", "")
                if "html" not in ct.lower():
                    logger.debug(
                        "get_page_response_sync: non-HTML Content-Type '%s' for %s, skipping",
                        ct, url[:80],
                    )
                    return None
            return r
        except _requests_mod.exceptions.Timeout as e:
            last_exc = e
            if attempt < max_retries - 1:
                time.sleep(backoff_seconds * (2 ** attempt))
                continue
        except _requests_mod.exceptions.RequestException as e:
            last_exc = e
            if attempt < max_retries - 1 and getattr(e, "response", None) and getattr(e.response, "status_code", None) in RETRY_STATUSES:
                time.sleep(backoff_seconds * (2 ** attempt))
                continue
            break
    if last_exc and allow_domain_fallbacks:
        try:
            resp = getattr(last_exc, "response", None)
            status_403 = resp and getattr(resp, "status_code", None) == 403
            netloc = (urlparse(url).netloc or "").strip().lower()
            if status_403 and netloc in CONDITIONAL_403_RETRY_DOMAINS:
                for curl_attempt in range(CURL_CFFI_MAX_ATTEMPTS):
                    r2 = _curl_cffi_get(url, timeout, None, stream)
                    if r2 is not None and getattr(r2, "status_code", None) == 200:
                        logger.info("get_page_response_sync: 403 обойдён через curl_cffi для %s (попытка %s)", url[:80], curl_attempt + 1)
                        return r2
                    if curl_attempt < CURL_CFFI_MAX_ATTEMPTS - 1:
                        time.sleep(CURL_CFFI_BACKOFF_SECONDS * (1 + curl_attempt * 0.5))
        except Exception as e:
            logger.warning("get_page_response_sync: curl_cffi fallback error %s: %s", url[:80], e)
        logger.debug("get_page_response_sync: %s %s", url[:80], last_exc)
    return None
