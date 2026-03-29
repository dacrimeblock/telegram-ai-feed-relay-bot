import asyncio
from types import SimpleNamespace

import publish_orchestrator
from publish_orchestrator import publish_pair_strict


def test_publish_pair_strict_blocks_atomic_on_ru_failure():
    item = SimpleNamespace(
        title="Title",
        link="https://example.com/post",
        description="Desc",
        media_url=None,
        video_url=None,
    )
    calls = {"publish": 0, "moderation": 0, "saved": 0, "translation_fail": 0}

    async def run_blocking(func, /, *args, **kwargs):
        return func(*args, **kwargs)

    def fetch_article_text_fn(*_):
        return "article"

    def generate_oneliner_fn(*_):
        return "EN teaser"

    def generate_oneliner_ru_strict_fn(*_):
        raise RuntimeError("429 insufficient_quota")

    async def build_ready_texts_fn(**_):
        raise AssertionError("must not build texts when RU failed in atomic mode")

    async def publish_ready_en_ru_fn(*_args, **_kwargs):
        calls["publish"] += 1

    def save_published_post_fn(*_args, **_kwargs):
        calls["saved"] += 1

    async def send_to_moderation_fn(**_kwargs):
        calls["moderation"] += 1

    def record_translation_failure_fn(*_args, **_kwargs):
        calls["translation_fail"] += 1

    result = asyncio.run(
        publish_pair_strict(
            context=SimpleNamespace(bot=object()),
            item=item,
            run_blocking=run_blocking,
            fetch_article_text_fn=fetch_article_text_fn,
            generate_oneliner_fn=generate_oneliner_fn,
            generate_oneliner_ru_strict_fn=generate_oneliner_ru_strict_fn,
            build_ready_texts_fn=build_ready_texts_fn,
            publish_ready_en_ru_fn=publish_ready_en_ru_fn,
            save_published_post_fn=save_published_post_fn,
            send_to_moderation_fn=send_to_moderation_fn,
            record_translation_failure_fn=record_translation_failure_fn,
            ready_chat_id="100",
            ready_chat_id_ru="200",
            model_channel="@mpopenai",
            publish_pair_mode="atomic",
            ru_translation_required=True,
            llm_retry_attempts=2,
            llm_retry_backoff_seconds=0.01,
            logger=SimpleNamespace(warning=lambda *a, **k: None),
            source="auto",
        )
    )

    assert result.status == "blocked"
    assert result.reason_code == "RU_TRANSLATION_FAILED"
    assert calls["publish"] == 0
    assert calls["saved"] == 0
    assert calls["moderation"] == 1
    assert calls["translation_fail"] == 1


def test_publish_pair_strict_success_publishes_and_saves():
    item = SimpleNamespace(
        title="Title",
        link="https://example.com/post",
        description="Desc",
        media_url="https://example.com/image.jpg",
        video_url=None,
    )
    calls = {"publish": 0, "saved": 0}

    async def run_blocking(func, /, *args, **kwargs):
        return func(*args, **kwargs)

    def fetch_article_text_fn(*_):
        return "article"

    def generate_oneliner_fn(*_):
        return "EN teaser"

    def generate_oneliner_ru_strict_fn(*_):
        return "RU тизер"

    async def build_ready_texts_fn(**_kwargs):
        return (
            "EN teaser",
            "RU тизер",
            "EN text",
            [],
            "RU текст",
            [],
        )

    async def publish_ready_en_ru_fn(*_args, **_kwargs):
        calls["publish"] += 1

    def save_published_post_fn(*_args, **_kwargs):
        calls["saved"] += 1

    async def send_to_moderation_fn(**_kwargs):
        raise AssertionError("must not send to moderation on successful publish")

    def record_translation_failure_fn(*_args, **_kwargs):
        raise AssertionError("must not record translation failure on success")

    result = asyncio.run(
        publish_pair_strict(
            context=SimpleNamespace(bot=object()),
            item=item,
            run_blocking=run_blocking,
            fetch_article_text_fn=fetch_article_text_fn,
            generate_oneliner_fn=generate_oneliner_fn,
            generate_oneliner_ru_strict_fn=generate_oneliner_ru_strict_fn,
            build_ready_texts_fn=build_ready_texts_fn,
            publish_ready_en_ru_fn=publish_ready_en_ru_fn,
            save_published_post_fn=save_published_post_fn,
            send_to_moderation_fn=send_to_moderation_fn,
            record_translation_failure_fn=record_translation_failure_fn,
            ready_chat_id="100",
            ready_chat_id_ru="200",
            model_channel="@mpopenai",
            publish_pair_mode="atomic",
            ru_translation_required=True,
            llm_retry_attempts=2,
            llm_retry_backoff_seconds=0.01,
            logger=SimpleNamespace(warning=lambda *a, **k: None),
            source="auto",
        )
    )

    assert result.status == "published"
    assert calls["publish"] == 1
    assert calls["saved"] == 2
    assert result.publish_refs == {}


