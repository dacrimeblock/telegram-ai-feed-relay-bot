import bot


def _item(src: str, idx: int) -> bot.RssItem:
    return bot.RssItem(
        title=f"title {src}-{idx}",
        link=f"https://{src}.example.com/post/{idx}",
        pub_date="2026-02-26T00:00:00+00:00",
        description="desc",
        dedupe_key=f"{src}-{idx}",
        callback_key=f"cb-{src}-{idx}",
        feed_url=f"https://{src}.example.com/feed.xml",
    )


def test_mix_items_by_source_round_robin():
    items = [
        _item("scmp", 1),
        _item("scmp", 2),
        _item("scmp", 3),
        _item("tc", 1),
        _item("tc", 2),
        _item("decoder", 1),
    ]
    mixed = bot._mix_items_by_source(items)

    assert len(mixed) == len(items)
    # No initial burst from one source: first 3 positions должны быть из разных источников.
    first_three_hosts = [bot.urlsplit(i.link).netloc for i in mixed[:3]]
    assert len(set(first_three_hosts)) == 3


def test_topic_duplicate_reason_blocks_close_headline():
    candidate_tokens = {
        "nvidia", "quarterly", "revenue", "billion", "increase", "china", "market",
    }
    history = [{
        "tokens": {"nvidia", "quarterly", "revenue", "billion", "increase", "china", "shares"},
        "link": "https://example.com/old",
        "title": "old",
    }]
    blocked, reason = bot._topic_duplicate_reason(
        candidate_tokens,
        "https://example.com/new",
        history,
    )
    assert blocked is True
    assert "topic_strict" in reason


def test_topic_duplicate_reason_ignores_different_topics():
    candidate_tokens = {"nvidia", "revenue", "quarterly", "billion", "chip", "market"}
    history = [{
        "tokens": {"anthropic", "claude", "tasks", "desktop", "scheduled", "release"},
        "link": "https://example.com/other",
        "title": "other",
    }]
    blocked, reason = bot._topic_duplicate_reason(
        candidate_tokens,
        "https://example.com/new",
        history,
    )
    assert blocked is False
    assert reason == ""


def test_topic_duplicate_reason_relaxed_blocks_cross_source_same_event(monkeypatch):
    monkeypatch.setattr(bot, "TOPIC_DUPLICATE_RELAXED_ENABLED", True)
    monkeypatch.setattr(bot, "TOPIC_DUPLICATE_RELAXED_MIN_SHARED_TOKENS", 4)
    monkeypatch.setattr(bot, "TOPIC_DUPLICATE_RELAXED_MIN_JACCARD", 0.15)
    candidate_tokens = {
        "openai", "figma", "codex", "integration", "launch", "seamless", "design", "code",
    }
    history = [{
        "tokens": {"openai", "figma", "codex", "integration", "partners", "support", "code"},
        "link": "https://techcrunch.com/same-event",
        "title": "old",
    }]
    blocked, reason = bot._topic_duplicate_reason(
        candidate_tokens,
        "https://openai.com/index/figma-partnership",
        history,
    )
    assert blocked is True
    assert "topic_relaxed_cross_source" in reason


def test_topic_duplicate_reason_anchor_blocks_same_host_similar_slug():
    candidate_tokens = bot._topic_tokens_from_text("Build with Nano Banana 2")
    history = [{
        "tokens": bot._topic_tokens_from_text("Nano Banana 2 is here"),
        "link": "https://blog.google/innovation-and-ai/technology/ai/nano-banana-2/",
        "title": "old",
    }]
    blocked, reason = bot._topic_duplicate_reason(
        candidate_tokens,
        "https://blog.google/innovation-and-ai/technology/developers-tools/build-with-nano-banana-2/",
        history,
    )
    assert blocked is True
    assert "topic_anchor_same_host" in reason
    assert "nano" in reason and "banana" in reason


def test_topic_duplicate_reason_anchor_blocks_cross_source_with_short_titles():
    candidate_tokens = bot._topic_tokens_from_text("Nano Banana 2 is here")
    history = [{
        "tokens": bot._topic_tokens_from_text("Google launches Nano Banana 2 model with faster image generation"),
        "link": "https://techcrunch.com/2026/02/26/google-launches-nano-banana-2-model-with-faster-image-generation/",
        "title": "old",
    }]
    blocked, reason = bot._topic_duplicate_reason(
        candidate_tokens,
        "https://blog.google/innovation-and-ai/technology/ai/nano-banana-2/",
        history,
    )
    assert blocked is True
    assert "topic_anchor_cross_source" in reason


