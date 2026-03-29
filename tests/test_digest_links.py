# -*- coding: utf-8 -*-
import re
from datetime import datetime
from zoneinfo import ZoneInfo

import bot
import llm
from bot_helpers import _count_digest_events


def test_build_channel_post_url_public_username():
    assert bot._build_channel_post_url(-1001234567890, 77, "feedrelay") == "https://t.me/feedrelay/77"


def test_build_channel_post_url_private_fallback():
    assert bot._build_channel_post_url(-1001234567890, 88, "") == "https://t.me/c/1234567890/88"


def test_extract_channel_one_liner_uses_first_line():
    raw = '🦞 Some "Summarize with AI" buttons are secretly injecting ads — link\n↑ 450 | 💬 31\n\n@feedrelay'
    assert bot._extract_channel_one_liner(raw) == 'Some "Summarize with AI" buttons are secretly injecting ads'


def test_build_digest_categorized_includes_only_post_link_in_single_line(monkeypatch):
    monkeypatch.setattr(llm, "OPENAI_API_KEY", "")
    posts_en = [
        {
            "one_liner": "OpenAI released a new capability",
            "source_link": "https://openai.com/blog/example",
            "post_url": "https://t.me/feedrelay/101",
        }
    ]
    posts_ru = [
        {
            "one_liner": "OpenAI представила новую возможность",
            "source_link": "https://openai.com/blog/example",
            "post_url": "https://t.me/feedrelayru/202",
        }
    ]

    en_text, ru_text = llm.build_digest_categorized(posts_en, posts_ru, days=7)

    assert '▪️ <b>OpenAI:</b> <a href="https://t.me/feedrelay/101">released</a> a new capability' in en_text
    assert '▪️ <b>OpenAI:</b> <a href="https://t.me/feedrelayru/202">представила</a> новую возможность' in ru_text
    assert "source:" not in en_text
    assert "источник:" not in ru_text


def test_build_digest_categorized_aligns_en_ru_by_common_source_links(monkeypatch):
    monkeypatch.setattr(llm, "OPENAI_API_KEY", "")
    monkeypatch.setattr(llm, "DIGEST_EN_RU_PARITY_ENABLED", True)
    monkeypatch.setattr(llm, "DIGEST_INCLUDE_ALL_EVENTS", True)
    posts_en = [
        {
            "one_liner": "OpenAI launched shared feature A",
            "source_link": "https://example.com/shared-a",
            "post_url": "https://t.me/feedrelay/501",
        },
        {
            "one_liner": "OpenAI launched EN-only feature B",
            "source_link": "https://example.com/en-only-b",
            "post_url": "https://t.me/feedrelay/502",
        },
    ]
    posts_ru = [
        {
            "one_liner": "OpenAI запустила общую функцию A",
            "source_link": "https://example.com/shared-a",
            "post_url": "https://t.me/feedrelayru/601",
        },
        {
            "one_liner": "OpenAI запустила только RU функцию C",
            "source_link": "https://example.com/ru-only-c",
            "post_url": "https://t.me/feedrelayru/602",
        },
    ]

    en_text, ru_text = llm.build_digest_categorized(posts_en, posts_ru, days=7)

    assert "shared feature" in en_text
    assert "общую функцию" in ru_text
    assert "EN-only feature B" not in en_text
    assert "только RU функцию C" not in ru_text


def test_build_digest_categorized_parity_include_all_not_limited_by_key_max(monkeypatch):
    monkeypatch.setattr(llm, "OPENAI_API_KEY", "")
    monkeypatch.setattr(llm, "DIGEST_EN_RU_PARITY_ENABLED", True)
    monkeypatch.setattr(llm, "DIGEST_INCLUDE_ALL_EVENTS", True)
    monkeypatch.setattr(llm, "DIGEST_KEY_MAX_ITEMS", 1)
    posts_en = [
        {
            "one_liner": "OpenAI launched shared feature A",
            "source_link": "https://example.com/shared-a",
            "post_url": "https://t.me/feedrelay/701",
        },
        {
            "one_liner": "OpenAI launched shared feature B",
            "source_link": "https://example.com/shared-b",
            "post_url": "https://t.me/feedrelay/702",
        },
    ]
    posts_ru = [
        {
            "one_liner": "OpenAI запустила общую функцию A",
            "source_link": "https://example.com/shared-a",
            "post_url": "https://t.me/feedrelayru/801",
        },
        {
            "one_liner": "OpenAI запустила общую функцию B",
            "source_link": "https://example.com/shared-b",
            "post_url": "https://t.me/feedrelayru/802",
        },
    ]

    en_text, ru_text = llm.build_digest_categorized(posts_en, posts_ru, days=7)

    assert ("shared feature A" in en_text) or ("shared feature B" in en_text)
    assert ("общую функцию A" in ru_text) or ("общую функцию B" in ru_text)


def test_digest_pipeline_stats_report_canonical_and_overflow(monkeypatch):
    monkeypatch.setattr(llm, "OPENAI_API_KEY", "")
    monkeypatch.setattr(llm, "DIGEST_MAX_VISIBLE_CHARS", 520)
    monkeypatch.setattr(llm, "DIGEST_MAX_POST_CHARS", 520)
    posts_en = [
        {
            "one_liner": "OpenAI raised $10 billion in a new funding round led by major investors",
            "source_link": "https://example.com/openai/funding",
            "post_url": "https://t.me/feedrelay/9001",
        },
        {
            "one_liner": "OpenAI launched tiny internal discussion update for one dashboard pane",
            "source_link": "https://example.com/openai/noise-1",
            "post_url": "https://t.me/feedrelay/9002",
        },
        {
            "one_liner": "OpenAI launched tiny internal discussion update for one dashboard tab",
            "source_link": "https://example.com/openai/noise-2",
            "post_url": "https://t.me/feedrelay/9003",
        },
    ]
    posts_ru = [
        {
            "one_liner": "OpenAI привлекла $10 миллиардов в новом раунде финансирования",
            "source_link": "https://example.com/openai/funding",
            "post_url": "https://t.me/feedrelayru/9101",
        },
        {
            "one_liner": "OpenAI запустила внутреннее мелкое обсуждение для панели",
            "source_link": "https://example.com/openai/noise-1",
            "post_url": "https://t.me/feedrelayru/9102",
        },
        {
            "one_liner": "OpenAI запустила внутреннее мелкое обсуждение для вкладки",
            "source_link": "https://example.com/openai/noise-2",
            "post_url": "https://t.me/feedrelayru/9103",
        },
    ]
    en_text, ru_text = llm.build_digest_categorized(posts_en, posts_ru, days=7)
    stats = llm.get_last_digest_pipeline_stats()
    assert stats.get("raw_en") == 3
    assert stats.get("raw_ru") == 3
    assert stats.get("canonical_before_semantic", 0) >= stats.get("canonical", 0)
    assert stats.get("final_events", 0) <= stats.get("canonical", 0)
    assert stats.get("dropped_overflow", 0) >= 0
    assert "raised" in en_text.lower()
    assert "привлек" in ru_text.lower()


def test_build_digest_categorized_include_all_chunks_without_repeating_investments_header(monkeypatch):
    monkeypatch.setattr(llm, "OPENAI_API_KEY", "")
    monkeypatch.setattr(llm, "DIGEST_EN_RU_PARITY_ENABLED", False)
    monkeypatch.setattr(llm, "DIGEST_INCLUDE_ALL_EVENTS", True)
    monkeypatch.setattr(llm, "DIGEST_COMPACT_MAX_LINE_CHARS", 140)
    posts_en = [
        {
            "one_liner": "Trace raised $3 million in seed funding for enterprise AI agents",
            "source_link": "https://example.com/invest-1",
            "post_url": "https://t.me/feedrelay/901",
        },
        {
            "one_liner": "MatX raised $500 million in Series B for AI chips",
            "source_link": "https://example.com/invest-2",
            "post_url": "https://t.me/feedrelay/902",
        },
        {
            "one_liner": "Comp raised $17.25 million in Series A for HR tech automation",
            "source_link": "https://example.com/invest-3",
            "post_url": "https://t.me/feedrelay/903",
        },
    ]

    en_text, _ru_text = llm.build_digest_categorized(posts_en, [], days=7)

    assert en_text.count("<b>Investments:</b>") == 1
    assert "Trace" in en_text or "MatX" in en_text or "Comp" in en_text


def test_digest_prevents_known_bad_fragment_samples(monkeypatch):
    monkeypatch.setattr(llm, "OPENAI_API_KEY", "")
    posts_ru = [
        {
            "one_liner": "Было обнаружено, что система AI Intelligence от Apple демонстрирует систематические ошибки в выводах",
            "source_link": "https://example.com/apple/bias",
            "post_url": "https://t.me/feedrelayru/301",
        },
        {
            "one_liner": "Microsoft расширила возможности Azure Local для регулируемых отраслей",
            "source_link": "https://example.com/microsoft/azure-local",
            "post_url": "https://t.me/feedrelayru/302",
        },
    ]
    _en_text, ru_text = llm.build_digest_categorized([], posts_ru, days=7)
    assert "Было обнаружено, что система AI" not in ru_text
    assert "для поддержки" not in ru_text


