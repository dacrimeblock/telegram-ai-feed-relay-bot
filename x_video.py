# -*- coding: utf-8 -*-
"""Download X/Twitter video posts via yt-dlp (analogue of reddit_video.py)."""

import logging
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Optional
from urllib.parse import urlsplit

logger = logging.getLogger("rss-mod-bot")


def is_x_post_url(url: str) -> bool:
    """Check if URL is an X/Twitter post (x.com/user/status/...)."""
    try:
        p = urlsplit((url or "").strip())
        host = (p.netloc or "").lower()
        if host.startswith("www."):
            host = host[4:]
        if host not in ("x.com", "twitter.com", "mobile.twitter.com"):
            return False
        parts = [x for x in (p.path or "").split("/") if x]
        return len(parts) >= 3 and parts[1].lower() == "status"
    except Exception:
        return False


def is_x_video_thumbnail_url(url: str) -> bool:
    """Check if URL is an X/Twitter video thumbnail (amplify_video_thumb / ext_tw_video_thumb)."""
    try:
        p = urlsplit((url or "").strip())
    except Exception:
        return False
    host = (p.netloc or "").lower()
    if host.startswith("www."):
        host = host[4:]
    path = (p.path or "").lower()
    if host == "pbs.twimg.com":
        return path.startswith(("/amplify_video_thumb/", "/ext_tw_video_thumb/"))
    return False


def prepare_x_video_file(
    post_url: str,
    timeout_seconds: int = 60,
    max_download_mb: int = 100,
) -> Optional[dict]:
    """Download X video via yt-dlp. Returns dict with path/temp_dir or None on failure."""
    if not is_x_post_url(post_url):
        return None

    ytdlp = shutil.which("yt-dlp")
    if not ytdlp:
        logger.warning("x_video: yt-dlp not found; fallback to thumbnail+link")
        return None

    tmp_dir = Path(tempfile.mkdtemp(prefix="feedrelay_xvideo_"))
    out_template = str(tmp_dir / "video.%(ext)s")
    out_path = tmp_dir / "video.mp4"

    try:
        cmd = [
            ytdlp,
            "-f", "best[ext=mp4]/best",
            "--merge-output-format", "mp4",
            "--no-playlist",
            "--no-check-certificates",
            "-o", out_template,
            "--max-filesize", f"{max_download_mb}M",
            str(post_url).strip(),
        ]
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
                "x_video: file too large (%s bytes > %s), skipping",
                out_path.stat().st_size, max_bytes,
            )
            return None

        return {
            "path": str(out_path),
            "temp_dir": str(tmp_dir),
            "source_url": str(post_url).strip(),
            "muxed": True,
        }
    except subprocess.TimeoutExpired:
        logger.warning("x_video: yt-dlp timed out for %s", (post_url or "")[:160])
        return None
    except subprocess.CalledProcessError as e:
        stderr = (e.stderr or b"").decode("utf-8", errors="replace")[:500]
        logger.warning("x_video: yt-dlp failed for %s: %s", (post_url or "")[:160], stderr)
        return None
    except Exception as e:
        logger.warning("x_video: failed for %s: %s", (post_url or "")[:160], e)
        return None


def cleanup_x_video(prepared: Optional[dict]) -> None:
    """Remove temp files created by prepare_x_video_file."""
    if not isinstance(prepared, dict):
        return
    temp_dir = (prepared.get("temp_dir") or "").strip()
    if not temp_dir:
        return
    try:
        shutil.rmtree(temp_dir, ignore_errors=True)
    except Exception:
        pass