def test_topic_duplicate_hard_block_policy_keeps_cross_source_relaxed_soft():
    assert bot._is_topic_duplicate_hard_block(
        "topic_x_same_author score=0.37 shared=6 link=https://x.com/rohanpaul_ai/status/1 anchors=frontiermath,difficulty,hardest"
    ) is True
    assert bot._is_topic_duplicate_hard_block(
        "topic_official_x_cross_source score=0.43 shared=3 link=https://openai.com/index/openai-to-acquire-promptfoo anchors=openai,promptfoo,acquire"
    ) is True
    assert bot._is_topic_duplicate_hard_block(
        "topic_relaxed_cross_source score=0.18 shared=3 link=https://example.com/old anchors=openai,tool,context"
    ) is False
    assert bot._is_topic_duplicate_hard_block(
        "topic_anchor_cross_source score=0.18 shared=2 link=https://example.com/old anchors=nano,banana"
    ) is False
    assert bot._is_topic_duplicate_hard_block(
        "topic_anchor_cross_source score=0.44 shared=4 link=https://example.com/old anchors=netflix,afflecks,filmmaking,interpositive"
    ) is True
    assert bot._is_topic_duplicate_hard_block(
        "topic_anchor_same_host score=0.21 shared=3 link=https://example.com/old anchors=codex,changelog,openai"
    ) is True
    assert bot._is_topic_duplicate_hard_block(
        "topic_relaxed_same_host score=0.50 shared=14 link=https://example.com/old anchors=anthropic,chain,control,designated,failed"
    ) is True
    assert bot._is_topic_duplicate_hard_block(
        "topic_strict score=0.60 shared=6 link=https://example.com/old"
    ) is True


def test_topic_duplicate_hard_block_policy_keeps_low_confidence_news_site_same_host_soft():
    assert bot._is_topic_duplicate_hard_block(
        "topic_relaxed_same_host score=0.12 shared=3 "
        "link=https://the-decoder.com/anthropic-turns-claude-code-into-a-background-worker-with-local-scheduled-tasks/ "
        "anchors=anthropic,claude,worker"
    ) is False
    assert bot._is_topic_duplicate_hard_block(
        "topic_relaxed_same_host score=0.10 shared=4 "
        "link=https://the-decoder.com/ai-agent-benchmarks-obsess-over-coding-while-ignoring-92-of-the-us-labor-market-study-finds/ "
        "anchors=agent,benchmarks,coding,market"
    ) is False


def test_topic_duplicate_hard_block_policy_keeps_x_same_host_relaxed_hard():
    assert bot._is_topic_duplicate_hard_block(
        "topic_relaxed_same_host score=0.21 shared=5 "
        "link=https://x.com/rohanpaul_ai/status/2030447298745123173 "
        "anchors=hallucinate,openai,paper,status"
    ) is True


def test_topic_duplicate_reason_anchor_blocks_next_day_cross_source_event(monkeypatch):
    monkeypatch.setattr(bot, "TOPIC_DUPLICATE_WINDOW_MINUTES", 360)
    monkeypatch.setattr(bot, "TOPIC_DUPLICATE_ANCHOR_WINDOW_MINUTES", 2880)
    now_ts = 1_800_000_000.0
    candidate_tokens = bot._topic_tokens_from_text(
        "Anthropic has acquired Vercept to enhance Claude computer use capabilities"
    )
    history = [{
        "tokens": bot._topic_tokens_from_text(
            "Anthropic acquires Vercept to enhance Claude computer use capabilities"
        ),
        "link": "https://www.anthropic.com/news/acquires-vercept",
        "title": "old",
        "ts": now_ts - 27 * 3600,
    }]
    blocked, reason = bot._topic_duplicate_reason(
        candidate_tokens,
        "https://the-decoder.com/anthropic-acquires-vercept-to-give-claude-sharper-eyes-for-reading-and-controlling-computer-screens/",
        history,
        now_ts=now_ts,
    )
    assert blocked is True
    assert "topic_anchor_cross_source" in reason
    assert "vercept" in reason


def test_topic_duplicate_reason_anchor_does_not_block_when_too_old(monkeypatch):
    monkeypatch.setattr(bot, "TOPIC_DUPLICATE_WINDOW_MINUTES", 360)
    monkeypatch.setattr(bot, "TOPIC_DUPLICATE_ANCHOR_WINDOW_MINUTES", 2880)
    now_ts = 1_800_000_000.0
    candidate_tokens = bot._topic_tokens_from_text("Anthropic acquires Vercept for Claude")
    history = [{
        "tokens": bot._topic_tokens_from_text("Anthropic acquires Vercept to enhance Claude"),
        "link": "https://www.anthropic.com/news/acquires-vercept",
        "title": "old",
        "ts": now_ts - 80 * 3600,
    }]
    blocked, reason = bot._topic_duplicate_reason(
        candidate_tokens,
        "https://the-decoder.com/anthropic-acquires-vercept-to-give-claude-sharper-eyes-for-reading-and-controlling-computer-screens/",
        history,
        now_ts=now_ts,
    )
    assert blocked is False
    assert reason == ""