def test_build_digest_x_thread_tweets_includes_source_after_each_news(monkeypatch):
    monkeypatch.setattr(llm, "OPENAI_API_KEY", "")
    monkeypatch.setattr(
        llm,
        "_digest_date_range_moscow",
        lambda days: (
            datetime(2026, 2, 15, 12, 0, tzinfo=ZoneInfo("Europe/Moscow")),
            datetime(2026, 2, 22, 12, 0, tzinfo=ZoneInfo("Europe/Moscow")),
        ),
    )
    posts_en = [
        {
            "one_liner": "OpenAI released GPT-realtime update with improved multilingual quality and enterprise controls.",
            "source_link": "https://openai.com/blog/realtime-update?utm_source=test",
        },
        {
            "one_liner": "Anthropic released Claude update with better coding reliability.",
            "source_link": "https://anthropic.com/news/claude-update",
        },
    ]

    tweets = llm.build_digest_x_thread_tweets(
        posts_en,
        days=7,
        digest_post_url="https://t.me/feedrelay/213",
        max_items=6,
    )

    assert len(tweets) >= 3
    assert tweets[0].startswith("📰 Weekly #AI digest (Feb 15-22):")
    assert "More details: https://t.me/feedrelay/213" in tweets[0]
    assert "\nSource: " in tweets[1]
    assert "\nSource: " in tweets[2]
    assert all(len(t) <= 280 for t in tweets)


def test_compact_digest_oneliner_truncates_long_text():
    long_text = (
        "OpenAI announced a very long update with multiple sections and details that should not appear "
        "as a huge paragraph in digest because nobody will read it fully in weekly summary."
    )
    compact = llm._compact_digest_oneliner(long_text, "en")
    assert len(compact) <= llm._DIGEST_ONELINER_MAX_CHARS
    assert compact.endswith(".")


def test_compact_digest_oneliner_ru_cleans_prefixes_and_tail():
    text = "По данным источников, OpenAI объявила о релизе новой функции, которая улучшает качество ответов в длинных диалогах."
    compact = llm._compact_digest_oneliner(text, "ru")
    assert not compact.lower().startswith("по данным")
    assert "которая" not in compact.lower()


def test_build_digest_categorized_skips_noisy_short_items(monkeypatch):
    monkeypatch.setattr(llm, "OPENAI_API_KEY", "")
    posts_en = [
        {
            "one_liner": "U.S.",
            "source_link": "https://example.com/noise",
            "post_url": "https://t.me/feedrelay/1",
        },
        {
            "one_liner": "OpenAI shipped a new API feature for enterprise customers",
            "source_link": "https://openai.com/blog/feature",
            "post_url": "https://t.me/feedrelay/2",
        },
    ]

    en_text, _ru_text = llm.build_digest_categorized(posts_en, [], days=7)

    assert "U.S." not in en_text
    assert '<a href="https://t.me/feedrelay/2">shipped</a> a new API feature' in en_text


def test_compact_digest_oneliner_keeps_tail_after_short_abbreviation():
    text = "U.S. regulators approved a new AI data-center expansion plan in Texas."
    compact = llm._compact_digest_oneliner(text, "en")
    assert compact != "U.S."
    assert "regulators approved" in compact


def test_inline_post_link_falls_back_when_no_verb():
    line = llm._inline_post_link("Major AI update across product lines.", "https://t.me/feedrelay/999", "en")
    assert '<a href="https://t.me/feedrelay/999">Major</a>' not in line
    assert "Major AI update across product lines." in line
    assert not line.rstrip().endswith(">link</a>"), "не показываем обрубок ' link' в конце — либо ссылка в текст, либо без ссылки"


def test_visible_text_len_ignores_html_link_markup():
    html_line = '▪️ <b>OpenAI:</b> Figma <a href="https://t.me/feedrelay/347">launched</a> a new Codex'
    assert llm._visible_text_len(html_line) == len("▪️ OpenAI: Figma launched a new Codex")


def test_select_distinct_aligned_digest_posts_heuristic_dedup():
    en = [
        {
            "one_liner": "OpenAI launched enterprise agents program with customer pilots",
            "source_link": "https://example.com/openai/agents-a",
            "post_url": "https://t.me/feedrelay/1",
        },
        {
            "one_liner": "OpenAI launched enterprise agents program with customer pilots",
            "source_link": "https://example.com/openai/agents-b",
            "post_url": "https://t.me/feedrelay/2",
        },
        {
            "one_liner": "NVIDIA reported quarterly revenue growth to $68.1 billion",
            "source_link": "https://example.com/nvidia/q",
            "post_url": "https://t.me/feedrelay/3",
        },
    ]
    ru = [
        {
            "one_liner": "OpenAI запустила программу корпоративных агентов",
            "source_link": "https://example.com/openai/agents-a",
            "post_url": "https://t.me/feedrelayru/11",
        },
        {
            "one_liner": "OpenAI запустила программу корпоративных агентов",
            "source_link": "https://example.com/openai/agents-b",
            "post_url": "https://t.me/feedrelayru/12",
        },
        {
            "one_liner": "NVIDIA отчиталась о квартальной выручке $68.1 млрд",
            "source_link": "https://example.com/nvidia/q",
            "post_url": "https://t.me/feedrelayru/13",
        },
    ]
    en_out, ru_out = llm._select_distinct_aligned_digest_posts(en, ru)
    assert len(en_out) == len(ru_out)
    assert len(en_out) == 2
    keys = {p.get("source_link") for p in en_out}
    assert "https://example.com/nvidia/q" in keys


def test_select_distinct_aligned_digest_posts_keeps_short_generic_items():
    en = [
        {
            "one_liner": "OpenAI launched update",
            "source_link": "https://example.com/openai/a",
            "post_url": "https://t.me/feedrelay/1",
        },
        {
            "one_liner": "Google launched update",
            "source_link": "https://example.com/google/b",
            "post_url": "https://t.me/feedrelay/2",
        },
    ]
    ru = [
        {
            "one_liner": "OpenAI запустила обновление",
            "source_link": "https://example.com/openai/a",
            "post_url": "https://t.me/feedrelayru/11",
        },
        {
            "one_liner": "Google запустила обновление",
            "source_link": "https://example.com/google/b",
            "post_url": "https://t.me/feedrelayru/12",
        },
    ]
    en_out, ru_out = llm._select_distinct_aligned_digest_posts(en, ru)
    assert len(en_out) == len(ru_out) == 2


def test_inline_post_link_escapes_html_payload():
    line = llm._inline_post_link("OpenAI announced <new> release", "https://t.me/feedrelay/999", "en")
    assert "&lt;new&gt;" in line


def test_inline_post_link_links_hosted_verb():
    line = llm._inline_post_link("India hosted a four-day AI summit", "https://t.me/feedrelay/777", "en")
    assert '<a href="https://t.me/feedrelay/777">hosted</a>' in line


def test_inline_post_link_links_published_verb():
    line = llm._inline_post_link(
        "Google DeepMind published research on moral behavior evaluation",
        "https://t.me/feedrelay/778",
        "en",
    )
    assert '<a href="https://t.me/feedrelay/778">published</a>' in line


def test_inline_post_link_links_present_tense_introduces():
    line = llm._inline_post_link(
        "Google Labs introduces a redesigned Flow interface for creators",
        "https://t.me/feedrelay/780",
        "en",
    )
    assert '<a href="https://t.me/feedrelay/780">introduces</a>' in line


def test_inline_post_link_links_has_participle_when_direct_verb_missing():
    line = llm._inline_post_link(
        "Google has relaunched Flow with broader integrations",
        "https://t.me/feedrelay/781",
        "en",
    )
    assert '<a href="https://t.me/feedrelay/781">relaunched</a>' in line


def test_inline_post_link_fallback_skips_articles_and_company_tokens():
    line = llm._inline_post_link(
        "A Google platform update for creators and teams",
        "https://t.me/feedrelay/782",
        "en",
    )
    assert '<a href="https://t.me/feedrelay/782">A</a>' not in line
    assert '<a href="https://t.me/feedrelay/782">Google</a>' not in line


def test_inline_post_link_hugging_face_sentence_links_verb_not_brand():
    line = llm._inline_post_link(
        "On Hugging Face, users compared the advantages of Mixture of Experts transformers",
        "https://t.me/feedrelay/783",
        "en",
    )
    assert '<a href="https://t.me/feedrelay/783">compared</a>' in line
    assert '<a href="https://t.me/feedrelay/783">Hugging</a>' not in line


def test_inline_post_link_fallback_does_not_link_numeric_token():
    line = llm._inline_post_link(
        "$500 billion Stargate AI infrastructure project in Texas",
        "https://t.me/feedrelay/784",
        "en",
    )
    assert '<a href="https://t.me/feedrelay/784">500</a>' not in line


def test_inline_post_link_links_ru_plural_verb():
    line = llm._inline_post_link(
        "OpenAI и Paradigm представили EVMbench v1.0",
        "https://t.me/feedrelayru/778",
        "ru",
    )
    assert '<a href="https://t.me/feedrelayru/778">представили</a>' in line


def test_split_posts_by_channel_builds_post_url_from_chat_message():
    chat_id = int(bot.READY_CHAT_ID or -1001234567890)
    posts = [
        {
            "chat_id": chat_id,
            "message_id": 77,
            "chat_username": "feedrelay",
            "one_liner": "OpenAI released update",
            "link": "https://example.com/openai/update",
            "post_url": "",
        }
    ]
    en, ru = bot._split_posts_by_channel(posts)
    assert ru == []
    assert len(en) == 1
    assert en[0]["post_url"] == "https://t.me/feedrelay/77"


def test_split_posts_by_channel_skips_non_channel_records_without_message_id():
    chat_id = int(bot.READY_CHAT_ID or -1001234567890)
    posts = [
        {
            "chat_id": chat_id,
            "message_id": 0,
            "chat_username": "",
            "one_liner": "Ghost row from non-channel publish path",
            "link": "https://example.com/ghost",
            "post_url": "",
        }
    ]
    en, ru = bot._split_posts_by_channel(posts)
    assert en == []
    assert ru == []


