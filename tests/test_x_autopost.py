# -*- coding: utf-8 -*-
import asyncio
from types import SimpleNamespace

import bot


def _text_link_entity(text: str, token: str, url: str, start_at: int = 0):
    idx = text.find(token, start_at)
    assert idx >= 0
    offset = bot._utf16_len(text[:idx])
    length = bot._utf16_len(token)
    return SimpleNamespace(type="text_link", offset=offset, length=length, url=url), idx + len(token)


def test_build_x_post_text_formats_source_and_limit():
    raw = "🦞 OpenAI launched a very long enterprise update " * 20
    raw += "\n\n— link\n\n@feedrelay"
    source_url = "https://example.com/news"
    out = bot._build_x_post_text(raw, source_url, "https://t.me/feedrelay/123")
    assert len(out) > 280
    assert "\n\nhttps://example.com/news" in out
    assert "Source:" not in out
    assert "@feedrelay" not in out
    assert "— link" not in out
    assert "…" not in out


def test_build_x_post_text_adds_lobster_when_missing():
    out = bot._build_x_post_text(
        "OpenAI launched a new API release — link\n\n@feedrelay",
        "https://example.com/source",
        "https://t.me/feedrelay/1",
    )
    assert out.startswith("🦞 ")
    assert out.endswith("https://example.com/source")


def test_build_x_post_text_strips_new_compound_footer():
    out = bot._build_x_post_text(
        "OpenAI launched a new API release — link\n\n@aireleases • @feedrelay",
        "https://example.com/source",
        "https://t.me/feedrelay/1",
    )
    assert "@aireleases" not in out
    assert "@feedrelay" not in out


def test_build_x_post_text_strips_new_ru_compound_footer():
    out = bot._build_x_post_text(
        "OpenAI запустила новое API-обновление — ссылка\n\n@aireleases • @feedrelayru",
        "https://example.com/source",
        "https://t.me/feedrelayru/1",
    )
    assert "@aireleases" not in out
    assert "@feedrelayru" not in out


def test_build_x_post_text_preserves_existing_emoji_prefix():
    out = bot._build_x_post_text(
        "🔥 OpenAI launched a new API release — link\n\n@feedrelay",
        "https://example.com/source",
        "https://t.me/feedrelay/1",
    )
    assert out.startswith("🔥 ")
    assert not out.startswith("🦞 🔥 ")


def test_build_x_post_text_appends_single_hashtag_line():
    out = bot._build_x_post_text(
        "OpenAI launched a new API release",
        "https://example.com/source",
        "https://t.me/feedrelay/1",
        hashtag="#OpenAI",
    )
    assert out.endswith("\n\n#OpenAI")
    assert "\n\nhttps://example.com/source\n\n#OpenAI" in out


def test_build_x_post_text_appends_single_mention_before_hashtag():
    out = bot._build_x_post_text(
        "OpenAI launched a new API release",
        "https://example.com/source",
        "https://t.me/feedrelay/1",
        mention="@OpenAI",
        hashtag="#OpenAI",
    )
    assert out.endswith("\n\n@OpenAI\n\n#OpenAI")
    assert "\n\nhttps://example.com/source\n\n@OpenAI\n\n#OpenAI" in out


def test_select_x_hashtag_by_rules(monkeypatch):
    monkeypatch.setattr(
        bot,
        "X_HASHTAG_RULES",
        [
            (("openai", "chatgpt"), "#OpenAI"),
            (("anthropic", "claude"), "#Anthropic"),
        ],
    )
    assert bot._select_x_hashtag("OpenAI launched a feature", "", "") == "#OpenAI"
    assert bot._select_x_hashtag("Claude shipped update", "", "") == "#Anthropic"
    assert bot._select_x_hashtag("No keyword here", "", "") == ""


def test_resolve_x_mention_candidate_uses_verified_registry_alias(monkeypatch):
    monkeypatch.setattr(bot, "X_MENTION_ENABLED", True)
    monkeypatch.setattr(bot, "X_IDENTITY_BOOTSTRAP_ENABLED", False)
    bot.upsert_x_identity(
        entity_key="openai",
        kind="company",
        display_name="OpenAI",
        aliases=["OpenAI"],
        x_username="OpenAI",
        verified=True,
        confidence=1.0,
        source="test",
    )

    mention, identity_key = bot._resolve_x_mention_candidate(
        "OpenAI launched a feature",
        "https://example.com/source",
        "",
    )

    assert mention == "@OpenAI"
    assert identity_key == "openai"


def test_resolve_x_mention_candidate_prefers_source_post_author(monkeypatch):
    monkeypatch.setattr(bot, "X_MENTION_ENABLED", True)
    monkeypatch.setattr(bot, "X_IDENTITY_BOOTSTRAP_ENABLED", False)

    mention, identity_key = bot._resolve_x_mention_candidate(
        "Someone shared a release",
        "https://x.com/sama/status/2026000000000000001",
        "",
    )

    assert mention == "@sama"
    assert identity_key == "sama"


