# -*- coding: utf-8 -*-

import re

import llm
import llm_oneliner
import pytest


def test_strip_social_prefix_removes_repeated_rt_chain():
    text = "RT by @steipete: RT by @steipete: OpenAI ships Codex Security with malware analysis."
    assert llm._strip_social_prefix(text).startswith("OpenAI ships Codex Security")


def test_generate_oneliner_fallback_uses_clean_title(monkeypatch):
    monkeypatch.setattr(llm, "OPENAI_API_KEY", "")
    title = "RT by @steipete: RT by @steipete: OpenAI is rebranding Aardvark as Codex Security."
    out = llm.generate_oneliner(title, "https://example.com", "", "")
    assert not out.lower().startswith("rt by @")
    assert out.startswith("OpenAI is rebranding Aardvark as Codex Security.")


def test_generate_oneliner_fallback_strips_x_reply_prefix(monkeypatch):
    monkeypatch.setattr(llm, "OPENAI_API_KEY", "")
    title = "R to @emollick: There was a two year long steady growth period from GPT-4 to o3."
    out = llm.generate_oneliner(title, "https://nitter.net/emollick/status/2028712251796967464#m", "", "")
    assert not out.lower().startswith("r to @")
    assert out.startswith("There was a two year long steady growth period")


def test_generate_oneliner_reddit_without_page_text_uses_title(monkeypatch):
    class _DummyResp:
        class _Choice:
            class _Message:
                content = "A Reddit user built a cozy office for an AI agent with real-time status and cron jobs."

            message = _Message()

        choices = [_Choice()]

    class _DummyCompletions:
        @staticmethod
        def create(**kwargs):
            return _DummyResp()

    class _DummyChat:
        completions = _DummyCompletions()

    class _DummyClient:
        def __init__(self, api_key):
            self.chat = _DummyChat()

    monkeypatch.setattr(llm, "OPENAI_API_KEY", "x")
    monkeypatch.setattr(llm, "OpenAI", _DummyClient)
    title = "GPT 5.3 Codex Tops Agentic Coding, surpasses Opus 4.6 model"
    desc = (
        "Codex 5.3 TOPS AGENTIC CODING Codex 5.3 surpasses Opus 4.6 to top agentic coding. "
        "It's overall global average score lags behind Opus 4.6 which is the current leader."
    )
    out = llm.generate_oneliner(
        title,
        "https://old.reddit.com/r/singularity/comments/1reqry1/gpt_53_codex_tops_agentic_coding_surpasses_opus/",
        desc,
        "",
    )
    assert out == "A Reddit user built a cozy office for an AI agent with real-time status and cron jobs."


def test_generate_oneliner_reddit_without_page_text_forces_reddit_author(monkeypatch):
    class _DummyResp:
        class _Choice:
            class _Message:
                content = "A new office designed for an AI agent features real-time status updates and cron jobs."

            message = _Message()

        choices = [_Choice()]

    class _DummyCompletions:
        @staticmethod
        def create(**kwargs):
            return _DummyResp()

    class _DummyChat:
        completions = _DummyCompletions()

    class _DummyClient:
        def __init__(self, api_key):
            self.chat = _DummyChat()

    monkeypatch.setattr(llm, "OPENAI_API_KEY", "x")
    monkeypatch.setattr(llm, "OpenAI", _DummyClient)
    title = "I built a cozy office for my AI agent — it shows real-time status, cron jobs, and has a pet dog 🐕"
    out = llm.generate_oneliner(
        title,
        "https://old.reddit.com/r/openclaw/comments/1rdwfrc/i_built_a_cozy_office_for_my_ai_agent_it_shows/",
        "",
        "",
    )
    assert "reddit user" in out.lower()
    assert out.lower().startswith("a reddit user")


def test_generate_oneliner_reddit_humanizes_stiff_phrasing(monkeypatch):
    class _DummyResp:
        class _Choice:
            class _Message:
                content = "A Reddit user reported creating an office setup that displays real-time status and includes a pet dog."

            message = _Message()

        choices = [_Choice()]

    class _DummyCompletions:
        @staticmethod
        def create(**kwargs):
            return _DummyResp()

    class _DummyChat:
        completions = _DummyCompletions()

    class _DummyClient:
        def __init__(self, api_key):
            self.chat = _DummyChat()

    monkeypatch.setattr(llm, "OPENAI_API_KEY", "x")
    monkeypatch.setattr(llm, "OpenAI", _DummyClient)
    out = llm.generate_oneliner(
        "I built a cozy office for my AI agent",
        "https://old.reddit.com/r/openclaw/comments/1rdwfrc/i_built_a_cozy_office_for_my_ai_agent_it_shows/",
        "",
        "",
    )
    assert "reported creating" not in out.lower()
    assert "shows real-time status" in out.lower()
    assert "and even has a pet dog" in out.lower()