def test_publish_pair_strict_returns_publish_refs():
    item = SimpleNamespace(
        title="Title",
        link="https://example.com/post",
        description="Desc",
        media_url=None,
        video_url=None,
    )

    async def run_blocking(func, /, *args, **kwargs):
        return func(*args, **kwargs)

    def fetch_article_text_fn(*_):
        return "article"

    def generate_oneliner_fn(*_):
        return "EN teaser"

    def generate_oneliner_ru_strict_fn(*_):
        return "RU тизер"

    async def build_ready_texts_fn(**_kwargs):
        return (
            "EN teaser",
            "RU тизер",
            "EN text",
            [],
            "RU текст",
            [],
        )

    async def publish_ready_en_ru_fn(*_args, **_kwargs):
        return {
            "en": {"chat_id": -1001, "message_id": 11, "edit_kind": "text"},
            "ru": {"chat_id": -1002, "message_id": 22, "edit_kind": "caption"},
        }

    def save_published_post_fn(*_args, **_kwargs):
        return None

    async def send_to_moderation_fn(**_kwargs):
        raise AssertionError("must not send to moderation on successful publish")

    def record_translation_failure_fn(*_args, **_kwargs):
        raise AssertionError("must not record translation failure on success")

    result = asyncio.run(
        publish_pair_strict(
            context=SimpleNamespace(bot=object()),
            item=item,
            run_blocking=run_blocking,
            fetch_article_text_fn=fetch_article_text_fn,
            generate_oneliner_fn=generate_oneliner_fn,
            generate_oneliner_ru_strict_fn=generate_oneliner_ru_strict_fn,
            build_ready_texts_fn=build_ready_texts_fn,
            publish_ready_en_ru_fn=publish_ready_en_ru_fn,
            save_published_post_fn=save_published_post_fn,
            send_to_moderation_fn=send_to_moderation_fn,
            record_translation_failure_fn=record_translation_failure_fn,
            ready_chat_id="100",
            ready_chat_id_ru="200",
            model_channel="@mpopenai",
            publish_pair_mode="atomic",
            ru_translation_required=True,
            llm_retry_attempts=2,
            llm_retry_backoff_seconds=0.01,
            logger=SimpleNamespace(warning=lambda *a, **k: None),
            source="auto",
        )
    )

    assert result.status == "published"
    assert result.publish_refs["en"]["message_id"] == 11
    assert result.publish_refs["ru"]["edit_kind"] == "caption"


def test_publish_pair_strict_blocks_promo_after_oneliner():
    item = SimpleNamespace(
        title="Neutral title",
        link="https://example.com/post",
        description="Neutral description",
        media_url=None,
        video_url=None,
    )
    calls = {"publish": 0, "moderation": 0, "saved": 0, "translation_fail": 0}

    async def run_blocking(func, /, *args, **kwargs):
        return func(*args, **kwargs)

    def fetch_article_text_fn(*_):
        return "article"

    def generate_oneliner_fn(*_):
        return "7 days until ticket prices rise for Disrupt 2026"

    def generate_oneliner_ru_strict_fn(*_):
        raise AssertionError("must not translate when promo already blocked")

    async def build_ready_texts_fn(**_):
        raise AssertionError("must not build texts when promo blocked")

    async def publish_ready_en_ru_fn(*_args, **_kwargs):
        calls["publish"] += 1

    def save_published_post_fn(*_args, **_kwargs):
        calls["saved"] += 1

    async def send_to_moderation_fn(**_kwargs):
        calls["moderation"] += 1

    def record_translation_failure_fn(*_args, **_kwargs):
        calls["translation_fail"] += 1

    def is_promo_after_oneliner_fn(_item):
        return True, ["re:countdown_days", "re:ticket_price_rise"]

    result = asyncio.run(
        publish_pair_strict(
            context=SimpleNamespace(bot=object()),
            item=item,
            run_blocking=run_blocking,
            fetch_article_text_fn=fetch_article_text_fn,
            generate_oneliner_fn=generate_oneliner_fn,
            generate_oneliner_ru_strict_fn=generate_oneliner_ru_strict_fn,
            build_ready_texts_fn=build_ready_texts_fn,
            publish_ready_en_ru_fn=publish_ready_en_ru_fn,
            save_published_post_fn=save_published_post_fn,
            send_to_moderation_fn=send_to_moderation_fn,
            record_translation_failure_fn=record_translation_failure_fn,
            ready_chat_id="100",
            ready_chat_id_ru="200",
            model_channel="@mpopenai",
            is_promo_after_oneliner_fn=is_promo_after_oneliner_fn,
            publish_pair_mode="atomic",
            ru_translation_required=True,
            llm_retry_attempts=2,
            llm_retry_backoff_seconds=0.01,
            logger=SimpleNamespace(warning=lambda *a, **k: None),
            source="auto",
        )
    )

    assert result.status == "blocked"
    assert result.reason_code == "PROMO_BLOCKED"
    assert calls["publish"] == 0
    assert calls["saved"] == 0
    assert calls["moderation"] == 1
    assert calls["translation_fail"] == 0


