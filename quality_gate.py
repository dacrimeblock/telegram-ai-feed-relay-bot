# -*- coding: utf-8 -*-
import hashlib
import re
from typing import Optional, Tuple
from urllib.parse import urlsplit

from config import (
    MODEL_CHANNEL_MAP,
    MODEL_DEDUPE_WINDOW_HOURS,
    MODEL_ROUTING_ENABLED,
    PROMO_FILTER_ENABLED,
    X_AUTOPUBLISH_BLOCK_BOOKISH,
    X_AUTOPUBLISH_REQUIRE_MEDIA,
    X_AUTOPUBLISH_REQUIRE_STRONG_SIGNAL,
)
from llm_gate import is_ai_relevant_by_keywords
from rss import _normalize_link_for_dedupe
from storage import find_model_duplicate

_WORD_RE = re.compile(r"[a-zа-я0-9]+", flags=re.I)
_HF_MODEL_REVISION_SEGMENTS = {"tree", "commit", "blob", "resolve"}
_HF_WEIGHTS_EXTS = (".safetensors", ".bin", ".gguf", ".pt", ".pth", ".onnx", ".ckpt")
_HF_CODE_EXTS = (".py", ".cu", ".cpp", ".cc", ".c", ".h", ".rs", ".go", ".js", ".ts")
_PROMO_KEYWORDS = (
    "early bird",
    "ticket",
    "tickets",
    "discount",
    "register",
    "registration",
    "conference",
    "summit",
    "webinar",
    "save $",
    "week left",
    "ends on",
    "join us",
    "event",
    "meetup",
    "билет",
    "билеты",
    "скидк",
    "успей",
    "регистрац",
    "конференц",
    "вебинар",
    "форум",
    "до конца",
    "days until",
    "days left",
    "price rise",
    "prices rise",
    "ticket price",
    "last chance",
)
_PROMO_DOMAINS = (
    "eventbrite.",
    "lu.ma",
    "meetup.",
    "hopin.",
    "conference",
)
_PROMO_PATTERNS = (
    (re.compile(r"\b\d+\s+days?\s+(?:left|until)\b", flags=re.I), "re:countdown_days"),
    (re.compile(r"\bticket\s+prices?\s+rise\b", flags=re.I), "re:ticket_price_rise"),
    (re.compile(r"\bprices?\s+rise\b", flags=re.I), "re:price_rise"),
    (re.compile(r"\b\d+\s*(?:дн(?:я|ей)?|день)\s+(?:до|остал)\w*\b", flags=re.I), "re:countdown_days_ru"),
)
_EVENT_WORD_RE = re.compile(r"\bevents?\b", flags=re.I)
_SIGNAL_LINK_RELEASE_RE = re.compile(
    r"/(?:releases?/tag|release-notes?|changelog|versions?)(?:/|$)",
    flags=re.I,
)
_SIGNAL_RELEASE_PATTERNS = (
    (
        re.compile(
            r"\b("
            r"release(?:d|s)?|released|launch(?:ed|es)?|roll(?:ed)?\s*out|"
            r"general availability|ga|changelog|hotfix|patch|version(?:s)?|"
            r"open[-\s]?sourc(?:e|ed)|now available|ship(?:ped|ping)?|"
            r"релиз|выпустил(?:а|и)?|обновлени(?:е|я)|верси(?:я|и|ю)|запустил(?:а|и)?|"
            r"доступн(?:о|а) всем"
            r")\b"
        ),
        "signal:release_kw",
    ),
)
_SIGNAL_LIFEHACK_PATTERNS = (
    (
        re.compile(
            r"\b("
            r"how to|tutorial|guide|playbook|best practices?|tips?|cheat sheet|"
            r"prompt(?:s)?|workflow(?:s)?|use case(?:s)?|hands[-\s]?on|"
            r"лайфхак(?:и)?|гайд|инструкц(?:ия|ии)|пошагов\w*|совет(?:ы)?|как\s+"
            r")\b"
        ),
        "signal:lifehack_kw",
    ),
)
_SIGNAL_STATEMENT_PATTERNS = (
    (
        re.compile(
            r"\b("
            r"said|says|stated|statement|announced|warned|predicted|confirmed|"
            r"revealed|testified|interview|memo|declared|commented|"
            r"заявил(?:а|и)?|сообщил(?:а|и)?|объявил(?:а|и)?|подтвердил(?:а|и)?|"
            r"предупредил(?:а|и)?|прогнозир\w*|интервью|заявлени(?:е|я)"
            r")\b"
        ),
        "signal:statement_kw",
    ),
)
_SIGNAL_RESEARCH_PATTERNS = (
    (
        re.compile(
            r"\b("
            r"research(?:ers)?|paper(?:s)?|study|studies|preprint|arxiv|"
            r"openreview|benchmark(?:s)?|sota|state[-\s]?of[-\s]?the[-\s]?art|"
            r"dataset(?:s)?|ablation|evaluation|method(?:s)?|"
            r"исследовани(?:е|я)|исследовател(?:и|ь)|научн(?:ая|ые|ое)|"
            r"статья|препринт|бенчмарк|датасет"
            r")\b"
        ),
        "signal:research_kw",
    ),
)
_X_BOOKISH_RE = re.compile(
    r"\b("
    r"book|books|книга|книгу|книги|reading list|must[-\s]?read|memoir|biograph(?:y|ies)|"
    r"chapter(?:s)?|author(?:s)?|рецензи(?:я|и)|читал(?:а|и)?"
    r")\b",
    flags=re.I,
)
_X_SOFT_OPINION_RE = re.compile(
    r"\b("
    r"my take|hot take|opinion|thoughts?|reflection|reflecting|"
    r"recommend(?:ed|s|ing)?|praised?|likes?|loved?|worth reading|"
    r"мнение|размышлен|считает|похвалил(?:а|и)?|рекомендовал(?:а|и)?|"
    r"вдохновил(?:а|о|и)?|навигаци(?:я|и)"
    r")\b",
    flags=re.I,
)
_X_SHARP_TOPIC_RE = re.compile(
    r"\b("
    r"release(?:d|s)?|launch(?:ed|es)?|roll(?:ed)?\s*out|open[-\s]?source|weights?|"
    r"benchmark|leaderboard|sota|api|model card|pricing|rate limit|"
    r"security|breach|incident|outage|ban(?:ned)?|lawsuit|regulat(?:ion|ory)|"
    r"policy|bill|hearing|funding|acqui(?:re|sition)|partnership|"
    r"warning|warned|leak(?:ed)?|changelog|hotfix|patch|version(?:s)?|"
    r"релиз|обновлени(?:е|я)|верси(?:я|и)|безопасност|инцидент|"
    r"утечк(?:а|и)|запрет|суд|регулирован|законопроект|финансирован"
    r")\b",
    flags=re.I,
)
_MODEL_PATTERNS = [
    ("openclaw", ("openclaw",)),
    ("anthropic", ("anthropic", "claude", "sonnet", "opus", "haiku")),
    ("openai", ("openai", "chatgpt", "gpt-4", "gpt-5", "o3", "o1")),
    ("gemini", ("gemini", "bard", "deepmind", "google ai", "google gemini")),
    ("qwen", ("qwen", "qwenlm")),
    ("deepseek", ("deepseek",)),
    ("mistral", ("mistral", "magistral")),
    ("llama", ("llama", "meta-llama", "meta ai")),
    ("xai", ("xai", "grok")),
    ("moonshot", ("moonshot", "kimi")),
    ("openbmb", ("openbmb", "minicpm")),
    ("allenai", ("allenai", "olmo")),
    ("nvidia", ("nvidia", "nemotron", "nemo", "tensorrt-llm")),
    ("microsoft", ("microsoft", "autogen", "semantic kernel", "phi-")),
    ("huggingface", ("hugging face", "huggingface")),
]


