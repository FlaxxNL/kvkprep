"""Dates of the next event.

The event starts on a Monday and comes back every four weeks. From one known
start date the app works out the next one, so an admin does not have to look it
up. Registration closes one day before Day 1 at 00:00 UTC: the night from
Saturday to Sunday.

Both values can be changed with environment variables, in case the game ever
moves its calendar:

    EVENT_CYCLE_START   a date on which an event started, YYYY-MM-DD
    EVENT_CYCLE_DAYS    days between two events
"""
import os
from datetime import date, datetime, timedelta

DEFAULT_START = date(2026, 12, 28)
DEFAULT_DAYS = 28


def cycle():
    """Known start date and the number of days between two events."""
    start, days = DEFAULT_START, DEFAULT_DAYS
    try:
        start = datetime.strptime(os.environ.get("EVENT_CYCLE_START", ""), "%Y-%m-%d").date()
    except ValueError:
        pass
    try:
        days = int(os.environ.get("EVENT_CYCLE_DAYS", ""))
    except ValueError:
        pass
    if days < 1:
        days = DEFAULT_DAYS
    return start, days


def next_dates(now):
    """Return (date of Day 1, closing time) for the first event from today on.

    `now` is a UTC datetime. An event that starts today still counts. The
    closing time is None when it has already passed, which is the case on the
    last day before the event and on Day 1 itself.
    """
    start, days = cycle()
    behind = (now.date() - start).days
    steps = -(-behind // days)  # rounded up, also for a start date in the future
    starts_on = start + timedelta(days=steps * days)
    closes_at = datetime.combine(starts_on - timedelta(days=1), datetime.min.time())
    return starts_on, (closes_at if closes_at > now else None)