def test_topic_duplicate_reason_relaxed_blocks_cross_source_in_anchor_window(monkeypatch):
    monkeypatch.setattr(bot, "TOPIC_DUPLICATE_RELAXED_ENABLED", True)
    monkeypatch.setattr(bot, "TOPIC_DUPLICATE_WINDOW_MINUTES", 60)
    monkeypatch.setattr(bot, "TOPIC_DUPLICATE_ANCHOR_WINDOW_MINUTES", 2880)
    monkeypatch.setattr(bot, "TOPIC_DUPLICATE_RELAXED_MIN_SHARED_TOKENS", 3)
    monkeypatch.setattr(bot, "TOPIC_DUPLICATE_RELAXED_MIN_JACCARD", 0.10)
    now_ts = 1_800_000_000.0
    candidate_tokens = bot._topic_tokens_from_text(
        "Anthropic Pentagon dispute over surveillance policy"
    )
    history = [{
        "tokens": bot._topic_tokens_from_text(
            "OpenAI and Anthropic discuss Pentagon dispute over surveillance guardrails"
        ),
        "link": "https://www.axios.com/2026/03/02/anthropic-openai-pentagon-ai-pr",
        "title": "old",
        "ts": now_ts - 20 * 3600,
    }]
    blocked, reason = bot._topic_duplicate_reason(
        candidate_tokens,
        "https://www.wsj.com/tech/ai/anthropics-feud-with-pentagon-earns-it-fans-amid-the-blowback-f7e2bb83",
        history,
        now_ts=now_ts,
    )
    assert blocked is True
    assert "topic_relaxed_cross_source" in reason


def test_topic_duplicate_reason_relaxed_blocks_same_host_without_anchor_overlap(monkeypatch):
    monkeypatch.setattr(bot, "TOPIC_DUPLICATE_RELAXED_ENABLED", True)
    monkeypatch.setattr(bot, "TOPIC_DUPLICATE_WINDOW_MINUTES", 60)
    monkeypatch.setattr(bot, "TOPIC_DUPLICATE_ANCHOR_WINDOW_MINUTES", 2880)
    monkeypatch.setattr(bot, "TOPIC_DUPLICATE_RELAXED_MIN_SHARED_TOKENS", 3)
    monkeypatch.setattr(bot, "TOPIC_DUPLICATE_RELAXED_MIN_JACCARD", 0.10)
    now_ts = 1_800_000_000.0
    candidate_tokens = bot._topic_tokens_from_text(
        "Anthropic Pentagon fight sparks backlash"
    )
    history = [{
        "tokens": bot._topic_tokens_from_text(
            "Anthropic Pentagon fight draws blowback"
        ),
        "link": "https://www.wsj.com/tech/ai/a12345",
        "title": "old",
        "ts": now_ts - 12 * 3600,
    }]
    blocked, reason = bot._topic_duplicate_reason(
        candidate_tokens,
        "https://www.wsj.com/tech/ai/b67890",
        history,
        now_ts=now_ts,
    )
    assert blocked is True
    assert "topic_relaxed_same_host" in reason


def test_topic_duplicate_reason_relaxed_blocks_with_entity_plus_one_topic_token(monkeypatch):
    monkeypatch.setattr(bot, "TOPIC_DUPLICATE_RELAXED_ENABLED", True)
    monkeypatch.setattr(bot, "TOPIC_DUPLICATE_WINDOW_MINUTES", 60)
    monkeypatch.setattr(bot, "TOPIC_DUPLICATE_ANCHOR_WINDOW_MINUTES", 2880)
    monkeypatch.setattr(bot, "TOPIC_DUPLICATE_RELAXED_MIN_SHARED_TOKENS", 3)
    monkeypatch.setattr(bot, "TOPIC_DUPLICATE_RELAXED_MIN_JACCARD", 0.10)
    now_ts = 1_800_000_000.0
    candidate_tokens = bot._topic_tokens_from_text(
        "Anthropic feud with Pentagon earns fans amid blowback"
    )
    history = [{
        "tokens": bot._topic_tokens_from_text(
            "OpenAI and Anthropic discuss Pentagon dispute over AI policy"
        ),
        "link": "https://www.axios.com/2026/03/02/anthropic-openai-pentagon-ai-pr",
        "title": "old",
        "ts": now_ts - 20 * 3600,
    }]
    blocked, reason = bot._topic_duplicate_reason(
        candidate_tokens,
        "https://www.wsj.com/tech/ai/anthropics-feud-with-pentagon-earns-it-fans-amid-the-blowback-f7e2bb83",
        history,
        now_ts=now_ts,
    )
    assert blocked is True
    assert "topic_relaxed_cross_source" in reason