def test_publish_pair_strict_blocks_when_ru_translation_not_cyrillic():
    item = SimpleNamespace(
        title="Title",
        link="https://example.com/post",
        description="Desc",
        media_url=None,
        video_url=None,
    )
    calls = {"publish": 0, "moderation": 0, "saved": 0, "translation_fail": 0}

    async def run_blocking(func, /, *args, **kwargs):
        return func(*args, **kwargs)

    def fetch_article_text_fn(*_):
        return "article"

    def generate_oneliner_fn(*_):
        return "EN teaser"

    def generate_oneliner_ru_strict_fn(*_):
        return "EN teaser unchanged"

    async def build_ready_texts_fn(**_kwargs):
        return (
            "EN teaser",
            "EN teaser unchanged",
            "EN text",
            [],
            "EN teaser unchanged",
            [],
        )

    async def publish_ready_en_ru_fn(*_args, **_kwargs):
        calls["publish"] += 1

    def save_published_post_fn(*_args, **_kwargs):
        calls["saved"] += 1

    async def send_to_moderation_fn(**_kwargs):
        calls["moderation"] += 1

    def record_translation_failure_fn(*_args, **_kwargs):
        calls["translation_fail"] += 1

    result = asyncio.run(
        publish_pair_strict(
            context=SimpleNamespace(bot=object()),
            item=item,
            run_blocking=run_blocking,
            fetch_article_text_fn=fetch_article_text_fn,
            generate_oneliner_fn=generate_oneliner_fn,
            generate_oneliner_ru_strict_fn=generate_oneliner_ru_strict_fn,
            build_ready_texts_fn=build_ready_texts_fn,
            publish_ready_en_ru_fn=publish_ready_en_ru_fn,
            save_published_post_fn=save_published_post_fn,
            send_to_moderation_fn=send_to_moderation_fn,
            record_translation_failure_fn=record_translation_failure_fn,
            ready_chat_id="100",
            ready_chat_id_ru="200",
            model_channel="@mpopenai",
            publish_pair_mode="atomic",
            ru_translation_required=True,
            llm_retry_attempts=1,
            llm_retry_backoff_seconds=0.01,
            logger=SimpleNamespace(warning=lambda *a, **k: None),
            source="auto",
        )
    )

    assert result.status == "blocked"
    assert result.reason_code == "RU_TRANSLATION_FAILED"
    assert calls["publish"] == 0
    assert calls["saved"] == 0
    assert calls["moderation"] == 1
    assert calls["translation_fail"] == 1


