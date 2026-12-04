# Kingdom Appointment Planner (KvK prep)

A small web app for **Kingshot** kingdoms that plans the half-hour buff appointments of the
Kingdom vs Kingdom (KvK) preparation days. Players sign up on their phone with the resources they will
spend and the times they can be online; leadership lets the planner hand out the slots and publishes the
schedule.

This copy is set up for **one kingdom**: the links never change, and there is always exactly one active
event.

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)

---

## What it does

| | |
| :--- | :--- |
| **Step-by-step sign-up** | Built for phones: who you are, which days you join, then per day your resources and time slots, and a final check before sending. |
| **My registration** | Players view and change their registration until sign-up closes, protected by a PIN of 4 to 8 digits that they choose themselves. |
| **Player lookup** | With a MightPulse API key the player's name, avatar and alliance are filled in from the Player ID. |
| **Four prep days** | Construction (Day 1), Research (Day 2), Troop Training (Day 4) and Construction + Research combined (Day 5). Admins switch each day on or off. |
| **Automatic assignment** | One click hands out the slots, giving priority to the players who contribute the most points. |
| **Manual control** | Lock an assignment, move a player to a slot by hand, or remove an entry. |
| **Schedule** | A public, read-only schedule, in UTC or in the visitor's own time zone. |
| **Open, close, closing time** | Admins open or close sign-up, or set a closing time that players see with a countdown. |
| **14 languages** | English (default), Türkçe, Русский, Українська, Español, Français, Deutsch, Polski, Italiano, Português, Nederlands, العربية (right to left), 简体中文 and 한국어. The admin pages are English only. |

---

## The links

| Link | For | What |
| :--- | :--- | :--- |
| `/` | players | the sign-up form (or "Registration is closed") |
| `/my` | players | My registration: view and change it with Player ID + PIN |
| `/schedule` | everyone | the schedule |
| `/admin` | admins | log in and manage the event |

---

## Administrator's guide

1. **Log in** at `/admin` with the shared `ADMIN_PASSWORD`.
2. **Prepare the event.** Under the settings, choose the days players can sign up for, open sign-up and,
   if you like, set a closing time (UTC).
3. **Share the link** to the site with your kingdom. Players sign up at `/` and can change their
   registration at `/my` until sign-up closes.
4. **Assign.** On each day's tab, the heatmap shows how many players can make each slot. Click
   **Assign Appointments** to let the planner fill the slots. Adjust by hand where needed and **Lock** the
   slots you are happy with; locked slots are never moved by a later run.
5. **Publish.** Everyone can follow the result at `/schedule`. Locked slots show as "Confirmed", the
   others as "Not final yet". **Export CSV** gives you the list per day.
6. **Next KvK.** "Start a new event" begins with an empty list. Players keep using the same links; the
   previous event is kept under "Previous events" until you delete it.

**A player forgot the PIN?** Use "Reset a player's PIN" on the admin page. The player then chooses a new
PIN at `/my`. After 5 wrong attempts a PIN is blocked for 15 minutes, and after 30 wrong attempts in one
day until the next day; a reset lifts the block.

---

## How slots are assigned

1. **Score.** Every registration gets a score for that day:
   - Construction: speedup minutes × 30 + TrueGold × 2,000 + Tempered TrueGold × 30,000
   - Research: speedup minutes × 30 + TrueGold Dust × 1,000
   - Troop Training: speedup minutes × 90
   - Construction + Research (Day 5): the construction and research scores added up
2. **Rank.** Registrations are sorted from the highest score down.
3. **Assign.** Starting at the top, each player gets a free slot out of the times they ticked.
4. **Protect.** Locked appointments are never moved, even when a higher-scoring player signs up later.

---

## Languages and translations

Every language is one file in `app/translations/`, for example `ar.json` for Arabic. `en.json` is the
source; the other files have the same keys.

- **Correcting a text:** open the language's file, change the text after the colon, and leave the key
  (before the colon) and anything in `{curly braces}` as it is.
- **Adding a language:** copy `en.json` to `<code>.json`, translate the values, and add the code and the
  language's name to `LANGUAGES` in `app/translations/__init__.py`.

A text that is missing in a language is shown in English, and a language whose file is damaged is left
out of the menu, so a mistake in one file never takes the site down.

The translations were machine-made. Game terms in particular (TrueGold, speedups) deserve a check by a
native speaker who plays the game.

---

## Running it

### Railway or Azure

See [RAILWAY.md](RAILWAY.md) and [AZURE.md](AZURE.md).

### Docker

```bash
git clone https://github.com/FlaxxNL/kvkprep.git
cd kvkprep
cp .env.example .env      # set SECRET_KEY and ADMIN_PASSWORD
docker-compose up --build -d
```

Open `http://localhost:12348`; the admin page is at `http://localhost:12348/admin`.

### Settings (environment variables)

| Variable | Meaning |
| :--- | :--- |
| `SECRET_KEY` | Long random text that signs sessions and protects the PINs. Required when hosted. **Do not change it later**: all PINs and logins would stop working. |
| `ADMIN_PASSWORD` | The shared admin password for `/admin`. Required when hosted. |
| `MIGHTPULSE_API_KEY` | Optional. Enables the player lookup (https://api.mightpulse.com). |
| `ADMIN_SESSION_HOURS` | Optional. How long an admin stays logged in and a phone remembers a player. Default 168 (7 days). |
| `ENABLE_SCREENSHOT_UPLOAD` | Optional. `true` lets players add a backpack screenshot for verification. |
| `DATABASE_PATH` | Where the SQLite database is stored. Default `data/planner.db`. |
| `PIN_MAX_FAILURES`, `PIN_MAX_FAILURES_PER_VISITOR`, `PIN_MAX_FAILURES_PER_DAY` | Optional. Wrong PIN attempts allowed per player per 15 minutes (5), per visitor per 15 minutes (20) and per player per day (30). |

---

## Backups

- **Backup:** `./scripts/db_util.sh backup`
- **Restore:** `./scripts/db_util.sh restore backups/planner_backup_TIMESTAMP.db`

On Railway and Azure, see the hosting guides above.

---

## Security

- **Admin login:** `/admin` asks for the shared `ADMIN_PASSWORD` and keeps admins logged in with a signed
  session cookie (no secrets in links). Five wrong attempts block further tries from that address for
  15 minutes.
- **Player PINs** are stored as salted hashes, never in readable form, and are never written to the logs.
- **Audit log:** sign-ups, changes, PIN resets and admin actions are written to `logs/audit.log`.

---

*Built for the Kingshot community.*
