# Changelog

All notable changes to this copy of the Kingdom Appointment Planner, newest first.

## Version 2.7 (December 2026)

Admins can put a player who did not sign up into a time slot. The database gets one new column
(`added_by` in `submissions`); that happens by itself at the first start.

### Added

- **Add player manually:** tap a time slot in the grid on the admin page. Under the slot details there
  is a new button "+ Add player manually". Enter the Player ID, the name, or both (and the alliance if
  you like) and the player gets that slot, locked right away. It also works when registration has
  closed.
  - With a Player ID the name, alliance and avatar are looked up (when the player lookup is switched
    on). When the lookup is off or finds nothing, enter the name as well.
  - With a name only: if exactly one player of that name is in the event already, it is that player.
    Otherwise the player is stored without a Player ID.
  - A player who signed up for that day already is simply moved to the slot, like "Assign".
  - A slot that is taken asks first; the player who had it goes back to waiting.
- **Label "Added by admin"** in the sign-up list (hover to see which admin), and "No Player ID" for a
  player who was added by name only. You can search the list for "added by admin".

### Good to know

- A player who was added by hand has no score and one possible time: the slot you chose. Change the
  amounts under "Details" if you want the score to count.
- When the player signs up later with the same Player ID, the label goes away and the player chooses
  a PIN as usual. A player who was added by name only and signs up later is there twice: delete the
  one without a Player ID.
- On the schedule page, tapping a player copies the Player ID. For a player without one it copies
  the name. In the CSV export the Player ID column is empty for such a player. Players without a
  Player ID cannot get the VIP label.

## Version 2.6 (December 2026)

A leaderboard for Lola's game. The planner itself is unchanged. The database gets one new table
(`lola_scores`); that happens by itself at the first start.

### Added

- **Leaderboard on the Lola page:** after a round with points you can fill in a name and save the
  score. The page shows the top 10, with your own name lit up. Each name keeps its best score;
  capitals do not matter ("Lola" and "LOLA" are one name). With the same score, whoever had it first
  stays ahead. The name is remembered on the phone for the next round.
- **Admin page:** a new part "Lola leaderboard" under Registration lists every saved score (at most
  100 are kept), with a button to remove one name and a button to empty the whole list. Both are
  written to the audit log.

### Changed

- **No more shooting with the keyboard:** Space and Enter aimed by themselves and could be held down.
  Every shot now has to be aimed with a tap or a click.

### Good to know

- Anyone can type any name, and a browser game counts the score on the player's own device, so a
  determined cheat cannot be ruled out. The server refuses scores the game cannot give (more than 250
  points, or more points than the popped balloons are worth) and takes at most 30 saves per 10 minutes
  from one connection. For the rest: remove what does not belong on the list.

## Version 2.5 (December 2026)

A game on the Lola page. The planner itself is unchanged; no database changes.

### Added

- **Lola's laser cows:** the page at `/lola` is now a small game. Lola shoots laser cows from her
  eyes at the spot you tap or click, and a balloon that is hit bursts into candy fireworks. A round
  takes 45 seconds; balloons come faster towards the end. Small balloons are worth 3 points, gold
  ones 5. The best score is kept on the phone itself.
- It works with a finger, a mouse or the keyboard (Space shoots at the balloon closest to Lola), and
  shows fewer flying bits when the phone asks for less motion. Without JavaScript the page shows
  Lola as before.

## Version 2.4 (December 2026)

The schedule in Discord. Nothing changes until the new variable is set; no database changes.

### Added

- **Schedule in Discord:** with the variable `DISCORD_WEBHOOK_URL` (the address of a channel
  webhook), the planner posts the schedule in that channel when sign-up closes: one message per day
  that has time slots. With a closing time per day, the message of a day is posted when that day
  closes. No bot is needed.
- When an admin changes a time slot afterwards, the same message is edited instead of a new one
  being posted.
- A button "Post schedule to Discord" on the admin page, under Actions, posts or updates the
  messages right away. Slots that are not confirmed are marked "(not final yet)". It also puts back
  a message that was deleted in Discord.
- With the date of Day 1 set, each line shows the time in UTC and the time in the reader's own time
  zone.
- If Discord cannot be reached when sign-up closes, the planner tries again about every ten
  minutes, six times.

### Security

- The webhook address is never shown on a page or written to a log. Only addresses of Discord
  webhooks are accepted. Player names and alliance tags cannot add formatting, links or mentions to
  the message.

## Version 2.3 (December 2026)

A closing time per day. Two new database columns, added automatically at the first start; an
existing event keeps its one closing time.

### Added

- **Closing time per day:** under Settings, "Closing time" now has two choices. "One closing time
  for all days" works as before. With "Each day closes before its own reset", sign-up for a day
  closes a number of hours before the reset of that day, which is 00:00 UTC. You fill in the
  hours once (1 to 168, 24 to start with) and they count for every day; the app counts back from
  the date of Day 1, so that date is needed. Switching between the two keeps what was filled in
  for the other.