def test_topic_duplicate_reason_does_not_block_distinct_github_release_tags_same_repo():
    candidate_tokens = {
        "anthropics", "claude", "code", "released", "security", "fixes",
    }
    history = [{
        "tokens": {"anthropics", "claude", "code", "released", "security", "fixes"},
        "link": "https://github.com/anthropics/claude-code/releases/tag/v2.1.59",
        "title": "anthropics/claude-code released v2.1.59",
    }]
    blocked, reason = bot._topic_duplicate_reason(
        candidate_tokens,
        "https://github.com/anthropics/claude-code/releases/tag/v2.1.61",
        history,
    )
    assert blocked is False
    assert reason == ""


def test_topic_duplicate_reason_does_not_block_distinct_codex_changelog_anchors():
    candidate_tokens = bot._topic_tokens_from_text(
        "Introducing GPT-5.4 in Codex with improvements in reasoning and coding"
    )
    history = [{
        "tokens": bot._topic_tokens_from_text("Codex app update and bug fixes"),
        "link": "https://developers.openai.com/codex/changelog/#codex-2026-03-04-app-mdx",
        "title": "old",
    }]
    blocked, reason = bot._topic_duplicate_reason(
        candidate_tokens,
        "https://developers.openai.com/codex/changelog/#codex-2026-03-05-mdx",
        history,
    )
    assert blocked is False
    assert reason == ""


def test_topic_duplicate_reason_relaxed_cross_source_without_shared_entity_not_blocked():
    candidate_tokens = bot._topic_tokens_from_text(
        "Introducing GPT-5.4 with better coding, tool search, and longer context"
    )
    history = [{
        "tokens": bot._topic_tokens_from_text(
            "unsloth updated Qwen3.5-122B-A10B-GGUF with coding context tool improvements"
        ),
        "link": "https://huggingface.co/unsloth/Qwen3.5-122B-A10B-GGUF/tree/7a3f3c9564e60d5c5733b836cd0e07b31b5bde94",
        "title": "old",
    }]
    blocked, reason = bot._topic_duplicate_reason(
        candidate_tokens,
        "https://openai.com/index/introducing-gpt-5-4",
        history,
    )
    assert blocked is False
    assert reason == ""


def test_topic_duplicate_reason_does_not_block_distinct_hf_revisions_same_model():
    candidate_tokens = {
        "qwen", "122b", "fp8", "updated", "weights", "config",
    }
    history = [{
        "tokens": {"qwen", "122b", "fp8", "updated", "weights", "config"},
        "link": "https://huggingface.co/Qwen/Qwen3.5-122B-A10B-FP8/tree/8e32b57f564b5d9d92e544f4de214a0e41e767f8",
        "title": "Qwen model update",
    }]
    blocked, reason = bot._topic_duplicate_reason(
        candidate_tokens,
        "https://huggingface.co/Qwen/Qwen3.5-122B-A10B-FP8/tree/9f12c0f564b5d9d92e544f4de214a0e41e70000",
        history,
    )
    assert blocked is False
    assert reason == ""


def test_topic_duplicate_reason_hf_does_not_block_different_models_same_org():
    candidate_tokens = bot._topic_tokens_from_text(
        "EleutherAI updated affine-checkpoint-transfer: model weights and model files updated"
    )
    history = [{
        "tokens": bot._topic_tokens_from_text(
            "EleutherAI updated deep-ignorance-e2e-strong-filter-adversarial: model weights and model files updated"
        ),
        "link": "https://huggingface.co/EleutherAI/deep-ignorance-e2e-strong-filter-adversarial/tree/97ff81d585316c0f7db16f04891f4e15f0f0d5ef",
        "title": "old",
    }]
    blocked, reason = bot._topic_duplicate_reason(
        candidate_tokens,
        "https://huggingface.co/EleutherAI/affine-checkpoint-transfer/tree/48056ff55c7cace5b185c3f1408f8be4a64c9525",
        history,
    )
    assert blocked is False
    assert reason == ""


def test_topic_duplicate_reason_hf_does_not_block_different_org_models_by_generic_update_tokens():
    candidate_tokens = bot._topic_tokens_from_text(
        "unsloth updated Qwen3.5-122B-A10B-GGUF: model weights and model files updated"
    )
    history = [{
        "tokens": bot._topic_tokens_from_text(
            "EleutherAI updated deep-ignorance-e2e-strong-filter-adversarial: model weights and model files updated"
        ),
        "link": "https://huggingface.co/EleutherAI/deep-ignorance-e2e-strong-filter-adversarial/tree/e699535900fc4ca76adaed3ac69d5ff5a7ca4705",
        "title": "old",
    }]
    blocked, reason = bot._topic_duplicate_reason(
        candidate_tokens,
        "https://huggingface.co/unsloth/Qwen3.5-122B-A10B-GGUF/tree/a97b483a9f8cad9788776aa0112a2c63bf349e9e",
        history,
    )
    assert blocked is False
    assert reason == ""


