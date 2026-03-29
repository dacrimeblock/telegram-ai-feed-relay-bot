from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import bot


def _mk_item(*, link: str, feed_url: str, days_ago: int, now_ts: float):
    dt = datetime.fromtimestamp(now_ts, tz=timezone.utc) - timedelta(days=days_ago)
    return SimpleNamespace(
        title="x",
        link=link,
        feed_url=feed_url,
        pub_date=dt.isoformat(),
    )


def test_filter_moderation_items_by_age_uses_reddit_specific_window(monkeypatch):
    now_ts = datetime(2026, 2, 21, 12, 0, tzinfo=timezone.utc).timestamp()
    monkeypatch.setattr(bot, "MODERATION_MAX_AGE_DAYS", 3)
    monkeypatch.setattr(bot, "REDDIT_MODERATION_MAX_AGE_DAYS", 10)

    reddit_7d = _mk_item(
        link="https://www.reddit.com/r/OpenAI/comments/abc/test",
        feed_url="https://old.reddit.com/r/OpenAI/hot/.rss",
        days_ago=7,
        now_ts=now_ts,
    )
    reddit_11d = _mk_item(
        link="https://www.reddit.com/r/OpenAI/comments/def/test",
        feed_url="https://old.reddit.com/r/OpenAI/hot/.rss",
        days_ago=11,
        now_ts=now_ts,
    )
    x_2d = _mk_item(
        link="https://x.com/some-post",
        feed_url="https://rss.app/feeds/_iOl0ROItZhpBvBY5.xml",
        days_ago=2,
        now_ts=now_ts,
    )
    x_7d = _mk_item(
        link="https://x.com/some-old-post",
        feed_url="https://rss.app/feeds/_iOl0ROItZhpBvBY5.xml",
        days_ago=7,
        now_ts=now_ts,
    )

    out = bot._filter_moderation_items_by_age([reddit_7d, reddit_11d, x_2d, x_7d], now_ts=now_ts)
    assert reddit_7d in out
    assert reddit_11d not in out
    assert x_2d in out
    assert x_7d not in out


def test_filter_moderation_items_by_age_accepts_custom_windows():
    now_ts = datetime(2026, 2, 21, 12, 0, tzinfo=timezone.utc).timestamp()
    reddit_5d = _mk_item(
        link="https://www.reddit.com/r/OpenAI/comments/xyz/test",
        feed_url="https://old.reddit.com/r/OpenAI/hot/.rss",
        days_ago=5,
        now_ts=now_ts,
    )
    non_reddit_2d = _mk_item(
        link="https://x.com/custom-window",
        feed_url="https://rss.app/feeds/_iOl0ROItZhpBvBY5.xml",
        days_ago=2,
        now_ts=now_ts,
    )

    out = bot._filter_moderation_items_by_age(
        [reddit_5d, non_reddit_2d],
        now_ts=now_ts,
        moderation_age_days=1,
        reddit_age_days=7,
    )

    assert reddit_5d in out
    assert non_reddit_2d not in out
