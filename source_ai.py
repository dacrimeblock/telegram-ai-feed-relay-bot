# -*- coding: utf-8 -*-
"""
Маппинг аккаунтов X (twitter.com / x.com) на ИИ/продукт для корректного one-liner.
Группы заданы пользователем; подписи уточнены для контекста модели.
"""
import re
from urllib.parse import urlparse

# handle (lowercase) -> краткое имя продукта/ИИ
X_HANDLE_TO_AI: dict[str, str] = {
    "anthropicai": "Anthropic (Claude)",
    "alexalbert__": "Anthropic (Claude)",
    "darioamodei": "Anthropic (Claude)",
    "grok": "xAI (Grok)",
    "openai": "OpenAI",
    "sama": "OpenAI",
    "fidjissimo": "OpenAI",
    "gdb": "OpenAI",
    "openaidevs": "OpenAI",
    "cursor_ai": "Cursor",
    "deepseek_ai": "DeepSeek",
    "elevenlabsio": "ElevenLabs",
    "runwayml": "Runway",
    "perplexity_ai": "Perplexity",
    "openclaw": "OpenClaw",
    "steipete": "OpenClaw",
    # Extended entries
    "mistralai": "Mistral AI",
    "metaai": "Meta AI",
    "googledeepmind": "Google DeepMind",
    "stabilityai": "Stability AI",
    "midjourney": "Midjourney",
    "huggingface": "Hugging Face",
    "karpathy": "Andrej Karpathy",
    "ylecun": "Yann LeCun (Meta)",
    "ilyasut": "Ilya Sutskever",
    "elonmusk": "xAI (Elon Musk)",
    "xai": "xAI",
    "googleai": "Google AI",
    "nvidia_ai": "NVIDIA AI",
    "cohere": "Cohere",
    "ai21labs": "AI21 Labs",
    "replit": "Replit",
    "windsurf_ai": "Windsurf",
    "codeium": "Codeium",
}

# handle -> роль (founder, CEO и т.д.) для поста
X_HANDLE_TO_ROLE: dict[str, str] = {
    "darioamodei": "CEO",
    "alexalbert__": "developer relations",
    "sama": "CEO",
    "gdb": "president",
    "steipete": "founder",
    "openclaw": "project",
    # Extended entries
    "karpathy": "researcher",
    "ylecun": "Chief AI Scientist",
    "ilyasut": "researcher",
    "elonmusk": "CEO",
}

# Домены, из которых извлекаем handle (первый сегмент пути)
X_DOMAINS = ("twitter.com", "www.twitter.com", "x.com", "www.x.com")

# feed_url -> краткое имя продукта/ИИ (для GitHub releases, HF, RSS-парсеров)
FEED_URL_TO_AI: dict[str, str] = {
    "github:anthropics/claude-code": "Anthropic (Claude Code)",
    "github:openai/openai-python": "OpenAI",
    "github:openai/openai-node": "OpenAI",
    "github:mistralai/mistral-inference": "Mistral AI",
    "github:huggingface/transformers": "Hugging Face",
    "github:deepseek-ai/deepseek-coder": "DeepSeek",
    "parser:hf_blog_feed": "Hugging Face",
    "parser:openai_news": "OpenAI",
    "parser:claude_release_notes": "Anthropic (Claude)",
    "parser:openai_codex_changelog": "OpenAI (Codex)",
    "parser:lesswrong_feed": "LessWrong",
    "parser:midjourney_updates_feed": "Midjourney",
    "parser:windsurf_blog_feed": "Windsurf",
    "parser:stability_news_feed": "Stability AI",
}


def get_source_ai(link: str) -> str | None:
    """
    По ссылке на твит вернуть «Продукт (роль)» или «Продукт», например OpenClaw (founder).
    """
    if not link or not link.strip().startswith("http"):
        return None
    try:
        parsed = urlparse(link.strip())
        host = (parsed.netloc or "").lower().strip(".")
        if host not in X_DOMAINS:
            return None
        path = (parsed.path or "").strip("/")
        segments = [s for s in path.split("/") if s]
        if not segments:
            return None
        handle = segments[0].lower()
        product = X_HANDLE_TO_AI.get(handle)
        if not product:
            return None
        role = X_HANDLE_TO_ROLE.get(handle)
        if role:
            return f"{product} ({role})"
        return product
    except Exception:
        return None


def get_source_ai_from_feed(feed_url: str) -> str | None:
    """
    По feed_url вернуть название продукта/ИИ из FEED_URL_TO_AI.
    Сначала точное совпадение, затем prefix-match по «github:owner/».
    Возвращает None, если совпадение не найдено.
    """
    if not feed_url:
        return None
    # Точное совпадение
    exact = FEED_URL_TO_AI.get(feed_url)
    if exact:
        return exact
    # Prefix-match по «github:owner/» — например «github:openai/» покрывает любой репо openai
    if feed_url.startswith("github:"):
        parts = feed_url[len("github:"):].split("/", 1)
        if parts:
            owner_prefix = f"github:{parts[0]}/"
            for key, product in FEED_URL_TO_AI.items():
                if key.startswith(owner_prefix):
                    return product
    return None


def get_product_handles(product: str) -> list[str]:
    """
    Обратный маппинг: по названию продукта вернуть список X-хэндлов из X_HANDLE_TO_AI.
    Сравнение регистронезависимое.
    """
    if not product:
        return []
    product_lower = product.lower()
    return [
        handle
        for handle, prod in X_HANDLE_TO_AI.items()
        if prod.lower() == product_lower
    ]