def test_extract_source_link_from_text_link_entity():
    text = "🦞 Something happened — link"
    entities = [SimpleNamespace(type="text_link", offset=24, length=4, url="https://example.com/source")]
    got = bot._extract_source_link_from_message(text, entities)
    assert got == "https://example.com/source"


def test_extract_source_link_from_telethon_texturl_entity():
    class MessageEntityTextUrl:
        def __init__(self, offset: int, length: int, url: str):
            self.offset = offset
            self.length = length
            self.url = url

    text = "🦞 Something happened — link"
    entities = [MessageEntityTextUrl(offset=24, length=4, url="https://example.com/source")]
    got = bot._extract_source_link_from_message(text, entities)
    assert got == "https://example.com/source"


def test_is_digest_text_for_x():
    assert bot._is_digest_text_for_x("📰 Weekly digest of news (15.02-22.02)")
    assert bot._is_digest_text_for_x("📰 Еженедельный дайджест новостей (15.02-22.02)")
    assert not bot._is_digest_text_for_x("🦞 OpenAI launched a new model")


def test_is_hf_papers_text_for_x():
    assert bot._is_hf_papers_text_for_x("🔬 Latest HF Papers")
    assert bot._is_hf_papers_text_for_x("Papers to Watch (17.02-24.02)")
    assert not bot._is_hf_papers_text_for_x("🦞 OpenAI launched a new model")


def test_build_hf_papers_thread_tweets_for_x_includes_source_lines():
    text = "\n".join(
        [
            "Papers to Watch (17.02-24.02)",
            "",
            "Agents",
            "▪️ AgentFlow introduces constrained planning for tool-using agents. — link",
            "↳ Practical effect: improves reliability for multi-step workflows.",
            "",
            "Reasoning",
            "▪️ ReasonBench extends symbolic reasoning checks at low compute cost. — link",
            "↳ Practical effect: easier benchmark triage for production teams.",
            "",
            "@aireleases • @feedrelay",
        ]
    )
    entities = []
    cursor = 0
    ent, cursor = _text_link_entity(text, "link", "https://hf.co/papers/agentflow", cursor)
    entities.append(ent)
    ent, cursor = _text_link_entity(text, "link", "https://hf.co/papers/reasonbench", cursor)
    entities.append(ent)

    tweets = bot._build_hf_papers_thread_tweets_for_x(
        text,
        entities,
        post_url="https://t.me/feedrelay/900",
        max_items=8,
    )

    assert len(tweets) == 3
    assert tweets[0].startswith("🔬 HF Papers to Watch (17.02-24.02):")
    assert "More details: https://t.me/feedrelay/900" in tweets[0]
    assert tweets[1].startswith("1/2 Agents:")
    assert "\nSource: https://hf.co/papers/agentflow" in tweets[1]
    assert tweets[2].startswith("2/2 Reasoning:")
    assert "\nSource: https://hf.co/papers/reasonbench" in tweets[2]
    assert all(len(t) <= 280 for t in tweets)


def test_maybe_autopost_to_x_success(monkeypatch):
    state = {
        "posted": "",
        "marked": 0,
        "released": 0,
        "recorded": 0,
    }

    class _FakePublisher:
        def create_post(self, text: str, **kwargs) -> str:
            state["posted"] = text
            return "tweet_1"

    async def _fake_run_blocking(func, /, *args, **kwargs):
        name = getattr(func, "__name__", "")
        if name == "is_seen":
            return False
        if name == "get_x_post_event_by_dedupe_key":
            return None
        if name == "claim_runtime_daily_slot":
            return True, 1
        if name == "mark_seen":
            state["marked"] += 1
            return None
        if name == "release_runtime_daily_slot":
            state["released"] += 1
            return 0
        if name == "record_x_post_event":
            state["recorded"] += 1
            return None
        return func(*args, **kwargs)

    monkeypatch.setattr(bot, "X_AUTOPUBLISH_ENABLED", True)
    monkeypatch.setattr(bot, "X_AUTOPUBLISH_DRY_RUN", False)
    monkeypatch.setattr(bot, "X_HASHTAG_AB_ENABLED", False)
    monkeypatch.setattr(bot, "X_MENTION_ENABLED", False)
    monkeypatch.setattr(bot, "X_AUTOPUBLISH_SOURCE_CHAT_ID", "-100111")
    monkeypatch.setattr(bot, "_get_x_publisher", lambda: _FakePublisher())
    monkeypatch.setattr(bot, "_run_blocking", _fake_run_blocking)

    asyncio.run(
        bot._maybe_autopost_to_x(
            chat_id=-100111,
            message_id=55,
            news_text="OpenAI launched a new enterprise feature — link\n\n@feedrelay",
            source_url="https://example.com/source",
            post_url="https://t.me/feedrelay/55",
        )
    )

    assert state["posted"]
    assert "\n\nhttps://example.com/source" in state["posted"]
    assert "Source:" not in state["posted"]
    assert state["marked"] == 0
    assert state["released"] == 0
    assert state["recorded"] == 1


