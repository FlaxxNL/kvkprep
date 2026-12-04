# Changelog

All notable changes to this copy of the Kingdom Appointment Planner, newest first.

## Version 2 (December 2026)

A rebuild for one kingdom. Developed on branch `v2` in four steps.

### For players

- **Step-by-step sign-up, built for phones:** who you are, which days you join, then per day your
  resources and time slots, and a final check before sending.
- **My registration (`/my`):** view and change your registration until sign-up closes, with your
  Player ID and a PIN.
- **PIN of 4 to 8 digits** that you choose yourself. Easy combinations are refused: one digit repeated
  (0000), a run up or down (1234, 4321), a repeated or mirrored block (1212, 1221), and digits taken
  from your own Player ID.
- **Favorite times:** out of the times you can be online, mark up to three favorites per day. The
  planner gives you a favorite when one is still free.
- **Times in UTC or in your own time zone,** with one switch on the form and on the schedule.
- **15 languages:** English, Türkçe, Русский, Українська, Español, Français, Deutsch, Polski, Italiano,
  Português, Nederlands, العربية (right to left), 简体中文, 繁體中文 and 한국어. New in this version: Arabic,
  Simplified Chinese, Traditional Chinese and Korean; the other languages are now complete.
- **The language of your phone on a first visit,** when the app has it, otherwise English. The language
  menu always wins.
- **Digits from Arabic and full-width keyboards** are accepted in the Player ID, the PIN and the
  resource fields.
- **Closing time with a countdown,** and a clear "Registration is closed" page.
- **New look** with its own font, readable on small phones (360 px wide).
- The line asking for feedback on Reddit is gone.

### For admins

- **Fixed links that never change:** `/` (sign-up), `/my`, `/schedule` and `/admin`. Old links from
  before the rebuild lead to the new pages.
- **Admin login with a password** instead of a secret link per event. Five wrong attempts block further
  tries from that address for 15 minutes.
- **A login per admin:** the main account `admin` adds other admins, gives them a new password or
  removes them. Other admins can change their own password. Only the main account manages the accounts
  and reads the audit log.
- **Audit log with names:** every admin action carries the name of the admin who did it.
- **Open and close sign-up,** or set a closing time (UTC).
- **Day switches:** turn each prep day on or off for players.
- **Start a new event** with an empty list; previous events are kept until you delete them.
- **VIP players:** give a player a VIP label and they are first in line when slots are handed out. The
  label stays with the player for the next events until you remove it. Players do not see it.
- **Assignment uses favorites:** a free favorite first, otherwise any free time the player ticked.
- **Copy schedule as text,** per day or for all days, ready to paste into the alliance chat or Discord.
- **Reset a player's PIN** from the admin page.
- **Admin pages in the new style:** a tab per day, a grid that shows how many players can make each
  slot, a panel per slot with who can make it (with VIP and favorite marks) and Assign, Lock and Unlock,
  and search and sorting in the sign-up list.

### Security

- Player PINs and the passwords of the other admins are stored as salted hashes, never in readable form,
  and never written to the logs.
- Brakes on wrong PIN attempts: 5 per player per 15 minutes, 20 per visitor per 15 minutes and 30 per
  player per day.
- A brake on player lookups, so the MightPulse API key cannot be used up by one visitor.
- A new password for an admin, or removing an admin, logs that admin out on every device right away.
- The admin pages are never kept in the browser's cache.
- The pages load only their own scripts, styles and fonts. The one exception is Google Analytics, and
  only when `GA_MEASUREMENT_ID` is set.

### Under the hood

- Translations are one JSON file per language in `app/translations/`. A missing text is shown in
  English, and a damaged file only switches off that one language.
- All documentation, admin pages, code comments and file names are in English.
- Outdated files from the original project were removed (old tests, guides, images, unused templates,
  Tailwind).
- New database tables and columns are added automatically at the first start; existing sign-ups are
  kept.

### Good to know when upgrading

- Set `ADMIN_PASSWORD` on the hosting platform before going live.
- **Do not change `SECRET_KEY`:** all PINs and logins would stop working.
- Players who signed up before this version choose a PIN at their first visit to `/my`.
- `AUTO_LANGUAGE=false` (optional) makes every first-time visitor start in English.
- The translations were machine-made. Game terms in particular deserve a check by a native speaker who
  plays the game.

## Version 1 (November 2026)

Changes to the original project, before the rebuild.

- **Railway:** the database, audit log and uploads are kept on a volume, so a deploy no longer wipes
  them. See [RAILWAY.md](RAILWAY.md).
- **Azure:** the app can also run on Azure. See [AZURE.md](AZURE.md).
- **Links use https** behind the hosting platform's proxy.
- **48 slots per day** by default.
- **Day 5:** Construction and Research combined in one day.
- **Player lookup:** with a MightPulse API key the player's name, avatar and alliance are filled in from
  the Player ID.
- **Referrer policy** set to `same-origin`.