def _get_item_value(item, key: str) -> str:
    if isinstance(item, dict):
        return str(item.get(key) or "")
    return str(getattr(item, key, "") or "")


def _combined_text(item) -> str:
    return " ".join([
        _get_item_value(item, "title"),
        _get_item_value(item, "description"),
        _get_item_value(item, "link"),
        _get_item_value(item, "feed_url"),
    ]).lower()


def _has_media(item) -> bool:
    if isinstance(item, dict):
        media_url = str(item.get("media_url") or "").strip()
        video_url = str(item.get("video_url") or "").strip()
        media_urls = item.get("media_urls") or []
    else:
        media_url = str(getattr(item, "media_url", "") or "").strip()
        video_url = str(getattr(item, "video_url", "") or "").strip()
        media_urls = getattr(item, "media_urls", None) or []
    if media_url or video_url:
        return True
    if isinstance(media_urls, (list, tuple)):
        for row in media_urls:
            if str(row or "").strip():
                return True
    return False


def classify_model(item) -> str:
    text = _combined_text(item)
    for model_id, pats in _MODEL_PATTERNS:
        for p in pats:
            if p in text:
                return model_id
    return "other"


def model_channel_for(model_id: str) -> Optional[str]:
    if not MODEL_ROUTING_ENABLED:
        return None
    return MODEL_CHANNEL_MAP.get((model_id or "").strip().lower())


