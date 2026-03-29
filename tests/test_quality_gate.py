from types import SimpleNamespace

import quality_gate


def test_classify_model_detects_gemini():
    item = SimpleNamespace(
        title="Google Gemini 2.5 now available",
        description="New Gemini model release",
        link="https://blog.google/ai/gemini",
        feed_url="https://example.com/feed",
    )
    assert quality_gate.classify_model(item) == "gemini"


def test_classify_model_detects_qwen():
    item = SimpleNamespace(
        title="Qwen updated Qwen3.5-35B-A3B on Hugging Face",
        description="Model card refresh and tokenizer improvements",
        link="https://huggingface.co/Qwen/Qwen3.5-35B-A3B/tree/abcdef",
        feed_url="hf:Qwen",
    )
    assert quality_gate.classify_model(item) == "qwen"


def test_is_promo_detects_event_keywords():
    item = {
        "title": "Tech event: 1 week left for Early Bird tickets",
        "description": "Register now and save $200",
        "link": "https://tech.example.com/events/ai-summit",
    }
    blocked, reasons = quality_gate.is_promo(item)
    assert blocked is True
    assert reasons


def test_is_promo_detects_countdown_price_rise_pattern():
    item = {
        "title": "7 days until ticket prices rise for Disrupt 2026",
        "description": "Price rises soon",
        "link": "https://example.com/post",
    }
    blocked, reasons = quality_gate.is_promo(item)
    assert blocked is True
    assert any(r.startswith("re:") for r in reasons)


def test_is_promo_does_not_trigger_event_for_prevent_word():
    item = {
        "title": "Claude Code release notes: prevents memory leaks and improves stability",
        "description": "Startup timeout improvements and worktree isolation",
        "link": "https://raw.githubusercontent.com/anthropics/claude-code/refs/heads/main/CHANGELOG.md",
    }
    blocked, reasons = quality_gate.is_promo(item)
    assert "kw:event" not in reasons
    assert blocked is False


def test_model_channel_for_returns_relevant_handle(monkeypatch):
    monkeypatch.setattr(quality_gate, "MODEL_ROUTING_ENABLED", True)
    monkeypatch.setattr(quality_gate, "MODEL_CHANNEL_MAP", {"openai": "@mpopenai"})
    assert quality_gate.model_channel_for("openai") == "@mpopenai"
    assert quality_gate.model_channel_for("anthropic") is None


def test_is_model_duplicate_uses_storage_result(monkeypatch):
    monkeypatch.setattr(quality_gate, "find_model_duplicate", lambda **_: "same_link")
    item = {"title": "OpenAI update", "link": "https://example.com/openai-post"}
    is_dup, reason, meta = quality_gate.is_model_duplicate(item, "openai")
    assert is_dup is True
    assert reason == "same_link"
    assert meta["link_key"]


def test_is_model_duplicate_adds_hf_change_family_fp(monkeypatch):
    captured = {}

    def fake_find_model_duplicate(**kwargs):
        captured.update(kwargs)
        return None

    monkeypatch.setattr(quality_gate, "find_model_duplicate", fake_find_model_duplicate)
    item = {
        "title": "unsloth updated LTX-2.3-GGUF: ltx-2.3-22b-dev-Q4_1.gguf",
        "description": "Model update in unsloth: unsloth/LTX-2.3-GGUF; change=ltx-2.3-22b-dev-Q4_1.gguf; task=image-to-video",
        "link": "https://huggingface.co/unsloth/LTX-2.3-GGUF/tree/80009422c99bf20ff3292ab8ec55423d509af5b7",
    }

    is_dup, reason, meta = quality_gate.is_model_duplicate(item, "huggingface")

    assert is_dup is False
    assert reason == ""
    assert captured["extra_title_fps"] == ["hfchg:unsloth/ltx-2.3-gguf:weights"]
    assert meta["extra_title_fps"] == ["hfchg:unsloth/ltx-2.3-gguf:weights"]


def test_hf_change_family_fp_is_empty_for_non_revision_model_links():
    item = {
        "title": "Qwen refreshed README",
        "description": "Model card update only",
        "link": "https://huggingface.co/Qwen/Qwen3-32B",
    }

    assert quality_gate._hf_model_change_family_fingerprint(item) == ""


def test_classify_autopublish_signals_detects_release_from_github_source():
    item = {
        "title": "v1.2.0 is live",
        "description": "Minor fixes",
        "link": "https://github.com/openai/openai-python/releases/tag/v1.2.0",
        "feed_url": "github:openai/openai-python",
    }
    tags, reasons = quality_gate.classify_autopublish_signals(item)
    assert "release" in tags
    assert reasons


