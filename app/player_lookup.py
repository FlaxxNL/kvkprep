"""Player lookup (nickname, avatar, alliance) via the MightPulse API.

Needs MIGHTPULSE_API_KEY. Without it the lookup is disabled and players
type their name themselves.

Results are cached in SQLite (table player_cache) so all gunicorn workers
share them and repeated lookups do not use up the MightPulse quota.
"""

import logging
import time

import requests

from config import Config

log = logging.getLogger("audit")

CACHE_TTL = 600  # seconds
BULK_MAX = 50  # MightPulse: at most 50 ids per /players?ids= call

# Lookup results
OK = "ok"
NOT_FOUND = "not_found"
UNAVAILABLE = "unavailable"  # pending, rate limited, network or server error


def lookup_enabled() -> bool:
    return bool(Config.MIGHTPULSE_API_KEY)


def valid_fid(fid) -> bool:
    fid = str(fid or "").strip()
    return fid.isdigit() and len(fid) <= 20


def _base_url() -> str:
    return (Config.MIGHTPULSE_BASE_URL or "https://api.mightpulse.com/v1").rstrip("/")


def _headers() -> dict:
    return {"X-Api-Key": Config.MIGHTPULSE_API_KEY}


def _safe_https(url):
    if not url or not isinstance(url, str):
        return None
    url = url.strip()
    if url.startswith("/"):
        url = f"https://mightpulse.com{url}"
    return url if url.startswith("https://") else None


def _to_info(player: dict) -> dict | None:
    """Turn a MightPulse player object into our small info dict."""
    if not isinstance(player, dict):
        return None
    nickname = (player.get("nick_name") or "").strip()
    if not nickname:
        return None
    alliance = player.get("alliance")
    return {
        "nickname": nickname,
        "avatar_url": _safe_https(player.get("avatar_url")),
        "alliance": (alliance.get("abbr") or "") if isinstance(alliance, dict) else "",
    }


# ---------------------------------------------------------------- cache


def get_cached(db, fid) -> dict | None:
    row = db.execute(
        "SELECT nickname, avatar_url, alliance, fetched_at FROM player_cache WHERE fid = ?",
        (str(fid),),
    ).fetchone()
    if not row or time.time() - row[3] > CACHE_TTL:
        return None
    return {"nickname": row[0], "avatar_url": row[1], "alliance": row[2] or ""}


def store_cached(db, fid, info: dict) -> None:
    db.execute(
        "INSERT INTO player_cache (fid, nickname, avatar_url, alliance, fetched_at) "
        "VALUES (?, ?, ?, ?, ?) ON CONFLICT(fid) DO UPDATE SET "
        "nickname = excluded.nickname, avatar_url = excluded.avatar_url, "
        "alliance = excluded.alliance, fetched_at = excluded.fetched_at",
        (
            str(fid),
            info["nickname"],
            info.get("avatar_url"),
            info.get("alliance") or "",
            int(time.time()),
        ),
    )
    db.commit()


# ---------------------------------------------------------------- API calls


def fetch_one(fid) -> tuple[str, dict | None]:
    """One live MightPulse call. Returns (OK | NOT_FOUND | UNAVAILABLE, info)."""
    if not lookup_enabled() or not valid_fid(fid):
        return UNAVAILABLE, None
    fid = str(fid).strip()
    try:
        resp = requests.get(
            f"{_base_url()}/players/{fid}",
            params={"include": "base"},
            headers=_headers(),
            timeout=12,
        )
    except requests.RequestException as e:
        log.warning(f"MightPulse lookup failed for {fid}: {e}")
        return UNAVAILABLE, None

    if resp.status_code == 404:
        return NOT_FOUND, None
    if resp.status_code != 200:
        # 202 = still being looked up, 429 = rate limit, 5xx = server trouble
        log.info(f"MightPulse returned {resp.status_code} for player {fid}")
        return UNAVAILABLE, None
    try:
        data = resp.json()
    except ValueError:
        return UNAVAILABLE, None
    if not isinstance(data, dict) or not data.get("ok"):
        return UNAVAILABLE, None
    info = _to_info(data.get("player"))
    return (OK, info) if info else (NOT_FOUND, None)


def fetch_many(fids: list[str]) -> tuple[str, dict[str, dict]]:
    """One bulk MightPulse call for up to 50 ids.

    Returns (OK | UNAVAILABLE, {fid: info}). Ids missing from the dict were
    not found (or are still being looked up by MightPulse).
    """
    fids = [str(f).strip() for f in fids if valid_fid(f)][:BULK_MAX]
    if not lookup_enabled() or not fids:
        return UNAVAILABLE, {}
    try:
        resp = requests.get(
            f"{_base_url()}/players",
            params={"ids": ",".join(fids), "include": "base"},
            headers=_headers(),
            timeout=30,
        )
    except requests.RequestException as e:
        log.warning(f"MightPulse bulk lookup failed: {e}")
        return UNAVAILABLE, {}
    if resp.status_code != 200:
        log.info(f"MightPulse bulk lookup returned {resp.status_code}")
        return UNAVAILABLE, {}
    try:
        data = resp.json()
    except ValueError:
        return UNAVAILABLE, {}
    if not isinstance(data, dict) or "players" not in data:
        return UNAVAILABLE, {}

    players = data.get("players")
    if isinstance(players, dict):
        items = [(str(k), v) for k, v in players.items()]
    elif isinstance(players, list):
        items = [(None, v) for v in players]
    else:
        return UNAVAILABLE, {}

    wanted = set(fids)
    found: dict[str, dict] = {}
    for key, item in items:
        if not isinstance(item, dict):
            continue
        # Either the player object itself, or a wrapper with a "player" key.
        inner = item.get("player") if isinstance(item.get("player"), dict) else item
        candidates = [
            key,
            inner.get("governor_id"),
            inner.get("fid"),
            item.get("governor_id"),
            item.get("fid"),
        ]
        fid = next((str(c) for c in candidates if c is not None and str(c) in wanted), None)
        info = _to_info(inner)
        if fid and info:
            found[fid] = info
    return OK, found
