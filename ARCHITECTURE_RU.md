# Как работает AI Feed Relay: парсинг, RSS-опрос и backfill

## Кратко

- **Парсинг** — асинхронный, параллельный (ThreadPoolExecutor).
- **job_rss_poll** — каждые 2 минуты, авто-публикация без модерации.
- **job_moderation_poll** — каждые 2 минуты, X и Reddit в модерацию.
- **Backfill** — только по команде `/backfill`, в фоне, не блокирует бота.

---

## Источники новостей (собирает всё)

| Источник | Что собирает | Куда идёт |
|----------|--------------|-----------|
| **Website parser** | blog_google, qwen_news, sitemap'ы из parser_sources.txt | Автопост (allowlist) или модерация |
| **GitHub** | releases из github_repos.json | Автопост |
| **Hugging Face Hub** | обновления из hf_hub_orgs.json | Автопост |
| **Websites RSS** | rss.app (WEBSITES_RSS_URL) | Автопост |
| **Releasebot** | RSS_URL, если включён | Автопост |
| **X (Twitter)** | rssapp или Nitter | Модерация |
| **Reddit** | subreddit'ы из reddit_sources.json | Модерация |

**Как проверить, что всё собирает:** `/last10` — последние посты со всех источников. `/sources` — сводка.

**Команды диагностики:**
- `/quality_status` — счётчики за 24ч (опубликовано, отброшено, блокировки)
- `/events` — audit: какие посты ушли/не ушли, с деталями
- `/fetch_report` — инциденты загрузки (rate limit, 429, ошибки API)
- `/parser_dropped_send [days] [limit]` — только **Website parser** extra sources → в модерацию (GitHub/HF не включены)

---

## 1. Запуск бота (старт)

При старте Docker-контейнера:

1. Бот поднимается, загружает конфиг.
2. Регистрируются повторяющиеся задачи:
   - **job_rss_poll** — первый запуск через **5 секунд**, дальше каждые **2 минуты**
   - **job_moderation_poll** — первый запуск через **10 секунд**, дальше каждые **2 минуты**
3. **Backfill при старте не запускается** — он только по команде `/backfill`.

---

## 2. Парсинг (Website parser, sitemap)

### Где живёт логика

- `rss.get_all_parser_items()` — собирает посты из всех parser-источников
- `blog_google_parser.fetch_news_sitemap()` — разбирает sitemap’ы

### Параллельность

- **Источники**: до 10 потоков — blog_google, qwen_news, каждый sitemap из `parser_sources.txt` обрабатывается параллельно.
- **Дочерние sitemap’ы** в индексе: до 8 потоков — несколько дочерних sitemap’ов качаются и парсятся одновременно.

### Фильтрация по дате

- Берутся только посты за `PARSER_MAX_AGE_DAYS` (по умолчанию 90).
- Старые дочерние sitemap’ы в индексе пропускаются по `lastmod`.
- Контент не выбрасывается — отбрасывается только то, что старше окна.

---

## 3. job_rss_poll (авто-публикация каждые 2 мин)

### Что делает

1. Проверяет `RSS_POLL_LOCK` — если предыдущий запуск ещё не закончился, **пропускает** тик (без ошибок).
2. Считает `lookback_days`:
   - обычно = `AUTOPUBLISH_MAX_AGE_DAYS`
   - при простое (grace): если давно не было poll, окно расширяется до `BACKFILL_GRACE_MAX_DAYS` (до 14 дней).
3. Вызывает `_items_for_auto_publish_with_stats(lookback_days)` — это **один** тяжёлый парсинг:
   - RSS (Releasebot, Websites)
   - GitHub releases
   - HuggingFace Hub updates
   - Website parser (sitemap, blog_google, qwen_news) — если `PARSER_AUTOPUBLISH_ENABLED`
4. Для каждого кандидата: LLM gate, дедуп, promo/duplicate проверки → публикация или модерация.
5. Сохраняет `last_rss_poll_ts` в runtime state.

### Важно

