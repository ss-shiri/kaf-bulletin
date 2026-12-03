#!/usr/bin/env python3

import os
import json
import glob
import time
import urllib.request
import urllib.error
from urllib.parse import urlparse


ROOT = os.path.dirname(os.path.abspath(__file__))

DATA_DIR = os.path.join(ROOT, "data")
STATE_DIR = os.path.join(ROOT, "state")
STATE = os.path.join(STATE_DIR, "telegram_sent.json")

CHANNEL_URL = "https://t.me/KAF_Bulletin"

MAX_PER_RUN = 200
MAX_MESSAGE_LENGTH = 4096

SEND_INTERVAL = 1.2

MAX_429_RETRIES = 5
MAX_SERVER_RETRIES = 5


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
    "en": "#English",
    "ar": "#Arabic",
    "fa": "#Persian",
    "fr": "#French",
    "es": "#Spanish",
    "ru": "#Russian",
    "zh": "#Chinese",
    "de": "#German",
    "he": "#Hebrew",
    "nl": "#Dutch",
    "ja": "#Japanese",
    "ko": "#Korean",
}


class RateLimitDeferred(Exception):
    pass


def load_records():
    records = {}

    pattern = os.path.join(
        DATA_DIR,
        "????-??-??.json"
    )

    for filename in glob.glob(pattern):

        try:
            with open(filename, encoding="utf-8") as f:
                rows = json.load(f)

        except (OSError, json.JSONDecodeError) as error:
            raise RuntimeError(
                f"Cannot read archive {filename}: {error}"
            ) from error

        if not isinstance(rows, list):
            print(
                f"Skipping invalid archive format: {filename}"
            )
            continue

        for row in rows:

            if not isinstance(row, dict):
                continue

            story_id = row.get("id")

            if story_id is None:
                continue

            story_id = str(story_id).strip()

            if not story_id:
                continue

            row["id"] = story_id

            records[story_id] = row

    return sorted(
        records.values(),
        key=lambda r: (
            str(r.get("first_seen_utc", "")),
            r["id"]
        )
    )


def load_state():

    if not os.path.exists(STATE):
        raise RuntimeError(
            "Telegram state file is missing."
        )

    try:
        with open(STATE, encoding="utf-8") as f:
            data = json.load(f)

    except (OSError, json.JSONDecodeError) as error:
        raise RuntimeError(
            f"Cannot read Telegram state: {error}"
        ) from error

    if not isinstance(data, dict):
        raise RuntimeError(
            "Invalid Telegram state format."
        )

    # Support old and new state formats.
    if "sent" in data and isinstance(data["sent"], dict):
        data = data["sent"]

    return {
        str(key): value
        for key, value in data.items()
    }


def save_state(sent):

    os.makedirs(
        STATE_DIR,
        exist_ok=True
    )

    temp = STATE + ".tmp"

    with open(temp, "w", encoding="utf-8") as f:

        json.dump(
            sent,
            f,
            ensure_ascii=False,
            indent=2
        )

        f.write("\n")

    os.replace(temp, STATE)


def get_language(row):

    code = str(
        row.get("lang", "")
    ).lower().strip()

    if code in LANGUAGES:
        return LANGUAGES[code]

    return row.get(
        "lang_name",
        "English"
    )


def get_hashtags(row):

    domains = row.get("domains", [])

    if isinstance(domains, str):
        domains = [domains]

    if not isinstance(domains, list):
        domains = []

    tags = []

    for domain in domains:

        domain = str(domain).lower().strip()

        if domain == "chemical":
            tags.append("#Chemical")

        elif domain == "biological":
            tags.append("#Biological")

    language_code = str(
        row.get("lang", "en")
    ).lower().strip()

    tags.append(
        LANGUAGE_HASHTAGS.get(
            language_code,
            "#English"
        )
    )

    return " ".join(
        dict.fromkeys(tags)
    )