def test_topic_duplicate_reason_github_cross_repo_release_not_blocked_by_generic_release_tokens():
    candidate_tokens = bot._topic_tokens_from_text(
        "openai-agents-js released v0.5.4 updates"
    )
    history = [{
        "tokens": bot._topic_tokens_from_text(
            "googleapis/go-genai released v1.49.0 updates"
        ),
        "link": "https://github.com/googleapis/go-genai/releases/tag/v1.49.0",
        "title": "old",
    }]
    blocked, reason = bot._topic_duplicate_reason(
        candidate_tokens,
        "https://github.com/openai/openai-agents-js/releases/tag/v0.5.4",
        history,
    )
    assert blocked is False
    assert reason == ""


def test_topic_duplicate_reason_github_release_not_blocked_by_different_repo_commit():
    candidate_tokens = bot._topic_tokens_from_text(
        "anthropics/claude-code released v2.1.69"
    )
    history = [{
        "tokens": bot._topic_tokens_from_text(
            "shanraisshan/claude-code-best-practice added new community prompts"
        ),
        "link": "https://github.com/shanraisshan/claude-code-best-practice/commit/99949d47ddc28b515c67972d3eda3dfecda21f41",
        "title": "old",
    }]
    blocked, reason = bot._topic_duplicate_reason(
        candidate_tokens,
        "https://github.com/anthropics/claude-code/releases/tag/v2.1.69",
        history,
    )
    assert blocked is False
    assert reason == ""


def test_topic_duplicate_reason_github_same_owner_different_repo_not_blocked():
    candidate_tokens = bot._topic_tokens_from_text(
        "googleapis/python-genai released v1.66.0"
    )
    history = [{
        "tokens": bot._topic_tokens_from_text(
            "googleapis/js-genai released v1.44.0"
        ),
        "link": "https://github.com/googleapis/js-genai/releases/tag/v1.44.0",
        "title": "old",
    }]
    blocked, reason = bot._topic_duplicate_reason(
        candidate_tokens,
        "https://github.com/googleapis/python-genai/releases/tag/v1.66.0",
        history,
    )
    assert blocked is False
    assert reason == ""


def test_topic_duplicate_reason_github_release_not_blocked_by_non_github_history():
    candidate_tokens = bot._topic_tokens_from_text(
        "openai/openai-go released v3.25.0 with responses API updates"
    )
    history = [{
        "tokens": bot._topic_tokens_from_text(
            "OpenAI GPT-5.3 system card and responses API details"
        ),
        "link": "https://openai.com/index/gpt-5-3-instant-system-card",
        "title": "old",
    }]
    blocked, reason = bot._topic_duplicate_reason(
        candidate_tokens,
        "https://github.com/openai/openai-go/releases/tag/v3.25.0",
        history,
    )
    assert blocked is False
    assert reason == ""


def test_topic_money_tokens_normalize_billion_and_trillion_suffixes():
    tokens = bot._topic_money_tokens(
        "OpenAI raised $110B while valuation reached 110 billion, another report says 110 - billion, and TAM is 1.2 trillion."
    )
    assert "amtb110" in tokens
    assert "amtb1200" in tokens


def test_topic_tokens_from_text_applies_alias_normalization():
    tokens = bot._topic_tokens_from_text(
        "Openais raises funding while Amazon invested and later funds were deployed."
    )
    assert "openai" in tokens
    assert "raise" in tokens
    assert "invest" in tokens
    assert "fund" in tokens
    assert "openais" not in tokens
    assert "raises" not in tokens
    assert "invested" not in tokens
    assert "funds" not in tokens


def test_topic_anchor_tokens_from_link_includes_entity_from_host():
    tokens = bot._topic_anchor_tokens_from_link(
        "https://openai.com/index/gpt-5-3-instant-system-card"
    )
    assert "openai" in tokens
    assert "gpt" in tokens
    assert "instant" in tokens


def test_topic_anchor_tokens_from_x_status_skip_user_and_status_tokens():
    tokens = bot._topic_anchor_tokens_from_link(
        "https://x.com/rohanpaul_ai/status/2029161433519567175"
    )
    assert "status" not in tokens
    assert "rohanpaul" not in tokens


def test_topic_anchor_tokens_hf_revision_include_model_not_owner_or_tree():
    tokens = bot._topic_anchor_tokens_from_link(
        "https://huggingface.co/EleutherAI/affine-checkpoint-transfer/tree/48056ff55c7cace5b185c3f1408f8be4a64c9525"
    )
    assert "affine" in tokens
    assert "checkpoint" in tokens
    assert "transfer" in tokens
    assert "eleutherai" not in tokens
    assert "tree" not in tokens
    assert "huggingface" not in tokens


