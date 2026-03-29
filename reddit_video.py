# -*- coding: utf-8 -*-
import logging
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Optional
from urllib.parse import urlsplit, urlunsplit

import requests

from config import PUBLIC_USER_AGENT

logger = logging.getLogger("rss-mod-bot")

_HEADERS = {
    "User-Agent": PUBLIC_USER_AGENT,
    "Referer": "https://old.reddit.com/",
    "Accept": "*/*",
}


def _reddit_proxies() -> Optional[dict]:
    proxy = (os.environ.get("REDDIT_PROXY") or "").strip()
    if not proxy:
        return None
    return {"http": proxy, "https": proxy}


def is_vreddit_video_url(url: str) -> bool:
    try:
        host = (urlsplit((url or "").strip()).netloc or "").lower()
    except Exception:
        return False
    return host.endswith("v.redd.it")


def _extract_vreddit_base(url: str) -> Optional[str]:
    try:
        p = urlsplit((url or "").strip())
        host = (p.netloc or "").lower()
        if not host.endswith("v.redd.it"):
            return None
        parts = [x for x in (p.path or "").split("/") if x]
        if not parts:
            return None
        return urlunsplit((p.scheme or "https", host, f"/{parts[0]}", "", ""))
    except Exception:
        return None


def _unique(seq: list[str]) -> list[str]:
    out = []
    seen = set()
    for val in seq:
        if not val or val in seen:
            continue
        seen.add(val)
        out.append(val)
    return out


_REDDIT_DIRECT_VIDEO_VARIANTS = (
    "CMAF_720.mp4",
    "CMAF_1080.mp4",
    "CMAF_480.mp4",
    "CMAF_360.mp4",
    "CMAF_270.mp4",
    "CMAF_220.mp4",
    "DASH_720.mp4?source=fallback",
    "DASH_1080.mp4?source=fallback",
    "DASH_480.mp4?source=fallback",
    "DASH_360.mp4?source=fallback",
    "DASH_240.mp4?source=fallback",
)


def reddit_video_stream_candidates(video_url: str) -> list[str]:
    base = _extract_vreddit_base(video_url)
    if not base:
        return []
    raw = (video_url or "").strip()
    candidates = [raw]
    candidates.extend(f"{base}/{variant}" for variant in _REDDIT_DIRECT_VIDEO_VARIANTS)
    return _unique(candidates)


def preferred_reddit_video_url(video_url: str) -> str:
    """Return the preferred direct mp4 candidate for a v.redd.it URL."""
    candidates = reddit_video_stream_candidates(video_url)
    raw = (video_url or "").strip()
    if not candidates:
        return raw
    try:
        leaf = (urlsplit(raw).path or "").rstrip("/").rsplit("/", 1)[-1].lower()
    except Exception:
        leaf = ""
    if raw and leaf.endswith(".mp4"):
        return raw
    for cand in candidates:
        if cand and cand != raw:
            return cand
    return raw


def reddit_audio_stream_candidates(video_url: str) -> list[str]:
    base = _extract_vreddit_base(video_url)
    if not base:
        return []
    candidates = [
        f"{base}/DASH_AUDIO_128.mp4",
        f"{base}/DASH_AUDIO_64.mp4",
        f"{base}/audio",
    ]
    return _unique(candidates)


def _download_to_file(url: str, target: Path, timeout_seconds: int, max_bytes: int) -> bool:
    try:
        with requests.get(
            url,
            headers=_HEADERS,
            stream=True,
            timeout=(6, max(6, timeout_seconds)),
            allow_redirects=True,
            proxies=_reddit_proxies(),
        ) as resp:
            if resp.status_code != 200:
                if resp.status_code == 403:
                    logger.info(
                        "reddit video stream 403 for %s (consider REDDIT_PROXY for audio mux)",
                        (url or "")[:160],
                    )
                return False
            content_type = (resp.headers.get("Content-Type") or "").lower()
            if "text/html" in content_type or "application/json" in content_type:
                return False

            written = 0
            with target.open("wb") as f:
                for chunk in resp.iter_content(chunk_size=262144):
                    if not chunk:
                        continue
                    written += len(chunk)
                    if max_bytes > 0 and written > max_bytes:
                        return False
                    f.write(chunk)
        return target.exists() and target.stat().st_size > 0
    except Exception as e:
        logger.debug("reddit video download failed: %s (%s)", (url or "")[:160], e)
        return False
    finally:
        if target.exists() and target.stat().st_size == 0:
            try:
                target.unlink(missing_ok=True)
            except Exception:
                pass


def _first_downloaded(urls: list[str], out_path: Path, timeout_seconds: int, max_bytes: int) -> Optional[str]:
    for u in urls:
        out_path.unlink(missing_ok=True)
        if _download_to_file(u, out_path, timeout_seconds, max_bytes):
            return u
    return None