def build_message(row):

    title = str(
        row.get("title", "")
    ).strip()

    source = str(
        row.get("source_name", "")
    ).strip()

    link = str(
        row.get("url", "")
    ).strip()

    story_id = row.get("id", "unknown")

    if not title:
        raise ValueError(
            f"Missing title: {story_id}"
        )

    if not link:
        raise ValueError(
            f"Missing URL: {story_id}"
        )

    parsed_url = urlparse(link)

    if (
        parsed_url.scheme not in ("http", "https")
        or not parsed_url.netloc
    ):
        raise ValueError(
            f"Invalid URL: {story_id}"
        )

    hashtags = get_hashtags(row)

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
        hashtags,
        "",
        "📡 " + CHANNEL_URL
    ])

    message = "\n".join(parts)

    # Telegram sendMessage text limit.
    # Preserve the URL and channel information.
    if len(message) > MAX_MESSAGE_LENGTH:

        excess = len(message) - MAX_MESSAGE_LENGTH

        if len(title) > excess:
            title = title[:len(title) - excess].rstrip()

        else:
            title = title[:1]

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
            hashtags,
            "",
            "📡 " + CHANNEL_URL
        ])

        message = "\n".join(parts)

    if len(message) > MAX_MESSAGE_LENGTH:
        raise ValueError(
            f"Message exceeds Telegram limit: {story_id}"
        )

    return message


def send_message(message):

    token = os.environ.get(
        "TELEGRAM_BOT_TOKEN"
    )

    chat_id = os.environ.get(
        "TELEGRAM_CHAT_ID"
    )

    if not token or not chat_id:
        raise RuntimeError(
            "Telegram credentials are missing."
        )

    url = (
        f"https://api.telegram.org/"
        f"bot{token}/sendMessage"
    )

    rate_retries = 0
    server_retries = 0

    while True:

        payload = {
            "chat_id": chat_id,
            "text": message,
            "disable_web_page_preview": False
        }

        request = urllib.request.Request(
            url,
            data=json.dumps(
                payload,
                ensure_ascii=False
            ).encode("utf-8"),
            headers={
                "Content-Type": "application/json"
            },
            method="POST"
        )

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

                rate_retries += 1

                retry_after = int(
                    result.get(
                        "parameters", {}
                    ).get(
                        "retry_after", 10
                    )
                )

                print(
                    f"Telegram rate limit (429). "
                    f"Retry after {retry_after}s."
                )

                if (
                    rate_retries > MAX_429_RETRIES
                    or retry_after > 240
                ):
                    raise RateLimitDeferred()

                time.sleep(
                    retry_after + 1
                )

                continue

            if error.code >= 500:

                server_retries += 1

                if server_retries > MAX_SERVER_RETRIES:
                    raise RuntimeError(
                        f"Telegram server error: "
                        f"{error.code}: {body}"
                    ) from error

                delay = min(
                    2 ** server_retries,
                    30
                )

                print(
                    f"Telegram server error {error.code}. "
                    f"Retrying in {delay}s."
                )

                time.sleep(delay)

                continue

            raise RuntimeError(
                f"Telegram HTTP {error.code}: {body}"
            ) from error

        except urllib.error.URLError as error:

            server_retries += 1

            if server_retries > MAX_SERVER_RETRIES:
                raise RuntimeError(
                    f"Network failure: {error}"
                ) from error

            delay = min(
                2 ** server_retries,
                30
            )

            print(
                f"Network error: {error}. "
                f"Retrying in {delay}s."
            )

            time.sleep(delay)


def publish():

    sent = load_state()
    records = load_records()

    pending = [
        row for row in records
        if row["id"] not in sent
    ]

    print("================================")
    print(f"Total archived stories: {len(records)}")
    print(f"Already sent: {len(sent)}")
    print(f"Pending stories: {len(pending)}")
    print("================================")

    published = 0
    skipped = 0

    for row in pending:

        if published >= MAX_PER_RUN:
            break

        story_id = row["id"]

        try:

            message = build_message(row)

        except ValueError as error:

            skipped += 1

            print(
                f"Skipping invalid story: "
                f"{story_id} | {error}"
            )

            continue

        try:

            send_message(message)

            # Save only after Telegram confirms success.
            sent[story_id] = True

            # Atomic local checkpoint after every delivery.
            save_state(sent)

            published += 1

            print(
                f"Published: {story_id} | "
                f"{get_language(row)}"
            )

            time.sleep(SEND_INTERVAL)

        except RateLimitDeferred:

            print(
                "Telegram rate limit reached. "
                "Remaining queue preserved."
            )

            break

    remaining = sum(
        1
        for row in records
        if row["id"] not in sent
    )

    print("================================")
    print(f"Published this run: {published}")
    print(f"Skipped invalid stories: {skipped}")
    print(f"Remaining stories: {remaining}")
    print("Telegram publishing finished.")
    print("================================")


if __name__ == "__main__":

    publish()
