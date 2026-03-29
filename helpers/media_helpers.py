# -*- coding: utf-8 -*-
"""Media-related helper functions extracted from bot_helpers (photo/video send & retry logic)."""

import logging
from io import BytesIO
from pathlib import Path
from typing import Optional
from urllib.parse import urlsplit, urlunsplit

import requests
from telegram import MessageEntity
from telegram.ext import ContextTypes

from config import (
    PUBLIC_USER_AGENT,
    REDDIT_VIDEO_MAX_DOWNLOAD_MB,
    REDDIT_VIDEO_MUX_ENABLED,
    REDDIT_VIDEO_MUX_TIMEOUT_SECONDS,
    SOURCE_PREVIEW_TIMEOUT_SECONDS,
    X_VIDEO_DOWNLOAD_ENABLED,
    X_VIDEO_DOWNLOAD_TIMEOUT_SECONDS,
    X_VIDEO_MAX_DOWNLOAD_MB,
)
from llm import fetch_all_images_from_page, fetch_og_image
from reddit_video import (
    cleanup_prepared_video,
    is_vreddit_video_url,
    prepare_reddit_video_file,
    prepare_reddit_video_ytdlp,
    reddit_video_stream_candidates,
)

_SOURCE_PAGE_USER_AGENT = PUBLIC_USER_AGENT
from utils import _run_blocking
from x_video import cleanup_x_video, is_x_post_url, is_x_video_thumbnail_url, prepare_x_video_file

logger = logging.getLogger("rss-mod-bot")

_SOURCE_PAGE_USER_AGENT = "Mozilla/5.0 (compatible; AI Feed RelayBot/1.0; +https://t.me/feedrelay)"

__all__ = [
    "_enrich_x_item_media",
    "_download_photo_for_telegram",
    "_first_text_link_url",
    "_github_opengraph_fallback_url",
    "_is_githubassets_image_url",
    "_looks_like_image_payload",
    "_media_fallback_candidates",
    "_send_photo_from_fallback_candidates",
    "_send_photo_with_retry",
    "_send_ru_text_with_optional_media",
    "_send_video_with_fallbacks",
    "_should_try_local_photo_upload",
    "_video_url_candidates",
]


def _enrich_x_item_media(item):
    """Best-effort X media enrichment for quoted/video posts missing RSS media.

    Rules:
    - only touches X status links;
    - keeps existing media if present;
    - probes page images only when photo fallback is missing;
    - upgrades X video thumbnails into `video_url=<status link>` so yt-dlp path can fetch audio.
    """
    if item is None:
        return item

    link = (getattr(item, "link", None) or "").strip()
    if not is_x_post_url(link):
        return item

    media_urls = []
    seen_media = set()

    def _add_media(raw_url: Optional[str]) -> None:
        url = (raw_url or "").strip()
        if not url or url in seen_media:
            return
        seen_media.add(url)
        media_urls.append(url)

    for raw_url in getattr(item, "media_urls", None) or []:
        _add_media(raw_url)
    _add_media(getattr(item, "media_url", None))

    video_url = (getattr(item, "video_url", None) or "").strip()
    if not media_urls:
        timeout = max(2, min(int(SOURCE_PREVIEW_TIMEOUT_SECONDS), 8))
        try:
            for candidate in fetch_all_images_from_page(
                link,
                max_items=6,
                timeout=timeout,
                max_bytes=220_000,
            ):
                _add_media(candidate)
                if len(media_urls) >= 4:
                    break
        except Exception as e:
            logger.warning("x media enrichment image probe failed for %s: %s", link[:160], e)
        if not media_urls:
            try:
                _add_media(fetch_og_image(link, timeout=timeout, max_bytes=160_000))
            except Exception as e:
                logger.warning("x media enrichment og:image probe failed for %s: %s", link[:160], e)

    if not video_url:
        for candidate in media_urls:
            if is_x_video_thumbnail_url(candidate):
                video_url = link
                break

    setattr(item, "media_urls", media_urls)
    setattr(item, "media_url", media_urls[0] if media_urls else None)
    setattr(item, "video_url", video_url or None)
    return item