def test_maybe_autopost_to_x_adds_verified_mention(monkeypatch):
    state = {
        "posted": "",
        "recorded_kwargs": {},
    }

    class _FakePublisher:
        def create_post(self, text: str, **kwargs) -> str:
            state["posted"] = text
            return "tweet_mention"

    async def _fake_run_blocking(func, /, *args, **kwargs):
        name = getattr(func, "__name__", "")
        if name == "is_seen":
            return False
        if name == "get_x_post_event_by_dedupe_key":
            return None
        if name == "claim_runtime_daily_slot":
            return True, 1
        if name == "mark_seen":
            return None
        if name == "record_x_post_event":
            state["recorded_kwargs"] = dict(kwargs)
            return None
        return func(*args, **kwargs)

    monkeypatch.setattr(bot, "X_AUTOPUBLISH_ENABLED", True)
    monkeypatch.setattr(bot, "X_AUTOPUBLISH_DRY_RUN", False)
    monkeypatch.setattr(bot, "X_HASHTAG_AB_ENABLED", False)
    monkeypatch.setattr(bot, "X_MENTION_ENABLED", True)
    monkeypatch.setattr(bot, "X_IDENTITY_BOOTSTRAP_ENABLED", False)
    monkeypatch.setattr(bot, "X_AUTOPUBLISH_SOURCE_CHAT_ID", "-100111")
    monkeypatch.setattr(bot, "_get_x_publisher", lambda: _FakePublisher())
    monkeypatch.setattr(bot, "_run_blocking", _fake_run_blocking)
    bot.upsert_x_identity(
        entity_key="openai",
        kind="company",
        display_name="OpenAI",
        aliases=["OpenAI"],
        x_username="OpenAI",
        verified=True,
        confidence=1.0,
        source="test",
    )

    asyncio.run(
        bot._maybe_autopost_to_x(
            chat_id=-100111,
            message_id=58,
            news_text="OpenAI launched a new enterprise feature",
            source_url="https://example.com/source",
            post_url="https://t.me/feedrelay/58",
        )
    )

    assert state["posted"].endswith("\n\n@OpenAI")
    assert state["recorded_kwargs"].get("mention") == "@OpenAI"
    assert state["recorded_kwargs"].get("identity_key") == "openai"


def test_maybe_autopost_to_x_accepts_additional_source_chat_ids(monkeypatch):
    state = {"posted": "", "recorded": 0}

    class _FakePublisher:
        def create_post(self, text: str, **kwargs) -> str:
            state["posted"] = text
            return "tweet_extra_source"

    async def _fake_run_blocking(func, /, *args, **kwargs):
        name = getattr(func, "__name__", "")
        if name == "is_seen":
            return False
        if name == "get_x_post_event_by_dedupe_key":
            return None
        if name == "claim_runtime_daily_slot":
            return True, 1
        if name == "mark_seen":
            return None
        if name == "release_runtime_daily_slot":
            return 0
        if name == "record_x_post_event":
            state["recorded"] += 1
            return None
        return func(*args, **kwargs)

    monkeypatch.setattr(bot, "X_AUTOPUBLISH_ENABLED", True)
    monkeypatch.setattr(bot, "X_AUTOPUBLISH_DRY_RUN", False)
    monkeypatch.setattr(bot, "X_HASHTAG_AB_ENABLED", False)
    monkeypatch.setattr(bot, "X_MENTION_ENABLED", False)
    monkeypatch.setattr(bot, "X_AUTOPUBLISH_SOURCE_CHAT_ID", "-100111")
    monkeypatch.setattr(bot, "X_AUTOPUBLISH_SOURCE_CHAT_IDS", {"-100111", "-100222"})
    monkeypatch.setattr(bot, "_get_x_publisher", lambda: _FakePublisher())
    monkeypatch.setattr(bot, "_run_blocking", _fake_run_blocking)

    asyncio.run(
        bot._maybe_autopost_to_x(
            chat_id=-100222,
            message_id=57,
            news_text="Anthropic shipped update — link\n\n@aireleases • @feedrelay",
            source_url="https://example.com/source",
            post_url="https://t.me/aireleases/57",
        )
    )

    assert state["posted"]
    assert state["recorded"] == 1


def test_maybe_autopost_to_x_skips_on_daily_limit(monkeypatch):
    state = {
        "posted": 0,
        "marked": 0,
    }

    class _FakePublisher:
        def create_post(self, text: str, **kwargs) -> str:
            state["posted"] += 1
            return "tweet_1"

    async def _fake_run_blocking(func, /, *args, **kwargs):
        name = getattr(func, "__name__", "")
        if name == "is_seen":
            return False
        if name == "get_x_post_event_by_dedupe_key":
            return None
        if name == "claim_runtime_daily_slot":
            return False, 5
        if name == "mark_seen":
            state["marked"] += 1
            return None
        return func(*args, **kwargs)

    monkeypatch.setattr(bot, "X_AUTOPUBLISH_ENABLED", True)
    monkeypatch.setattr(bot, "X_AUTOPUBLISH_DRY_RUN", False)
    monkeypatch.setattr(bot, "X_HASHTAG_AB_ENABLED", False)
    monkeypatch.setattr(bot, "X_MENTION_ENABLED", False)
    monkeypatch.setattr(bot, "X_AUTOPUBLISH_SOURCE_CHAT_ID", "-100111")
    monkeypatch.setattr(bot, "_get_x_publisher", lambda: _FakePublisher())
    monkeypatch.setattr(bot, "_run_blocking", _fake_run_blocking)

    asyncio.run(
        bot._maybe_autopost_to_x(
            chat_id=-100111,
            message_id=56,
            news_text="OpenAI launched another feature",
            source_url="https://example.com/source",
            post_url="https://t.me/feedrelay/56",
        )
    )

    assert state["posted"] == 0
    assert state["marked"] == 0


