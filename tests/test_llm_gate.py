from types import SimpleNamespace

import llm_gate


def test_semantic_text_from_item_contains_fields():
    item = SimpleNamespace(
        title="OpenAI ships feature",
        description="Detailed description",
        link="https://example.com/post",
    )
    text = llm_gate.semantic_text_from_item(item)
    assert "title:" in text
    assert "description:" in text
    assert "link:" not in text


def test_semantic_text_from_post_uses_oneliner_without_link_noise():
    text = llm_gate.semantic_text_from_post(
        "Anthropic reports 16 million exchanges from 24,000 accounts",
        "https://example.com/post",
    )
    assert "one_liner:" in text
    assert "link:" not in text


def test_find_semantic_duplicate_by_similarity_and_skip_same_link():
    candidate_emb = [1.0, 0.0, 0.0]
    history = [
        {
            "link_key": "https://example.com/same",
            "embedding": [1.0, 0.0, 0.0],
        },
        {
            "link_key": "https://example.com/other",
            "embedding": [0.99, 0.01, 0.0],
        },
    ]
    blocked, score, link = llm_gate.find_semantic_duplicate(
        candidate_emb,
        "https://example.com/same",
        history,
        similarity_threshold=0.95,
    )
    assert blocked is True
    assert score >= 0.95
    assert link == "https://example.com/other"


def test_find_semantic_duplicate_text_fallback_blocks_event_like_rewrite():
    history = [
        {
            "link_key": "https://example.com/decoder",
            "text": "one_liner: Anthropic accuses DeepSeek Moonshot MiniMax of distillation attacks, citing 24,000 fake accounts and 16 million Claude queries.",
        }
    ]
    blocked, score, link = llm_gate.find_semantic_duplicate(
        [],
        "https://example.com/techcrunch",
        history,
        similarity_threshold=0.92,
        candidate_text=(
            "title: Anthropic says DeepSeek, Moonshot and MiniMax used over 24,000 fraudulent "
            "accounts and 16 million requests to distill Claude capabilities."
        ),
    )
    assert blocked is True
    assert score >= 0.36
    assert link == "https://example.com/decoder"


def test_find_semantic_duplicate_text_fallback_blocks_low_jaccard_same_event_with_numbers():
    history = [
        {
            "link_key": "https://example.com/decoder",
            "text": "one_liner: Anthropic accuses Chinese AI labs Deepseek, Moonshot and MiniMax of conducting large-scale distillation attacks on Claude, with over 24,000 fake accounts generating more than 16 million queries to extract its capabilities.",
        }
    ]
    blocked, score, link = llm_gate.find_semantic_duplicate(
        [],
        "https://example.com/ai-news",
        history,
        similarity_threshold=0.92,
        candidate_text=(
            "title: Anthropic detailed three industrial-scale AI model distillation campaigns "
            "by overseas labs that generated over 16 million exchanges using approximately 24,000 "
            "deceptive accounts to extract capabilities from Claude."
        ),
    )
    assert blocked is True
    assert score >= 0.30
    assert link == "https://example.com/decoder"


def test_find_semantic_duplicate_text_fallback_does_not_block_release_like_version_updates():
    history = [
        {
            "link_key": "https://example.com/v1",
            "text": "one_liner: OpenClaw released version 2.19 with 24 provider fixes and Apple Watch notifications.",
        }
    ]
    blocked, score, _link = llm_gate.find_semantic_duplicate(
        [],
        "https://example.com/v2",
        history,
        similarity_threshold=0.92,
        candidate_text=(
            "title: OpenClaw released version 2.23 with 24 provider updates and auth hardening."
        ),
    )
    assert blocked is False
    assert 0.30 <= score < 0.36