def is_promo(item) -> Tuple[bool, list[str]]:
    if not PROMO_FILTER_ENABLED:
        return False, []
    text = _combined_text(item)
    reasons = []
    for rx, tag in _PROMO_PATTERNS:
        if rx.search(text):
            reasons.append(tag)
    for kw in _PROMO_KEYWORDS:
        if kw == "event":
            if _EVENT_WORD_RE.search(text):
                reasons.append("kw:event")
            continue
        if kw in text:
            reasons.append(f"kw:{kw}")
    link = (_get_item_value(item, "link") or "").strip()
    host = (urlsplit(link).netloc or "").lower()
    for d in _PROMO_DOMAINS:
        if d in host:
            reasons.append(f"domain:{d}")
    if "/events" in link.lower() or "/event/" in link.lower():
        reasons.append("path:event")
    return bool(reasons), reasons[:5]


def classify_autopublish_signals(item) -> tuple[set[str], list[str]]:
    text = _combined_text(item)
    link = (_get_item_value(item, "link") or "").strip().lower()
    feed = (_get_item_value(item, "feed_url") or "").strip().lower()
    tags: set[str] = set()
    reasons: list[str] = []

    def _add(tag: str, reason: str) -> None:
        if tag:
            tags.add(tag)
        if reason and reason not in reasons and len(reasons) < 8:
            reasons.append(reason)

    if feed.startswith((
        "github:",
        "github_awesome:",
        "parser:claude_release_notes",
        "parser:openai_codex_changelog",
    )):
        _add("release", "source:release_feed")
    if _SIGNAL_LINK_RELEASE_RE.search(link):
        _add("release", "path:release_like")
    for rx, reason in _SIGNAL_RELEASE_PATTERNS:
        if rx.search(text):
            _add("release", reason)
            break
    for rx, reason in _SIGNAL_LIFEHACK_PATTERNS:
        if rx.search(text):
            _add("lifehack", reason)
            break
    for rx, reason in _SIGNAL_STATEMENT_PATTERNS:
        if rx.search(text):
            _add("statement", reason)
            break
    for rx, reason in _SIGNAL_RESEARCH_PATTERNS:
        if rx.search(text):
            _add("research", reason)
            break
    return tags, reasons


def classify_x_autopublish_eligibility(item, signal_tags: Optional[set[str]] = None) -> tuple[bool, str]:
    text = _combined_text(item)
    tags = set(signal_tags or set())
    if not tags:
        tags, _ = classify_autopublish_signals(item)

    if X_AUTOPUBLISH_REQUIRE_MEDIA and not _has_media(item):
        return False, "x_no_media"

    if X_AUTOPUBLISH_BLOCK_BOOKISH and _X_BOOKISH_RE.search(text):
        return False, "x_bookish_noise"

    ai_related, _ = is_ai_relevant_by_keywords(item)
    if not ai_related:
        return False, "x_non_ai"

    sharp_topic = bool(_X_SHARP_TOPIC_RE.search(text))
    has_release_like = bool({"release", "lifehack", "research"} & tags)
    has_statement = "statement" in tags

    # Soft opinions (praise/recommendations) are not enough for auto X stream.
    if _X_SOFT_OPINION_RE.search(text) and (not has_release_like) and (not sharp_topic):
        return False, "x_soft_opinion"

    if not X_AUTOPUBLISH_REQUIRE_STRONG_SIGNAL:
        return True, ""

    if has_release_like:
        return True, ""
    if has_statement and sharp_topic:
        return True, ""
    if sharp_topic and tags:
        return True, ""
    return False, "x_low_signal"


