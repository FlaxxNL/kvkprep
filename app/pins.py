"""Player PINs: a 4-8 digit code that protects a registration.

A player chooses the PIN when signing up and needs it to view or change the
registration later. PINs are stored per event as a salted PBKDF2 hash; the
app's SECRET_KEY is mixed in, so the database alone is not enough to test
guesses offline.
"""

import hashlib
import hmac
import secrets

PIN_MIN_LENGTH = 4
PIN_MAX_LENGTH = 8
_ITERATIONS = 100_000

# Reasons a PIN is refused (also the names of the translation keys: pin_err_<reason>)
FORMAT = "format"
SAME_DIGIT = "same"
SEQUENCE = "sequence"
PATTERN = "pattern"
PLAYER_ID = "player_id"


def weak_pin_reason(pin: str, player_id: str = "") -> str | None:
    """Return why this PIN is refused, or None when it is acceptable."""
    if not isinstance(pin, str) or not pin.isascii() or not pin.isdigit():
        return FORMAT
    if not PIN_MIN_LENGTH <= len(pin) <= PIN_MAX_LENGTH:
        return FORMAT

    # 0000, 777777
    if len(set(pin)) == 1:
        return SAME_DIGIT

    # 1234, 4321, 7890, 0987: every step is +1 or every step is -1 (9 and 0 are neighbours)
    steps = {(int(b) - int(a)) % 10 for a, b in zip(pin, pin[1:])}
    if steps == {1} or steps == {9}:
        return SEQUENCE

    # 1212, 123123, 45454545: a shorter block repeated
    for size in range(1, len(pin) // 2 + 1):
        if len(pin) % size == 0 and pin == pin[:size] * (len(pin) // size):
            return PATTERN
    # 1122, 112233: every digit doubled
    if len(pin) % 2 == 0 and all(pin[i] == pin[i + 1] for i in range(0, len(pin), 2)):
        return PATTERN
    # 1221, 123321: the second half mirrors the first
    if len(pin) % 2 == 0 and pin == pin[::-1]:
        return PATTERN

    # Part of the player's own (public) Player ID
    player_id = str(player_id or "")
    if player_id and (pin in player_id or pin[::-1] in player_id):
        return PLAYER_ID

    return None


def hash_pin(pin: str, secret_key: str, salt: str | None = None) -> tuple[str, str]:
    """Return (salt, hash) for storing a PIN."""
    if salt is None:
        salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        pin.encode("utf-8"),
        (salt + "|" + str(secret_key)).encode("utf-8"),
        _ITERATIONS,
    )
    return salt, digest.hex()


def verify_pin(pin: str, salt: str, stored_hash: str, secret_key: str) -> bool:
    if not isinstance(pin, str) or not pin.isascii() or not pin.isdigit():
        return False
    if len(pin) > PIN_MAX_LENGTH:
        return False
    _, candidate = hash_pin(pin, secret_key, salt)
    return hmac.compare_digest(candidate, str(stored_hash))
