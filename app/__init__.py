import csv
import functools
import hashlib
import hmac
import io
import json
import logging
import mimetypes
import os
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from logging.handlers import RotatingFileHandler
from flask_babel import Babel

from flask import (
    Flask,
    Response,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    send_from_directory,
    session,
    url_for,
)
from flask_wtf.csrf import CSRFProtect
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.utils import secure_filename

from config import Config

from . import database, logic, player_lookup, ratelimit
from .logic import (
    format_minutes,
    get_ordered_active_days,
    research_day_number,
)

# Ensure .js files are served with the correct MIME type
mimetypes.add_type("application/javascript", ".js")


def validate_safe_url(url: str | None) -> str | None:
    """Ensure URL uses only safe HTTP(S) or static relative schemes."""
    if not url or not isinstance(url, str):
        return None
    cleaned = url.strip()
    if cleaned.startswith(("http://", "https://", "/static/")):
        return cleaned
    return None


def generate_slot_labels(slot_count=49):
    labels = []
    for i in range(slot_count):
        if slot_count == 48:
            start_total_minutes = i * 30
        else:
            start_total_minutes = (i * 30) - 15

        if start_total_minutes < 0:
            start_total_minutes += 24 * 60

        start_hour = start_total_minutes // 60
        start_min = start_total_minutes % 60

        end_total_minutes = start_total_minutes + 30
        end_hour = (end_total_minutes // 60) % 24
        end_min = end_total_minutes % 60

        labels.append(
            f"{start_hour:02d}:{start_min:02d}-\u200b{end_hour:02d}:{end_min:02d}"
        )
    return labels


def create_app():
    app = Flask(__name__)
    app.config.from_object(Config)

    # Railway and Azure App Service terminate HTTPS at their proxy and forward
    # plain HTTP. Trust the proxy's X-Forwarded-Proto/Host so generated links
    # (player, admin and schedule URLs) use https:// instead of http://.
    app.wsgi_app = ProxyFix(app.wsgi_app, x_proto=1, x_host=1)

    # On Railway / Azure App Service the app is publicly reachable: refuse to
    # start with the built-in development secrets, which are in the source code.
    hosted = os.environ.get("RAILWAY_ENVIRONMENT") or os.environ.get("WEBSITE_SITE_NAME")
    if hosted and not (
        os.environ.get("SECRET_KEY")
        and (os.environ.get("ADMIN_PASSWORD") or os.environ.get("SUPERADMIN_SECRET"))
    ):
        raise RuntimeError(
            "SECRET_KEY and ADMIN_PASSWORD must be set as environment variables."
        )
    if hosted and len(Config.ADMIN_PASSWORD) < 10:
        print("WARNING: ADMIN_PASSWORD is shorter than 10 characters; choose a longer one.")
    # How long an admin stays logged in on a device
    app.permanent_session_lifetime = timedelta(hours=Config.ADMIN_SESSION_HOURS)
    babel = Babel(app)
    CSRFProtect(app)
    database.init_app(app)

    # ------------------------------------------------------------------
    # Single-kingdom helpers: there is always exactly one active event.
    # ------------------------------------------------------------------

    def utcnow():
        return datetime.now(timezone.utc).replace(tzinfo=None)

    def parse_closes_at(value):
        """Closing time is stored as UTC text 'YYYY-MM-DDTHH:MM'."""
        try:
            return datetime.strptime(str(value)[:16], "%Y-%m-%dT%H:%M")
        except (TypeError, ValueError):
            return None

    def get_active_event(db):
        db.row_factory = sqlite3.Row
        uid = database.get_setting(db, "active_event_uid")
        event = None
        if uid:
            event = db.execute("SELECT * FROM events WHERE uid = ?", (uid,)).fetchone()
        if event is None:
            uid = database.ensure_active_event(db)
            event = db.execute("SELECT * FROM events WHERE uid = ?", (uid,)).fetchone()
        return event

    def registration_open(event):
        """Open unless switched off by an admin or past the closing time."""
        if event["is_open"] == 0:
            return False
        closes = parse_closes_at(event["closes_at"]) if event["closes_at"] else None
        return closes is None or utcnow() < closes

    def event_view(event):
        """The event as a plain dict for the templates."""
        closes = parse_closes_at(event["closes_at"]) if event["closes_at"] else None
        return {
            "uid": event["uid"],
            "name": event["name"],
            "active_days": json.loads(event["active_days"]),
            "server_id": event["server_id"],
            "slot_count": event["slot_count"] or 49,
            "switched_on": event["is_open"] != 0,
            "is_open": registration_open(event),
            "closes_at": closes.strftime("%Y-%m-%dT%H:%M") if closes else None,
        }

    # ------------------------------------------------------------------
    # Admin login: one shared password, kept in a signed session cookie.
    # ------------------------------------------------------------------

    def client_ip():
        """The visitor's IP address, used for the brakes on logins and lookups."""
        if os.environ.get("RAILWAY_ENVIRONMENT"):
            # Railway's edge overwrites X-Real-IP with the address it sees. The
            # last X-Forwarded-For hop can be one of Railway's own proxies, which
            # would make every visitor look like the same address.
            real_ip = (request.headers.get("X-Real-IP") or "").strip()
            if real_ip:
                return real_ip[:64]
        return request.remote_addr or "unknown"

    def admin_fingerprint():
        # Changes when the password or SECRET_KEY changes, which logs everyone out.
        raw = f"{app.config.get('SECRET_KEY')}|{Config.ADMIN_PASSWORD}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]

    def is_admin():
        token = session.get("admin")
        return bool(token) and hmac.compare_digest(str(token), admin_fingerprint())

    def admin_required(view):
        """Require a logged-in admin and hand the active event's uid to the view."""

        @functools.wraps(view)
        def wrapped(**kwargs):
            if not is_admin():
                return redirect(url_for("admin_login"))
            event = get_active_event(database.get_db())
            return view(event_uid=event["uid"], **kwargs)

        return wrapped

    def mightpulse_budget(db, cost=1):
        """Reserve `cost` MightPulse requests; False when our own brake says no."""
        if not ratelimit.hit(db, "mp-min", Config.MIGHTPULSE_MAX_PER_MINUTE, 60, cost):
            return False
        return ratelimit.hit(db, "mp-day", Config.MIGHTPULSE_MAX_PER_DAY, 86400, cost)

    SUPPORTED_LANGUAGES = {
        "en": "English",
        "tr": "Türkçe",
        "ru": "Русский",
        "uk": "Українська",
        "es": "Español",
        "fr": "Français",
        "de": "Deutsch",
        "pl": "Polski",
        "it": "Italiano",
        "pt": "Português",
        "nl": "Nederlands",
    }

    TRANSLATIONS = {
        "en": {
            "title": "Kingshot KvK Prep",
            "tagline": "Prepare your kingdom. Dominate KvK.",
            "welcome": "Welcome",
            "intro1": "This tool helps Kingshot players and alliance leadership prepare for Kingdom vs Kingdom.",
            "intro2": "Players can submit their available resources and speedups, allowing leadership to better coordinate and prepare for KvK.",
            "how_it_works": "How does it work?",
            "step1_title": "Your leadership creates an event",
            "step1_text": "Your alliance leadership creates a KvK event and shares the link with the players.",
            "step2_title": "Players submit their information",
            "step2_text": "Enter your player information, resources and available speedups.",
            "step3_title": "Leadership coordinates KvK",
            "step3_text": "Leadership can use the collected information to coordinate the alliance during KvK.",
            "guide": "Read the full User Guide & Tutorial →",
            "language": "Language",
            "more_languages": "More languages coming soon.",
            "github": "GitHub",
            "pf_title": "Submit for",
            "pf_heading": "Submission Form",
            "pf_kingdom": "Kingdom",
            "pf_your_info": "Your Information",
            "pf_player_id": "Player ID (Numeric)",
            "pf_player_id_ph": "e.g. 12345678",
            "pf_player_name": "Player Name",
            "pf_player_name_ph": "e.g. KingArthur",
            "pf_alliance": "Alliance",
            "pf_alliance_ph": "e.g. KVK",
            "pf_screenshot": "Backpack Screenshot (Optional)",
            "pf_screenshot_help": "Upload a screenshot of your backpack to help verify your resources.",
            "pf_day": "Day",
            "pf_day_construction": "Day 1: Construction",
            "pf_day_training": "Day 4: Troop Training",
            "pf_day_help": "Enter resources and select all feasible time slots. More slots give the system more flexibility to match you.",
            "pf_speedups": "Speedups",
            "pf_days": "Days",
            "pf_hours": "Hours",
            "pf_minutes": "Minutes",
            "pf_truegold": "TrueGold",
            "pf_tempered_truegold": "Tempered TrueGold",
            "pf_truegold_dust": "TrueGold Dust",
            "pf_submit": "Submit All Entries",
            "pf_construction": "Construction",
            "pf_training": "Training",
            "pf_research": "Research",
            "pf_err_player_id": "Player ID must be numeric.",
            "pf_err_player_name": "Please enter a valid Player Name.",
            "pf_err_no_day": "Please enter resource data for at least one event day.",
            "pf_err_no_slots": "You must select at least one time slot for: ",
            "pf_optional": "optional",
            "pf_combo_help": "Construction and research run together on day 5. Your construction and research resources from above are added up. Select time slots only if you want to join day 5.",
            "pf_err_combo_no_resources": "You selected day 5 time slots, but entered no construction or research resources.",
            "pf_fetching": "Looking up…",
            "pf_found": "Success!",
            "pf_not_found": "Not found, enter your name yourself",
            "pf_lookup_unavailable": "Lookup unavailable",
            "reg_closes": "Registration closes",
            "reg_your_time": "your time",
            "reg_time_left": "left",
            "view_schedule": "View the schedule",
            "closed_title": "Registration is closed",
            "closed_text": "Sign-ups for this event are closed. You can still view the schedule.",
            "submitted_title": "Your registration has been received!",
            "submitted_thanks": "Thank you",
            "submitted_days": "You signed up for:",
            "submitted_change": "Made a mistake? Fill in the form again: your new entry replaces the old one.",
            "submitted_change_btn": "Change my registration",
        },

        "tr": {
            "title": "Kingshot KvK Hazırlığı",
            "tagline": "Krallığını hazırla. KvK'ya hükmet.",
            "welcome": "Hoş Geldiniz",
            "intro1": "Bu araç, Kingshot oyuncularının ve ittifak liderlerinin Krallıklar Arası Savaş'a hazırlanmasına yardımcı olur.",
            "intro2": "Oyuncular sahip oldukları kaynakları ve hızlandırmaları göndererek liderliğin KvK için daha iyi koordinasyon ve hazırlık yapmasını sağlar.",
            "how_it_works": "Nasıl çalışır?",
            "step1_title": "Liderliğiniz bir etkinlik oluşturur",
            "step1_text": "İttifak liderliğiniz bir KvK etkinliği oluşturur ve bağlantıyı oyuncularla paylaşır.",
            "step2_title": "Oyuncular bilgilerini gönderir",
            "step2_text": "Oyuncu bilgilerinizi, kaynaklarınızı ve mevcut hızlandırmalarınızı girin.",
            "step3_title": "Liderlik KvK'yı koordine eder",
            "step3_text": "Liderlik, toplanan bilgileri kullanarak KvK sırasında ittifakı koordine edebilir.",
            "guide": "Kullanım Kılavuzu ve Eğitimin tamamını okuyun →",
            "language": "Dil",
            "more_languages": "Daha fazla dil yakında eklenecek.",
            "github": "GitHub",
            "pf_title": "Katılım:",
            "pf_heading": "Katılım Formu",
            "pf_kingdom": "Krallık",
            "pf_your_info": "Bilgileriniz",
            "pf_player_id": "Oyuncu ID (Sayısal)",
            "pf_player_id_ph": "örn. 12345678",
            "pf_player_name": "Oyuncu Adı",
            "pf_player_name_ph": "örn. KingArthur",
            "pf_alliance": "İttifak",
            "pf_alliance_ph": "örn. KVK",
            "pf_screenshot": "Çanta Ekran Görüntüsü (Opsiyonel)",
            "pf_screenshot_help": "Kaynaklarınızın doğrulanmasına yardımcı olmak için çantanızın ekran görüntüsünü yükleyin.",
            "pf_day": "Gün",
            "pf_day_construction": "1. Gün: İnşaat",
            "pf_day_training": "4. Gün: Asker Eğitimi",
            "pf_day_help": "Kaynaklarınızı girin ve uygun olan tüm zaman aralıklarını seçin. Daha fazla aralık seçmek eşleştirme esnekliğini artırır.",
            "pf_speedups": "Hızlandırmalar",
            "pf_days": "Gün",
            "pf_hours": "Saat",
            "pf_minutes": "Dakika",
            "pf_truegold": "TrueGold",
            "pf_tempered_truegold": "Tempered TrueGold",
            "pf_truegold_dust": "TrueGold Tozu",
            "pf_submit": "Tümünü Gönder",
            "pf_construction": "İnşaat",
            "pf_training": "Eğitim",
            "pf_research": "Araştırma",
            "pf_err_player_id": "Oyuncu ID sayısal olmalıdır.",
            "pf_err_player_name": "Lütfen geçerli bir oyuncu adı girin.",
            "pf_err_no_day": "Lütfen en az bir etkinlik günü için kaynak bilgisi girin.",
            "pf_err_no_slots": "Şu gün için en az bir zaman aralığı seçmelisiniz: ",
        },

        "ru": {
            "title": "Подготовка к KvK в Kingshot",
            "tagline": "Подготовьте своё королевство. Победите в KvK.",
            "welcome": "Добро пожаловать",
            "intro1": "Этот инструмент помогает игрокам Kingshot и руководству альянса подготовиться к войне королевств.",
            "intro2": "Игроки могут указать доступные ресурсы и ускорения, чтобы руководство могло лучше координировать подготовку к KvK.",
            "how_it_works": "Как это работает?",
            "step1_title": "Руководство создаёт событие",
            "step1_text": "Руководство вашего альянса создаёт событие KvK и отправляет ссылку игрокам.",
            "step2_title": "Игроки отправляют информацию",
            "step2_text": "Укажите информацию об игроке, ресурсы и доступные ускорения.",
            "step3_title": "Руководство координирует KvK",
            "step3_text": "Руководство использует собранную информацию для координации альянса во время KvK.",
            "guide": "Открыть полное руководство и инструкцию →",
            "language": "Язык",
            "more_languages": "Скоро появятся новые языки.",
            "github": "GitHub",
            "pf_title": "Заявка на",
            "pf_heading": "Форма заявки",
            "pf_kingdom": "Королевство",
            "pf_your_info": "Ваши данные",
            "pf_player_id": "ID игрока (число)",
            "pf_player_id_ph": "напр. 12345678",
            "pf_player_name": "Имя игрока",
            "pf_player_name_ph": "напр. KingArthur",
            "pf_alliance": "Альянс",
            "pf_alliance_ph": "напр. KVK",
            "pf_screenshot": "Скриншот рюкзака (необязательно)",
            "pf_screenshot_help": "Загрузите скриншот рюкзака, чтобы подтвердить ваши ресурсы.",
            "pf_day": "День",
            "pf_day_construction": "День 1: Строительство",
            "pf_day_training": "День 4: Обучение войск",
            "pf_day_help": "Укажите ресурсы и выберите все подходящие временные слоты. Чем больше слотов, тем проще вас распределить.",
            "pf_speedups": "Ускорения",
            "pf_days": "Дни",
            "pf_hours": "Часы",
            "pf_minutes": "Минуты",
            "pf_truegold": "TrueGold",
            "pf_tempered_truegold": "Tempered TrueGold",
            "pf_truegold_dust": "Пыль TrueGold",
            "pf_submit": "Отправить всё",
            "pf_construction": "Строительство",
            "pf_training": "Обучение",
            "pf_research": "Исследование",
            "pf_err_player_id": "ID игрока должен быть числом.",
            "pf_err_player_name": "Введите корректное имя игрока.",
            "pf_err_no_day": "Укажите ресурсы хотя бы для одного дня события.",
            "pf_err_no_slots": "Выберите хотя бы один слот для: ",
        },

        "nl": {
            "title": "Kingshot KvK Voorbereiding",
            "tagline": "Bereid je koninkrijk voor. Beheers KvK.",
            "welcome": "Welkom",
            "intro1": "Deze tool helpt Kingshot-spelers en alliantie-leiders zich voor te bereiden op Kingdom vs Kingdom.",
            "intro2": "Spelers kunnen hun beschikbare grondstoffen en speedups doorgeven, zodat de leiding de KvK beter kan coördineren en voorbereiden.",
            "how_it_works": "Hoe werkt het?",
            "step1_title": "Jullie leiding maakt een event aan",
            "step1_text": "De leiding van je alliantie maakt een KvK-event aan en deelt de link met de spelers.",
            "step2_title": "Spelers geven hun informatie door",
            "step2_text": "Vul je spelersinformatie, grondstoffen en beschikbare speedups in.",
            "step3_title": "De leiding coördineert KvK",
            "step3_text": "De leiding kan de verzamelde informatie gebruiken om de alliantie tijdens KvK te coördineren.",
            "guide": "Bekijk de volledige gebruikershandleiding en tutorial →",
            "language": "Taal",
            "more_languages": "Meer talen volgen binnenkort.",
            "github": "GitHub",
            "pf_title": "Inschrijven voor",
            "pf_heading": "Inschrijfformulier",
            "pf_kingdom": "Kingdom",
            "pf_your_info": "Jouw gegevens",
            "pf_player_id": "Speler-ID (numeriek)",
            "pf_player_id_ph": "bijv. 12345678",
            "pf_player_name": "Spelersnaam",
            "pf_player_name_ph": "bijv. KingArthur",
            "pf_fetching": "Opzoeken…",
            "pf_found": "Gevonden!",
            "pf_not_found": "Niet gevonden, vul je naam zelf in",
            "pf_lookup_unavailable": "Opzoeken niet beschikbaar",
            "reg_closes": "Inschrijving sluit",
            "reg_your_time": "jouw tijd",
            "reg_time_left": "te gaan",
            "view_schedule": "Bekijk het rooster",
            "closed_title": "Inschrijving is gesloten",
            "closed_text": "Inschrijven voor dit event kan niet meer. Je kunt het rooster nog wel bekijken.",
            "submitted_title": "Je inschrijving is ontvangen!",
            "submitted_thanks": "Bedankt",
            "submitted_days": "Je hebt je ingeschreven voor:",
            "submitted_change": "Foutje gemaakt? Vul het formulier opnieuw in: je nieuwe inschrijving vervangt de oude.",
            "submitted_change_btn": "Inschrijving wijzigen",
            "pf_alliance": "Alliantie",
            "pf_alliance_ph": "bijv. KVK",
            "pf_screenshot": "Screenshot rugzak (optioneel)",
            "pf_screenshot_help": "Upload een screenshot van je rugzak zodat je grondstoffen geverifieerd kunnen worden.",
            "pf_day": "Dag",
            "pf_day_construction": "Dag 1: Bouwen",
            "pf_day_training": "Dag 4: Troepentraining",
            "pf_day_help": "Vul je grondstoffen in en selecteer alle tijdsloten die je kunt. Hoe meer sloten, hoe makkelijker we je kunnen inplannen.",
            "pf_speedups": "Speedups",
            "pf_days": "Dagen",
            "pf_hours": "Uren",
            "pf_minutes": "Minuten",
            "pf_truegold": "TrueGold",
            "pf_tempered_truegold": "Tempered TrueGold",
            "pf_truegold_dust": "TrueGold Dust",
            "pf_submit": "Alles versturen",
            "pf_construction": "Bouwen",
            "pf_training": "Training",
            "pf_research": "Research",
            "pf_err_player_id": "Speler-ID moet numeriek zijn.",
            "pf_err_player_name": "Vul een geldige spelersnaam in.",
            "pf_err_no_day": "Vul voor minstens één eventdag grondstoffen in.",
            "pf_err_no_slots": "Je moet minstens één tijdslot kiezen voor: ",
        },

        "de": {
            "title": "Kingshot KvK Vorbereitung",
            "tagline": "Bereitet euer Königreich vor. Bezwingt KvK.",
            "welcome": "Willkommen",
            "intro1": "Dieses Tool hilft Kingshot-Spielern und der Allianzleitung bei der Vorbereitung auf Kingdom vs Kingdom.",
            "intro2": "Spieler können ihre verfügbaren Ressourcen und Beschleuniger angeben, damit die Leitung KvK besser koordinieren und vorbereiten kann.",
            "how_it_works": "Wie funktioniert es?",
            "step1_title": "Eure Leitung erstellt ein Event",
            "step1_text": "Die Allianzleitung erstellt ein KvK-Event und teilt den Link mit den Spielern.",
            "step2_title": "Spieler übermitteln ihre Informationen",
            "step2_text": "Gebt eure Spielerinformationen, Ressourcen und verfügbaren Beschleuniger ein.",
            "step3_title": "Die Leitung koordiniert KvK",
            "step3_text": "Die Leitung kann die gesammelten Informationen nutzen, um die Allianz während KvK zu koordinieren.",
            "guide": "Vollständige Anleitung und Tutorial lesen →",
            "language": "Sprache",
            "more_languages": "Weitere Sprachen folgen bald.",
            "github": "GitHub",
            "pf_title": "Anmeldung für",
            "pf_heading": "Anmeldeformular",
            "pf_kingdom": "Königreich",
            "pf_your_info": "Deine Angaben",
            "pf_player_id": "Spieler-ID (numerisch)",
            "pf_player_id_ph": "z. B. 12345678",
            "pf_player_name": "Spielername",
            "pf_player_name_ph": "z. B. KingArthur",
            "pf_alliance": "Allianz",
            "pf_alliance_ph": "z. B. KVK",
            "pf_screenshot": "Screenshot des Rucksacks (optional)",
            "pf_screenshot_help": "Lade einen Screenshot deines Rucksacks hoch, damit deine Ressourcen überprüft werden können.",
            "pf_day": "Tag",
            "pf_day_construction": "Tag 1: Bau",
            "pf_day_training": "Tag 4: Truppenausbildung",
            "pf_day_help": "Gib deine Ressourcen ein und wähle alle möglichen Zeitfenster aus. Je mehr Zeitfenster, desto einfacher lässt du dich einplanen.",
            "pf_speedups": "Beschleuniger",
            "pf_days": "Tage",
            "pf_hours": "Stunden",
            "pf_minutes": "Minuten",
            "pf_truegold": "TrueGold",
            "pf_tempered_truegold": "Tempered TrueGold",
            "pf_truegold_dust": "TrueGold-Staub",
            "pf_submit": "Alles absenden",
            "pf_construction": "Bau",
            "pf_training": "Ausbildung",
            "pf_research": "Forschung",
            "pf_err_player_id": "Die Spieler-ID muss numerisch sein.",
            "pf_err_player_name": "Bitte gib einen gültigen Spielernamen ein.",
            "pf_err_no_day": "Bitte gib für mindestens einen Event-Tag Ressourcen an.",
            "pf_err_no_slots": "Du musst mindestens ein Zeitfenster auswählen für: ",
        },

        "fr": {
            "title": "Préparation KvK Kingshot",
            "tagline": "Préparez votre royaume. Dominez le KvK.",
            "welcome": "Bienvenue",
            "intro1": "Cet outil aide les joueurs de Kingshot et les dirigeants d'alliance à se préparer pour Kingdom vs Kingdom.",
            "intro2": "Les joueurs peuvent indiquer leurs ressources et accélérations disponibles afin que les dirigeants puissent mieux coordonner la préparation au KvK.",
            "how_it_works": "Comment ça marche ?",
            "step1_title": "Votre direction crée un événement",
            "step1_text": "La direction de votre alliance crée un événement KvK et partage le lien avec les joueurs.",
            "step2_title": "Les joueurs envoient leurs informations",
            "step2_text": "Saisissez vos informations de joueur, vos ressources et vos accélérations disponibles.",
            "step3_title": "La direction coordonne le KvK",
            "step3_text": "La direction peut utiliser les informations recueillies pour coordonner l'alliance pendant le KvK.",
            "guide": "Lire le guide et tutoriel complet →",
            "language": "Langue",
            "more_languages": "D'autres langues seront bientôt disponibles.",
            "github": "GitHub",
            "pf_title": "Inscription pour",
            "pf_heading": "Formulaire d'inscription",
            "pf_kingdom": "Royaume",
            "pf_your_info": "Vos informations",
            "pf_player_id": "ID joueur (numérique)",
            "pf_player_id_ph": "ex. 12345678",
            "pf_player_name": "Nom du joueur",
            "pf_player_name_ph": "ex. KingArthur",
            "pf_alliance": "Alliance",
            "pf_alliance_ph": "ex. KVK",
            "pf_screenshot": "Capture du sac à dos (facultatif)",
            "pf_screenshot_help": "Téléversez une capture de votre sac à dos pour aider à vérifier vos ressources.",
            "pf_day": "Jour",
            "pf_day_construction": "Jour 1 : Construction",
            "pf_day_training": "Jour 4 : Entraînement des troupes",
            "pf_day_help": "Saisissez vos ressources et sélectionnez tous les créneaux possibles. Plus vous en sélectionnez, plus il est facile de vous placer.",
            "pf_speedups": "Accélérations",
            "pf_days": "Jours",
            "pf_hours": "Heures",
            "pf_minutes": "Minutes",
            "pf_truegold": "TrueGold",
            "pf_tempered_truegold": "Tempered TrueGold",
            "pf_truegold_dust": "Poussière de TrueGold",
            "pf_submit": "Tout envoyer",
            "pf_construction": "Construction",
            "pf_training": "Entraînement",
            "pf_research": "Recherche",
            "pf_err_player_id": "L'ID joueur doit être numérique.",
            "pf_err_player_name": "Veuillez saisir un nom de joueur valide.",
            "pf_err_no_day": "Veuillez saisir des ressources pour au moins un jour de l'événement.",
            "pf_err_no_slots": "Vous devez sélectionner au moins un créneau pour : ",
        },

        "es": {
            "title": "Preparación KvK de Kingshot",
            "tagline": "Prepara tu reino. Domina el KvK.",
            "welcome": "Bienvenido",
            "intro1": "Esta herramienta ayuda a los jugadores de Kingshot y a los líderes de alianza a prepararse para Kingdom vs Kingdom.",
            "intro2": "Los jugadores pueden indicar sus recursos y aceleradores disponibles para que los líderes puedan coordinar mejor la preparación del KvK.",
            "how_it_works": "¿Cómo funciona?",
            "step1_title": "El liderazgo crea un evento",
            "step1_text": "El liderazgo de tu alianza crea un evento de KvK y comparte el enlace con los jugadores.",
            "step2_title": "Los jugadores envían su información",
            "step2_text": "Introduce tu información de jugador, recursos y aceleradores disponibles.",
            "step3_title": "El liderazgo coordina el KvK",
            "step3_text": "El liderazgo puede utilizar la información recopilada para coordinar la alianza durante el KvK.",
            "guide": "Leer la guía y tutorial completos →",
            "language": "Idioma",
            "more_languages": "Próximamente habrá más idiomas.",
            "github": "GitHub",
            "pf_title": "Inscripción para",
            "pf_heading": "Formulario de inscripción",
            "pf_kingdom": "Reino",
            "pf_your_info": "Tus datos",
            "pf_player_id": "ID de jugador (numérico)",
            "pf_player_id_ph": "p. ej. 12345678",
            "pf_player_name": "Nombre de jugador",
            "pf_player_name_ph": "p. ej. KingArthur",
            "pf_alliance": "Alianza",
            "pf_alliance_ph": "p. ej. KVK",
            "pf_screenshot": "Captura de la mochila (opcional)",
            "pf_screenshot_help": "Sube una captura de tu mochila para ayudar a verificar tus recursos.",
            "pf_day": "Día",
            "pf_day_construction": "Día 1: Construcción",
            "pf_day_training": "Día 4: Entrenamiento de tropas",
            "pf_day_help": "Introduce tus recursos y selecciona todas las franjas horarias posibles. Cuantas más franjas, más fácil será asignarte.",
            "pf_speedups": "Aceleradores",
            "pf_days": "Días",
            "pf_hours": "Horas",
            "pf_minutes": "Minutos",
            "pf_truegold": "TrueGold",
            "pf_tempered_truegold": "Tempered TrueGold",
            "pf_truegold_dust": "Polvo de TrueGold",
            "pf_submit": "Enviar todo",
            "pf_construction": "Construcción",
            "pf_training": "Entrenamiento",
            "pf_research": "Investigación",
            "pf_err_player_id": "El ID de jugador debe ser numérico.",
            "pf_err_player_name": "Introduce un nombre de jugador válido.",
            "pf_err_no_day": "Introduce recursos para al menos un día del evento.",
            "pf_err_no_slots": "Debes seleccionar al menos una franja horaria para: ",
        },

        "pl": {
            "title": "Przygotowanie KvK Kingshot",
            "tagline": "Przygotuj swoje królestwo. Zdominuj KvK.",
            "welcome": "Witamy",
            "intro1": "To narzędzie pomaga graczom Kingshot i liderom sojuszu przygotować się do Kingdom vs Kingdom.",
            "intro2": "Gracze mogą podać dostępne zasoby i przyspieszenia, aby liderzy mogli lepiej koordynować przygotowania do KvK.",
            "how_it_works": "Jak to działa?",
            "step1_title": "Liderzy tworzą wydarzenie",
            "step1_text": "Liderzy twojego sojuszu tworzą wydarzenie KvK i udostępniają link graczom.",
            "step2_title": "Gracze przesyłają informacje",
            "step2_text": "Podaj informacje o graczu, zasoby i dostępne przyspieszenia.",
            "step3_title": "Liderzy koordynują KvK",
            "step3_text": "Liderzy mogą wykorzystać zebrane informacje do koordynowania sojuszu podczas KvK.",
            "guide": "Przeczytaj pełny przewodnik i samouczek →",
            "language": "Język",
            "more_languages": "Wkrótce pojawią się kolejne języki.",
            "github": "GitHub",
            "pf_title": "Zgłoszenie na",
            "pf_heading": "Formularz zgłoszeniowy",
            "pf_kingdom": "Królestwo",
            "pf_your_info": "Twoje dane",
            "pf_player_id": "ID gracza (liczbowe)",
            "pf_player_id_ph": "np. 12345678",
            "pf_player_name": "Nazwa gracza",
            "pf_player_name_ph": "np. KingArthur",
            "pf_alliance": "Sojusz",
            "pf_alliance_ph": "np. KVK",
            "pf_screenshot": "Zrzut ekranu plecaka (opcjonalnie)",
            "pf_screenshot_help": "Prześlij zrzut ekranu swojego plecaka, aby potwierdzić posiadane zasoby.",
            "pf_day": "Dzień",
            "pf_day_construction": "Dzień 1: Budowa",
            "pf_day_training": "Dzień 4: Szkolenie wojsk",
            "pf_day_help": "Podaj swoje zasoby i wybierz wszystkie możliwe przedziały czasowe. Im więcej przedziałów, tym łatwiej cię przydzielić.",
            "pf_speedups": "Przyspieszenia",
            "pf_days": "Dni",
            "pf_hours": "Godziny",
            "pf_minutes": "Minuty",
            "pf_truegold": "TrueGold",
            "pf_tempered_truegold": "Tempered TrueGold",
            "pf_truegold_dust": "Pył TrueGold",
            "pf_submit": "Wyślij wszystko",
            "pf_construction": "Budowa",
            "pf_training": "Szkolenie",
            "pf_research": "Badania",
            "pf_err_player_id": "ID gracza musi być liczbą.",
            "pf_err_player_name": "Podaj prawidłową nazwę gracza.",
            "pf_err_no_day": "Podaj zasoby dla co najmniej jednego dnia wydarzenia.",
            "pf_err_no_slots": "Musisz wybrać co najmniej jeden przedział czasowy dla: ",
        },

        "it": {
            "title": "Preparazione KvK di Kingshot",
            "tagline": "Prepara il tuo regno. Domina il KvK.",
            "welcome": "Benvenuto",
            "intro1": "Questo strumento aiuta i giocatori di Kingshot e i leader dell'alleanza a prepararsi per Kingdom vs Kingdom.",
            "intro2": "I giocatori possono indicare le risorse e gli acceleratori disponibili, permettendo ai leader di coordinare meglio la preparazione al KvK.",
            "how_it_works": "Come funziona?",
            "step1_title": "La leadership crea un evento",
            "step1_text": "La leadership della tua alleanza crea un evento KvK e condivide il link con i giocatori.",
            "step2_title": "I giocatori inviano le informazioni",
            "step2_text": "Inserisci le informazioni del giocatore, le risorse e gli acceleratori disponibili.",
            "step3_title": "La leadership coordina il KvK",
            "step3_text": "La leadership può utilizzare le informazioni raccolte per coordinare l'alleanza durante il KvK.",
            "guide": "Leggi la guida e il tutorial completi →",
            "language": "Lingua",
            "more_languages": "Presto saranno disponibili altre lingue.",
            "github": "GitHub",
            "pf_title": "Iscrizione per",
            "pf_heading": "Modulo di iscrizione",
            "pf_kingdom": "Regno",
            "pf_your_info": "I tuoi dati",
            "pf_player_id": "ID giocatore (numerico)",
            "pf_player_id_ph": "es. 12345678",
            "pf_player_name": "Nome giocatore",
            "pf_player_name_ph": "es. KingArthur",
            "pf_alliance": "Alleanza",
            "pf_alliance_ph": "es. KVK",
            "pf_screenshot": "Screenshot dello zaino (facoltativo)",
            "pf_screenshot_help": "Carica uno screenshot del tuo zaino per aiutare a verificare le tue risorse.",
            "pf_day": "Giorno",
            "pf_day_construction": "Giorno 1: Costruzione",
            "pf_day_training": "Giorno 4: Addestramento truppe",
            "pf_day_help": "Inserisci le tue risorse e seleziona tutte le fasce orarie possibili. Più fasce selezioni, più sarà facile assegnarti.",
            "pf_speedups": "Acceleratori",
            "pf_days": "Giorni",
            "pf_hours": "Ore",
            "pf_minutes": "Minuti",
            "pf_truegold": "TrueGold",
            "pf_tempered_truegold": "Tempered TrueGold",
            "pf_truegold_dust": "Polvere di TrueGold",
            "pf_submit": "Invia tutto",
            "pf_construction": "Costruzione",
            "pf_training": "Addestramento",
            "pf_research": "Ricerca",
            "pf_err_player_id": "L'ID giocatore deve essere numerico.",
            "pf_err_player_name": "Inserisci un nome giocatore valido.",
            "pf_err_no_day": "Inserisci le risorse per almeno un giorno dell'evento.",
            "pf_err_no_slots": "Devi selezionare almeno una fascia oraria per: ",
        },

        "pt": {
            "title": "Preparação KvK do Kingshot",
            "tagline": "Prepare seu reino. Domine o KvK.",
            "welcome": "Bem-vindo",
            "intro1": "Esta ferramenta ajuda os jogadores de Kingshot e os líderes da aliança a se prepararem para Kingdom vs Kingdom.",
            "intro2": "Os jogadores podem informar seus recursos e aceleradores disponíveis, permitindo que a liderança coordene melhor a preparação para o KvK.",
            "how_it_works": "Como funciona?",
            "step1_title": "A liderança cria um evento",
            "step1_text": "A liderança da sua aliança cria um evento KvK e compartilha o link com os jogadores.",
            "step2_title": "Os jogadores enviam suas informações",
            "step2_text": "Informe seus dados de jogador, recursos e aceleradores disponíveis.",
            "step3_title": "A liderança coordena o KvK",
            "step3_text": "A liderança pode usar as informações coletadas para coordenar a aliança durante o KvK.",
            "guide": "Leia o guia e tutorial completo →",
            "language": "Idioma",
            "more_languages": "Mais idiomas em breve.",
            "github": "GitHub",
            "pf_title": "Inscrição para",
            "pf_heading": "Formulário de inscrição",
            "pf_kingdom": "Reino",
            "pf_your_info": "Os teus dados",
            "pf_player_id": "ID do jogador (numérico)",
            "pf_player_id_ph": "ex. 12345678",
            "pf_player_name": "Nome do jogador",
            "pf_player_name_ph": "ex. KingArthur",
            "pf_alliance": "Aliança",
            "pf_alliance_ph": "ex. KVK",
            "pf_screenshot": "Captura de ecrã da mochila (opcional)",
            "pf_screenshot_help": "Carrega uma captura de ecrã da tua mochila para ajudar a verificar os teus recursos.",
            "pf_day": "Dia",
            "pf_day_construction": "Dia 1: Construção",
            "pf_day_training": "Dia 4: Treino de tropas",
            "pf_day_help": "Introduz os teus recursos e seleciona todos os horários possíveis. Quantos mais horários, mais fácil será alocar-te.",
            "pf_speedups": "Acelerações",
            "pf_days": "Dias",
            "pf_hours": "Horas",
            "pf_minutes": "Minutos",
            "pf_truegold": "TrueGold",
            "pf_tempered_truegold": "Tempered TrueGold",
            "pf_truegold_dust": "Pó de TrueGold",
            "pf_submit": "Enviar tudo",
            "pf_construction": "Construção",
            "pf_training": "Treino",
            "pf_research": "Investigação",
            "pf_err_player_id": "O ID do jogador tem de ser numérico.",
            "pf_err_player_name": "Introduz um nome de jogador válido.",
            "pf_err_no_day": "Introduz recursos para pelo menos um dia do evento.",
            "pf_err_no_slots": "Tens de selecionar pelo menos um horário para: ",
        },

        "uk": {
            "title": "Підготовка до KvK у Kingshot",
            "tagline": "Підготуйте своє королівство. Перемагайте в KvK.",
            "welcome": "Ласкаво просимо",
            "intro1": "Цей інструмент допомагає гравцям Kingshot та керівництву альянсу підготуватися до війни королівств.",
            "intro2": "Гравці можуть вказати доступні ресурси та прискорення, щоб керівництво могло краще координувати підготовку до KvK.",
            "how_it_works": "Як це працює?",
            "step1_title": "Керівництво створює подію",
            "step1_text": "Керівництво вашого альянсу створює подію KvK і ділиться посиланням з гравцями.",
            "step2_title": "Гравці надсилають інформацію",
            "step2_text": "Введіть інформацію про гравця, ресурси та доступні прискорення.",
            "step3_title": "Керівництво координує KvK",
            "step3_text": "Керівництво може використовувати зібрану інформацію для координації альянсу під час KvK.",
            "guide": "Відкрити повний посібник та інструкцію →",
            "language": "Мова",
            "more_languages": "Незабаром з'являться нові мови.",
            "github": "GitHub",
            "pf_title": "Заявка на",
            "pf_heading": "Форма заявки",
            "pf_kingdom": "Королівство",
            "pf_your_info": "Ваші дані",
            "pf_player_id": "ID гравця (число)",
            "pf_player_id_ph": "напр. 12345678",
            "pf_player_name": "Ім'я гравця",
            "pf_player_name_ph": "напр. KingArthur",
            "pf_alliance": "Альянс",
            "pf_alliance_ph": "напр. KVK",
            "pf_screenshot": "Скриншот рюкзака (необов'язково)",
            "pf_screenshot_help": "Завантажте скриншот рюкзака, щоб підтвердити ваші ресурси.",
            "pf_day": "День",
            "pf_day_construction": "День 1: Будівництво",
            "pf_day_training": "День 4: Навчання військ",
            "pf_day_help": "Вкажіть ресурси та оберіть усі можливі часові слоти. Чим більше слотів, тим легше вас розподілити.",
            "pf_speedups": "Прискорення",
            "pf_days": "Дні",
            "pf_hours": "Години",
            "pf_minutes": "Хвилини",
            "pf_truegold": "TrueGold",
            "pf_tempered_truegold": "Tempered TrueGold",
            "pf_truegold_dust": "Пил TrueGold",
            "pf_submit": "Надіслати все",
            "pf_construction": "Будівництво",
            "pf_training": "Навчання",
            "pf_research": "Дослідження",
            "pf_err_player_id": "ID гравця має бути числом.",
            "pf_err_player_name": "Введіть коректне ім'я гравця.",
            "pf_err_no_day": "Вкажіть ресурси щонайменше для одного дня події.",
            "pf_err_no_slots": "Оберіть щонайменше один слот для: ",
        },
    }

    def get_locale():
        return session.get("language", "en")

    def translate(key):
        language = get_locale()
        return TRANSLATIONS.get(language, TRANSLATIONS["en"]).get(
            key, TRANSLATIONS["en"].get(key, key)
        )

    @app.route("/language/<language>")
    def set_language(language):
        if language in SUPPORTED_LANGUAGES:
            session["language"] = language

        # Only allow internal, relative paths to prevent open redirects
        target = request.args.get("next", "")
        if target.startswith("/") and not target.startswith("//"):
            return redirect(target)

        return redirect(url_for("index"))

    @app.context_processor
    def inject_language_data():
        return {
            "supported_languages": SUPPORTED_LANGUAGES,
            "current_language": get_locale(),
            "t": translate,
        }

    # Setup Audit Logging
    log_dir = os.path.join(app.root_path, "..", "logs")
    os.makedirs(log_dir, exist_ok=True)

    audit_handler = RotatingFileHandler(
        os.path.join(log_dir, "audit.log"), maxBytes=1000000, backupCount=5
    )
    audit_handler.setFormatter(
        logging.Formatter("%(asctime)s - %(levelname)s - %(message)s")
    )
    audit_logger = logging.getLogger("audit")
    audit_logger.setLevel(logging.INFO)
    audit_logger.addHandler(audit_handler)
    app.audit_logger = audit_logger

    # Research day number (2 or 5) for templates
    app.jinja_env.globals["research_day_number"] = research_day_number
    app.jinja_env.globals["player_lookup_enabled"] = player_lookup.lookup_enabled

    # Make the label generator available to all templates
    @app.context_processor
    def inject_global_config():
        slot_count = 49
        try:
            slot_count = get_active_event(database.get_db())["slot_count"] or 49
        except (RuntimeError, Exception):  # noqa: BLE001, S110
            pass

        return {
            "slot_labels": generate_slot_labels(slot_count),
            "enable_screenshot_upload": Config.ENABLE_SCREENSHOT_UPLOAD,
            "ga_measurement_id": Config.GA_MEASUREMENT_ID,
        }

    @app.after_request
    def add_security_headers(response):
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["X-Content-Type-Options"] = "nosniff"
        # same-origin: the browser sends the Referer only to this site (needed for
        # Flask-WTF's CSRF check over HTTPS) and never to external sites.
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["Strict-Transport-Security"] = (
            "max-age=31536000; includeSubDomains"
        )
        csp = (
            "default-src 'self'; "
            "script-src 'self' 'unsafe-inline' https://www.googletagmanager.com; "
            "style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data: https:; "
            "connect-src 'self' https://www.google-analytics.com;"
        )
        response.headers["Content-Security-Policy"] = csp
        return response

    # ------------------------------------------------------------------
    # Public pages. Fixed links: / (sign up), /schedule, /admin
    # ------------------------------------------------------------------

    @app.route("/")
    def index():
        event = event_view(get_active_event(database.get_db()))
        if not event["is_open"]:
            return render_template("closed.html", event=event)
        return render_template(
            "player_form.html",
            event=event,
            active_days=get_ordered_active_days(event["active_days"]),
            server_now_ms=int(time.time() * 1000),
        )

    @app.route("/lola")
    def lola():
        return render_template("lola.html")

    @app.route("/favicon.ico")
    def favicon():
        return send_from_directory(
            os.path.join(app.root_path, "static"),
            "favicon.svg",
            mimetype="image/svg+xml",
        )

    @app.route("/schedule")
    def schedule():
        db = database.get_db()
        event = get_active_event(db)
        event_uid = event["uid"]
        event_dict = event_view(event)
        active_days = get_ordered_active_days(event_dict["active_days"])

        # Fetch all assignments
        assignments_raw = db.execute(
            "SELECT * FROM assignments WHERE event_uid = ?",
            (event_uid,),
        ).fetchall()

        # Fetch submissions to get player/alliance names
        submissions_raw = db.execute(
            "SELECT * FROM submissions WHERE event_uid = ?", (event_uid,)
        ).fetchall()
        submissions_map = {
            (sub["day_type"], sub["player_id"]): sub for sub in submissions_raw
        }

        # Group rich assignments by day_type
        all_assignments = {day: {} for day in active_days}
        for a in assignments_raw:
            day_type = a["day_type"]
            player_id = a["player_id"]
            if day_type in all_assignments:
                submission = submissions_map.get((day_type, player_id))
                if submission:
                    all_assignments[day_type][a["slot_index"]] = {
                        "player_id": player_id,
                        "player_name": submission["player_name"],
                        "alliance_name": submission["alliance_name"],
                        "avatar_url": submission["avatar_url"],
                        "is_locked": bool(a["is_locked"]),
                    }

        return render_template(
            "locked_appointments.html",
            event=event_dict,
            active_days=active_days,
            assignments=all_assignments,
        )

    @app.route("/submit", methods=["POST"])
    @app.route("/event/<legacy_uid>/submit", methods=["POST"])
    def submit(legacy_uid=None):
        db = database.get_db()
        event = get_active_event(db)
        event_uid = event["uid"]
        if legacy_uid is not None and legacy_uid != event_uid:
            # Form of an event that is no longer the active one
            return redirect(url_for("index"))
        if not registration_open(event):
            return render_template("closed.html", event=event_view(event)), 403

        player_id = request.form.get("player_id", "").strip()
        player_name = request.form.get("player_name", "").strip()
        alliance_name = request.form.get("alliance_name", "").strip()

        # Server-side validation
        if not player_id.isdigit():
            return "Invalid Player ID: Must be numeric", 400

        if not player_name:
            return "Invalid Player Name: Cannot be empty", 400

        app.audit_logger.info(
            f"SUBMISSION: Player {player_name} ({player_id}) submitted resources for event {event_uid}"
        )

        # Handle backpack screenshot upload
        backpack_url = None
        if Config.ENABLE_SCREENSHOT_UPLOAD and "backpack_screenshot" in request.files:
            file = request.files["backpack_screenshot"]
            if file and file.filename:
                # Validate file extension
                allowed_extensions = {"png", "jpg", "jpeg", "gif"}
                extension = file.filename.rsplit(".", 1)[-1].lower()
                if extension not in allowed_extensions:
                    return "Invalid file type. Only images are allowed.", 400

                # Validate image header / magic bytes
                header = file.read(16)
                file.seek(0)
                is_png = header.startswith(b"\x89PNG\r\n\x1a\n")
                is_jpeg = header.startswith(b"\xff\xd8\xff")
                is_gif = header.startswith((b"GIF87a", b"GIF89a"))
                if not (is_png or is_jpeg or is_gif):
                    return (
                        "Invalid image content. Only PNG, JPEG, and GIF images are allowed.",
                        400,
                    )

                # Create upload directory if it doesn't exist
                upload_dir = os.path.join(app.static_folder, "uploads")
                os.makedirs(upload_dir, exist_ok=True)

                # Generate unique filename: event_uid + player_id + timestamp + original filename
                filename = secure_filename(
                    f"{event_uid}_{player_id}_{int(time.time())}_{file.filename}"
                )
                file.save(os.path.join(upload_dir, filename))
                backpack_url = validate_safe_url(
                    url_for("static", filename=f"uploads/{filename}")
                )

        # First, delete all previous submissions and assignments for this player and event.
        db.execute(
            "DELETE FROM submissions WHERE event_uid = ? AND player_id = ?",
            (event_uid, player_id),
        )
        db.execute(
            "DELETE FROM assignments WHERE event_uid = ? AND player_id = ?",
            (event_uid, player_id),
        )

        # Then, insert the new submissions from the form.
        avatar_url = validate_safe_url(request.form.get("avatar_url"))

        # --- Process Construction Submission ---
        construction_speedups = int(request.form.get("speedups-construction") or 0)
        truegold = int(request.form.get("truegold") or 0)
        tempered_truegold = int(request.form.get("tempered_truegold") or 0)
        feasible_slots = request.form.get("slots-construction", "[]")
        if (
            construction_speedups > 0 or truegold > 0 or tempered_truegold > 0
        ) and feasible_slots != "[]":
            day_type = "construction"
            score = (
                (construction_speedups * 30)
                + (truegold * 2000)
                + (tempered_truegold * 30000)
            )
            raw_data = {
                "speedups": construction_speedups,
                "truegold": truegold,
                "tempered_truegold": tempered_truegold,
            }
            submission_id = f"{event_uid}_{player_id}_{day_type}"
            db.execute(
                "INSERT INTO submissions (id, event_uid, day_type, player_name, player_id, avatar_url, backpack_url, alliance_name, resources, raw_data, feasible_slots) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    submission_id,
                    event_uid,
                    day_type,
                    player_name,
                    player_id,
                    avatar_url,
                    backpack_url,
                    alliance_name,
                    score,
                    json.dumps(raw_data),
                    feasible_slots,
                ),
            )

        # --- Process Training Submission ---
        training_speedups = int(request.form.get("speedups-training") or 0)
        feasible_slots = request.form.get("slots-training", "[]")
        if training_speedups > 0 and feasible_slots != "[]":
            day_type = "training"
            score = training_speedups * 90
            raw_data = {"speedups": training_speedups}
            submission_id = f"{event_uid}_{player_id}_{day_type}"
            db.execute(
                "INSERT INTO submissions (id, event_uid, day_type, player_name, player_id, avatar_url, backpack_url, alliance_name, resources, raw_data, feasible_slots) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    submission_id,
                    event_uid,
                    day_type,
                    player_name,
                    player_id,
                    avatar_url,
                    backpack_url,
                    alliance_name,
                    score,
                    json.dumps(raw_data),
                    feasible_slots,
                ),
            )

        # --- Process Research Submission ---
        research_speedups = int(request.form.get("speedups-research") or 0)
        truegold_dust = int(request.form.get("truegold_dust") or 0)
        feasible_slots = request.form.get("slots-research", "[]")
        if (research_speedups > 0 or truegold_dust > 0) and feasible_slots != "[]":
            day_type = "research"
            score = (research_speedups * 30) + (truegold_dust * 1000)
            raw_data = {"speedups": research_speedups, "truegold_dust": truegold_dust}
            submission_id = f"{event_uid}_{player_id}_{day_type}"
            db.execute(
                "INSERT INTO submissions (id, event_uid, day_type, player_name, player_id, avatar_url, backpack_url, alliance_name, resources, raw_data, feasible_slots) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    submission_id,
                    event_uid,
                    day_type,
                    player_name,
                    player_id,
                    avatar_url,
                    backpack_url,
                    alliance_name,
                    score,
                    json.dumps(raw_data),
                    feasible_slots,
                ),
            )

        # --- Process Combo Submission (day 5: construction + research) ---
        # Reuses the construction and research resources entered above; the
        # combo score is the sum of both. Optional: only when slots are picked.
        feasible_slots = request.form.get("slots-combo", "[]")
        combo_raw = {
            "speedups_construction": construction_speedups,
            "truegold": truegold,
            "tempered_truegold": tempered_truegold,
            "speedups_research": research_speedups,
            "truegold_dust": truegold_dust,
        }
        if any(v > 0 for v in combo_raw.values()) and feasible_slots != "[]":
            day_type = "combo"
            score = logic.combo_score(combo_raw)
            submission_id = f"{event_uid}_{player_id}_{day_type}"
            db.execute(
                "INSERT INTO submissions (id, event_uid, day_type, player_name, player_id, avatar_url, backpack_url, alliance_name, resources, raw_data, feasible_slots) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    submission_id,
                    event_uid,
                    day_type,
                    player_name,
                    player_id,
                    avatar_url,
                    backpack_url,
                    alliance_name,
                    score,
                    json.dumps(combo_raw),
                    feasible_slots,
                ),
            )

        registered = {
            row[0]
            for row in db.execute(
                "SELECT day_type FROM submissions WHERE event_uid = ? AND player_id = ?",
                (event_uid, player_id),
            ).fetchall()
        }
        if not registered:
            # Nothing usable was sent: keep whatever the player had registered before.
            db.rollback()
            return (
                "Please enter resources and select at least one time slot for at least one day.",
                400,
            )

        db.commit()

        ordered_days = get_ordered_active_days(json.loads(event["active_days"]))
        session["last_submission"] = {
            "name": player_name[:60],
            "days": [day for day in ordered_days if day in registered],
        }
        return redirect(url_for("submitted"))

    @app.route("/submitted")
    def submitted():
        info = session.get("last_submission")
        if not isinstance(info, dict):
            return redirect(url_for("index"))
        event = event_view(get_active_event(database.get_db()))
        return render_template(
            "submitted.html",
            event=event,
            player_name=info.get("name", ""),
            days=info.get("days", []),
        )

    # Old links (from before the single-kingdom rebuild) keep working.
    @app.route("/event/<legacy_uid>")
    @app.route("/success/<legacy_uid>")
    @app.route("/submission-success")
    @app.route("/submission-success/<legacy_uid>")
    @app.route("/create-event")
    @app.route("/guide")
    def legacy_home(legacy_uid=None):
        return redirect(url_for("index"))

    @app.route("/schedule/")
    @app.route("/event/<legacy_uid>/schedule")
    @app.route("/event/<legacy_uid>/finalized")
    def legacy_schedule(legacy_uid=None):
        return redirect(url_for("schedule"))

    @app.route("/admin/")
    @app.route("/superadmin")
    @app.route("/admin/<legacy_uid>")
    def legacy_admin(legacy_uid=None):
        return redirect(url_for("admin_dashboard"))

    # ------------------------------------------------------------------
    # Admin: login, event settings, starting a new event
    # ------------------------------------------------------------------

    LOGIN_MAX_FAILURES = 5
    LOGIN_WINDOW = 15 * 60

    @app.route("/admin/login", methods=["GET", "POST"])
    def admin_login():
        if is_admin():
            return redirect(url_for("admin_dashboard"))
        error = None
        status = 200
        if request.method == "POST":
            db = database.get_db()
            ip = client_ip()
            key = f"login:{ip}"
            if ratelimit.remaining(db, key, LOGIN_MAX_FAILURES, LOGIN_WINDOW) <= 0:
                error = "Too many failed attempts. Try again in 15 minutes."
                status = 429
            else:
                password = request.form.get("password", "")
                if hmac.compare_digest(
                    password.encode("utf-8"), Config.ADMIN_PASSWORD.encode("utf-8")
                ):
                    session["admin"] = admin_fingerprint()
                    session.permanent = True
                    app.audit_logger.info(f"ADMIN: Login from {ip}")
                    return redirect(url_for("admin_dashboard"))
                ratelimit.hit(db, key, LOGIN_MAX_FAILURES, LOGIN_WINDOW)
                app.audit_logger.warning(f"ADMIN: Failed login from {ip}")
                error = "Wrong password."
                status = 401
        return render_template("admin_login.html", error=error), status

    @app.route("/admin/logout", methods=["POST"])
    def admin_logout():
        session.pop("admin", None)
        return redirect(url_for("index"))

    @app.route("/admin/settings", methods=["POST"])
    @admin_required
    def admin_settings(event_uid):
        db = database.get_db()
        name = request.form.get("event_name", "").strip()[:80]
        if not name:
            flash("The event name cannot be empty.", "error")
            return redirect(url_for("admin_dashboard"))

        server_id = None
        raw_server_id = request.form.get("server_id", "").strip()
        if raw_server_id.isdigit() and int(raw_server_id) > 0:
            server_id = int(raw_server_id)

        is_open = 1 if request.form.get("registration") == "open" else 0

        closes_at = None
        raw_closes = request.form.get("closes_at", "").strip()
        if raw_closes:
            parsed = parse_closes_at(raw_closes)
            if parsed is None:
                flash("The closing time is not a valid date and time.", "error")
                return redirect(url_for("admin_dashboard"))
            if is_open and parsed <= utcnow():
                flash(
                    "The closing time is in the past. Pick a later time or clear it to keep registration open.",
                    "error",
                )
                return redirect(url_for("admin_dashboard"))
            closes_at = parsed.strftime("%Y-%m-%dT%H:%M")

        db.execute(
            "UPDATE events SET name = ?, server_id = ?, is_open = ?, closes_at = ? WHERE uid = ?",
            (name, server_id, is_open, closes_at, event_uid),
        )
        db.commit()
        app.audit_logger.info(
            f"ADMIN: Settings saved for event {event_uid}: name={name!r}, "
            f"registration={'open' if is_open else 'closed'}, closes_at={closes_at}"
        )
        flash("Settings saved.", "success")
        return redirect(url_for("admin_dashboard"))

    @app.route("/admin/new_event", methods=["POST"])
    @admin_required
    def admin_new_event(event_uid):
        db = database.get_db()
        name = request.form.get("event_name", "").strip()[:80] or "KvK Prep"
        slot_count = 49 if request.form.get("slot_count") == "49" else 48
        is_open = 1 if request.form.get("open_now") == "1" else 0
        previous = db.execute(
            "SELECT server_id FROM events WHERE uid = ?", (event_uid,)
        ).fetchone()
        new_uid = database.create_event(
            db,
            name,
            slot_count=slot_count,
            server_id=previous["server_id"] if previous else None,
            is_open=is_open,
        )
        database.set_setting(db, "active_event_uid", new_uid)
        db.commit()
        app.audit_logger.info(
            f"ADMIN: New event {new_uid} ({name!r}) started; previous event {event_uid} kept"
        )
        flash(
            f'New event "{name}" started with an empty sign-up list. '
            'The previous event is kept under "Previous events".',
            "success",
        )
        return redirect(url_for("admin_dashboard"))

    @app.route("/admin/activate_event", methods=["POST"])
    @admin_required
    def admin_activate_event(event_uid):
        db = database.get_db()
        uid = request.form.get("uid", "")
        row = db.execute("SELECT uid, name FROM events WHERE uid = ?", (uid,)).fetchone()
        if row is None:
            flash("Event not found.", "error")
            return redirect(url_for("admin_dashboard"))
        database.set_setting(db, "active_event_uid", row["uid"])
        db.commit()
        app.audit_logger.info(
            f"ADMIN: Event {row['uid']} made active (was {event_uid})"
        )
        flash(f'"{row["name"]}" is now the active event.', "success")
        return redirect(url_for("admin_dashboard"))

    @app.route("/admin/delete_event", methods=["POST"])
    @admin_required
    def admin_delete_event(event_uid):
        db = database.get_db()
        uid = request.form.get("uid", "")
        if uid == event_uid:
            flash("The active event cannot be deleted.", "error")
            return redirect(url_for("admin_dashboard"))
        row = db.execute("SELECT uid, name FROM events WHERE uid = ?", (uid,)).fetchone()
        if row is None:
            flash("Event not found.", "error")
            return redirect(url_for("admin_dashboard"))

        # Uploaded screenshots of this event, to remove from disk afterwards
        screenshots = [
            r["backpack_url"]
            for r in db.execute(
                "SELECT DISTINCT backpack_url FROM submissions WHERE event_uid = ? AND backpack_url IS NOT NULL",
                (uid,),
            ).fetchall()
        ]
        db.execute("DELETE FROM assignments WHERE event_uid = ?", (uid,))
        db.execute("DELETE FROM submissions WHERE event_uid = ?", (uid,))
        db.execute("DELETE FROM events WHERE uid = ?", (uid,))
        db.commit()

        upload_dir = os.path.join(app.static_folder, "uploads")
        for url in screenshots:
            filename = secure_filename(os.path.basename(str(url)))
            if filename:
                try:
                    os.remove(os.path.join(upload_dir, filename))
                except OSError:
                    pass

        app.audit_logger.info(f"ADMIN: Event {uid} ({row['name']!r}) deleted permanently")
        flash(f'Event "{row["name"]}" was deleted.', "success")
        return redirect(url_for("admin_dashboard"))

    @app.route("/admin")
    @admin_required
    def admin_dashboard(event_uid):
        db = database.get_db()
        db.row_factory = sqlite3.Row

        event = db.execute(
            "SELECT * FROM events WHERE uid = ?", (event_uid,)
        ).fetchone()

        if event is None:
            return "Event not found", 404

        active_days_config = json.loads(event["active_days"])
        active_days = get_ordered_active_days(active_days_config)

        event_dict = event_view(event)

        # 1. Group submissions by day_type
        submissions_raw = db.execute(
            "SELECT * FROM submissions WHERE event_uid = ? ORDER BY resources DESC",
            (event_uid,),
        ).fetchall()
        submissions_by_day = {day: [] for day in active_days}
        for row in submissions_raw:
            if row["day_type"] in submissions_by_day:
                # Convert sqlite3.Row to a dictionary to allow item assignment
                sub_dict = dict(row)
                try:
                    sub_dict["raw_resources"] = json.loads(row["raw_data"])
                except (json.JSONDecodeError, TypeError):
                    sub_dict["raw_resources"] = {}
                submissions_by_day[row["day_type"]].append(sub_dict)

        # 2. Group assignments and related data by day_type
        assignments_raw = db.execute(
            "SELECT * FROM assignments WHERE event_uid = ?", (event_uid,)
        ).fetchall()
        rich_assignments = {day: {} for day in active_days}
        assignments_by_sub_id = {}
        submissions_map = {
            (sub["day_type"], sub["player_id"]): sub for sub in submissions_raw
        }

        for a in assignments_raw:
            day_type = a["day_type"]
            player_id = a["player_id"]
            if day_type in rich_assignments:
                submission = submissions_map.get((day_type, player_id))
                if submission:
                    rich_assignments[day_type][a["slot_index"]] = {
                        "player_id": player_id,
                        "player_name": submission["player_name"],
                        "alliance_name": submission["alliance_name"],
                        "avatar_url": submission["avatar_url"],
                        "is_locked": a["is_locked"],
                    }
            assignments_by_sub_id[(a["day_type"], a["player_id"])] = a

        # 3. Group everything else by day_type
        slot_count = event["slot_count"] if event["slot_count"] is not None else 49
        slot_density = {day: [0] * slot_count for day in active_days}
        slot_players = {day: {i: [] for i in range(slot_count)} for day in active_days}
        max_density = {day: 1 for day in active_days}
        available_slots = {day: [] for day in active_days}
        alliance_summary = {day: {} for day in active_days}

        slot_labels = generate_slot_labels(slot_count)

        for day in active_days:
            # Heatmap & Requested Slots Text
            for sub in submissions_by_day[day]:
                if not sub["feasible_slots"]:
                    sub["requested_slots_text"] = "No slots selected"
                    sub["requested_slots_labels"] = []
                    continue
                try:
                    feasible_slots = json.loads(sub["feasible_slots"])
                    # Create human readable labels for hover text and shelf badges
                    requested_labels = [
                        slot_labels[i] for i in feasible_slots if 0 <= i < slot_count
                    ]
                    sub["requested_slots_labels"] = requested_labels
                    sub["requested_slots_text"] = (
                        ", ".join(requested_labels)
                        if requested_labels
                        else "No slots selected"
                    )

                    for slot_index in feasible_slots:
                        if 0 <= slot_index < slot_count:
                            slot_density[day][slot_index] += 1
                            slot_players[day][slot_index].append(
                                {
                                    "player_name": sub["player_name"],
                                    "alliance_name": sub["alliance_name"],
                                    "resources": sub["resources"],
                                    "submission_id": sub["id"],
                                }
                            )

                except (json.JSONDecodeError, TypeError, KeyError):
                    sub["requested_slots_text"] = "Error parsing slots"
                    sub["requested_slots_labels"] = []

                # Resources Hover Text
                try:
                    raw_resources = json.loads(sub["raw_data"])
                    parts = []
                    if day == "construction":
                        if raw_resources.get("speedups"):
                            parts.append(
                                f"Speedups: {format_minutes(raw_resources['speedups'])}"
                            )
                        if raw_resources.get("truegold"):
                            parts.append(f"Truegold: {raw_resources['truegold']}")
                        if raw_resources.get("tempered_truegold"):
                            parts.append(
                                f"Tempered Gold: {raw_resources['tempered_truegold']}"
                            )
                    elif day == "training":
                        if raw_resources.get("speedups"):
                            parts.append(
                                f"Speedups: {format_minutes(raw_resources['speedups'])}"
                            )
                    elif day == "research":
                        if raw_resources.get("speedups"):
                            parts.append(
                                f"Speedups: {format_minutes(raw_resources['speedups'])}"
                            )
                        if raw_resources.get("truegold_dust"):
                            parts.append(f"Dust: {raw_resources['truegold_dust']}")
                    elif day == "combo":
                        if raw_resources.get("speedups_construction"):
                            parts.append(
                                f"Constr. speedups: {format_minutes(raw_resources['speedups_construction'])}"
                            )
                        if raw_resources.get("truegold"):
                            parts.append(f"Truegold: {raw_resources['truegold']}")
                        if raw_resources.get("tempered_truegold"):
                            parts.append(
                                f"Tempered Gold: {raw_resources['tempered_truegold']}"
                            )
                        if raw_resources.get("speedups_research"):
                            parts.append(
                                f"Research speedups: {format_minutes(raw_resources['speedups_research'])}"
                            )
                        if raw_resources.get("truegold_dust"):
                            parts.append(f"Dust: {raw_resources['truegold_dust']}")
                    sub["resources_text"] = (
                        " | ".join(parts) if parts else "No raw data"
                    )
                except (json.JSONDecodeError, TypeError):
                    sub["resources_text"] = "Error parsing resources"

            max_density[day] = max(slot_density[day]) if any(slot_density[day]) else 1

            # Available Slots
            assigned_slots_for_day = rich_assignments[day].keys()
            available_slots[day] = [
                i for i in range(slot_count) if i not in assigned_slots_for_day
            ]

            # Alliance Summary
            day_summary = {}
            for sub in submissions_by_day[day]:
                alliance_name = sub["alliance_name"] or "No Alliance"
                if alliance_name not in day_summary:
                    day_summary[alliance_name] = {
                        "total_resources": 0,
                        "submissions_count": 0,
                        "assigned_count": 0,
                    }
                day_summary[alliance_name]["total_resources"] += sub["resources"]
                day_summary[alliance_name]["submissions_count"] += 1

            for assignment in rich_assignments[day].values():
                alliance_name = assignment["alliance_name"] or "No Alliance"
                if alliance_name in day_summary:
                    day_summary[alliance_name]["assigned_count"] += 1
            alliance_summary[day] = day_summary

        # Generate URLs for the admin dashboard links
        player_url = url_for("index", _external=True)
        finalized_url = url_for("schedule", _external=True)

        # Other events still in the database (previous events)
        other_events = [
            dict(row)
            for row in db.execute(
                """
                SELECT e.uid, e.name, e.created_at,
                       (SELECT COUNT(DISTINCT s.player_id) FROM submissions s
                         WHERE s.event_uid = e.uid) AS players
                  FROM events e WHERE e.uid != ? ORDER BY e.id DESC
                """,
                (event_uid,),
            ).fetchall()
        ]
        player_count = db.execute(
            "SELECT COUNT(DISTINCT player_id) FROM submissions WHERE event_uid = ?",
            (event_uid,),
        ).fetchone()[0]

        return render_template(
            "admin_dashboard.html",
            event=event_dict,
            active_days=active_days,
            submissions_by_day=submissions_by_day,
            assignments=rich_assignments,
            assignments_by_sub_id=assignments_by_sub_id,
            available_slots=available_slots,
            other_events=other_events,
            player_count=player_count,
            slot_density=slot_density,
            slot_players=slot_players,
            max_density=max_density,
            alliance_summary=alliance_summary,
            player_url=player_url,
            finalized_url=finalized_url,
        )

    @app.route("/admin/manual_assign", methods=["POST"])
    @admin_required
    def manual_assign(event_uid):
        db = database.get_db()
        db.row_factory = sqlite3.Row
        event = db.execute(
            "SELECT * FROM events WHERE uid = ?", (event_uid,)
        ).fetchone()
        if event is None:
            return "Event not found", 404

        submission_id = request.form.get("submission_id")
        slot_index = request.form.get("slot_index")

        if not slot_index:  # Don't do anything if the slot is empty
            return redirect(
                url_for("admin_dashboard")
            )

        try:
            slot_idx_val = int(slot_index)
            slot_count = event["slot_count"] if event["slot_count"] is not None else 49
            if not (0 <= slot_idx_val < slot_count):
                return "Invalid slot index range", 400
        except (ValueError, TypeError):
            return "Invalid slot index format", 400

        if not submission_id:
            return "Missing submission_id", 400
        try:
            _, player_id, day_type = submission_id.split("_", 2)
        except (ValueError, AttributeError):
            return "Invalid submission_id format", 400

        sub = db.execute(
            "SELECT 1 FROM submissions WHERE id = ? AND event_uid = ?",
            (submission_id, event_uid),
        ).fetchone()
        if not sub:
            return "Submission not found", 404

        app.audit_logger.info(
            f"ADMIN: Manual assign - Player {player_id} to slot {slot_idx_val} for day {day_type} in event {event_uid}"
        )

        # Check if there is an existing assignment in this slot that will be overridden
        existing_assignment = db.execute(
            "SELECT player_id FROM assignments WHERE event_uid = ? AND day_type = ? AND slot_index = ?",
            (event_uid, day_type, slot_idx_val),
        ).fetchone()
        if existing_assignment and existing_assignment["player_id"] != player_id:
            db.execute(
                "UPDATE submissions SET status = 'Pending' WHERE event_uid = ? AND player_id = ? AND day_type = ?",
                (event_uid, existing_assignment["player_id"], day_type),
            )

        # Delete any pre-existing assignment for this player on this day
        db.execute(
            "DELETE FROM assignments WHERE event_uid = ? AND player_id = ? AND day_type = ?",
            (event_uid, player_id, day_type),
        )

        # Overwrite whatever was in the target slot and lock it
        db.execute(
            "REPLACE INTO assignments (event_uid, day_type, slot_index, player_id, is_locked) VALUES (?, ?, ?, ?, ?)",
            (event_uid, day_type, slot_idx_val, player_id, 1),
        )

        # Update submission status to 'Locked'
        db.execute(
            "UPDATE submissions SET status = 'Locked' WHERE event_uid = ? AND player_id = ? AND day_type = ?",
            (event_uid, player_id, day_type),
        )

        db.commit()

        return redirect(url_for("admin_dashboard"))

    @app.route("/admin/distribute", methods=["POST"])
    @admin_required
    def distribute(event_uid):
        db = database.get_db()
        db.row_factory = sqlite3.Row
        event = db.execute(
            "SELECT * FROM events WHERE uid = ?", (event_uid,)
        ).fetchone()
        if event is None:
            return "Event not found", 404

        day_type = request.form.get("day_type")
        app.audit_logger.info(
            f"ADMIN: Automatic distribution triggered for event {event_uid}, day {day_type or 'all'}"
        )
        logic.run_distribution_algorithm(event_uid, day_type)

        return redirect(url_for("admin_dashboard"))

    @app.route("/admin/export/<day_type>", methods=["GET"])
    @admin_required
    def export_csv(event_uid, day_type):
        db = database.get_db()
        db.row_factory = sqlite3.Row
        event = db.execute(
            "SELECT * FROM events WHERE uid = ?", (event_uid,)
        ).fetchone()
        if event is None:
            return "Event not found", 404

        # Fetch locked assignments joined with submissions to get player name
        assignments = db.execute(
            """
            SELECT a.day_type, a.player_id, s.player_name, a.slot_index
            FROM assignments a
            JOIN submissions s ON a.event_uid = s.event_uid AND a.day_type = s.day_type AND a.player_id = s.player_id
            WHERE a.event_uid = ? AND a.day_type = ? AND a.is_locked = 1
            ORDER BY a.slot_index ASC
            """,
            (event_uid, day_type),
        ).fetchall()

        slot_count = event["slot_count"] if event["slot_count"] is not None else 49
        slot_labels = generate_slot_labels(slot_count)

        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(["Event Type", "Player ID", "Player Name", "Appointment Slot"])

        for a in assignments:
            writer.writerow(
                [
                    a["day_type"],
                    a["player_id"],
                    a["player_name"],
                    slot_labels[a["slot_index"]],
                ]
            )

        output.seek(0)
        return Response(
            output.getvalue(),
            mimetype="text/csv",
            headers={
                "Content-Disposition": f"attachment; filename=schedule_{event['uid']}_{day_type}.csv"
            },
        )

    @app.route("/admin/export_submissions", methods=["GET"])
    @admin_required
    def export_submissions(event_uid):
        db = database.get_db()
        db.row_factory = sqlite3.Row
        event = db.execute(
            "SELECT * FROM events WHERE uid = ?", (event_uid,)
        ).fetchone()
        if event is None:
            return "Event not found", 404

        submissions = db.execute(
            """
            SELECT day_type, player_name, player_id, avatar_url, backpack_url, 
                   alliance_name, resources, raw_data, feasible_slots, status 
            FROM submissions 
            WHERE event_uid = ?
            """,
            (event_uid,),
        ).fetchall()

        # Build array of dictionaries
        sub_list = []
        for s in submissions:
            sub_list.append(
                {
                    "day_type": s["day_type"],
                    "player_name": s["player_name"],
                    "player_id": s["player_id"],
                    "avatar_url": s["avatar_url"],
                    "backpack_url": s["backpack_url"],
                    "alliance_name": s["alliance_name"],
                    "resources": s["resources"],
                    "raw_data": s["raw_data"],
                    "feasible_slots": s["feasible_slots"],
                    "status": s["status"],
                }
            )

        import datetime

        timestamp = datetime.datetime.now(datetime.timezone.utc).strftime(
            "%Y%m%d_%H%M%S"
        )
        filename = f"submissions_{event_uid}_{timestamp}.json"

        return Response(
            json.dumps(sub_list, indent=2),
            mimetype="application/json",
            headers={"Content-Disposition": f"attachment; filename={filename}"},
        )

    @app.route("/admin/import_submissions", methods=["POST"])
    @admin_required
    def import_submissions(event_uid):
        db = database.get_db()
        db.row_factory = sqlite3.Row
        event = db.execute(
            "SELECT * FROM events WHERE uid = ?", (event_uid,)
        ).fetchone()
        if event is None:
            return "Event not found", 404

        file = request.files.get("submissions_file")
        if not file or file.filename == "":
            flash("No file selected.", "error")
            return redirect(
                url_for("admin_dashboard")
            )

        try:
            data = json.load(file)
        except Exception:  # noqa: BLE001
            flash("Invalid file format. Please upload a valid JSON file.", "error")
            return redirect(
                url_for("admin_dashboard")
            )

        if not isinstance(data, list):
            flash(
                "Invalid JSON schema. Submissions must be formatted as an array.",
                "error",
            )
            return redirect(
                url_for("admin_dashboard")
            )

        required_fields = [
            "day_type",
            "player_name",
            "player_id",
            "resources",
            "raw_data",
            "feasible_slots",
        ]
        for idx, item in enumerate(data):
            if not isinstance(item, dict):
                flash(f"Item at index {idx} is not a valid submission object.", "error")
                return redirect(
                    url_for("admin_dashboard")
                )
            for field in required_fields:
                if field not in item:
                    flash(
                        f"Missing required field '{field}' at submission index {idx}.",
                        "error",
                    )
                    return redirect(
                        url_for("admin_dashboard")
                    )

            # Validate resources can be parsed to float, convert and save as float
            try:
                item["resources"] = float(item["resources"])
            except (ValueError, TypeError):
                flash("Must be a number.", "error")
                return redirect(
                    url_for("admin_dashboard")
                )

            # Validate and normalize feasible_slots to JSON string of list of integers
            fs_val = item["feasible_slots"]
            if isinstance(fs_val, str):
                try:
                    fs_val = json.loads(fs_val)
                except Exception:  # noqa: BLE001
                    flash("feasible_slots must be a list.", "error")
                    return redirect(
                        url_for("admin_dashboard")
                    )
            if not isinstance(fs_val, list):
                flash("feasible_slots must be a list.", "error")
                return redirect(
                    url_for("admin_dashboard")
                )
            try:
                fs_val = [int(x) for x in fs_val]
            except (ValueError, TypeError):
                flash("feasible_slots must be a list of integers.", "error")
                return redirect(
                    url_for("admin_dashboard")
                )
            item["feasible_slots"] = json.dumps(fs_val)

            # Validate and normalize raw_data to JSON string of a dictionary/object
            rd_val = item["raw_data"]
            if isinstance(rd_val, str):
                try:
                    rd_val = json.loads(rd_val)
                except Exception:  # noqa: BLE001
                    flash("raw_data must be a JSON object.", "error")
                    return redirect(
                        url_for("admin_dashboard")
                    )
            if not isinstance(rd_val, dict):
                flash("raw_data must be a JSON object.", "error")
                return redirect(
                    url_for("admin_dashboard")
                )
            item["raw_data"] = json.dumps(rd_val)

        # Process upserts inside transaction
        unique_players = list({item["player_id"] for item in data})

        # Delete existing matching records (for the specific player_id and day_type)
        for item in data:
            db.execute(
                "DELETE FROM submissions WHERE event_uid = ? AND player_id = ? AND day_type = ?",
                (event_uid, item["player_id"], item["day_type"]),
            )
            db.execute(
                "DELETE FROM assignments WHERE event_uid = ? AND player_id = ? AND day_type = ?",
                (event_uid, item["player_id"], item["day_type"]),
            )

        # Insert the imported submissions
        for item in data:
            sub_id = f"{event_uid}_{item['player_id']}_{item['day_type']}"
            # Ensure values are safely parsed (re-encode json strings if they were parsed as dicts/lists)
            raw_data_str = (
                item["raw_data"]
                if isinstance(item["raw_data"], str)
                else json.dumps(item["raw_data"])
            )
            feasible_slots_str = (
                item["feasible_slots"]
                if isinstance(item["feasible_slots"], str)
                else json.dumps(item["feasible_slots"])
            )

            db.execute(
                """
                INSERT INTO submissions (
                    id, event_uid, day_type, player_name, player_id, 
                    avatar_url, backpack_url, alliance_name, resources, 
                    raw_data, feasible_slots, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sub_id,
                    event_uid,
                    item["day_type"],
                    item["player_name"],
                    item["player_id"],
                    validate_safe_url(item.get("avatar_url")),
                    validate_safe_url(item.get("backpack_url")),
                    item.get("alliance_name"),
                    item["resources"],
                    raw_data_str,
                    feasible_slots_str,
                    item.get("status", "Pending"),
                ),
            )

        db.commit()
        app.audit_logger.info(
            f"ADMIN: Imported {len(data)} submissions for {len(unique_players)} players in event {event_uid}"
        )
        flash(
            f"Successfully imported {len(data)} submissions for {len(unique_players)} players.",
            "success",
        )

        return redirect(url_for("admin_dashboard"))

    @app.route("/admin/confirm", methods=["POST"])
    @admin_required
    def confirm(event_uid):
        db = database.get_db()
        db.row_factory = sqlite3.Row
        event = db.execute(
            "SELECT * FROM events WHERE uid = ?", (event_uid,)
        ).fetchone()
        if event is None:
            return "Event not found", 404

        slot_index = request.form.get("slot_index")
        day_type = request.form.get("day_type")

        # Get the player_id for this assignment
        assignment = db.execute(
            "SELECT player_id FROM assignments WHERE event_uid = ? AND day_type = ? AND slot_index = ?",
            (event_uid, day_type, slot_index),
        ).fetchone()

        db.execute(
            "UPDATE assignments SET is_locked = 1 WHERE event_uid = ? AND day_type = ? AND slot_index = ?",
            (event_uid, day_type, slot_index),
        )

        app.audit_logger.info(
            f"ADMIN: Lock - Slot {slot_index} for day {day_type} in event {event_uid}"
        )

        if assignment:
            db.execute(
                "UPDATE submissions SET status = 'Locked' WHERE event_uid = ? AND day_type = ? AND player_id = ?",
                (event_uid, day_type, assignment["player_id"]),
            )

        db.commit()

        return redirect(url_for("admin_dashboard"))

    @app.route("/admin/unlock", methods=["POST"])
    @admin_required
    def unlock(event_uid):
        db = database.get_db()
        db.row_factory = sqlite3.Row
        event = db.execute(
            "SELECT * FROM events WHERE uid = ?", (event_uid,)
        ).fetchone()
        if event is None:
            return "Event not found", 404

        slot_index = request.form.get("slot_index")
        day_type = request.form.get("day_type")

        # Get the player_id for this assignment
        assignment = db.execute(
            "SELECT player_id FROM assignments WHERE event_uid = ? AND day_type = ? AND slot_index = ?",
            (event_uid, day_type, slot_index),
        ).fetchone()

        db.execute(
            "UPDATE assignments SET is_locked = 0 WHERE event_uid = ? AND day_type = ? AND slot_index = ?",
            (event_uid, day_type, slot_index),
        )

        app.audit_logger.info(
            f"ADMIN: Unlock - Slot {slot_index} for day {day_type} in event {event_uid}"
        )

        if assignment:
            db.execute(
                "UPDATE submissions SET status = 'Confirmed' WHERE event_uid = ? AND day_type = ? AND player_id = ?",
                (event_uid, day_type, assignment["player_id"]),
            )

        db.commit()

        return redirect(url_for("admin_dashboard"))

    @app.route("/admin/delete", methods=["POST"])
    @admin_required
    def delete(event_uid):
        db = database.get_db()
        db.row_factory = sqlite3.Row
        event = db.execute(
            "SELECT * FROM events WHERE uid = ?", (event_uid,)
        ).fetchone()
        if event is None:
            return "Event not found", 404

        submission_id = request.form.get("submission_id")

        app.audit_logger.info(
            f"ADMIN: Delete submission {submission_id} in event {event_uid}"
        )

        # Find player_id and day_type of this submission
        sub = db.execute(
            "SELECT player_id, day_type FROM submissions WHERE id = ? AND event_uid = ?",
            (submission_id, event_uid),
        ).fetchone()
        if sub is None:
            return redirect(url_for("admin_dashboard"))
        player_id, day_type = sub["player_id"], sub["day_type"]

        # First, clear the specific assignment for this player and day
        db.execute(
            "DELETE FROM assignments WHERE event_uid = ? AND player_id = ? AND day_type = ?",
            (event_uid, player_id, day_type),
        )

        # Then, delete the submission
        db.execute("DELETE FROM submissions WHERE id = ?", (submission_id,))

        db.commit()

        return redirect(url_for("admin_dashboard"))

    @app.route("/api/proxy/player", methods=["POST"])
    def proxy_player():
        """Look up a player's name/avatar/alliance server-side (keeps the API key private)."""
        if not player_lookup.lookup_enabled():
            return jsonify({"error": "Lookup not configured"}), 503
        data = request.get_json(silent=True)
        fid = str(data.get("fid") or "").strip() if isinstance(data, dict) else ""
        if not player_lookup.valid_fid(fid):
            return jsonify({"error": "Invalid fid"}), 400

        db = database.get_db()
        ip = client_ip()
        if not ratelimit.hit(
            db, f"lookup-ip:{ip}", Config.LOOKUP_MAX_PER_VISITOR_MINUTE, 60
        ):
            return jsonify({"error": "Too many lookups, try again in a minute"}), 429

        info = player_lookup.get_cached(db, fid)
        if info is None:
            if not mightpulse_budget(db, 1):
                app.audit_logger.warning("LOOKUP: own MightPulse brake reached, lookup skipped")
                return jsonify({"error": "Lookup busy, try again in a minute"}), 429
            status, info = player_lookup.fetch_one(fid)
            if status == player_lookup.NOT_FOUND:
                return jsonify({"error": "Player not found"}), 404
            if status != player_lookup.OK:
                return jsonify({"error": "Lookup unavailable"}), 503
            player_lookup.store_cached(db, fid, info)
        return jsonify(info)

    @app.route("/admin/refresh_players", methods=["POST"])
    @admin_required
    def refresh_players(event_uid):
        db = database.get_db()
        db.row_factory = sqlite3.Row
        if not player_lookup.lookup_enabled():
            flash("Player lookup is not configured (MIGHTPULSE_API_KEY).", "error")
            return redirect(url_for("admin_dashboard"))

        fids = [
            row["player_id"]
            for row in db.execute(
                "SELECT DISTINCT player_id FROM submissions WHERE event_uid = ? ORDER BY player_id",
                (event_uid,),
            ).fetchall()
            if player_lookup.valid_fid(row["player_id"])
        ]

        # 1. Players looked up in the last 10 minutes cost nothing.
        results = {}
        todo = []
        for fid in fids:
            cached = player_lookup.get_cached(db, fid)
            if cached:
                results[fid] = cached
            else:
                todo.append(fid)

        # 2. The rest in one MightPulse call, as far as our own brake allows.
        room = min(
            player_lookup.BULK_MAX,
            ratelimit.remaining(db, "mp-min", Config.MIGHTPULSE_MAX_PER_MINUTE, 60),
            ratelimit.remaining(db, "mp-day", Config.MIGHTPULSE_MAX_PER_DAY, 86400),
        )
        chunk = todo[:room]
        if chunk and not mightpulse_budget(db, len(chunk)):
            chunk = []
        trouble = False
        if chunk:
            status, found = player_lookup.fetch_many(chunk)
            if status == player_lookup.OK and found:
                for fid, info in found.items():
                    player_lookup.store_cached(db, fid, info)
                    results[fid] = info
            else:
                # Bulk call failed or returned nothing usable: one by one, with a
                # time limit so the page cannot hang.
                started = time.time()
                failures = 0
                for fid in chunk:
                    if time.time() - started > 45 or failures >= 3:
                        trouble = True
                        break
                    status, info = player_lookup.fetch_one(fid)
                    if status == player_lookup.OK:
                        player_lookup.store_cached(db, fid, info)
                        results[fid] = info
                        failures = 0
                    elif status == player_lookup.UNAVAILABLE:
                        failures += 1
        left = len(todo) - len(chunk)

        for fid, info in results.items():
            db.execute(
                "UPDATE submissions SET player_name = ?, avatar_url = COALESCE(?, avatar_url) WHERE event_uid = ? AND player_id = ?",
                (info["nickname"], info.get("avatar_url"), event_uid, fid),
            )
        db.commit()

        app.audit_logger.info(
            f"ADMIN: Refreshed player data for {len(results)}/{len(fids)} players in event {event_uid}"
        )
        message = f"Player details refreshed for {len(results)} of {len(fids)} player(s)."
        if left > 0:
            message += f" {left} still to do: click again in a minute."
        if trouble:
            message += " MightPulse did not answer for some players; try again later."
        flash(message, "error" if trouble else "success")
        return redirect(url_for("admin_dashboard"))

    @app.route("/admin/update_alliance", methods=["POST"])
    @admin_required
    def update_alliance(event_uid):
        db = database.get_db()
        db.row_factory = sqlite3.Row
        event = db.execute(
            "SELECT * FROM events WHERE uid = ?", (event_uid,)
        ).fetchone()
        if event is None:
            return "Event not found", 404

        submission_id = request.form.get("submission_id")
        new_alliance_name = request.form.get("alliance_name").strip()

        app.audit_logger.info(
            f"ADMIN: Update alliance for submission {submission_id} to {new_alliance_name} in event {event_uid}"
        )

        db.execute(
            "UPDATE submissions SET alliance_name = ? WHERE id = ? AND event_uid = ?",
            (new_alliance_name, submission_id, event_uid),
        )
        db.commit()

        return redirect(url_for("admin_dashboard"))

    @app.route("/admin/override_resources", methods=["POST"])
    @admin_required
    def override_resources(event_uid):
        db = database.get_db()
        db.row_factory = sqlite3.Row
        event = db.execute(
            "SELECT * FROM events WHERE uid = ?", (event_uid,)
        ).fetchone()
        if event is None:
            return "Event not found", 404

        submission_id = request.form.get("submission_id")
        submission = db.execute(
            "SELECT * FROM submissions WHERE id = ? AND event_uid = ?",
            (submission_id, event_uid),
        ).fetchone()

        if submission is None:
            return "Submission not found", 404

        day_type = submission["day_type"]

        try:
            if day_type == "construction":
                speedups = int(request.form.get("speedups") or 0)
                truegold = int(request.form.get("truegold") or 0)
                tempered_truegold = int(request.form.get("tempered_truegold") or 0)
                score = (
                    (speedups * 30) + (truegold * 2000) + (tempered_truegold * 30000)
                )
                raw_data = {
                    "speedups": speedups,
                    "truegold": truegold,
                    "tempered_truegold": tempered_truegold,
                }
            elif day_type == "training":
                speedups = int(request.form.get("speedups") or 0)
                score = speedups * 90
                raw_data = {"speedups": speedups}
            elif day_type == "research":
                speedups = int(request.form.get("speedups") or 0)
                truegold_dust = int(request.form.get("truegold_dust") or 0)
                score = (speedups * 30) + (truegold_dust * 1000)
                raw_data = {"speedups": speedups, "truegold_dust": truegold_dust}
            elif day_type == "combo":
                raw_data = {
                    key: int(request.form.get(key) or 0)
                    for key in logic.COMBO_RESOURCE_KEYS
                }
                score = logic.combo_score(raw_data)
            else:
                return "Invalid day type", 400
        except ValueError:
            return "Invalid resource values", 400

        app.audit_logger.info(
            f"ADMIN: Override resources for submission {submission_id} (day_type={day_type}) - score={score}, raw_data={raw_data} in event {event_uid}"
        )

        db.execute(
            "UPDATE submissions SET resources = ?, raw_data = ? WHERE id = ? AND event_uid = ?",
            (score, json.dumps(raw_data), submission_id, event_uid),
        )
        db.commit()

        return redirect(url_for("admin_dashboard"))

    @app.route("/admin/unset", methods=["POST"])
    @admin_required
    def unset_assignment(event_uid):
        db = database.get_db()
        db.row_factory = sqlite3.Row
        event = db.execute(
            "SELECT * FROM events WHERE uid = ?", (event_uid,)
        ).fetchone()
        if event is None:
            return "Event not found", 404

        submission_id = request.form.get("submission_id")
        sub = db.execute(
            "SELECT player_id, day_type FROM submissions WHERE id = ? AND event_uid = ?",
            (submission_id, event_uid),
        ).fetchone()
        if sub is None:
            return redirect(url_for("admin_dashboard"))
        player_id, day_type = sub["player_id"], sub["day_type"]

        app.audit_logger.info(
            f"ADMIN: Unset assignment for Player {player_id} on day {day_type} in event {event_uid}"
        )

        # Delete the assignment for this player on this day
        db.execute(
            "DELETE FROM assignments WHERE event_uid = ? AND player_id = ? AND day_type = ?",
            (event_uid, player_id, day_type),
        )

        # Update submission status back to 'Pending'
        db.execute(
            "UPDATE submissions SET status = 'Pending' WHERE event_uid = ? AND player_id = ? AND day_type = ?",
            (event_uid, player_id, day_type),
        )

        db.commit()

        return redirect(url_for("admin_dashboard"))

    @app.route("/admin/logs")
    @admin_required
    def view_logs(event_uid):
        log_path = os.path.join(app.root_path, "..", "logs", "audit.log")
        if not os.path.exists(log_path):
            return "Log file not found", 404

        with open(log_path, "r", encoding="utf-8") as f:
            content = "".join(f.readlines()[-1000:])

        return Response(content, mimetype="text/plain")

    return app


app = create_app()
