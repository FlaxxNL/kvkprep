"""The schedule in a Discord channel, through a channel webhook.

One message per day. The first time the message is posted; after that the same
message is edited, so the channel does not fill up. Nothing here needs a bot.

The webhook address is a secret (anyone who has it can post in the channel):
it is never written to a log, an error text or a page.
"""
import hashlib
import json
import re

import requests

# Limits of Discord, with some room to spare
DESCRIPTION_LIMIT = 3900  # one embed: 4096
MESSAGE_LIMIT = 5600  # all embeds of one message together: 6000
MAX_EMBEDS = 10
TITLE_LIMIT = 250
NAME_LIMIT = 40
TIMEOUT = 5
GOLD = 0xE9B949

WEBHOOK_PATTERN = re.compile(
    r"^https://(?:(?:ptb|canary)\.)?discord(?:app)?\.com/api/(?:v\d+/)?webhooks/\d+/[A-Za-z0-9_.-]+$"
)

# Characters Discord reads as formatting, a link, a mention or a time stamp
_MARKDOWN = re.compile(r"([\\*_~`|>\[\]()<@:])")


def clean_webhook_url(value):
    """The webhook address without anything after a "?", or None when it is
    empty or not an address of a Discord webhook."""
    url = str(value or "").strip().split("?")[0].rstrip("/")
    return url if WEBHOOK_PATTERN.match(url) else None


def escape(value, limit=NAME_LIMIT):
    """Text a player typed, safe to show: one line, no formatting."""
    text = " ".join(str(value or "").split())
    if len(text) > limit:
        text = text[: limit - 1] + "…"
    return _MARKDOWN.sub(r"\\\1", text)


def build_message(event_name, day_title, rows, schedule_url=None, date_label=None):
    """What to send to Discord for one day.

    `rows` are the assigned slots in order, each a dict with `start` and `end`
    ("06:00"), `name`, `alliance`, `final` (confirmed) and `unix` (the start as
    a Unix time, or None when the date of Day 1 is not known). With `unix`
    Discord shows the time in the time zone of whoever reads it.
    """
    lines = []
    for row in rows:
        local = f" <t:{int(row['unix'])}:t>" if row.get("unix") is not None else ""
        tag = f"\\[{escape(row.get('alliance'), 12)}\\] " if row.get("alliance") else ""
        note = "" if row.get("final") else " *(not final yet)*"
        lines.append(f"`{row['start']}-{row['end']}`{local} {tag}**{escape(row.get('name'))}**{note}")

    with_local = any(row.get("unix") is not None for row in rows)
    if not rows:
        intro = "No time slots assigned."
    else:
        final = all(row.get("final") for row in rows)
        intro = ("Final schedule. " if final else "Not final yet: time slots can still change. ") + (
            "Times in UTC, followed by the time where you are."
            if with_local
            else "Times in UTC."
        )
    if date_label:
        intro = f"{date_label} (UTC). {intro}"

    title = f"{event_name} · {day_title}"
    if len(title) > TITLE_LIMIT:
        title = title[: TITLE_LIMIT - 1] + "…"
    more = "… and {count} more." + (f" Full schedule: {schedule_url}" if schedule_url else "")

    # Fill embed after embed; what does not fit in one message is counted
    blocks, current, used, left_out = [], intro, len(title) + len(intro), 0
    for index, line in enumerate(lines):
        if used + len(line) + 1 > MESSAGE_LIMIT - len(more) - 10:
            left_out = len(lines) - index
            break
        if len(current) + len(line) + 1 > DESCRIPTION_LIMIT:
            if len(blocks) + 1 >= MAX_EMBEDS:
                left_out = len(lines) - index
                break
            blocks.append(current)
            current = line
        else:
            current = f"{current}\n{line}"
        used += len(line) + 1
    if left_out:
        current = f"{current}\n{more.format(count=left_out)}"
    blocks.append(current)

    embeds = []
    for index, block in enumerate(blocks):
        embed = {"description": block, "color": GOLD}
        if index == 0:
            embed["title"] = title
            if schedule_url:
                embed["url"] = schedule_url
        embeds.append(embed)
    # No mentions, also not when the message is edited later
    return {"embeds": embeds, "allowed_mentions": {"parse": []}}


def fingerprint(payload):
    """A short mark of a message, to see whether anything changed."""
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()[:32]


def _call(method, url, **kwargs):
    """One call to Discord. Returns (response, None) or (None, short reason).
    The reason never holds the address: an error text of `requests` does."""
    try:
        return method(url, timeout=TIMEOUT, **kwargs), None
    except requests.RequestException as error:
        return None, type(error).__name__


def send(webhook_url, payload, message_id=None):
    """Edit the message `message_id`, or post a new one when there is none or
    it was deleted in Discord.

    Returns (outcome, message_id, reason): outcome is "updated", "posted" or
    "failed"; the reason is a short text without the webhook address.
    """
    if message_id:
        response, reason = _call(requests.patch, f"{webhook_url}/messages/{message_id}", json=payload)
        if response is None:
            return "failed", message_id, reason
        if response.status_code == 200:
            return "updated", message_id, None
        if response.status_code != 404:
            return "failed", message_id, f"HTTP {response.status_code}"
        # 404: the message is gone (or the webhook is another one): post again
    response, reason = _call(requests.post, webhook_url, params={"wait": "true"}, json=payload)
    if response is None:
        return "failed", None, reason
    if response.status_code != 200:
        return "failed", None, f"HTTP {response.status_code}"
    try:
        new_id = str(response.json()["id"])
    except (ValueError, KeyError, TypeError):
        return "failed", None, "no message id in the answer"
    if not new_id.isdigit():
        return "failed", None, "no message id in the answer"
    return "posted", new_id, None