def test_maybe_autopost_to_x_ab_hashtag_variant(monkeypatch):
    state = {
        "posted": "",
        "recorded_kwargs": {},
    }

    class _FakePublisher:
        def create_post(self, text: str, **kwargs) -> str:
            state["posted"] = text
            return "tweet_2"

    async def _fake_run_blocking(func, /, *args, **kwargs):
        name = getattr(func, "__name__", "")
        if name == "is_seen":
            return False
        if name == "get_x_post_event_by_dedupe_key":
            return None
        if name == "claim_runtime_daily_slot":
            return True, 1
        if name == "mark_seen":
            return None
        if name == "record_x_post_event":
            state["recorded_kwargs"] = dict(kwargs)
            return None
        return func(*args, **kwargs)

    monkeypatch.setattr(bot, "X_AUTOPUBLISH_ENABLED", True)
    monkeypatch.setattr(bot, "X_AUTOPUBLISH_DRY_RUN", False)
    monkeypatch.setattr(bot, "X_AUTOPUBLISH_SOURCE_CHAT_ID", "-100111")
    monkeypatch.setattr(bot, "X_HASHTAG_AB_ENABLED", True)
    monkeypatch.setattr(bot, "X_HASHTAG_AB_RATIO", 1.0)
    monkeypatch.setattr(bot, "X_HASHTAG_RULES", [(("openai",), "#OpenAI")])
    monkeypatch.setattr(bot, "X_MENTION_ENABLED", False)
    monkeypatch.setattr(bot, "_get_x_publisher", lambda: _FakePublisher())
    monkeypatch.setattr(bot, "_run_blocking", _fake_run_blocking)

    asyncio.run(
        bot._maybe_autopost_to_x(
            chat_id=-100111,
            message_id=99,
            news_text="OpenAI launched another feature",
            source_url="https://example.com/source",
            post_url="https://t.me/feedrelay/99",
        )
    )

    assert state["posted"].endswith("\n\n#OpenAI")
    assert state["recorded_kwargs"].get("ab_group") == "B"
    assert state["recorded_kwargs"].get("hashtag") == "#OpenAI"


def test_maybe_autopost_to_x_skips_digest(monkeypatch):
    state = {"posted": 0}

    class _FakePublisher:
        def create_post(self, text: str, **kwargs) -> str:
            state["posted"] += 1
            return "tweet_1"

    async def _fake_run_blocking(func, /, *args, **kwargs):
        name = getattr(func, "__name__", "")
        if name == "is_seen":
            return False
        if name == "get_x_post_event_by_dedupe_key":
            return None
        if name == "claim_runtime_daily_slot":
            return True, 1
        return func(*args, **kwargs)

    monkeypatch.setattr(bot, "X_AUTOPUBLISH_ENABLED", True)
    monkeypatch.setattr(bot, "X_AUTOPUBLISH_DRY_RUN", False)
    monkeypatch.setattr(bot, "X_AUTOPUBLISH_DIGEST_THREAD_ENABLED", False)
    monkeypatch.setattr(bot, "X_HASHTAG_AB_ENABLED", False)
    monkeypatch.setattr(bot, "X_AUTOPUBLISH_SOURCE_CHAT_ID", "-100111")
    monkeypatch.setattr(bot, "_get_x_publisher", lambda: _FakePublisher())
    monkeypatch.setattr(bot, "_run_blocking", _fake_run_blocking)

    asyncio.run(
        bot._maybe_autopost_to_x(
            chat_id=-100111,
            message_id=77,
            news_text="📰 Weekly digest of news (15.02-22.02)",
            source_url="https://example.com/source",
            post_url="https://t.me/feedrelay/77",
        )
    )
    assert state["posted"] == 0


