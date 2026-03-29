# -*- coding: utf-8 -*-
"""Telegraph-related helper functions extracted from bot_helpers."""

import hashlib
import html
import json
import logging
import re
import time
from io import BytesIO
from pathlib import Path
from typing import Optional
from urllib.parse import urlsplit

import requests
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, MessageEntity
from telegram.ext import ContextTypes

from config import (
    PUBLIC_CHANNEL_URL_EN,
    PUBLIC_USER_AGENT,
    CUSTOM_EMOJI_ID,
    RU_TELEGRAPH_AUTOPUBLISH_ENABLED,
    RU_TELEGRAPH_BLOG_ENABLED,
    RU_TELEGRAPH_BLOG_CHAT_ID,
    RU_TELEGRAPH_BLOG_USE_USER_CLIENT,
    RU_TELEGRAPH_REWRITE_ENABLED,
    SOURCE_PREVIEW_TIMEOUT_SECONDS,
    TELEGRAPH_ACCESS_TOKEN,
    TELEGRAPH_API_URL,
    TELEGRAPH_AUTHOR_NAME,
    TELEGRAPH_AUTHOR_URL,
    TELEGRAPH_CHANNEL_URL,
    TELEGRAPH_MAX_MEDIA_ITEMS,
    TELEGRAPH_TIMEOUT_SECONDS,
    TELEGRAM_USER_API_HASH,
    TELEGRAM_USER_API_ID,
    TELEGRAM_USER_SESSION_FILE,
)
from bot_state import (
    _STATUS_LINK_PATH_RE,
    _AIRELEASES_PUBLIC_URL,
    _FEEDRELAYBLOG_PUBLIC_URL,
    _PUBLIC_BLOG_HANDLE,
    _PUBLIC_CHANGELOG_HANDLE,
    _PUBLIC_EN_CHANNEL_HANDLE,
    _RU_BLOG_CHANNEL_HANDLE_LINE,
    _RU_BLOG_SOURCE_TOKEN,
    _RU_BLOG_TEXT_MAX_CHARS,
    _RU_BLOG_USER_CAPTION_MAX_CHARS,
    _RU_BLOG_USER_MEDIA_MAX_BYTES,
    _EN_CHANNEL_HANDLE_LINE,
    _RU_CHANNEL_HANDLE_LINE,
    _TELETHON_USER_CLIENT,
    _TELETHON_USER_CLIENT_LOCK,
)
from rss import RssItem
from llm import rewrite_ru_article_for_telegraph
from utils import (
    _esc,
    _run_blocking,
    _source_label_from_url,
    _utf16_len,
)

logger = logging.getLogger("rss-mod-bot")

_SOURCE_PAGE_USER_AGENT = PUBLIC_USER_AGENT


def _public_source_link(url: str) -> str:
    raw = (url or "").strip()
    if not raw:
        return raw
    try:
        p = urlsplit(raw)
    except Exception:
        return raw
    host = (p.netloc or "").strip().lower()
    if host.startswith("www."):
        host = host[4:]
    path = (p.path or "").strip()
    if not path:
        return raw
    m = _STATUS_LINK_PATH_RE.match(path)
    if not m:
        return raw
    user = (m.group(1) or "").strip()
    sid = (m.group(2) or "").strip()
    if not user or not sid:
        return raw
    if host == "nitter.net" or host.startswith("nitter.") or host.endswith(".nitter.net"):
        return f"https://x.com/{user}/status/{sid}"
    if host in {"twitter.com", "mobile.twitter.com"}:
        return f"https://x.com/{user}/status/{sid}"
    return raw


def _is_social_host_for_telegraph_media_enrichment(url: str) -> bool:
    raw = (url or "").strip()
    if not raw:
        return False
    try:
        host = (urlsplit(raw).netloc or "").strip().lower()
    except Exception:
        return False
    if host.startswith("www."):
        host = host[4:]
    if host in {"x.com", "twitter.com", "mobile.twitter.com", "nitter.net"}:
        return True
    if host.startswith("nitter.") or host.endswith(".nitter.net"):
        return True
    return False