def test_split_posts_by_channel_skips_rows_without_channel_identity(monkeypatch):
    chat_id = int(bot.READY_CHAT_ID or -1001234567890)
    monkeypatch.setattr(bot, "DIGEST_BACKFILL_CHANNEL_EN", "feedrelay")
    posts = [
        {
            "chat_id": chat_id,
            "message_id": 298,
            "chat_username": "",
            "one_liner": "Anthropic introduces Claude Sonnet 4.6",
            "link": "https://example.com/anthropic/sonnet",
            "post_url": "",
        }
    ]
    en, ru = bot._split_posts_by_channel(posts)
    assert en == []
    assert ru == []


def test_split_posts_by_channel_dedupes_by_message_id_keeps_latest():
    chat_id = int(bot.READY_CHAT_ID or -1001234567890)
    posts = [
        {
            "chat_id": chat_id,
            "message_id": 88,
            "chat_username": "feedrelay",
            "one_liner": "Old text",
            "link": "https://example.com/old",
            "post_url": "https://t.me/feedrelay/88",
        },
        {
            "chat_id": chat_id,
            "message_id": 88,
            "chat_username": "feedrelay",
            "one_liner": "Latest text",
            "link": "https://example.com/new",
            "post_url": "https://t.me/feedrelay/88",
        },
    ]
    en, ru = bot._split_posts_by_channel(posts)
    assert ru == []
    assert len(en) == 1
    assert en[0]["one_liner"] == "Latest text"
    assert en[0]["source_link"] == "https://example.com/new"


def test_digest_header_and_category_are_compact(monkeypatch):
    monkeypatch.setattr(llm, "OPENAI_API_KEY", "")
    posts_en = [
        {
            "one_liner": "OpenAI released a new capability",
            "source_link": "https://openai.com/blog/example",
            "post_url": "https://t.me/feedrelay/101",
        }
    ]
    en_text, _ = llm.build_digest_categorized(posts_en, [], days=7)
    assert '<tg-emoji emoji-id="5433982607035474385">📰</tg-emoji>' in en_text
    assert "Weekly digest of news (" in en_text
    assert "▪️ <b>OpenAI:</b>" in en_text


def test_strip_section_company_prefix_removes_redundant_company():
    line = "Microsoft CEO Satya Nadella said AGI benchmark hacking is nonsensical."
    out = llm._strip_section_company_prefix(line, "Microsoft", "en")
    assert out.startswith("CEO Satya Nadella")


def test_rebalance_key_posts_adds_gemini_category():
    posts = [
        {"one_liner": "OpenAI announced API update A", "source_link": "https://a.example.com"},
        {"one_liner": "OpenAI launched API update B", "source_link": "https://b.example.com"},
        {"one_liner": "Gemini released version 2.6 with reasoning upgrades", "source_link": "https://g.example.com"},
    ]
    selected = [posts[0], posts[1]]
    out = llm._rebalance_key_posts_for_diversity(posts, selected, max_items=2)
    cats = {llm._infer_digest_category(p) for p in out}
    assert "Gemini" in cats


def test_infer_digest_category_cursor():
    post = {
        "one_liner": "Cursor released version 2.5 with plugin marketplace and sandbox controls",
        "source_link": "https://cursor.com/changelog",
    }
    assert llm._infer_digest_category(post) == "Cursor"


def test_build_digest_categorized_shows_cursor_section(monkeypatch):
    monkeypatch.setattr(llm, "OPENAI_API_KEY", "")
    posts_en = [
        {
            "one_liner": "Cursor released version 2.5 with plugin marketplace for integrations",
            "source_link": "https://cursor.com/changelog",
            "post_url": "https://t.me/feedrelay/3301",
        }
    ]
    en_text, _ = llm.build_digest_categorized(posts_en, [], days=7)
    assert "▪️ <b>Cursor:</b>" in en_text
    assert "▪️ <b>Other:</b>" not in en_text


def test_is_digest_item_usable_filters_low_signal_discussion():
    # Короткий низко-сигнальный текст (< 90 символов) отсекается.
    post = {
        "one_liner": "According to sources, discussion around industry sentiment continued.",
        "post_url": "https://t.me/feedrelay/1",
    }
    assert llm._is_digest_item_usable(post) is False


def test_is_digest_item_usable_filters_internal_rubric_titles():
    post = {
        "one_liner": "Papers to Watch (19.02-25.02) — link",
        "post_url": "https://t.me/feedrelay/305",
    }
    assert llm._is_digest_item_usable(post) is False


def test_build_digest_respects_one_post_budget(monkeypatch):
    monkeypatch.setattr(llm, "OPENAI_API_KEY", "")
    monkeypatch.setattr(llm, "DIGEST_COMPACT_SECTIONS_ENABLED", False)
    monkeypatch.setattr(llm, "DIGEST_INCLUDE_ALL_EVENTS", False)
    monkeypatch.setattr(llm, "DIGEST_DROP_TO_FIT_ENABLED", True)
    monkeypatch.setattr(llm, "DIGEST_MAX_POST_CHARS", 850)
    monkeypatch.setattr(llm, "DIGEST_MAX_VISIBLE_CHARS", 850)
    monkeypatch.setattr(llm, "DIGEST_MIN_ITEMS_TARGET", 4)
    monkeypatch.setattr(llm, "DIGEST_MAX_ITEMS_PER_CATEGORY", 2)
    posts_en = []
    for i in range(1, 11):
        posts_en.append(
            {
                "one_liner": f"OpenAI announced release {i} with enterprise controls and incident tooling updates",
                "source_link": f"https://example.com/openai/{i}",
                "post_url": f"https://t.me/feedrelay/{1000+i}",
            }
        )
    en_text, _ = llm.build_digest_categorized(posts_en, [], days=7)
    assert llm._visible_text_len(en_text) <= 850


def test_build_digest_caps_items_per_category(monkeypatch):
    monkeypatch.setattr(llm, "OPENAI_API_KEY", "")
    monkeypatch.setattr(llm, "DIGEST_COMPACT_SECTIONS_ENABLED", False)
    monkeypatch.setattr(llm, "DIGEST_INCLUDE_ALL_EVENTS", False)
    monkeypatch.setattr(llm, "DIGEST_MAX_ITEMS_PER_CATEGORY", 2)
    posts_en = []
    for i in range(1, 6):
        posts_en.append(
            {
                "one_liner": f"OpenAI released platform update {i} for enterprise automation",
                "source_link": f"https://example.com/openai/{i}",
                "post_url": f"https://t.me/feedrelay/{i}",
            }
        )
    en_text, _ = llm.build_digest_categorized(posts_en, [], days=7)
    openai_block = en_text.split("<b>OpenAI:</b>", 1)[1]
    bullet_count = openai_block.count("▪️ ")
    assert bullet_count <= 2


def test_categorize_posts_llm_overrides_google_to_gemini(monkeypatch):
    class _FakeCompletions:
        @staticmethod
        def create(**kwargs):
            class _Msg:
                content = "1. Google"

            class _Choice:
                message = _Msg()

            class _Resp:
                choices = [_Choice()]

            return _Resp()

    class _FakeClient:
        def __init__(self, api_key=None):
            self.chat = type("Chat", (), {"completions": _FakeCompletions()})()

    monkeypatch.setattr(llm, "OPENAI_API_KEY", "fake")
    monkeypatch.setattr(llm, "OpenAI", _FakeClient)
    posts = [{"one_liner": "Gemini released 3.1 Pro with better reasoning", "link": "https://blog.google/gemini"}]
    out = llm._categorize_posts_llm(posts)
    assert out == ["Gemini"]


def test_investment_items_grouped_to_investments_section(monkeypatch):
    monkeypatch.setattr(llm, "OPENAI_API_KEY", "")
    posts_en = [
        {
            "one_liner": "OpenAI raised $30 billion in new funding round led by major investors",
            "source_link": "https://example.com/openai/funding",
            "post_url": "https://t.me/feedrelay/2101",
        },
        {
            "one_liner": "OpenAI released a new coding workflow update for teams",
            "source_link": "https://example.com/openai/release",
            "post_url": "https://t.me/feedrelay/2102",
        },
    ]
    en_text, _ = llm.build_digest_categorized(posts_en, [], days=7)
    assert '<tg-emoji emoji-id="5472030678633684592">💸</tg-emoji> <b>Investments:</b>' in en_text
    assert '<a href="https://t.me/feedrelay/2101">raised</a>' in en_text
    assert "▪️ <b>OpenAI:</b>" in en_text


def test_infer_digest_category_ignores_investment_words_in_link_only():
    post = {
        "one_liner": "Freeform launched GoldenEye v1.0 printing system",
        "source_link": "https://example.com/freeform/raised-67m-series-b",
    }
    assert llm._infer_digest_category(post) != "Investments"


def test_compact_clause_text_ru_drops_dangling_verb_tail():
    out = llm._compact_clause_text("Технический отчет Microsoft показывает", "Microsoft", "ru")
    assert out == ""


def test_compact_clause_text_ru_avoids_broken_subclause_tail():
    out = llm._compact_clause_text(
        "Было обнаружено, что система AI Intelligence от Apple демонстрирует систематические предубеждения в выводах",
        "Apple",
        "ru",
    )
    assert out
    assert not re.search(r"\bчто\s+[A-Za-zА-Яа-яЁё0-9]+\s+(?:AI|ИИ)\s*$", out, flags=re.I)


def test_trim_dangling_clause_tail_removes_unbalanced_quotes():
    out = llm._trim_dangling_clause_tail('Perplexity представила "Perplexity', "ru")
    assert '"' not in out


