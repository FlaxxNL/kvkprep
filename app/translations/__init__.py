"""Texts of the player pages: one JSON file per language in this folder.

`en.json` is the source. Every other file has the same keys. To correct a
translation, edit the text after the colon in that language's file and leave
the key (the word before the colon) and anything in {curly braces} as it is.

To add a language: copy `en.json` to `<code>.json`, translate the values, and
add the code and its name to LANGUAGES below (and to RTL_LANGUAGES when the
language is written from right to left).

The admin pages are English only and do not use these files.
"""

import json
import logging
import os

DEFAULT_LANGUAGE = "en"

# The language menu, in this order: code -> the language's own name
LANGUAGES = {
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
    "ar": "العربية",
    "zh-Hans": "简体中文",
    "zh-Hant": "繁體中文",
    "ko": "한국어",
}

# Languages written from right to left
RTL_LANGUAGES = {"ar"}

# Texts the browser script needs: name in the script -> translation key
JS_STRINGS = {
    "step_of": "step_of",
    "selected": "slots_selected",
    "all": "slots_all",
    "none": "slots_none",
    "my_time": "tz_my_time",
    "your_time": "reg_your_time",
    "countdown": "reg_countdown",
    "unit_d": "unit_d",
    "unit_h": "unit_h",
    "unit_m": "unit_m",
    "unit_s": "unit_s",
    "player": "review_player",
    "change": "review_change",
    "available": "my_available",
    "favorites": "fav_heading",
    "id_short": "pf_player_id_short",
    "err_player_id": "pf_err_player_id",
    "err_player_name": "pf_err_player_name",
    "err_choose_day": "pf_err_choose_day",
    "err_no_resources": "pf_err_no_resources",
    "err_pick_slot": "pf_err_pick_slot",
    "pin_format": "pin_err_format",
    "pin_same": "pin_err_same",
    "pin_sequence": "pin_err_sequence",
    "pin_pattern": "pin_err_pattern",
    "pin_player_id": "pin_err_player_id",
    "fetching": "pf_fetching",
    "found": "pf_found",
    "not_found": "pf_not_found",
    "lookup_unavailable": "pf_lookup_unavailable",
}

_FOLDER = os.path.dirname(os.path.abspath(__file__))
_log = logging.getLogger(__name__)


def _read(code):
    with open(os.path.join(_FOLDER, f"{code}.json"), encoding="utf-8-sig") as handle:
        texts = json.load(handle)
    if not isinstance(texts, dict):
        raise ValueError("the file must hold one JSON object")
    return {str(key): str(value) for key, value in texts.items()}


def load():
    """All texts as {language code: {key: text}}.

    English must load. A language whose file is missing or damaged is left
    out of the menu, and a text that is missing in a language is shown in
    English, so a mistake in one file never takes the site down.
    """
    english = _read(DEFAULT_LANGUAGE)
    texts = {DEFAULT_LANGUAGE: english}
    for code in LANGUAGES:
        if code == DEFAULT_LANGUAGE:
            continue
        try:
            own = _read(code)
        except (OSError, ValueError) as error:
            _log.warning("Language %s is switched off: %s", code, error)
            continue
        merged = dict(english)
        merged.update({key: value for key, value in own.items() if key in english and value.strip()})
        texts[code] = merged
    return texts


TEXTS = load()

# Only the languages that actually loaded are offered in the menu
AVAILABLE_LANGUAGES = {code: name for code, name in LANGUAGES.items() if code in TEXTS}
