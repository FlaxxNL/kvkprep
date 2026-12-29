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
| **Favorite times** | Out of the times they can be online, players may mark up to three favorites per day. The planner gives them a favorite when one is still free. |
| **Player lookup** | With a MightPulse API key the player's name, avatar and alliance are filled in from the Player ID. |
| **Four prep days** | Construction (Day 1), Research (Day 2), Troop Training (Day 4) and Construction + Research combined (Day 5). Admins switch each day on or off. |
| **Automatic assignment** | The slots are handed out after every sign-up, giving priority to the players who contribute the most points, and confirmed when sign-up closes. Both can be switched off; one click then does the same by hand. |
| **VIP players** | Admins can give a player a VIP label. VIPs are first in line when slots are handed out. |
| **Manual control** | Lock an assignment, move a player to a slot by hand, add a player who did not sign up (by Player ID or by name), or remove an entry. |
| **Schedule** | A public, read-only schedule, in UTC or in the visitor's own time zone. Admins copy it as plain text for the alliance chat or Discord. |
| **A login per admin** | The main account adds other admins, so the audit log shows who did what. |
| **Open, close, closing time** | Admins open or close sign-up, or set a closing time that players see with a countdown: one closing time for all days, or each day a number of hours before its own reset (00:00 UTC). |
| **Dates filled in** | The event starts on a Monday, every four weeks. The planner fills in the date of Day 1 and a closing time in the night from Saturday to Sunday (00:00 UTC); an admin can change both. |
| **Add to calendar** | With the date of Day 1 set, a player adds a confirmed time slot to the calendar of their phone, in their own time zone, with a reminder 15 minutes before. |
| **Schedule in Discord** | With a channel webhook, the planner posts the schedule of a day in your Discord channel when that day closes, and keeps that message up to date. Everyone reads the times in their own time zone. |
| **Link preview** | A shared link shows the event name, a short text and a picture in chat apps such as Discord and WhatsApp. |
| **15 languages** | English, Türkçe, Русский, Українська, Español, Français, Deutsch, Polski, Italiano, Português, Nederlands, العربية (right to left), 简体中文, 繁體中文 and 한국어. A first-time visitor gets the language of their phone when the app has it, otherwise English. The admin pages are English only. |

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

1. **Log in** at `/admin`. The main account is `admin` with the `ADMIN_PASSWORD` (you may leave the
   username empty). Other admins use the username and password they were given; see "Admin accounts"
   below.
2. **Prepare the event.** Under the settings, choose the days players can sign up for, open sign-up and,
   press "Fill in the next event" for the date of Day 1 and the closing time (UTC), or type your own.
   Under "Closing time" you choose between one closing time for all days and a closing time per day,
   a number of hours before the reset of each day.
3. **Share the link** to the site with your kingdom. Players sign up at `/` and can change their
   registration at `/my` until sign-up closes.
4. **Assign.** The planner fills the slots by itself after every sign-up, and confirms them all when
   sign-up closes (both are switches under Settings, "Automatic"). On each day's tab, the grid shows
   how many players can make each slot (bluer = more). Tap a slot to see who can make it, who marked
   it as a favorite, and to assign it by hand. **Lock** the slots you are happy with; locked slots are
   never moved by a later run. With the switches off, click **Assign appointments** to fill the slots
   yourself.
5. **Publish.** Everyone can follow the result at `/schedule`. Locked slots show as "Confirmed", the
   others as "Not final yet". **Copy schedule as text** puts the whole schedule on your clipboard, ready
   to paste into the alliance chat or Discord; **Export CSV** gives you the locked slots per day.
6. **Next KvK.** "Start a new event" begins with an empty list. Players keep using the same links; the
   previous event is kept under "Previous events" until you delete it.

### Admin accounts

- The main account is called `admin`. Its password is the `ADMIN_PASSWORD` variable on the hosting
  platform, and that is also where you change it.
- Under **Admin accounts** on the admin page the main account adds other admins. The app makes up a
  password and shows it **once**; pass it on. The new admin can then choose their own password with
  "Change my password".
- An admin who forgot the password gets a new one from the main account ("New password"). That, and
  "Remove", logs that admin out on every device right away.
- Other admins can do everything except manage the admin accounts and read the audit log. Every admin
  action in the audit log carries the name of the admin who did it.

### VIP players

