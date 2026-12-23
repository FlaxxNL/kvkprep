"""The leaderboard of Lola's game (/lola): the best score per name.

A browser game cannot be made cheat-proof: the score is counted on the
player's own device. What is refused here is a score that the game cannot
give; the rest is up to the admins, who can remove an entry on the admin page.
"""

import time
import unicodedata

NAME_MAX = 16  # characters in a name
SHOWN = 10  # places shown on the page
KEPT = 100  # places kept in the database

# The most a round can give. The game (app/static/lola.js) hands out about 75
# balloons in a round, worth about 125 points together and never more than
# about 160; a balloon is worth 1, 3 or 5. Raise these when the game changes.
MAX_SCORE = 250
MAX_POPPED = 115
MAX_POINTS_PER_BALLOON = 5

_ORDER = "score DESC, achieved_at ASC, id ASC"

# Not letters at all: control and format characters (line breaks, zero-width
# characters, text-direction switches), private-use and broken characters
_DROPPED = {"Cc", "Cf", "Co", "Cs", "Zl", "Zp"}


def clean_name(value) -> str:
    """The name as it is kept and shown: one line, no invisible characters,
    at most NAME_MAX characters. Empty when nothing readable is left."""
    if not isinstance(value, str):
        return ""
    text = unicodedata.normalize("NFC", value[:200])
    text = "".join(
        " " if char.isspace() else char
        for char in text
        if char.isspace() or unicodedata.category(char) not in _DROPPED
    )
    text = " ".join(text.split())[:NAME_MAX].strip()
    # A name of combining marks only has nothing to show
    if not any(unicodedata.category(char)[0] not in ("M", "Z") for char in text):
        return ""
    return text


def name_key(name: str) -> str:
    """Two spellings of one name ("Lola", "LOLA") share one place."""
    return unicodedata.normalize("NFKC", name).casefold()


def valid_result(score, popped) -> bool:
    """Whether a round of the game can end with this score."""
    for number in (score, popped):
        if isinstance(number, bool) or not isinstance(number, int):
            return False
    return (
        1 <= popped <= MAX_POPPED
        and popped <= score <= min(MAX_SCORE, popped * MAX_POINTS_PER_BALLOON)
    )


def entries(db, limit: int = KEPT) -> list[dict]:
    """The leaderboard from the top: rank, name, score and when it was set."""
    rows = db.execute(
        f"SELECT id, name, score, achieved_at FROM lola_scores ORDER BY {_ORDER} LIMIT ?",  # noqa: S608
        (limit,),
    ).fetchall()
    return [
        {"rank": place, "id": row[0], "name": row[1], "score": row[2], "achieved_at": row[3]}
        for place, row in enumerate(rows, start=1)
    ]


def top(db) -> list[dict]:
    """What the page shows: the first SHOWN places."""
    return [
        {"rank": entry["rank"], "name": entry["name"], "score": entry["score"]}
        for entry in entries(db, SHOWN)
    ]


def save(db, name: str, score: int, popped: int) -> dict:
    """Keep a score when it is this name's best.

    Returns {"improved", "best", "rank"}: whether it was kept, the name's best
    score and its place (None when it did not reach the leaderboard).
    """
    key = name_key(name)
    # One statement, so two rounds saved at the same moment cannot both win
    cursor = db.execute(
        "INSERT INTO lola_scores (name, name_key, score, popped, achieved_at) VALUES (?, ?, ?, ?, ?) "
        "ON CONFLICT(name_key) DO UPDATE SET name = excluded.name, score = excluded.score, "
        "popped = excluded.popped, achieved_at = excluded.achieved_at "
        "WHERE excluded.score > lola_scores.score",
        (name, key, score, popped, int(time.time())),
    )
    improved = cursor.rowcount == 1
    # No more than KEPT places, however many names are tried
    db.execute(
        f"DELETE FROM lola_scores WHERE id NOT IN (SELECT id FROM lola_scores ORDER BY {_ORDER} LIMIT ?)",  # noqa: S608
        (KEPT,),
    )
    db.commit()
    row = db.execute("SELECT id, score FROM lola_scores WHERE name_key = ?", (key,)).fetchone()
    if row is None:
        return {"improved": False, "best": score, "rank": None}
    rank = next((entry["rank"] for entry in entries(db) if entry["id"] == row[0]), None)
    return {"improved": improved, "best": row[1], "rank": rank}


def remove(db, entry_id) -> dict | None:
    """Take one entry off the leaderboard. Returns what was removed, or None."""
    row = db.execute("SELECT name, score FROM lola_scores WHERE id = ?", (entry_id,)).fetchone()
    if row is None:
        return None
    db.execute("DELETE FROM lola_scores WHERE id = ?", (entry_id,))
    db.commit()
    return {"name": row[0], "score": row[1]}


def clear(db) -> int:
    """Empty the leaderboard. Returns how many entries there were."""
    count = db.execute("DELETE FROM lola_scores").rowcount
    db.commit()
    return count
