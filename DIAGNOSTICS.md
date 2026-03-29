# Диагностика: почему не публикуются посты

## PARSER_EXTRA_TO_MOD — временный режим

Когда `PARSER_EXTRA_TO_MOD_ENABLED=1` и в allowlist есть `*`:
- Посты из **core** источников (явный список в allowlist) → автопостинг в канал
- Посты из **extra** источников (остальные, разрешённые только через *) → в чат модерации

**Отключить после теста:**
1. В `.env` поставить `PARSER_EXTRA_TO_MOD_ENABLED=0`
2. Либо убрать `*` из allowlist — тогда extra снова отбрасываются

---

## Parser allowlist — как работает

- **PARSER_AUTOPUBLISH_ALLOWLIST** — whitelist источников для автопостинга. Посты из источников **не в списке** отбрасываются (`parser_dropped_allowlist`).
- Сопоставление: `item.feed_url` (URL sitemap или `blog_google`, `qwen_news`) проверяется по маркерам в allowlist.
- **Гарантия «ничего не теряется»**: добавь `*` в allowlist — тогда все parser-источники считаются разрешёнными. Пример:
  ```
  PARSER_AUTOPUBLISH_ALLOWLIST=*,blog_google,https://openai.com/sitemap.xml
  ```
  Или просто `*` — разрешить все.
- Иначе нужно вручную добавлять каждый URL/маркер из `parser_sources.txt`.

---

## Отчёт по инцидентам загрузки

- **`/fetch_report`** — ручной отчёт за 24ч: GitHub rate limit, HF fetch errors, parser source errors, Translation 429, источники без даты.
- **Ежедневно** — тот же блок добавляется в quality report (отправляется в QUALITY_REPORT_CHAT_ID).

---

## Обнаруженные проблемы

### 1. **429 — превышена квота OpenAI (критично)**

В `rss_moderation.json` зафиксирована ошибка:
```
"You exceeded your current quota, please check your plan and billing details"
```

При `RU_TRANSLATION_REQUIRED=1` (по умолчанию) все посты в основные каналы (feedrelay, feedrelayru) требуют RU‑перевод. Если OpenAI возвращает 429 — **публикация полностью блокируется** (atomic mode). Пост уходит в модерацию с `RU_TRANSLATION_FAILED`.

**Решение:** Проверить биллинг OpenAI, пополнить баланс. Или временно `RU_TRANSLATION_REQUIRED=0` — тогда RU‑канал не получит переводы, но EN будет публиковаться.

---

### 2. **RELEASEBOT_ENABLED=0**

Releasebot выключен — это основной источник релизов моделей. В автопостинг остаются только:
- Websites RSS (rss.app)
- Parser (allowlist)
- GitHub, HF — но они идут в aichangelog, не в основные каналы

**Решение:** Включить `RELEASEBOT_ENABLED=1`, если нужны релизы в основных каналах.

---

### 3. **PARSER_AUTOPUBLISH_MAX_PER_RUN=1**

При 110+ источниках в парсере за каждый poll (раз в 2 мин) публикуется **только 1** parser‑пост. Остальные отбрасываются лимитом.

**Решение:** Увеличить до 5–10:
```
PARSER_AUTOPUBLISH_MAX_PER_RUN=5
```

---

### 4. **AUTOPUBLISH_MAX_AGE_DAYS=1**

Окно автопостинга — 1 день. Если poll долго не выполнялся (очередь, перезапуск) — старые посты не попадают.

**Решение:** Увеличить до 2–3 при нестабильной работе.

---

### 5. **GITHUB_READY_CHAT_ID_RU=** (пусто)

GitHub и HF публикуются только в EN aichangelog. RU aichangelog отключён — по дизайну.

---

### 6. **Долгий парсинг и очередь**

До pre-fetch кэша: если poll занимал 5+ минут, следующие тики ждали в очереди. Сейчас кэш должен это облегчить. Убедись, что `AUTO_PUBLISH_CACHE_ENABLED=1` и `job_parser_refresh` успевает обновлять кэш.

---

## Маршрутизация

| Источник      | Куда идёт                           |
|---------------|-------------------------------------|
| GitHub, HF    | aichangelog (GITHUB_READY_CHAT_ID)  |
| Websites RSS  | feedrelay + feedrelayru             |
| Parser        | feedrelay + feedrelayru             |
| Releasebot    | feedrelay + feedrelayru (сейчас выкл) |
| X, Reddit     | Модерация (MOD_CHAT_ID)             |

---

## Рекомендуемые действия

1. Проверить квоту OpenAI — 429 блокирует публикацию в основные каналы.
2. Увеличить `PARSER_AUTOPUBLISH_MAX_PER_RUN` до 5–10.
3. Рассмотреть включение Releasebot (`RELEASEBOT_ENABLED=1`).
4. Убедиться, что контейнер недавно пересобран — pre-fetch кэш ускоряет poll.