def test_maybe_autopost_to_x_posts_digest_thread_when_enabled(monkeypatch):
    state = {
        "calls": [],
        "recorded": {},
        "uploaded_paths": [],
    }

    class _FakePublisher:
        def upload_media_file(self, file_path: str) -> str:
            state["uploaded_paths"].append(file_path)
            return "media_1"

        def create_post(self, text: str, reply_to_tweet_id: str = "", media_ids=None, **kwargs) -> str:
            state["calls"].append({"text": text, "reply_to": reply_to_tweet_id, "media_ids": list(media_ids or [])})
            return f"tweet_{len(state['calls'])}"

    async def _fake_run_blocking(func, /, *args, **kwargs):
        name = getattr(func, "__name__", "")
        if name == "is_seen":
            return False
        if name == "get_x_post_event_by_dedupe_key":
            return None
        if name == "get_published_posts_since":
            return [{"published_at": 1.0}]
        if name == "claim_runtime_daily_slot":
            return True, 1
        if name == "mark_seen":
            return None
        if name == "record_x_post_event":
            state["recorded"] = dict(kwargs)
            return None
        return func(*args, **kwargs)

    monkeypatch.setattr(bot, "X_AUTOPUBLISH_ENABLED", True)
    monkeypatch.setattr(bot, "X_AUTOPUBLISH_DRY_RUN", False)
    monkeypatch.setattr(bot, "X_AUTOPUBLISH_DIGEST_THREAD_ENABLED", True)
    monkeypatch.setattr(bot, "X_AUTOPUBLISH_DIGEST_THREAD_DAYS", 7)
    monkeypatch.setattr(bot, "X_AUTOPUBLISH_DIGEST_THREAD_MAX_ITEMS", 6)
    monkeypatch.setattr(bot, "X_HASHTAG_AB_ENABLED", False)
    monkeypatch.setattr(bot, "X_AUTOPUBLISH_SOURCE_CHAT_ID", "-100111")
    monkeypatch.setattr(bot, "READY_CHAT_ID", "-100111")
    monkeypatch.setattr(bot, "DIGEST_IMAGE_EN", "img/wdeng.png")
    monkeypatch.setattr(bot, "_split_posts_by_channel", lambda posts: ([{"one_liner": "stub"}], []))
    monkeypatch.setattr(
        bot,
        "build_digest_x_thread_tweets",
        lambda posts, days, digest_post_url, max_items: [
            "📰 Weekly #AI digest (Feb 15-22): releases, infra moves, and key bets.\n\nMore details: https://t.me/feedrelay/77",
            "1/2 OpenAI: OpenAI shipped GPT update.\nSource: https://openai.com/blog/1",
            "2/2 Anthropic: Anthropic released Claude update.\nSource: https://anthropic.com/news/2",
        ],
    )
    monkeypatch.setattr(bot, "_get_x_publisher", lambda: _FakePublisher())
    monkeypatch.setattr(bot, "_run_blocking", _fake_run_blocking)

    asyncio.run(
        bot._maybe_autopost_to_x(
            chat_id=-100111,
            message_id=77,
            news_text="📰 Weekly digest of news (15.02-22.02)",
            source_url="https://t.me/feedrelay/77",
            post_url="https://t.me/feedrelay/77",
        )
    )

    assert len(state["calls"]) == 3
    assert len(state["uploaded_paths"]) == 1
    assert state["calls"][0]["reply_to"] == ""
    assert state["calls"][0]["media_ids"] == ["media_1"]
    assert state["calls"][1]["reply_to"] == "tweet_1"
    assert state["calls"][1]["media_ids"] == []
    assert state["calls"][2]["reply_to"] == "tweet_2"
    assert state["calls"][2]["media_ids"] == []
    assert state["recorded"].get("ab_group") == "DIGEST_THREAD"
    assert state["recorded"].get("message_id") == 77