def test_classify_promo_with_llm_parses_json(monkeypatch):
    monkeypatch.setattr(llm_gate, "OPENAI_API_KEY", "test_key")

    class _Completions:
        @staticmethod
        def create(**_kwargs):
            return SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        message=SimpleNamespace(
                            content='{"is_promo": true, "confidence": 0.88, "reason": "ticket_sale"}'
                        )
                    )
                ]
            )

    class _Chat:
        completions = _Completions()

    class _Client:
        def __init__(self, **_kwargs):
            self.chat = _Chat()

    monkeypatch.setattr(llm_gate, "_get_client_en", lambda: _Client())
    decision = llm_gate.classify_promo_with_llm(
        {"title": "Conference tickets", "description": "register now", "link": "https://example.com"}
    )
    assert decision.is_promo is True
    assert decision.confidence == 0.88
    assert decision.reason == "ticket_sale"
    assert decision.unavailable is False


def test_is_ai_relevant_by_keywords_detects_ai_topic():
    ok, reason = llm_gate.is_ai_relevant_by_keywords(
        {
            "title": "OpenAI expands GPT-5 rollout",
            "description": "New inference features for enterprise agents.",
            "link": "https://example.com/openai-news",
        }
    )
    assert ok is True
    assert reason.startswith("kw:")


def test_is_ai_relevant_by_keywords_rejects_non_ai_topic():
    ok, reason = llm_gate.is_ai_relevant_by_keywords(
        {
            "title": "Developers face network layer degradation",
            "description": "Area network architecture impacts performance.",
            "link": "https://example.com/network-news",
        }
    )
    assert ok is False
    assert reason == "no_ai_signals"


def test_classify_ai_relevance_with_llm_parses_json(monkeypatch):
    monkeypatch.setattr(llm_gate, "OPENAI_API_KEY", "test_key")

    class _Completions:
        @staticmethod
        def create(**_kwargs):
            return SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        message=SimpleNamespace(
                            content='{"is_ai_relevant": false, "confidence": 0.93, "reason": "not_ai"}'
                        )
                    )
                ]
            )

    class _Chat:
        completions = _Completions()

    class _Client:
        def __init__(self, **_kwargs):
            self.chat = _Chat()

    monkeypatch.setattr(llm_gate, "_get_client_en", lambda: _Client())
    decision = llm_gate.classify_ai_relevance_with_llm(
        {"title": "Telecom operations update", "description": "Networks", "link": "https://example.com"}
    )
    assert decision.is_ai_relevant is False
    assert decision.confidence == 0.93
    assert decision.reason == "not_ai"
    assert decision.unavailable is False


def test_classify_combined_with_llm_parses_json(monkeypatch):
    monkeypatch.setattr(llm_gate, "OPENAI_API_KEY", "test_key")

    class _Completions:
        @staticmethod
        def create(**_kwargs):
            return SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        message=SimpleNamespace(
                            content=(
                                '{"is_ai_relevant": true, "ai_confidence": 0.95, "ai_reason": "ai_model_news",'
                                ' "is_promo": true, "promo_confidence": 0.82, "promo_reason": "ticket_sale"}'
                            )
                        )
                    )
                ]
            )

    class _Chat:
        completions = _Completions()

    class _Client:
        def __init__(self, **_kwargs):
            self.chat = _Chat()

    monkeypatch.setattr(llm_gate, "_get_client_en", lambda: _Client())
    relevance, promo = llm_gate.classify_combined_with_llm(
        {"title": "AI Summit tickets", "description": "register now", "link": "https://example.com"}
    )
    assert relevance.is_ai_relevant is True
    assert relevance.confidence == 0.95
    assert relevance.reason == "ai_model_news"
    assert relevance.unavailable is False
    assert promo.is_promo is True
    assert promo.confidence == 0.82
    assert promo.reason == "ticket_sale"
    assert promo.unavailable is False


def test_classify_combined_with_llm_unavailable_when_no_key(monkeypatch):
    monkeypatch.setattr(llm_gate, "OPENAI_API_KEY", "")
    relevance, promo = llm_gate.classify_combined_with_llm(
        {"title": "test", "description": "", "link": ""}
    )
    assert relevance.unavailable is True
    assert promo.unavailable is True