def test_publish_pair_strict_blocks_final_news_lane_same_event_duplicate(monkeypatch):
    item = SimpleNamespace(
        title="OpenAI paper on hallucinations",
        link="https://x.com/heynavtoor/status/2030010676157239600",
        description="Desc",
        media_url=None,
        video_url=None,
    )
    calls = {"publish": 0, "saved": 0, "moderation": 0}

    monkeypatch.setattr(publish_orchestrator, "READY_CHAT_ID", "-100111")
    monkeypatch.setattr(publish_orchestrator, "READY_CHAT_ID_RU", "-100222")
    monkeypatch.setattr(publish_orchestrator, "GITHUB_READY_CHAT_ID", "-100999")
    monkeypatch.setattr(publish_orchestrator, "GITHUB_READY_CHAT_ID_RU", "")
    monkeypatch.setattr(publish_orchestrator, "TOPIC_DUPLICATE_GUARD_ENABLED", True)
    monkeypatch.setattr(publish_orchestrator, "is_already_published", lambda _key: False)
    monkeypatch.setattr(
        publish_orchestrator,
        "get_published_posts_since",
        lambda _cutoff: [
            {
                "chat_id": -100111,
                "one_liner": (
                    "OpenAI's research indicates that their language models, including the latest "
                    "o4-mini, hallucinate up to 48% of the time, revealing a fundamental issue "
                    "where models are rewarded for guessing rather than admitting uncertainty."
                ),
                "link": "https://x.com/sapinker/status/2030328024919396500",
                "published_at": publish_orchestrator.time.time() - 60,
            }
        ],
    )

    async def run_blocking(func, /, *args, **kwargs):
        return func(*args, **kwargs)

    def fetch_article_text_fn(*_):
        return "article"

    def generate_oneliner_fn(*_):
        return (
            "OpenAI published a paper revealing that its ChatGPT models consistently hallucinate "
            "information, with the latest o4-mini model fabricating answers 48% of the time, "
            "indicating a fundamental issue in AI response generation."
        )

    def generate_oneliner_ru_strict_fn(*_):
        return "RU тизер"

    async def build_ready_texts_fn(**_kwargs):
        one_liner = generate_oneliner_fn()
        return (
            one_liner,
            "RU тизер",
            "EN text",
            [],
            "RU текст",
            [],
        )

    async def publish_ready_en_ru_fn(*_args, **_kwargs):
        calls["publish"] += 1

    def save_published_post_fn(*_args, **_kwargs):
        calls["saved"] += 1

    async def send_to_moderation_fn(**_kwargs):
        calls["moderation"] += 1

    def record_translation_failure_fn(*_args, **_kwargs):
        raise AssertionError("translation failure should not be recorded")

    result = asyncio.run(
        publish_pair_strict(
            context=SimpleNamespace(bot=object()),
            item=item,
            run_blocking=run_blocking,
            fetch_article_text_fn=fetch_article_text_fn,
            generate_oneliner_fn=generate_oneliner_fn,
            generate_oneliner_ru_strict_fn=generate_oneliner_ru_strict_fn,
            build_ready_texts_fn=build_ready_texts_fn,
            publish_ready_en_ru_fn=publish_ready_en_ru_fn,
            save_published_post_fn=save_published_post_fn,
            send_to_moderation_fn=send_to_moderation_fn,
            record_translation_failure_fn=record_translation_failure_fn,
            ready_chat_id="-100111",
            ready_chat_id_ru="-100222",
            model_channel="@mpopenai",
            publish_pair_mode="atomic",
            ru_translation_required=True,
            llm_retry_attempts=1,
            llm_retry_backoff_seconds=0.01,
            logger=SimpleNamespace(warning=lambda *a, **k: None),
            source="auto",
        )
    )

    assert result.status == "blocked"
    assert result.reason_code == "TOPIC_DUPLICATE_BLOCKED"
    assert "final_one_liner" in result.reason_text
    assert calls["publish"] == 0
    assert calls["saved"] == 0
    assert calls["moderation"] == 1