def test_is_distinct_hf_models_same_org_true_for_different_model_slugs():
    assert bot._is_distinct_hf_models_same_org(
        "https://huggingface.co/EleutherAI/affine-checkpoint-transfer/tree/48056ff55c7cace5b185c3f1408f8be4a64c9525",
        "https://huggingface.co/EleutherAI/deep-ignorance-e2e-strong-filter-adversarial/tree/97ff81d585316c0f7db16f04891f4e15f0f0d5ef",
    ) is True


def test_topic_duplicate_reason_does_not_block_x_posts_only_by_user_status_anchor():
    candidate_tokens = {"bytedance", "cuda", "compiler", "kernel", "optimization"}
    history = [{
        "tokens": {"delivery", "routing", "constraints", "logistics", "vrp"},
        "link": "https://x.com/rohanpaul_ai/status/2028683476703027477",
        "title": "old",
    }]
    blocked, reason = bot._topic_duplicate_reason(
        candidate_tokens,
        "https://x.com/rohanpaul_ai/status/2029161433519567175",
        history,
    )
    assert blocked is False
    assert reason == ""


def test_topic_duplicate_reason_blocks_same_author_x_recap():
    history = [{
        "tokens": bot._topic_tokens_from_text(
            "GPT-5.4 Pro achieved a record on FrontierMath by solving the first three difficulty levels and the hardest Tier 4 benchmark problems"
        ),
        "link": "https://x.com/rohanpaul_ai/status/2029660168074801522",
        "title": "old",
        "ts": 1_800_000_000.0,
    }]
    candidate_tokens = bot._topic_tokens_from_text(
        "Rohan Paul reports that GPT-5.4 Pro achieved a record on FrontierMath with the hardest Tier 4 difficulty benchmark problems"
    )
    blocked, reason = bot._topic_duplicate_reason(
        candidate_tokens,
        "https://x.com/rohanpaul_ai/status/2029673349853630490",
        history,
        now_ts=1_800_000_000.0 + 1800,
    )
    assert blocked is True
    assert "topic_x_same_author" in reason
    assert "frontiermath" in reason


def test_topic_duplicate_reason_keeps_same_author_x_fresh_distinct_news():
    history = [{
        "tokens": bot._topic_tokens_from_text(
            "GPT-5.4 Pro achieved a record on FrontierMath with strong Tier 4 benchmark results"
        ),
        "link": "https://x.com/rohanpaul_ai/status/2029660168074801522",
        "title": "old",
        "ts": 1_800_000_000.0,
    }]
    candidate_tokens = bot._topic_tokens_from_text(
        "Meta hires Ruoming Pang from Apple to lead its superintelligence efforts"
    )
    blocked, reason = bot._topic_duplicate_reason(
        candidate_tokens,
        "https://x.com/rohanpaul_ai/status/2029673349853630490",
        history,
        now_ts=1_800_000_000.0 + 1800,
    )
    assert blocked is False
    assert reason == ""


def test_topic_duplicate_reason_blocks_official_site_then_official_x_minimal_recap():
    history = [{
        "tokens": bot._topic_tokens_from_text("OpenAI to acquire Promptfoo.")
        | bot._topic_anchor_tokens_from_link("https://openai.com/index/openai-to-acquire-promptfoo"),
        "link": "https://openai.com/index/openai-to-acquire-promptfoo",
        "title": "OpenAI to acquire Promptfoo.",
        "ts": 1_800_000_000.0,
    }]
    candidate_tokens = bot._topic_tokens_from_text("We're acquiring Promptfoo.")
    blocked, reason = bot._topic_duplicate_reason(
        candidate_tokens,
        "https://x.com/OpenAI/status/2031052793835106753",
        history,
        now_ts=1_800_000_000.0 + 60,
    )
    assert blocked is True
    assert "topic_official_x_cross_source" in reason
    assert "promptfoo" in reason


def test_topic_duplicate_reason_keeps_official_x_distinct_event_same_actor():
    history = [{
        "tokens": bot._topic_tokens_from_text("OpenAI to acquire Promptfoo.")
        | bot._topic_anchor_tokens_from_link("https://openai.com/index/openai-to-acquire-promptfoo"),
        "link": "https://openai.com/index/openai-to-acquire-promptfoo",
        "title": "OpenAI to acquire Promptfoo.",
        "ts": 1_800_000_000.0,
    }]
    candidate_tokens = bot._topic_tokens_from_text("We're shipping GPT-5.4 to the API.")
    blocked, reason = bot._topic_duplicate_reason(
        candidate_tokens,
        "https://x.com/OpenAI/status/2031052793835106753",
        history,
        now_ts=1_800_000_000.0 + 60,
    )
    assert blocked is False
    assert reason == ""