async def _send_ru_text_with_optional_media(
    context: ContextTypes.DEFAULT_TYPE,
    chat_id,
    ready_text_ru: str,
    entities_ru: list,
    media_kind: Optional[str] = None,
    media_ref: Optional[str] = None,
) -> dict:
    """Отправить RU-пост: по возможности как media+caption, иначе media + отдельный текст."""
    cap_ok = len(ready_text_ru) <= 1024
    ref = {"chat_id": int(chat_id), "message_id": 0, "edit_kind": "text"}

    if media_kind == "video" and media_ref:
        if cap_ok:
            try:
                sent = await context.bot.send_video(
                    chat_id=chat_id,
                    video=media_ref,
                    caption=ready_text_ru,
                    caption_entities=entities_ru,
                )
                ref["message_id"] = int(getattr(sent, "message_id", 0) or 0)
                ref["edit_kind"] = "caption"
                return ref
            except Exception as e:
                logger.warning("RU: видео с подписью не отправилось, fallback на media+text: %s", e)
        await context.bot.send_video(chat_id=chat_id, video=media_ref)
        sent_text = await context.bot.send_message(
            chat_id=chat_id,
            text=ready_text_ru,
            entities=entities_ru,
            disable_web_page_preview=True,
        )
        ref["message_id"] = int(getattr(sent_text, "message_id", 0) or 0)
        ref["edit_kind"] = "text"
        return ref

    if media_kind == "photo" and media_ref:
        if cap_ok:
            try:
                sent = await context.bot.send_photo(
                    chat_id=chat_id,
                    photo=media_ref,
                    caption=ready_text_ru,
                    caption_entities=entities_ru,
                )
                ref["message_id"] = int(getattr(sent, "message_id", 0) or 0)
                ref["edit_kind"] = "caption"
                return ref
            except Exception as e:
                logger.warning("RU: фото с подписью не отправилось, fallback на media+text: %s", e)
        await context.bot.send_photo(chat_id=chat_id, photo=media_ref)
        sent_text = await context.bot.send_message(
            chat_id=chat_id,
            text=ready_text_ru,
            entities=entities_ru,
            disable_web_page_preview=True,
        )
        ref["message_id"] = int(getattr(sent_text, "message_id", 0) or 0)
        ref["edit_kind"] = "text"
        return ref

    sent_text = await context.bot.send_message(
        chat_id=chat_id,
        text=ready_text_ru,
        entities=entities_ru,
        disable_web_page_preview=True,
    )
    ref["message_id"] = int(getattr(sent_text, "message_id", 0) or 0)
    ref["edit_kind"] = "text"
    return ref


def _video_url_candidates(video_url: Optional[str]) -> list[str]:
    """Сгенерировать список кандидатов для отправки видео (в т.ч. Reddit CMAF/DASH fallback)."""
    if not (video_url or "").strip():
        return []
    base = video_url.strip()
    if is_vreddit_video_url(base):
        return reddit_video_stream_candidates(base)
    out = [base]
    try:
        p = urlsplit(base)
        host = (p.netloc or "").lower()
        path = (p.path or "").rstrip("/")
        if host.endswith("v.redd.it") and path:
            leaf = path.rsplit("/", 1)[-1].lower()
            if "." in leaf:
                base_path = path.rsplit("/", 1)[0]
            else:
                base_path = path
            for name in ("CMAF_1080.mp4", "CMAF_720.mp4", "CMAF_480.mp4", "CMAF_360.mp4", "CMAF_270.mp4", "CMAF_220.mp4"):
                cand = urlunsplit((p.scheme or "https", host, f"{base_path}/{name}", "", ""))
                if cand not in out:
                    out.append(cand)
            for name in ("DASH_1080.mp4", "DASH_720.mp4", "DASH_480.mp4", "DASH_360.mp4", "DASH_240.mp4"):
                cand = urlunsplit((p.scheme or "https", host, f"{base_path}/{name}", "source=fallback", ""))
                if cand not in out:
                    out.append(cand)
    except Exception:
        pass
    return out


