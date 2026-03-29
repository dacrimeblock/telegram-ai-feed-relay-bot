# -*- coding: utf-8 -*-
"""Jobs package – re-exports all job_* functions."""

from jobs.ingest import (
    job_ingest_rssapp,
    job_ingest_github,
    job_ingest_hf,
    job_ingest_reddit,
    job_parser_refresh,
)
from jobs.poll import (
    job_moderation_poll,
    job_rss_poll,
)
from jobs.channel_history import job_channel_history_sync
from jobs.digest import (
    job_digest_weekly,
    job_digest_weekly_moderation,
    job_digest_weekly_dm_admins,
)
from jobs.quality import job_quality_report_daily
from jobs.pipeline_watchdog import job_pipeline_watchdog
from jobs.x_autopost import job_x_autopost_watchdog
from jobs.hf_papers import job_hf_papers_moderation

__all__ = [
    "job_ingest_rssapp",
    "job_ingest_github",
    "job_ingest_hf",
    "job_ingest_reddit",
    "job_parser_refresh",
    "job_moderation_poll",
    "job_rss_poll",
    "job_channel_history_sync",
    "job_digest_weekly",
    "job_digest_weekly_moderation",
    "job_digest_weekly_dm_admins",
    "job_quality_report_daily",
    "job_pipeline_watchdog",
    "job_x_autopost_watchdog",
    "job_hf_papers_moderation",
]
