#!/usr/bin/env python3
import os
import json
import glob
import time
import urllib.request
import urllib.error
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(ROOT, "state", "telegram_sent.json")


def load_records():
    records = {}
    pattern = os.path.join(ROOT, "data", "????-??-??.json")

    for filename in glob.glob(pattern):
        with open(filename, encoding="utf-8") as f:
            rows = json.load(f)

        if isinstance(rows, list):
            for row in rows:
                if row.get("id"):
                    records[row["id"]] = row

    return sorted(
        records.values(),
        key=lambda r: r.get("first_seen_utc", "")
    )


def save_state(sent):
    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    temp = STATE + ".tmp"

    with open(temp, "w", encoding="utf-8") as f:
        json.dump(sent, f, ensure_ascii=False, indent=2)

    os.replace(temp, STATE)


def load_state():
    if not os.path.exists(STATE):
        return None

    with open(STATE, encoding="utf-8") as f:
        return json.load(f)


def baseline():
    records = load_records()
    sent = {r["id"]: True for r in records}
    save_state(sent)
    print(f"Baseline complete: {len(sent)} existing stories.")
    

def send_message(text):
    token = os.environ["TELEGRAM_BOT_TOKEN"]
    chat_id = os.environ["TELEGRAM_CHAT_ID"]

    url = f"https://api.telegram.org/bot{token}/sendMessage"

    payload = {
        "chat_id": chat_id,
        "text": text,
        "disable_web_page_preview": False
    }

    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST"
    )

    with urllib.request.urlopen(request, timeout=30) as response:
        result = json.loads(response.read().decode("utf-8"))

    if not result.get("ok"):
        raise RuntimeError(f"Telegram error: {result}")

    return result


def publish():
    sent = load_state()

    if sent is None:
        raise RuntimeError(
            "Telegram baseline is missing. Run baseline first."
        )

    records = load_records()
    count = 0

    for row in records:
        story_id = row["id"]

        if story_id in sent:
            continue

        categories = row.get("domains", [])
        category = " / ".join(
            d.upper() for d in categories
        ) or "NEWS"

        title = row.get("title", "")
        language = row.get("lang_name", "Unknown")
        source = row.get("source_name", "")
        link = row.get("url", "")

        message = (
            f"KAF BULLETIN\n\n"
            f"🧪 {category}\n\n"
            f"{title}\n\n"
            f"🌐 Language: {language}\n"
            f"📰 Source: {source}\n\n"
            f"🔗 Original Link:\n{link}\n\n"
            f"━━━━━━━━━━━━━━\n"
            f"KAF BULLETIN | Chemical & Biological Monitor"
        )

        send_message(message)

        sent[story_id] = True
        save_state(sent)

        count += 1
        print(f"Published: {story_id} | {language}")

        time.sleep(0.5)

    print(f"Telegram publishing complete: {count} new stories.")


if __name__ == "__main__":
    import sys

    if len(sys.argv) > 1 and sys.argv[1] == "--baseline":
        baseline()
    else:
        publish()