async def _send_video_with_fallbacks(
    context: ContextTypes.DEFAULT_TYPE,
    chat_id: int,
    video_url: str,
    caption: Optional[str] = None,
    caption_entities: Optional[list] = None,
    log_prefix: str = "",
):
    errors = []
    prepared = None
    if REDDIT_VIDEO_MUX_ENABLED and is_vreddit_video_url(video_url):
        try:
            prepared = await _run_blocking(
                prepare_reddit_video_file,
                video_url,
                REDDIT_VIDEO_MUX_TIMEOUT_SECONDS,
                REDDIT_VIDEO_MAX_DOWNLOAD_MB,
            )
            if prepared and (prepared.get("path") or "").strip():
                local_path = prepared["path"]
                with open(local_path, "rb") as f:
                    if caption is not None:
                        sent = await context.bot.send_video(
                            chat_id=chat_id,
                            video=f,
                            caption=caption,
                            caption_entities=caption_entities,
                        )
                    else:
                        sent = await context.bot.send_video(chat_id=chat_id, video=f)
                logger.info(
                    "%sreddit mux ok: %s + %s",
                    log_prefix,
                    (prepared.get("video_stream_url") or "")[:120],
                    (prepared.get("audio_stream_url") or "")[:120],
                )
                return sent
        except Exception as e:
            logger.warning("%sreddit mux upload failed, fallback to URL candidates: %s", log_prefix, e)
        finally:
            if prepared:
                await _run_blocking(cleanup_prepared_video, prepared)

    reddit_ytdlp = None
    if REDDIT_VIDEO_MUX_ENABLED and is_vreddit_video_url(video_url):
        try:
            reddit_ytdlp = await _run_blocking(
                prepare_reddit_video_ytdlp,
                video_url,
                REDDIT_VIDEO_MUX_TIMEOUT_SECONDS,
                REDDIT_VIDEO_MAX_DOWNLOAD_MB,
            )
            if reddit_ytdlp and (reddit_ytdlp.get("path") or "").strip():
                local_path = reddit_ytdlp["path"]
                with open(local_path, "rb") as f:
                    if caption is not None:
                        sent = await context.bot.send_video(
                            chat_id=chat_id,
                            video=f,
                            caption=caption,
                            caption_entities=caption_entities,
                        )
                    else:
                        sent = await context.bot.send_video(chat_id=chat_id, video=f)
                logger.info(
                    "%sreddit yt-dlp ok: %s",
                    log_prefix,
                    (reddit_ytdlp.get("source_url") or "")[:120],
                )
                return sent
        except Exception as e:
            logger.warning("%sreddit yt-dlp upload failed, fallback to URL candidates: %s", log_prefix, e)
        finally:
            if reddit_ytdlp:
                await _run_blocking(cleanup_prepared_video, reddit_ytdlp)

    x_prepared = None
    if X_VIDEO_DOWNLOAD_ENABLED and is_x_post_url(video_url):
        try:
            x_prepared = await _run_blocking(
                prepare_x_video_file,
                video_url,
                X_VIDEO_DOWNLOAD_TIMEOUT_SECONDS,
                X_VIDEO_MAX_DOWNLOAD_MB,
            )
            if x_prepared and (x_prepared.get("path") or "").strip():
                local_path = x_prepared["path"]
                with open(local_path, "rb") as f:
                    if caption is not None:
                        sent = await context.bot.send_video(
                            chat_id=chat_id,
                            video=f,
                            caption=caption,
                            caption_entities=caption_entities,
                        )
                    else:
                        sent = await context.bot.send_video(chat_id=chat_id, video=f)
                logger.info(
                    "%sx video download+send ok: %s",
                    log_prefix,
                    (x_prepared.get("source_url") or "")[:120],
                )
                return sent
        except Exception as e:
            logger.warning("%sx video upload failed, fallback to thumbnail+link: %s", log_prefix, e)
        finally:
            if x_prepared:
                await _run_blocking(cleanup_x_video, x_prepared)

    candidates = _video_url_candidates(video_url)
    for idx, cand in enumerate(candidates, start=1):
        try:
            if caption is not None:
                return await context.bot.send_video(
                    chat_id=chat_id,
                    video=cand,
                    caption=caption,
                    caption_entities=caption_entities,
                )
            return await context.bot.send_video(chat_id=chat_id, video=cand)
        except Exception as e:
            errors.append((cand, str(e)))
            # Candidate-level failures are expected for Reddit variants; log only in debug.
            logger.debug(
                "%sвидео-кандидат %s/%s не подошел: %s (%s)",
                log_prefix,
                idx,
                len(candidates),
                cand[:140],
                e,
            )
    if errors:
        last_cand, last_err = errors[-1]
        logger.warning(
            "%sне удалось отправить видео: candidates=%s last=%s err=%s",
            log_prefix,
            len(candidates),
            last_cand[:140],
            last_err,
        )
        raise RuntimeError(last_err)
    raise RuntimeError("video_url пустой")


