"""
Toqsan News Bot
Собирает футбольные новости из RSS-лент и присылает их в закрытый Telegram-чат.
Дальше вы сами редактируете и публикуете лучшее в канал.

Запуск: python bot.py
Нужны переменные окружения: TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID
"""

import html
import json
import os
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import feedparser
import requests

# ---------------------------------------------------------------- настройки

# kind: "kz"    — казахстанский источник (все новости проходят через фильтр футбола)
#       "world" — мировой футбол
# filter: True  — лента общая (не только футбол), пропускаем только футбольное
FEEDS = [
    {"name": "Sports.kz",    "url": "https://www.sports.kz/rss",                         "kind": "kz",    "filter": True},
    {"name": "Sports.ru",    "url": "https://www.sports.ru/rss/rubric.xml?s=208",        "kind": "world", "filter": False},
    {"name": "ESPN",         "url": "https://www.espn.com/espn/rss/soccer/news",         "kind": "world", "filter": False},
    {"name": "Sky Sports",   "url": "https://www.skysports.com/rss/12040",               "kind": "world", "filter": True},
    {"name": "BBC Sport",    "url": "https://feeds.bbci.co.uk/sport/football/rss.xml",   "kind": "world", "filter": False},
]

# Слова, по которым новость считается футбольной (для лент с filter=True)
FOOTBALL_WORDS = [
    "футбол", "кпл", "премьер-лиг", "лига чемпионов", "лига европы", "лига конференций",
    "апл", "ла лига", "серия а", "бундеслиг", "рпл", "фифа", "уефа", "кфф", "гол ",
    "трансфер", "чемпионат мира", "евро-20",
    "football", "soccer", "premier league", "champions league", "europa league",
    "transfer", "uefa", "fifa", "man utd", "man city", "arsenal", "chelsea",
    "liverpool", "tottenham", "real madrid", "barcelona", "bayern", "psg",
]

# Слова, по которым новость помечается как казахстанская (🇰🇿) и идёт с приоритетом
KZ_WORDS = [
    "казахстан", "кпл", "кфф", "кайрат", "астана", "тобол", "ордабасы", "актобе",
    "елимай", "жетысу", "кызылжар", "атырау", "алтай", "иртыш", "улытау", "каспий",
    "женис", "туран", "шахтер", "сатпаев", "зайнутдинов", "маруанулы",
    "kazakhstan", "kairat", "satpayev", "zaynutdinov",
]

# Слова-исключения: такие новости не присылаем вообще
BLOCK_WORDS = ["хоккей", "нхл", "кхл", "бокс", "ufc", "mma", "теннис", "formula 1", "f1 ", "ставк", "букмекер"]

MAX_AGE_HOURS = 24        # старее — не присылаем
FIRST_RUN_PER_FEED = 3    # при самом первом запуске — только по 3 свежих с каждой ленты
MAX_PER_RUN = 30          # больше за один запуск не шлём, чтобы не заспамить чат
SUMMARY_LEN = 300         # длина короткого описания
SEEN_FILE = Path(__file__).with_name("seen.json")
SEEN_LIMIT = 5000

# ---------------------------------------------------------------- логика

TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")
UA = {"User-Agent": "Mozilla/5.0 (ToqsanNewsBot)"}


def has_any(text: str, words: list[str]) -> bool:
    t = f" {text.lower()} "
    return any(w in t for w in words)


def clean(text: str) -> str:
    text = re.sub(r"<[^>]+>", " ", text or "")
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def norm_title(title: str) -> str:
    return re.sub(r"[^\w]+", "", title.lower())[:80]


def entry_time(e) -> datetime | None:
    t = e.get("published_parsed") or e.get("updated_parsed")
    return datetime(*t[:6], tzinfo=timezone.utc) if t else None


def load_seen() -> dict:
    if SEEN_FILE.exists():
        return json.loads(SEEN_FILE.read_text(encoding="utf-8"))
    return {"keys": [], "first_run_done": False}


def save_seen(seen: dict) -> None:
    seen["keys"] = seen["keys"][-SEEN_LIMIT:]
    SEEN_FILE.write_text(json.dumps(seen, ensure_ascii=False, indent=0), encoding="utf-8")


