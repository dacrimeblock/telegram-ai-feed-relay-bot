import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace

import bot
from huggingface_papers import HFPaper


class DummyMessage:
    def __init__(self, chat_id=555):
        self.chat_id = chat_id
        self.texts = []

    async def reply_text(self, text, **kwargs):
        self.texts.append((text, kwargs))


class DummyUpdate:
    def __init__(self, user_id=777, chat_id=555):
        self.message = DummyMessage(chat_id=chat_id)
        self.effective_chat = SimpleNamespace(id=chat_id)
        self.effective_user = SimpleNamespace(id=user_id)


class DummyContext:
    def __init__(self):
        self.bot = SimpleNamespace()


def test_cmd_lasthug_sends_en_and_ru_posts(monkeypatch):
    sent = []

    async def fake_run_blocking(func, /, *args, **kwargs):
        return func(*args, **kwargs)

    papers = [
        HFPaper(
            paper_id="2602.11111",
            title="SpargeAttention2: Trainable Sparse Attention",
            summary="Many training-free sparse attention methods are effective for accelerating diffusion models.",
            url="https://huggingface.co/papers/2602.11111",
            date="2026-02-22",
            upvotes=10,
        ),
        HFPaper(
            paper_id="2602.22222",
            title="Arcee Trinity Large Technical Report",
            summary="We present the technical report for Arcee Trinity Large, a sparse Mixture-of-Experts model with practical production behavior and stable inference characteristics across long workloads.",
            url="https://huggingface.co/papers/2602.22222",
            date="2026-02-22",
            upvotes=11,
        ),
        HFPaper(
            paper_id="2602.11111",
            title="SpargeAttention2: Trainable Sparse Attention",
            summary="Many training-free sparse attention methods are effective for accelerating diffusion models.",
            url="https://huggingface.co/papers/2602.11111",
            date="2026-02-22",
            upvotes=10,
        ),
    ]

    async def fake_send_digest_text_html(context, chat_id, text, max_len=4090):
        sent.append((chat_id, text))

    monkeypatch.setattr(bot, "_is_admin", lambda _uid: True)
    monkeypatch.setattr(bot, "_run_blocking", fake_run_blocking)
    monkeypatch.setattr(bot, "fetch_recent_papers", lambda *args, **kwargs: papers)
    monkeypatch.setattr(
        bot,
        "translate_hf_summary_and_effect_ru_strict",
        lambda title, summary: (f"RU {summary}", "RU practical effect for teams."),
    )
    monkeypatch.setattr(bot, "_translate_ru_strict_with_retry", lambda txt: asyncio.sleep(0, result=f"RU {txt}"))
    monkeypatch.setattr(bot, "_send_digest_text_html", fake_send_digest_text_html)

    update = DummyUpdate()
    context = DummyContext()

    asyncio.run(bot.cmd_lasthug(update, context))

    assert len(sent) == 2
    en_text = sent[0][1]
    ru_text = sent[1][1]
    assert '<tg-emoji emoji-id="5379679518740978720">🔬</tg-emoji> <b>Latest HF Papers</b>' in en_text
    assert '<b>SpargeAttention2: Trainable Sparse Attention</b>' in en_text
    assert '<a href="https://huggingface.co/papers/2602.11111">link</a>' in en_text
    assert en_text.count("https://huggingface.co/papers/2602.11111") == 1
    assert "\n\nPractical AI paper signals from HuggingFace: agents, reasoning, efficiency, production OSS.\n\n▪️" in en_text
    assert "↳ Practical effect: " in en_text
    assert "@aireleases • @feedrelay" in en_text
    assert "..." not in en_text
    assert "…" not in en_text
    assert "<b>SpargeAttention2: Trainable Sparse Attention</b>" in ru_text
    assert "<a href=\"https://huggingface.co/papers/2602.11111\">ссылка</a>" in ru_text
    assert ru_text.count("https://huggingface.co/papers/2602.11111") == 1
    assert "↳ Практический эффект: " in ru_text
    assert "@aireleases • @feedrelayru" in ru_text


