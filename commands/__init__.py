# -*- coding: utf-8 -*-
"""Commands package — all cmd_* handlers extracted from bot.py."""

from commands.start import cmd_start

from commands.last import (
    cmd_last,
    cmd_lastagh,
    cmd_lastgh,
    cmd_lasthf,
    cmd_lasthug,
    cmd_lasthug10,
    cmd_lasthug20,
    cmd_lastpr,
    cmd_lastred,
    cmd_lastrs,
    cmd_lastwb,
    cmd_lastx,
    cmd_papers_watch,
)

from commands.sources import (
    cmd_awesome_github,
    cmd_awesome_github_add,
    cmd_awesome_github_remove,
    cmd_github,
    cmd_github_add,
    cmd_github_remove,
    cmd_hf,
    cmd_hf_add,
    cmd_hf_remove,
    cmd_parser_add,
    cmd_parser_merge_defaults,
    cmd_parser_remove,
    cmd_parser_reset,
    cmd_parsers,
    cmd_reddit,
    cmd_reddit_add,
    cmd_reddit_remove,
    cmd_sources,
    cmd_sources_list,
    cmd_x,
    cmd_x_add,
    cmd_x_remove,
)

from commands.moderation import (
    cmd_emoji_retag,
    cmd_events,
    cmd_fetch_report,
    cmd_mod_url,
    cmd_parser_dropped_send,
    cmd_pending_cleanup,
    cmd_quality_status,
    cmd_ru_article,
    cmd_share_stats,
    cmd_x_ab_report,
)

from commands.digest import (
    cmd_digest_backfill,
    cmd_digest_preview,
    cmd_digest_publish,
    cmd_digest_status,
)

from commands.backfill import (
    cmd_backfill,
    cmd_backfill_stop,
)

__all__ = [
    "cmd_start",
    # last / feeds
    "cmd_last",
    "cmd_lastagh",
    "cmd_lastgh",
    "cmd_lasthf",
    "cmd_lasthug",
    "cmd_lasthug10",
    "cmd_lasthug20",
    "cmd_lastpr",
    "cmd_lastred",
    "cmd_lastrs",
    "cmd_lastwb",
    "cmd_lastx",
    "cmd_papers_watch",
    # sources
    "cmd_awesome_github",
    "cmd_awesome_github_add",
    "cmd_awesome_github_remove",
    "cmd_github",
    "cmd_github_add",
    "cmd_github_remove",
    "cmd_hf",
    "cmd_hf_add",
    "cmd_hf_remove",
    "cmd_parser_add",
    "cmd_parser_merge_defaults",
    "cmd_parser_remove",
    "cmd_parser_reset",
    "cmd_parsers",
    "cmd_reddit",
    "cmd_reddit_add",
    "cmd_reddit_remove",
    "cmd_sources",
    "cmd_sources_list",
    "cmd_x",
    "cmd_x_add",
    "cmd_x_remove",
    # moderation
    "cmd_emoji_retag",
    "cmd_events",
    "cmd_fetch_report",
    "cmd_mod_url",
    "cmd_parser_dropped_send",
    "cmd_pending_cleanup",
    "cmd_quality_status",
    "cmd_ru_article",
    "cmd_share_stats",
    "cmd_x_ab_report",
    # digest
    "cmd_digest_backfill",
    "cmd_digest_preview",
    "cmd_digest_publish",
    "cmd_digest_status",
    # backfill
    "cmd_backfill",
    "cmd_backfill_stop",
]