Press **VIP** next to a player in the sign-up list, or add a Player ID under "VIP players". VIPs are
first in line when the slots are handed out. The label belongs to the player, not to one event:
it stays for the next events until you remove it. Players do not see who is a VIP.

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
2. **Rank.** VIP players come first. Within the VIPs, and within everyone else, registrations are sorted
   from the highest score down.
3. **Assign.** Starting at the top, each player gets a free slot out of the times they ticked: one of
   their favorite times when one is still free, otherwise any of their times. When there is a choice,
   the planner picks the slot the fewest other players asked for.
4. **Protect.** Locked appointments are never moved, even when a VIP or a higher-scoring player signs up
   later.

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
| `ADMIN_PASSWORD` | The password of the main admin account `admin` at `/admin`. Required when hosted. |
| `EVENT_CYCLE_START` | Optional. A date on which an event started, `YYYY-MM-DD`. Default `2026-12-28`. Used to fill in the dates of the next event. |
| `EVENT_CYCLE_DAYS` | Optional. Days between two events. Default `28`. |
| `MIGHTPULSE_API_KEY` | Optional. Enables the player lookup (https://api.mightpulse.com). |
| `DISCORD_WEBHOOK_URL` | Optional. The address of a Discord channel webhook; the schedule is posted in that channel (see "Schedule in Discord"). Treat it as a password. |
| `ADMIN_SESSION_HOURS` | Optional. How long an admin stays logged in and a phone remembers a player. Default 168 (7 days). |
| `ENABLE_SCREENSHOT_UPLOAD` | Optional. `true` lets players add a backpack screenshot for verification. |
| `AUTO_LANGUAGE` | Optional. `false` makes every first-time visitor start in English instead of the language of their phone. |
| `DATABASE_PATH` | Where the SQLite database is stored. Default `data/planner.db`. |
| `PIN_MAX_FAILURES`, `PIN_MAX_FAILURES_PER_VISITOR`, `PIN_MAX_FAILURES_PER_DAY` | Optional. Wrong PIN attempts allowed per player per 15 minutes (5), per visitor per 15 minutes (20) and per player per day (30). |

### Schedule in Discord

The planner can post the schedule in a Discord channel by itself. It uses a channel webhook, so no
bot is needed.

1. In Discord: **Edit Channel → Integrations → Webhooks → New Webhook**. Give it a name and a
   picture if you like, then **Copy Webhook URL**.
2. On the hosting, add the variable `DISCORD_WEBHOOK_URL` with that address and let the app start
   again. Anyone who has the address can post in the channel, so keep it to yourself; the planner
   never shows it on a page or in a log.
3. That is all. The admin page now has a button "Post schedule to Discord" under Actions.

What happens then:

- **When sign-up closes**, the schedule is posted: one message per day that has time slots. With a
  closing time per day, the message of a day is posted when that day closes.
- **When an admin changes a time slot afterwards** (move, confirm, unlock, remove), the same message
  is edited. The channel does not fill up with new messages.
- **"Post schedule to Discord"** does both right away, also before sign-up closes; slots that are
  not confirmed are marked "(not final yet)". A message somebody deleted in Discord is posted again.
- With the date of Day 1 set, each line has the time in UTC and the time where the reader is
  (Discord shows it in everyone's own time zone). Without the date, the times are in UTC only.
- If Discord cannot be reached when sign-up closes, the planner tries again about every ten
  minutes, six times. There is no timer in the app: like the closing itself, this happens at the
  first visit after that moment. After that, use the button.
- A day with very many time slots and long names may not fit in one Discord message; the message
  then ends with how many are left out and a link to the full schedule.
- A new event gets new messages; the messages of the previous event stay in the channel as they are.

---

## Backups

- **Backup:** `./scripts/db_util.sh backup`
- **Restore:** `./scripts/db_util.sh restore backups/planner_backup_TIMESTAMP.db`

On Railway and Azure, see the hosting guides above.

---

## Security

- **Admin login:** `/admin` asks for a username and password and keeps admins logged in with a signed
  session cookie (no secrets in links). Five wrong attempts block further tries from that address for
  15 minutes.
- **Passwords of the other admins and player PINs** are stored as salted hashes, never in readable form,
  and are never written to the logs.
- **Audit log:** sign-ups, changes, PIN resets and admin actions (with the admin's name) are written to
  `logs/audit.log`. Only the main account can read it on the admin page.

---

*Built for the Kingshot community.*