def prepare_reddit_video_file(
    video_url: str,
    timeout_seconds: int = 45,
    max_download_mb: int = 120,
) -> Optional[dict]:
    if not is_vreddit_video_url(video_url):
        return None

    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        logger.warning("reddit video mux: ffmpeg not found; fallback to direct URLs")
        return None

    max_bytes = max(5, int(max_download_mb or 0)) * 1024 * 1024
    tmp_dir = Path(tempfile.mkdtemp(prefix="ai_feed_reddit_"))
    video_path = tmp_dir / "video.mp4"
    audio_path = tmp_dir / "audio.mp4"
    out_path = tmp_dir / "merged.mp4"

    try:
        picked_video = _first_downloaded(
            reddit_video_stream_candidates(video_url),
            video_path,
            timeout_seconds=timeout_seconds,
            max_bytes=max_bytes,
        )
        if not picked_video:
            return None

        picked_audio = _first_downloaded(
            reddit_audio_stream_candidates(video_url),
            audio_path,
            timeout_seconds=timeout_seconds,
            max_bytes=max_bytes,
        )
        if not picked_audio:
            return None

        cmd = [
            ffmpeg,
            "-y",
            "-loglevel",
            "error",
            "-i",
            str(video_path),
            "-i",
            str(audio_path),
            "-c",
            "copy",
            "-movflags",
            "+faststart",
            str(out_path),
        ]
        subprocess.run(cmd, check=True, timeout=max(8, int(timeout_seconds)))
        if not out_path.exists() or out_path.stat().st_size <= 0:
            return None
        return {
            "path": str(out_path),
            "temp_dir": str(tmp_dir),
            "video_stream_url": picked_video,
            "audio_stream_url": picked_audio,
            "muxed": True,
        }
    except Exception as e:
        logger.warning("reddit video mux failed for %s: %s", (video_url or "")[:160], e)
        return None


def prepare_reddit_video_ytdlp(
    video_url: str,
    timeout_seconds: int = 45,
    max_download_mb: int = 120,
) -> Optional[dict]:
    """Fallback: download v.redd.it video via yt-dlp (handles audio muxing automatically)."""
    if not is_vreddit_video_url(video_url):
        return None

    ytdlp = shutil.which("yt-dlp")
    if not ytdlp:
        logger.debug("reddit yt-dlp fallback: yt-dlp not found")
        return None

    tmp_dir = Path(tempfile.mkdtemp(prefix="ai_feed_reddit_ytdlp_"))
    out_template = str(tmp_dir / "video.%(ext)s")
    out_path = tmp_dir / "video.mp4"

    try:
        cmd = [
            ytdlp,
            "-f", "bestvideo+bestaudio/best",
            "--merge-output-format", "mp4",
            "--no-playlist",
            "--no-check-certificates",
            "-o", out_template,
            "--max-filesize", f"{max_download_mb}M",
        ]
        proxy = (os.environ.get("REDDIT_PROXY") or "").strip()
        if proxy:
            cmd.extend(["--proxy", proxy])
        cmd.append(str(video_url).strip())

        subprocess.run(
            cmd,
            check=True,
            timeout=max(15, int(timeout_seconds)),
            capture_output=True,
        )

        if not out_path.exists():
            for candidate in tmp_dir.iterdir():
                if candidate.suffix.lower() in (".mp4", ".mkv", ".webm"):
                    out_path = candidate
                    break

        if not out_path.exists() or out_path.stat().st_size <= 0:
            return None

        max_bytes = max(5, int(max_download_mb)) * 1024 * 1024
        if out_path.stat().st_size > max_bytes:
            logger.warning(
                "reddit yt-dlp: file too large (%s bytes > %s), skipping",
                out_path.stat().st_size, max_bytes,
            )
            return None

        return {
            "path": str(out_path),
            "temp_dir": str(tmp_dir),
            "source_url": str(video_url).strip(),
            "muxed": True,
        }
    except subprocess.TimeoutExpired:
        logger.warning("reddit yt-dlp: timed out for %s", (video_url or "")[:160])
        return None
    except subprocess.CalledProcessError as e:
        stderr = (e.stderr or b"").decode("utf-8", errors="replace")[:500]
        logger.warning("reddit yt-dlp: failed for %s: %s", (video_url or "")[:160], stderr)
        return None
    except Exception as e:
        logger.warning("reddit yt-dlp: failed for %s: %s", (video_url or "")[:160], e)
        return None


def cleanup_prepared_video(prepared: Optional[dict]) -> None:
    if not isinstance(prepared, dict):
        return
    temp_dir = (prepared.get("temp_dir") or "").strip()
    if not temp_dir:
        return
    try:
        shutil.rmtree(temp_dir, ignore_errors=True)
    except Exception:
        pass
