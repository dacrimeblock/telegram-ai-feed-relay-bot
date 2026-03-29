#!/usr/bin/env python3
"""Сбросить webhook у бота, чтобы апдейты снова шли на long polling.

Если бот не реагирует на команды при run_polling, часто причина — webhook
на этот токен (n8n, другой сервер). После сброса перезапусти контейнер.

Usage:
  python3 scripts/drop_webhook.py
"""
import os
import sys
from pathlib import Path

# .env из корня проекта
root = Path(__file__).resolve().parent.parent
env_path = root / ".env"
if env_path.is_file():
    from dotenv import load_dotenv
    load_dotenv(env_path)

BOT_TOKEN = (os.environ.get("BOT_TOKEN") or "").strip()
if not BOT_TOKEN:
    print("BOT_TOKEN не задан. Запусти из корня проекта или задай в .env", file=sys.stderr)
    sys.exit(1)

url = f"https://api.telegram.org/bot{BOT_TOKEN}/deleteWebhook?drop_pending_updates=true"
try:
    import urllib.request
    with urllib.request.urlopen(url, timeout=10) as r:
        data = r.read().decode()
        print(data)
        if '"ok":true' in data:
            print("Webhook сброшен. Перезапусти бота: docker compose restart")
        else:
            print("Ответ не ok — проверь вывод выше.", file=sys.stderr)
except Exception as e:
    print(f"Ошибка: {e}", file=sys.stderr)
    sys.exit(1)