def test_compact_clause_text_ru_trims_dlya_tail():
    out = llm._compact_clause_text(
        "Microsoft расширила возможности Azure Local для поддержки",
        "Microsoft",
        "ru",
    )
    assert out
    assert not out.lower().endswith("для поддержки")


def test_compact_clause_text_ru_drops_clause_ending_on_report_verb():
    out = llm._compact_clause_text(
        "Операционный директор OpenAI Брэд Лайткап заявил",
        "OpenAI",
        "ru",
    )
    assert out == ""


def test_compact_clause_text_ru_fixes_malformed_000_suffix_spacing():
    out = llm._compact_clause_text(
        "NVIDIA запустила DreamDojo для обучения роботов,000 часов видео",
        "NVIDIA",
        "ru",
    )
    assert "роботов 1,000" in out


def test_compact_clause_never_returns_mid_sentence_cut():
    """Клауз не должен обрываться на полуслове (типа 'система AI' или 'Intelligence system')."""
    # Длинная фраза без точки/точки с запятой в первых 130 символах — либо целая мысль, либо сброс.
    out = llm._compact_clause_text(
        "Apple Intelligence system has been found to leak user data in some edge cases",
        "Apple",
        "en",
    )
    if out:
        assert not out.rstrip().endswith("system")
        assert not out.rstrip().endswith("AI")
    # RU обрубок: не должно быть конца на "система AI"
    out_ru = llm._compact_clause_text(
        "Было обнаружено, что система AI от Apple тестируется в бета-режиме.",
        "Apple",
        "ru",
    )
    if out_ru:
        assert not re.search(r"\b(?:AI|система)\s*$", out_ru, flags=re.I)


def test_compact_clause_rejects_trailing_link_due_omitting():
    """Не показывать обрубки с окончанием на link, due, omitting, подчеркивает."""
    out = llm._compact_clause_text(
        "Under Anthropic's Responsible Scaling Policy link",
        "Anthropic",
        "en",
    )
    assert not (out and out.rstrip().lower().endswith("link"))
    out2 = llm._compact_clause_text(
        "Andrej Karpathy asserts that programming has become unrecognizable due",
        "Other",
        "en",
    )
    assert not (out2 and out2.rstrip().lower().endswith("due"))
    out_ru = llm._compact_clause_text(
        "Сачин Лулла из EY подчеркивает",
        "Other",
        "ru",
    )
    assert out_ru == ""


def test_is_investment_item_text_detects_money_round():
    txt = "NVIDIA reportedly invested $30 billion in OpenAI as part of a mega funding round."
    assert llm._is_investment_item_text(txt) is True


def test_is_investment_item_text_rejects_percent_only_metrics():
    txt = "Paradigm presented EVMbench v1.0 — agents solved 72% of benchmark tasks."
    assert llm._is_investment_item_text(txt) is False


def test_extract_company_for_investment_prefers_brand_over_generic_prefix():
    txt = "HR tech startup Comp, co-founded by Christophe Gerlach and Pedro Bobrow, raised $17.25 million in Series A"
    assert llm._extract_company_for_investment(txt) == "Comp"


def test_strict_rewrite_investment_keeps_full_amount():
    event = {
        "category": "Investments",
        "en_post": {
            "one_liner": "Nimble Way raised $47 million in a Series B funding round led by Norwest",
            "source_link": "https://example.com/nimble-way",
        },
    }
    clause = llm._strict_rewrite_event_clause(event, "en")
    assert "Nimble Way" in clause
    assert "$47 million" in clause


def test_extract_release_rollup_entry_ru():
    got = llm._extract_release_rollup_entry(
        "выпустила Claude Code v2.1.50 и добавила таймаут для LSP-серверов.",
        "ru",
    )
    assert got is not None
    version, summary = got
    assert version == "v2.1.50"
    assert "таймаут" in summary


def test_digest_release_rollup_block_rendered(monkeypatch):
    monkeypatch.setattr(llm, "OPENAI_API_KEY", "")
    posts_ru = [
        {
            "one_liner": "OpenClaw выпустил OpenClaw v2026.2.17: добавил поддержку 1M контекста.",
            "source_link": "https://example.com/openclaw/217",
            "post_url": "https://t.me/feedrelayru/3001",
        },
        {
            "one_liner": "OpenClaw выпустил OpenClaw v2026.2.21: добавил поддержку Gemini 3.1.",
            "source_link": "https://example.com/openclaw/221",
            "post_url": "https://t.me/feedrelayru/3002",
        },
        {
            "one_liner": "OpenClaw сообщил, что разработчик проекта присоединился к OpenAI.",
            "source_link": "https://example.com/openclaw/team",
            "post_url": "https://t.me/feedrelayru/3003",
        },
    ]
    _en_text, ru_text = llm.build_digest_categorized([], posts_ru, days=7)
    assert "▪️ <b>OpenClaw:</b> Релизы:" in ru_text
    assert '<a href="https://t.me/feedrelayru/3001">v2026.2.17</a>' in ru_text
    assert '<a href="https://t.me/feedrelayru/3002">v2026.2.21</a>' in ru_text
    assert "присоединился</a> к OpenAI" in ru_text


def test_build_digest_ru_localizes_investments_and_other_labels(monkeypatch):
    monkeypatch.setattr(llm, "OPENAI_API_KEY", "")
    posts_ru = [
        {
            "one_liner": "OpenAI привлекла $1 млрд в новом раунде финансирования.",
            "source_link": "https://example.com/openai/funding",
            "post_url": "https://t.me/feedrelayru/4101",
        },
        {
            "one_liner": "Sarvam представила компактную офлайн AI-модель для мобильных устройств.",
            "source_link": "https://example.com/sarvam/offline",
            "post_url": "https://t.me/feedrelayru/4102",
        },
    ]
    _en_text, ru_text = llm.build_digest_categorized([], posts_ru, days=7)
    assert '<tg-emoji emoji-id="5472030678633684592">💸</tg-emoji> <b>Инвестиции:</b>' in ru_text
    assert "▪️ <b>Другое:</b>" in ru_text
    assert '<tg-emoji emoji-id="5472030678633684592">💸</tg-emoji> <b>Investments:</b>' not in ru_text
    assert "▪️ <b>Other:</b>" not in ru_text


def test_compact_digest_orders_ai_alphabetically_and_investments_last(monkeypatch):
    monkeypatch.setattr(llm, "OPENAI_API_KEY", "")
    posts_en = [
        {
            "one_liner": "OpenAI released a new enterprise API feature",
            "source_link": "https://example.com/openai/release",
            "post_url": "https://t.me/feedrelay/5001",
        },
        {
            "one_liner": "Anthropic launched Claude update for coding workflows",
            "source_link": "https://example.com/anthropic/release",
            "post_url": "https://t.me/feedrelay/5002",
        },
        {
            "one_liner": "Cursor released version 2.5 with plugin marketplace",
            "source_link": "https://example.com/cursor/release",
            "post_url": "https://t.me/feedrelay/5003",
        },
        {
            "one_liner": "OpenAI raised $10 billion in a new funding round",
            "source_link": "https://example.com/openai/funding",
            "post_url": "https://t.me/feedrelay/5004",
        },
    ]
    en_text, _ = llm.build_digest_categorized(posts_en, [], days=7)
    lines = [ln.strip() for ln in en_text.splitlines() if ln.startswith("▪️ ") or ln.startswith("<tg-emoji")]
    assert lines[0].startswith("▪️ <b>Anthropic:</b>")
    assert lines[1].startswith("▪️ <b>Cursor:</b>")
    assert lines[2].startswith("▪️ <b>OpenAI:</b>")
    assert lines[-1].startswith('<tg-emoji emoji-id="5472030678633684592">💸</tg-emoji> <b>Investments:</b>')
    raw_lines = en_text.splitlines()
    invest_idx = next(i for i, ln in enumerate(raw_lines) if ln.startswith('<tg-emoji emoji-id="5472030678633684592">💸</tg-emoji> <b>Investments:</b>'))
    assert invest_idx > 0
    assert invest_idx >= 3


def test_infer_digest_category_perplexity_not_anthropic():
    post = {
        "one_liner": "Perplexity launched Claude Sonnet 4.6 for Pro users",
        "source_link": "https://example.com/perplexity/claude",
    }
    assert llm._infer_digest_category(post) == "Other"


def test_infer_digest_category_manus_is_other():
    post = {
        "one_liner": "Meta-backed Manus launched Agents v1.6 on Telegram",
        "source_link": "https://example.com/manus/agents",
    }
    assert llm._infer_digest_category(post) == "Other"


def test_infer_digest_category_primary_actor_guards():
    meta_post = {
        "one_liner": "Meta and AMD signed a multi-year Instinct GPU supply agreement",
        "source_link": "https://example.com/meta-amd/deal",
    }
    alibaba_post = {
        "one_liner": "Alibaba launched the Qwen 3.5 model family for enterprise workloads",
        "source_link": "https://example.com/alibaba/qwen35",
    }
    multiverse_post = {
        "one_liner": "Multiverse Computing released HyperNova 60B on Hugging Face",
        "source_link": "https://example.com/multiverse/hypernova",
    }
    moxxy_post = {
        "one_liner": "Moxxy.ai released a Rust-built alternative to OpenClaw",
        "source_link": "https://example.com/moxxy/openclaw-alt",
    }
    assert llm._infer_digest_category(meta_post) == "Meta"
    assert llm._infer_digest_category(alibaba_post) == "Other"
    assert llm._infer_digest_category(multiverse_post) == "Other"
    assert llm._infer_digest_category(moxxy_post) == "Other"