# YouTube: watch?v=ID, youtu.be/ID. Vimeo: vimeo.com/ID
_YOUTUBE_EMBED_RE = re.compile(
    r"(?i)(?:youtube\.com/watch\?v=|youtu\.be/)([a-zA-Z0-9_-]{11})"
)
_VIMEO_EMBED_RE = re.compile(r"(?i)vimeo\.com/(?:video/)?(\d+)")
_DIRECT_VIDEO_EXT = (".mp4", ".webm", ".ogg", ".mov")


def _telegraph_video_node(video_url: str) -> Optional[dict]:
    """Собрать Node для встраивания видео: iframe для YouTube/Vimeo, video для прямых ссылок."""
    vurl = (video_url or "").strip()
    if not vurl:
        return None
    try:
        parsed = urlsplit(vurl)
        host = (parsed.netloc or "").lower()
        path = (parsed.path or "").strip()
    except Exception:
        return None
    # YouTube
    m = _YOUTUBE_EMBED_RE.search(vurl)
    if m:
        embed_src = f"https://www.youtube.com/embed/{m.group(1)}"
        return {
            "tag": "figure",
            "children": [
                {"tag": "iframe", "attrs": {"src": embed_src}},
                {"tag": "figcaption", "children": ["Видео"]},
            ],
        }
    # Vimeo
    m = _VIMEO_EMBED_RE.search(vurl)
    if m:
        embed_src = f"https://player.vimeo.com/video/{m.group(1)}"
        return {
            "tag": "figure",
            "children": [
                {"tag": "iframe", "attrs": {"src": embed_src}},
                {"tag": "figcaption", "children": ["Видео"]},
            ],
        }
    # Прямое видео по расширению или по умолчанию
    if any(vurl.lower().endswith(ext) for ext in _DIRECT_VIDEO_EXT):
        return {
            "tag": "figure",
            "children": [
                {"tag": "video", "attrs": {"src": vurl}},
                {"tag": "figcaption", "children": ["Видео"]},
            ],
        }
    # Неизвестный формат — пробуем как прямое видео (telegraph может принять)
    return {
        "tag": "figure",
        "children": [
            {"tag": "video", "attrs": {"src": vurl}},
            {"tag": "figcaption", "children": ["Видео"]},
        ],
    }


def _build_ru_telegraph_nodes(
    *,
    paragraphs: list[str],
    original_url: str,
    media_urls: list[str],
    video_url: str = "",
    channel_url: str = "",
) -> list[dict]:
    nodes: list[dict] = []
    src_url = (original_url or "").strip()
    src_label = _source_label_from_url(src_url)

    cleaned_paragraphs: list[str] = []
    for raw in paragraphs or []:
        text = re.sub(r"\s+", " ", (raw or "").strip()).strip(" \"'«»")
        if len(text) >= 25:
            cleaned_paragraphs.append(text)

    lead_img = ""
    for raw in media_urls or []:
        candidate = (raw or "").strip()
        if not candidate:
            continue
        candidate_lc = candidate.lower()
        if "/emoji/" in candidate_lc or candidate_lc.endswith(".svg") or ".svg?" in candidate_lc:
            continue
        lead_img = candidate
        break

    if lead_img:
        lead_caption_children: list = ["Источник фото: "]
        if src_url:
            lead_caption_children.append({"tag": "a", "attrs": {"href": src_url}, "children": [src_label]})
        else:
            lead_caption_children.append(lead_img)
        nodes.append(
            {
                "tag": "figure",
                "children": [
                    {"tag": "img", "attrs": {"src": lead_img}},
                    {"tag": "figcaption", "children": lead_caption_children},
                ],
            }
        )

    video_node = None
    if (video_url or "").strip():
        video_node = _telegraph_video_node(video_url.strip())

    video_inserted = False
    for idx, paragraph in enumerate(cleaned_paragraphs):
        nodes.append({"tag": "p", "children": [paragraph]})
        if idx == 0 and video_node:
            nodes.append(video_node)
            video_inserted = True

    if video_node and not video_inserted:
        nodes.append(video_node)
    elif (video_url or "").strip() and not video_node:
        vurl = video_url.strip()
        nodes.append(
            {
                "tag": "p",
                "children": [
                    "Видео: ",
                    {"tag": "a", "attrs": {"href": vurl}, "children": [vurl]},
                ],
            }
        )

    if src_url:
        nodes.append(
            {
                "tag": "p",
                "children": [
                    {"tag": "strong", "children": ["Оригинальная статья: "]},
                    {"tag": "a", "attrs": {"href": src_url}, "children": [src_url]},
                ],
            }
        )

    channel_href = (channel_url or "").strip() or PUBLIC_CHANNEL_URL_EN
    nodes.append(
        {
            "tag": "p",
            "children": [
                {"tag": "a", "attrs": {"href": _AIRELEASES_PUBLIC_URL}, "children": [_PUBLIC_CHANGELOG_HANDLE]},
                " • ",
                {"tag": "a", "attrs": {"href": channel_href}, "children": [_PUBLIC_EN_CHANNEL_HANDLE]},
                " • ",
                {"tag": "a", "attrs": {"href": _FEEDRELAYBLOG_PUBLIC_URL}, "children": [_PUBLIC_BLOG_HANDLE]},
            ],
        }
    )
    return nodes


