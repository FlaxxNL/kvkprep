import os

from dotenv import load_dotenv

load_dotenv()


class Config:
    SECRET_KEY = os.environ.get("SECRET_KEY", "dev-key-for-internal-use-only-123")
    # Admin login (/admin). ADMIN_PASSWORD is the password of the main account "admin"
    # (other admins are added on the admin page and stored in the database); if it is
    # not set, the older SUPERADMIN_SECRET is used so existing setups keep working.
    ADMIN_PASSWORD = (
        os.environ.get("ADMIN_PASSWORD")
        or os.environ.get("SUPERADMIN_SECRET")
        or "dev-admin-password-change-me"
    )
    ADMIN_SESSION_HOURS = int(os.environ.get("ADMIN_SESSION_HOURS", "168"))
    DATABASE_PATH = os.environ.get("DATABASE_PATH", "data/planner.db")
    # A first-time visitor gets the language of their phone when the app has
    # it (otherwise English). Set AUTO_LANGUAGE=false to always start in English.
    AUTO_LANGUAGE = os.environ.get("AUTO_LANGUAGE", "true").lower() != "false"
    ENABLE_SCREENSHOT_UPLOAD = (
        os.environ.get("ENABLE_SCREENSHOT_UPLOAD", "false").lower() == "true"
    )
    GA_MEASUREMENT_ID = os.environ.get("GA_MEASUREMENT_ID")
    # Player lookup (name/avatar/alliance) via https://api.mightpulse.com
    MIGHTPULSE_API_KEY = os.environ.get("MIGHTPULSE_API_KEY")
    MIGHTPULSE_BASE_URL = os.environ.get(
        "MIGHTPULSE_BASE_URL", "https://api.mightpulse.com/v1"
    )
    # Optional: the address of a Discord channel webhook. With it the schedule
    # of a day is posted in that channel when the day closes. Keep it secret.
    DISCORD_WEBHOOK_URL = os.environ.get("DISCORD_WEBHOOK_URL")
    # Brakes on the lookup, kept just under the MightPulse limits (60/min, 5000/day)
    MIGHTPULSE_MAX_PER_MINUTE = int(os.environ.get("MIGHTPULSE_MAX_PER_MINUTE", "50"))
    MIGHTPULSE_MAX_PER_DAY = int(os.environ.get("MIGHTPULSE_MAX_PER_DAY", "4500"))
    LOOKUP_MAX_PER_VISITOR_MINUTE = int(
        os.environ.get("LOOKUP_MAX_PER_VISITOR_MINUTE", "10")
    )
    # Wrong PIN attempts allowed per 15 minutes: per player, and per visitor
    # (address) across all players. After that the PIN is refused until the
    # 15 minutes are over. On top of that a player's PIN is refused for the
    # rest of the day (UTC) after PIN_MAX_FAILURES_PER_DAY wrong attempts.
    PIN_MAX_FAILURES = int(os.environ.get("PIN_MAX_FAILURES", "5"))
    PIN_MAX_FAILURES_PER_VISITOR = int(
        os.environ.get("PIN_MAX_FAILURES_PER_VISITOR", "20")
    )
    PIN_MAX_FAILURES_PER_DAY = int(os.environ.get("PIN_MAX_FAILURES_PER_DAY", "30"))
    MAX_CONTENT_LENGTH = 5 * 1024 * 1024  # 5MB upload limit

    # Session cookie security defaults
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = os.environ.get("SESSION_COOKIE_SAMESITE", "Lax")
    # Cookies only over HTTPS. On by default when hosted (Railway / Azure App
    # Service), off for local http://localhost; SESSION_COOKIE_SECURE overrides.
    _HOSTED = bool(
        os.environ.get("RAILWAY_ENVIRONMENT") or os.environ.get("WEBSITE_SITE_NAME")
    )
    SESSION_COOKIE_SECURE = (
        os.environ.get("SESSION_COOKIE_SECURE", "true" if _HOSTED else "false").lower()
        == "true"
    )
    # Form tokens stay valid as long as the visitor's session (Flask-WTF's default
    # is 1 hour, after which a form left open fails with "Bad Request").
    WTF_CSRF_TIME_LIMIT = None
