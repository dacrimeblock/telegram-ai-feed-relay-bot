#!/usr/bin/env python3
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Iterable
from urllib.parse import urlparse

from dotenv import load_dotenv
from telethon import TelegramClient
from telethon.tl import functions, types
from telethon.tl.types import MessageEntityTextUrl

URL_RE = re.compile(r"https?://\S+|t\.me/\S+")
AI_KEYWORDS = (
    "ai",
    "llm",
    "gpt",
    "claude",
    "openai",
    "anthropic",
    "gemini",
    "deepseek",
    "flux",
    "stable diffusion",
    "lora",
    "prompt",
    "промпт",
    "нейро",
    "нейросет",
    "модель",
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Inspect a Telegram addlist folder via Telethon and summarize recent channel activity."
    )
    parser.add_argument(
        "chatlist",
        help="Chatlist slug or full https://t.me/addlist/... URL",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=25,
        help="Recent non-empty messages to sample per channel (default: 25)",
    )
    parser.add_argument(
        "--sample-size",
        type=int,
        default=8,
        help="How many sample messages to keep per channel (default: 8)",
    )
    parser.add_argument(
        "--format",
        choices=("json", "text"),
        default="text",
        help="Output format (default: text)",
    )
    parser.add_argument(
        "--top-domains",
        type=int,
        default=8,
        help="How many top domains to keep per channel (default: 8)",
    )
    return parser.parse_args()


def chatlist_slug(raw: str) -> str:
    value = (raw or "").strip()
    if not value:
        raise ValueError("chatlist slug is empty")
    if value.startswith("https://") or value.startswith("http://"):
        parsed = urlparse(value)
        path = (parsed.path or "").strip("/")
        prefix = "addlist/"
        if path.startswith(prefix):
            value = path[len(prefix):]
    return value.strip("/")


def resolve_session_path(raw_path: str) -> str:
    session_path = (raw_path or "/data/telethon_user_session").strip()
    if Path(session_path).exists():
        return session_path
    if session_path.startswith("/data/"):
        local_path = Path("data") / session_path[len("/data/"):]
        if local_path.exists() or local_path.with_suffix(".session").exists():
            return str(local_path)
    return session_path


def load_client_config() -> tuple[int, str, str]:
    load_dotenv()
    api_id = int(os.environ.get("TELEGRAM_USER_API_ID") or "0")
    api_hash = (os.environ.get("TELEGRAM_USER_API_HASH") or "").strip()
    session_path = resolve_session_path(os.environ.get("TELEGRAM_USER_SESSION_FILE") or "")
    if api_id <= 0 or not api_hash:
        raise RuntimeError("TELEGRAM_USER_API_ID / TELEGRAM_USER_API_HASH are not configured")
    return api_id, api_hash, session_path


def message_urls(message) -> list[str]:
    urls: set[str] = set(URL_RE.findall(message.raw_text or ""))
    for ent in message.entities or []:
        if isinstance(ent, MessageEntityTextUrl) and ent.url:
            urls.add(ent.url)
    media = getattr(message, "media", None)
    webpage = getattr(media, "webpage", None) if media else None
    if webpage and getattr(webpage, "url", None):
        urls.add(webpage.url)
    cleaned = []
    for url in urls:
        if url.startswith("t.me/"):
            url = f"https://{url}"
        cleaned.append(url.rstrip(").,]"))
    return sorted(set(cleaned))


def url_domain(url: str) -> str:
    try:
        host = (urlparse(url).netloc or "").lower()
    except Exception:
        return ""
    if host.startswith("www."):
        host = host[4:]
    return host


def text_kind(text: str) -> str:
    normalized = (text or "").strip().lower()
    if not normalized:
        return "empty"
    if any(keyword in normalized for keyword in AI_KEYWORDS):
        return "ai"
    return "other"


