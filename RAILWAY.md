# Deploying on Railway (Free plan) without losing data

All data (database, audit logs and uploads) lives in `/app/data`. Attach one Railway Volume to that
path and everything survives every redeploy.

## One-time setup

1. **Service**: New Project → Deploy from GitHub repo → pick this repository. Railway finds the `Dockerfile` by itself.
2. **Volume** (the important part):
   right-click the service (or press `Ctrl/Cmd + K`) → **Create Volume** → mount path: **`/app/data`**.
3. **Variables** (the *Variables* tab of the service):
   | Variable | Value |
   |---|---|
   | `SECRET_KEY` | a long random text (for example `python -c "import secrets;print(secrets.token_urlsafe(48))"`). **Never change it afterwards**: all player PINs and logins depend on it. |
   | `ADMIN_PASSWORD` | the password of the main admin account `admin` at `/admin`. Pick a long one (at least 10 characters). If this variable is missing, the older `SUPERADMIN_SECRET` is used as the password. |
   | `MIGHTPULSE_API_KEY` | optional: API key from https://api.mightpulse.com (log in with Discord → Create API key). Fills in name, avatar and alliance after a player enters a Player ID. Without a key, players type their name themselves. |
   | `DISCORD_WEBHOOK_URL` | optional: the address of a Discord channel webhook (Discord: Edit Channel → Integrations → Webhooks → Copy Webhook URL). The schedule of a day is then posted in that channel when the day closes. Treat it as a password. See "Schedule in Discord" in the README. |
   | `ADMIN_SESSION_HOURS` | optional: how long an admin stays logged in and how long a phone remembers a player, in hours (default `168` = 7 days). |
   | `AUTO_LANGUAGE` | optional: `false` makes every first-time visitor start in English instead of the language of their phone. |

   Without `SECRET_KEY` and an admin password the app refuses to start on Railway, on purpose.
4. **Domain**: Settings → Networking → **Generate Domain**. The app listens on Railway's `$PORT` (usually 8080); the target port of the domain must be the same.

## Fixed links

| Link | For | What |
|---|---|---|
| `/` | players | the sign-up form, step by step (or "Registration is closed") |
| `/my` | players | "My registration": view and change it with Player ID + PIN |
| `/schedule` | everyone | the schedule, in UTC or in the visitor's own time |
| `/admin` | admins | log in and manage: open/close, closing time, assign the slots, VIP players, admin accounts, start a new event |

Players choose a PIN of 4 to 8 digits when they sign up. With it they (and only they) can view and change
their registration until sign-up closes. Forgot the PIN? The admin page has "Reset a player's PIN"; after
that the player chooses a new one at `/my`. After 5 wrong attempts a PIN is blocked for 15 minutes, after
30 wrong attempts in one day until the next day (a reset lifts the block). Which days take part is set on
the admin page under "Days players can sign up for".

The main account `admin` (password: `ADMIN_PASSWORD`) can give every other admin a login of their own
under "Admin accounts" on the admin page. Those accounts, the VIP labels and all sign-ups are stored in
the database on the volume, so a service without a volume loses them at every deploy.

There is always exactly one active event. "Start a new event" on the admin page begins with an empty
list; the previous event is kept under "Previous events" until you delete it there yourself.

## Languages

The player pages are available in 15 languages (menu at the top right). A first-time visitor gets the
language of their phone when the app has it, otherwise English; the admin pages are English only. Every language is one file in `app/translations/`. To correct a text, edit
the part after the colon in that language's file on GitHub and commit; Railway redeploys by itself.

## Check

- The deploy logs must **not** contain a line `WARNING: no Railway Volume attached`.
- Test: sign up a player, click *Redeploy*, and see whether the registration is still there.

## Good to know (Free plan)

- Volume: at most 0.5 GB and 1 volume per project, which is plenty for SQLite and the logs.
- The service sleeps after 5–10 minutes without traffic; the first request after that takes a moment.
- During a redeploy the app is offline briefly (Railway attaches the volume to one deployment at a time).
- Make a backup now and then: download `planner.db` with `railway volume files` or `railway ssh`.
