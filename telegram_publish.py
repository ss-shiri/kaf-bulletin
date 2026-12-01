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

CHANNEL_URL = "https://t.me/KAF_Bulletin"

MAX_PER_RUN = 200
SEND_INTERVAL = 1.2

LANGUAGES = {
    "en": "English",
    "ar": "Arabic",
    "fa": "Persian",
    "fr": "French",
    "es": "Spanish",
    "ru": "Russian",
    "zh": "Chinese",
    "de": "German",
    "he": "Hebrew",
    "nl": "Dutch",
    "ja": "Japanese",
    "ko": "Korean",
}

LANGUAGE_HASHTAGS = {
    "English": "#English",
    "Arabic": "#Arabic",
    "Persian": "#Persian",
    "French": "#French",
    "Spanish": "#Spanish",
    "Russian": "#Russian",
    "Chinese": "#Chinese",
    "German": "#German",
    "Hebrew": "#Hebrew",
    "Dutch": "#Dutch",
    "Japanese": "#Japanese",
    "Korean": "#Korean",
}


class RateLimitDeferred(Exception):
    pass


def load_records():
    records = {}

    pattern = os.path.join(ROOT, "data", "????-??-??.json")

    for filename in glob.glob(pattern):

        with open(filename, encoding="utf-8") as f:
            rows = json.load(f)

        if not isinstance(rows, list):
            continue

        for row in rows:

            if not isinstance(row, dict):
                continue

            story_id = row.get("id")

            if story_id:
                records[story_id] = row

    return sorted(
        records.values(),
        key=lambda r: (
            r.get("first_seen_utc", ""),
            r.get("id", "")
        )
    )


def load_state():

    if not os.path.exists(STATE):
        raise RuntimeError(
            "Telegram history missing. Initialize baseline first."
        )

    with open(STATE, encoding="utf-8") as f:
        data = json.load(f)

    # Backward compatibility with the original flat state file.
    if isinstance(data, dict) and "sent" in data:
        return data["sent"]

    if isinstance(data, dict):
        return data

    raise RuntimeError("Invalid Telegram state file.")


def save_state(sent):

    os.makedirs(os.path.dirname(STATE), exist_ok=True)

    temp = STATE + ".tmp"

    with open(temp, "w", encoding="utf-8") as f:
        json.dump(
            sent,
            f,
            ensure_ascii=False,
            indent=2
        )

    os.replace(temp, STATE)


def baseline():

    records = load_records()

    sent = {
        row["id"]: True
        for row in records
    }

    save_state(sent)

    print(
        f"Baseline complete: {len(sent)} existing stories."
    )


def get_language(row):

    code = str(row.get("lang", "")).lower()

    if code in LANGUAGES:
        return LANGUAGES[code]

    name = row.get("lang_name")

    if name:
        return name

    return "English"


def get_hashtags(row):

    domains = row.get("domains", [])

    if isinstance(domains, str):
        domains = [domains]

    tags = []

    for domain in domains:

        domain = str(domain).lower()

        if domain == "chemical":
            tags.append("#Chemical")

        elif domain == "biological":
            tags.append("#Biological")

    language = get_language(row)

    language_tag = LANGUAGE_HASHTAGS.get(
        language,
        "#English"
    )

    tags.append(language_tag)

    return " ".join(dict.fromkeys(tags))


def build_message(row):

    title = row.get("title", "").strip()

    source = row.get("source_name", "").strip()

    link = row.get("url", "").strip()

    if not title or not link:
        raise ValueError(
            f"Story has missing title or URL: {row.get('id')}"
        )

    parts = [
        "KAF BULLETIN",
        "",
        title,
        ""
    ]

    if source:
        parts.extend([
            source,
            ""
        ])

    parts.extend([
        link,
        "",
        get_hashtags(row),
        "",
        "📡 " + CHANNEL_URL
    ])

    return "\n".join(parts)


def send_message(message):

    token = os.environ["TELEGRAM_BOT_TOKEN"]

    chat_id = os.environ["TELEGRAM_CHAT_ID"]

    url = (
        f"https://api.telegram.org/bot{token}/sendMessage"
    )

    payload = {
        "chat_id": chat_id,
        "text": message,
        "disable_web_page_preview": False
    }

    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json"
        },
        method="POST"
    )

    retries = 0

    while True:

        try:

            with urllib.request.urlopen(
                request,
                timeout=30
            ) as response:

                result = json.loads(
                    response.read().decode("utf-8")
                )

            if not result.get("ok"):
                raise RuntimeError(
                    f"Telegram API error: {result}"
                )

            return result

        except urllib.error.HTTPError as error:

            body = error.read().decode(
                "utf-8",
                errors="replace"
            )

            try:
                result = json.loads(body)
            except json.JSONDecodeError:
                result = {}

            if error.code == 429:

                retry_after = result.get(
                    "parameters", {}
                ).get("retry_after", 10)

                retry_after = int(retry_after)

                print(
                    f"Telegram rate limit. "
                    f"Waiting {retry_after} seconds."
                )

                # Preserve the remaining queue if waiting
                # would exceed a reasonable job duration.
                if retry_after > 240:
                    raise RateLimitDeferred()

                time.sleep(retry_after + 1)

                continue

            if error.code >= 500 and retries < 5:

                retries += 1

                delay = min(2 ** retries, 30)

                print(
                    f"Telegram server error {error.code}. "
                    f"Retrying in {delay}s."
                )

                time.sleep(delay)

                continue

            raise RuntimeError(
                f"Telegram HTTP {error.code}: {body}"
            )

        except urllib.error.URLError:

            if retries >= 5:
                raise

            retries += 1

            delay = min(2 ** retries, 30)

            print(
                f"Network error. Retrying in {delay}s."
            )

            time.sleep(delay)


def publish():

    sent = load_state()

    records = load_records()

    pending = [
        row for row in records
        if row["id"] not in sent
    ]

    print(f"Total archived stories: {len(records)}")

    print(f"Already sent: {len(sent)}")

    print(f"Pending stories: {len(pending)}")

    published = 0

    for row in pending:

        if published >= MAX_PER_RUN:
            break

        story_id = row["id"]

        message = build_message(row)

        try:

            send_message(message)

        except RateLimitDeferred:

            print(
                "Rate limit delay is too long. "
                "Remaining stories preserved."
            )

            break

        # Mark only after Telegram confirms success.
        sent[story_id] = True

        # Save after EVERY successful message.
        save_state(sent)

        published += 1

        print(
            f"Published: {story_id} | "
            f"{get_language(row)}"
        )

        time.sleep(SEND_INTERVAL)

    remaining = len(records) - len(sent)

    print("--------------------------------")

    print(f"Published this run: {published}")

    print(f"Remaining stories: {max(0, remaining)}")

    print("Telegram publishing finished.")


if __name__ == "__main__":

    import sys

    if len(sys.argv) > 1 and sys.argv[1] == "--baseline":
        baseline()

    else:
        publish()
