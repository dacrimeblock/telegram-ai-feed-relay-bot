# AI Feed Relay Bot for Telegram

A production-oriented Telegram bot that collects updates from RSS feeds, sitemap/parser sources, GitHub releases, Hugging Face, Reddit, and X/Nitter, sends candidates to moderation, generates EN/RU one-liners, publishes to channels, and builds weekly digests.

This repository is a sanitized open-source copy prepared for reuse in other projects.

## What It Does

- Aggregates content from multiple source types:
  - RSS feeds
  - website parser / sitemap sources
  - GitHub releases
  - Hugging Face Hub org updates
  - Hugging Face Papers
  - Reddit
  - X/Nitter
- Sends candidate posts into a Telegram moderation chat
- Supports `Approve / Reject` flows
- Publishes EN/RU channel posts with strict pair mode when needed
- Runs quality filters before autopublishing
- Tracks published posts for dedupe and digest generation
- Builds weekly digest posts from channel history

## End-to-End Flow

1. Sources are fetched on schedules or via manual commands.
2. Items are normalized into internal candidates.
3. Quality checks run:
   - promo filtering
   - source-date checks
   - signal filtering
   - duplicate detection
4. Items either:
   - go straight to publish targets, or
   - go to the moderation chat
5. A moderator can approve or reject candidates in Telegram.
6. Approved posts are published to EN/RU channels.
7. Published channel posts are stored and later reused for digest generation, backfill, analytics, and optional X reposting.

## Typical Operator Workflow

1. Add your sources in `.env` and the `data/` files.
2. Start the bot in staging with a separate bot token and separate chats.
3. Pull a few batches manually with `/last`, `/lastgh`, `/lasthug`, `/lastx`, and related commands.
4. Review candidate quality in the moderation chat and adjust filters if needed.
5. Enable autopublish only after moderation quality looks stable.
6. Use digest and backfill commands after your channels have enough post history.

## Main Modes

### 1. Manual moderation

Use Telegram commands like `/last`, `/lastx`, `/lastgh`, `/lastpr`, `/lasthug` to pull candidates into the moderation chat and publish them manually.

### 2. Autopublish

Enable selected sources in `.env` and let the bot publish automatically after passing quality gates.

### 3. Digest mode

Store channel post history and generate weekly digest previews or publish them into channels.

## Quick Start

### Docker

```bash
cd /path/to/project
cp .env.example .env
docker compose up -d --build
```

### Local run

```bash
cd /path/to/project
pip install -r requirements.txt
python bot.py
```

## Minimal Required Setup

At minimum, configure these values in `.env`:

- `BOT_TOKEN`
- `MOD_CHAT_ID`
- `READY_CHAT_ID`
- `READY_CHAT_ID_RU` if you want Russian publishing
- `OPENAI_API_KEY` if you want EN/RU one-liner generation
- at least one source:
  - `RSS_URL`
  - `RSS_URL_X`
  - `WEBSITES_RSS_URL`
  - or JSON/TXT source files under `data/`

## Staging Setup

Use a fully separate bot token and separate Telegram chats for staging.

```bash
cp .env.staging.example .env.staging
make staging-up
make staging-logs
```

Important:

- set `PROTECTED_CHAT_IDS`
- do not reuse production chat IDs in staging
- keep `SAFETY_BLOCK_ON_PROTECTED_CHATS=1`

## Core Data Files

These files define project-specific sources and should be managed per deployment:

- `data/github_repos.json`
- `data/awesome_github_repos.json`
- `data/hf_hub_orgs.json`
- `data/x_sources.json`
- `data/reddit_sources.json`
- `data/parser_sources.txt`

Do not commit runtime DB files, Telegram session files, caches, reports, or temporary snapshots.

## Main Telegram Commands

### Pull latest candidates

- `/last`, `/last5`, `/last10`
- `/lastx`, `/lastx5`, `/lastx10`
- `/lastrs`, `/lastrs5`, `/lastrs10`
- `/lastgh`, `/lastgh5`, `/lastgh10`
- `/lastagh`, `/lastagh5`, `/lastagh10`
- `/lasthf`, `/lasthf5`, `/lasthf10`
- `/lastpr`, `/lastpr5`, `/lastpr20`
- `/lasthug`, `/lasthug10`, `/lasthug20`
- `/papers_watch`

### Manage source lists

- `/sources`, `/sources_list`
- `/x`, `/x_add`, `/x_remove`
- `/github`, `/github_add`, `/github_remove`
- `/awesome_github`, `/awesome_github_add`, `/awesome_github_remove`
- `/hf`, `/hf_add`, `/hf_remove`
- `/reddit`, `/reddit_add`, `/reddit_remove`
- `/parsers`, `/parser_add`, `/parser_remove`, `/parser_reset`, `/parser_merge_defaults`

### Backfill and digest

- `/backfill`, `/backfill_stop`
- `/digest_status`
- `/digest_preview`
- `/digest_publish`
- `/digest_backfill`

### Diagnostics and maintenance

- `/quality_status`
- `/events`
- `/fetch_report`
- `/parser_dropped_send`
- `/pending_cleanup`
- `/share_stats`
- `/x_ab_report`
- `/emoji_retag`
- `/ru_article`
- `/mod_url`

## Public Branding and Footer Settings

This sanitized copy does not hardcode project-specific channel names in public-facing defaults.

Set these in `.env` for your deployment:

- `PUBLIC_CHANGELOG_HANDLE`
- `PUBLIC_CHANGELOG_URL`
- `PUBLIC_CHANNEL_HANDLE_EN`
- `PUBLIC_CHANNEL_HANDLE_RU`
- `PUBLIC_BLOG_HANDLE`
- `PUBLIC_BLOG_URL`
- `PUBLIC_CHANNEL_URL_EN`
- `PUBLIC_CHANNEL_URL_RU`
- `PUBLIC_FOOTER_LINE_EN`
- `PUBLIC_FOOTER_LINE_RU`
- `PUBLIC_FOOTER_LINE_BLOG`
- `PUBLIC_USER_AGENT_NAME`
- `PUBLIC_USER_AGENT_URL`

## Safety and Reliability

The bot includes several protections:

- protected staging chat guard
- publish dedupe
- source-date validation for websites
- moderation fallback when translation fails
- autopublish signal filter
- optional semantic duplicate checks
- lock-based or DB-backed runtime storage

Still recommended before production:

- review `.env.example` and disable sources you do not use
- keep staging and production separated
- monitor moderation and autopublish behavior during first runs

## Open-Source Readiness Check

Run:

```bash
make open-source-audit
```

This checks for:

- local `.env` files
- runtime DB/session artifacts
- temporary folders
- assistant-specific workflow files
- absolute local paths
- brand-specific defaults that accidentally return

## License

MIT. See [LICENSE](LICENSE).

## Notes

- This repo is intended to be reusable, not tied to one specific public channel.
- Some tests still use historical fixture names from the private origin project. That does not affect runtime behavior.