def create_telegra_ph_page(
    title_ru: str,
    paragraphs: list[str],
    original_url: str,
    media_urls: list[str],
    video_url: str = "",
) -> str:
    token = (TELEGRAPH_ACCESS_TOKEN or "").strip()
    if not token:
        raise RuntimeError("TELEGRAPH_ACCESS_TOKEN is empty")

    page_title = re.sub(r"\s+", " ", (title_ru or "").strip())[:120] or "AI News (RU)"
    nodes = _build_ru_telegraph_nodes(
        paragraphs=paragraphs,
        original_url=original_url,
        media_urls=media_urls,
        video_url=video_url,
        channel_url=TELEGRAPH_CHANNEL_URL,
    )
    if not nodes:
        raise RuntimeError("Telegraph content is empty")

    payload = {
        "access_token": token,
        "title": page_title,
        "author_name": TELEGRAPH_AUTHOR_NAME,
        "author_url": TELEGRAPH_AUTHOR_URL,
        "content": json.dumps(nodes, ensure_ascii=False),
        "return_content": False,
    }
    api_base = (TELEGRAPH_API_URL or "https://api.telegra.ph").rstrip("/")
    resp = requests.post(f"{api_base}/createPage", data=payload, timeout=TELEGRAPH_TIMEOUT_SECONDS)
    resp.raise_for_status()
    body = resp.json()
    if not body.get("ok"):
        raise RuntimeError(str(body.get("error") or "unknown telegraph error"))
    result = body.get("result") or {}
    page_url = (result.get("url") or "").strip()
    if not page_url:
        path = (result.get("path") or "").strip().lstrip("/")
        if path:
            page_url = f"https://telegra.ph/{path}"
    if not page_url:
        raise RuntimeError("telegraph createPage returned empty url")
    return page_url


async def _maybe_build_ru_telegraph_link(
    *,
    item: Optional[RssItem],
    title: str,
    link: str,
    description: str,
    article_text: str,
    one_liner_ru: str,
    out_payload: Optional[dict] = None,
) -> str:
    if not RU_TELEGRAPH_REWRITE_ENABLED:
        return ""
    if not (link or "").strip():
        return ""
    if not (TELEGRAPH_ACCESS_TOKEN or "").strip():
        logger.warning("RU Telegraph enabled but TELEGRAPH_ACCESS_TOKEN is empty; fallback to original link")
        return ""
    from bot_helpers import _collect_item_media_urls
    from llm import fetch_all_images_from_page
    media_urls = _collect_item_media_urls(item)
    # Подтягиваем медиа со страницы до лимита (og:image, img и т.п.),
    # но избегаем социальных host-страниц, где часто приходят UI-иконки вместо контентного изображения.
    if (
        link
        and len(media_urls) < TELEGRAPH_MAX_MEDIA_ITEMS
        and not _is_social_host_for_telegraph_media_enrichment(link)
    ):
        page_media = fetch_all_images_from_page(
            link,
            max_items=TELEGRAPH_MAX_MEDIA_ITEMS,
            timeout=8,
        )
        seen = set(media_urls)
        for u in page_media:
            media = (u or "").strip()
            if not media or media in seen:
                continue
            media_lc = media.lower()
            if "/emoji/" in media_lc or media_lc.endswith(".svg") or ".svg?" in media_lc:
                continue
            seen.add(media)
            media_urls.append(media)
    video_url = (getattr(item, "video_url", None) or "").strip() if item else ""
    try:
        title_ru, paragraphs = await _run_blocking(
            rewrite_ru_article_for_telegraph,
            title,
            link,
            description,
            article_text,
            one_liner_ru,
            8,
        )
        page_url = await _run_blocking(
            create_telegra_ph_page,
            title_ru,
            paragraphs,
            link,
            media_urls,
            video_url,
        )
        if isinstance(out_payload, dict):
            out_payload.clear()
            out_payload.update(
                {
                    "title_ru": title_ru,
                    "paragraphs": list(paragraphs or []),
                    "original_url": (link or "").strip(),
                    "telegraph_url": page_url,
                    "media_urls": list(media_urls or []),
                    "video_url": (video_url or "").strip(),
                }
            )
        logger.info("RU Telegraph page created: %s", page_url)
        return page_url
    except Exception as e:
        logger.warning("RU Telegraph creation failed for %s: %s", (link or "")[:140], e)
        return ""