def fetch(feed: dict) -> list[dict]:
    try:
        r = requests.get(feed["url"], headers=UA, timeout=20)
        r.raise_for_status()
        parsed = feedparser.parse(r.content)
    except Exception as ex:
        print(f"[!] {feed['name']}: {ex}")
        return []

    cutoff = datetime.now(timezone.utc) - timedelta(hours=MAX_AGE_HOURS)
    items = []
    for e in parsed.entries:
        title = clean(e.get("title", ""))
        link = e.get("link", "")
        if not title or not link:
            continue
        summary = clean(e.get("summary", "") or e.get("description", ""))
        text = f"{title} {summary}"

        if has_any(text, BLOCK_WORDS):
            continue
        if feed["filter"] and not has_any(text, FOOTBALL_WORDS + KZ_WORDS):
            continue
        published = entry_time(e)
        if published and published < cutoff:
            continue

        is_kz = feed["kind"] == "kz" or has_any(text, KZ_WORDS)
        items.append({
            "title": title,
            "link": link,
            "summary": summary,
            "source": feed["name"],
            "kz": is_kz,
            "time": published or datetime.now(timezone.utc),
        })
    print(f"[+] {feed['name']}: {len(items)} подходящих")
    return items


def format_msg(it: dict) -> str:
    tag = "🇰🇿 Казахстан" if it["kz"] else "🌍 Мир"
    summary = it["summary"]
    if len(summary) > SUMMARY_LEN:
        summary = summary[:SUMMARY_LEN].rsplit(" ", 1)[0] + "…"
    local = it["time"].astimezone(timezone(timedelta(hours=5))).strftime("%d.%m %H:%M")
    parts = [
        f"{tag} · {html.escape(it['source'])} · {local}",
        f"<b>{html.escape(it['title'])}</b>",
    ]
    if summary and summary.lower() != it["title"].lower():
        parts.append(html.escape(summary))
    parts.append(f'<a href="{html.escape(it["link"])}">Читать источник</a>')
    return "\n\n".join(parts)


def send(text: str) -> bool:
    url = f"https://api.telegram.org/bot{TOKEN}/sendMessage"
    for attempt in range(4):
        try:
            r = requests.post(url, data={
                "chat_id": CHAT_ID,
                "text": text,
                "parse_mode": "HTML",
                "disable_web_page_preview": "false",
            }, timeout=20)
        except requests.RequestException as ex:  # обрыв связи — ждём и пробуем снова
            print(f"[!] Telegram, попытка {attempt + 1}: {ex}")
            time.sleep(5 * (attempt + 1))
            continue
        if r.ok:
            return True
        if r.status_code == 429:  # Telegram просит подождать
            wait = r.json().get("parameters", {}).get("retry_after", 5)
            time.sleep(wait + 1)
            continue
        print(f"[!] Telegram: {r.status_code} {r.text[:200]}")
        return False
    return False


def main() -> None:
    if not TOKEN or not CHAT_ID:
        raise SystemExit("Задайте TELEGRAM_BOT_TOKEN и TELEGRAM_CHAT_ID")

    seen = load_seen()
    known = set(seen["keys"])
    first_run = not seen.get("first_run_done")

    fresh = []
    for feed in FEEDS:
        items = fetch(feed)
        items = [i for i in items if i["link"] not in known and norm_title(i["title"]) not in known]
        if first_run:
            items.sort(key=lambda i: i["time"], reverse=True)
            for old in items[FIRST_RUN_PER_FEED:]:   # остальное просто помечаем как виденное
                known.add(old["link"]); seen["keys"].append(old["link"])
            items = items[:FIRST_RUN_PER_FEED]
        fresh.extend(items)

    # убираем дубли одной новости из разных источников
    unique, titles = [], set()
    for it in fresh:
        key = norm_title(it["title"])
        if key in titles:
            continue
        titles.add(key)
        unique.append(it)

    # казахстанские — в приоритете, внутри групп — по времени (старые первыми)
    unique.sort(key=lambda i: (not i["kz"], i["time"]))
    unique = unique[:MAX_PER_RUN]
    unique.sort(key=lambda i: i["time"])

    sent = 0
    try:
        for it in unique:
            if send(format_msg(it)):
                sent += 1
                seen["keys"] += [it["link"], norm_title(it["title"])]
                time.sleep(3)   # лимит Telegram для групп ~20 сообщений в минуту
    finally:
        # сохраняем в любом случае, чтобы при сбое не было повторов
        seen["first_run_done"] = True
        save_seen(seen)
        print(f"Отправлено: {sent} из {len(unique)}")


if __name__ == "__main__":
    main()
