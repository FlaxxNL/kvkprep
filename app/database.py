import json
import os
import secrets
import sqlite3

from flask import g

DATABASE_PATH = os.environ.get("DATABASE_PATH", "data/planner.db")

# WAL is fastest on a local disk but unsafe on network shares (Azure Files,
# used by App Service /home). Set SQLITE_JOURNAL_MODE=DELETE there.
_ALLOWED_JOURNAL_MODES = {"WAL", "DELETE", "TRUNCATE", "PERSIST"}
SQLITE_JOURNAL_MODE = os.environ.get("SQLITE_JOURNAL_MODE", "WAL").upper()
if SQLITE_JOURNAL_MODE not in _ALLOWED_JOURNAL_MODES:
    SQLITE_JOURNAL_MODE = "WAL"


def get_db():
    db = getattr(g, "_database", None)
    if db is None:
        db = g._database = sqlite3.connect(DATABASE_PATH, timeout=30.0)
        db.execute(f"PRAGMA journal_mode={SQLITE_JOURNAL_MODE}")
        # Enforce foreign key constraints
        db.execute("PRAGMA foreign_keys = ON")
    return db


def init_db():
    db = get_db()
    cursor = db.cursor()

    # 1. Ensure 'events' table exists
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            uid TEXT UNIQUE NOT NULL,
            name TEXT NOT NULL,
            active_days TEXT NOT NULL,
            admin_secret TEXT NOT NULL,
            slot_count INTEGER DEFAULT 49,
            server_id INTEGER DEFAULT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # Check if 'slot_count' column exists in existing database
    cursor.execute("PRAGMA table_info(events)")
    columns = [column[1] for column in cursor.fetchall()]
    if "slot_count" not in columns:
        try:
            cursor.execute(
                "ALTER TABLE events ADD COLUMN slot_count INTEGER DEFAULT 49"
            )
        except sqlite3.OperationalError as e:
            if "duplicate column name" not in str(e):
                raise

    if "server_id" not in columns:
        try:
            cursor.execute(
                "ALTER TABLE events ADD COLUMN server_id INTEGER DEFAULT NULL"
            )
        except sqlite3.OperationalError as e:
            if "duplicate column name" not in str(e):
                raise

    # Single-kingdom mode: registration can be opened/closed and can close
    # automatically at a set time (closes_at, UTC "YYYY-MM-DDTHH:MM").
    for column, ddl in (
        ("is_open", "ALTER TABLE events ADD COLUMN is_open INTEGER DEFAULT 1"),
        ("closes_at", "ALTER TABLE events ADD COLUMN closes_at TEXT DEFAULT NULL"),
        # Date of Day 1 (UTC "YYYY-MM-DD"); gives the time slots a calendar date
        ("starts_on", "ALTER TABLE events ADD COLUMN starts_on TEXT DEFAULT NULL"),
        # Closing: "event" = one closing time for all days (closes_at);
        # "day" = each day closes close_hours hours before its own reset
        ("close_mode", "ALTER TABLE events ADD COLUMN close_mode TEXT DEFAULT 'event'"),
        ("close_hours", "ALTER TABLE events ADD COLUMN close_hours INTEGER DEFAULT 24"),
    ):
        if column not in columns:
            try:
                cursor.execute(ddl)
            except sqlite3.OperationalError as e:
                if "duplicate column name" not in str(e):
                    raise

    # Key/value settings (which event is the active one)
    cursor.execute(
        "CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)"
    )
    # Shared counters for rate limiting (works across gunicorn workers)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS rate_counters (
            key TEXT PRIMARY KEY,
            count INTEGER NOT NULL,
            expires_at INTEGER NOT NULL
        )
    """)
    # Player lookup cache (MightPulse), shared across workers
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS player_cache (
            fid TEXT PRIMARY KEY,
            nickname TEXT,
            avatar_url TEXT,
            alliance TEXT,
            fetched_at INTEGER NOT NULL
        )
    """)

    # Player PINs: protect a registration against changes by someone else.
    # One PIN per player per event, stored as a salted hash (see app/pins.py).
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS player_pins (
            event_uid TEXT NOT NULL,
            player_id TEXT NOT NULL,
            salt TEXT NOT NULL,
            pin_hash TEXT NOT NULL,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (event_uid, player_id)
        )
    """)

    # 2. Ensure 'submissions' table exists and has the correct schema
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS submissions (
            id TEXT PRIMARY KEY,
            event_uid TEXT NOT NULL,
            day_type TEXT NOT NULL,
            player_name TEXT NOT NULL,
            player_id TEXT NOT NULL,
            avatar_url TEXT,
            backpack_url TEXT,
            alliance_name TEXT,
            resources REAL NOT NULL,
            raw_data TEXT NOT NULL,
            feasible_slots TEXT NOT NULL,
            timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            status TEXT DEFAULT 'Pending',
            FOREIGN KEY (event_uid) REFERENCES events (uid)
        )
    """)

    # Table exists (just created or already there), check if 'avatar_url' column exists
    cursor.execute("PRAGMA table_info(submissions)")
    columns = [column[1] for column in cursor.fetchall()]
    if "avatar_url" not in columns:
        try:
            cursor.execute("ALTER TABLE submissions ADD COLUMN avatar_url TEXT")
        except sqlite3.OperationalError as e:
            # If another worker added it at the same time, ignore the error
            if "duplicate column name" not in str(e):
                raise

    if "backpack_url" not in columns:
        try:
            cursor.execute("ALTER TABLE submissions ADD COLUMN backpack_url TEXT")
        except sqlite3.OperationalError as e:
            if "duplicate column name" not in str(e):
                raise

    # Up to three of the player's time slots that suit them best (JSON list)
    if "favorite_slots" not in columns:
        try:
            cursor.execute("ALTER TABLE submissions ADD COLUMN favorite_slots TEXT")
        except sqlite3.OperationalError as e:
            if "duplicate column name" not in str(e):
                raise

    # Set when an admin put the player in a slot by hand (the admin's name);
    # empty for players who signed up themselves
    if "added_by" not in columns:
        try:
            cursor.execute("ALTER TABLE submissions ADD COLUMN added_by TEXT")
        except sqlite3.OperationalError as e:
            if "duplicate column name" not in str(e):
                raise

    # VIP players: first in line when slots are handed out. The label belongs
    # to the player, not to one event, and stays until an admin removes it.
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS vip_players (
            player_id TEXT PRIMARY KEY,
            added_by TEXT,
            added_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # Extra admin accounts. The main account "admin" is not in this table:
    # its password is the ADMIN_PASSWORD environment variable.
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS admin_users (
            username TEXT PRIMARY KEY,
            salt TEXT NOT NULL,
            password_hash TEXT NOT NULL,
            created_by TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            last_login TIMESTAMP DEFAULT NULL
        )
    """)

    # Leaderboard of the game on the /lola page: the best score per name
    # (see app/lola_scores.py). Not tied to an event.
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS lola_scores (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            name_key TEXT NOT NULL UNIQUE,
            score INTEGER NOT NULL,
            popped INTEGER NOT NULL,
            achieved_at INTEGER NOT NULL
        )
    """)

    # 3. Ensure 'assignments' table exists and has the correct schema
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS assignments (
            event_uid TEXT NOT NULL,
            day_type TEXT NOT NULL,
            slot_index INTEGER NOT NULL,
            player_id TEXT,
            is_locked BOOLEAN DEFAULT FALSE,
            PRIMARY KEY (event_uid, day_type, slot_index),
            FOREIGN KEY (event_uid) REFERENCES events (uid)
        )
    """)

    # Table exists, check if 'day_type' column exists AND is part of the primary key
    cursor.execute("PRAGMA table_info(assignments)")
    columns_info = cursor.fetchall()
    columns = [c[1] for c in columns_info]
    pk_columns = [c[1] for c in columns_info if c[5] > 0]

    # We need day_type to be in the columns AND in the primary key
    if "day_type" not in columns or "day_type" not in pk_columns:
        print("DEBUG: Migrating assignments table to new primary key...")
        try:
            # 0. Drop any old indexes that might be enforcing the old unique constraint
            cursor.execute("DROP INDEX IF EXISTS idx_assignments_unique")

            # 1. Rename existing table
            cursor.execute("ALTER TABLE assignments RENAME TO assignments_old")
            print("DEBUG: Renamed assignments to assignments_old")

            # 2. Create new table with correct PK
            cursor.execute("""
                CREATE TABLE assignments (
                    event_uid TEXT NOT NULL,
                    day_type TEXT NOT NULL,
                    slot_index INTEGER NOT NULL,
                    player_id TEXT,
                    is_locked BOOLEAN DEFAULT FALSE,
                    PRIMARY KEY (event_uid, day_type, slot_index),
                    FOREIGN KEY (event_uid) REFERENCES events (uid)
                )
            """)
            print("DEBUG: Created new assignments table with composite primary key")

            # 3. Copy data
            if "day_type" in columns:
                cursor.execute(
                    "INSERT INTO assignments (event_uid, day_type, slot_index, player_id, is_locked) SELECT event_uid, day_type, slot_index, player_id, is_locked FROM assignments_old"
                )
            else:
                # Legacy data is assumed to be construction
                cursor.execute(
                    "INSERT INTO assignments (event_uid, day_type, slot_index, player_id, is_locked) SELECT event_uid, 'construction', slot_index, player_id, is_locked FROM assignments_old"
                )
            print("DEBUG: Copied data from assignments_old to assignments")

            # 4. Drop old table
            cursor.execute("DROP TABLE assignments_old")
            print("DEBUG: Dropped assignments_old table")
        except sqlite3.OperationalError as e:
            print(f"DEBUG: Migration error: {e}")
            # Handle concurrency (another worker might be doing this)
            if "already exists" in str(e) or "duplicate column name" in str(e):
                # Check if the new table is actually correct now
                cursor.execute("PRAGMA table_info(assignments)")
                new_cols = cursor.fetchall()
                if any(c[1] == "day_type" and c[5] > 0 for c in new_cols):
                    print("DEBUG: Migration already completed by another worker.")
                else:
                    raise
            elif "no such table" in str(e) and "assignments_old" in str(e):
                print(
                    "DEBUG: assignments_old already dropped, migration likely finished."
                )
            else:
                raise

    db.commit()
    ensure_active_event(db)


DEFAULT_ACTIVE_DAYS = {
    "construction": True,
    "training": True,
    "research": True,
    "research_day": 2,
    "combo": True,
}


def get_setting(db, key, default=None):
    row = db.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row[0] if row and row[0] is not None else default


def set_setting(db, key, value):
    db.execute(
        "INSERT INTO settings (key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )


def create_event(db, name, slot_count=48, server_id=None, is_open=1, uid=None):
    """Insert a new, empty event and return its uid (not yet made active)."""
    if uid is None:
        alphabet = "abcdefghijklmnopqrstuvwxyz0123456789"
        while True:
            uid = "".join(secrets.choice(alphabet) for _ in range(8))
            if not db.execute("SELECT 1 FROM events WHERE uid = ?", (uid,)).fetchone():
                break
    db.execute(
        "INSERT OR IGNORE INTO events (uid, name, active_days, admin_secret, slot_count, server_id, is_open) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            uid,
            name,
            json.dumps(DEFAULT_ACTIVE_DAYS),
            secrets.token_urlsafe(16),  # legacy column, no longer used for login
            slot_count,
            server_id,
            1 if is_open else 0,
        ),
    )
    return uid


def ensure_active_event(db):
    """Make sure exactly one event is marked active and return its uid.

    Existing database: the most recently created event becomes the active one.
    Empty database: a default event is created.
    """
    uid = get_setting(db, "active_event_uid")
    if uid and db.execute("SELECT 1 FROM events WHERE uid = ?", (uid,)).fetchone():
        return uid
    row = db.execute("SELECT uid FROM events ORDER BY id DESC LIMIT 1").fetchone()
    if row:
        uid = row[0]
    else:
        # Fixed uid + INSERT OR IGNORE: safe when two workers start at once.
        uid = create_event(
            db, os.environ.get("EVENT_NAME", "KvK Prep"), slot_count=48, uid="main"
        )
    set_setting(db, "active_event_uid", uid)
    db.commit()
    return uid


def init_app(app):
    @app.teardown_appcontext
    def close_connection(exception):
        db = getattr(g, "_database", None)
        if db is not None:
            db.close()

    with app.app_context():
        # Ensure the data directory exists
        data_dir = os.path.dirname(DATABASE_PATH)
        os.makedirs(data_dir, exist_ok=True)
        init_db()