def test_maybe_autopost_to_x_digest_thread_reply_restricted_fallback(monkeypatch):
    state = {
        "calls": [],
        "recorded": {},
    }

    class _FakePublisher:
        def upload_media_file(self, file_path: str) -> str:
            return "media_1"

        def create_post(self, text: str, reply_to_tweet_id: str = "", media_ids=None, **kwargs) -> str:
            state["calls"].append(
                {
                    "text": text,
                    "reply_to": reply_to_tweet_id,
                    "media_ids": list(media_ids or []),
                    "reply_settings": kwargs.get("reply_settings", ""),
                }
            )
            if reply_to_tweet_id:
                raise bot.XApiError("X create post failed (oauth1): 403 Reply to this conversation is not allowed")
            return f"tweet_{len(state['calls'])}"

    async def _fake_run_blocking(func, /, *args, **kwargs):
        name = getattr(func, "__name__", "")
        if name == "is_seen":
            return False
        if name == "get_x_post_event_by_dedupe_key":
            return None
        if name == "get_published_posts_since":
            return [{"published_at": 1.0}]
        if name == "claim_runtime_daily_slot":
            return True, 1
        if name == "mark_seen":
            return None
        if name == "record_x_post_event":
            state["recorded"] = dict(kwargs)
            return None
        if name == "release_runtime_daily_slot":
            return None
        return func(*args, **kwargs)

    monkeypatch.setattr(bot, "X_AUTOPUBLISH_ENABLED", True)
    monkeypatch.setattr(bot, "X_AUTOPUBLISH_DRY_RUN", False)
    monkeypatch.setattr(bot, "X_AUTOPUBLISH_DIGEST_THREAD_ENABLED", True)
    monkeypatch.setattr(bot, "X_AUTOPUBLISH_DIGEST_THREAD_DAYS", 7)
    monkeypatch.setattr(bot, "X_AUTOPUBLISH_DIGEST_THREAD_MAX_ITEMS", 6)
    monkeypatch.setattr(bot, "X_HASHTAG_AB_ENABLED", False)
    monkeypatch.setattr(bot, "X_AUTOPUBLISH_SOURCE_CHAT_ID", "-100111")
    monkeypatch.setattr(bot, "READY_CHAT_ID", "-100111")
    monkeypatch.setattr(bot, "DIGEST_IMAGE_EN", "img/wdeng.png")
    monkeypatch.setattr(bot, "_split_posts_by_channel", lambda posts: ([{"one_liner": "stub"}], []))
    monkeypatch.setattr(
        bot,
        "build_digest_x_thread_tweets",
        lambda posts, days, digest_post_url, max_items: [
            "📰 Weekly #AI digest (Feb 15-22): releases, infra.\n\nMore details: https://t.me/feedrelay/78",
            "1/2 OpenAI shipped update.\nSource: https://openai.com/blog/1",
            "2/2 Anthropic released update.\nSource: https://anthropic.com/news/2",
        ],
    )
    monkeypatch.setattr(bot, "_get_x_publisher", lambda: _FakePublisher())
    monkeypatch.setattr(bot, "_run_blocking", _fake_run_blocking)

    asyncio.run(
        bot._maybe_autopost_to_x(
            chat_id=-100111,
            message_id=78,
            news_text="📰 Weekly digest of news (15.02-22.02)",
            source_url="https://t.me/feedrelay/78",
            post_url="https://t.me/feedrelay/78",
        )
    )

    # Root post created normally.
    assert state["calls"][0]["reply_to"] == ""
    assert state["calls"][0]["reply_settings"] == ""
    # First reply fails due restriction; fallback publishes tail as standalone.
    assert state["calls"][1]["reply_to"] == "tweet_1"
    assert state["calls"][2]["reply_to"] == ""
    assert state["recorded"].get("ab_group") == "DIGEST_THREAD"
    assert state["recorded"].get("message_id") == 78


def test_maybe_autopost_to_x_posts_hf_thread_without_image(monkeypatch):
    state = {
        "calls": [],
        "uploaded_paths": [],
        "recorded": {},
    }

    class _FakePublisher:
        def upload_media_file(self, file_path: str) -> str:
            state["uploaded_paths"].append(file_path)
            return "media_1"

        def create_post(self, text: str, reply_to_tweet_id: str = "", media_ids=None, **kwargs) -> str:
            state["calls"].append({"text": text, "reply_to": reply_to_tweet_id, "media_ids": list(media_ids or [])})
            return f"tweet_{len(state['calls'])}"

    async def _fake_run_blocking(func, /, *args, **kwargs):
        name = getattr(func, "__name__", "")
        if name == "is_seen":
            return False
        if name == "get_x_post_event_by_dedupe_key":
            return None
        if name == "claim_runtime_daily_slot":
            return True, 1
        if name == "mark_seen":
            return None
        if name == "record_x_post_event":
            state["recorded"] = dict(kwargs)
            return None
        return func(*args, **kwargs)

    message_text = "\n".join(
        [
            "Papers to Watch (17.02-24.02)",
            "",
            "Agents",
            "▪️ AgentFlow introduces constrained planning for tool-using agents. — link",
            "↳ Practical effect: improves reliability for multi-step workflows.",
            "",
            "Reasoning",
            "▪️ ReasonBench extends symbolic reasoning checks at low compute cost. — link",
            "↳ Practical effect: easier benchmark triage for production teams.",
            "",
            "@aireleases • @feedrelay",
        ]
    )
    entities = []
    cursor = 0
    ent, cursor = _text_link_entity(message_text, "link", "https://hf.co/papers/agentflow", cursor)
    entities.append(ent)
    ent, cursor = _text_link_entity(message_text, "link", "https://hf.co/papers/reasonbench", cursor)
    entities.append(ent)

    monkeypatch.setattr(bot, "X_AUTOPUBLISH_ENABLED", True)
    monkeypatch.setattr(bot, "X_AUTOPUBLISH_DRY_RUN", False)
    monkeypatch.setattr(bot, "X_AUTOPUBLISH_HF_THREAD_ENABLED", True)
    monkeypatch.setattr(bot, "X_HASHTAG_AB_ENABLED", False)
    monkeypatch.setattr(bot, "X_AUTOPUBLISH_SOURCE_CHAT_ID", "-100111")
    monkeypatch.setattr(bot, "READY_CHAT_ID", "-100111")
    monkeypatch.setattr(bot, "_get_x_publisher", lambda: _FakePublisher())
    monkeypatch.setattr(bot, "_run_blocking", _fake_run_blocking)

    asyncio.run(
        bot._maybe_autopost_to_x(
            chat_id=-100111,
            message_id=88,
            news_text=message_text,
            source_url="https://t.me/feedrelay/88",
            post_url="https://t.me/feedrelay/88",
            message_entities=entities,
        )
    )

    assert len(state["calls"]) == 3
    assert state["calls"][0]["reply_to"] == ""
    assert state["calls"][0]["media_ids"] == []
    assert state["calls"][1]["reply_to"] == "tweet_1"
    assert state["calls"][1]["media_ids"] == []
    assert state["calls"][2]["reply_to"] == "tweet_2"
    assert state["calls"][2]["media_ids"] == []
    assert state["uploaded_paths"] == []
    assert state["recorded"].get("ab_group") == "HF_PAPERS_THREAD"
    assert state["recorded"].get("message_id") == 88


