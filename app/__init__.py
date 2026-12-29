import csv
import functools
import hashlib
import hmac
import io
import json
import logging
import mimetypes
import os
import re
import sqlite3
import time
import unicodedata
from datetime import datetime, timedelta, timezone
from logging.handlers import RotatingFileHandler
from flask_babel import Babel

from flask import (
    Flask,
    Response,
    abort,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    send_from_directory,
    session,
    url_for,
)
from flask_wtf.csrf import CSRFProtect
from markupsafe import Markup, escape
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.utils import secure_filename

from config import Config

from . import admins, calendar_file, database, discord_post, event_cycle, logic, lola_scores, pins, player_lookup, ratelimit, translations
from .logic import (
    format_minutes,
    get_ordered_active_days,
    research_day_number,
)

# Ensure .js files are served with the correct MIME type
mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("font/woff2", ".woff2")


def western_digits(text):
    """Digits typed on an Arabic, Persian or full-width (Chinese, Japanese,
    Korean) keyboard as plain 0-9: '١٢٣' and '１２３' both become '123'."""
    text = str(text or "")
    if text.isascii():
        return text
    return "".join(
        str(unicodedata.decimal(char)) if char.isdecimal() else char for char in text
    )


def language_from_header(header, available):
    """The visitor's preferred language that the app has, from the browser's
    Accept-Language header ("tr-TR,tr;q=0.9,en;q=0.8"), or None.

    Every browser sends this header by itself: it is the language list set on
    the phone, not the visitor's location."""
    choices = []
    for position, part in enumerate(str(header or "")[:500].split(",")[:20]):
        tag, _, parameter = part.strip().partition(";")
        tag = tag.strip().lower()
        if not tag or tag == "*":
            continue
        quality = 1.0
        parameter = parameter.replace(" ", "")
        if parameter.startswith("q="):
            try:
                quality = float(parameter[2:])
            except ValueError:
                quality = 0.0
        if quality > 0:
            choices.append((-quality, position, tag))
    known = {code.lower(): code for code in available}
    for _quality, _position, tag in sorted(choices):
        if tag in known:
            return known[tag]
        parts = tag.split("-")
        primary = parts[0]
        if primary == "zh":
            # Traditional Chinese for Taiwan, Hong Kong and Macau (and for an
            # explicit "Hant"), Simplified for everyone else. When the app
            # has only one of the two, every Chinese reader gets that one.
            traditional = "hant" in parts or (
                "hans" not in parts and any(region in parts for region in ("tw", "hk", "mo"))
            )
            order = ("zh-hant", "zh-hans") if traditional else ("zh-hans", "zh-hant")
            for code in order:
                if code in known:
                    return known[code]
        if primary in known:
            return known[primary]
    return None


def validate_safe_url(url: str | None) -> str | None:
    """Ensure URL uses only safe HTTP(S) or static relative schemes."""
    if not url or not isinstance(url, str):
        return None
    cleaned = url.strip()
    if cleaned.startswith(("http://", "https://", "/static/")):
        return cleaned
    return None