def test_infer_digest_category_hf_findings():
    post = {
        "one_liner": "On Hugging Face, users compared the advantages of Mixture of Experts in Transformers",
        "source_link": "https://huggingface.co/posts/example",
    }
    assert llm._infer_digest_category(post) == "HF Findings"


def test_drop_candidate_prefers_lower_consumer_priority_on_equal_score():
    events = [
        {
            "event_id": "evt:0001",
            "impact_score": 8.0,
            "order_idx": 1,
            "content_category": "release",
            "category": "OpenAI",
        },
        {
            "event_id": "evt:0002",
            "impact_score": 8.0,
            "order_idx": 0,
            "content_category": "other",
            "category": "Other",
        },
    ]
    drop_idx = llm._drop_candidate_index(events, strategy="impact_first")
    assert drop_idx == 1


def test_compact_digest_caps_section_events_even_without_global_overflow(monkeypatch):
    monkeypatch.setattr(llm, "OPENAI_API_KEY", "")
    monkeypatch.setattr(llm, "DIGEST_MAX_VISIBLE_CHARS", 4096)
    monkeypatch.setattr(llm, "DIGEST_MAX_POST_CHARS", 4096)
    monkeypatch.setattr(llm, "DIGEST_COMPACT_MAX_EVENTS_PER_SECTION", 3)
    monkeypatch.setattr(llm, "DIGEST_COMPACT_MAX_LINE_CHARS", 220)
    posts_en = []
    for i in range(1, 9):
        posts_en.append(
            {
                "one_liner": f"OpenAI launched major platform update {i} with enterprise controls and security enhancements",
                "source_link": f"https://example.com/openai/{i}",
                "post_url": f"https://t.me/feedrelay/{6000+i}",
            }
        )
    en_text, _ = llm.build_digest_categorized(posts_en, [], days=7)
    line = [ln for ln in en_text.splitlines() if ln.startswith("▪️ <b>OpenAI:</b>")][0]
    assert line.count('https://t.me/feedrelay/') <= llm.DIGEST_COMPACT_MAX_EVENTS_PER_SECTION


def test_compact_release_clause_limits_versions(monkeypatch):
    monkeypatch.setattr(llm, "OPENAI_API_KEY", "")
    monkeypatch.setattr(llm, "DIGEST_COMPACT_MAX_RELEASE_VERSIONS", 3)
    posts_en = []
    for ver in ("1.0.0", "1.1.0", "1.2.0", "1.3.0", "1.4.0"):
        posts_en.append(
            {
                "one_liner": f"OpenClaw released version {ver} with runtime stability improvements",
                "source_link": f"https://example.com/openclaw/{ver}",
                "post_url": f"https://t.me/feedrelay/{ver.replace('.', '')}",
            }
        )
    en_text, _ = llm.build_digest_categorized(posts_en, [], days=7)
    line = [ln for ln in en_text.splitlines() if ln.startswith("▪️ <b>OpenClaw:</b>")][0]
    assert "Released:" in line
    assert line.count("<a href=") <= 3
    assert "+2 more" not in line


def test_compact_clause_trims_dangling_tail_en():
    out = llm._compact_clause_text(
        "Google has launched Gemini 3.1 Pro, achieving a score of 77.1 percent on the",
        "Gemini",
        "en",
    )
    assert not out.lower().endswith(" on the")


def test_compact_clause_removes_date_tail_en():
    out = llm._compact_clause_text(
        "OpenClaw released version v2026.2.21-beta.1 on February 21, 2026",
        "OpenClaw",
        "en",
    )
    assert "February 21" not in out


def test_compact_release_clause_uses_source_link_when_post_link_missing():
    rows = [
        {
            "one": "OpenClaw released version v2026.2.21-beta.1 with CI update",
            "post_link": "https://example.com/openclaw/release",
            "score": 3.0,
            "idx": 0,
        },
        {
            "one": "OpenClaw released version v2026.2.22 with routing fixes",
            "post_link": "https://example.com/openclaw/release2",
            "score": 2.9,
            "idx": 1,
        },
    ]
    clause, _rest = llm._build_compact_release_clause(rows, "en")
    assert 'v2026.2.21-beta.1' in clause
    assert 'href="https://example.com/openclaw/release"' in clause


def test_normalize_digest_tense_en():
    text = "Anthropic announces a new model update."
    out = llm._normalize_digest_tense(text, "en")
    assert "announced" in out.lower()


def test_normalize_digest_tense_respects_force_flag(monkeypatch):
    monkeypatch.setattr(llm, "DIGEST_FORCE_PAST_TENSE", False)
    text = "Anthropic announces a new model update."
    out = llm._normalize_digest_tense(text, "en")
    assert out == text


def test_bad_clause_events_fall_back_to_raw_normalized_oneliner(monkeypatch):
    monkeypatch.setattr(llm, "OPENAI_API_KEY", "")
    posts_en = [
        {
            "one_liner": "Google for Education in partnership with ISTE+ASCD launched",
            "source_link": "https://example.com/gemini/edu",
            "post_url": "https://t.me/feedrelay/1201",
        }
    ]
    posts_ru = [
        {
            "one_liner": "Google for Education в партнерстве с ISTE+ASCD запустила",
            "source_link": "https://example.com/gemini/edu",
            "post_url": "https://t.me/feedrelayru/1202",
        }
    ]
    en_text, ru_text = llm.build_digest_categorized(posts_en, posts_ru, days=7)
    stats = llm.get_last_digest_pipeline_stats()
    assert stats.get("dropped_bad_clause", 0) == 0
    assert stats.get("raw_clause_fallback", 0) >= 1
    assert "Google for Education" in en_text
    assert "Google for Education" in ru_text
    assert "announced an update" not in en_text.lower()
    assert "объявила обновление" not in ru_text.lower()


def test_build_digest_categorized_includes_high_score_single_lane_top_story(monkeypatch):
    monkeypatch.setattr(llm, "OPENAI_API_KEY", "")
    monkeypatch.setattr(llm, "DIGEST_EN_RU_PARITY_ENABLED", True)
    monkeypatch.setattr(llm, "DIGEST_INCLUDE_ALL_EVENTS", False)
    monkeypatch.setattr(llm, "DIGEST_KEY_MAX_ITEMS", 4)
    posts_en = [
        {
            "one_liner": "OpenAI launched shared feature A",
            "source_link": "https://example.com/shared-a",
            "post_url": "https://t.me/feedrelay/501",
        },
        {
            "one_liner": "OpenAI raised $40 billion in new funding round led by SoftBank",
            "source_link": "https://example.com/openai/funding",
            "post_url": "https://t.me/feedrelay/502",
        },
    ]
    posts_ru = [
        {
            "one_liner": "OpenAI запустила общую функцию A",
            "source_link": "https://example.com/shared-a",
            "post_url": "https://t.me/feedrelayru/601",
        }
    ]

    en_text, ru_text = llm.build_digest_categorized(posts_en, posts_ru, days=7)
    stats = llm.get_last_digest_pipeline_stats()

    assert "40 billion" in en_text
    assert "общую функцию A" in ru_text
    assert "40 billion" not in ru_text
    assert stats.get("single_lane_selected", 0) >= 1


def test_build_digest_categorized_keeps_low_signal_single_lane_out_of_parity_top_stories(monkeypatch):
    monkeypatch.setattr(llm, "OPENAI_API_KEY", "")
    monkeypatch.setattr(llm, "DIGEST_EN_RU_PARITY_ENABLED", True)
    monkeypatch.setattr(llm, "DIGEST_INCLUDE_ALL_EVENTS", False)
    monkeypatch.setattr(llm, "DIGEST_KEY_MAX_ITEMS", 4)
    posts_en = [
        {
            "one_liner": "OpenAI launched shared feature A",
            "source_link": "https://example.com/shared-a",
            "post_url": "https://t.me/feedrelay/501",
        },
        {
            "one_liner": "OpenAI launched EN-only feature B",
            "source_link": "https://example.com/en-only-b",
            "post_url": "https://t.me/feedrelay/502",
        },
    ]
    posts_ru = [
        {
            "one_liner": "OpenAI запустила общую функцию A",
            "source_link": "https://example.com/shared-a",
            "post_url": "https://t.me/feedrelayru/601",
        },
        {
            "one_liner": "OpenAI запустила только RU функцию C",
            "source_link": "https://example.com/ru-only-c",
            "post_url": "https://t.me/feedrelayru/602",
        },
    ]

    en_text, ru_text = llm.build_digest_categorized(posts_en, posts_ru, days=7)

    assert "launched</a> shared feature" in en_text
    assert "запустила</a> общую функцию" in ru_text
    assert "EN-only feature B" not in en_text
    assert "только RU функцию C" not in ru_text


def test_build_digest_compact_mode_skips_llm_categorize_call(monkeypatch):
    monkeypatch.setattr(llm, "OPENAI_API_KEY", "")

    def _boom(_posts):
        raise AssertionError("compact mode must not call _categorize_posts_llm")

    monkeypatch.setattr(llm, "_categorize_posts_llm", _boom)
    posts_en = [
        {
            "one_liner": "OpenAI launched a new coding API for enterprises",
            "source_link": "https://example.com/openai/api",
            "post_url": "https://t.me/feedrelay/9001",
        }
    ]
    en_text, _ = llm.build_digest_categorized(posts_en, [], days=7)
    assert "OpenAI" in en_text