def test_maybe_autopost_to_x_skips_historical_message(monkeypatch):
    state = {"posted": 0, "run_blocking_calls": 0}

    class _FakePublisher:
        def create_post(self, text: str, **kwargs) -> str:
            state["posted"] += 1
            return "tweet_1"

    async def _fake_run_blocking(func, /, *args, **kwargs):
        state["run_blocking_calls"] += 1
        return func(*args, **kwargs)

    monkeypatch.setattr(bot, "X_AUTOPUBLISH_ENABLED", True)
    monkeypatch.setattr(bot, "X_AUTOPUBLISH_DRY_RUN", False)
    monkeypatch.setattr(bot, "X_HASHTAG_AB_ENABLED", False)
    monkeypatch.setattr(bot, "X_AUTOPUBLISH_SOURCE_CHAT_ID", "-100111")
    monkeypatch.setattr(bot, "_X_AUTOPUBLISH_FROM_TS", 1_000.0)
    monkeypatch.setattr(bot, "_X_AUTOPUBLISH_TS_SKEW_SECONDS", 15)
    monkeypatch.setattr(bot, "_get_x_publisher", lambda: _FakePublisher())
    monkeypatch.setattr(bot, "_run_blocking", _fake_run_blocking)

    asyncio.run(
        bot._maybe_autopost_to_x(
            chat_id=-100111,
            message_id=78,
            news_text="OpenAI launched another feature",
            source_url="https://example.com/source",
            post_url="https://t.me/feedrelay/78",
            message_ts=900.0,
        )
    )

    assert state["posted"] == 0
    # Historical message should be rejected before any storage/API calls.
    assert state["run_blocking_calls"] == 0


def test_maybe_autopost_to_x_skips_already_logged_event(monkeypatch):
    state = {"posted": 0, "marked": 0}

    class _FakePublisher:
        def create_post(self, text: str, **kwargs) -> str:
            state["posted"] += 1
            return "tweet_1"

    async def _fake_run_blocking(func, /, *args, **kwargs):
        name = getattr(func, "__name__", "")
        if name == "is_seen":
            return False
        if name == "get_x_post_event_by_dedupe_key":
            return {"tweet_id": "2026000000000000999", "dedupe_key": "xpost:-100111:79"}
        if name == "mark_seen":
            state["marked"] += 1
            return None
        return func(*args, **kwargs)

    monkeypatch.setattr(bot, "X_AUTOPUBLISH_ENABLED", True)
    monkeypatch.setattr(bot, "X_AUTOPUBLISH_DRY_RUN", False)
    monkeypatch.setattr(bot, "X_HASHTAG_AB_ENABLED", False)
    monkeypatch.setattr(bot, "X_AUTOPUBLISH_SOURCE_CHAT_ID", "-100111")
    monkeypatch.setattr(bot, "_get_x_publisher", lambda: _FakePublisher())
    monkeypatch.setattr(bot, "_run_blocking", _fake_run_blocking)

    asyncio.run(
        bot._maybe_autopost_to_x(
            chat_id=-100111,
            message_id=79,
            news_text="OpenAI launched another feature",
            source_url="https://example.com/source",
            post_url="https://t.me/feedrelay/79",
        )
    )

    assert state["posted"] == 0
    assert state["marked"] == 1


