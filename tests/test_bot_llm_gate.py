import asyncio
from types import SimpleNamespace

import bot
from llm_gate import LlmPromoDecision, LlmRelevanceDecision, classify_combined_with_llm


def test_is_llm_gate_target_item_matches_auto_feeds(monkeypatch):
    monkeypatch.setattr(bot, "LLM_GATE_ENABLED", True)
    monkeypatch.setattr(bot, "RELEASEBOT_ENABLED", True)
    monkeypatch.setattr(bot, "RSS_URL", "https://releasebot.io/feed/abc.rss")
    monkeypatch.setattr(bot, "WEBSITES_RSS_URL", "https://rss.app/feeds/sites.xml")
    item_release = SimpleNamespace(feed_url="https://releasebot.io/feed/abc.rss")
    item_web = SimpleNamespace(feed_url="https://rss.app/feeds/sites.xml")
    item_other = SimpleNamespace(feed_url="https://rss.app/feeds/other.xml")
    assert bot._is_llm_gate_target_item(item_release) is True
    assert bot._is_llm_gate_target_item(item_web) is True
    assert bot._is_llm_gate_target_item(item_other) is False


def test_llm_gate_decision_blocks_promo(monkeypatch):
    item = SimpleNamespace(
        title="title",
        description="desc",
        link="https://example.com/promo",
        feed_url="https://releasebot.io/feed/abc.rss",
    )
    monkeypatch.setattr(bot, "LLM_GATE_ENABLED", True)
    monkeypatch.setattr(bot, "LLM_GATE_AI_RELEVANCE_ENABLED", False)
    monkeypatch.setattr(bot, "LLM_GATE_PROMO_ENABLED", True)
    monkeypatch.setattr(bot, "LLM_GATE_DUPLICATE_ENABLED", True)
    monkeypatch.setattr(bot, "LLM_GATE_PROMO_CONFIDENCE_MIN", 0.72)
    monkeypatch.setattr(bot, "_is_llm_gate_target_item", lambda _item: True)

    async def fake_run_blocking(func, /, *args, **kwargs):
        if func is bot.classify_promo_with_llm:
            return LlmPromoDecision(is_promo=True, confidence=0.91, reason="ticket_sale")
        raise AssertionError("duplicate stage should not run when promo already blocked")

    monkeypatch.setattr(bot, "_run_blocking", fake_run_blocking)
    blocked, code, reason, emb, history = asyncio.run(bot._llm_gate_decision(item, []))
    assert blocked is True
    assert code == "PROMO_BLOCKED"
    assert "0.91" in reason
    assert emb is None
    assert history == []


def test_llm_gate_decision_blocks_semantic_duplicate(monkeypatch):
    item = SimpleNamespace(
        title="title",
        description="desc",
        link="https://example.com/new-post",
        feed_url="https://releasebot.io/feed/abc.rss",
    )
    monkeypatch.setattr(bot, "LLM_GATE_ENABLED", True)
    monkeypatch.setattr(bot, "LLM_GATE_AI_RELEVANCE_ENABLED", False)
    monkeypatch.setattr(bot, "LLM_GATE_PROMO_ENABLED", True)
    monkeypatch.setattr(bot, "LLM_GATE_DUPLICATE_ENABLED", True)
    monkeypatch.setattr(bot, "LLM_GATE_DUPLICATE_SIMILARITY", 0.92)
    monkeypatch.setattr(bot, "LLM_GATE_PROMO_CONFIDENCE_MIN", 0.72)
    monkeypatch.setattr(bot, "_is_llm_gate_target_item", lambda _item: True)

    async def fake_run_blocking(func, /, *args, **kwargs):
        if func is bot.classify_promo_with_llm:
            return LlmPromoDecision(is_promo=False, confidence=0.2, reason="")
        if func is bot.embed_text:
            return [1.0, 0.0, 0.0]
        if func is bot.find_semantic_duplicate:
            return True, 0.956, "https://example.com/prev-post"
        raise AssertionError(f"unexpected call: {func}")

    monkeypatch.setattr(bot, "_run_blocking", fake_run_blocking)
    blocked, code, reason, emb, _history = asyncio.run(
        bot._llm_gate_decision(item, [{"link_key": "https://example.com/prev-post", "embedding": [1.0, 0.0, 0.0]}])
    )
    assert blocked is True
    assert code == "SEMANTIC_DUPLICATE_BLOCKED"
    assert "0.956" in reason
    assert emb == [1.0, 0.0, 0.0]