def test_build_digest_categorized_reassigns_display_category_from_actual_clause(monkeypatch):
    monkeypatch.setattr(llm, "OPENAI_API_KEY", "")
    monkeypatch.setattr(llm, "DIGEST_EN_RU_PARITY_ENABLED", True)
    monkeypatch.setattr(llm, "DIGEST_INCLUDE_ALL_EVENTS", False)
    posts_en = [
        {
            "one_liner": "Anthropic made Claude Memory free for all users, while Google launched Gemini 3 in preview",
            "source_link": "https://x.com/example/roundup-1",
            "post_url": "https://t.me/feedrelay/9010",
        }
    ]
    posts_ru = [
        {
            "one_liner": "Anthropic сделала Claude Memory бесплатной для всех пользователей, в то время как Google запустила Gemini 3 в превью",
            "source_link": "https://x.com/example/roundup-1",
            "post_url": "https://t.me/feedrelayru/9011",
        }
    ]

    en_text, ru_text = llm.build_digest_categorized(posts_en, posts_ru, days=7)

    assert "<b>Anthropic:</b>" not in en_text
    assert "<b>Anthropic:</b>" not in ru_text
    assert "<b>Gemini:</b>" in en_text
    assert "<b>Gemini:</b>" in ru_text


def test_build_digest_categorized_collapses_same_event_duplicates_within_category(monkeypatch):
    monkeypatch.setattr(llm, "OPENAI_API_KEY", "")
    monkeypatch.setattr(llm, "DIGEST_EN_RU_PARITY_ENABLED", True)
    monkeypatch.setattr(llm, "DIGEST_INCLUDE_ALL_EVENTS", False)
    monkeypatch.setattr(llm, "DIGEST_KEY_MAX_ITEMS", 6)
    posts_en = [
        {
            "one_liner": "OpenAI launched Codex Security, an AI agent that scanned 1.2 million commits",
            "source_link": "https://example.com/codex-security-a",
            "post_url": "https://t.me/feedrelay/9201",
        },
        {
            "one_liner": "OpenAI introduced Codex Security, an AI application security agent for software projects",
            "source_link": "https://example.com/codex-security-b",
            "post_url": "https://t.me/feedrelay/9202",
        },
        {
            "one_liner": "Meta signed a multi-year AI licensing deal with News Corp worth up to $50 million annually",
            "source_link": "https://example.com/meta-news-corp",
            "post_url": "https://t.me/feedrelay/9203",
        },
    ]
    posts_ru = [
        {
            "one_liner": "OpenAI запустила Codex Security, ИИ-агента для поиска уязвимостей в софте",
            "source_link": "https://example.com/codex-security-a",
            "post_url": "https://t.me/feedrelayru/9301",
        },
        {
            "one_liner": "OpenAI представила Codex Security, ИИ-агента безопасности приложений для проектов",
            "source_link": "https://example.com/codex-security-b",
            "post_url": "https://t.me/feedrelayru/9302",
        },
        {
            "one_liner": "Meta подписала многолетнее соглашение о лицензировании ИИ с News Corp на сумму до $50 миллионов в год",
            "source_link": "https://example.com/meta-news-corp",
            "post_url": "https://t.me/feedrelayru/9303",
        },
    ]

    en_text, ru_text = llm.build_digest_categorized(posts_en, posts_ru, days=7)

    assert en_text.count("Codex Security") == 1
    assert ru_text.count("Codex Security") == 1
    assert "News Corp" in en_text
    assert "News Corp" in ru_text


def test_build_digest_categorized_adaptive_fill_uses_free_visible_budget(monkeypatch):
    monkeypatch.setattr(llm, "OPENAI_API_KEY", "")
    monkeypatch.setattr(llm, "DIGEST_EN_RU_PARITY_ENABLED", True)
    monkeypatch.setattr(llm, "DIGEST_INCLUDE_ALL_EVENTS", False)
    monkeypatch.setattr(llm, "DIGEST_KEY_MAX_ITEMS", 2)
    posts_en = [
        {
            "one_liner": "OpenAI launched Codex Security, an AI agent for vulnerability detection",
            "source_link": "https://example.com/openai/codex-security",
            "post_url": "https://t.me/feedrelay/9401",
        },
        {
            "one_liner": "Anthropic launched an AI job displacement detector with labor-market signals",
            "source_link": "https://example.com/anthropic/jobs",
            "post_url": "https://t.me/feedrelay/9402",
        },
        {
            "one_liner": "Google launched Android Bench to evaluate AI models for Android development",
            "source_link": "https://example.com/google/android-bench",
            "post_url": "https://t.me/feedrelay/9403",
        },
        {
            "one_liner": "Meta signed a multi-year AI licensing deal with News Corp",
            "source_link": "https://example.com/meta/news-corp",
            "post_url": "https://t.me/feedrelay/9404",
        },
        {
            "one_liner": "NVIDIA introduced the nel-assistant agent skill for LLM evaluations",
            "source_link": "https://example.com/nvidia/nel-assistant",
            "post_url": "https://t.me/feedrelay/9405",
        },
    ]
    posts_ru = [
        {
            "one_liner": "OpenAI запустила Codex Security, ИИ-агента для поиска уязвимостей",
            "source_link": "https://example.com/openai/codex-security",
            "post_url": "https://t.me/feedrelayru/9501",
        },
        {
            "one_liner": "Anthropic запустила детектор вытеснения рабочих мест с помощью ИИ",
            "source_link": "https://example.com/anthropic/jobs",
            "post_url": "https://t.me/feedrelayru/9502",
        },
        {
            "one_liner": "Google запустил Android Bench для оценки ИИ-моделей в разработке под Android",
            "source_link": "https://example.com/google/android-bench",
            "post_url": "https://t.me/feedrelayru/9503",
        },
        {
            "one_liner": "Meta подписала многолетнее соглашение о лицензировании ИИ с News Corp",
            "source_link": "https://example.com/meta/news-corp",
            "post_url": "https://t.me/feedrelayru/9504",
        },
        {
            "one_liner": "NVIDIA представила навык агента nel-assistant для оценки LLM",
            "source_link": "https://example.com/nvidia/nel-assistant",
            "post_url": "https://t.me/feedrelayru/9505",
        },
    ]

    en_text, ru_text = llm.build_digest_categorized(posts_en, posts_ru, days=7)
    stats = llm.get_last_digest_pipeline_stats()

    assert stats.get("adaptive_fill_added", 0) >= 1
    assert stats.get("top_story_events", 0) > 2
    assert "News Corp" in en_text or "Android Bench" in en_text or "nel-assistant" in en_text
    assert "News Corp" in ru_text or "Android Bench" in ru_text or "nel-assistant" in ru_text


def test_build_digest_categorized_default_recall_exceeds_legacy_28_visible_bullets(monkeypatch):
    monkeypatch.setattr(llm, "OPENAI_API_KEY", "")
    monkeypatch.setattr(llm, "DIGEST_EN_RU_PARITY_ENABLED", True)

    companies = [
        "OpenAI",
        "Anthropic",
        "Gemini",
        "Meta",
        "Microsoft",
        "NVIDIA",
        "Cursor",
        "OpenClaw",
    ]
    actions = [
        (
            "{company} launched {code} workflow builder for analysts",
            "{company} запустила {code} workflow builder для аналитиков",
            "launch",
        ),
        (
            "{company} introduced {code} review agent for repos",
            "{company} представила {code} review-агента для репозиториев",
            "review",
        ),
        (
            "{company} opened {code} audit dashboard for teams",
            "{company} открыла {code} audit dashboard для команд",
            "audit",
        ),
        (
            "{company} signed {code} support deal with banks",
            "{company} подписала {code} соглашение поддержки с банками",
            "deal",
        ),
    ]

    posts_en = []
    posts_ru = []
    for company_idx, company in enumerate(companies):
        company_slug = company.lower().replace(" ", "-")
        for action_idx, (tmpl_en, tmpl_ru, action_slug) in enumerate(actions):
            code = f"{company_slug[:4]}-{action_idx + 1}"
            source_link = f"https://example.com/{company_slug}/{action_slug}-{action_idx + 1}"
            posts_en.append(
                {
                    "one_liner": tmpl_en.format(company=company, code=code),
                    "source_link": source_link,
                    "post_url": f"https://t.me/feedrelay/{company_idx * 10 + action_idx + 1}",
                }
            )
            posts_ru.append(
                {
                    "one_liner": tmpl_ru.format(company=company, code=code),
                    "source_link": source_link,
                    "post_url": f"https://t.me/feedrelayru/{company_idx * 10 + action_idx + 1}",
                }
            )

    en_text, ru_text = llm.build_digest_categorized(posts_en, posts_ru, days=7)

    assert _count_digest_events(en_text) > 28
    assert _count_digest_events(ru_text) > 28
    assert llm._visible_text_len(en_text) <= llm.DIGEST_MAX_VISIBLE_CHARS
    assert llm._visible_text_len(ru_text) <= llm.DIGEST_MAX_VISIBLE_CHARS