def _set_ru_telegraph_runtime_payload(item: Optional[RssItem], payload: Optional[dict]) -> None:
    if item is None:
        return
    try:
        if isinstance(payload, dict) and payload:
            setattr(item, "_ru_telegraph_runtime_payload", dict(payload))
        elif hasattr(item, "_ru_telegraph_runtime_payload"):
            delattr(item, "_ru_telegraph_runtime_payload")
    except Exception:
        return


def _get_ru_telegraph_runtime_payload(item: Optional[RssItem]) -> dict:
    if item is None:
        return {}
    try:
        payload = getattr(item, "_ru_telegraph_runtime_payload", None)
    except Exception:
        payload = None
    if not isinstance(payload, dict):
        return {}
    return dict(payload)


def _build_ru_blog_channel_post_text(
    *,
    title_ru: str,
    paragraphs: list[str],
    source_url: str,
    max_total_chars: int = _RU_BLOG_TEXT_MAX_CHARS,
) -> tuple[str, list]:
    title_clean = re.sub(r"\s+", " ", (title_ru or "").strip()).strip(" \"'«»")
    cleaned_paragraphs: list[str] = []
    for raw in paragraphs or []:
        clean = re.sub(r"\s+", " ", (raw or "").strip()).strip(" \"'«»")
        if len(clean) >= 25:
            cleaned_paragraphs.append(clean)
    content_parts: list[str] = []
    if title_clean:
        content_parts.append(f"✨ {title_clean}")
    content_parts.extend(cleaned_paragraphs)
    body = "\n\n".join(content_parts).strip() or "RU longread"

    suffix = f"\n\n{_RU_BLOG_SOURCE_TOKEN}\n{_RU_BLOG_CHANNEL_HANDLE_LINE}"
    safe_total = max(400, int(max_total_chars or _RU_BLOG_TEXT_MAX_CHARS))
    max_body_len = max(200, safe_total - len(suffix))
    if len(body) > max_body_len:
        trimmed = body[:max_body_len].rstrip()
        if trimmed and not trimmed.endswith("…"):
            trimmed = trimmed[:-1].rstrip() + "…"
        body = trimmed or body[:max_body_len]

    text = f"{body}{suffix}"
    entities: list = []
    if title_clean:
        entities.append(
            MessageEntity(
                type=MessageEntity.BOLD,
                offset=_utf16_len("✨ "),
                length=_utf16_len(title_clean),
            )
        )
    src = (source_url or "").strip()
    if src:
        entities.append(
            MessageEntity(
                type=MessageEntity.TEXT_LINK,
                offset=_utf16_len(body + "\n\n"),
                length=_utf16_len(_RU_BLOG_SOURCE_TOKEN),
                url=src,
            )
        )
    return text, entities