async def sample_channel(
    client: TelegramClient,
    channel: types.Channel,
    *,
    limit: int,
    sample_size: int,
    top_domains: int,
) -> dict:
    messages = []
    async for message in client.iter_messages(channel, limit=max(1, limit * 2)):
        if not getattr(message, "message", None) and not getattr(message, "media", None):
            continue
        text = (message.raw_text or "").strip()
        urls = message_urls(message)
        domains = [domain for domain in (url_domain(url) for url in urls) if domain]
        external_domains = [domain for domain in domains if domain not in {"t.me", "telegram.me"}]
        messages.append(
            {
                "id": message.id,
                "date": message.date.isoformat() if message.date else None,
                "text": text,
                "text_kind": text_kind(text),
                "has_media": bool(message.media),
                "views": getattr(message, "views", None),
                "forwards": getattr(message, "forwards", None),
                "urls": urls,
                "domains": domains,
                "external_domains": external_domains,
                "forwarded": bool(getattr(message, "fwd_from", None)),
            }
        )
        if len(messages) >= limit:
            break

    nonempty = [item for item in messages if item["text"] or item["urls"]]
    ext_link_messages = [item for item in nonempty if item["external_domains"]]
    tg_link_messages = [
        item for item in nonempty if any(domain in {"t.me", "telegram.me"} for domain in item["domains"])
    ]
    ai_messages = [item for item in nonempty if item["text_kind"] == "ai"]
    forwarded = [item for item in nonempty if item["forwarded"]]
    domain_counts: Counter[str] = Counter()
    for item in nonempty:
        domain_counts.update(item["external_domains"])

    return {
        "id": channel.id,
        "title": channel.title,
        "username": getattr(channel, "username", None),
        "kind": "broadcast" if getattr(channel, "broadcast", False) else "megagroup" if getattr(channel, "megagroup", False) else "other",
        "verified": bool(getattr(channel, "verified", False)),
        "messages_sampled": len(nonempty),
        "ext_link_ratio": round(len(ext_link_messages) / len(nonempty), 3) if nonempty else 0.0,
        "tg_link_ratio": round(len(tg_link_messages) / len(nonempty), 3) if nonempty else 0.0,
        "ai_ratio": round(len(ai_messages) / len(nonempty), 3) if nonempty else 0.0,
        "forward_ratio": round(len(forwarded) / len(nonempty), 3) if nonempty else 0.0,
        "top_domains": domain_counts.most_common(top_domains),
        "sample": [
            {
                "date": item["date"],
                "text": item["text"][:280],
                "urls": item["urls"][:3],
                "views": item["views"],
            }
            for item in nonempty[:sample_size]
        ],
    }


def text_report(rows: Iterable[dict]) -> str:
    lines = []
    for row in rows:
        if row.get("error"):
            lines.append(f"ERROR\t{row['title']}\t{row['error']}")
            continue
        top_domains = ", ".join(f"{domain}:{count}" for domain, count in row.get("top_domains", [])[:4])
        username = f"@{row['username']}" if row.get("username") else "-"
        lines.append(
            (
                f"{row['kind']}\t{row['title']}\t{username}\t"
                f"msgs={row['messages_sampled']}\t"
                f"ext={row['ext_link_ratio']}\t"
                f"tg={row['tg_link_ratio']}\t"
                f"ai={row['ai_ratio']}\t"
                f"fwd={row['forward_ratio']}\t"
                f"{top_domains}"
            )
        )
    return "\n".join(lines)


async def main() -> int:
    args = parse_args()
    slug = chatlist_slug(args.chatlist)
    api_id, api_hash, session_path = load_client_config()
    client = TelegramClient(session_path, api_id, api_hash)
    await client.connect()
    try:
        if not await client.is_user_authorized():
            raise RuntimeError(f"Telethon session is not authorized: {session_path}")
        invite = await client(functions.chatlists.CheckChatlistInviteRequest(slug=slug))
        rows = []
        for chat in invite.chats:
            if not isinstance(chat, types.Channel):
                continue
            try:
                rows.append(
                    await sample_channel(
                        client,
                        chat,
                        limit=max(1, args.limit),
                        sample_size=max(1, args.sample_size),
                        top_domains=max(1, args.top_domains),
                    )
                )
            except Exception as exc:
                rows.append(
                    {
                        "id": chat.id,
                        "title": chat.title,
                        "username": getattr(chat, "username", None),
                        "error": str(exc),
                    }
                )
        if args.format == "json":
            print(json.dumps(rows, ensure_ascii=False, indent=2))
        else:
            print(text_report(rows))
    finally:
        await client.disconnect()
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(asyncio.run(main()))
    except KeyboardInterrupt:
        raise SystemExit(130)
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(1)