- When a day closes, the other days stay open. Players can still sign up for those days and change
  them; the day that closed is no longer on the form, and its sign-ups and time slots stay as they
  are. The form says which day closes next, with the countdown, and each day shows its own closing
  time, also on "My registration".
- **Automatic assignment and confirmation per day:** with a closing time per day, the slots of a
  day are handed out one last time and confirmed when that day closes, and its "Add to calendar"
  button appears. After a sign-up only the days that are still open are handed out again.
- The admin page lists the closing time of each day and marks the days that have closed. A new
  event closes the same way as the event before it.

## Version 2.2 (December 2026)

Time slots are handed out by the app itself, plus three small extras. New settings on the admin page
and one new database column, added automatically at the first start.

### Added

- **Automatic assignment:** after every sign-up or change the time slots are handed out again, so a
  player sees a slot right away instead of after an admin pressed "Assign appointments". The slot is
  marked "Not final yet", with a line that the time can still change. When registration closes, by the
  clock or by an admin, the slots are handed out one last time.
- **Automatic confirmation:** when registration closes, all slots are confirmed. Nobody has to
  remember it, and every player gets the "Add to calendar" button.
- Both are switches under Settings ("Automatic") and both are on. A slot an admin confirmed always
  stays where it is; a slot placed by hand without confirming it can move at the next sign-up. The
  app has no timer: the first visit after the closing time does the work.
- **Add to calendar:** on "My registration" a confirmed time slot gets an "Add to calendar" button. The
  phone opens its own calendar app and shows the slot in the player's time zone, with a reminder 15
  minutes before. The button appears once an admin has filled in "Date of Day 1" under Settings, and
  only for a confirmed slot: a tentative slot can still move, and a calendar would not follow.
- **Dates of the next event:** the event starts on a Monday, every four weeks, so the app works out
  the dates itself. "Start a new event" comes with the date of Day 1 and the closing time filled in,
  and under Settings the button "Fill in the next event" does the same for the current event.
  Registration closes one day before Day 1 at 00:00 UTC, the night from Saturday to Sunday. Both
  dates can still be changed or cleared. If the game ever moves its calendar, set `EVENT_CYCLE_START`
  (a date on which an event started) and `EVENT_CYCLE_DAYS` on the hosting service.
- **Link preview:** a link shared in Discord, WhatsApp and similar apps shows the event name, a short
  text with the closing time, and a picture.
- **Steps slide in:** on the sign-up form the next step slides in from the side it comes from. Phones
  set to "reduce motion" show no movement.

### Changed

- **Progress bar:** moves smoothly again; version 2.1 had switched that off.

### Removed

- **Kingdom number:** the field on the admin page and the label next to the event name are gone; this
  copy serves one kingdom. A number that was filled in stays in the database but is not shown.

## Version 2.1 (December 2026)

A design polish of every page. No new features, no new settings, no database changes. The pages were
reviewed against the [unslop](https://github.com/heydamir/unslop) checklist by Damir Sokolovsky
(CC BY 4.0).

### Fixed

- **Admin page on iPhones:** the "Closes automatically at" date field no longer sticks out of its card.
- **Sign-up form:** the bar with Back and Next is solid, so the form no longer shows through it.
- **Tabs at the top:** a tab is as wide as its text, so "My registration" stays on one line where it
  fits.
- **Admin tables:** the sort arrows are drawn by the page. iPhones showed the old arrow character as a
  blue emoji.
- **Admin settings:** the day checkboxes line up under each other.
- **Step counter:** the form counts one day before any day is ticked ("Step 1 of 4"), so the total no
  longer jumps from 3 to 4 at the second step.
- **Contrast:** example texts in fields and "Free" on the schedule are readable now (at least 4.5 to 1).
- **Keyboard:** the day tabs on the admin page and on the schedule work with the arrow keys, Home and
  End.

### Changed

- **Plain labels:** no more labels in capitals on the admin page ("Alliance" instead of "ALLIANCE",
  "Open" instead of "OPEN").
- **Calmer texts:** no exclamation marks, in all 15 languages. English wording: "Sign-up form", "Your
  details", "Player name", "Player ID (numbers only)", "Send registration", "Found".
- **Corners by size:** cards 16 px, buttons, fields and tabs 10 px, labels and time ranges 6 px. Only
  the progress bar is still fully round.
- **Lighter type:** two weights (500 and 600) instead of three, and nine sizes instead of 25.
- **Even spacing:** every margin, padding and gap is a step of 4 px.
- **Arabic:** more room between lines, and the smallest text is a step larger.
- **Chinese and Korean:** bolder headings, more room between lines, and line breaks that follow the
  script.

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

## Version 1.1 (November 2026)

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