def test_generate_oneliner_reddit_without_page_text_heuristic_when_no_key(monkeypatch):
    monkeypatch.setattr(llm, "OPENAI_API_KEY", "")
    title = "I built a cozy office for my AI agent — it shows real-time status, cron jobs, and has a pet dog 🐕"
    out = llm.generate_oneliner(
        title,
        "https://old.reddit.com/r/openclaw/comments/1rdwfrc/i_built_a_cozy_office_for_my_ai_agent_it_shows/",
        "",
        "",
    )
    assert out.startswith("A Reddit user built a cozy office")
    assert "🐕" not in out
    assert not re.search(r"\bI\b", out, flags=re.I)


def test_generate_oneliner_reddit_without_page_text_uses_description_context_when_no_key(monkeypatch):
    monkeypatch.setattr(llm, "OPENAI_API_KEY", "")
    title = "I built a cozy office for my AI agent"
    desc = (
        "I've been running OpenClaw as my personal AI assistant for a while. "
        "The interface shows real-time status and cron jobs."
    )
    out = llm.generate_oneliner(
        title,
        "https://old.reddit.com/r/openclaw/comments/1rdwfrc/i_built_a_cozy_office_for_my_ai_agent_it_shows/",
        desc,
        "",
    )
    assert out.lower().startswith("a reddit user")
    assert "OpenClaw" in out
    assert "real-time" in out.lower()


def test_generate_oneliner_cleans_social_prefix_from_llm_output(monkeypatch):
    class _DummyResp:
        class _Choice:
            class _Message:
                content = "RT by @steipete: OpenAI adds Codex Security with malware analysis."

            message = _Message()

        choices = [_Choice()]

    class _DummyCompletions:
        @staticmethod
        def create(**kwargs):
            return _DummyResp()

    class _DummyChat:
        completions = _DummyCompletions()

    class _DummyClient:
        def __init__(self, api_key):
            self.chat = _DummyChat()

    monkeypatch.setattr(llm, "OPENAI_API_KEY", "x")
    monkeypatch.setattr(llm, "OpenAI", _DummyClient)

    out = llm.generate_oneliner("RT by @x: title", "https://example.com", "", "")
    assert out == "OpenAI adds Codex Security with malware analysis."


def test_strip_inline_calendar_dates_en_and_ru():
    en = "OpenClaw released version 2026.2.22 on February 23, 2026 with Mistral support."
    ru = "OpenClaw выпустила версию 2026.2.22 23 февраля 2026 года с поддержкой Mistral."
    out_en = llm._strip_inline_calendar_dates(en)
    out_ru = llm._strip_inline_calendar_dates(ru)
    assert "February 23, 2026" not in out_en
    assert "23 февраля 2026 года" not in out_ru
    assert "2026.2.22" in out_en
    assert "2026.2.22" in out_ru


def test_generate_oneliner_strips_inline_date_from_llm_output(monkeypatch):
    class _DummyResp:
        class _Choice:
            class _Message:
                content = (
                    "OpenClaw released version 2026.2.22 on February 23, 2026, "
                    "introducing Mistral support."
                )

            message = _Message()

        choices = [_Choice()]

    class _DummyCompletions:
        @staticmethod
        def create(**kwargs):
            return _DummyResp()

    class _DummyChat:
        completions = _DummyCompletions()

    class _DummyClient:
        def __init__(self, api_key):
            self.chat = _DummyChat()

    monkeypatch.setattr(llm, "OPENAI_API_KEY", "x")
    monkeypatch.setattr(llm, "OpenAI", _DummyClient)

    out = llm.generate_oneliner("title", "https://example.com", "", "")
    assert "February 23, 2026" not in out
    assert "on February" not in out
    assert "2026.2.22" in out


def test_normalize_ru_one_liner_repairs_inner_mixed_tokens():
    raw = "Сет Акерман отмечает, что типичный калifornец работает меньше."
    out = llm_oneliner._normalize_ru_one_liner_text(raw)
    assert "калifornец" not in out
    assert "калифорниец" in out