def test_classify_autopublish_signals_detects_lifehack():
    item = {
        "title": "How to build a reliable AI workflow in 10 minutes",
        "description": "Practical guide and prompt tips",
        "link": "https://example.com/ai-guide",
        "feed_url": "https://rss.app/feeds/x.xml",
    }
    tags, _ = quality_gate.classify_autopublish_signals(item)
    assert "lifehack" in tags


def test_classify_autopublish_signals_detects_statement():
    item = {
        "title": "Sam Altman said AGI progress is accelerating",
        "description": "Interview with concrete roadmap claims",
        "link": "https://example.com/interview",
        "feed_url": "https://rss.app/feeds/x.xml",
    }
    tags, _ = quality_gate.classify_autopublish_signals(item)
    assert "statement" in tags


def test_classify_autopublish_signals_detects_research():
    item = {
        "title": "Researchers publish a new arXiv paper with SOTA benchmark results",
        "description": "Paper link: arxiv.org/abs/2603.01667 with method details",
        "link": "https://x.com/researcher/status/123",
        "feed_url": "x:nitter:researcher",
    }
    tags, _ = quality_gate.classify_autopublish_signals(item)
    assert "research" in tags


def test_classify_x_autopublish_eligibility_allows_release_with_media():
    item = {
        "title": "OpenAI released GPT-5.3 API update with new pricing",
        "description": "Release notes and migration guide",
        "link": "https://x.com/someone/status/1",
        "feed_url": "x:nitter:someone",
        "media_url": "https://pbs.twimg.com/media/abc.jpg?name=large",
    }
    ok, reason = quality_gate.classify_x_autopublish_eligibility(item)
    assert ok is True
    assert reason == ""


def test_classify_x_autopublish_eligibility_allows_research_with_media():
    item = {
        "title": "Researchers released a new AI paper on dynamic routing constraints",
        "description": "arXiv preprint with LLM benchmark wins and full method details",
        "link": "https://x.com/someone/status/5",
        "feed_url": "x:nitter:someone",
        "media_url": "https://pbs.twimg.com/media/paper.jpg?name=large",
    }
    ok, reason = quality_gate.classify_x_autopublish_eligibility(item, signal_tags={"research"})
    assert ok is True
    assert reason == ""


def test_classify_x_autopublish_eligibility_blocks_no_media():
    item = {
        "title": "OpenAI released GPT-5.3 API update with new pricing",
        "description": "Release notes and migration guide",
        "link": "https://x.com/someone/status/2",
        "feed_url": "x:nitter:someone",
    }
    ok, reason = quality_gate.classify_x_autopublish_eligibility(item)
    assert ok is False
    assert reason == "x_no_media"


def test_classify_x_autopublish_eligibility_blocks_bookish_noise():
    item = {
        "title": "Nat says this book is a must-read for AI builders",
        "description": "Great author insights",
        "link": "https://x.com/someone/status/3",
        "feed_url": "x:nitter:someone",
        "media_url": "https://pbs.twimg.com/media/book.jpg?name=large",
    }
    ok, reason = quality_gate.classify_x_autopublish_eligibility(item)
    assert ok is False
    assert reason == "x_bookish_noise"


def test_classify_x_autopublish_eligibility_blocks_non_ai_post():
    item = {
        "title": "How to negotiate better compensation with labor charts",
        "description": "A practical guide for salary and work-hours discussions",
        "link": "https://x.com/someone/status/33",
        "feed_url": "x:nitter:someone",
        "media_url": "https://pbs.twimg.com/media/chart.jpg?name=large",
    }
    ok, reason = quality_gate.classify_x_autopublish_eligibility(item, signal_tags={"lifehack"})
    assert ok is False
    assert reason == "x_non_ai"


def test_classify_x_autopublish_eligibility_blocks_soft_statement_without_sharp_topic():
    item = {
        "title": "Founder shared thoughts on where AI is going",
        "description": "Personal opinion and reflection",
        "link": "https://x.com/someone/status/4",
        "feed_url": "x:nitter:someone",
        "media_url": "https://pbs.twimg.com/media/post.jpg?name=large",
    }
    ok, reason = quality_gate.classify_x_autopublish_eligibility(item, signal_tags={"statement"})
    assert ok is False
    assert reason in {"x_soft_opinion", "x_low_signal"}
