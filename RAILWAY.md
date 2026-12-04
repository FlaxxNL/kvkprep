# Deploy op Railway (Free plan) zonder dataverlies

Alle data (database, auditlogs en uploads) staat in `/app/data`. Koppel daar één Railway Volume aan,
dan blijft alles bewaard bij elke redeploy.

## Eenmalig instellen

1. **Service**: New Project → Deploy from GitHub repo → kies deze repo. Railway herkent de `Dockerfile` vanzelf.
2. **Volume** (het belangrijkste):
   rechtsklik op de service (of `Ctrl/Cmd + K`) → **Create Volume** → mount path: **`/app/data`**.
3. **Variables** (tab *Variables* van de service):
   | Variabele | Waarde |
   |---|---|
   | `SECRET_KEY` | lange willekeurige tekst (bijv. `python -c "import secrets;print(secrets.token_urlsafe(48))"`) |
   | `ADMIN_PASSWORD` | het wachtwoord waarmee admins inloggen op `/admin`. Kies een lang wachtwoord (minstens 10 tekens). Staat deze variabele er niet, dan geldt de oude `SUPERADMIN_SECRET` als wachtwoord. |
   | `MIGHTPULSE_API_KEY` | optioneel: API-key van https://api.mightpulse.com (inloggen met Discord → Create API key). Vult naam, avatar en alliance automatisch in na het invullen van een Player ID. Zonder key typen spelers hun naam zelf. |
   | `ADMIN_SESSION_HOURS` | optioneel: hoe lang een admin ingelogd blijft en hoe lang een telefoon een speler onthoudt, in uren (standaard `168` = 7 dagen) |

   Zonder `SECRET_KEY` en een admin-wachtwoord start de app op Railway bewust niet.
4. **Domein**: Settings → Networking → **Generate Domain**. De app luistert op Railway's `$PORT` (meestal 8080); de target port van het domein moet daarmee overeenkomen.

## Vaste links

| Link | Voor wie | Wat |
|---|---|---|
| `/` | spelers | inschrijfformulier in stappen (of "inschrijving gesloten") |
| `/my` | spelers | "Mijn inschrijving": bekijken en wijzigen met Speler-ID + pincode |
| `/schedule` | iedereen | het rooster, in UTC of in eigen tijd |
| `/admin` | admins | inloggen en beheren: open/dicht, sluitingstijd, nieuw event starten |

Spelers kiezen bij het inschrijven een pincode van 4 tot 8 cijfers. Daarmee kunnen zij (en alleen zij) hun
inschrijving later bekijken en wijzigen tot de inschrijving sluit. Pincode vergeten? In het beheer staat
"Reset a player's PIN"; daarna kiest de speler op `/my` een nieuwe. Na 5 foute pogingen is een pincode
15 minuten geblokkeerd, na 30 foute pogingen op één dag tot de volgende dag (een reset heft dat op). Welke dagen meedoen stel je in het beheer in bij "Days players can sign up for".

Er is altijd precies één actief event. "Start a new event" in het beheer begint met een lege lijst;
het vorige event blijft bewaard onder "Previous events" tot je het daar zelf verwijdert.

## Controleren

- In de deploy-logs mag **geen** regel `WARNING: no Railway Volume attached` staan.
- Test: schrijf een speler in, klik *Redeploy*, en kijk of de inschrijving er nog is.

## Goed om te weten (Free plan)

- Volume max. 0,5 GB en 1 volume per project: genoeg voor SQLite + logs.
- De service slaapt na 5–10 min zonder verkeer; het eerste verzoek daarna duurt even.
- Bij een redeploy is de app kort offline (Railway koppelt het volume aan één deployment tegelijk).
- Maak af en toe een backup: download `planner.db` met `railway volume files` of `railway ssh`.
