"""Nightly freshness check for CompareGlow (beauty aggregator, separate
Supabase project and scraper repo elizavetaomk/beautysorted-scrapers).

Runs from this repo's post job because the Telegram bot secrets
(@BabyListAlertsBot) already live here. It only reads CompareGlow's
public catalogue through the REST API with the public anon key — the same
key the compareglow.com front end ships — so no extra secrets are needed.

Same rules as check_scraper_health.py: alert if a store has no rows,
0 in-stock products, or wasn't refreshed for more than MAX_STALE_DAYS.
Both repos' crons start at 21:00 UTC, so one day of slack also covers the
case where this check finishes before CompareGlow's own run does.
"""

import os
import sys
import time
from datetime import date

import requests

SUPABASE_URL = "https://whneoiuyzszeiomioazq.supabase.co"
SUPABASE_ANON_KEY = (
    "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJpc3MiOiJzdXBhYmFzZSIsInJlZiI6IndobmVvaXV5enN6ZWlvbWlvYXpxIiwi"
    "cm9sZSI6ImFub24iLCJpYXQiOjE3OTY3MjgxNjMsImV4cCI6MjExMjMwNDE2M30.I7FDPMF609fbiLfySersmA-DIw6e1LTX1i6PAZJSSyg"
)
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")

# Keep in sync with the nightly jobs in beautysorted-scrapers/.github/workflows/scraper.yml
EXPECTED_STORES = [
    "Scentsational", "The Ayurveda Experience UK", "Perfume Click", "Pure Beauty",
    "MyBeauty.Boutique", "Opulensi Perfumes",
    # Shopify group (scraper_shopify_shops.py)
    "Escentual", "allbeauty", "Hair Beauty Shop", "The LTL Shop", "Skin Cupid",
    "LloydsPharmacy", "The Beauty Store",
]

MAX_STALE_DAYS = 1
H = {"apikey": SUPABASE_ANON_KEY, "Authorization": f"Bearer {SUPABASE_ANON_KEY}"}


def notify_telegram(text):
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        print("Telegram не настроен (нет токена/chat_id) — пропускаем уведомление.")
        return
    try:
        requests.post(
            f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage",
            data={"chat_id": TELEGRAM_CHAT_ID, "text": text},
            timeout=15,
        )
    except Exception as e:
        print(f"Не удалось отправить уведомление в Telegram: {e}")


def store_state(store):
    # 2026-12-28: the first night every request got 500 — the anon role's
    # statement timeout, hit while CompareGlow's own nightly writes were
    # running (same 21:00 UTC start). Retry with a pause instead of
    # reporting 13 "check failed" lines for a database that is just busy.
    url = f"{SUPABASE_URL}/rest/v1/products"
    for attempt in range(4):
        r = requests.get(url, headers={**H, "Prefer": "count=exact", "Range": "0-0"},
                         params={"select": "last_seen_at", "source_store": f"eq.{store}",
                                 "in_stock": "eq.true", "order": "last_seen_at.desc.nullslast"},
                         timeout=60)
        if r.status_code < 500:
            break
        time.sleep(30 * (attempt + 1))
    r.raise_for_status()
    count = int(r.headers.get("content-range", "*/0").split("/")[-1])
    rows = r.json()
    last = rows[0]["last_seen_at"] if rows else None
    return count, (date.fromisoformat(last[:10]) if last else None)


def main():
    today = date.today()
    problems = []
    print(f"CompareGlow: проверяем {len(EXPECTED_STORES)} магазинов, дата {today.isoformat()}")
    for store in EXPECTED_STORES:
        try:
            count, last_seen = store_state(store)
        except Exception as e:
            problems.append(f"{store}: check failed ({e})")
            print(f"  [!] {store}: ошибка запроса {e}")
            continue
        age = (today - last_seen).days if last_seen else None
        if count == 0:
            problems.append(f"{store}: 0 in-stock products")
        elif last_seen is None or age > MAX_STALE_DAYS:
            problems.append(f"{store}: last updated {last_seen} ({age} days ago), {count} products")
        bad = any(p.startswith(f"{store}:") for p in problems)
        print(f"  {'[!] ' if bad else '     '}{store}: {count} в наличии, last_seen_at={last_seen}")

    failed = [p for p in problems if "check failed" in p]
    if failed and len(failed) == len(problems) == len(EXPECTED_STORES):
        # Nothing was actually checked — one short line, not 13.
        msg = f"⚠️ CompareGlow: проверка свежести не достучалась до базы (все {len(failed)} запросов с ошибкой). Данные не проверены."
        print(msg)
        notify_telegram(msg)
        sys.exit(1)
    if problems:
        print("\nПРОБЛЕМЫ:\n" + "\n".join(f"  - {p}" for p in problems))
        notify_telegram("⚠️ CompareGlow: проблема со свежестью данных\n\n" + "\n".join(f"• {p}" for p in problems))
        sys.exit(1)
    print("\nВсе магазины CompareGlow в порядке.")


if __name__ == "__main__":
    main()