def test_job_hf_papers_moderation_sends_only_on_configured_weekday(monkeypatch):
    sent = []
    marked = []
    runtime = {"last": 0.0}

    class FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            # Wednesday
            base = datetime(2026, 2, 25, 13, 0, 0, tzinfo=timezone.utc)
            if tz is not None:
                return base.astimezone(tz)
            return base

    async def fake_run_blocking(func, /, *args, **kwargs):
        return func(*args, **kwargs)

    picks = [
        (
            "Agents",
            HFPaper(
                paper_id="repeat-paper",
                title="Already Seen HF Paper",
                summary="A native GUI agent model for practical multi-platform workflows.",
                url="https://huggingface.co/papers/repeat-paper",
                date="2026-02-25",
                upvotes=30,
            ),
        ),
        (
            "Agents",
            HFPaper(
                paper_id="2602.33333",
                title="Mobile-Agent-v3.5",
                summary="A native GUI agent model for practical multi-platform workflows.",
                url="https://huggingface.co/papers/2602.33333",
                date="2026-02-25",
                upvotes=20,
            ),
        )
    ]

    async def fake_send_digest_text_html(context, chat_id, text, max_len=4090):
        sent.append((chat_id, text))

    monkeypatch.setattr(bot, "datetime", FixedDateTime)
    monkeypatch.setattr(bot, "_run_blocking", fake_run_blocking)
    monkeypatch.setattr(bot, "HF_PAPERS_MODERATION_ENABLED", True)
    monkeypatch.setattr(bot, "HF_PAPERS_MODERATION_CHAT_ID", "-100777")
    monkeypatch.setattr(bot, "HF_PAPERS_MODERATION_WEEKDAY_MSK", 2)
    monkeypatch.setattr(bot, "HF_PAPERS_MODERATION_REPEAT_WINDOW_DAYS", 28)
    monkeypatch.setattr(bot, "select_papers_to_watch", lambda *args, **kwargs: picks)
    monkeypatch.setattr(bot, "get_hf_watch_seen_since", lambda *_args, **_kwargs: {"repeat-paper"})
    monkeypatch.setattr(bot, "mark_hf_watch_seen", lambda ids, ts=None: marked.extend(ids) or len(ids))
    monkeypatch.setattr(
        bot,
        "translate_hf_summary_and_effect_ru_strict",
        lambda title, summary: (f"RU {summary}", "RU practical effect for teams."),
    )
    monkeypatch.setattr(bot, "_translate_ru_strict_with_retry", lambda txt: asyncio.sleep(0, result=f"RU {txt}"))
    monkeypatch.setattr(bot, "_send_digest_text_html", fake_send_digest_text_html)
    monkeypatch.setattr(bot, "get_runtime_state", lambda *_args, **_kwargs: runtime["last"])

    def fake_set_runtime_state(_key, val):
        runtime["last"] = float(val)

    monkeypatch.setattr(bot, "set_runtime_state", fake_set_runtime_state)

    context = DummyContext()

    asyncio.run(bot.job_hf_papers_moderation(context))

    assert len(sent) == 2
    assert sent[0][0] == -100777
    assert "Papers to Watch (" in sent[0][1]
    assert "<b>Agents</b>" in sent[0][1]
    assert "Already Seen HF Paper" not in sent[0][1]
    assert "Mobile-Agent-v3.5" in sent[0][1]
    assert "Practical effect:" in sent[0][1]
    assert "Практический эффект:" in sent[1][1]
    assert marked == ["2602.33333"]
    assert runtime["last"] > 0

    # second run same day should skip
    asyncio.run(bot.job_hf_papers_moderation(context))
    assert len(sent) == 2