def test_build_digest_categorized_editorial_filters_low_signal_fillers(monkeypatch):
    monkeypatch.setattr(llm, "OPENAI_API_KEY", "")
    posts_en = [
        {
            "one_liner": "Apple introduced its cheapest MacBook with Apple Intelligence shortcuts.",
            "source_link": "https://example.com/apple/macbook",
            "post_url": "https://t.me/feedrelay/9101",
        },
        {
            "one_liner": "Hugging Face introduced Modular Diffusers as a community resource for diffusion pipelines.",
            "source_link": "https://example.com/hf/modular-diffusers",
            "post_url": "https://t.me/feedrelay/9102",
        },
        {
            "one_liner": "OpenAI introduced Codex Security after scanning 1.2 million commits and finding 792 critical vulnerabilities.",
            "source_link": "https://example.com/openai/codex-security",
            "post_url": "https://t.me/feedrelay/9103",
        },
        {
            "one_liner": "Anthropic introduced observed exposure as a measure of AI job displacement risk across occupations.",
            "source_link": "https://example.com/anthropic/observed-exposure",
            "post_url": "https://t.me/feedrelay/9104",
        },
        {
            "one_liner": "Meta signed a multi-year AI licensing deal with News Corp worth up to $50 million annually.",
            "source_link": "https://example.com/meta/newscorp",
            "post_url": "https://t.me/feedrelay/9105",
        },
        {
            "one_liner": "Google launched Android Bench to evaluate AI models for Android development.",
            "source_link": "https://example.com/google/android-bench",
            "post_url": "https://t.me/feedrelay/9106",
        },
    ]
    posts_ru = [
        {
            "one_liner": "Apple представила свой самый дешевый MacBook с ярлыками Apple Intelligence.",
            "source_link": "https://example.com/apple/macbook",
            "post_url": "https://t.me/feedrelayru/9201",
        },
        {
            "one_liner": "Hugging Face представила Modular Diffusers как комьюнити-ресурс для diffusion pipelines.",
            "source_link": "https://example.com/hf/modular-diffusers",
            "post_url": "https://t.me/feedrelayru/9202",
        },
        {
            "one_liner": "OpenAI представила Codex Security после анализа 1,2 миллиона коммитов и выявления 792 критических уязвимостей.",
            "source_link": "https://example.com/openai/codex-security",
            "post_url": "https://t.me/feedrelayru/9203",
        },
        {
            "one_liner": "Anthropic представила observed exposure как метрику риска вытеснения профессий искусственным интеллектом.",
            "source_link": "https://example.com/anthropic/observed-exposure",
            "post_url": "https://t.me/feedrelayru/9204",
        },
        {
            "one_liner": "Meta подписала многолетнее соглашение о лицензировании ИИ с News Corp стоимостью до 50 миллионов долларов в год.",
            "source_link": "https://example.com/meta/newscorp",
            "post_url": "https://t.me/feedrelayru/9205",
        },
        {
            "one_liner": "Google запустила Android Bench для оценки моделей ИИ в Android-разработке.",
            "source_link": "https://example.com/google/android-bench",
            "post_url": "https://t.me/feedrelayru/9206",
        },
    ]

    en_text, ru_text = llm.build_digest_categorized_editorial(posts_en, posts_ru, days=7)

    assert "cheapest MacBook" not in en_text
    assert "самый дешевый MacBook" not in ru_text
    assert "Modular Diffusers" not in en_text
    assert "Top stories" in en_text
    assert "Research &amp; benchmarks" in en_text
    assert "Policy &amp; security" in en_text
    assert "Market &amp; deals" in en_text
    assert "Главное" in ru_text


def test_build_digest_categorized_editorial_keeps_research_and_policy_sections(monkeypatch):
    monkeypatch.setattr(llm, "OPENAI_API_KEY", "")
    posts_en = [
        {"one_liner": "OpenAI released GPT-5.4 with 1 million token context for professional workflows.", "source_link": "https://example.com/openai/gpt54", "post_url": "https://t.me/feedrelay/9301"},
        {"one_liner": "Google launched Android Bench to evaluate AI models for Android development.", "source_link": "https://example.com/google/android-bench", "post_url": "https://t.me/feedrelay/9302"},
        {"one_liner": "Luma launched Luma Agents for generating text, images, video and audio in one workflow.", "source_link": "https://example.com/luma/agents", "post_url": "https://t.me/feedrelay/9303"},
        {"one_liner": "NVIDIA introduced nel-assistant to run LLM evaluations in minutes without YAML files.", "source_link": "https://example.com/nvidia/nel-assistant", "post_url": "https://t.me/feedrelay/9304"},
        {"one_liner": "Anthropic introduced observed exposure to measure AI job displacement risk across occupations.", "source_link": "https://example.com/anthropic/observed-exposure", "post_url": "https://t.me/feedrelay/9305"},
        {"one_liner": "OpenAI signed a Pentagon contract to deploy frontier AI systems in secure environments.", "source_link": "https://example.com/openai/pentagon", "post_url": "https://t.me/feedrelay/9306"},
        {"one_liner": "Rowspace launched with $50 million in funding to build AI tools for private equity.", "source_link": "https://example.com/rowspace/launch", "post_url": "https://t.me/feedrelay/9307"},
    ]
    posts_ru = [
        {"one_liner": "OpenAI выпустила GPT-5.4 с контекстом в 1 миллион токенов для профессиональных workflow.", "source_link": "https://example.com/openai/gpt54", "post_url": "https://t.me/feedrelayru/9401"},
        {"one_liner": "Google запустила Android Bench для оценки моделей ИИ в Android-разработке.", "source_link": "https://example.com/google/android-bench", "post_url": "https://t.me/feedrelayru/9402"},
        {"one_liner": "Luma запустила Luma Agents для генерации текста, изображений, видео и аудио в одном workflow.", "source_link": "https://example.com/luma/agents", "post_url": "https://t.me/feedrelayru/9403"},
        {"one_liner": "NVIDIA представила nel-assistant для проведения оценок LLM без ручного YAML.", "source_link": "https://example.com/nvidia/nel-assistant", "post_url": "https://t.me/feedrelayru/9404"},
        {"one_liner": "Anthropic представила observed exposure для оценки риска вытеснения профессий искусственным интеллектом.", "source_link": "https://example.com/anthropic/observed-exposure", "post_url": "https://t.me/feedrelayru/9405"},
        {"one_liner": "OpenAI подписала контракт с Пентагоном на развёртывание frontier AI-систем в защищённых средах.", "source_link": "https://example.com/openai/pentagon", "post_url": "https://t.me/feedrelayru/9406"},
        {"one_liner": "Rowspace запустилась с финансированием в 50 миллионов долларов для AI-инструментов в private equity.", "source_link": "https://example.com/rowspace/launch", "post_url": "https://t.me/feedrelayru/9407"},
    ]

    en_text, ru_text = llm.build_digest_categorized_editorial(posts_en, posts_ru, days=7)

    assert "Research &amp; benchmarks" in en_text
    assert "Policy &amp; security" in en_text
    assert "observed exposure" in en_text
    assert "Pentagon contract" in en_text or "Pentagon" in en_text
    assert "Ресерч и бенчмарки" in ru_text
    assert "Политика и безопасность" in ru_text


def test_build_digest_categorized_editorial_caps_actor_to_two_clauses(monkeypatch):
    monkeypatch.setattr(llm, "OPENAI_API_KEY", "")
    posts_en = [
        {"one_liner": "OpenAI released GPT-5.4 with faster coding and 1 million token context.", "source_link": "https://example.com/openai/gpt54", "post_url": "https://t.me/feedrelay/9501"},
        {"one_liner": "OpenAI introduced Codex Security after finding 792 critical vulnerabilities across 1.2 million commits.", "source_link": "https://example.com/openai/codex-security", "post_url": "https://t.me/feedrelay/9502"},
        {"one_liner": "OpenAI signed a Pentagon contract to deploy frontier AI systems in secure environments.", "source_link": "https://example.com/openai/pentagon", "post_url": "https://t.me/feedrelay/9503"},
        {"one_liner": "Anthropic introduced observed exposure to measure AI job displacement risk across occupations.", "source_link": "https://example.com/anthropic/observed-exposure", "post_url": "https://t.me/feedrelay/9504"},
        {"one_liner": "Meta signed a multi-year AI licensing deal with News Corp worth up to $50 million annually.", "source_link": "https://example.com/meta/newscorp", "post_url": "https://t.me/feedrelay/9505"},
        {"one_liner": "Google launched Android Bench to evaluate AI models for Android development.", "source_link": "https://example.com/google/android-bench", "post_url": "https://t.me/feedrelay/9506"},
        {"one_liner": "Rowspace launched with $50 million in funding to build AI tools for private equity.", "source_link": "https://example.com/rowspace/launch", "post_url": "https://t.me/feedrelay/9507"},
    ]
    posts_ru = [
        {"one_liner": "OpenAI выпустила GPT-5.4 с более быстрым кодингом и контекстом в 1 миллион токенов.", "source_link": "https://example.com/openai/gpt54", "post_url": "https://t.me/feedrelayru/9601"},
        {"one_liner": "OpenAI представила Codex Security после выявления 792 критических уязвимостей в 1,2 миллиона коммитов.", "source_link": "https://example.com/openai/codex-security", "post_url": "https://t.me/feedrelayru/9602"},
        {"one_liner": "OpenAI подписала контракт с Пентагоном на развёртывание frontier AI-систем в защищённых средах.", "source_link": "https://example.com/openai/pentagon", "post_url": "https://t.me/feedrelayru/9603"},
        {"one_liner": "Anthropic представила observed exposure для оценки риска вытеснения профессий искусственным интеллектом.", "source_link": "https://example.com/anthropic/observed-exposure", "post_url": "https://t.me/feedrelayru/9604"},
        {"one_liner": "Meta подписала многолетнее соглашение о лицензировании ИИ с News Corp стоимостью до 50 миллионов долларов в год.", "source_link": "https://example.com/meta/newscorp", "post_url": "https://t.me/feedrelayru/9605"},
        {"one_liner": "Google запустила Android Bench для оценки моделей ИИ в Android-разработке.", "source_link": "https://example.com/google/android-bench", "post_url": "https://t.me/feedrelayru/9606"},
        {"one_liner": "Rowspace запустилась с финансированием в 50 миллионов долларов для AI-инструментов в private equity.", "source_link": "https://example.com/rowspace/launch", "post_url": "https://t.me/feedrelayru/9607"},
    ]

    en_text, _ru_text = llm.build_digest_categorized_editorial(posts_en, posts_ru, days=7)

    kept_openai = sum(
        1
        for token in ("GPT-5.4", "Codex Security", "Pentagon contract")
        if token in en_text
    )
    assert kept_openai == 2