def test_generate_oneliner_ru_strict_repairs_mixed_token_from_model(monkeypatch):
    class _DummyResp:
        class _Choice:
            class _Message:
                content = (
                    "Сет Акерман анализирует доходы и рабочие часы, отмечая, что типичный "
                    "калifornец зарабатывает столько же, сколько типичный бельгиец."
                )

            message = _Message()

        choices = [_Choice()]

    monkeypatch.setattr(llm_oneliner, "OPENAI_API_KEY_RU", "x")
    monkeypatch.setattr(llm_oneliner, "_get_client_ru", lambda: object())
    monkeypatch.setattr(llm_oneliner, "llm_completion_with_retry", lambda *_args, **_kwargs: _DummyResp())
    out = llm_oneliner.generate_oneliner_ru_strict("Dummy EN")
    assert "kal" not in out.lower()
    assert "калифорниец" in out


def test_generate_oneliner_ru_strict_raises_when_no_cyrillic(monkeypatch):
    class _DummyResp:
        class _Choice:
            class _Message:
                content = "Typical Belgian earns as much as typical Californian."

            message = _Message()

        choices = [_Choice()]

    monkeypatch.setattr(llm_oneliner, "OPENAI_API_KEY_RU", "x")
    monkeypatch.setattr(llm_oneliner, "_get_client_ru", lambda: object())
    monkeypatch.setattr(llm_oneliner, "llm_completion_with_retry", lambda *_args, **_kwargs: _DummyResp())
    with pytest.raises(RuntimeError, match="no cyrillic"):
        llm_oneliner.generate_oneliner_ru_strict("Dummy EN")


def test_generate_oneliner_ru_strict_includes_no_vizia_prompt(monkeypatch):
    class _DummyResp:
        class _Choice:
            class _Message:
                content = "NXP описывает практики развертывания VLA-моделей для робототехники."

            message = _Message()

        choices = [_Choice()]

    captured = {}

    def _fake_retry(_client, **kwargs):
        captured.update(kwargs)
        return _DummyResp()

    monkeypatch.setattr(llm_oneliner, "OPENAI_API_KEY_RU", "x")
    monkeypatch.setattr(llm_oneliner, "_get_client_ru", lambda: object())
    monkeypatch.setattr(llm_oneliner, "llm_completion_with_retry", _fake_retry)
    out = llm_oneliner.generate_oneliner_ru_strict("Dummy EN teaser")
    assert out
    messages = captured.get("messages") or []
    joined = " ".join(str(m.get("content") or "") for m in messages)
    assert "визия" in joined.lower()
    assert "fake calques" in joined.lower()


def test_rewrite_ru_article_for_telegraph_parses_fenced_json(monkeypatch):
    class _DummyResp:
        class _Choice:
            class _Message:
                content = """```json
{
  "title_ru": "Nordic представила серии nRF92 и nRF93 на MWC 2026",
  "paragraphs": [
    "Nordic Semiconductor представила на MWC 2026 новые серии nRF92 и nRF93 как часть расширения линейки низкопотребляющих сотовых IoT-решений.",
    "Компания подчеркнула поддержку edge AI и спутниковой связи NTN, чтобы закрыть сценарии удалённых и энергоограниченных устройств.",
    "Новая линейка дополняет дорожную карту cloud-to-chip и объединяет разработку модулей, подключение и эксплуатацию в одном стеке.",
    "Анонс ориентирован на производителей IoT-устройств, которым нужны низкое энергопотребление и более широкое покрытие сети."
  ]
}
```"""

            message = _Message()

        choices = [_Choice()]

    monkeypatch.setattr(llm_oneliner, "OPENAI_API_KEY_RU", "x")
    monkeypatch.setattr(llm_oneliner, "_get_client_ru", lambda: object())
    monkeypatch.setattr(llm_oneliner, "llm_completion_with_retry", lambda *_args, **_kwargs: _DummyResp())

    title_ru, paragraphs = llm_oneliner.rewrite_ru_article_for_telegraph(
        "Nordic Semiconductor Unveils Its Most Complete Low-Power Cellular IoT Portfolio at MWC 2026",
        "https://iottechnews.com/news/nordic-semiconductor-low-power-cellular-iot-mwc-2026/",
        "Nordic launched nRF92 and nRF93 at MWC 2026.",
        "Nordic launched nRF92 and nRF93 at MWC 2026 with edge AI and satellite NTN support.",
        "Nordic представила серии nRF92 и nRF93 на MWC 2026.",
        max_paragraphs=8,
    )

    assert title_ru.startswith("Nordic представила серии nRF92 и nRF93")
    assert len(paragraphs) == 4
    assert not any("Подробнее см. оригинал" in p for p in paragraphs)