def _build_ru_blog_channel_post_html(
    *,
    title_ru: str,
    paragraphs: list[str],
    source_url: str,
    max_total_chars: int = _RU_BLOG_USER_CAPTION_MAX_CHARS,
) -> str:
    text, _ = _build_ru_blog_channel_post_text(
        title_ru=title_ru,
        paragraphs=paragraphs,
        source_url=source_url,
        max_total_chars=max_total_chars,
    )
    lines = text.split("\n")
    out: list[str] = []
    src = (source_url or "").strip()
    for idx, line in enumerate(lines):
        if idx == 0 and line.startswith("✨ "):
            out.append(f"✨ <b>{html.escape(line[2:])}</b>")
            continue
        if src and line == _RU_BLOG_SOURCE_TOKEN:
            out.append(
                f'<a href="{html.escape(src, quote=True)}">{html.escape(_RU_BLOG_SOURCE_TOKEN)}</a>'
            )
            continue
        out.append(html.escape(line))
    return "\n".join(out)


async def _get_telethon_user_client(*, require_ru_blog_mode: bool = False):
    global _TELETHON_USER_CLIENT
    if require_ru_blog_mode and not RU_TELEGRAPH_BLOG_USE_USER_CLIENT:
        return None
    if TELEGRAM_USER_API_ID <= 0 or not (TELEGRAM_USER_API_HASH or "").strip():
        if require_ru_blog_mode:
            logger.warning("RU blog user mode enabled but TELEGRAM_USER_API_ID/HASH are not configured")
        else:
            logger.warning("digest telethon mode: TELEGRAM_USER_API_ID/HASH are not configured")
        return None

    try:
        if _TELETHON_USER_CLIENT is not None and _TELETHON_USER_CLIENT.is_connected():
            return _TELETHON_USER_CLIENT
    except Exception:
        _TELETHON_USER_CLIENT = None

    async with _TELETHON_USER_CLIENT_LOCK:
        try:
            if _TELETHON_USER_CLIENT is not None and _TELETHON_USER_CLIENT.is_connected():
                return _TELETHON_USER_CLIENT
        except Exception:
            _TELETHON_USER_CLIENT = None
        try:
            from telethon import TelegramClient
        except Exception as e:
            if require_ru_blog_mode:
                logger.warning("RU blog user mode: telethon import failed: %s", e)
            else:
                logger.warning("digest telethon mode: telethon import failed: %s", e)
            return None

        session_path = (TELEGRAM_USER_SESSION_FILE or "/data/telethon_user_session").strip()
        try:
            client = TelegramClient(session_path, TELEGRAM_USER_API_ID, TELEGRAM_USER_API_HASH)
        except Exception as e:
            if require_ru_blog_mode:
                logger.warning("RU blog user mode: failed to create Telethon session (%s): %s", session_path, e)
            else:
                logger.warning("digest telethon mode: failed to create session (%s): %s", session_path, e)
            return None
        try:
            await client.connect()
            if not await client.is_user_authorized():
                if require_ru_blog_mode:
                    logger.warning("RU blog user mode: Telethon session is not authorized (%s)", session_path)
                else:
                    logger.warning("digest telethon mode: session is not authorized (%s)", session_path)
                await client.disconnect()
                return None
        except Exception as e:
            if require_ru_blog_mode:
                logger.warning("RU blog user mode: failed to init Telethon client: %s", e)
            else:
                logger.warning("digest telethon mode: failed to init Telethon client: %s", e)
            try:
                await client.disconnect()
            except Exception:
                pass
            return None

        _TELETHON_USER_CLIENT = client
        logger.info("Telethon user client enabled (session=%s)", session_path)
        return _TELETHON_USER_CLIENT


async def _get_ru_blog_user_client():
    return await _get_telethon_user_client(require_ru_blog_mode=True)


def _download_media_buffer_for_user_sender(
    media_url: str,
    *,
    max_bytes: int = _RU_BLOG_USER_MEDIA_MAX_BYTES,
    default_ext: str = ".jpg",
):
    src = (media_url or "").strip()
    if not src.startswith(("http://", "https://")):
        return None
    try:
        resp = requests.get(
            src,
            timeout=TELEGRAPH_TIMEOUT_SECONDS,
            stream=True,
            headers={
                "User-Agent": _SOURCE_PAGE_USER_AGENT,
                "Accept": "*/*",
            },
        )
        resp.raise_for_status()
        content_type = (resp.headers.get("Content-Type") or "").lower()
        ext = Path(urlsplit(src).path or "").suffix.lower()
        if ext not in {".jpg", ".jpeg", ".png", ".webp", ".gif", ".mp4", ".mov", ".webm"}:
            if "png" in content_type:
                ext = ".png"
            elif "webp" in content_type:
                ext = ".webp"
            elif "gif" in content_type:
                ext = ".gif"
            elif "mp4" in content_type:
                ext = ".mp4"
            elif "video" in content_type:
                ext = ".mov"
            else:
                ext = default_ext
        chunks: list[bytes] = []
        total = 0
        for chunk in resp.iter_content(chunk_size=65_536):
            if not chunk:
                continue
            chunks.append(chunk)
            total += len(chunk)
            if total > max_bytes:
                return None
        payload = b"".join(chunks)
        if len(payload) < 128:
            return None
        stream = BytesIO(payload)
        stream.name = f"media{ext}"
        return stream
    except Exception:
        return None


