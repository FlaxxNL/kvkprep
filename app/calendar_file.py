"""A calendar file (iCalendar, RFC 5545) for one time slot.

Phones and computers open such a file in their own calendar app, which shows
the slot in the owner's time zone. Times are written in UTC.
"""
from datetime import datetime, timedelta, timezone


def slot_times(starts_on, day_number, start_minutes, length_minutes=30):
    """Start and end of a slot as UTC datetimes.

    `starts_on` is the date of Day 1, `day_number` the number in "Day 4" and
    `start_minutes` the minutes after 00:00 UTC of that day (-15 for the slot
    that starts at 23:45 the evening before).
    """
    midnight = datetime(starts_on.year, starts_on.month, starts_on.day)
    start = midnight + timedelta(days=day_number - 1, minutes=start_minutes)
    return start, start + timedelta(minutes=length_minutes)


def escape_text(value):
    """Text as iCalendar wants it: backslash, semicolon, comma and line breaks escaped."""
    text = str(value or "")
    text = text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\\n")
    # Other control characters have no place in a calendar file
    return "".join(ch for ch in text if ch >= " " or ch == "\t")


def fold(line):
    """Lines longer than 75 bytes continue on the next line after a space,
    without cutting a character in two."""
    parts = []
    current = ""
    size = 0
    limit = 75
    for ch in line:
        width = len(ch.encode("utf-8"))
        if size + width > limit:
            parts.append(current)
            current = " "
            size = 1
        current += ch
        size += width
    parts.append(current)
    return "\r\n".join(parts)


def stamp(moment):
    return moment.strftime("%Y%m%dT%H%M%SZ")


def build(uid, start, end, summary, description="", url="", now=None, reminder_minutes=15):
    """The text of a calendar file with one event and one reminder."""
    now = now or datetime.now(timezone.utc).replace(tzinfo=None)
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Kingdom Appointment Planner//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        "BEGIN:VEVENT",
        f"UID:{escape_text(uid)}",
        f"DTSTAMP:{stamp(now)}",
        f"DTSTART:{stamp(start)}",
        f"DTEND:{stamp(end)}",
        f"SUMMARY:{escape_text(summary)}",
    ]
    if description:
        lines.append(f"DESCRIPTION:{escape_text(description)}")
    if url:
        # A URL is written as it is; only line breaks could break the file
        lines.append("URL:" + "".join(ch for ch in str(url) if ch > " "))
    lines += [
        "BEGIN:VALARM",
        "ACTION:DISPLAY",
        f"DESCRIPTION:{escape_text(summary)}",
        f"TRIGGER:-PT{int(reminder_minutes)}M",
        "END:VALARM",
        "END:VEVENT",
        "END:VCALENDAR",
    ]
    return "\r\n".join(fold(line) for line in lines) + "\r\n"