def test_topic_duplicate_reason_blocks_official_site_then_external_news_recap():
    history = [{
        "tokens": bot._topic_tokens_from_text("OpenAI security acquisition.")
        | bot._topic_anchor_tokens_from_link("https://openai.com/index/openai-to-acquire-promptfoo"),
        "link": "https://openai.com/index/openai-to-acquire-promptfoo",
        "title": "OpenAI security acquisition.",
        "ts": 1_800_000_000.0,
    }]
    candidate_tokens = bot._topic_tokens_from_text(
        "OpenAI plans an enterprise security platform acquisition for Promptfoo."
    )
    blocked, reason = bot._topic_duplicate_reason(
        candidate_tokens,
        "https://the-decoder.com/openai-plans-to-acquire-promptfoo-and-bake-ai-security-testing-directly-into-its-frontier-enterprise-platform/",
        history,
        now_ts=1_800_000_000.0 + 3600,
    )
    assert blocked is True
    assert "topic_official_site_cross_source" in reason
    assert "promptfoo" in reason


def test_topic_duplicate_reason_keeps_external_news_distinct_from_old_official_post():
    history = [{
        "tokens": bot._topic_tokens_from_text("OpenAI security acquisition.")
        | bot._topic_anchor_tokens_from_link("https://openai.com/index/openai-to-acquire-promptfoo"),
        "link": "https://openai.com/index/openai-to-acquire-promptfoo",
        "title": "OpenAI security acquisition.",
        "ts": 1_800_000_000.0,
    }]
    candidate_tokens = bot._topic_tokens_from_text(
        "OpenAI releases GPT-5.4 API improvements for enterprise coding teams."
    )
    blocked, reason = bot._topic_duplicate_reason(
        candidate_tokens,
        "https://the-decoder.com/openai-updates-gpt-5-4-for-enterprise-coding/",
        history,
        now_ts=1_800_000_000.0 + 3600,
    )
    assert blocked is False
    assert reason == ""


def test_merge_topic_history_row_upgrades_same_link_with_published_oneliner():
    history = [
        {
            "tokens": bot._topic_tokens_from_text("OpenAI acquires Promptfoo."),
            "link": "https://openai.com/index/openai-to-acquire-promptfoo",
            "title": "OpenAI acquires Promptfoo.",
            "ts": 100.0,
        }
    ]
    bot._merge_topic_history_row(
        history,
        tokens=bot._topic_tokens_from_text(
            "OpenAI acquires Promptfoo to bring enterprise AI security testing into its platform."
        ),
        link="https://openai.com/index/openai-to-acquire-promptfoo",
        title="OpenAI acquires Promptfoo to bring enterprise AI security testing into its platform.",
        ts=120.0,
    )
    assert len(history) == 1
    assert "enterprise" in history[0]["tokens"]
    assert "security" in history[0]["tokens"]
    assert history[0]["ts"] == 120.0


def test_topic_duplicate_reason_blocks_system_card_then_decoder_recap():
    history_item = bot.RssItem(
        title="GPT-5.3 Instant System Card",
        link="https://openai.com/index/gpt-5-3-instant-system-card",
        pub_date="2026-03-03T10:00:00+00:00",
        description="Safety and evaluation details.",
        dedupe_key="h1",
        callback_key="c1",
    )
    candidate_item = bot.RssItem(
        title="OpenAI releases GPT-5.3 Instant for smoother everyday conversations and better search",
        link="https://the-decoder.com/openai-releases-gpt-5-3-instant-for-smoother-everyday-conversations-and-better-search/",
        pub_date="2026-03-03T19:10:05+00:00",
        description="The article says the model responds more naturally and hallucinates less in search.",
        dedupe_key="h2",
        callback_key="c2",
    )
    history = [{
        "tokens": bot._topic_tokens_for_item(history_item) | bot._topic_anchor_tokens_from_link(history_item.link),
        "link": history_item.link,
        "title": history_item.title,
        "ts": 0.0,
    }]
    blocked, reason = bot._topic_duplicate_reason(
        bot._topic_tokens_for_item(candidate_item),
        candidate_item.link,
        history,
    )
    assert blocked is True
    assert "topic_relaxed_cross_source" in reason
    assert "openai" in reason