def title_fingerprint(title: str) -> str:
    words = _WORD_RE.findall((title or "").lower())
    normalized = " ".join(words[:24])
    if not normalized:
        return ""
    return hashlib.sha1(normalized.encode("utf-8")).hexdigest()[:16]


def _hf_model_change_text(item) -> str:
    description = _get_item_value(item, "description")
    match = re.search(r"(?:^|;\s*)change=([^;]+)", description, flags=re.I)
    if match:
        return (match.group(1) or "").strip().lower()
    title = _get_item_value(item, "title")
    if ":" in title:
        return title.split(":", 1)[1].strip().lower()
    return title.strip().lower()


def _hf_model_repo_slug(item) -> str:
    link = (_get_item_value(item, "link") or "").strip()
    if not link:
        return ""
    parsed = urlsplit(link)
    host = (parsed.netloc or "").lower()
    if host.startswith("www."):
        host = host[4:]
    if host != "huggingface.co":
        return ""
    parts = [seg for seg in (parsed.path or "").split("/") if seg]
    if len(parts) < 3 or parts[2].lower() not in _HF_MODEL_REVISION_SEGMENTS:
        return ""
    owner = (parts[0] or "").strip().lower()
    model = (parts[1] or "").strip().lower()
    if not owner or not model:
        return ""
    return f"{owner}/{model}"


def _hf_model_change_category(change_text: str) -> str:
    raw = (change_text or "").strip().lower()
    if not raw:
        return ""
    if any(ext in raw for ext in _HF_WEIGHTS_EXTS):
        return "weights"
    if "weight" in raw or "quant" in raw or "model file" in raw:
        return "weights"
    if (
        "tokenizer" in raw
        or "vocab.json" in raw
        or "vocab.txt" in raw
        or "merges.txt" in raw
        or "spiece.model" in raw
        or "tokenizer.model" in raw
    ):
        return "tokenizer"
    if "adapter" in raw or "lora" in raw:
        return "adapter"
    if "chat template" in raw or "template" in raw or ".jinja" in raw:
        return "template"
    if (
        "config" in raw
        or "generation_config.json" in raw
        or "preprocessor_config.json" in raw
        or "processor_config.json" in raw
        or "special_tokens_map.json" in raw
        or "model_index.json" in raw
        or "params.json" in raw
    ):
        return "config"
    if any(ext in raw for ext in _HF_CODE_EXTS) or "code" in raw or "inference" in raw:
        return "code"
    return ""


def _hf_model_change_family_fingerprint(item) -> str:
    repo_slug = _hf_model_repo_slug(item)
    if not repo_slug:
        return ""
    category = _hf_model_change_category(_hf_model_change_text(item))
    if not category:
        return ""
    return f"hfchg:{repo_slug}:{category}"


def dedupe_link_key(link: str) -> str:
    return _normalize_link_for_dedupe((link or "").strip())


def is_model_duplicate(item, model_id: str) -> tuple[bool, str, dict]:
    link_key = dedupe_link_key(_get_item_value(item, "link"))
    title_fp = title_fingerprint(_get_item_value(item, "title"))
    extra_title_fps = []
    hf_change_family_fp = _hf_model_change_family_fingerprint(item)
    if hf_change_family_fp:
        extra_title_fps.append(hf_change_family_fp)
    reason = find_model_duplicate(
        model_id=model_id,
        link_key=link_key,
        title_fp=title_fp,
        extra_title_fps=extra_title_fps,
        window_hours=MODEL_DEDUPE_WINDOW_HOURS,
    )
    return bool(reason), (reason or ""), {
        "link_key": link_key,
        "title_fp": title_fp,
        "extra_title_fps": extra_title_fps,
    }
