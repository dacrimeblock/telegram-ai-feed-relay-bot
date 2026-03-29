# -*- coding: utf-8 -*-
"""LLM facade — thin re-export layer with monkeypatch propagation.

All implementation lives in submodules:
- llm_text: text utilities, HTML, images, Nitter, article fetching
- llm_oneliner: one-liner generation (EN/RU), Telegraph rewrites
- llm_hf: HuggingFace paper translation
- llm_digest: digest building, categorization, X thread

This module re-exports public symbols so that existing ``from llm import ...``
continues to work without changes.  The module-proxy pattern ensures that
``monkeypatch.setattr(llm, "SOME_CONFIG_VAR", value)`` propagates to submodules.
"""
import sys as _sys
import types as _types

from openai import OpenAI  # noqa: F401 — tests patch llm.OpenAI

from openai_client import (  # noqa: F401
    llm_completion_with_retry,
    llm_completion_with_retry_async,
)

import llm_text as _llm_text_mod
import llm_oneliner as _llm_oneliner_mod
import llm_hf as _llm_hf_mod
import llm_digest as _llm_digest_mod
import openai_client as _openai_client_mod

from llm_text import (  # noqa: F401
    HEADERS,
    _EN_CHANNEL_HANDLE_LINE,
    _NITTER_THREAD_CACHE,
    _RU_CHANNEL_HANDLE_LINE,
    _build_nitter_thread_context,
    _clean_nitter_rss_text,
    _decode_html_entities,
    _enrich_primary_text_with_links,
    _extract_client_redirect_target,
    _extract_image_candidates_from_html,
    fetch_all_images_from_page,
    _extract_links_for_enrichment,
    _extract_primary_block,
    _extract_rss_tag,
    _fetch_best_image_from_page,
    _fetch_link_text_for_enrichment,
    _fetch_nitter_rss_items,
    _html_to_text,
    _is_nitter_host,
    _is_reddit_link,
    _is_x_host,
    _log_url,
    _normalize_candidate_link,
    _normalize_image_meta_url,
    _normalize_nitter_context_link,
    _parse_nitter_rss_items,
    _preferred_nitter_base,
    _score_image_candidate,
    _split_status_url_for_thread,
    _strip_emoji_chars,
    _strip_html_blocks,
    _strip_inline_calendar_dates,
    _strip_social_prefix,
    _strip_x_reply_prefix,
    _x_status_context_links,
    fetch_article_text,
    fetch_og_image,
    get_page_response,
)

from llm_oneliner import (  # noqa: F401
    generate_oneliner,
    generate_oneliner_ru,
    generate_oneliner_ru_strict,
    rewrite_ru_article_for_telegraph,
)

from llm_hf import (  # noqa: F401
    translate_hf_item_ru_strict,
    translate_hf_summary_and_effect_ru_strict,
    translate_hf_title_ru_strict,
)

from llm_digest import (  # noqa: F401
    DIGEST_CATEGORIES,
    _DIGEST_ONELINER_MAX_CHARS,
    _build_compact_release_clause,
    _categorize_posts_llm,
    _compact_clause_text,
    _compact_digest_oneliner,
    _digest_date_range_moscow,
    _drop_candidate_index,
    _extract_company_for_investment,
    _extract_release_rollup_entry,
    _infer_digest_category,
    _inline_post_link,
    _is_digest_item_usable,
    _is_investment_item_text,
    _normalize_digest_tense,
    _rebalance_key_posts_for_diversity,
    _select_distinct_aligned_digest_posts,
    _strict_rewrite_event_clause,
    _strip_section_company_prefix,
    _trim_dangling_clause_tail,
    _visible_text_len,
    build_digest_categorized,
    build_digest_categorized_editorial,
    build_digest_x_thread_tweets,
    get_last_digest_pipeline_stats,
)

# Re-export config vars that tests monkeypatch on 'llm' module
from config import (  # noqa: F401
    ARTICLE_LINK_ENRICH_ENABLED,
    ARTICLE_LINK_ENRICH_MAX_LINKS,
    ARTICLE_LINK_ENRICH_MAX_TOTAL_CHARS,
    ARTICLE_LINK_ENRICH_TIMEOUT,
    ARTICLE_LINK_ENRICH_TRIGGER_CHARS,
    DIGEST_COMPACT_MAX_EVENTS_PER_SECTION,
    DIGEST_COMPACT_MAX_LINE_CHARS,
    DIGEST_COMPACT_MAX_RELEASE_VERSIONS,
    DIGEST_COMPACT_SECTIONS_ENABLED,
    DIGEST_DROP_TO_FIT_ENABLED,
    DIGEST_EN_RU_PARITY_ENABLED,
    DIGEST_FORCE_PAST_TENSE,
    DIGEST_INCLUDE_ALL_EVENTS,
    DIGEST_KEY_MAX_ITEMS,
    DIGEST_MAX_ITEMS_PER_CATEGORY,
    DIGEST_MAX_POST_CHARS,
    DIGEST_MAX_VISIBLE_CHARS,
    DIGEST_MIN_ITEMS_TARGET,
    NITTER_BASE_URL,
    NITTER_BASE_URLS,
    OPENAI_API_KEY,
)

# ── Module proxy: propagate monkeypatches to submodules ───────────────────
_LLM_SUBMODULES = [
    _llm_text_mod,
    _llm_oneliner_mod,
    _llm_hf_mod,
    _llm_digest_mod,
    _openai_client_mod,
]


class _LlmModuleProxy(_types.ModuleType):
    """Propagate ``setattr`` to submodules so that monkeypatching ``llm.X`` affects the real code."""

    def __setattr__(self, name, value):
        super().__setattr__(name, value)
        for mod in _LLM_SUBMODULES:
            if hasattr(mod, name):
                try:
                    object.__setattr__(mod, name, value)
                except (TypeError, AttributeError):
                    pass


_proxy = _LlmModuleProxy(__name__)
_proxy.__dict__.update(_sys.modules[__name__].__dict__)
_proxy.__spec__ = getattr(_sys.modules[__name__], "__spec__", None)
_proxy.__file__ = getattr(_sys.modules[__name__], "__file__", None)
_proxy.__loader__ = getattr(_sys.modules[__name__], "__loader__", None)
_sys.modules[__name__] = _proxy
del _proxy