def test_llm_gate_decision_blocks_via_text_fallback_when_embedding_unavailable(monkeypatch):
    item = SimpleNamespace(
        title="Anthropic accuses DeepSeek and Moonshot",
        description="24,000 fake accounts and 16 million Claude queries",
        link="https://example.com/new-post",
        feed_url="https://releasebot.io/feed/abc.rss",
    )
    monkeypatch.setattr(bot, "LLM_GATE_ENABLED", True)
    monkeypatch.setattr(bot, "LLM_GATE_AI_RELEVANCE_ENABLED", False)
    monkeypatch.setattr(bot, "LLM_GATE_PROMO_ENABLED", True)
    monkeypatch.setattr(bot, "LLM_GATE_DUPLICATE_ENABLED", True)
    monkeypatch.setattr(bot, "LLM_GATE_DUPLICATE_SIMILARITY", 0.92)
    monkeypatch.setattr(bot, "LLM_GATE_PROMO_CONFIDENCE_MIN", 0.72)
    monkeypatch.setattr(bot, "_is_llm_gate_target_item", lambda _item: True)

    captured = {}

    async def fake_run_blocking(func, /, *args, **kwargs):
        if func is bot.classify_promo_with_llm:
            return LlmPromoDecision(is_promo=False, confidence=0.2, reason="")
        if func is bot.embed_text:
            return None
        if func is bot.find_semantic_duplicate:
            captured["args"] = args
            return True, 0.41, "https://example.com/prev-post"
        raise AssertionError(f"unexpected call: {func}")

    monkeypatch.setattr(bot, "_run_blocking", fake_run_blocking)
    blocked, code, reason, emb, _history = asyncio.run(
        bot._llm_gate_decision(item, [{"link_key": "https://example.com/prev-post", "text": "one_liner: ..."}])
    )
    assert blocked is True
    assert code == "SEMANTIC_DUPLICATE_BLOCKED"
    assert "0.410" in reason
    assert emb is None
    assert captured["args"][0] == []
    assert isinstance(captured["args"][4], str)


def test_llm_gate_decision_blocks_non_ai_relevance(monkeypatch):
    item = SimpleNamespace(
        title="Mobile networks face increased risks from cellular UAV exploitation",
        description="Ukraine operation used telecom infrastructure to hit aircraft.",
        link="https://example.com/telecom-post",
        feed_url="https://rss.app/feeds/sites.xml",
    )
    monkeypatch.setattr(bot, "LLM_GATE_ENABLED", True)
    monkeypatch.setattr(bot, "LLM_GATE_AI_RELEVANCE_ENABLED", True)
    monkeypatch.setattr(bot, "LLM_GATE_PROMO_ENABLED", True)
    monkeypatch.setattr(bot, "LLM_GATE_AI_RELEVANCE_CONFIDENCE_MIN", 0.6)
    monkeypatch.setattr(bot, "_is_llm_gate_target_item", lambda _item: True)

    async def fake_run_blocking(func, /, *args, **kwargs):
        if func is bot.classify_combined_with_llm:
            return (
                LlmRelevanceDecision(is_ai_relevant=False, confidence=0.94, reason="telecom_operations"),
                LlmPromoDecision(is_promo=False, confidence=0.1, reason=""),
            )
        raise AssertionError("relevance block should stop further stages")

    monkeypatch.setattr(bot, "_run_blocking", fake_run_blocking)
    blocked, code, reason, emb, history = asyncio.run(bot._llm_gate_decision(item, []))
    assert blocked is True
    assert code == "AI_RELEVANCE_BLOCKED"
    assert "0.94" in reason
    assert emb is None
    assert history == []


def test_llm_gate_decision_blocks_non_ai_relevance_when_llm_unavailable(monkeypatch):
    item = SimpleNamespace(
        title="Developers face performance issues from area network architecture",
        description="No direct AI context in this infrastructure story.",
        link="https://example.com/dev-network-post",
        feed_url="https://rss.app/feeds/sites.xml",
    )
    monkeypatch.setattr(bot, "LLM_GATE_ENABLED", True)
    monkeypatch.setattr(bot, "LLM_GATE_AI_RELEVANCE_ENABLED", True)
    monkeypatch.setattr(bot, "LLM_GATE_PROMO_ENABLED", True)
    monkeypatch.setattr(bot, "LLM_GATE_AI_RELEVANCE_STRICT_FALLBACK", True)
    monkeypatch.setattr(bot, "_is_llm_gate_target_item", lambda _item: True)

    async def fake_run_blocking(func, /, *args, **kwargs):
        if func is bot.classify_combined_with_llm:
            return (
                LlmRelevanceDecision(is_ai_relevant=False, confidence=0.0, reason="timeout", unavailable=True),
                LlmPromoDecision(is_promo=False, confidence=0.0, reason="timeout", unavailable=True),
            )
        if func is bot.is_ai_relevant_by_keywords:
            return False, "no_ai_signals"
        raise AssertionError(f"unexpected call: {func}")

    monkeypatch.setattr(bot, "_run_blocking", fake_run_blocking)
    blocked, code, reason, emb, history = asyncio.run(bot._llm_gate_decision(item, []))
    assert blocked is True
    assert code == "AI_RELEVANCE_BLOCKED"
    assert "heuristic:ai_relevance" in reason
    assert emb is None
    assert history == []