async def _send_ru_blog_post_via_user_client(
    *,
    chat_id: int,
    post_html: str,
    media_url: str = "",
    video_url: str = "",
) -> dict:
    client = await _get_ru_blog_user_client()
    if client is None:
        return {}
    target = int(chat_id)
    media = (video_url or media_url or "").strip()
    stream = None
    try:
        if media:
            default_ext = ".mp4" if video_url else ".jpg"
            stream = await _run_blocking(
                _download_media_buffer_for_user_sender,
                media,
                max_bytes=_RU_BLOG_USER_MEDIA_MAX_BYTES,
                default_ext=default_ext,
            )
            file_arg = stream or media
            sent = await client.send_file(
                target,
                file=file_arg,
                caption=post_html,
                parse_mode="html",
                link_preview=False,
            )
            message_id = int(getattr(sent, "id", 0) or getattr(sent, "message_id", 0) or 0)
            return {"chat_id": target, "message_id": message_id, "edit_kind": "caption"}
        sent = await client.send_message(
            target,
            message=post_html,
            parse_mode="html",
            link_preview=False,
        )
        message_id = int(getattr(sent, "id", 0) or getattr(sent, "message_id", 0) or 0)
        return {"chat_id": target, "message_id": message_id, "edit_kind": "text"}
    except Exception as e:
        logger.warning("RU blog user-mode publish failed for chat %s: %s", target, e)
        return {}
    finally:
        if stream is not None:
            try:
                stream.close()
            except Exception:
                pass


async def _maybe_publish_ru_telegraph_blog_post(
    context: ContextTypes.DEFAULT_TYPE,
    item: Optional[RssItem],
    *,
    source: str,
) -> dict:
    if not RU_TELEGRAPH_BLOG_ENABLED:
        return {}
    blog_chat = (RU_TELEGRAPH_BLOG_CHAT_ID or "").strip()
    if not blog_chat:
        return {}
    src_name = (source or "").strip().lower()
    if src_name.startswith("backfill"):
        return {}

    payload = _get_ru_telegraph_runtime_payload(item)
    if not payload:
        return {}
    source_url = (payload.get("original_url") or "").strip()
    title_ru = (payload.get("title_ru") or "").strip()
    paragraphs = payload.get("paragraphs")
    if not source_url or not isinstance(paragraphs, list) or not paragraphs:
        return {}
    media_url = ""
    for raw_media in payload.get("media_urls") or []:
        cand = (raw_media or "").strip()
        if cand:
            media_url = cand
            break
    if not media_url:
        media_url = (getattr(item, "media_url", None) or "").strip() if item else ""
    video_url = (payload.get("video_url") or "").strip()
    if not video_url and item is not None:
        video_url = (getattr(item, "video_url", None) or "").strip()
    if RU_TELEGRAPH_BLOG_USE_USER_CLIENT:
        post_html = _build_ru_blog_channel_post_html(
            title_ru=title_ru,
            paragraphs=paragraphs,
            source_url=source_url,
            max_total_chars=_RU_BLOG_USER_CAPTION_MAX_CHARS,
        )
        user_ref = await _send_ru_blog_post_via_user_client(
            chat_id=int(blog_chat),
            post_html=post_html,
            media_url=media_url,
            video_url=video_url,
        )
        if user_ref:
            logger.info(
                "RU blog post published (user mode): chat=%s msg=%s source=%s",
                user_ref.get("chat_id"),
                user_ref.get("message_id"),
                src_name or "auto",
            )
            return user_ref
    post_text, entities = _build_ru_blog_channel_post_text(
        title_ru=title_ru,
        paragraphs=paragraphs,
        source_url=source_url,
        max_total_chars=_RU_BLOG_TEXT_MAX_CHARS,
    )
    try:
        from bot_helpers import _send_ready_post_to_channel
        ref = await _send_ready_post_to_channel(
            context=context,
            chat_id=int(blog_chat),
            ready_text=post_text,
            entities=entities,
            media_url=(media_url or None),
            video_url=(video_url or None),
            log_prefix="RU blog: ",
        )
        logger.info(
            "RU blog post published: chat=%s msg=%s source=%s",
            ref.get("chat_id"),
            ref.get("message_id"),
            src_name or "auto",
        )
        return ref
    except Exception as e:
        logger.warning("RU blog publish failed for %s: %s", source_url[:140], e)
        return {}