def test_build_digest_categorized_editorial_respects_budget_and_parity(monkeypatch):
    monkeypatch.setattr(llm, "OPENAI_API_KEY", "")
    posts_en = [
        {"one_liner": "OpenAI released GPT-5.4 with faster coding and 1 million token context.", "source_link": "https://example.com/openai/gpt54", "post_url": "https://t.me/feedrelay/9701"},
        {"one_liner": "Google launched Android Bench to evaluate AI models for Android development.", "source_link": "https://example.com/google/android-bench", "post_url": "https://t.me/feedrelay/9702"},
        {"one_liner": "Anthropic introduced observed exposure to measure AI job displacement risk across occupations.", "source_link": "https://example.com/anthropic/observed-exposure", "post_url": "https://t.me/feedrelay/9703"},
        {"one_liner": "Meta signed a multi-year AI licensing deal with News Corp worth up to $50 million annually.", "source_link": "https://example.com/meta/newscorp", "post_url": "https://t.me/feedrelay/9704"},
        {"one_liner": "AWS launched Amazon Connect Health to automate administrative healthcare tasks.", "source_link": "https://example.com/aws/connect-health", "post_url": "https://t.me/feedrelay/9705"},
        {"one_liner": "Luma launched Luma Agents for generating text, images, video and audio in one workflow.", "source_link": "https://example.com/luma/agents", "post_url": "https://t.me/feedrelay/9706"},
        {"one_liner": "NVIDIA introduced nel-assistant to run LLM evaluations in minutes without YAML files.", "source_link": "https://example.com/nvidia/nel-assistant", "post_url": "https://t.me/feedrelay/9707"},
        {"one_liner": "Rowspace launched with $50 million in funding to build AI tools for private equity.", "source_link": "https://example.com/rowspace/launch", "post_url": "https://t.me/feedrelay/9708"},
        {"one_liner": "Decagon completed a tender offer at a $4.5 billion valuation after tripling from its previous round.", "source_link": "https://example.com/decagon/tender", "post_url": "https://t.me/feedrelay/9709"},
        {"one_liner": "Google signed a White House accessibility pledge covering 100% of data center electricity usage.", "source_link": "https://example.com/google/white-house", "post_url": "https://t.me/feedrelay/9710"},
        {"one_liner": "OpenAI introduced Codex Security after finding 792 critical vulnerabilities across 1.2 million commits.", "source_link": "https://example.com/openai/codex-security", "post_url": "https://t.me/feedrelay/9711"},
        {"one_liner": "Cursor surpassed $2 billion in annualized revenue after doubling its run rate in three months.", "source_link": "https://example.com/cursor/arr", "post_url": "https://t.me/feedrelay/9712"},
    ]
    posts_ru = [
        {"one_liner": "OpenAI выпустила GPT-5.4 с более быстрым кодингом и контекстом в 1 миллион токенов.", "source_link": "https://example.com/openai/gpt54", "post_url": "https://t.me/feedrelayru/9801"},
        {"one_liner": "Google запустила Android Bench для оценки моделей ИИ в Android-разработке.", "source_link": "https://example.com/google/android-bench", "post_url": "https://t.me/feedrelayru/9802"},
        {"one_liner": "Anthropic представила observed exposure для оценки риска вытеснения профессий искусственным интеллектом.", "source_link": "https://example.com/anthropic/observed-exposure", "post_url": "https://t.me/feedrelayru/9803"},
        {"one_liner": "Meta подписала многолетнее соглашение о лицензировании ИИ с News Corp стоимостью до 50 миллионов долларов в год.", "source_link": "https://example.com/meta/newscorp", "post_url": "https://t.me/feedrelayru/9804"},
        {"one_liner": "AWS запустила Amazon Connect Health для автоматизации административных задач в здравоохранении.", "source_link": "https://example.com/aws/connect-health", "post_url": "https://t.me/feedrelayru/9805"},
        {"one_liner": "Luma запустила Luma Agents для генерации текста, изображений, видео и аудио в одном workflow.", "source_link": "https://example.com/luma/agents", "post_url": "https://t.me/feedrelayru/9806"},
        {"one_liner": "NVIDIA представила nel-assistant для проведения оценок LLM без ручного YAML.", "source_link": "https://example.com/nvidia/nel-assistant", "post_url": "https://t.me/feedrelayru/9807"},
        {"one_liner": "Rowspace запустилась с финансированием в 50 миллионов долларов для AI-инструментов в private equity.", "source_link": "https://example.com/rowspace/launch", "post_url": "https://t.me/feedrelayru/9808"},
        {"one_liner": "Decagon провела tender offer при оценке в 4,5 миллиарда долларов после утроения стоимости компании.", "source_link": "https://example.com/decagon/tender", "post_url": "https://t.me/feedrelayru/9809"},
        {"one_liner": "Google подписала обязательство перед Белым домом по покрытию 100% энергопотребления дата-центров.", "source_link": "https://example.com/google/white-house", "post_url": "https://t.me/feedrelayru/9810"},
        {"one_liner": "OpenAI представила Codex Security после выявления 792 критических уязвимостей в 1,2 миллиона коммитов.", "source_link": "https://example.com/openai/codex-security", "post_url": "https://t.me/feedrelayru/9811"},
        {"one_liner": "Cursor превысила $2 миллиарда годовой выручки после удвоения run rate за три месяца.", "source_link": "https://example.com/cursor/arr", "post_url": "https://t.me/feedrelayru/9812"},
    ]

    en_text, ru_text = llm.build_digest_categorized_editorial(posts_en, posts_ru, days=7)
    stats = llm.get_last_digest_pipeline_stats()

    assert stats.get("render_mode") == "editorial"
    assert stats.get("editorial_section_count_en", 0) >= 4
    assert stats.get("editorial_section_count_en") == stats.get("editorial_section_count_ru")
    assert stats.get("editorial_clause_count_en") == stats.get("editorial_clause_count_ru")
    assert llm._visible_text_len(en_text) <= llm.DIGEST_MAX_VISIBLE_CHARS
    assert llm._visible_text_len(ru_text) <= llm.DIGEST_MAX_VISIBLE_CHARS


# --- Гарантии дайджеста (инварианты, проверяемые тестами) ---

def test_digest_guarantee_visible_length_under_2048(monkeypatch):
    """Гарантия: видимый текст дайджеста не превышает 2048 символов (лимит Telegram)."""
    monkeypatch.setattr(llm, "OPENAI_API_KEY", "")
    posts_en = []
    posts_ru = []
    for i in range(80):
        posts_en.append(
            {
                "one_liner": f"Company {i} launched a new AI feature for developers and enterprises with improved performance.",
                "source_link": f"https://example.com/news/{i}",
                "post_url": f"https://t.me/feedrelay/{1000 + i}",
            }
        )
        posts_ru.append(
            {
                "one_liner": f"Компания {i} запустила новую ИИ-функцию для разработчиков и предприятий.",
                "source_link": f"https://example.com/news/{i}",
                "post_url": f"https://t.me/feedrelayru/{2000 + i}",
            }
        )
    en_text, ru_text = llm.build_digest_categorized(posts_en, posts_ru, days=7)
    en_len = llm._visible_text_len(en_text)
    ru_len = llm._visible_text_len(ru_text)
    assert en_len <= 2048, f"EN digest visible length {en_len} > 2048"
    assert ru_len <= 2048, f"RU digest visible length {ru_len} > 2048"


def test_digest_guarantee_no_forbidden_trailing_words(monkeypatch):
    """Гарантия: в дайджесте нет обрубков — ни один клауз не заканчивается на link, due, omitting, подчеркивает, утверждает."""
    monkeypatch.setattr(llm, "OPENAI_API_KEY", "")
    posts_en = [
        {"one_liner": "OpenAI released GPT-5 with new capabilities.", "source_link": "https://example.com/1", "post_url": "https://t.me/feedrelay/1"},
        {"one_liner": "Anthropic announced Claude 4 for enterprises.", "source_link": "https://example.com/2", "post_url": "https://t.me/feedrelay/2"},
    ]
    posts_ru = [
        {"one_liner": "OpenAI выпустила GPT-5 с новыми возможностями.", "source_link": "https://example.com/1", "post_url": "https://t.me/feedrelayru/1"},
        {"one_liner": "Anthropic объявила о Claude 4 для предприятий.", "source_link": "https://example.com/2", "post_url": "https://t.me/feedrelayru/2"},
    ]
    en_text, ru_text = llm.build_digest_categorized(posts_en, posts_ru, days=7)
    forbidden_en = (" link", " due", " omitting", " introduced")
    forbidden_ru = (" подчеркивает", " утверждает", " link", " due")
    for line in en_text.splitlines():
        plain = re.sub(r"<[^>]+>", "", line).strip()
        if ":" in plain and "▪️" in plain:
            clauses = [c.strip() for c in plain.split(":", 1)[-1].split(";") if c.strip()]
            for c in clauses:
                for bad in forbidden_en:
                    assert not c.rstrip().endswith(bad.strip()), f"EN clause ends with forbidden: ...{bad}"
    for line in ru_text.splitlines():
        plain = re.sub(r"<[^>]+>", "", line).strip()
        if ":" in plain and ("▪️" in plain or "💸" in plain):
            clauses = [c.strip() for c in plain.split(":", 1)[-1].split(";") if c.strip()]
            for c in clauses:
                for bad in forbidden_ru:
                    assert not c.rstrip().endswith(bad.strip()), f"RU clause ends with forbidden: ...{bad}"
