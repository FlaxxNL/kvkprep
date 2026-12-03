"""Small fixed-window rate limiter backed by SQLite.

The counters live in the database (table rate_counters), so the limits hold
across all gunicorn workers and survive a restart.
"""

import random
import time


def _window(key: str, window_seconds: int) -> tuple[str, int]:
    now = int(time.time())
    start = now - (now % window_seconds)
    return f"{key}:{start}", start + window_seconds


def used(db, key: str, window_seconds: int) -> int:
    """How much of the current window is already used."""
    full_key, _ = _window(key, window_seconds)
    row = db.execute(
        "SELECT count FROM rate_counters WHERE key = ?", (full_key,)
    ).fetchone()
    return int(row[0]) if row else 0


def remaining(db, key: str, limit: int, window_seconds: int) -> int:
    return max(0, limit - used(db, key, window_seconds))


def hit(db, key: str, limit: int, window_seconds: int, cost: int = 1) -> bool:
    """Count `cost` against the current window.

    Returns True when it fits within `limit` (and is recorded), False when the
    limit would be exceeded (nothing is recorded). One atomic SQL statement, so
    two workers cannot both slip past the limit.
    """
    if cost <= 0:
        return True
    if cost > limit:
        return False
    full_key, expires_at = _window(key, window_seconds)
    cursor = db.execute(
        "INSERT INTO rate_counters (key, count, expires_at) VALUES (?, ?, ?) "
        "ON CONFLICT(key) DO UPDATE SET count = count + excluded.count "
        "WHERE rate_counters.count + excluded.count <= ?",
        (full_key, cost, expires_at, limit),
    )
    allowed = cursor.rowcount == 1
    if random.random() < 0.02:  # noqa: S311 - housekeeping, not security
        db.execute(
            "DELETE FROM rate_counters WHERE expires_at < ?", (int(time.time()),)
        )
    db.commit()
    return allowed