def _ru_telegraph_callback_key(seed: str) -> str:
    raw = (seed or "").strip() or f"seed:{time.time()}"
    return "tgh_" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


def _ru_telegraph_pending_payload(
    *,
    item: RssItem,
    one_liner_ru: str,
    source: str,
    ru_post_ref: Optional[dict] = None,
    ru_ready_text: str = "",
    ru_emoji_id: str = "",
) -> tuple[str, dict]:
    from rss import _normalize_link_for_dedupe
    from bot_helpers import _payload_from_item
    dedupe_base = (item.dedupe_key or _normalize_link_for_dedupe(item.link) or "").strip()
    dedupe_key = f"ru_telegraph:{dedupe_base}:{int(time.time() * 1000)}"
    callback_key = _ru_telegraph_callback_key(f"{dedupe_key}:{source}")
    payload = _payload_from_item(item, auto_publish=False, extra={"dedupe_key": dedupe_key})
    payload.update(
        {
            "kind": "ru_telegraph",
            "one_liner_ru": (one_liner_ru or "").strip(),
            "telegraph_source": (source or "").strip(),
        }
    )
    ref = ru_post_ref or {}
    if ref:
        payload.update(
            {
                "ru_post_chat_id": int(ref.get("chat_id") or 0),
                "ru_post_message_id": int(ref.get("message_id") or 0),
                "ru_post_edit_kind": (ref.get("edit_kind") or "text"),
            }
        )
    if (ru_ready_text or "").strip():
        payload["ru_post_text"] = (ru_ready_text or "").strip()
    if (ru_emoji_id or "").strip():
        payload["ru_post_emoji_id"] = (ru_emoji_id or "").strip()
    return callback_key, payload


def _ru_telegraph_control_markup(callback_key: str, telegraph_url: str = "") -> InlineKeyboardMarkup:
    key = (callback_key or "").strip()
    url = (telegraph_url or "").strip()
    rows = []
    if url:
        rows.append([InlineKeyboardButton("Открыть перевод", url=url)])
        rows.append([InlineKeyboardButton("Перерайтить", callback_data=f"TGHRU::{key}")])
        rows.append([InlineKeyboardButton("Добавить в пост", callback_data=f"TGHRU_APPLY::{key}")])
    else:
        rows.append([InlineKeyboardButton("Перевести статью", callback_data=f"TGHRU::{key}")])
    return InlineKeyboardMarkup(rows)


def _build_ru_more_details_text_and_entities(
    ready_text_ru: str,
    telegraph_url: str,
    emoji_id: str = "",
) -> tuple[str, list]:
    text = (ready_text_ru or "").strip()
    if not text:
        raise RuntimeError("RU post text is empty")
    url = (telegraph_url or "").strip()
    if not url:
        raise RuntimeError("Telegraph URL is empty")
    lines = text.splitlines()
    if not lines:
        raise RuntimeError("RU post lines are empty")
    first_line = lines[0]
    if re.search(r"\s*[—-]\s*подробнее\b", first_line, flags=re.I):
        first_line = re.sub(r"(\s*[—-]\s*)подробнее\b", r"\1подробнее", first_line, count=1, flags=re.I)
    elif re.search(r"\s*[—-]\s*ссылка\b", first_line, flags=re.I):
        first_line = re.sub(r"\s*[—-]\s*ссылка\b", " — подробнее", first_line, count=1, flags=re.I)
    else:
        first_line = f"{first_line} — подробнее"
    lines[0] = first_line
    updated_text = "\n".join(lines).strip()
    link_token = "подробнее"
    link_pos = updated_text.find(link_token)
    if link_pos < 0:
        raise RuntimeError("Could not place 'подробнее' token")

    emoji_custom_id = (emoji_id or "").strip() or CUSTOM_EMOJI_ID
    emoji_char = "🦞"
    entities = [
        MessageEntity(
            type="custom_emoji",
            offset=0,
            length=_utf16_len(emoji_char),
            custom_emoji_id=emoji_custom_id,
        ),
        MessageEntity(
            type=MessageEntity.TEXT_LINK,
            offset=_utf16_len(updated_text[:link_pos]),
            length=_utf16_len(link_token),
            url=url,
        ),
    ]
    return updated_text, entities


