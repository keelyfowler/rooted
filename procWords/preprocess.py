import json
import html
import re
from datetime import datetime, timezone


PREPROCESS_VERSION = "1"

BOTS = (
    "AutoModerator",
    "WikiTextBot",
    "RemindMeBot",
    "TotesMessenger",
    "twitterInfo_bot",
    "converter-bot",
    "remindditbot",
    "nice-scores",
    "sneakpeekbot",
    "Mentioned_Videos"
)

# keep common 2-char domain acronyms while dropping noise like 'ao'
SHORT_ALLOW = {
    "ai", "ml", "os", "ip", "db", "ui", "ux", "vr", "ar", "qa",
    "iv", "er", "ct", "tb", "r0", "cd", "ad", "ca", "io", "vm"
}

TOKEN_PATTERN = re.compile(
    r"[^\W_]+(?:[.'’][^\W_]+)*(?:-[^\W_]+(?:[.'’][^\W_]+)*)*"
)


def clean_body(body):
    body = html.unescape(body)
    body = body.replace("\u200b", " ").replace("\xa0", " ")

    kept_lines = []
    in_quote = False

    for line in body.split("\n"):
        if line.strip().startswith(">"):
            in_quote = True
        elif line.strip() == "":
            in_quote = False

        if not in_quote:
            kept_lines.append(line)

    body = "\n".join(kept_lines)

    body = re.sub(r"\[([^\]]+)\]\(https?://[^)]+\)", r"\1", body)
    body = re.sub(r"https?://\S+|www\.\S+", "", body)

    return body.strip()


def tokenize_body(body):
    body = body.lower()
    body = body.replace("\u2019", "'").replace("\u2018", "'")

    tokens = TOKEN_PATTERN.findall(body)

    words = []
    for token in tokens:
        if len(token) < 3 and token not in SHORT_ALLOW:
            continue
        for char in token:
            if char.isalpha():
                words.append(token)
                break
    return words


def process_comments(input_file, output_file, source_log):
    read = kept = skipped = 0
    with (
        open(input_file, encoding="utf-8") as source,
        open(output_file, "w", encoding="utf-8") as output,
        open(source_log, "w", encoding="utf-8") as log,
    ):
        for line in source:
            read += 1
            record = json.loads(line)
            body = record.get("body", "")
            reason = ""
            date = None
            if not body or body in ("[deleted]", "[removed]"):
                reason = "empty_or_removed"
            elif record.get("author") in BOTS:
                reason = "bot"
            elif record.get("distinguished") == "moderator":
                reason = "moderator"
            else:
                try:
                    date = datetime.fromtimestamp(float(record["created_utc"]), timezone.utc).strftime("%Y-%m-%d")
                except (KeyError, TypeError, ValueError, OverflowError):
                    reason = "invalid_timestamp"
                if not reason:
                    body = clean_body(body)
                    tokens = tokenize_body(body)
                    if not body:
                        reason = "empty_after_cleaning"
                    elif not tokens:
                        reason = "no_tokens"
            entry = {}
            for key in ("id", "link_id", "parent_id", "created_utc"):
                entry[key] = record.get(key)
            entry.update({"kept": not reason, "exclusion_reason": reason})
            log.write(json.dumps(entry, ensure_ascii=False) + "\n")
            if reason:
                skipped += 1
                continue
            record.update({"body": body, "tokens": tokens, "date": date})
            output.write(json.dumps(record, ensure_ascii=False) + "\n")
            kept += 1
    print(f"(preprocess) read: {read}, kept: {kept}, skipped: {skipped}")