def test_publish_pair_strict_blocks_final_official_x_recap_duplicate(monkeypatch):
    item = SimpleNamespace(
        title="We're acquiring Promptfoo.",
        link="https://x.com/OpenAI/status/2031052793835106753",
        description="Desc",
        media_url=None,
        video_url=None,
    )
    calls = {"publish": 0, "saved": 0, "moderation": 0}

    monkeypatch.setattr(publish_orchestrator, "READY_CHAT_ID", "-100111")
    monkeypatch.setattr(publish_orchestrator, "READY_CHAT_ID_RU", "-100222")
    monkeypatch.setattr(publish_orchestrator, "GITHUB_READY_CHAT_ID", "-100999")
    monkeypatch.setattr(publish_orchestrator, "GITHUB_READY_CHAT_ID_RU", "")
    monkeypatch.setattr(publish_orchestrator, "TOPIC_DUPLICATE_GUARD_ENABLED", True)
    monkeypatch.setattr(publish_orchestrator, "is_already_published", lambda _key: False)
    monkeypatch.setattr(
        publish_orchestrator,
        "get_published_posts_since",
        lambda _cutoff: [
            {
                "chat_id": -100111,
                "one_liner": "OpenAI to acquire Promptfoo.",
                "link": "https://openai.com/index/openai-to-acquire-promptfoo",
                "published_at": publish_orchestrator.time.time() - 60,
            }
        ],
    )

    async def run_blocking(func, /, *args, **kwargs):
        return func(*args, **kwargs)

    def fetch_article_text_fn(*_):
        return "article"

    def generate_oneliner_fn(*_):
        return "We're acquiring Promptfoo."

    def generate_oneliner_ru_strict_fn(*_):
        return "RU тизер"

    async def build_ready_texts_fn(**_kwargs):
        one_liner = generate_oneliner_fn()
        return (
            one_liner,
            "RU тизер",
            "EN text",
            [],
            "RU текст",
            [],
        )

    async def publish_ready_en_ru_fn(*_args, **_kwargs):
        calls["publish"] += 1

    def save_published_post_fn(*_args, **_kwargs):
        calls["saved"] += 1

    async def send_to_moderation_fn(**_kwargs):
        calls["moderation"] += 1

    def record_translation_failure_fn(*_args, **_kwargs):
        raise AssertionError("translation failure should not be recorded")

    result = asyncio.run(
        publish_pair_strict(
            context=SimpleNamespace(bot=object()),
            item=item,
            run_blocking=run_blocking,
            fetch_article_text_fn=fetch_article_text_fn,
            generate_oneliner_fn=generate_oneliner_fn,
            generate_oneliner_ru_strict_fn=generate_oneliner_ru_strict_fn,
            build_ready_texts_fn=build_ready_texts_fn,
            publish_ready_en_ru_fn=publish_ready_en_ru_fn,
            save_published_post_fn=save_published_post_fn,
            send_to_moderation_fn=send_to_moderation_fn,
            record_translation_failure_fn=record_translation_failure_fn,
            ready_chat_id="-100111",
            ready_chat_id_ru="-100222",
            model_channel="@mpopenai",
            publish_pair_mode="atomic",
            ru_translation_required=True,
            llm_retry_attempts=1,
            llm_retry_backoff_seconds=0.01,
            logger=SimpleNamespace(warning=lambda *a, **k: None),
            source="auto",
        )
    )

    assert result.status == "blocked"
    assert result.reason_code == "TOPIC_DUPLICATE_BLOCKED"
    assert "official_x_cross_source" in result.reason_text
    assert calls["publish"] == 0
    assert calls["saved"] == 0
    assert calls["moderation"] == 1


def test_publish_pair_strict_blocks_when_exact_link_already_published(monkeypatch):
    item = SimpleNamespace(
        title="Title",
        link="https://github.com/BerriAI/litellm/releases/tag/v1.82.dev1",
        description="Desc",
        media_url=None,
        video_url=None,
    )
    calls = {"publish": 0, "saved": 0, "moderation": 0}

    monkeypatch.setattr(
        publish_orchestrator,
        "is_already_published",
        lambda key: key == "https://github.com/BerriAI/litellm/releases/tag/v1.82.dev1",
    )

    async def run_blocking(func, /, *args, **kwargs):
        return func(*args, **kwargs)

    def fetch_article_text_fn(*_):
        raise AssertionError("article fetch should not run for already-published links")

    def generate_oneliner_fn(*_):
        raise AssertionError("one-liner generation should not run for already-published links")

    def generate_oneliner_ru_strict_fn(*_):
        raise AssertionError("RU translation should not run for already-published links")

    async def build_ready_texts_fn(**_kwargs):
        raise AssertionError("ready texts should not be built for already-published links")

    async def publish_ready_en_ru_fn(*_args, **_kwargs):
        calls["publish"] += 1

    def save_published_post_fn(*_args, **_kwargs):
        calls["saved"] += 1

    async def send_to_moderation_fn(**_kwargs):
        calls["moderation"] += 1

    def record_translation_failure_fn(*_args, **_kwargs):
        raise AssertionError("translation failure should not be recorded")

    result = asyncio.run(
        publish_pair_strict(
            context=SimpleNamespace(bot=object()),
            item=item,
            run_blocking=run_blocking,
            fetch_article_text_fn=fetch_article_text_fn,
            generate_oneliner_fn=generate_oneliner_fn,
            generate_oneliner_ru_strict_fn=generate_oneliner_ru_strict_fn,
            build_ready_texts_fn=build_ready_texts_fn,
            publish_ready_en_ru_fn=publish_ready_en_ru_fn,
            save_published_post_fn=save_published_post_fn,
            send_to_moderation_fn=send_to_moderation_fn,
            record_translation_failure_fn=record_translation_failure_fn,
            ready_chat_id="-100999",
            ready_chat_id_ru="",
            model_channel="@mpopenai",
            publish_pair_mode="atomic",
            ru_translation_required=False,
            llm_retry_attempts=1,
            llm_retry_backoff_seconds=0.01,
            logger=SimpleNamespace(warning=lambda *a, **k: None),
            source="auto",
        )
    )

    assert result.status == "blocked"
    assert result.reason_code == "ALREADY_PUBLISHED"
    assert calls["publish"] == 0
    assert calls["saved"] == 0
    assert calls["moderation"] == 0