- **Pre-fetch кэш** (по умолчанию включён): парсинг вынесен в отдельный job `job_parser_refresh`. Poll читает из кэша — остаётся быстрым (LLM gate + публикация). Нет очереди, нет потери тиков.
- `job_parser_refresh` — каждые 2 мин (first=3с). Обновляет кэш с окном `BACKFILL_GRACE_MAX_DAYS`. Если refresh ещё не успел — poll делает прямой fetch (fallback).
- Переменные: `AUTO_PUBLISH_CACHE_ENABLED=1`, `AUTO_PUBLISH_CACHE_MAX_AGE_SECONDS=300` — при устаревшем кэше poll идёт напрямую.

---

## 4. job_moderation_poll (модерация каждые 2 мин)

- X (rssapp) и Reddit — идут в модерацию.
- Имеет свой `MOD_POLL_LOCK` — не пересекается с `job_rss_poll`.
- Использует `_items_for_moderation_with_stats()` — свои фиды (X, Reddit), без Website parser.

---

## 5. Backfill (`/backfill`)

### Когда запускается

Только вручную, по команде `/backfill [days] [mod]`.

### Как работает

1. Создаётся **фоновый asyncio Task** — команды бота продолжают отвечать.
2. Backfill сам вызывает:
   - `_items_for_auto_publish_with_stats(days)` — те же источники, что и job_rss_poll
   - `_items_for_moderation_with_stats(days, days)` — те же X и Reddit
3. Ограничения:
   - auto: до `BACKFILL_MAX_ITEMS_AUTO` (120) постов
   - moderation: до `BACKFILL_MAX_ITEMS_MODERATION` (200) постов
4. Режимы:
   - `default` — changelog (GitHub/HF) в auto, остальное по обычным правилам.
   - `mod` — всё, кроме changelog, идёт в модерацию.

### Влияние на парсинг и другие процессы

- **Backfill не блокирует** job_rss_poll и job_moderation_poll.
- **Backfill не берёт** `RSS_POLL_LOCK` и `MOD_POLL_LOCK`.
- Могут одновременно выполняться:
  - job_rss_poll (своя загрузка и парсинг)
  - job_moderation_poll (своя загрузка)
  - backfill (своя загрузка и парсинг)
- **Защита от дублей**: `claim_publish` / `is_already_published` — один пост не будет опубликован дважды.
- При параллельном выполнении возможна **дополнительная нагрузка** (несколько парсингов сразу), но логика и дедупликация остаются корректными.

### Остановка

- `/backfill_stop` — cooperative stop, backfill останавливается между обработкой постов.

---

## 6. Grace lookback (после простоев)

Если бот долго не работал (перезапуск, даунтайм):

- `_effective_lookback_days()` расширяет окно: вместо `AUTOPUBLISH_MAX_AGE_DAYS` используется число дней простоя (до `BACKFILL_GRACE_MAX_DAYS`).
- Это влияет только на **job_rss_poll** и **job_moderation_poll**, не на ручной backfill.
- Позволяет не терять новости за время простоя.

---

## 7. Схема потоков

```
[Старт]
   │
   ├─ job_parser_refresh (3 сек, каждые 2 мин) — если AUTO_PUBLISH_CACHE_ENABLED
   │     └─ PARSER_REFRESH_LOCK → _items_for_auto_publish_with_stats → кэш
   │
   ├─ job_rss_poll (5 сек, каждые 2 мин)
   │     └─ RSS_POLL_LOCK → кэш (или fallback fetch) → LLM gate → публикация
   │
   ├─ job_moderation_poll (10 сек, каждые 2 мин)
   │     └─ MOD_POLL_LOCK → _items_for_moderation → MOD_CHAT_ID
   │
   └─ /backfill (по команде)
         └─ asyncio.Task, без lock
               └─ _items_for_auto + _items_for_mod → публикация / модерация
```

Парсинг выполняется в `job_parser_refresh` и `_items_for_moderation_with_stats` — с параллельным ThreadPoolExecutor.