def generate_slot_labels(slot_count=49):
    labels = []
    for i in range(slot_count):
        if slot_count == 48:
            start_total_minutes = i * 30
        else:
            start_total_minutes = (i * 30) - 15

        if start_total_minutes < 0:
            start_total_minutes += 24 * 60

        start_hour = start_total_minutes // 60
        start_min = start_total_minutes % 60

        end_total_minutes = start_total_minutes + 30
        end_hour = (end_total_minutes // 60) % 24
        end_min = end_total_minutes % 60

        labels.append(
            f"{start_hour:02d}:{start_min:02d}-\u200b{end_hour:02d}:{end_min:02d}"
        )
    return labels


def create_app():
    app = Flask(__name__)
    app.config.from_object(Config)

    # Railway and Azure App Service terminate HTTPS at their proxy and forward
    # plain HTTP. Trust the proxy's X-Forwarded-Proto/Host so generated links
    # (player, admin and schedule URLs) use https:// instead of http://.
    app.wsgi_app = ProxyFix(app.wsgi_app, x_proto=1, x_host=1)

    # On Railway / Azure App Service the app is publicly reachable: refuse to
    # start with the built-in development secrets, which are in the source code.
    hosted = os.environ.get("RAILWAY_ENVIRONMENT") or os.environ.get("WEBSITE_SITE_NAME")
    if hosted and not (
        os.environ.get("SECRET_KEY")
        and (os.environ.get("ADMIN_PASSWORD") or os.environ.get("SUPERADMIN_SECRET"))
    ):
        raise RuntimeError(
            "SECRET_KEY and ADMIN_PASSWORD must be set as environment variables."
        )
    if hosted and len(Config.ADMIN_PASSWORD) < 10:
        print("WARNING: ADMIN_PASSWORD is shorter than 10 characters; choose a longer one.")
    # How long an admin stays logged in on a device
    app.permanent_session_lifetime = timedelta(hours=Config.ADMIN_SESSION_HOURS)
    babel = Babel(app)
    CSRFProtect(app)
    database.init_app(app)

    # ------------------------------------------------------------------
    # Single-kingdom helpers: there is always exactly one active event.
    # ------------------------------------------------------------------

    def utcnow():
        return datetime.now(timezone.utc).replace(tzinfo=None)

    def parse_closes_at(value):
        """Closing time is stored as UTC text 'YYYY-MM-DDTHH:MM'."""
        try:
            return datetime.strptime(str(value)[:16], "%Y-%m-%dT%H:%M")
        except (TypeError, ValueError):
            return None

    def parse_starts_on(value):
        """The date of Day 1 is stored as UTC text 'YYYY-MM-DD'."""
        try:
            return datetime.strptime(str(value)[:10], "%Y-%m-%d").date()
        except (TypeError, ValueError):
            return None

    def next_event_dates():
        """Suggested dates for the next event, as the text the form fields use."""
        starts_on, closes_at = event_cycle.next_dates(utcnow())
        return {
            "starts_on": starts_on.isoformat(),
            "closes_at": closes_at.strftime("%Y-%m-%dT%H:%M") if closes_at else None,
            "starts_label": f"{starts_on:%A} {starts_on.day} {starts_on:%B %Y}",
            "closes_label": f"{closes_at:%A} {closes_at.day} {closes_at:%B} at {closes_at:%H:%M} UTC" if closes_at else None,
        }

    def get_active_event(db):
        db.row_factory = sqlite3.Row
        uid = database.get_setting(db, "active_event_uid")
        event = None
        if uid:
            event = db.execute("SELECT * FROM events WHERE uid = ?", (uid,)).fetchone()
        if event is None:
            uid = database.ensure_active_event(db)
            event = db.execute("SELECT * FROM events WHERE uid = ?", (uid,)).fetchone()
        return event

    # ---- Closing ------------------------------------------------------
    # Two ways, chosen on the admin page. "event": one closing time for all
    # days (closes_at). "day": each day closes a number of hours before its
    # own reset, which is 00:00 UTC on that day; this needs the date of Day 1.

    CLOSE_HOURS_DEFAULT = 24
    CLOSE_HOURS_MAX = 168

    def close_hours(event):
        try:
            hours = int(event["close_hours"])
        except (TypeError, ValueError):
            hours = CLOSE_HOURS_DEFAULT
        return min(max(hours, 1), CLOSE_HOURS_MAX)

    def closes_per_day(event):
        """True when each day closes on its own. Without the date of Day 1
        there is nothing to count back from, so the one closing time counts."""
        return event["close_mode"] == "day" and parse_starts_on(event["starts_on"]) is not None

    def active_day_list(event):
        try:
            config = json.loads(event["active_days"])
        except (json.JSONDecodeError, TypeError):
            config = {}
        return get_ordered_active_days(config), config

    def day_closes_at(event, day, config):
        """Per-day closing: when sign-up for this day closes (UTC)."""
        reset = datetime.combine(
            parse_starts_on(event["starts_on"]), datetime.min.time()
        ) + timedelta(days=max(day_number(day, config), 1) - 1)
        return reset - timedelta(hours=close_hours(event))

    def open_days(event):
        """The days a player can still sign up for or change, in order."""
        days, config = active_day_list(event)
        if event["is_open"] == 0:
            return []
        now = utcnow()
        if closes_per_day(event):
            return [day for day in days if now < day_closes_at(event, day, config)]
        closes = parse_closes_at(event["closes_at"]) if event["closes_at"] else None
        return days if closes is None or now < closes else []

    def signup_days(event):
        """The days on the sign-up form. A day that has closed is left alone,
        the same way as a day that is switched off: its sign-ups are kept."""
        if closes_per_day(event):
            return open_days(event)
        return active_day_list(event)[0]

    def registration_open(event):
        """Open unless switched off by an admin or past the closing time. With
        a closing time per day: open as long as one day is."""
        if event["is_open"] == 0:
            return False
        if closes_per_day(event):
            return bool(open_days(event))
        closes = parse_closes_at(event["closes_at"]) if event["closes_at"] else None
        return closes is None or utcnow() < closes

    # ---- Automatic assignment ----------------------------------------
    # Two switches on the admin page, both on unless an admin switched them
    # off: hand out the slots again after every sign-up, and confirm all
    # slots once registration is closed.

    def auto_setting(db, key):
        return database.get_setting(db, key, "1") != "0"

    def auto_assign(db, event_uid, reason, days=None):
        """Hand out the slots again if that switch is on. Confirmed slots stay.
        `days` limits it to those days; None means all days.
        A failure here must never get in the way of a sign-up."""
        if not auto_setting(db, "auto_assign"):
            return False
        if days is not None and not days:
            return False
        try:
            if days is None:
                logic.run_distribution_algorithm(event_uid)
            else:
                for day in days:
                    logic.run_distribution_algorithm(event_uid, day)
        except Exception as error:  # noqa: BLE001
            db.rollback()
            app.audit_logger.error(f"AUTO: Automatic assignment failed ({reason}): {error}")
            return False
        app.audit_logger.info(f"AUTO: Slots assigned in event {event_uid} ({reason})")
        return True

    def assign_days(event):
        """The days automatic assignment covers after a sign-up. With a closing
        time per day a day that has closed is final, so only the open days."""
        return open_days(event) if closes_per_day(event) else None

    def confirm_all(db, event_uid, day=None):
        """Confirm every assigned slot of the event, or of one day; returns how
        many were tentative."""
        only_day, args = ("", (event_uid,)) if day is None else (" AND day_type = ?", (event_uid, day))
        cursor = db.execute(
            f"UPDATE assignments SET is_locked = 1 WHERE event_uid = ?{only_day} AND is_locked = 0",
            args,
        )
        db.execute(
            f"UPDATE submissions SET status = 'Locked' WHERE event_uid = ?{only_day} AND EXISTS ("
            "SELECT 1 FROM assignments a WHERE a.event_uid = submissions.event_uid "
            "AND a.day_type = submissions.day_type AND a.player_id = submissions.player_id)",
            args,
        )
        db.commit()
        return cursor.rowcount

    def closed_marker(event_uid, day=None):
        return f"closed_done:{event_uid}" + (f":{day}" if day else "")

    def forget_closed_markers(db, event_uid):
        """Drop every "already finished" mark of the event, for all days."""
        db.execute(
            "DELETE FROM settings WHERE key = ? OR key LIKE ?",
            (closed_marker(event_uid), closed_marker(event_uid) + ":%"),
        )

    @app.before_request
    def finish_closed_registration():
        """Once after registration closes (by the clock or by an admin): assign
        one last time and confirm all slots, as far as the switches say so.
        With a closing time per day this happens for each day when it closes.
        There is no timer in the app, so the first visit after closing does it."""
        if request.endpoint in (None, "static"):
            return None
        db = database.get_db()
        event = get_active_event(db)
        event_uid = event["uid"]
        if closes_per_day(event):
            still_open = open_days(event)
            units = [(day, day in still_open) for day in active_day_list(event)[0]]
        else:
            units = [(None, registration_open(event))]
        closed_now = []
        for day, is_open in units:
            key = closed_marker(event_uid, day)
            done = database.get_setting(db, key)
            if is_open:
                if done:
                    # Opened again: the next closing counts as a new one
                    db.execute("DELETE FROM settings WHERE key = ?", (key,))
                    db.commit()
                continue
            if done:
                continue
            # Only one of several workers gets to do it
            cursor = db.execute(
                "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
                (key, utcnow().strftime("%Y-%m-%dT%H:%M")),
            )
            db.commit()
            if cursor.rowcount != 1:
                continue
            what = "Registration" if day is None else f"Registration for {day}"
            try:
                assigned = auto_assign(
                    db,
                    event_uid,
                    "registration closed" if day is None else f"registration for {day} closed",
                    days=None if day is None else [day],
                )
                confirmed = None
                if auto_setting(db, "auto_confirm"):
                    confirmed = confirm_all(db, event_uid, day)
                    app.audit_logger.info(
                        f"AUTO: {what} closed, {confirmed} slot(s) confirmed in event {event_uid}"
                    )
                if not assigned and confirmed is None:
                    app.audit_logger.info(
                        f"AUTO: {what} closed in event {event_uid}; nothing to do, both switches are off"
                    )
                closed_now.extend(active_day_list(event)[0] if day is None else [day])
            except Exception as error:  # noqa: BLE001
                db.rollback()
                db.execute("DELETE FROM settings WHERE key = ?", (key,))
                db.commit()
                app.audit_logger.error(f"AUTO: Finishing the closed registration failed: {error}")
        discord_after_closing(db, event, closed_now)
        return None

    # ---- Discord ------------------------------------------------------
    # With DISCORD_WEBHOOK_URL set, the schedule of a day is posted in that
    # channel when the day closes: one message per day, edited afterwards
    # when an admin changes a slot. See app/discord_post.py.

    DISCORD_RETRY_MINUTES = 10
    DISCORD_RETRIES = 6

    def discord_webhook():
        return discord_post.clean_webhook_url(Config.DISCORD_WEBHOOK_URL)

    def discord_key(kind, event_uid, day):
        return f"discord_{kind}:{event_uid}:{day}"

    def discord_rows(db, event, day, config):
        """The assigned slots of a day, in order, as discord_post wants them."""
        slot_count = event["slot_count"] or 49
        starts = slot_start_minutes(slot_count)
        starts_on = parse_starts_on(event["starts_on"]) if event["starts_on"] else None
        rows = []
        for row in db.execute(
            "SELECT a.slot_index, a.is_locked, s.player_name, s.alliance_name "
            "FROM assignments a JOIN submissions s ON s.event_uid = a.event_uid "
            "AND s.day_type = a.day_type AND s.player_id = a.player_id "
            "WHERE a.event_uid = ? AND a.day_type = ? ORDER BY a.slot_index",
            (event["uid"], day),
        ).fetchall():
            if not 0 <= row["slot_index"] < slot_count:
                continue
            start = starts[row["slot_index"]]
            unix = None
            if starts_on is not None:
                begins = calendar_file.slot_times(starts_on, max(day_number(day, config), 1), start)[0]
                unix = int(begins.replace(tzinfo=timezone.utc).timestamp())
            rows.append(
                {
                    "start": hhmm(start),
                    "end": hhmm(start + 30),
                    "name": row["player_name"],
                    "alliance": row["alliance_name"],
                    "final": bool(row["is_locked"]),
                    "unix": unix,
                }
            )
        return rows

    def discord_sync(db, event, days, create, force=False):
        """Bring the Discord message of each of these days up to date.

        `create`: post a message for a day that has none yet (and has slots);
        without it only messages that exist are edited. `force`: send also
        when nothing changed, which puts back a message deleted in Discord.
        Returns the days per outcome, or None when no webhook is set.
        """
        webhook = discord_webhook()
        if not webhook:
            return None
        event_uid = event["uid"]
        config = active_day_list(event)[1]
        starts_on = parse_starts_on(event["starts_on"]) if event["starts_on"] else None
        try:
            schedule_url = url_for("schedule", _external=True)
        except Exception:  # noqa: BLE001
            schedule_url = None
        result = {"posted": [], "updated": [], "failed": [], "same": [], "skipped": [], "reason": None}
        for day in days:
            message_key = discord_key("msg", event_uid, day)
            mark_key = discord_key("mark", event_uid, day)
            message_id = database.get_setting(db, message_key)
            rows = discord_rows(db, event, day, config)
            if not message_id and (not create or not rows):
                result["skipped"].append(day)
                continue
            date_label = None
            if starts_on is not None:
                date = starts_on + timedelta(days=max(day_number(day, config), 1) - 1)
                date_label = f"{date:%A} {date.day} {date:%B %Y}"
            payload = discord_post.build_message(
                event["name"], admin_day_title(day, config), rows, schedule_url, date_label
            )
            mark = discord_post.fingerprint(payload)
            if message_id and not force and database.get_setting(db, mark_key) == mark:
                result["same"].append(day)
                continue
            outcome, new_id, reason = discord_post.send(webhook, payload, message_id)
            if outcome == "failed":
                result["failed"].append(day)
                result["reason"] = reason
                app.audit_logger.error(
                    f"DISCORD: Schedule for {day} in event {event_uid} not sent ({reason})"
                )
                continue
            database.set_setting(db, message_key, new_id)
            database.set_setting(db, mark_key, mark)
            db.execute("DELETE FROM settings WHERE key = ?", (discord_key("due", event_uid, day),))
            db.commit()
            result[outcome].append(day)
            app.audit_logger.info(
                f"DISCORD: Schedule for {day} in event {event_uid} {outcome} ({len(rows)} slot(s))"
            )
        return result

    def discord_after_closing(db, event, closed_now):
        """Post the days that just closed. A day Discord did not take is tried
        again every DISCORD_RETRY_MINUTES minutes, DISCORD_RETRIES times."""
        if not discord_webhook():
            return
        try:
            event_uid = event["uid"]
            now = utcnow()
            waiting = {}
            for row in db.execute(
                "SELECT key, value FROM settings WHERE key LIKE ?",
                (discord_key("due", event_uid, "%"),),
            ).fetchall():
                tries, _, stamp = str(row["value"]).partition("|")
                last = parse_closes_at(stamp)
                if last is None or now - last >= timedelta(minutes=DISCORD_RETRY_MINUTES):
                    waiting[row["key"].rsplit(":", 1)[1]] = int(tries) if tries.isdigit() else 0
            days = list(closed_now) + [day for day in waiting if day not in closed_now]
            if not days:
                return
            result = discord_sync(db, event, days, create=True)
            for day in result["failed"]:
                tries = waiting.get(day, 0) + 1
                key = discord_key("due", event_uid, day)
                if tries > DISCORD_RETRIES:
                    db.execute("DELETE FROM settings WHERE key = ?", (key,))
                    app.audit_logger.error(
                        f"DISCORD: Gave up on the schedule for {day} in event {event_uid}; "
                        'use "Post schedule to Discord" on the admin page'
                    )
                else:
                    database.set_setting(db, key, f"{tries}|{now:%Y-%m-%dT%H:%M}")
            for day in days:
                if day not in result["failed"]:
                    db.execute("DELETE FROM settings WHERE key = ?", (discord_key("due", event_uid, day),))
            db.commit()
        except Exception as error:  # noqa: BLE001
            db.rollback()
            app.audit_logger.error(f"DISCORD: Posting after closing failed ({type(error).__name__})")

    @app.after_request
    def discord_follow_changes(response):
        """After a change by an admin: edit the messages that are in Discord."""
        try:
            if (
                request.method == "POST"
                and request.path.startswith("/admin")
                and request.endpoint not in (None, "admin_login", "admin_discord_post")
                and response.status_code < 400
                and discord_webhook()
                and is_admin()
            ):
                db = database.get_db()
                event = get_active_event(db)
                discord_sync(db, event, active_day_list(event)[0], create=False)
        except Exception as error:  # noqa: BLE001
            app.audit_logger.error(f"DISCORD: Updating after a change failed ({type(error).__name__})")
        return response

    def event_view(event):
        """The event as a plain dict for the templates."""
        stored = parse_closes_at(event["closes_at"]) if event["closes_at"] else None
        starts_on = parse_starts_on(event["starts_on"]) if event["starts_on"] else None
        days, config = active_day_list(event)
        per_day = closes_per_day(event)
        # With a closing time per day, "closes_at" is the next one to come and
        # "closes_day" the day it belongs to
        closes, closes_day, day_closing = stored, None, []
        if per_day:
            still_open = open_days(event)
            for day in days:
                day_closing.append(
                    {
                        "day": day,
                        "closes_at": day_closes_at(event, day, config).strftime("%Y-%m-%dT%H:%M"),
                        "open": day in still_open,
                    }
                )
            closes_day = still_open[0] if still_open else None
            closes = day_closes_at(event, closes_day, config) if closes_day else None
        return {
            "uid": event["uid"],
            "name": event["name"],
            "active_days": json.loads(event["active_days"]),
            "slot_count": event["slot_count"] or 49,
            "switched_on": event["is_open"] != 0,
            "is_open": registration_open(event),
            "closes_at": closes.strftime("%Y-%m-%dT%H:%M") if closes else None,
            "closes_day": closes_day,
            "closes_at_stored": stored.strftime("%Y-%m-%dT%H:%M") if stored else None,
            "close_mode": "day" if event["close_mode"] == "day" else "event",
            "close_hours": close_hours(event),
            "per_day": per_day,
            "day_closing": day_closing,
            "starts_on": starts_on.isoformat() if starts_on else None,
        }

    # ------------------------------------------------------------------
    # Admin login. The main account "admin" uses the ADMIN_PASSWORD variable;
    # it can add other admins (see app/admins.py). Who is logged in is kept
    # in a signed session cookie.
    # ------------------------------------------------------------------

    MAIN_ADMIN = admins.MAIN_ADMIN

    def client_ip():
        """The visitor's IP address, used for the brakes on logins and lookups."""
        if os.environ.get("RAILWAY_ENVIRONMENT"):
            # Railway's edge overwrites X-Real-IP with the address it sees. The
            # last X-Forwarded-For hop can be one of Railway's own proxies, which
            # would make every visitor look like the same address.
            real_ip = (request.headers.get("X-Real-IP") or "").strip()
            if real_ip:
                return real_ip[:64]
        return request.remote_addr or "unknown"

    def admin_fingerprint():
        # Changes when the password or SECRET_KEY changes, which logs the main
        # account out everywhere.
        raw = f"{app.config.get('SECRET_KEY')}|{Config.ADMIN_PASSWORD}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]

    def admin_stamp(username):
        """What a valid login of this account carries, or None when the account
        does not exist. It changes when the password changes, so a new password
        or a removed account logs that admin out on every device."""
        if username == MAIN_ADMIN:
            return admin_fingerprint()
        row = database.get_db().execute(
            "SELECT password_hash FROM admin_users WHERE username = ?", (username,)
        ).fetchone()
        if row is None:
            return None
        raw = f"{app.config.get('SECRET_KEY')}|{username}|{row[0]}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]

    def current_admin():
        """The username of the admin who is logged in on this device, or None."""
        token = session.get("admin")
        if isinstance(token, str):
            # Logged in before admin accounts existed: that was the main account
            token = {"u": MAIN_ADMIN, "v": token}
        if not isinstance(token, dict):
            return None
        username = str(token.get("u") or "")
        stamp = admin_stamp(username)
        if stamp and hmac.compare_digest(str(token.get("v") or ""), stamp):
            return username
        return None

    def is_admin():
        return current_admin() is not None

    def admin_required(view):
        """Require a logged-in admin and hand the active event's uid to the view."""

        @functools.wraps(view)
        def wrapped(**kwargs):
            if not is_admin():
                return redirect(url_for("admin_login"))
            event = get_active_event(database.get_db())
            return view(event_uid=event["uid"], **kwargs)

        return wrapped

    def main_admin_required(view):
        """Like admin_required, for what only the main account may do:
        managing the admin accounts and reading the audit log."""

        @functools.wraps(view)
        def wrapped(**kwargs):
            username = current_admin()
            if username is None:
                return redirect(url_for("admin_login"))
            if username != MAIN_ADMIN:
                flash('Only the main account "admin" can do that.', "error")
                return redirect(url_for("admin_dashboard"))
            event = get_active_event(database.get_db())
            return view(event_uid=event["uid"], **kwargs)

        return wrapped

    def mightpulse_budget(db, cost=1):
        """Reserve `cost` MightPulse requests; False when our own brake says no."""
        if not ratelimit.hit(db, "mp-min", Config.MIGHTPULSE_MAX_PER_MINUTE, 60, cost):
            return False
        return ratelimit.hit(db, "mp-day", Config.MIGHTPULSE_MAX_PER_DAY, 86400, cost)

    # Texts of the player pages: app/translations/<language>.json
    SUPPORTED_LANGUAGES = translations.AVAILABLE_LANGUAGES
    TRANSLATIONS = translations.TEXTS
    RTL_LANGUAGES = translations.RTL_LANGUAGES

    # Added to the links of the stylesheet and script: changes whenever one of
    # them changes, so phones never keep using an old copy.
    _asset_hash = hashlib.sha256()
    for _asset in ("app.css", "app.js", "admin.css", "admin.js", "lola.js"):
        try:
            with open(os.path.join(app.static_folder, _asset), "rb") as _handle:
                _asset_hash.update(_handle.read())
        except OSError:
            pass
    ASSET_VERSION = _asset_hash.hexdigest()[:10]

    def get_locale():
        """The language chosen in the menu; without a choice, the language of
        the visitor's phone when the app has it; otherwise English."""
        language = session.get("language")
        if language in SUPPORTED_LANGUAGES:
            return language
        if Config.AUTO_LANGUAGE:
            language = language_from_header(
                request.headers.get("Accept-Language"), SUPPORTED_LANGUAGES
            )
        return language if language in SUPPORTED_LANGUAGES else "en"

    def translate(key, **values):
        """The text for `key` in the visitor's language; {name} parts are filled in."""
        text = TRANSLATIONS.get(get_locale(), TRANSLATIONS["en"]).get(key, key)
        for name, value in values.items():
            text = text.replace("{" + name + "}", str(value))
        return text

    def translate_html(key, **values):
        """Like translate(), for texts that hold a player's name: the name is
        shown in bold and kept apart from the direction of the surrounding
        text (a Latin name inside an Arabic sentence, or the other way round)."""
        text = str(escape(TRANSLATIONS.get(get_locale(), TRANSLATIONS["en"]).get(key, key)))
        for name, value in values.items():
            text = text.replace(
                "{" + name + "}", f"<strong><bdi>{escape(str(value))}</bdi></strong>"
            )
        return Markup(text)

    def tz_note_html():
        """The note under the time zone switch. "+1" and "−1" keep their sign
        in front of the digit, also inside right-to-left text."""
        text = str(escape(translate("tz_note")))
        for mark in ("+1", "−1"):
            text = text.replace(mark, f'<span dir="ltr">{mark}</span>')
        return Markup(text)

    @app.route("/language/<language>")
    def set_language(language):
        if language in SUPPORTED_LANGUAGES:
            session["language"] = language

        # Only allow internal, relative paths to prevent open redirects
        target = request.args.get("next", "")
        if target.startswith("/") and not target.startswith("//"):
            return redirect(target)

        return redirect(url_for("index"))

    def share_description(event):
        """One or two sentences for the preview of a shared link."""
        text = translate("meta_description")
        if not isinstance(event, dict):
            return text
        if not event.get("is_open"):
            return f'{text} {translate("closed_title")}'
        if event.get("closes_at"):
            when = str(event["closes_at"]).replace("T", " ")
            if event.get("closes_day"):
                # A closing time per day: say which day closes next
                title = day_title(event["closes_day"], event.get("active_days"))
                return f'{text} {title} · {translate("reg_closes")}: {when} UTC'
            return f'{text} {translate("reg_closes")}: {when} UTC'
        return text

    @app.context_processor
    def inject_language_data():
        return {
            "supported_languages": SUPPORTED_LANGUAGES,
            "current_language": get_locale(),
            "text_direction": "rtl" if get_locale() in RTL_LANGUAGES else "ltr",
            "asset_version": ASSET_VERSION,
            "js_strings": {
                name: translate(key) for name, key in translations.JS_STRINGS.items()
            },
            "t": translate,
            "t_html": translate_html,
            "share_description": share_description,
            "tz_note_html": tz_note_html,
        }

    # Setup Audit Logging
    log_dir = os.path.join(app.root_path, "..", "logs")
    os.makedirs(log_dir, exist_ok=True)

    audit_handler = RotatingFileHandler(
        os.path.join(log_dir, "audit.log"), maxBytes=1000000, backupCount=5
    )
    audit_handler.setFormatter(
        logging.Formatter("%(asctime)s - %(levelname)s - %(message)s")
    )
    class AdminNameFilter(logging.Filter):
        """Add who did it to every admin action in the audit log:
        "ADMIN: ..." becomes "ADMIN (lola): ...". Also keeps every entry on
        one line: a line break inside a value sent by a visitor or an admin
        is written as the two characters \\n, so nobody can make up log lines."""

        def filter(self, record):
            try:
                message = record.getMessage()
            except Exception:  # noqa: BLE001
                message = str(record.msg)
            try:
                username = current_admin()
            except Exception:  # noqa: BLE001  (outside a request: no name)
                username = None
            if username and message.startswith("ADMIN:"):
                message = f"ADMIN ({username}):" + message[len("ADMIN:"):]
            record.msg = "".join(
                char if char.isprintable() else char.encode("unicode_escape").decode("ascii")
                for char in message
            )
            record.args = None
            return True

    audit_handler.addFilter(AdminNameFilter())
    audit_logger = logging.getLogger("audit")
    audit_logger.setLevel(logging.INFO)
    audit_logger.addHandler(audit_handler)
    app.audit_logger = audit_logger

    # Research day number (2 or 5) for templates
    app.jinja_env.globals["research_day_number"] = research_day_number
    app.jinja_env.globals["player_lookup_enabled"] = player_lookup.lookup_enabled

    # Make the label generator available to all templates
    @app.context_processor
    def inject_global_config():
        slot_count = 49
        try:
            slot_count = get_active_event(database.get_db())["slot_count"] or 49
        except (RuntimeError, Exception):  # noqa: BLE001, S110
            pass

        return {
            "slot_labels": generate_slot_labels(slot_count),
            "enable_screenshot_upload": Config.ENABLE_SCREENSHOT_UPLOAD,
            "ga_measurement_id": Config.GA_MEASUREMENT_ID,
        }

    @app.after_request
    def add_security_headers(response):
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["X-Content-Type-Options"] = "nosniff"
        # same-origin: the browser sends the Referer only to this site (needed for
        # Flask-WTF's CSRF check over HTTPS) and never to external sites.
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["Strict-Transport-Security"] = (
            "max-age=31536000; includeSubDomains"
        )
        csp = (
            "default-src 'self'; "
            "script-src 'self' 'unsafe-inline' https://www.googletagmanager.com; "
            "style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data: https:; "
            "connect-src 'self' https://www.google-analytics.com;"
        )
        response.headers["Content-Security-Policy"] = csp
        if request.path.startswith("/admin"):
            # Admin pages (a new admin's password is shown once) are never
            # kept by the browser or anything in between
            response.headers["Cache-Control"] = "no-store"
        return response

    # ------------------------------------------------------------------
    # Public pages. Fixed links: / (sign up), /my, /schedule, /admin
    # ------------------------------------------------------------------

    # What a player enters per day. kind "time" = speedups, entered as days /
    # hours / minutes in the inputs <name>_d, <name>_h, <name>_m and stored in
    # minutes; kind "count" = a plain number in the input <name>.
    # "key" is the name under which the amount is stored in raw_data.
    DAY_FIELDS = {
        "construction": [
            {"name": "construction", "key": "speedups", "kind": "time", "label": "pf_speedups"},
            {"name": "truegold", "key": "truegold", "kind": "count", "label": "pf_truegold"},
            {"name": "tempered_truegold", "key": "tempered_truegold", "kind": "count", "label": "pf_tempered_truegold"},
        ],
        "research": [
            {"name": "research", "key": "speedups", "kind": "time", "label": "pf_speedups"},
            {"name": "truegold_dust", "key": "truegold_dust", "kind": "count", "label": "pf_truegold_dust"},
        ],
        "training": [
            {"name": "training", "key": "speedups", "kind": "time", "label": "pf_speedups"},
        ],
        "combo": [
            {"name": "combo_c", "key": "speedups_construction", "kind": "time", "label": "pf_speedups_construction"},
            {"name": "combo_truegold", "key": "truegold", "kind": "count", "label": "pf_truegold"},
            {"name": "combo_tempered_truegold", "key": "tempered_truegold", "kind": "count", "label": "pf_tempered_truegold"},
            {"name": "combo_r", "key": "speedups_research", "kind": "time", "label": "pf_speedups_research"},
            {"name": "combo_truegold_dust", "key": "truegold_dust", "kind": "count", "label": "pf_truegold_dust"},
        ],
    }
    MAX_AMOUNT = 100_000_000
    # How many of their time slots a player can mark as a favorite, per day
    MAX_FAVORITES = 3
    MAX_NAME_LENGTH = 60
    MAX_ALLIANCE_LENGTH = 20

    PIN_MAX_FAILURES = Config.PIN_MAX_FAILURES
    PIN_IP_MAX_FAILURES = Config.PIN_MAX_FAILURES_PER_VISITOR
    PIN_WINDOW = 15 * 60
    # A second, slower brake per player: without it, trying 5 PINs every 15
    # minutes would get through all 4-digit PINs in about ten days.
    PIN_DAY_MAX_FAILURES = Config.PIN_MAX_FAILURES_PER_DAY
    PIN_DAY_WINDOW = 24 * 60 * 60

    def day_number(day, active_days_config):
        if day == "research":
            return research_day_number(day, active_days_config)
        return {"construction": 1, "training": 4, "combo": logic.COMBO_DAY}.get(day, 0)

    def day_title(day, active_days_config=None):
        """'Day 1: Construction' in the visitor's language."""
        names = {
            "construction": translate("pf_construction"),
            "research": translate("pf_research"),
            "training": translate("pf_training"),
            "combo": f'{translate("pf_construction")} + {translate("pf_research")}',
        }
        if day not in names:
            return str(day)
        return translate(
            "day_title", n=day_number(day, active_days_config or {}), name=names[day]
        )

    def duration_text(total_minutes):
        """Minutes as '2d 5h 30m', with the units of the visitor's language."""
        try:
            total = max(int(total_minutes or 0), 0)
        except (TypeError, ValueError):
            total = 0
        days, hours, minutes = total // 1440, (total % 1440) // 60, total % 60
        parts = []
        if days:
            parts.append(f'{days}{translate("unit_d")}')
        if hours:
            parts.append(f'{hours}{translate("unit_h")}')
        if minutes or not parts:
            parts.append(f'{minutes}{translate("unit_m")}')
        return " ".join(parts)

    def day_score(day, raw):
        if day == "construction":
            return raw["speedups"] * 30 + raw["truegold"] * 2000 + raw["tempered_truegold"] * 30000
        if day == "training":
            return raw["speedups"] * 90
        if day == "research":
            return raw["speedups"] * 30 + raw["truegold_dust"] * 1000
        return logic.combo_score(raw)

    def slot_start_minutes(slot_count):
        """Start of every slot in minutes after 00:00 UTC (49 slots start at 23:45)."""
        offset = 0 if slot_count == 48 else -15
        return [index * 30 + offset for index in range(slot_count)]

    def slot_ranges(indexes, slot_count):
        """Merge neighbouring slots: [2, 3, 4, 9] -> [(60, 150), (270, 300)] in minutes."""
        starts = slot_start_minutes(slot_count)
        ranges = []
        for index in sorted(set(indexes)):
            if not 0 <= index < slot_count:
                continue
            start = starts[index]
            if ranges and ranges[-1][1] == start:
                ranges[-1] = (ranges[-1][0], start + 30)
            else:
                ranges.append((start, start + 30))
        return ranges

    def hhmm(minutes):
        minutes = int(minutes)
        return f"{(minutes // 60) % 24:02d}:{minutes % 60:02d}"

    app.jinja_env.filters["hhmm"] = hhmm
    app.jinja_env.filters["duration"] = duration_text
    app.jinja_env.globals["day_title"] = day_title

    def parse_amount(text):
        """'' -> 0, a whole number -> int, anything else -> None."""
        text = "".join(western_digits(text).split())
        if not text:
            return 0
        if not (text.isascii() and text.isdigit()) or len(text) > 12:
            return None
        return int(text)

    def parse_slots(values, slot_count):
        """Slot numbers from the form (or from stored JSON) as a sorted list."""
        if isinstance(values, str):
            try:
                values = json.loads(values)
            except (json.JSONDecodeError, TypeError):
                values = []
        if not isinstance(values, list):
            values = []
        slots = set()
        for value in values:
            try:
                index = int(value)
            except (ValueError, TypeError):
                continue
            if 0 <= index < slot_count:
                slots.add(index)
        return sorted(slots)

    def parse_favorites(values, slots, slot_count):
        """The favorite slots: only slots the player is available for, at most
        MAX_FAVORITES, in the order of the day."""
        return [s for s in parse_slots(values, slot_count) if s in slots][:MAX_FAVORITES]

    def blank_form():
        return {"fields": {}, "days": [], "slots": {}, "favorites": {}}

    ADMIN_DAY_NAMES = {
        "construction": "Construction",
        "research": "Research",
        "training": "Troop Training",
        "combo": "Construction + Research",
    }

    def admin_day_title(day, active_days_config):
        """'Day 1: Construction', in English, for the admin pages."""
        return f"Day {day_number(day, active_days_config)}: {ADMIN_DAY_NAMES.get(day, day)}"

    def vip_player_ids(db):
        return {str(row[0]) for row in db.execute("SELECT player_id FROM vip_players").fetchall()}

    # ---- PIN and "this device is remembered" --------------------------

    def get_pin_row(db, event_uid, player_id):
        db.row_factory = sqlite3.Row
        return db.execute(
            "SELECT salt, pin_hash FROM player_pins WHERE event_uid = ? AND player_id = ?",
            (event_uid, str(player_id)),
        ).fetchone()

    def pin_stamp(pin_row):
        # Changes when the PIN is replaced or reset, which signs out all devices
        return str(pin_row["pin_hash"])[:12]

    def remember_player(event_uid, player_id, pin_row):
        session["my"] = {"e": event_uid, "fid": str(player_id), "v": pin_stamp(pin_row)}
        session.permanent = True

    def remembered_player(db, event_uid):
        """The Player ID this device has unlocked for the active event, or None."""
        my = session.get("my")
        if not isinstance(my, dict) or my.get("e") != event_uid:
            return None
        player_id = str(my.get("fid") or "")
        pin_row = get_pin_row(db, event_uid, player_id)
        if pin_row is None or not hmac.compare_digest(
            str(my.get("v") or ""), pin_stamp(pin_row)
        ):
            return None
        return player_id

    def check_pin(db, event_uid, player_id, pin, pin_row):
        """'ok', 'wrong', 'locked' (too many wrong attempts in the last 15
        minutes) or 'locked_day' (too many wrong attempts today)."""
        ip = client_ip()
        brakes = (
            (f"pin:{event_uid}:{player_id}", PIN_MAX_FAILURES, PIN_WINDOW, "locked"),
            (f"pin-ip:{ip}", PIN_IP_MAX_FAILURES, PIN_WINDOW, "locked"),
            (f"pinday:{event_uid}:{player_id}", PIN_DAY_MAX_FAILURES, PIN_DAY_WINDOW, "locked_day"),
        )
        for key, limit, window, result in brakes:
            if ratelimit.remaining(db, key, limit, window) <= 0:
                return result
        if pins.verify_pin(pin, pin_row["salt"], pin_row["pin_hash"], app.config["SECRET_KEY"]):
            return "ok"
        for key, limit, window, _result in brakes:
            ratelimit.hit(db, key, limit, window)
        app.audit_logger.warning(f"PIN: wrong PIN for player {player_id} from {ip}")
        return "wrong"

    def pin_error_message(reason):
        return translate(f"pin_err_{reason}")

    def player_submissions(db, event_uid, player_id):
        db.row_factory = sqlite3.Row
        return db.execute(
            "SELECT * FROM submissions WHERE event_uid = ? AND player_id = ?",
            (event_uid, str(player_id)),
        ).fetchall()

    def registration_view(db, event, player_id):
        """A player's registration for the active days, ready for the templates."""
        event_uid = event["uid"]
        config = json.loads(event["active_days"])
        slot_count = event["slot_count"] or 49
        starts = slot_start_minutes(slot_count)
        starts_on = parse_starts_on(event["starts_on"]) if event["starts_on"] else None
        rows = {row["day_type"]: row for row in player_submissions(db, event_uid, player_id)}
        assigned = {
            row["day_type"]: row
            for row in db.execute(
                "SELECT day_type, slot_index, is_locked FROM assignments WHERE event_uid = ? AND player_id = ?",
                (event_uid, str(player_id)),
            ).fetchall()
        }
        days = []
        first = None
        per_day = closes_per_day(event)
        still_open = open_days(event) if per_day else []
        for day in get_ordered_active_days(config):
            row = rows.get(day)
            if row is None:
                continue
            first = first or row
            try:
                raw = json.loads(row["raw_data"])
            except (json.JSONDecodeError, TypeError):
                raw = {}
            if not isinstance(raw, dict):
                raw = {}
            amounts = []
            for field in DAY_FIELDS[day]:
                try:
                    value = max(int(raw.get(field["key"]) or 0), 0)
                except (ValueError, TypeError):
                    value = 0
                if value:
                    amounts.append({"label": field["label"], "kind": field["kind"], "value": value})
            slots = parse_slots(row["feasible_slots"], slot_count)
            favorites = parse_favorites(row["favorite_slots"], slots, slot_count)
            assignment = None
            a = assigned.get(day)
            if a is not None and 0 <= a["slot_index"] < slot_count:
                assignment = {
                    "start": starts[a["slot_index"]],
                    "end": starts[a["slot_index"]] + 30,
                    "confirmed": bool(a["is_locked"]),
                    # Only a confirmed slot goes into a calendar: a tentative
                    # one can still move, and the calendar would not follow
                    "calendar": bool(a["is_locked"]) and starts_on is not None,
                }
            days.append(
                {
                    "day": day,
                    "amounts": amounts,
                    "slot_total": len(slots),
                    "ranges": slot_ranges(slots, slot_count),
                    "favorites": [(starts[index], starts[index] + 30) for index in favorites],
                    "assignment": assignment,
                    # A closing time per day: until when this day can be changed,
                    # or that it has closed while other days are still open
                    "closes_at": day_closes_at(event, day, config).strftime("%Y-%m-%dT%H:%M")
                    if day in still_open
                    else None,
                    "closed": per_day and bool(still_open) and day not in still_open,
                }
            )
        if first is None:
            # Signed up, but only for days that are switched off right now
            first = next(iter(rows.values()), None)
        if first is None:
            return None
        return {
            "player_id": str(player_id),
            "player_name": first["player_name"],
            "alliance_name": first["alliance_name"],
            "avatar_url": validate_safe_url(first["avatar_url"]),
            "days": days,
        }

    def form_from_registration(db, event, player_id):
        """Fill the sign-up form with what the player registered before."""
        config = json.loads(event["active_days"])
        slot_count = event["slot_count"] or 49
        rows = {row["day_type"]: row for row in player_submissions(db, event["uid"], player_id)}
        form = blank_form()
        first = None
        for day in signup_days(event):
            row = rows.get(day)
            if row is None:
                continue
            first = first or row
            form["days"].append(day)
            form["slots"][day] = parse_slots(row["feasible_slots"], slot_count)
            form["favorites"][day] = parse_favorites(
                row["favorite_slots"], form["slots"][day], slot_count
            )
            try:
                raw = json.loads(row["raw_data"])
            except (json.JSONDecodeError, TypeError):
                raw = {}
            if not isinstance(raw, dict):
                raw = {}
            for field in DAY_FIELDS[day]:
                try:
                    value = max(int(raw.get(field["key"]) or 0), 0)
                except (ValueError, TypeError):
                    value = 0
                if not value:
                    continue
                if field["kind"] == "time":
                    form["fields"][field["name"] + "_d"] = str(value // 1440) if value >= 1440 else ""
                    form["fields"][field["name"] + "_h"] = str((value % 1440) // 60) if (value % 1440) >= 60 else ""
                    form["fields"][field["name"] + "_m"] = str(value % 60) if value % 60 else ""
                else:
                    form["fields"][field["name"]] = str(value)
        if first is None:
            # Only days that are switched off or closed: start from the player's details
            first = next(iter(rows.values()), None)
        if first is None:
            return None
        form["fields"].update(
            {
                "player_id": str(player_id),
                "player_name": first["player_name"] or "",
                "alliance_name": first["alliance_name"] or "",
                "avatar_url": validate_safe_url(first["avatar_url"]) or "",
            }
        )
        return form

    def render_signup(event, form, errors=None, edit=False, status=200, remembered=None):
        config = json.loads(event["active_days"])
        slot_count = event["slot_count"] or 49
        per_day = closes_per_day(event)
        on_form = signup_days(event)
        days = [
            {
                "key": day,
                "title": day_title(day, config),
                "fields": DAY_FIELDS[day],
                "closes_at": day_closes_at(event, day, config).strftime("%Y-%m-%dT%H:%M")
                if per_day
                else None,
            }
            for day in on_form
        ]
        # A closing time per day: the days that have closed are named, so a
        # player sees why they are not on the form
        closed_days = [
            day_title(day, config)
            for day in get_ordered_active_days(config)
            if per_day and day not in on_form
        ]
        errors = errors or []
        return (
            render_template(
                "player_form.html",
                event=event_view(event),
                days=days,
                closed_days=closed_days,
                slot_starts=slot_start_minutes(slot_count),
                form=form,
                errors=errors,
                error_step=errors[0]["step"] if errors else "",
                edit=edit,
                remembered=remembered,
                max_favorites=MAX_FAVORITES,
                server_now_ms=int(time.time() * 1000),
            ),
            status,
        )

    @app.route("/")
    def index():
        db = database.get_db()
        event = get_active_event(db)
        remembered = None
        player_id = remembered_player(db, event["uid"])
        if player_id:
            remembered = registration_view(db, event, player_id)
        if not registration_open(event):
            return render_template(
                "closed.html", event=event_view(event), remembered=remembered
            )
        return render_signup(event, blank_form(), remembered=remembered)

    # Lola's game. The leaderboard keeps the best score per name
    # (see app/lola_scores.py).
    LOLA_SAVES_PER_VISITOR = 30  # per 10 minutes; a round takes 45 seconds
    LOLA_SAVES_WINDOW = 10 * 60

    @app.route("/lola")
    def lola():
        return render_template(
            "lola.html",
            scores=lola_scores.top(database.get_db()),
            name_max=lola_scores.NAME_MAX,
            shown=lola_scores.SHOWN,
        )

    @app.route("/lola/score", methods=["POST"])
    def lola_score():
        """Put the score of a round on the leaderboard, under the name given."""
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify({"error": "That score cannot be saved."}), 400
        name = lola_scores.clean_name(data.get("name"))
        if not name:
            return jsonify({"error": "Fill in a name first."}), 400
        score, popped = data.get("score"), data.get("popped")
        if not lola_scores.valid_result(score, popped):
            return jsonify({"error": "That score cannot be saved."}), 400

        db = database.get_db()
        if not ratelimit.hit(
            db, f"lola-score:{client_ip()}", LOLA_SAVES_PER_VISITOR, LOLA_SAVES_WINDOW
        ):
            return (
                jsonify({"error": "Too many scores from this connection. Try again in a few minutes."}),
                429,
            )
        result = lola_scores.save(db, name, score, popped)
        return jsonify(dict(result, ok=True, name=name, top=lola_scores.top(db)))

    @app.route("/favicon.ico")
    def favicon():
        return send_from_directory(
            os.path.join(app.root_path, "static"),
            "favicon.svg",
            mimetype="image/svg+xml",
        )

    @app.route("/schedule")
    def schedule():
        db = database.get_db()
        event = get_active_event(db)
        event_uid = event["uid"]
        event_dict = event_view(event)
        active_days = get_ordered_active_days(event_dict["active_days"])
        slot_count = event["slot_count"] or 49

        assignments_raw = db.execute(
            "SELECT * FROM assignments WHERE event_uid = ?",
            (event_uid,),
        ).fetchall()
        submissions_raw = db.execute(
            "SELECT * FROM submissions WHERE event_uid = ?", (event_uid,)
        ).fetchall()
        submissions_map = {
            (sub["day_type"], sub["player_id"]): sub for sub in submissions_raw
        }

        all_assignments = {day: {} for day in active_days}
        for a in assignments_raw:
            day_type = a["day_type"]
            player_id = a["player_id"]
            if day_type in all_assignments:
                submission = submissions_map.get((day_type, player_id))
                if submission:
                    all_assignments[day_type][a["slot_index"]] = {
                        "player_id": player_id,
                        "player_name": submission["player_name"],
                        "alliance_name": submission["alliance_name"],
                        "avatar_url": validate_safe_url(submission["avatar_url"]),
                        "is_locked": bool(a["is_locked"]),
                    }

        return render_template(
            "schedule.html",
            event=event_dict,
            days=[
                {"key": day, "title": day_title(day, event_dict["active_days"])}
                for day in active_days
            ],
            slot_starts=slot_start_minutes(slot_count),
            assignments=all_assignments,
            my_player_id=remembered_player(db, event_uid),
        )

    @app.route("/submit", methods=["POST"])
    def submit():
        db = database.get_db()
        event = get_active_event(db)
        event_uid = event["uid"]
        if not registration_open(event):
            return render_template("closed.html", event=event_view(event), remembered=None), 403

        config = json.loads(event["active_days"])
        # With a closing time per day: only the days that are still open. A day
        # that has closed is not touched below, so its sign-up stays as it is.
        active_days = signup_days(event)
        slot_count = event["slot_count"] or 49
        errors = []

        def problem(step, message):
            errors.append({"step": step, "message": message})

        # ---- Read the form (kept as typed, so it can be shown again) ----
        form = blank_form()
        fields = form["fields"]
        for name in ("player_id", "player_name", "alliance_name"):
            fields[name] = " ".join(request.form.get(name, "").split())
        fields["player_id"] = western_digits(fields["player_id"].replace(" ", ""))
        fields["avatar_url"] = validate_safe_url(request.form.get("avatar_url")) or ""
        player_id = fields["player_id"]
        player_name = fields["player_name"][:MAX_NAME_LENGTH]
        alliance_name = fields["alliance_name"][:MAX_ALLIANCE_LENGTH]
        pin = western_digits(request.form.get("pin", "").strip())

        chosen = [day for day in active_days if day in request.form.getlist("days")]
        form["days"] = chosen
        entries = {}
        for day in active_days:
            slots = parse_slots(request.form.getlist(f"slots_{day}"), slot_count)
            form["slots"][day] = slots
            favorites = parse_favorites(
                request.form.getlist(f"favorites_{day}"), slots, slot_count
            )
            form["favorites"][day] = favorites
            raw = {}
            valid = True
            for field in DAY_FIELDS[day]:
                if field["kind"] == "time":
                    parts = []
                    for suffix in ("_d", "_h", "_m"):
                        text = western_digits(request.form.get(field["name"] + suffix, "").strip())
                        fields[field["name"] + suffix] = text
                        parts.append(parse_amount(text))
                    if None in parts:
                        valid = False
                        continue
                    amount = parts[0] * 1440 + parts[1] * 60 + parts[2]
                else:
                    text = western_digits(request.form.get(field["name"], "").strip())
                    fields[field["name"]] = text
                    amount = parse_amount(text)
                    if amount is None:
                        valid = False
                        continue
                if amount > MAX_AMOUNT:
                    valid = False
                    continue
                raw[field["key"]] = amount
            entries[day] = {"raw": raw, "valid": valid, "slots": slots, "favorites": favorites}

        # ---- Check it ----
        id_ok = player_id.isascii() and player_id.isdigit() and len(player_id) <= 20
        if not id_ok:
            problem("who", translate("pf_err_player_id"))
        if not player_name:
            problem("who", translate("pf_err_player_name"))

        remembered = remembered_player(db, event_uid)
        edit = bool(id_ok and remembered == player_id)
        pin_row = get_pin_row(db, event_uid, player_id) if id_ok else None
        new_pin = None
        if id_ok and not edit:
            if pin_row is not None:
                result = check_pin(db, event_uid, player_id, pin, pin_row)
                if result in ("locked", "locked_day"):
                    problem("who", translate(f"pin_err_{result}"))
                elif result != "ok":
                    problem("who", translate("pin_err_wrong"))
            else:
                reason = pins.weak_pin_reason(pin, player_id)
                if reason:
                    problem("who", pin_error_message(reason))
                else:
                    new_pin = pin

        # A day that closed while the form was open: say so instead of
        # dropping it without a word
        too_late = [
            day
            for day in get_ordered_active_days(config)
            if day not in active_days and day in request.form.getlist("days")
        ]
        for day in too_late:
            problem("days", f'{day_title(day, config)}: {translate("closed_title")}')
        if not chosen and not too_late:
            problem("days", translate("pf_err_choose_day"))
        for day in chosen:
            entry = entries[day]
            title = day_title(day, config)
            if not entry["valid"]:
                problem(day, f'{title}: {translate("pf_err_number")}')
            elif day_score(day, entry["raw"]) <= 0:
                problem(day, f'{title}: {translate("pf_err_no_resources")}')
            if not entry["slots"]:
                problem(day, f'{title}: {translate("pf_err_pick_slot")}')

        # Optional backpack screenshot
        upload = None
        if Config.ENABLE_SCREENSHOT_UPLOAD and "backpack_screenshot" in request.files:
            file = request.files["backpack_screenshot"]
            if file and file.filename:
                extension = file.filename.rsplit(".", 1)[-1].lower()
                header = file.read(16)
                file.seek(0)
                is_image = header.startswith(
                    (b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff", b"GIF87a", b"GIF89a")
                )
                if extension not in {"png", "jpg", "jpeg", "gif"} or not is_image:
                    problem("who", translate("pf_err_screenshot"))
                else:
                    upload = file

        if errors:
            return render_signup(event, form, errors=errors, edit=edit, status=400)

        # ---- Save it ----
        existing = {row["day_type"]: row for row in player_submissions(db, event_uid, player_id)}
        backpack_url = next(
            (row["backpack_url"] for row in existing.values() if row["backpack_url"]), None
        )
        if upload is not None:
            upload_dir = os.path.join(app.static_folder, "uploads")
            os.makedirs(upload_dir, exist_ok=True)
            filename = secure_filename(
                f"{event_uid}_{player_id}_{int(time.time())}_{upload.filename}"
            )
            upload.save(os.path.join(upload_dir, filename))
            backpack_url = validate_safe_url(
                url_for("static", filename=f"uploads/{filename}")
            )
        avatar_url = fields["avatar_url"] or None

        assigned = {
            row["day_type"]: row["slot_index"]
            for row in db.execute(
                "SELECT day_type, slot_index FROM assignments WHERE event_uid = ? AND player_id = ?",
                (event_uid, player_id),
            ).fetchall()
        }
        for day in active_days:
            entry = entries[day]
            # A slot the player was already given stays theirs while they can still make it
            keep_slot = day in chosen and assigned.get(day) in entry["slots"]
            if day in assigned and not keep_slot:
                db.execute(
                    "DELETE FROM assignments WHERE event_uid = ? AND player_id = ? AND day_type = ?",
                    (event_uid, player_id, day),
                )
            if day not in chosen:
                db.execute(
                    "DELETE FROM submissions WHERE event_uid = ? AND player_id = ? AND day_type = ?",
                    (event_uid, player_id, day),
                )
                continue
            values = (
                player_name,
                avatar_url,
                backpack_url,
                alliance_name,
                day_score(day, entry["raw"]),
                json.dumps(entry["raw"]),
                json.dumps(entry["slots"]),
                json.dumps(entry["favorites"]),
            )
            if day in existing:
                db.execute(
                    "UPDATE submissions SET player_name = ?, avatar_url = ?, backpack_url = ?, "
                    "alliance_name = ?, resources = ?, raw_data = ?, feasible_slots = ?, "
                    "favorite_slots = ?, status = ?, added_by = NULL "
                    "WHERE id = ?",
                    values
                    + (existing[day]["status"] if keep_slot else "Pending", existing[day]["id"]),
                )
            else:
                db.execute(
                    "INSERT INTO submissions (id, event_uid, day_type, player_name, player_id, "
                    "avatar_url, backpack_url, alliance_name, resources, raw_data, feasible_slots, "
                    "favorite_slots) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                    (f"{event_uid}_{player_id}_{day}", event_uid, day, player_name, player_id)
                    + values[1:],
                )
        # Name and alliance are the same on every day, also on days that are switched off
        db.execute(
            "UPDATE submissions SET player_name = ?, alliance_name = ? WHERE event_uid = ? AND player_id = ?",
            (player_name, alliance_name, event_uid, player_id),
        )
        if new_pin is not None:
            salt, pin_hash = pins.hash_pin(new_pin, app.config["SECRET_KEY"])
            db.execute(
                "INSERT INTO player_pins (event_uid, player_id, salt, pin_hash) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(event_uid, player_id) DO UPDATE SET salt = excluded.salt, "
                "pin_hash = excluded.pin_hash, updated_at = CURRENT_TIMESTAMP",
                (event_uid, player_id, salt, pin_hash),
            )
        db.commit()

        app.audit_logger.info(
            f"SUBMISSION: Player {player_name} ({player_id}) "
            f"{'changed' if existing else 'registered'} {', '.join(chosen)} in event {event_uid}"
        )
        auto_assign(
            db,
            event_uid,
            f"player {player_id} {'changed' if existing else 'registered'}",
            days=assign_days(event),
        )
        remember_player(event_uid, player_id, get_pin_row(db, event_uid, player_id))
        session["saved"] = "changed" if existing else "new"
        session.pop("last_submission", None)
        return redirect(url_for("my_registration"))

    # ------------------------------------------------------------------
    # "My registration": view and change it, protected by the player's PIN
    # ------------------------------------------------------------------

    @app.route("/my")
    def my_registration():
        db = database.get_db()
        event = get_active_event(db)
        saved = session.pop("saved", None)
        registration = None
        player_id = remembered_player(db, event["uid"])
        if player_id:
            registration = registration_view(db, event, player_id)
        return render_template(
            "my.html",
            event=event_view(event),
            registration=registration,
            saved=saved if registration else None,
            error=None,
            login_player_id="",
        )

    @app.route("/my/calendar/<day>.ics")
    def my_calendar(day):
        """The player's confirmed time slot of one day as a calendar file."""
        db = database.get_db()
        event = get_active_event(db)
        player_id = remembered_player(db, event["uid"])
        if not player_id:
            return redirect(url_for("my_registration"))
        registration = registration_view(db, event, player_id)
        item = next(
            (d for d in (registration or {}).get("days", []) if d["day"] == day), None
        )
        starts_on = parse_starts_on(event["starts_on"]) if event["starts_on"] else None
        if item is None or not item["assignment"] or not item["assignment"]["calendar"] or starts_on is None:
            abort(404)
        config = json.loads(event["active_days"])
        start, end = calendar_file.slot_times(
            starts_on, day_number(day, config), item["assignment"]["start"]
        )
        my_url = url_for("my_registration", _external=True)
        summary = f'{event["name"]}: {day_title(day, config)}'
        # No Player ID in the text: a phone takes the digits for a phone number
        description = (
            f'{translate("my_your_slot")}: {start:%H:%M}–{end:%H:%M} UTC\n'
            f'{registration["player_name"]}\n{my_url}'
        )
        host = re.sub(r"[^A-Za-z0-9.-]", "", request.host.split(":")[0]) or "kvkprep"
        content = calendar_file.build(
            uid=f'{event["uid"]}-{day}-{player_id}@{host}',
            start=start,
            end=end,
            summary=summary,
            description=description,
            url=my_url,
            now=utcnow(),
        )
        response = Response(content, mimetype="text/calendar")
        # "inline": an iPhone then offers "Add to Calendar" right away
        response.headers["Content-Disposition"] = f'inline; filename="kvk-day-{day_number(day, config)}.ics"'
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.route("/my/login", methods=["POST"])
    def my_login():
        db = database.get_db()
        event = get_active_event(db)
        event_uid = event["uid"]
        player_id = western_digits("".join(request.form.get("player_id", "").split()))
        pin = western_digits(request.form.get("pin", "").strip())

        error = None
        status = 400
        pin_row = None
        if not (player_id.isascii() and player_id.isdigit() and len(player_id) <= 20):
            error = translate("pf_err_player_id")
        else:
            pin_row = get_pin_row(db, event_uid, player_id)
            if pin_row is not None:
                result = check_pin(db, event_uid, player_id, pin, pin_row)
                if result in ("locked", "locked_day"):
                    error, status = translate(f"pin_err_{result}"), 429
                elif result != "ok":
                    error, status = translate("my_err_wrong_pin"), 401
            elif not player_submissions(db, event_uid, player_id):
                error, status = translate("my_err_not_found"), 404
            else:
                # Signed up before PINs existed, or the PIN was reset by an
                # admin: the PIN entered now becomes this player's PIN.
                reason = pins.weak_pin_reason(pin, player_id)
                if reason:
                    error = pin_error_message(reason)
                else:
                    salt, pin_hash = pins.hash_pin(pin, app.config["SECRET_KEY"])
                    db.execute(
                        "INSERT OR IGNORE INTO player_pins (event_uid, player_id, salt, pin_hash) VALUES (?, ?, ?, ?)",
                        (event_uid, player_id, salt, pin_hash),
                    )
                    db.commit()
                    pin_row = get_pin_row(db, event_uid, player_id)
                    if not pins.verify_pin(
                        pin, pin_row["salt"], pin_row["pin_hash"], app.config["SECRET_KEY"]
                    ):
                        # Someone else set a PIN at the very same moment
                        error, status = translate("my_err_wrong_pin"), 401
                    else:
                        app.audit_logger.info(
                            f"PIN: player {player_id} set a PIN for event {event_uid}"
                        )
                        session["saved"] = "pin"
        if error:
            return (
                render_template(
                    "my.html",
                    event=event_view(event),
                    registration=None,
                    saved=None,
                    error=error,
                    login_player_id=player_id[:20],
                ),
                status,
            )
        remember_player(event_uid, player_id, pin_row)
        return redirect(url_for("my_registration"))

    @app.route("/my/logout", methods=["POST"])
    def my_logout():
        session.pop("my", None)
        session.pop("saved", None)
        return redirect(url_for("my_registration"))

    @app.route("/my/edit")
    def my_edit():
        db = database.get_db()
        event = get_active_event(db)
        player_id = remembered_player(db, event["uid"])
        if not player_id or not registration_open(event):
            return redirect(url_for("my_registration"))
        form = form_from_registration(db, event, player_id)
        if form is None:
            return redirect(url_for("index"))
        return render_signup(event, form, edit=True)

    @app.route("/submitted")
    def submitted():
        return redirect(url_for("my_registration"))

    # Old links (from before the single-kingdom rebuild) keep working.
    @app.route("/event/<legacy_uid>")
    @app.route("/event/<legacy_uid>/submit", methods=["GET", "POST"])
    @app.route("/success/<legacy_uid>")
    @app.route("/submission-success")
    @app.route("/submission-success/<legacy_uid>")
    @app.route("/create-event")
    @app.route("/guide")
    def legacy_home(legacy_uid=None):
        return redirect(url_for("index"))

    @app.route("/schedule/")
    @app.route("/event/<legacy_uid>/schedule")
    @app.route("/event/<legacy_uid>/finalized")
    def legacy_schedule(legacy_uid=None):
        return redirect(url_for("schedule"))

    @app.route("/admin/")
    @app.route("/superadmin")
    @app.route("/admin/<legacy_uid>")
    def legacy_admin(legacy_uid=None):
        return redirect(url_for("admin_dashboard"))

    # ------------------------------------------------------------------
    # Admin: login, event settings, starting a new event
    # ------------------------------------------------------------------

    LOGIN_MAX_FAILURES = 5
    LOGIN_WINDOW = 15 * 60

    @app.route("/admin/login", methods=["GET", "POST"])
    def admin_login():
        if is_admin():
            return redirect(url_for("admin_dashboard"))
        error = None
        status = 200
        if request.method == "POST":
            db = database.get_db()
            ip = client_ip()
            key = f"login:{ip}"
            if ratelimit.remaining(db, key, LOGIN_MAX_FAILURES, LOGIN_WINDOW) <= 0:
                error = "Too many failed attempts. Try again in 15 minutes."
                status = 429
            else:
                # An empty username means the main account
                username = admins.normalize_username(request.form.get("username")) or MAIN_ADMIN
                password = request.form.get("password", "")
                if username == MAIN_ADMIN:
                    correct = hmac.compare_digest(
                        password.encode("utf-8"), Config.ADMIN_PASSWORD.encode("utf-8")
                    )
                else:
                    row = db.execute(
                        "SELECT salt, password_hash FROM admin_users WHERE username = ?",
                        (username,),
                    ).fetchone()
                    if row is None:
                        admins.burn_time(password)
                        correct = False
                    else:
                        correct = admins.verify_password(password, row[0], row[1])
                if correct:
                    session["admin"] = {"u": username, "v": admin_stamp(username)}
                    session.permanent = True
                    if username != MAIN_ADMIN:
                        db.execute(
                            "UPDATE admin_users SET last_login = CURRENT_TIMESTAMP WHERE username = ?",
                            (username,),
                        )
                        db.commit()
                    app.audit_logger.info(f"ADMIN: Login from {ip}")
                    return redirect(url_for("admin_dashboard"))
                ratelimit.hit(db, key, LOGIN_MAX_FAILURES, LOGIN_WINDOW)
                shown = re.sub(r"[^a-z0-9._-]", "?", username)[:30]
                app.audit_logger.warning(f"ADMIN: Failed login as '{shown}' from {ip}")
                error = "Wrong username or password."
                status = 401
        return (
            render_template(
                "admin_login.html",
                error=error,
                username=admins.normalize_username(request.form.get("username"))[:30],
            ),
            status,
        )

    # ---- Admin accounts (main account only) ---------------------------

    def admin_username_from_form():
        return admins.normalize_username(request.form.get("username"))

    @app.route("/admin/users/add", methods=["POST"])
    @main_admin_required
    def admin_user_add(event_uid):
        db = database.get_db()
        username = admin_username_from_form()
        if not admins.valid_username(username):
            flash(
                "Choose a username of 2 to 30 characters: letters a-z, digits, dot, dash "
                'or underscore. "admin" is the main account and cannot be used.',
                "error",
            )
            return redirect(url_for("admin_dashboard"))
        if db.execute("SELECT 1 FROM admin_users WHERE username = ?", (username,)).fetchone():
            flash(f'There already is an admin called "{username}".', "error")
            return redirect(url_for("admin_dashboard"))
        password = admins.generate_password()
        salt, password_hash = admins.hash_password(password)
        db.execute(
            "INSERT INTO admin_users (username, salt, password_hash, created_by) VALUES (?, ?, ?, ?)",
            (username, salt, password_hash, current_admin()),
        )
        db.commit()
        app.audit_logger.info(f"ADMIN: Added admin account '{username}'")
        flash(
            f'Admin "{username}" was added. Password: {password} '
            "This is the only time it is shown: pass it on, and ask them to choose "
            "their own password after logging in.",
            "success",
        )
        return redirect(url_for("admin_dashboard"))

    @app.route("/admin/users/reset", methods=["POST"])
    @main_admin_required
    def admin_user_reset(event_uid):
        db = database.get_db()
        username = admin_username_from_form()
        password = admins.generate_password()
        salt, password_hash = admins.hash_password(password)
        cursor = db.execute(
            "UPDATE admin_users SET salt = ?, password_hash = ? WHERE username = ?",
            (salt, password_hash, username),
        )
        db.commit()
        if not cursor.rowcount:
            flash("That admin account does not exist.", "error")
            return redirect(url_for("admin_dashboard"))
        app.audit_logger.info(f"ADMIN: New password for admin account '{username}'")
        flash(
            f'New password for "{username}": {password} '
            "This is the only time it is shown. The old password no longer works "
            "and this admin is logged out everywhere.",
            "success",
        )
        return redirect(url_for("admin_dashboard"))

    @app.route("/admin/users/delete", methods=["POST"])
    @main_admin_required
    def admin_user_delete(event_uid):
        db = database.get_db()
        username = admin_username_from_form()
        cursor = db.execute("DELETE FROM admin_users WHERE username = ?", (username,))
        db.commit()
        if not cursor.rowcount:
            flash("That admin account does not exist.", "error")
            return redirect(url_for("admin_dashboard"))
        app.audit_logger.info(f"ADMIN: Removed admin account '{username}'")
        flash(f'Admin "{username}" was removed and is logged out everywhere.', "success")
        return redirect(url_for("admin_dashboard"))

    @app.route("/admin/password", methods=["POST"])
    @admin_required
    def admin_change_password(event_uid):
        """An admin chooses a new password for their own account."""
        db = database.get_db()
        username = current_admin()
        if username == MAIN_ADMIN:
            flash(
                "The password of the main account is the ADMIN_PASSWORD variable "
                "on the hosting platform. Change it there.",
                "error",
            )
            return redirect(url_for("admin_dashboard"))
        key = f"admin-pw:{username}"
        if ratelimit.remaining(db, key, LOGIN_MAX_FAILURES, LOGIN_WINDOW) <= 0:
            flash("Too many wrong attempts. Try again in 15 minutes.", "error")
            return redirect(url_for("admin_dashboard"))
        current = request.form.get("current_password", "")
        new = request.form.get("new_password", "")
        row = db.execute(
            "SELECT salt, password_hash FROM admin_users WHERE username = ?", (username,)
        ).fetchone()
        if row is None or not admins.verify_password(current, row[0], row[1]):
            ratelimit.hit(db, key, LOGIN_MAX_FAILURES, LOGIN_WINDOW)
            flash("Your current password is not correct. Nothing was changed.", "error")
        elif not admins.PASSWORD_MIN_LENGTH <= len(new) <= admins.PASSWORD_MAX_LENGTH:
            flash(
                f"Choose a new password of at least {admins.PASSWORD_MIN_LENGTH} characters.",
                "error",
            )
        elif new != request.form.get("repeat_password", ""):
            flash("The two new passwords are not the same. Nothing was changed.", "error")
        else:
            salt, password_hash = admins.hash_password(new)
            db.execute(
                "UPDATE admin_users SET salt = ?, password_hash = ? WHERE username = ?",
                (salt, password_hash, username),
            )
            db.commit()
            # Stay logged in on this device; other devices are logged out
            session["admin"] = {"u": username, "v": admin_stamp(username)}
            app.audit_logger.info("ADMIN: Changed own password")
            flash("Your password was changed.", "success")
        return redirect(url_for("admin_dashboard"))

    @app.route("/admin/logout", methods=["POST"])
    def admin_logout():
        session.pop("admin", None)
        return redirect(url_for("index"))

    @app.route("/admin/settings", methods=["POST"])
    @admin_required
    def admin_settings(event_uid):
        db = database.get_db()
        name = request.form.get("event_name", "").strip()[:80]
        if not name:
            flash("The event name cannot be empty.", "error")
            return redirect(url_for("admin_dashboard"))

        is_open = 1 if request.form.get("registration") == "open" else 0

        # How registration closes: one closing time for all days, or each day
        # a number of hours before its own reset. A form without these fields
        # leaves them as they are.
        current = db.execute(
            "SELECT close_mode, close_hours, closes_at FROM events WHERE uid = ?", (event_uid,)
        ).fetchone()
        mode = "day" if current["close_mode"] == "day" else "event"
        if "close_mode" in request.form:
            mode = "day" if request.form.get("close_mode") == "day" else "event"
        hours = close_hours(current)
        raw_hours = western_digits(request.form.get("close_hours", "").strip())
        if raw_hours:
            if not (raw_hours.isascii() and raw_hours.isdigit() and 1 <= int(raw_hours) <= CLOSE_HOURS_MAX):
                flash(
                    f"The hours before the reset must be a whole number from 1 to {CLOSE_HOURS_MAX}.",
                    "error",
                )
                return redirect(url_for("admin_dashboard"))
            hours = int(raw_hours)

        closes_at = None
        raw_closes = request.form.get("closes_at", "").strip()
        if mode == "day":
            # Not in use with a closing time per day: kept as it was
            closes_at = current["closes_at"]
        elif raw_closes:
            parsed = parse_closes_at(raw_closes)
            if parsed is None:
                flash("The closing time is not a valid date and time.", "error")
                return redirect(url_for("admin_dashboard"))
            if is_open and parsed <= utcnow():
                flash(
                    "The closing time is in the past. Pick a later time or clear it to keep registration open.",
                    "error",
                )
                return redirect(url_for("admin_dashboard"))
            closes_at = parsed.strftime("%Y-%m-%dT%H:%M")

        # Date of Day 1: with it, a confirmed time slot can go into a calendar
        starts_on = None
        raw_starts = request.form.get("starts_on", "").strip()
        if raw_starts:
            parsed_date = parse_starts_on(raw_starts)
            if parsed_date is None:
                flash("The date of Day 1 is not a valid date.", "error")
                return redirect(url_for("admin_dashboard"))
            starts_on = parsed_date.isoformat()
        if mode == "day" and starts_on is None:
            flash(
                "A closing time per day needs the date of Day 1: the app counts back from the reset of each day.",
                "error",
            )
            return redirect(url_for("admin_dashboard"))

        # Which days players can sign up for. Sign-ups of a day that is switched
        # off are kept and come back when the day is switched on again.
        row = db.execute(
            "SELECT active_days FROM events WHERE uid = ?", (event_uid,)
        ).fetchone()
        try:
            active_days = json.loads(row["active_days"])
        except (json.JSONDecodeError, TypeError):
            active_days = {}
        if not isinstance(active_days, dict):
            active_days = dict(database.DEFAULT_ACTIVE_DAYS)
        if request.form.get("days_present") == "1":
            chosen_days = request.form.getlist("active_day")
            if not any(day in chosen_days for day in DAY_FIELDS):
                flash("Keep at least one day switched on.", "error")
                return redirect(url_for("admin_dashboard"))
            for day in DAY_FIELDS:
                active_days[day] = day in chosen_days
            active_days.setdefault("research_day", 2)

        db.execute(
            "UPDATE events SET name = ?, is_open = ?, closes_at = ?, starts_on = ?, active_days = ?, "
            "close_mode = ?, close_hours = ? WHERE uid = ?",
            (name, is_open, closes_at, starts_on, json.dumps(active_days), mode, hours, event_uid),
        )
        if mode != ("day" if current["close_mode"] == "day" else "event"):
            # The other way of closing: what was finished before is looked at again
            forget_closed_markers(db, event_uid)
        # The two switches for automatic assignment. A change counts from the
        # next closing, or right away when registration is closed already.
        if request.form.get("auto_present") == "1":
            changed = False
            for key in ("auto_assign", "auto_confirm"):
                value = "1" if request.form.get(key) == "1" else "0"
                if value != ("1" if auto_setting(db, key) else "0"):
                    changed = True
                database.set_setting(db, key, value)
            if changed:
                forget_closed_markers(db, event_uid)
        db.commit()
        app.audit_logger.info(
            f"ADMIN: Settings saved for event {event_uid}: name={name!r}, "
            f"registration={'open' if is_open else 'closed'}, "
            + (f"closing=per day, {hours}h before reset, " if mode == "day" else f"closes_at={closes_at}, ")
            + f"starts_on={starts_on}, "
            f"auto_assign={'on' if auto_setting(db, 'auto_assign') else 'off'}, "
            f"auto_confirm={'on' if auto_setting(db, 'auto_confirm') else 'off'}, "
            f"days={','.join(get_ordered_active_days(active_days))}"
        )
        flash("Settings saved.", "success")
        return redirect(url_for("admin_dashboard"))

    @app.route("/admin/reset_pin", methods=["POST"])
    @admin_required
    def admin_reset_pin(event_uid):
        db = database.get_db()
        player_id = western_digits("".join(request.form.get("player_id", "").split()))
        if not (player_id.isascii() and player_id.isdigit()):
            flash("Enter the Player ID (digits only) of the player whose PIN you want to reset.", "error")
            return redirect(url_for("admin_dashboard"))
        cursor = db.execute(
            "DELETE FROM player_pins WHERE event_uid = ? AND player_id = ?",
            (event_uid, player_id),
        )
        # Forget the wrong attempts too, so the player is not left blocked
        for prefix in ("pin", "pinday"):
            db.execute(
                "DELETE FROM rate_counters WHERE key LIKE ?",
                (f"{prefix}:{event_uid}:{player_id}:%",),
            )
        db.commit()
        if cursor.rowcount:
            app.audit_logger.info(f"ADMIN: PIN reset for player {player_id} in event {event_uid}")
            flash(
                f"PIN of player {player_id} was reset. The player can now open "
                '"My registration" with the Player ID and a new PIN of their choice.',
                "success",
            )
        else:
            flash(f"Player {player_id} has no PIN in this event, so there was nothing to reset.", "error")
        return redirect(url_for("admin_dashboard"))

    @app.route("/admin/next_dates", methods=["POST"])
    @admin_required
    def admin_next_dates(event_uid):
        """Fill in the date of Day 1 and the closing time of the next event."""
        db = database.get_db()
        dates = next_event_dates()
        event = db.execute("SELECT * FROM events WHERE uid = ?", (event_uid,)).fetchone()
        per_day = event["close_mode"] == "day"
        if dates["closes_at"] and not per_day:
            db.execute(
                "UPDATE events SET starts_on = ?, closes_at = ? WHERE uid = ?",
                (dates["starts_on"], dates["closes_at"], event_uid),
            )
        else:
            db.execute("UPDATE events SET starts_on = ? WHERE uid = ?", (dates["starts_on"], event_uid))
        db.commit()
        app.audit_logger.info(
            f"ADMIN: Dates of the next event filled in for event {event_uid}: "
            f"starts_on={dates['starts_on']}, "
            f"closes_at={dates['closes_at'] if dates['closes_at'] and not per_day else 'unchanged'}"
        )
        if per_day:
            hours = close_hours(event)
            flash(
                f"Day 1 is {dates['starts_label']}. Each day closes {hours} hour{'' if hours == 1 else 's'} "
                "before its reset.",
                "success",
            )
        elif dates["closes_at"]:
            flash(
                f"Day 1 is {dates['starts_label']}. Registration closes {dates['closes_label']}.",
                "success",
            )
        else:
            flash(
                f"Day 1 is {dates['starts_label']}. The closing time was left as it is: "
                "the night before the last day has already passed.",
                "success",
            )
        return redirect(url_for("admin_dashboard"))

    @app.route("/admin/new_event", methods=["POST"])
    @admin_required
    def admin_new_event(event_uid):
        db = database.get_db()
        name = request.form.get("event_name", "").strip()[:80] or "KvK Prep"
        slot_count = 49 if request.form.get("slot_count") == "49" else 48
        is_open = 1 if request.form.get("open_now") == "1" else 0
        previous = db.execute(
            "SELECT server_id, close_mode, close_hours FROM events WHERE uid = ?", (event_uid,)
        ).fetchone()
        new_uid = database.create_event(
            db,
            name,
            slot_count=slot_count,
            server_id=previous["server_id"] if previous else None,
            is_open=is_open,
        )
        # Dates: the form comes filled in with the next event; an admin can
        # change or clear them. A value that is not valid is left out.
        starts = parse_starts_on(request.form.get("starts_on", "").strip())
        closes = parse_closes_at(request.form.get("closes_at", "").strip())
        if closes is not None and closes <= utcnow():
            closes = None
        per_day = bool(previous) and previous["close_mode"] == "day"
        if per_day:
            # A closing time per day: the one closing time is not in use
            closes = None
        # The new event closes the same way as the one before it
        db.execute(
            "UPDATE events SET starts_on = ?, closes_at = ?, close_mode = ?, close_hours = ? WHERE uid = ?",
            (
                starts.isoformat() if starts else None,
                closes.strftime("%Y-%m-%dT%H:%M") if closes else None,
                "day" if per_day else "event",
                close_hours(previous) if previous else CLOSE_HOURS_DEFAULT,
                new_uid,
            ),
        )
        database.set_setting(db, "active_event_uid", new_uid)
        db.commit()
        app.audit_logger.info(
            f"ADMIN: New event {new_uid} ({name!r}) started; previous event {event_uid} kept; "
            f"starts_on={starts.isoformat() if starts else None}, "
            f"closes_at={closes.strftime('%Y-%m-%dT%H:%M') if closes else None}"
        )
        flash(
            f'New event "{name}" started with an empty sign-up list. '
            'The previous event is kept under "Previous events".',
            "success",
        )
        return redirect(url_for("admin_dashboard"))

    @app.route("/admin/activate_event", methods=["POST"])
    @admin_required
    def admin_activate_event(event_uid):
        db = database.get_db()
        uid = request.form.get("uid", "")
        row = db.execute("SELECT uid, name FROM events WHERE uid = ?", (uid,)).fetchone()
        if row is None:
            flash("Event not found.", "error")
            return redirect(url_for("admin_dashboard"))
        database.set_setting(db, "active_event_uid", row["uid"])
        db.commit()
        app.audit_logger.info(
            f"ADMIN: Event {row['uid']} made active (was {event_uid})"
        )
        flash(f'"{row["name"]}" is now the active event.', "success")
        return redirect(url_for("admin_dashboard"))

    @app.route("/admin/delete_event", methods=["POST"])
    @admin_required
    def admin_delete_event(event_uid):
        db = database.get_db()
        uid = request.form.get("uid", "")
        if uid == event_uid:
            flash("The active event cannot be deleted.", "error")
            return redirect(url_for("admin_dashboard"))
        row = db.execute("SELECT uid, name FROM events WHERE uid = ?", (uid,)).fetchone()
        if row is None:
            flash("Event not found.", "error")
            return redirect(url_for("admin_dashboard"))

        # Uploaded screenshots of this event, to remove from disk afterwards
        screenshots = [
            r["backpack_url"]
            for r in db.execute(
                "SELECT DISTINCT backpack_url FROM submissions WHERE event_uid = ? AND backpack_url IS NOT NULL",
                (uid,),
            ).fetchall()
        ]
        db.execute("DELETE FROM assignments WHERE event_uid = ?", (uid,))
        db.execute("DELETE FROM submissions WHERE event_uid = ?", (uid,))
        db.execute("DELETE FROM player_pins WHERE event_uid = ?", (uid,))
        db.execute("DELETE FROM events WHERE uid = ?", (uid,))
        db.commit()

        upload_dir = os.path.join(app.static_folder, "uploads")
        for url in screenshots:
            filename = secure_filename(os.path.basename(str(url)))
            if filename:
                try:
                    os.remove(os.path.join(upload_dir, filename))
                except OSError:
                    pass

        app.audit_logger.info(f"ADMIN: Event {uid} ({row['name']!r}) deleted permanently")
        flash(f'Event "{row["name"]}" was deleted.', "success")
        return redirect(url_for("admin_dashboard"))

    @app.route("/admin")
    @admin_required
    def admin_dashboard(event_uid):
        db = database.get_db()
        db.row_factory = sqlite3.Row

        event = db.execute(
            "SELECT * FROM events WHERE uid = ?", (event_uid,)
        ).fetchone()

        if event is None:
            return "Event not found", 404

        active_days_config = json.loads(event["active_days"])
        active_days = get_ordered_active_days(active_days_config)

        event_dict = event_view(event)

        # 1. Group submissions by day_type
        submissions_raw = db.execute(
            "SELECT * FROM submissions WHERE event_uid = ? ORDER BY resources DESC",
            (event_uid,),
        ).fetchall()
        vip_ids = vip_player_ids(db)
        submissions_by_day = {day: [] for day in active_days}
        for row in submissions_raw:
            if row["day_type"] in submissions_by_day:
                # Convert sqlite3.Row to a dictionary to allow item assignment
                sub_dict = dict(row)
                try:
                    sub_dict["raw_resources"] = json.loads(row["raw_data"])
                except (json.JSONDecodeError, TypeError):
                    sub_dict["raw_resources"] = {}
                if not isinstance(sub_dict["raw_resources"], dict):
                    sub_dict["raw_resources"] = {}
                sub_dict["avatar_url"] = validate_safe_url(row["avatar_url"])
                sub_dict["is_vip"] = str(row["player_id"]) in vip_ids
                sub_dict["is_guest"] = is_guest_id(row["player_id"])
                submissions_by_day[row["day_type"]].append(sub_dict)

        # 2. Group assignments and related data by day_type
        assignments_raw = db.execute(
            "SELECT * FROM assignments WHERE event_uid = ?", (event_uid,)
        ).fetchall()
        rich_assignments = {day: {} for day in active_days}
        assignments_by_sub_id = {}
        submissions_map = {
            (sub["day_type"], sub["player_id"]): sub for sub in submissions_raw
        }

        for a in assignments_raw:
            day_type = a["day_type"]
            player_id = a["player_id"]
            if day_type in rich_assignments:
                submission = submissions_map.get((day_type, player_id))
                if submission:
                    rich_assignments[day_type][a["slot_index"]] = {
                        "player_id": player_id,
                        "player_name": submission["player_name"],
                        "alliance_name": submission["alliance_name"],
                        "avatar_url": submission["avatar_url"],
                        "is_locked": bool(a["is_locked"]),
                        "is_vip": str(player_id) in vip_ids,
                        "submission_id": submission["id"],
                    }
            assignments_by_sub_id[(a["day_type"], a["player_id"])] = a

        # 3. Group everything else by day_type
        slot_count = event["slot_count"] if event["slot_count"] is not None else 49
        slot_density = {day: [0] * slot_count for day in active_days}
        slot_players = {day: {i: [] for i in range(slot_count)} for day in active_days}
        max_density = {day: 1 for day in active_days}
        available_slots = {day: [] for day in active_days}
        alliance_summary = {day: {} for day in active_days}

        slot_labels = generate_slot_labels(slot_count)
        # Start and end of every slot as text: ("06:00", "06:30")
        slot_times = [
            (hhmm(start), hhmm(start + 30)) for start in slot_start_minutes(slot_count)
        ]

        for day in active_days:
            # Heatmap & Requested Slots Text
            for sub in submissions_by_day[day]:
                # The times the player ticked; the favorites among them are marked
                feasible_slots = parse_slots(sub["feasible_slots"], slot_count)
                favorite_slots = parse_favorites(
                    sub.get("favorite_slots"), feasible_slots, slot_count
                )
                sub["requested_slots"] = [
                    {"label": slot_times[i][0] + "-" + slot_times[i][1], "favorite": i in favorite_slots}
                    for i in feasible_slots
                ]
                sub["favorite_count"] = len(favorite_slots)
                for slot_index in feasible_slots:
                    slot_density[day][slot_index] += 1
                    slot_players[day][slot_index].append(
                        {
                            "player_name": sub["player_name"],
                            "alliance_name": sub["alliance_name"],
                            "resources": sub["resources"],
                            "submission_id": sub["id"],
                            "favorite": slot_index in favorite_slots,
                            "vip": sub["is_vip"],
                        }
                    )

                # Resources Hover Text
                try:
                    raw_resources = json.loads(sub["raw_data"])
                    parts = []
                    if day == "construction":
                        if raw_resources.get("speedups"):
                            parts.append(
                                f"Speedups: {format_minutes(raw_resources['speedups'])}"
                            )
                        if raw_resources.get("truegold"):
                            parts.append(f"Truegold: {raw_resources['truegold']}")
                        if raw_resources.get("tempered_truegold"):
                            parts.append(
                                f"Tempered Gold: {raw_resources['tempered_truegold']}"
                            )
                    elif day == "training":
                        if raw_resources.get("speedups"):
                            parts.append(
                                f"Speedups: {format_minutes(raw_resources['speedups'])}"
                            )
                    elif day == "research":
                        if raw_resources.get("speedups"):
                            parts.append(
                                f"Speedups: {format_minutes(raw_resources['speedups'])}"
                            )
                        if raw_resources.get("truegold_dust"):
                            parts.append(f"Dust: {raw_resources['truegold_dust']}")
                    elif day == "combo":
                        if raw_resources.get("speedups_construction"):
                            parts.append(
                                f"Constr. speedups: {format_minutes(raw_resources['speedups_construction'])}"
                            )
                        if raw_resources.get("truegold"):
                            parts.append(f"Truegold: {raw_resources['truegold']}")
                        if raw_resources.get("tempered_truegold"):
                            parts.append(
                                f"Tempered Gold: {raw_resources['tempered_truegold']}"
                            )
                        if raw_resources.get("speedups_research"):
                            parts.append(
                                f"Research speedups: {format_minutes(raw_resources['speedups_research'])}"
                            )
                        if raw_resources.get("truegold_dust"):
                            parts.append(f"Dust: {raw_resources['truegold_dust']}")
                    sub["resources_text"] = (
                        " | ".join(parts) if parts else "No raw data"
                    )
                except (json.JSONDecodeError, TypeError):
                    sub["resources_text"] = "Error parsing resources"

            max_density[day] = max(slot_density[day]) if any(slot_density[day]) else 1

            # Available Slots
            assigned_slots_for_day = rich_assignments[day].keys()
            available_slots[day] = [
                i for i in range(slot_count) if i not in assigned_slots_for_day
            ]

            # Alliance Summary
            day_summary = {}
            for sub in submissions_by_day[day]:
                alliance_name = sub["alliance_name"] or "No Alliance"
                if alliance_name not in day_summary:
                    day_summary[alliance_name] = {
                        "total_resources": 0,
                        "submissions_count": 0,
                        "assigned_count": 0,
                    }
                day_summary[alliance_name]["total_resources"] += sub["resources"]
                day_summary[alliance_name]["submissions_count"] += 1

            for assignment in rich_assignments[day].values():
                alliance_name = assignment["alliance_name"] or "No Alliance"
                if alliance_name in day_summary:
                    day_summary[alliance_name]["assigned_count"] += 1
            alliance_summary[day] = day_summary

        # The schedule as plain text, to paste into the alliance chat or Discord
        schedule_text = {}
        for day in active_days:
            lines = []
            for slot_index in sorted(rich_assignments[day]):
                if not 0 <= slot_index < slot_count:
                    continue
                a = rich_assignments[day][slot_index]
                tag = f"[{a['alliance_name']}] " if a["alliance_name"] else ""
                note = "" if a["is_locked"] else " (not final yet)"
                lines.append(
                    f"{slot_times[slot_index][0]}-{slot_times[slot_index][1]}  {tag}{a['player_name']}{note}"
                )
            if lines:
                heading = f"{event_dict['name']} - {admin_day_title(day, active_days_config)} (times in UTC)"
                schedule_text[day] = "\n".join([heading] + lines)
        schedule_text_all = "\n\n".join(schedule_text[day] for day in active_days if day in schedule_text)

        # VIP players, with the name we know them by (latest sign-up, else the lookup cache)
        vip_list = []
        for row in db.execute(
            "SELECT player_id, added_by FROM vip_players ORDER BY added_at DESC, player_id"
        ).fetchall():
            known = db.execute(
                "SELECT player_name, alliance_name FROM submissions WHERE player_id = ? "
                "ORDER BY timestamp DESC LIMIT 1",
                (row["player_id"],),
            ).fetchone()
            name, alliance = (known["player_name"], known["alliance_name"]) if known else (None, None)
            if name is None:
                cached = db.execute(
                    "SELECT nickname, alliance FROM player_cache WHERE fid = ?", (row["player_id"],)
                ).fetchone()
                if cached:
                    name, alliance = cached["nickname"], cached["alliance"]
            vip_list.append(
                {
                    "player_id": row["player_id"],
                    "player_name": name,
                    "alliance_name": alliance,
                    "added_by": row["added_by"],
                }
            )

        admin_name = current_admin()
        admin_users = []
        if admin_name == MAIN_ADMIN:
            admin_users = [
                dict(row)
                for row in db.execute(
                    "SELECT username, created_at, last_login FROM admin_users ORDER BY username"
                ).fetchall()
            ]

        # Generate URLs for the admin dashboard links
        player_url = url_for("index", _external=True)
        finalized_url = url_for("schedule", _external=True)

        # Other events still in the database (previous events)
        other_events = [
            dict(row)
            for row in db.execute(
                """
                SELECT e.uid, e.name, e.created_at,
                       (SELECT COUNT(DISTINCT s.player_id) FROM submissions s
                         WHERE s.event_uid = e.uid) AS players
                  FROM events e WHERE e.uid != ? ORDER BY e.id DESC
                """,
                (event_uid,),
            ).fetchall()
        ]
        player_count = db.execute(
            "SELECT COUNT(DISTINCT player_id) FROM submissions WHERE event_uid = ?",
            (event_uid,),
        ).fetchone()[0]

        return render_template(
            "admin_dashboard.html",
            event=event_dict,
            auto_assign=auto_setting(db, "auto_assign"),
            auto_confirm=auto_setting(db, "auto_confirm"),
            next_event=next_event_dates(),
            day_closing=[
                dict(item, title=admin_day_title(item["day"], active_days_config))
                for item in event_dict["day_closing"]
            ],
            active_days=active_days,
            submissions_by_day=submissions_by_day,
            assignments=rich_assignments,
            assignments_by_sub_id=assignments_by_sub_id,
            available_slots=available_slots,
            other_events=other_events,
            player_count=player_count,
            slot_density=slot_density,
            slot_players=slot_players,
            max_density=max_density,
            alliance_summary=alliance_summary,
            player_url=player_url,
            finalized_url=finalized_url,
            days=[
                {"key": day, "title": admin_day_title(day, active_days_config)}
                for day in active_days
            ],
            slot_times=slot_times,
            schedule_text=schedule_text,
            schedule_text_all=schedule_text_all,
            discord={
                "ready": bool(discord_webhook()),
                "invalid": bool((Config.DISCORD_WEBHOOK_URL or "").strip()) and not discord_webhook(),
                "posted": [
                    admin_day_title(day, active_days_config)
                    for day in active_days
                    if database.get_setting(db, discord_key("msg", event_uid, day))
                ],
                "per_day": event_dict["per_day"],
            },
            vip_list=vip_list,
            admin_name=admin_name,
            is_main_admin=admin_name == MAIN_ADMIN,
            admin_users=admin_users,
            lola_open=request.args.get("open") == "lola",
            lola_board=[
                dict(entry, day=datetime.fromtimestamp(entry["achieved_at"], timezone.utc).strftime("%Y-%m-%d"))
                for entry in lola_scores.entries(db)
            ],
            password_min_length=admins.PASSWORD_MIN_LENGTH,
            max_favorites=MAX_FAVORITES,
        )

    # A player an admin added by name only has no Player ID. Everything is
    # stored per Player ID, so such a player gets a stand-in made from the
    # name: the same name gives the same stand-in on every day.
    GUEST_PREFIX = "name-"

    def guest_key(name):
        return unicodedata.normalize("NFKC", " ".join(str(name or "").split())).casefold()

    def guest_id(name):
        return GUEST_PREFIX + hashlib.sha256(guest_key(name).encode("utf-8")).hexdigest()[:12]

    def is_guest_id(player_id):
        return str(player_id or "").startswith(GUEST_PREFIX)

    app.jinja_env.globals["is_guest_id"] = is_guest_id

    @app.route("/admin/vip", methods=["POST"])
    @admin_required
    def admin_vip(event_uid):
        """Give a player the VIP label, or take it away. VIP players are first
        in line when the slots are handed out, in this and in later events."""
        db = database.get_db()
        player_id = western_digits("".join(request.form.get("player_id", "").split()))
        if not (player_id.isascii() and player_id.isdigit() and len(player_id) <= 20):
            flash("Enter the Player ID (digits only) of the player.", "error")
            return redirect(url_for("admin_dashboard"))
        if request.form.get("vip") == "1":
            db.execute(
                "INSERT OR IGNORE INTO vip_players (player_id, added_by) VALUES (?, ?)",
                (player_id, current_admin()),
            )
            app.audit_logger.info(f"ADMIN: Player {player_id} marked as VIP")
        else:
            db.execute("DELETE FROM vip_players WHERE player_id = ?", (player_id,))
            app.audit_logger.info(f"ADMIN: VIP label removed from player {player_id}")
        db.commit()
        return redirect(url_for("admin_dashboard"))

    def place_player(db, event_uid, day_type, slot_index, player_id):
        """Give the slot to this player and lock it. Whoever had the slot goes
        back to waiting; a slot the player had on this day is freed."""
        holder = db.execute(
            "SELECT player_id FROM assignments WHERE event_uid = ? AND day_type = ? AND slot_index = ?",
            (event_uid, day_type, slot_index),
        ).fetchone()
        if holder and holder["player_id"] != player_id:
            db.execute(
                "UPDATE submissions SET status = 'Pending' WHERE event_uid = ? AND player_id = ? AND day_type = ?",
                (event_uid, holder["player_id"], day_type),
            )
        db.execute(
            "DELETE FROM assignments WHERE event_uid = ? AND player_id = ? AND day_type = ?",
            (event_uid, player_id, day_type),
        )
        db.execute(
            "REPLACE INTO assignments (event_uid, day_type, slot_index, player_id, is_locked) VALUES (?, ?, ?, ?, ?)",
            (event_uid, day_type, slot_index, player_id, 1),
        )
        db.execute(
            "UPDATE submissions SET status = 'Locked' WHERE event_uid = ? AND player_id = ? AND day_type = ?",
            (event_uid, player_id, day_type),
        )
        # A player who was added by hand ticked no times: the slot the admin
        # chose is the one time the player can make
        db.execute(
            "UPDATE submissions SET feasible_slots = ? WHERE event_uid = ? AND player_id = ? "
            "AND day_type = ? AND added_by IS NOT NULL",
            (json.dumps([slot_index]), event_uid, player_id, day_type),
        )

    @app.route("/admin/manual_assign", methods=["POST"])
    @admin_required
    def manual_assign(event_uid):
        db = database.get_db()
        db.row_factory = sqlite3.Row
        event = db.execute(
            "SELECT * FROM events WHERE uid = ?", (event_uid,)
        ).fetchone()
        if event is None:
            return "Event not found", 404

        submission_id = request.form.get("submission_id")
        slot_index = request.form.get("slot_index")

        if not slot_index:  # Don't do anything if the slot is empty
            return redirect(
                url_for("admin_dashboard")
            )

        try:
            slot_idx_val = int(slot_index)
            slot_count = event["slot_count"] if event["slot_count"] is not None else 49
            if not (0 <= slot_idx_val < slot_count):
                return "Invalid slot index range", 400
        except (ValueError, TypeError):
            return "Invalid slot index format", 400

        if not submission_id:
            return "Missing submission_id", 400
        sub = db.execute(
            "SELECT player_id, day_type FROM submissions WHERE id = ? AND event_uid = ?",
            (submission_id, event_uid),
        ).fetchone()
        if not sub:
            return "Submission not found", 404
        player_id, day_type = sub["player_id"], sub["day_type"]

        app.audit_logger.info(
            f"ADMIN: Manual assign - Player {player_id} to slot {slot_idx_val} for day {day_type} in event {event_uid}"
        )
        place_player(db, event_uid, day_type, slot_idx_val, player_id)
        db.commit()

        return redirect(url_for("admin_dashboard"))

    @app.route("/admin/manual_add", methods=["POST"])
    @admin_required
    def manual_add(event_uid):
        """Put a player who did not sign up into a time slot. The admin gives
        the Player ID, the name, or both; the slot is locked for the player."""
        db = database.get_db()
        db.row_factory = sqlite3.Row
        event = db.execute("SELECT * FROM events WHERE uid = ?", (event_uid,)).fetchone()
        if event is None:
            return "Event not found", 404
        back = redirect(url_for("admin_dashboard"))

        def refuse(message):
            flash(message, "error")
            return back

        config = json.loads(event["active_days"])
        day_type = request.form.get("day_type", "")
        if day_type not in get_ordered_active_days(config):
            return "Unknown day", 400
        slot_count = event["slot_count"] if event["slot_count"] is not None else 49
        raw_slot = request.form.get("slot_index", "")
        if not (raw_slot.isascii() and raw_slot.isdigit() and int(raw_slot) < slot_count):
            return "Invalid slot index", 400
        slot_index = int(raw_slot)

        player_id = western_digits("".join(request.form.get("player_id", "").split()))
        player_name = " ".join(request.form.get("player_name", "").split())[:MAX_NAME_LENGTH]
        alliance_name = " ".join(request.form.get("alliance_name", "").split())[:MAX_ALLIANCE_LENGTH]
        avatar_url = None
        if not player_id and not player_name:
            return refuse("Enter the Player ID or the name of the player.")
        if player_id and not (player_id.isascii() and player_id.isdigit() and len(player_id) <= 20):
            return refuse("The Player ID has digits only. Leave it empty to add a player by name.")

        if not player_id:
            # By name only. A player of that name who is in this event already
            # is that player; otherwise the name gets a stand-in for the ID.
            wanted = guest_key(player_name)
            known = {
                row["player_id"]
                for row in db.execute(
                    "SELECT player_id, player_name FROM submissions WHERE event_uid = ?", (event_uid,)
                ).fetchall()
                if guest_key(row["player_name"]) == wanted and not is_guest_id(row["player_id"])
            }
            if len(known) > 1:
                return refuse(
                    f'More than one player is called "{player_name}" in this event. Enter the Player ID as well.'
                )
            player_id = known.pop() if known else guest_id(player_name)

        mine = {
            row["day_type"]: row
            for row in db.execute(
                "SELECT * FROM submissions WHERE event_uid = ? AND player_id = ?",
                (event_uid, player_id),
            ).fetchall()
        }
        title = admin_day_title(day_type, config)
        start = slot_start_minutes(slot_count)[slot_index]
        when = f"{hhmm(start)}-{hhmm(start + 30)} UTC"

        if day_type in mine:
            # Signed up for this day already: the same as pressing "Assign"
            shown_name = mine[day_type]["player_name"]
            place_player(db, event_uid, day_type, slot_index, player_id)
            db.commit()
            app.audit_logger.info(
                f"ADMIN: Manual add - Player {player_id} was signed up already, placed in slot "
                f"{slot_index} for day {day_type} in event {event_uid}"
            )
            flash(f"{shown_name} had signed up for {title} already and now has {when}.", "success")
            return back

        other = next(iter(mine.values()), None)
        if other is not None:
            # Known from another day of this event: one name per player
            player_name = other["player_name"]
            alliance_name = alliance_name or (other["alliance_name"] or "")
            avatar_url = other["avatar_url"]
        elif not is_guest_id(player_id):
            info, status = None, None
            if player_lookup.lookup_enabled():
                info = player_lookup.get_cached(db, player_id)
                if info is None and mightpulse_budget(db, 1):
                    status, info = player_lookup.fetch_one(player_id)
                    if status == player_lookup.OK:
                        player_lookup.store_cached(db, player_id, info)
                    else:
                        info = None
            if info:
                player_name = player_name or info["nickname"][:MAX_NAME_LENGTH]
                alliance_name = alliance_name or (info.get("alliance") or "")[:MAX_ALLIANCE_LENGTH]
                avatar_url = validate_safe_url(info.get("avatar_url"))
            elif not player_name:
                if status == player_lookup.NOT_FOUND:
                    return refuse(
                        f"No player with ID {player_id} was found. Check the ID, or enter the name as well to add the player anyway."
                    )
                return refuse(
                    "The name could not be looked up. Enter the name as well."
                )

        db.execute(
            "INSERT INTO submissions (id, event_uid, day_type, player_name, player_id, avatar_url, "
            "alliance_name, resources, raw_data, feasible_slots, favorite_slots, added_by) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                f"{event_uid}_{player_id}_{day_type}",
                event_uid,
                day_type,
                player_name,
                player_id,
                avatar_url,
                alliance_name,
                0,
                "{}",
                json.dumps([slot_index]),
                "[]",
                current_admin(),
            ),
        )
        place_player(db, event_uid, day_type, slot_index, player_id)
        db.commit()
        app.audit_logger.info(
            f"ADMIN: Manual add - Player {player_name} ({player_id}) added to slot {slot_index} "
            f"for day {day_type} in event {event_uid}"
        )
        flash(f"{player_name} was added to {title} at {when}.", "success")
        return back

    @app.route("/admin/distribute", methods=["POST"])
    @admin_required
    def distribute(event_uid):
        db = database.get_db()
        db.row_factory = sqlite3.Row
        event = db.execute(
            "SELECT * FROM events WHERE uid = ?", (event_uid,)
        ).fetchone()
        if event is None:
            return "Event not found", 404

        day_type = request.form.get("day_type")
        app.audit_logger.info(
            f"ADMIN: Automatic distribution triggered for event {event_uid}, day {day_type or 'all'}"
        )
        logic.run_distribution_algorithm(event_uid, day_type)

        return redirect(url_for("admin_dashboard"))

    @app.route("/admin/export/<day_type>", methods=["GET"])
    @admin_required
    def export_csv(event_uid, day_type):
        db = database.get_db()
        db.row_factory = sqlite3.Row
        event = db.execute(
            "SELECT * FROM events WHERE uid = ?", (event_uid,)
        ).fetchone()
        if event is None:
            return "Event not found", 404

        # Fetch locked assignments joined with submissions to get player name
        assignments = db.execute(
            """
            SELECT a.day_type, a.player_id, s.player_name, a.slot_index
            FROM assignments a
            JOIN submissions s ON a.event_uid = s.event_uid AND a.day_type = s.day_type AND a.player_id = s.player_id
            WHERE a.event_uid = ? AND a.day_type = ? AND a.is_locked = 1
            ORDER BY a.slot_index ASC
            """,
            (event_uid, day_type),
        ).fetchall()

        slot_count = event["slot_count"] if event["slot_count"] is not None else 49
        slot_labels = generate_slot_labels(slot_count)

        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(["Event Type", "Player ID", "Player Name", "Appointment Slot"])

        for a in assignments:
            writer.writerow(
                [
                    a["day_type"],
                    "" if is_guest_id(a["player_id"]) else a["player_id"],
                    a["player_name"],
                    slot_labels[a["slot_index"]],
                ]
            )

        output.seek(0)
        return Response(
            output.getvalue(),
            mimetype="text/csv",
            headers={
                "Content-Disposition": f"attachment; filename=schedule_{event['uid']}_{day_type}.csv"
            },
        )

    @app.route("/admin/export_submissions", methods=["GET"])
    @admin_required
    def export_submissions(event_uid):
        db = database.get_db()
        db.row_factory = sqlite3.Row
        event = db.execute(
            "SELECT * FROM events WHERE uid = ?", (event_uid,)
        ).fetchone()
        if event is None:
            return "Event not found", 404

        submissions = db.execute(
            """
            SELECT day_type, player_name, player_id, avatar_url, backpack_url, 
                   alliance_name, resources, raw_data, feasible_slots, favorite_slots, status, added_by
            FROM submissions 
            WHERE event_uid = ?
            """,
            (event_uid,),
        ).fetchall()

        # Build array of dictionaries
        sub_list = []
        for s in submissions:
            sub_list.append(
                {
                    "day_type": s["day_type"],
                    "player_name": s["player_name"],
                    "player_id": s["player_id"],
                    "avatar_url": s["avatar_url"],
                    "backpack_url": s["backpack_url"],
                    "alliance_name": s["alliance_name"],
                    "resources": s["resources"],
                    "raw_data": s["raw_data"],
                    "feasible_slots": s["feasible_slots"],
                    "favorite_slots": s["favorite_slots"],
                    "status": s["status"],
                    "added_by": s["added_by"],
                }
            )

        import datetime

        timestamp = datetime.datetime.now(datetime.timezone.utc).strftime(
            "%Y%m%d_%H%M%S"
        )
        filename = f"submissions_{event_uid}_{timestamp}.json"

        return Response(
            json.dumps(sub_list, indent=2),
            mimetype="application/json",
            headers={"Content-Disposition": f"attachment; filename={filename}"},
        )

    @app.route("/admin/import_submissions", methods=["POST"])
    @admin_required
    def import_submissions(event_uid):
        db = database.get_db()
        db.row_factory = sqlite3.Row
        event = db.execute(
            "SELECT * FROM events WHERE uid = ?", (event_uid,)
        ).fetchone()
        if event is None:
            return "Event not found", 404

        file = request.files.get("submissions_file")
        if not file or file.filename == "":
            flash("No file selected.", "error")
            return redirect(
                url_for("admin_dashboard")
            )

        try:
            data = json.load(file)
        except Exception:  # noqa: BLE001
            flash("Invalid file format. Please upload a valid JSON file.", "error")
            return redirect(
                url_for("admin_dashboard")
            )

        if not isinstance(data, list):
            flash(
                "Invalid JSON schema. Submissions must be formatted as an array.",
                "error",
            )
            return redirect(
                url_for("admin_dashboard")
            )

        required_fields = [
            "day_type",
            "player_name",
            "player_id",
            "resources",
            "raw_data",
            "feasible_slots",
        ]
        for idx, item in enumerate(data):
            if not isinstance(item, dict):
                flash(f"Item at index {idx} is not a valid submission object.", "error")
                return redirect(
                    url_for("admin_dashboard")
                )
            for field in required_fields:
                if field not in item:
                    flash(
                        f"Missing required field '{field}' at submission index {idx}.",
                        "error",
                    )
                    return redirect(
                        url_for("admin_dashboard")
                    )

            # Validate resources can be parsed to float, convert and save as float
            try:
                item["resources"] = float(item["resources"])
            except (ValueError, TypeError):
                flash("Must be a number.", "error")
                return redirect(
                    url_for("admin_dashboard")
                )

            # Validate and normalize feasible_slots to JSON string of list of integers
            fs_val = item["feasible_slots"]
            if isinstance(fs_val, str):
                try:
                    fs_val = json.loads(fs_val)
                except Exception:  # noqa: BLE001
                    flash("feasible_slots must be a list.", "error")
                    return redirect(
                        url_for("admin_dashboard")
                    )
            if not isinstance(fs_val, list):
                flash("feasible_slots must be a list.", "error")
                return redirect(
                    url_for("admin_dashboard")
                )
            try:
                fs_val = [int(x) for x in fs_val]
            except (ValueError, TypeError):
                flash("feasible_slots must be a list of integers.", "error")
                return redirect(
                    url_for("admin_dashboard")
                )
            item["feasible_slots"] = json.dumps(fs_val)

            # Favorite slots are optional (files exported by older versions have none)
            item["favorite_slots"] = json.dumps(
                parse_favorites(item.get("favorite_slots"), fs_val, event["slot_count"] or 49)
            )

            # Validate and normalize raw_data to JSON string of a dictionary/object
            rd_val = item["raw_data"]
            if isinstance(rd_val, str):
                try:
                    rd_val = json.loads(rd_val)
                except Exception:  # noqa: BLE001
                    flash("raw_data must be a JSON object.", "error")
                    return redirect(
                        url_for("admin_dashboard")
                    )
            if not isinstance(rd_val, dict):
                flash("raw_data must be a JSON object.", "error")
                return redirect(
                    url_for("admin_dashboard")
                )
            item["raw_data"] = json.dumps(rd_val)

        # Process upserts inside transaction
        unique_players = list({item["player_id"] for item in data})

        # Delete existing matching records (for the specific player_id and day_type)
        for item in data:
            db.execute(
                "DELETE FROM submissions WHERE event_uid = ? AND player_id = ? AND day_type = ?",
                (event_uid, item["player_id"], item["day_type"]),
            )
            db.execute(
                "DELETE FROM assignments WHERE event_uid = ? AND player_id = ? AND day_type = ?",
                (event_uid, item["player_id"], item["day_type"]),
            )

        # Insert the imported submissions
        for item in data:
            sub_id = f"{event_uid}_{item['player_id']}_{item['day_type']}"
            # Ensure values are safely parsed (re-encode json strings if they were parsed as dicts/lists)
            raw_data_str = (
                item["raw_data"]
                if isinstance(item["raw_data"], str)
                else json.dumps(item["raw_data"])
            )
            feasible_slots_str = (
                item["feasible_slots"]
                if isinstance(item["feasible_slots"], str)
                else json.dumps(item["feasible_slots"])
            )

            db.execute(
                """
                INSERT INTO submissions (
                    id, event_uid, day_type, player_name, player_id, 
                    avatar_url, backpack_url, alliance_name, resources, 
                    raw_data, feasible_slots, favorite_slots, status, added_by
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sub_id,
                    event_uid,
                    item["day_type"],
                    item["player_name"],
                    item["player_id"],
                    validate_safe_url(item.get("avatar_url")),
                    validate_safe_url(item.get("backpack_url")),
                    item.get("alliance_name"),
                    item["resources"],
                    raw_data_str,
                    feasible_slots_str,
                    item["favorite_slots"],
                    item.get("status", "Pending"),
                    str(item["added_by"])[:60] if item.get("added_by") else None,
                ),
            )

        db.commit()
        app.audit_logger.info(
            f"ADMIN: Imported {len(data)} submissions for {len(unique_players)} players in event {event_uid}"
        )
        if registration_open(event):
            auto_assign(db, event_uid, "sign-ups imported", days=assign_days(event))
        flash(
            f"Successfully imported {len(data)} submissions for {len(unique_players)} players.",
            "success",
        )

        return redirect(url_for("admin_dashboard"))

    @app.route("/admin/confirm", methods=["POST"])
    @admin_required
    def confirm(event_uid):
        db = database.get_db()
        db.row_factory = sqlite3.Row
        event = db.execute(
            "SELECT * FROM events WHERE uid = ?", (event_uid,)
        ).fetchone()
        if event is None:
            return "Event not found", 404

        slot_index = request.form.get("slot_index")
        day_type = request.form.get("day_type")

        # Get the player_id for this assignment
        assignment = db.execute(
            "SELECT player_id FROM assignments WHERE event_uid = ? AND day_type = ? AND slot_index = ?",
            (event_uid, day_type, slot_index),
        ).fetchone()

        db.execute(
            "UPDATE assignments SET is_locked = 1 WHERE event_uid = ? AND day_type = ? AND slot_index = ?",
            (event_uid, day_type, slot_index),
        )

        app.audit_logger.info(
            f"ADMIN: Lock - Slot {slot_index} for day {day_type} in event {event_uid}"
        )

        if assignment:
            db.execute(
                "UPDATE submissions SET status = 'Locked' WHERE event_uid = ? AND day_type = ? AND player_id = ?",
                (event_uid, day_type, assignment["player_id"]),
            )

        db.commit()

        return redirect(url_for("admin_dashboard"))

    @app.route("/admin/unlock", methods=["POST"])
    @admin_required
    def unlock(event_uid):
        db = database.get_db()
        db.row_factory = sqlite3.Row
        event = db.execute(
            "SELECT * FROM events WHERE uid = ?", (event_uid,)
        ).fetchone()
        if event is None:
            return "Event not found", 404

        slot_index = request.form.get("slot_index")
        day_type = request.form.get("day_type")

        # Get the player_id for this assignment
        assignment = db.execute(
            "SELECT player_id FROM assignments WHERE event_uid = ? AND day_type = ? AND slot_index = ?",
            (event_uid, day_type, slot_index),
        ).fetchone()

        db.execute(
            "UPDATE assignments SET is_locked = 0 WHERE event_uid = ? AND day_type = ? AND slot_index = ?",
            (event_uid, day_type, slot_index),
        )

        app.audit_logger.info(
            f"ADMIN: Unlock - Slot {slot_index} for day {day_type} in event {event_uid}"
        )

        if assignment:
            db.execute(
                "UPDATE submissions SET status = 'Confirmed' WHERE event_uid = ? AND day_type = ? AND player_id = ?",
                (event_uid, day_type, assignment["player_id"]),
            )

        db.commit()

        return redirect(url_for("admin_dashboard"))

    @app.route("/admin/delete", methods=["POST"])
    @admin_required
    def delete(event_uid):
        db = database.get_db()
        db.row_factory = sqlite3.Row
        event = db.execute(
            "SELECT * FROM events WHERE uid = ?", (event_uid,)
        ).fetchone()
        if event is None:
            return "Event not found", 404

        submission_id = request.form.get("submission_id")

        app.audit_logger.info(
            f"ADMIN: Delete submission {submission_id} in event {event_uid}"
        )

        # Find player_id and day_type of this submission
        sub = db.execute(
            "SELECT player_id, day_type FROM submissions WHERE id = ? AND event_uid = ?",
            (submission_id, event_uid),
        ).fetchone()
        if sub is None:
            return redirect(url_for("admin_dashboard"))
        player_id, day_type = sub["player_id"], sub["day_type"]

        # First, clear the specific assignment for this player and day
        db.execute(
            "DELETE FROM assignments WHERE event_uid = ? AND player_id = ? AND day_type = ?",
            (event_uid, player_id, day_type),
        )

        # Then, delete the submission
        db.execute("DELETE FROM submissions WHERE id = ?", (submission_id,))

        # Nothing left of this player in the event: the PIN goes too
        if not db.execute(
            "SELECT 1 FROM submissions WHERE event_uid = ? AND player_id = ? LIMIT 1",
            (event_uid, player_id),
        ).fetchone():
            db.execute(
                "DELETE FROM player_pins WHERE event_uid = ? AND player_id = ?",
                (event_uid, player_id),
            )

        db.commit()

        return redirect(url_for("admin_dashboard"))

    @app.route("/api/proxy/player", methods=["POST"])
    def proxy_player():
        """Look up a player's name/avatar/alliance server-side (keeps the API key
        private) and tell whether this Player ID is already signed up."""
        data = request.get_json(silent=True)
        fid = western_digits(str(data.get("fid") or "").strip()) if isinstance(data, dict) else ""
        if not (player_lookup.valid_fid(fid) and fid.isascii()):
            return jsonify({"error": "Invalid fid"}), 400

        db = database.get_db()
        ip = client_ip()
        if not ratelimit.hit(
            db, f"lookup-ip:{ip}", Config.LOOKUP_MAX_PER_VISITOR_MINUTE, 60
        ):
            return jsonify({"error": "Too many lookups, try again in a minute"}), 429

        event_uid = get_active_event(db)["uid"]
        registered = bool(
            db.execute(
                "SELECT 1 FROM submissions WHERE event_uid = ? AND player_id = ? LIMIT 1",
                (event_uid, fid),
            ).fetchone()
        )
        if not player_lookup.lookup_enabled():
            return jsonify({"registered": registered, "lookup": False})

        info = player_lookup.get_cached(db, fid)
        if info is None:
            if not mightpulse_budget(db, 1):
                app.audit_logger.warning("LOOKUP: own MightPulse brake reached, lookup skipped")
                return (
                    jsonify({"error": "Lookup busy, try again in a minute", "registered": registered}),
                    429,
                )
            status, info = player_lookup.fetch_one(fid)
            if status == player_lookup.NOT_FOUND:
                return jsonify({"error": "Player not found", "registered": registered}), 404
            if status != player_lookup.OK:
                return jsonify({"error": "Lookup unavailable", "registered": registered}), 503
            player_lookup.store_cached(db, fid, info)
        return jsonify(dict(info, registered=registered))

    @app.route("/admin/discord_post", methods=["POST"])
    @admin_required
    def admin_discord_post(event_uid):
        """Post the schedule of every day in the Discord channel right away,
        or edit the messages that are there."""
        db = database.get_db()
        event = get_active_event(db)
        result = discord_sync(db, event, active_day_list(event)[0], create=True, force=True)
        if result is None:
            flash("Discord is not set up (DISCORD_WEBHOOK_URL).", "error")
            return redirect(url_for("admin_dashboard"))

        def count(days):
            return f"{len(days)} day{'' if len(days) == 1 else 's'}"

        done = []
        if result["posted"]:
            done.append(f"{count(result['posted'])} posted")
        if result["updated"]:
            done.append(f"{count(result['updated'])} updated")
        if done:
            flash(f"Schedule in Discord: {', '.join(done)}.", "success")
        if result["failed"]:
            flash(
                f"Discord did not take the schedule of {count(result['failed'])} ({result['reason']}). "
                "Check the webhook address in DISCORD_WEBHOOK_URL and try again.",
                "error",
            )
        elif not done:
            flash("Nothing to post: no time slots are assigned yet.", "error")
        app.audit_logger.info(
            f"ADMIN: Schedule sent to Discord for event {event_uid}: "
            f"{len(result['posted'])} posted, {len(result['updated'])} updated, {len(result['failed'])} failed"
        )
        return redirect(url_for("admin_dashboard"))

    @app.route("/admin/lola/remove", methods=["POST"])
    @admin_required
    def admin_lola_remove(event_uid):
        """Take one name off the leaderboard of Lola's game."""
        try:
            entry_id = int(request.form.get("id") or "")
        except ValueError:
            entry_id = None
        removed = lola_scores.remove(database.get_db(), entry_id) if entry_id is not None else None
        if removed is None:
            flash("That score is not on the leaderboard any more.", "error")
            return redirect(url_for("admin_dashboard"))
        app.audit_logger.info(
            f"ADMIN: Removed '{removed['name']}' (score {removed['score']}) from the Lola leaderboard"
        )
        flash(f'"{removed["name"]}" was removed from the Lola leaderboard.', "success")
        # Back to the list, still open: there may be more to remove
        return redirect(url_for("admin_dashboard", open="lola", _anchor="fold-lola"))

    @app.route("/admin/lola/clear", methods=["POST"])
    @admin_required
    def admin_lola_clear(event_uid):
        """Empty the leaderboard of Lola's game."""
        count = lola_scores.clear(database.get_db())
        app.audit_logger.info(f"ADMIN: Emptied the Lola leaderboard ({count} score(s))")
        flash(
            f"The Lola leaderboard is empty again ({count} score{'' if count == 1 else 's'} removed).",
            "success",
        )
        return redirect(url_for("admin_dashboard"))

    @app.route("/admin/refresh_players", methods=["POST"])
    @admin_required
    def refresh_players(event_uid):
        db = database.get_db()
        db.row_factory = sqlite3.Row
        if not player_lookup.lookup_enabled():
            flash("Player lookup is not configured (MIGHTPULSE_API_KEY).", "error")
            return redirect(url_for("admin_dashboard"))

        fids = [
            row["player_id"]
            for row in db.execute(
                "SELECT DISTINCT player_id FROM submissions WHERE event_uid = ? ORDER BY player_id",
                (event_uid,),
            ).fetchall()
            if player_lookup.valid_fid(row["player_id"])
        ]

        # 1. Players looked up in the last 10 minutes cost nothing.
        results = {}
        todo = []
        for fid in fids:
            cached = player_lookup.get_cached(db, fid)
            if cached:
                results[fid] = cached
            else:
                todo.append(fid)

        # 2. The rest in one MightPulse call, as far as our own brake allows.
        room = min(
            player_lookup.BULK_MAX,
            ratelimit.remaining(db, "mp-min", Config.MIGHTPULSE_MAX_PER_MINUTE, 60),
            ratelimit.remaining(db, "mp-day", Config.MIGHTPULSE_MAX_PER_DAY, 86400),
        )
        chunk = todo[:room]
        if chunk and not mightpulse_budget(db, len(chunk)):
            chunk = []
        trouble = False
        if chunk:
            status, found = player_lookup.fetch_many(chunk)
            if status == player_lookup.OK and found:
                for fid, info in found.items():
                    player_lookup.store_cached(db, fid, info)
                    results[fid] = info
            else:
                # Bulk call failed or returned nothing usable: one by one, with a
                # time limit so the page cannot hang.
                started = time.time()
                failures = 0
                for fid in chunk:
                    if time.time() - started > 45 or failures >= 3:
                        trouble = True
                        break
                    status, info = player_lookup.fetch_one(fid)
                    if status == player_lookup.OK:
                        player_lookup.store_cached(db, fid, info)
                        results[fid] = info
                        failures = 0
                    elif status == player_lookup.UNAVAILABLE:
                        failures += 1
        left = len(todo) - len(chunk)

        for fid, info in results.items():
            db.execute(
                "UPDATE submissions SET player_name = ?, avatar_url = COALESCE(?, avatar_url) WHERE event_uid = ? AND player_id = ?",
                (info["nickname"], info.get("avatar_url"), event_uid, fid),
            )
        db.commit()

        app.audit_logger.info(
            f"ADMIN: Refreshed player data for {len(results)}/{len(fids)} players in event {event_uid}"
        )
        message = f"Player details refreshed for {len(results)} of {len(fids)} player(s)."
        if left > 0:
            message += f" {left} still to do: click again in a minute."
        if trouble:
            message += " MightPulse did not answer for some players; try again later."
        flash(message, "error" if trouble else "success")
        return redirect(url_for("admin_dashboard"))

    @app.route("/admin/update_alliance", methods=["POST"])
    @admin_required
    def update_alliance(event_uid):
        db = database.get_db()
        db.row_factory = sqlite3.Row
        event = db.execute(
            "SELECT * FROM events WHERE uid = ?", (event_uid,)
        ).fetchone()
        if event is None:
            return "Event not found", 404

        submission_id = request.form.get("submission_id")
        new_alliance_name = request.form.get("alliance_name").strip()

        app.audit_logger.info(
            f"ADMIN: Update alliance for submission {submission_id} to {new_alliance_name} in event {event_uid}"
        )

        db.execute(
            "UPDATE submissions SET alliance_name = ? WHERE id = ? AND event_uid = ?",
            (new_alliance_name, submission_id, event_uid),
        )
        db.commit()

        return redirect(url_for("admin_dashboard"))

    @app.route("/admin/override_resources", methods=["POST"])
    @admin_required
    def override_resources(event_uid):
        db = database.get_db()
        db.row_factory = sqlite3.Row
        event = db.execute(
            "SELECT * FROM events WHERE uid = ?", (event_uid,)
        ).fetchone()
        if event is None:
            return "Event not found", 404

        submission_id = request.form.get("submission_id")
        submission = db.execute(
            "SELECT * FROM submissions WHERE id = ? AND event_uid = ?",
            (submission_id, event_uid),
        ).fetchone()

        if submission is None:
            return "Submission not found", 404

        day_type = submission["day_type"]

        try:
            if day_type == "construction":
                speedups = int(request.form.get("speedups") or 0)
                truegold = int(request.form.get("truegold") or 0)
                tempered_truegold = int(request.form.get("tempered_truegold") or 0)
                score = (
                    (speedups * 30) + (truegold * 2000) + (tempered_truegold * 30000)
                )
                raw_data = {
                    "speedups": speedups,
                    "truegold": truegold,
                    "tempered_truegold": tempered_truegold,
                }
            elif day_type == "training":
                speedups = int(request.form.get("speedups") or 0)
                score = speedups * 90
                raw_data = {"speedups": speedups}
            elif day_type == "research":
                speedups = int(request.form.get("speedups") or 0)
                truegold_dust = int(request.form.get("truegold_dust") or 0)
                score = (speedups * 30) + (truegold_dust * 1000)
                raw_data = {"speedups": speedups, "truegold_dust": truegold_dust}
            elif day_type == "combo":
                raw_data = {
                    key: int(request.form.get(key) or 0)
                    for key in logic.COMBO_RESOURCE_KEYS
                }
                score = logic.combo_score(raw_data)
            else:
                return "Invalid day type", 400
        except ValueError:
            return "Invalid resource values", 400

        app.audit_logger.info(
            f"ADMIN: Override resources for submission {submission_id} (day_type={day_type}) - score={score}, raw_data={raw_data} in event {event_uid}"
        )

        db.execute(
            "UPDATE submissions SET resources = ?, raw_data = ? WHERE id = ? AND event_uid = ?",
            (score, json.dumps(raw_data), submission_id, event_uid),
        )
        db.commit()

        return redirect(url_for("admin_dashboard"))

    @app.route("/admin/unset", methods=["POST"])
    @admin_required
    def unset_assignment(event_uid):
        db = database.get_db()
        db.row_factory = sqlite3.Row
        event = db.execute(
            "SELECT * FROM events WHERE uid = ?", (event_uid,)
        ).fetchone()
        if event is None:
            return "Event not found", 404

        submission_id = request.form.get("submission_id")
        sub = db.execute(
            "SELECT player_id, day_type FROM submissions WHERE id = ? AND event_uid = ?",
            (submission_id, event_uid),
        ).fetchone()
        if sub is None:
            return redirect(url_for("admin_dashboard"))
        player_id, day_type = sub["player_id"], sub["day_type"]

        app.audit_logger.info(
            f"ADMIN: Unset assignment for Player {player_id} on day {day_type} in event {event_uid}"
        )

        # Delete the assignment for this player on this day
        db.execute(
            "DELETE FROM assignments WHERE event_uid = ? AND player_id = ? AND day_type = ?",
            (event_uid, player_id, day_type),
        )

        # Update submission status back to 'Pending'
        db.execute(
            "UPDATE submissions SET status = 'Pending' WHERE event_uid = ? AND player_id = ? AND day_type = ?",
            (event_uid, player_id, day_type),
        )

        db.commit()

        return redirect(url_for("admin_dashboard"))

    @app.route("/admin/logs")
    @main_admin_required
    def view_logs(event_uid):
        log_path = os.path.join(app.root_path, "..", "logs", "audit.log")
        if not os.path.exists(log_path):
            return "Log file not found", 404

        with open(log_path, "r", encoding="utf-8") as f:
            content = "".join(f.readlines()[-1000:])

        return Response(content, mimetype="text/plain")

    return app


app = create_app()
