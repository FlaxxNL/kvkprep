"""Admin accounts.

The main account is called "admin". Its password is the ADMIN_PASSWORD
environment variable, so it can always be changed or recovered on the hosting
platform. The main account can add other admins; their passwords are stored
in the database as a salted PBKDF2 hash.
"""

import hashlib
import hmac
import re
import secrets

MAIN_ADMIN = "admin"
PASSWORD_MIN_LENGTH = 10
PASSWORD_MAX_LENGTH = 200
_ITERATIONS = 310_000
_USERNAME = re.compile(r"[a-z0-9][a-z0-9._-]{1,29}")
# Letters and digits that are hard to mix up (no 0/O, 1/l/I)
_ALPHABET = "abcdefghijkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def normalize_username(name) -> str:
    """Usernames are compared in lower case: 'Lola' and 'lola' are the same."""
    return str(name or "").strip().lower()


def valid_username(name: str) -> bool:
    """2-30 characters: letters a-z, digits, dot, dash and underscore."""
    return bool(_USERNAME.fullmatch(name)) and name != MAIN_ADMIN


def generate_password() -> str:
    """A random password in groups of four, easy to read out or copy."""
    groups = ["".join(secrets.choice(_ALPHABET) for _ in range(4)) for _ in range(4)]
    return "-".join(groups)


def hash_password(password: str, salt: str | None = None) -> tuple[str, str]:
    """Return (salt, hash) for storing a password."""
    if salt is None:
        salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), bytes.fromhex(salt), _ITERATIONS
    )
    return salt, digest.hex()


def verify_password(password: str, salt: str, stored_hash: str) -> bool:
    if not isinstance(password, str):
        return False
    if len(password) > PASSWORD_MAX_LENGTH:
        # Refused, but only after the same amount of work as a real check
        burn_time(password)
        return False
    try:
        _, candidate = hash_password(password, salt)
    except ValueError:
        return False
    return hmac.compare_digest(candidate, str(stored_hash))


def burn_time(password: str) -> None:
    """Do the same amount of work as a real check. Used for unknown usernames,
    so the response time does not reveal which usernames exist."""
    hash_password(str(password)[:PASSWORD_MAX_LENGTH], "00" * 16)