def _should_try_local_photo_upload(err: Exception) -> bool:
    msg = str(err or "").strip().lower()
    if not msg:
        return False
    return any(
        token in msg
        for token in (
            "wrong type of the web page content",
            "failed to get http url content",
            "wrong file identifier/http url specified",
        )
    )


def _looks_like_image_payload(payload: bytes) -> bool:
    if not payload:
        return False
    head = payload[:16]
    return (
        head.startswith(b"\x89PNG\r\n\x1a\n")
        or head.startswith(b"\xff\xd8\xff")
        or head.startswith(b"GIF87a")
        or head.startswith(b"GIF89a")
        or head.startswith(b"RIFF")
        or head.startswith(b"\x00\x00\x00\x18ftyp")
        or head.startswith(b"\x00\x00\x00\x1cftyp")
    )


def _is_githubassets_image_url(url: str) -> bool:
    host = (urlsplit((url or "").strip()).netloc or "").lower()
    return host.endswith("githubassets.com")


def _first_text_link_url(entities_list: list) -> str:
    for ent in entities_list or []:
        etype = str(getattr(ent, "type", "") or "").lower()
        if etype != str(MessageEntity.TEXT_LINK).lower():
            continue
        u = (getattr(ent, "url", None) or "").strip()
        if u:
            return u
    return ""


def _download_photo_for_telegram(url: str, max_bytes: int = 10_000_000):
    src = (url or "").strip()
    if not src.startswith(("http://", "https://")):
        return None
    try:
        resp = requests.get(
            src,
            timeout=SOURCE_PREVIEW_TIMEOUT_SECONDS,
            stream=True,
            headers={
                "User-Agent": _SOURCE_PAGE_USER_AGENT,
                "Accept": "image/*,*/*;q=0.8",
            },
        )
        resp.raise_for_status()
        ctype = (resp.headers.get("Content-Type") or "").lower()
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
        if ctype and "image" not in ctype and not _looks_like_image_payload(payload):
            return None
        ext = Path(urlsplit(src).path or "").suffix.lower()
        if ext not in {".jpg", ".jpeg", ".png", ".webp", ".gif"}:
            if "png" in ctype:
                ext = ".png"
            elif "webp" in ctype:
                ext = ".webp"
            elif "gif" in ctype:
                ext = ".gif"
            elif "jpeg" in ctype or "jpg" in ctype:
                ext = ".jpg"
            else:
                ext = ".jpg"
        stream = BytesIO(payload)
        stream.name = f"photo{ext}"
        return stream
    except Exception:
        return None


def _github_opengraph_fallback_url(source_link: str) -> str:
    src = (source_link or "").strip()
    if not src:
        return ""
    try:
        parsed = urlsplit(src)
    except Exception:
        return ""
    if (parsed.netloc or "").lower() != "github.com":
        return ""
    parts = [p for p in (parsed.path or "").split("/") if p]
    if len(parts) < 2:
        return ""
    owner, repo = parts[0], parts[1]
    return f"https://opengraph.githubassets.com/1/{owner}/{repo}"