async def _apply_ru_telegraph_to_post(context: ContextTypes.DEFAULT_TYPE, payload: dict) -> tuple[bool, str, str]:
    url = (payload.get("telegraph_url") or "").strip()
    if not url:
        return False, "Telegraph URL is empty", ""
    chat_id = int(payload.get("ru_post_chat_id") or 0)
    message_id = int(payload.get("ru_post_message_id") or 0)
    edit_kind = (payload.get("ru_post_edit_kind") or "text").strip().lower()
    ready_text_ru = (payload.get("ru_post_text") or "").strip()
    emoji_id = (payload.get("ru_post_emoji_id") or "").strip()
    if chat_id == 0 or message_id == 0:
        return False, "RU post reference is missing", ""
    try:
        updated_text, updated_entities = _build_ru_more_details_text_and_entities(
            ready_text_ru,
            url,
            emoji_id=emoji_id,
        )
    except Exception as e:
        return False, str(e), ""
    try:
        if edit_kind == "caption":
            await context.bot.edit_message_caption(
                chat_id=chat_id,
                message_id=message_id,
                caption=updated_text,
                caption_entities=updated_entities,
            )
        else:
            await context.bot.edit_message_text(
                chat_id=chat_id,
                message_id=message_id,
                text=updated_text,
                entities=updated_entities,
                disable_web_page_preview=True,
            )
        return True, "", updated_text
    except Exception as e:
        return False, str(e), ""


async def _send_ru_telegraph_button_to_chat(
    context: ContextTypes.DEFAULT_TYPE,
    item: RssItem,
    one_liner_ru: str,
    *,
    chat_id: Optional[int],
    source: str,
    ru_post_ref: Optional[dict] = None,
    ru_ready_text: str = "",
    ru_emoji_id: str = "",
) -> None:
    if not RU_TELEGRAPH_REWRITE_ENABLED:
        return
    if not (TELEGRAPH_ACCESS_TOKEN or "").strip():
        logger.warning("RU Telegraph enabled but TELEGRAPH_ACCESS_TOKEN is empty; button will not be attached")
        return
    if not chat_id:
        return
    callback_key, payload = _ru_telegraph_pending_payload(
        item=item,
        one_liner_ru=one_liner_ru or "",
        source=source,
        ru_post_ref=ru_post_ref,
        ru_ready_text=ru_ready_text,
        ru_emoji_id=ru_emoji_id,
    )
    from storage import restore_pending, remove_pending
    await _run_blocking(restore_pending, callback_key, payload)
    button = _ru_telegraph_control_markup(callback_key)
    try:
        await context.bot.send_message(
            chat_id=int(chat_id),
            text="RU longread: создать перевод статьи в Telegraph?",
            disable_web_page_preview=True,
            reply_markup=button,
        )
    except Exception as e:
        await _run_blocking(remove_pending, callback_key)
        logger.warning("RU Telegraph control button send failed: chat_id=%s err=%s", chat_id, e)


async def _attach_ru_telegraph_button_for_publish_result(
    context: ContextTypes.DEFAULT_TYPE,
    item: RssItem,
    result,
    *,
    chat_id: Optional[int],
    source: str,
) -> None:
    await _send_ru_telegraph_button_to_chat(
        context=context,
        item=item,
        one_liner_ru=getattr(result, "one_liner_ru", "") or "",
        chat_id=chat_id,
        source=source,
    )