def test_cmd_papers_watch_sends_en_and_ru_formatted(monkeypatch):
    sent = []

    async def fake_run_blocking(func, /, *args, **kwargs):
        return func(*args, **kwargs)

    picks = [
        (
            "Agents",
            HFPaper(
                paper_id="2602.44444",
                title="Mobile-Agent-v3.5",
                summary="A native GUI agent model for practical multi-platform workflows without heavy setup.",
                url="https://huggingface.co/papers/2602.44444",
                date="2026-02-22",
                upvotes=32,
            ),
        ),
        (
            "Agents",
            HFPaper(
                paper_id="2602.44445",
                title="AgentOps Memory Router",
                summary="A memory routing approach for agent workflows with better long-running task stability.",
                url="https://huggingface.co/papers/2602.44445",
                date="2026-02-22",
                upvotes=24,
            ),
        ),
        (
            "Efficiency",
            HFPaper(
                paper_id="2602.55555",
                title="SpargeAttention2",
                summary="Trainable sparse attention with hybrid masking for faster diffusion inference and stable quality.",
                url="https://huggingface.co/papers/2602.55555",
                date="2026-02-22",
                upvotes=41,
            ),
        ),
    ]

    async def fake_send_digest_text_html(context, chat_id, text, max_len=4090):
        sent.append((chat_id, text))

    monkeypatch.setattr(bot, "_is_admin", lambda _uid: True)
    monkeypatch.setattr(bot, "_run_blocking", fake_run_blocking)
    monkeypatch.setattr(bot, "select_papers_to_watch", lambda *args, **kwargs: picks)
    monkeypatch.setattr(
        bot,
        "translate_hf_summary_and_effect_ru_strict",
        lambda title, summary: (f"RU {summary}", "RU practical effect for teams."),
    )
    monkeypatch.setattr(bot, "_translate_ru_strict_with_retry", lambda txt: asyncio.sleep(0, result=f"RU {txt}"))
    monkeypatch.setattr(bot, "_send_digest_text_html", fake_send_digest_text_html)

    update = DummyUpdate()
    context = DummyContext()
    asyncio.run(bot.cmd_papers_watch(update, context))

    assert len(sent) == 2
    en_text = sent[0][1]
    ru_text = sent[1][1]

    assert '<tg-emoji emoji-id="5379679518740978720">🔬</tg-emoji> <b>Papers to Watch (' in en_text
    assert "\n\nHigh-signal HuggingFace papers with practical impact for product and engineering teams.\n\n<b>Agents</b>" in en_text
    assert "<b>Agents</b>" in en_text
    assert "🧠 Agents" not in en_text
    assert '<a href="https://huggingface.co/papers/2602.44444">link</a>' in en_text
    assert "\n\n<b>Agents</b>" in en_text
    assert "↳ Practical effect: " in en_text
    assert "↳ Practical effect: Useful for product teams building agent workflows and automation assistants.\n\n▪️ <b>AgentOps Memory Router</b>" in en_text
    assert "..." not in en_text
    assert "…" not in en_text

    assert "<b>Агенты</b>" in ru_text
    assert "<b>Mobile-Agent-v3.5</b>" in ru_text
    assert "↳ Практический эффект: RU practical effect for teams.\n\n▪️ <b>AgentOps Memory Router</b>" in ru_text
    assert '<a href="https://huggingface.co/papers/2602.55555">ссылка</a>' in ru_text
    assert "↳ Практический эффект: " in ru_text


def test_compact_hf_summary_avoids_fragmented_trailing_text():
    src = (
        "We present GLM-5, a next-generation foundation model designed to transition the "
        "paradigm of vibe coding into robust agentic engineering workflows for real products "
        "with practical deployment guidance and reliable tool-use behavior."
    )

    out = bot._compact_hf_summary(src, 120)

    assert out.endswith((".", "!", "?"))
    assert "..." not in out
    assert "…" not in out
    assert not out.rstrip(".").endswith((" and", " or", " with", " for", " to", " of", " in"))


def test_normalize_hf_en_third_person_rewrites_we_present():
    src = "We present GLM-5, a next-generation foundation model for robust agentic engineering."
    out = bot._normalize_hf_en_third_person(src)
    assert out.startswith("The paper presents")


def test_build_hf_ru_item_fallback_keeps_title_and_cleans_intro(monkeypatch):
    async def fake_run_blocking(func, /, *args, **kwargs):
        if func is bot.translate_hf_summary_and_effect_ru_strict:
            raise RuntimeError("primary adaptation failed")
        return func(*args, **kwargs)

    monkeypatch.setattr(bot, "_run_blocking", fake_run_blocking)
    monkeypatch.setattr(
        bot,
        "_translate_ru_strict_with_retry",
        lambda txt: asyncio.sleep(
            0,
            result=(
                "В статье предложен метод, который снижает стоимость исследования действий."
                if "cost-aware strategy" in txt
                else "В статье описано, как это применить в продуктовых пайплайнах."
            ),
        ),
    )

    title_ru, summary_ru, effect_ru = asyncio.run(
        bot._build_hf_ru_item(
            "Calibrate-Then-Act: Cost-Aware Exploration in LLM Agents",
            "The paper proposes a cost-aware strategy for LLM agents.",
            "Useful for product teams building agent workflows and automation assistants.",
        )
    )

    assert title_ru.startswith("Calibrate-Then-Act")
    assert not summary_ru.lower().startswith("в статье")
    assert summary_ru.endswith(".")
    assert not effect_ru.lower().startswith("в статье")
    assert effect_ru.endswith(".")