def test_publish_pair_strict_blocks_final_official_site_news_recap_duplicate(monkeypatch):
    item = SimpleNamespace(
        title="OpenAI plans to acquire Promptfoo and bake AI security testing directly into its frontier enterprise platform",
        link="https://the-decoder.com/openai-plans-to-acquire-promptfoo-and-bake-ai-security-testing-directly-into-its-frontier-enterprise-platform/",
        description="Desc",
        media_url=None,
        video_url=None,
    )
    calls = {"publish": 0, "saved": 0, "moderation": 0}

    monkeypatch.setattr(publish_orchestrator, "READY_CHAT_ID", "-100111")
    monkeypatch.setattr(publish_orchestrator, "READY_CHAT_ID_RU", "-100222")
    monkeypatch.setattr(publish_orchestrator, "GITHUB_READY_CHAT_ID", "-100999")
    monkeypatch.setattr(publish_orchestrator, "GITHUB_READY_CHAT_ID_RU", "")
    monkeypatch.setattr(publish_orchestrator, "TOPIC_DUPLICATE_GUARD_ENABLED", True)
    monkeypatch.setattr(publish_orchestrator, "is_already_published", lambda _key: False)
    monkeypatch.setattr(
        publish_orchestrator,
        "get_published_posts_since",
        lambda _cutoff: [
            {
                "chat_id": -100111,
                "one_liner": "OpenAI is acquiring Promptfoo to bring AI security testing into its enterprise platform.",
                "link": "https://openai.com/index/openai-to-acquire-promptfoo",
                "published_at": publish_orchestrator.time.time() - 60,
            }
        ],
    )

    async def run_blocking(func, /, *args, **kwargs):
        return func(*args, **kwargs)

    def fetch_article_text_fn(*_):
        return "article"

    def generate_oneliner_fn(*_):
        return "OpenAI plans to acquire Promptfoo and bring AI security testing into its frontier enterprise platform."

    def generate_oneliner_ru_strict_fn(*_):
        return "RU тизер"

    async def build_ready_texts_fn(**_kwargs):
        one_liner = generate_oneliner_fn()
        return (
            one_liner,
            "RU тизер",
            "EN text",
            [],
            "RU текст",
            [],
        )

    async def publish_ready_en_ru_fn(*_args, **_kwargs):
        calls["publish"] += 1

    def save_published_post_fn(*_args, **_kwargs):
        calls["saved"] += 1

    async def send_to_moderation_fn(**_kwargs):
        calls["moderation"] += 1

    def record_translation_failure_fn(*_args, **_kwargs):
        raise AssertionError("translation failure should not be recorded")

    result = asyncio.run(
        publish_pair_strict(
            context=SimpleNamespace(bot=object()),
            item=item,
            run_blocking=run_blocking,
            fetch_article_text_fn=fetch_article_text_fn,
            generate_oneliner_fn=generate_oneliner_fn,
            generate_oneliner_ru_strict_fn=generate_oneliner_ru_strict_fn,
            build_ready_texts_fn=build_ready_texts_fn,
            publish_ready_en_ru_fn=publish_ready_en_ru_fn,
            save_published_post_fn=save_published_post_fn,
            send_to_moderation_fn=send_to_moderation_fn,
            record_translation_failure_fn=record_translation_failure_fn,
            ready_chat_id="-100111",
            ready_chat_id_ru="-100222",
            model_channel="@mpopenai",
            publish_pair_mode="atomic",
            ru_translation_required=True,
            llm_retry_attempts=1,
            llm_retry_backoff_seconds=0.01,
            logger=SimpleNamespace(warning=lambda *a, **k: None),
            source="auto",
        )
    )

    assert result.status == "blocked"
    assert result.reason_code == "TOPIC_DUPLICATE_BLOCKED"
    assert "official_site_cross_source" in result.reason_text
    assert calls["publish"] == 0
    assert calls["saved"] == 0
    assert calls["moderation"] == 1