def test_topic_duplicate_reason_blocks_openai_110b_cross_source_even_without_relaxed(monkeypatch):
    monkeypatch.setattr(bot, "TOPIC_DUPLICATE_RELAXED_ENABLED", False)
    candidate_tokens = bot._topic_tokens_from_text(
        "OpenAI has announced a record $110 billion financing round, with Amazon investing up to $50 billion, "
        "while its pre-money valuation rises to $730 billion, amid a projected cash burn of $665 billion by 2030."
    )
    history = [{
        "tokens": bot._topic_tokens_from_text(
            "OpenAI raises $110B in funding round led by Amazon as valuation reaches $730B"
        ),
        "link": "https://techcrunch.com/2026/02/27/openai-raises-110b-in-funding-round-led-by-amazon-as-valuation-reaches-730b/",
        "title": "OpenAI raises $110B in funding round led by Amazon as valuation reaches $730B",
    }]
    blocked, reason = bot._topic_duplicate_reason(
        candidate_tokens,
        "https://the-decoder.com/markets/ai-finance-note/",
        history,
    )
    assert blocked is True
    assert "topic_money_cross_source" in reason
    assert "amtb110" in reason
    assert "openai" in reason
    assert "raise" in reason


def test_find_topic_redirect_post_url_matches_recent_related_post():
    now_ts = 1_800_000_000.0
    item = bot.RssItem(
        title="Amazon invests $50B in OpenAI after the $110B funding round",
        link="https://example.com/markets/openai-amazon-50b-investment",
        pub_date="2026-02-27T15:00:00+00:00",
        description="Investment reshapes AI race",
        dedupe_key="d1",
        callback_key="c1",
    )
    history = [
        {
            "chat_id": -1007770001,
            "one_liner": "OpenAI raised $110 billion, including $50 billion from Amazon and $30 billion each from Nvidia and SoftBank.",
            "link": "https://example.com/funding/openai-110b-round",
            "post_url": "https://t.me/feedrelay/1201",
            "published_at": now_ts - 3600,
        },
        {
            "chat_id": -1008880002,
            "one_liner": "OpenAI raised $110 billion including Amazon participation.",
            "link": "https://example.com/funding/openai-110b-round-alt",
            "post_url": "https://t.me/other/91",
            "published_at": now_ts - 3500,
        },
    ]
    redirect_url, reason = bot._find_topic_redirect_post_url(
        item,
        history,
        -1007770001,
        now_ts=now_ts,
    )
    assert redirect_url == "https://t.me/feedrelay/1201"
    assert "redirect_" in reason


def test_find_topic_redirect_post_url_skips_too_old_history(monkeypatch):
    monkeypatch.setattr(bot, "POST_REDIRECT_WINDOW_HOURS", 24)
    now_ts = 1_800_000_000.0
    item = bot.RssItem(
        title="Anthropic acquires Vercept for Claude computer use",
        link="https://example.com/news/anthropic-vercept",
        pub_date="2026-02-27T16:00:00+00:00",
        description="Acquisition update",
        dedupe_key="d2",
        callback_key="c2",
    )
    history = [
        {
            "chat_id": -1007770001,
            "one_liner": "Anthropic acquired Vercept to improve Claude computer use.",
            "link": "https://example.com/news/anthropic-acquires-vercept",
            "post_url": "https://t.me/feedrelay/1100",
            "published_at": now_ts - (40 * 3600),
        },
    ]
    redirect_url, reason = bot._find_topic_redirect_post_url(
        item,
        history,
        -1007770001,
        now_ts=now_ts,
    )
    assert redirect_url == ""
    assert reason == ""


def test_find_topic_redirect_post_url_skips_generic_overlap_without_entity_signal():
    now_ts = 1_800_000_000.0
    item = bot.RssItem(
        title="Platform launches new enterprise update for teams",
        link="https://example.com/news/platform-enterprise-update-teams",
        pub_date="2026-02-27T16:00:00+00:00",
        description="Update for teams and enterprise workflow",
        dedupe_key="d3",
        callback_key="c3",
    )
    history = [
        {
            "chat_id": -1007770001,
            "one_liner": "Company released a new update for enterprise teams and workflow tools.",
            "link": "https://another.example.com/blog/new-enterprise-update-workflow-teams",
            "post_url": "https://t.me/feedrelay/1199",
            "published_at": now_ts - 2400,
        },
    ]
    redirect_url, reason = bot._find_topic_redirect_post_url(
        item,
        history,
        -1007770001,
        now_ts=now_ts,
    )
    assert redirect_url == ""
    assert reason == ""


def test_preview_probe_urls_for_hf_tree_contains_model_root():
    item = bot.RssItem(
        title="Qwen updated model",
        link="https://huggingface.co/Qwen/Qwen3.5-122B-A10B-FP8/tree/8e32b57f564b5d9d92e544f4de214a0e41e767f8",
        pub_date="2026-02-27T00:00:00Z",
        description="desc",
        dedupe_key="hf:qwen/qwen3.5-122b-a10b-fp8:8e32b57f",
        callback_key="c_test_hf",
        feed_url="hf:Qwen",
    )
    urls = bot._preview_probe_urls_for_item(item)
    assert urls[0] == item.link
    assert "https://huggingface.co/Qwen/Qwen3.5-122B-A10B-FP8" in urls