def test_job_x_autopost_watchdog_sends_alert(monkeypatch):
    state = {
        "sent": [],
        "runtime_set": [],
    }
    now = 2_000_000.0

    class _FakeBot:
        async def send_message(self, **kwargs):
            state["sent"].append(kwargs)

    class _FakeContext:
        bot = _FakeBot()

    source_posts = [
        {
            "chat_id": -100111,
            "message_id": 100,
            "published_at": now - 1800,  # 30 min ago
            "post_url": "https://t.me/feedrelay/100",
            "link": "https://example.com/source",
        }
    ]
    x_events = [
        {
            "chat_id": -100111,
            "message_id": 99,
            "tweet_id": "2026000000000000099",
            "ts": now - 2200,
        }
    ]

    async def _fake_run_blocking(func, /, *args, **kwargs):
        name = getattr(func, "__name__", "")
        if name == "get_published_posts_since":
            return list(source_posts)
        if name == "get_x_post_events_since":
            return list(x_events)
        if name == "get_runtime_state":
            return 0.0
        if name == "set_runtime_state":
            state["runtime_set"].append(args)
            return None
        return func(*args, **kwargs)

    monkeypatch.setattr(bot, "X_AUTOPUBLISH_ALERT_ENABLED", True)
    monkeypatch.setattr(bot, "X_AUTOPUBLISH_ENABLED", True)
    monkeypatch.setattr(bot, "X_AUTOPUBLISH_SOURCE_CHAT_ID", "-100111")
    monkeypatch.setattr(bot, "X_AUTOPUBLISH_ALERT_WINDOW_MINUTES", 20)
    monkeypatch.setattr(bot, "X_AUTOPUBLISH_ALERT_LOOKBACK_DAYS", 14)
    monkeypatch.setattr(bot, "ADMIN_IDS", [111])
    monkeypatch.setattr(bot.time, "time", lambda: now)
    monkeypatch.setattr(bot, "_run_blocking", _fake_run_blocking)

    asyncio.run(bot.job_x_autopost_watchdog(_FakeContext()))

    assert len(state["sent"]) == 1
    msg = state["sent"][0].get("text") or ""
    assert "X Autopost Alert" in msg
    assert "Source message_id: <b>100</b>" in msg
    assert "Last X message_id: <b>99</b>" in msg
    assert state["runtime_set"]
    assert state["runtime_set"][-1][0] == bot.RUNTIME_STATE_X_WATCHDOG_LAST_ALERT_MID
    assert state["runtime_set"][-1][1] == 100.0


def test_job_x_autopost_watchdog_respects_grace_window(monkeypatch):
    state = {"sent": 0}
    now = 2_000_000.0

    class _FakeBot:
        async def send_message(self, **kwargs):
            state["sent"] += 1

    class _FakeContext:
        bot = _FakeBot()

    source_posts = [
        {
            "chat_id": -100111,
            "message_id": 101,
            "published_at": now - 120,  # only 2 minutes ago
            "post_url": "https://t.me/feedrelay/101",
            "link": "https://example.com/source",
        }
    ]

    async def _fake_run_blocking(func, /, *args, **kwargs):
        name = getattr(func, "__name__", "")
        if name == "get_published_posts_since":
            return list(source_posts)
        if name == "get_x_post_events_since":
            return []
        if name == "get_runtime_state":
            return 0.0
        return func(*args, **kwargs)

    monkeypatch.setattr(bot, "X_AUTOPUBLISH_ALERT_ENABLED", True)
    monkeypatch.setattr(bot, "X_AUTOPUBLISH_ENABLED", True)
    monkeypatch.setattr(bot, "X_AUTOPUBLISH_SOURCE_CHAT_ID", "-100111")
    monkeypatch.setattr(bot, "X_AUTOPUBLISH_ALERT_WINDOW_MINUTES", 20)
    monkeypatch.setattr(bot, "X_AUTOPUBLISH_ALERT_LOOKBACK_DAYS", 14)
    monkeypatch.setattr(bot, "ADMIN_IDS", [111])
    monkeypatch.setattr(bot.time, "time", lambda: now)
    monkeypatch.setattr(bot, "_run_blocking", _fake_run_blocking)

    asyncio.run(bot.job_x_autopost_watchdog(_FakeContext()))

    assert state["sent"] == 0


def test_job_x_autopost_watchdog_does_not_repeat_for_same_mid(monkeypatch):
    state = {"sent": 0}
    now = 2_000_000.0

    class _FakeBot:
        async def send_message(self, **kwargs):
            state["sent"] += 1

    class _FakeContext:
        bot = _FakeBot()

    source_posts = [
        {
            "chat_id": -100111,
            "message_id": 150,
            "published_at": now - 2400,
            "post_url": "https://t.me/feedrelay/150",
            "link": "https://example.com/source",
        }
    ]
    x_events = [
        {
            "chat_id": -100111,
            "message_id": 149,
            "tweet_id": "2026000000000000149",
            "ts": now - 3000,
        }
    ]

    async def _fake_run_blocking(func, /, *args, **kwargs):
        name = getattr(func, "__name__", "")
        if name == "get_published_posts_since":
            return list(source_posts)
        if name == "get_x_post_events_since":
            return list(x_events)
        if name == "get_runtime_state":
            return 150.0
        return func(*args, **kwargs)

    monkeypatch.setattr(bot, "X_AUTOPUBLISH_ALERT_ENABLED", True)
    monkeypatch.setattr(bot, "X_AUTOPUBLISH_ENABLED", True)
    monkeypatch.setattr(bot, "X_AUTOPUBLISH_SOURCE_CHAT_ID", "-100111")
    monkeypatch.setattr(bot, "X_AUTOPUBLISH_ALERT_WINDOW_MINUTES", 20)
    monkeypatch.setattr(bot, "X_AUTOPUBLISH_ALERT_LOOKBACK_DAYS", 14)
    monkeypatch.setattr(bot, "ADMIN_IDS", [111])
    monkeypatch.setattr(bot.time, "time", lambda: now)
    monkeypatch.setattr(bot, "_run_blocking", _fake_run_blocking)

    asyncio.run(bot.job_x_autopost_watchdog(_FakeContext()))

    assert state["sent"] == 0
