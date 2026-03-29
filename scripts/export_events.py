#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Экспорт event_audit в JSON. Быстрый доступ к полным данным.
Запуск: python3 scripts/export_events.py [hours] [out.json]
По умолчанию: 168ч (неделя), events_export.json
"""
import json
import sys
from pathlib import Path

root = Path(__file__).resolve().parent.parent
if str(root) not in sys.path:
    sys.path.insert(0, str(root))
env = root / ".env"
if env.is_file():
    try:
        from dotenv import load_dotenv
        load_dotenv(env)
    except ImportError:
        pass

from storage import get_event_audit_since
import time

def main():
    hours = 168
    out_path = root / "data" / "events_export.json"
    if len(sys.argv) >= 2:
        try:
            hours = max(1, min(720, int(sys.argv[1])))
        except ValueError:
            pass
    if len(sys.argv) >= 3:
        out_path = Path(sys.argv[2])
    cutoff = time.time() - hours * 3600
    events = get_event_audit_since(cutoff, limit=15000)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(events, f, ensure_ascii=False, indent=1)
    print(f"Экспортировано {len(events)} событий за {hours}ч → {out_path}")

if __name__ == "__main__":
    main()