async def _media_fallback_candidates(
    media_url: Optional[str],
    entities: list,
) -> list[str]:
    """Collect alternative image URLs: original media_url, refreshed OG, GitHub opengraph."""
    seen: set[str] = set()
    out: list[str] = []

    def _add(url: str) -> None:
        u = (url or "").strip()
        if not u.startswith(("http://", "https://")):
            return
        if u in seen:
            return
        seen.add(u)
        out.append(u)

    _add(media_url or "")
    source_link = _first_text_link_url(entities)
    if source_link:
        refreshed = (await _run_blocking(fetch_og_image, source_link, 8, 220_000) or "").strip()
        _add(refreshed)
        _add(_github_opengraph_fallback_url(source_link))
    return out


async def _send_photo_from_fallback_candidates(
    context: ContextTypes.DEFAULT_TYPE,
    chat_id: int,
    media_url: Optional[str],
    entities: list,
    *,
    caption: str = "",
    caption_entities: Optional[list] = None,
    log_prefix: str = "",
):
    """Try additional image candidates, but never downgrade image posts to document/file."""
    candidate_urls = await _media_fallback_candidates(media_url, entities)
    if not candidate_urls:
        return None
    base_media = (media_url or "").strip()
    for cand in candidate_urls:
        if cand == base_media:
            continue
        try:
            kwargs = {"chat_id": chat_id, "photo": cand}
            if caption:
                kwargs["caption"] = caption
            if caption_entities:
                kwargs["caption_entities"] = caption_entities
            return await context.bot.send_photo(**kwargs)
        except Exception as e:
            logger.debug("%sphoto fallback remote failed url=%s: %s", log_prefix, cand, e)
        local_photo = await _run_blocking(_download_photo_for_telegram, cand)
        if not local_photo:
            continue
        try:
            kwargs = {"chat_id": chat_id, "photo": local_photo}
            if caption:
                kwargs["caption"] = caption
            if caption_entities:
                kwargs["caption_entities"] = caption_entities
            return await context.bot.send_photo(**kwargs)
        except Exception as e:
            logger.debug("%sphoto fallback local failed url=%s: %s", log_prefix, cand, e)
        finally:
            try:
                local_photo.close()
            except Exception:
                pass
    return None


async def _send_photo_with_retry(
    context: ContextTypes.DEFAULT_TYPE,
    chat_id: int,
    media_url: Optional[str],
    entities: list,
    *,
    caption: str = "",
    caption_entities: Optional[list] = None,
):
    """Send photo by URL with automatic local-upload retry on Telegram fetch errors."""
    try:
        kwargs = {"chat_id": chat_id, "photo": media_url}
        if caption:
            kwargs["caption"] = caption
        if caption_entities:
            kwargs["caption_entities"] = caption_entities
        return await context.bot.send_photo(**kwargs)
    except Exception as e:
        if not _should_try_local_photo_upload(e):
            raise
        local_photo = await _run_blocking(_download_photo_for_telegram, media_url)
        if (not local_photo) and _is_githubassets_image_url(media_url or ""):
            source_link = _first_text_link_url(caption_entities or entities)
            if source_link:
                refreshed = (await _run_blocking(fetch_og_image, source_link, 8, 220_000) or "").strip()
                if refreshed and refreshed != (media_url or "").strip():
                    local_photo = await _run_blocking(_download_photo_for_telegram, refreshed)
        if not local_photo:
            raise
        try:
            kwargs = {"chat_id": chat_id, "photo": local_photo}
            if caption:
                kwargs["caption"] = caption
            if caption_entities:
                kwargs["caption_entities"] = caption_entities
            return await context.bot.send_photo(**kwargs)
        finally:
            try:
                local_photo.close()
            except Exception:
                pass
