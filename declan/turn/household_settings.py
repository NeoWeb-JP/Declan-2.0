"""Household settings, editable in Settings -> Household (FUT-60, FUT-61, #834).

guest_tone: which lines Declan uses while Guest Mode is on or visitors are
present. "home" (the owner's choice, 21 Nov 2026) keeps his full sass with
guests; "polite" uses the separate guest line set, as before 2.14. This only
changes the wording. Guest Mode authority (sensitive confirmations, private
answers) never depends on it.

shelve_days: once a sass line, roast or response has been said, it rests for
this many days before Declan uses it again (0 turns resting off).

fresh_lines: when a category runs low on rested lines, Declan writes new ones
in the background with the AI, within a small monthly budget.

christmas: "auto" (1 December to 2 January), "on" or "off" (FUT-59). Saying
"Christmas mode on/off" saves "on"/"off".

shopping_list: empty (the default) means Declan's own shopping list, sorted
into aisles, with the Shopping page in Home Assistant for use in the shop. A
Home Assistant to-do list (todo.*) here makes that list "the shopping list"
instead. The pantry (FUT-76) adds to whichever it is when something runs low.

wifi_name / wifi_password: the guest Wi-Fi Declan reads out when asked
(empty until set; the password is stored here in plain text, so use a guest
network).

People and pets: resident_one_name (the cook) and resident_two_name fill
{resident_one} and {resident_two}. dogs, cats and chickens each list names
separated by commas ("Scout, Rex"): {pet_dog}, {pet_cat} and {chicken} say one
of them, {chickens} says them all. Empty uses generic wording ("the dog").

Guests: guest_mode_entity, guest_register_entity and visitors_entity are the
Home Assistant helpers for Guest Mode, the guest names and "visitors present".

These eight are kept with Declan's other saved server settings (so settings
export and import carry them); saving one empty goes back to the environment
variable or the built-in default.

Home: weather_entity and indoor_entity are the weather and indoor temperature
entities; reminder_notify lists the notify services that also get reminders on
phones; default_country is the two-letter country used when a place name is
ambiguous.

quiet_start / quiet_end: quiet hours, as HH:MM in house time (23:00 to 07:00 by
default). They may cross midnight; the same time twice means no quiet hours.
Declan doesn't announce, use the intercom, or play entrance themes in them, and
speaks more quietly.

quiet_weekend, quiet_weekend_start / quiet_weekend_end: when quiet_weekend is on,
Friday and Saturday nights use these hours instead (declan.turn.quiet_time).

quiet_rooms: {"number.<kiosk>_assistant_volume": percent}, for kiosks that don't
use quiet_volume. 0 leaves that kiosk alone.

guest_welcome: when Guest mode comes on, Declan tells the guests how the house
works, once (declan.ha.guest_welcome).

quiet_volume: in quiet hours each Kiosk Satellite's Assistant volume is turned
down to this percentage and put back afterwards (declan.ha.quiet_volume). 0,
the default, leaves the volume alone.

quiet_voice: in quiet hours the integration plays Declan's own speech at this
percentage of its usual loudness (20 by default), on top of quiet_volume. Never
0, so an overnight safety announcement can always be heard.

A value saved in Settings wins, then the environment variable, then the default.
"""
import json
import os
import re
import sqlite3
from pathlib import Path

GUEST_TONES = ("home", "polite")
CHRISTMAS = ("auto", "on", "off")
ENVIRONMENT = {"guest_tone": "DECLAN_GUEST_TONE", "shelve_days": "DECLAN_SHELVE_DAYS",
               "fresh_lines": "DECLAN_FRESH_LINES", "christmas": "DECLAN_CHRISTMAS_MODE",
               "wifi_name": "DECLAN_WIFI_NAME", "wifi_password": "DECLAN_WIFI_PASSWORD",
               "shopping_list": "DECLAN_SHOPPING_LIST", "quiet_volume": "DECLAN_QUIET_VOLUME",
               "quiet_start": "DECLAN_QUIET_START", "quiet_end": "DECLAN_QUIET_END",
               "quiet_voice": "DECLAN_QUIET_VOICE",
               "weather_entity": "DECLAN_WEATHER_ENTITY", "indoor_entity": "DECLAN_INDOOR_TEMPERATURE_ENTITY",
               "reminder_notify": "DECLAN_REMINDER_NOTIFY", "default_country": "DECLAN_DEFAULT_COUNTRY"}  # nosec B105 - variable names
# Kept in Declan's saved server settings (declan.core.configuration), not in the JSON file.
SERVER = {"resident_one_name": ("DECLAN_RESIDENT_ONE_NAME", ""),
          "resident_two_name": ("DECLAN_RESIDENT_TWO_NAME", ""),
          "dogs": ("DECLAN_DOG_NAME", ""), "cats": ("DECLAN_CAT_NAME", ""),
          "chickens": ("DECLAN_CHICKEN_NAMES", ""),
          "guest_mode_entity": ("DECLAN_GUEST_MODE_ENTITY", "input_boolean.guest_mode"),
          "guest_register_entity": ("DECLAN_GUEST_REGISTER_ENTITY", "input_text.guests_in_charge"),
          "visitors_entity": ("DECLAN_VISITORS_ENTITY", "input_boolean.visitors_present")}
DEFAULTS: dict[str, object] = {"guest_tone": "home", "shelve_days": 3, "fresh_lines": True,
                               "christmas": "auto", "wifi_name": "", "wifi_password": "", "shopping_list": "",
                               "quiet_volume": 0, "quiet_start": "23:00", "quiet_end": "07:00", "quiet_voice": 20,
                               "quiet_weekend": False, "quiet_weekend_start": "00:00", "quiet_weekend_end": "09:00",
                               "quiet_rooms": {}, "guest_welcome": True,
                               "weather_entity": "weather.forecast_home", "indoor_entity": "climate.home",
                               "reminder_notify": "", "default_country": "GB",
                               **{key: default for key, (_, default) in SERVER.items()}}  # nosec B105 - empty default
HOME = ("weather_entity", "indoor_entity", "reminder_notify", "default_country")
_CLOCK = re.compile(r"(?:[01]\d|2[0-3]):[0-5]\d")
MIN_QUIET_VOICE = 5
_KIOSK_VOLUME = re.compile(r"number\.[a-z0-9_]{1,100}_assistant_volume")
MAX_QUIET_ROOMS = 20
_WIFI_TEXT = re.compile(r"[ -~]{0,63}")
_TODO_ENTITY = re.compile(r"(?:todo\.[a-z0-9_]{1,100})?")
_HOME = {"weather_entity": re.compile(r"weather\.[a-z0-9_]{1,100}"),
         "indoor_entity": re.compile(r"(?:climate|sensor)\.[a-z0-9_]{1,100}"),
         "reminder_notify": re.compile(r"notify\.[a-z0-9_]{1,80}(?:,notify\.[a-z0-9_]{1,80}){0,9}"),
         "default_country": re.compile(r"[A-Z]{2}")}
MAX_SHELVE_DAYS = 30
PATH = Path(__file__).resolve().parents[2] / ".data" / "household-settings.json"
_ON = frozenset({"1", "true", "yes", "on"})
_OFF = frozenset({"0", "false", "no", "off"})


def _valid(key, value):
    if key == "guest_tone":
        return isinstance(value, str) and value in GUEST_TONES
    if key == "shelve_days":
        return type(value) is int and 0 <= value <= MAX_SHELVE_DAYS
    if key in {"fresh_lines", "quiet_weekend", "guest_welcome"}:
        return type(value) is bool
    if key == "quiet_rooms":
        return (isinstance(value, dict) and len(value) <= MAX_QUIET_ROOMS
                and all(isinstance(entity, str) and _KIOSK_VOLUME.fullmatch(entity)
                        and type(level) is int and 0 <= level <= 100 for entity, level in value.items()))
    if key == "quiet_volume":
        return type(value) is int and 0 <= value <= 100
    if key == "quiet_voice":
        return type(value) is int and MIN_QUIET_VOICE <= value <= 100
    if key in {"quiet_start", "quiet_end", "quiet_weekend_start", "quiet_weekend_end"}:
        return isinstance(value, str) and bool(_CLOCK.fullmatch(value))
    if key == "christmas":
        return isinstance(value, str) and value in CHRISTMAS
    if key in {"wifi_name", "wifi_password"}:
        return isinstance(value, str) and bool(_WIFI_TEXT.fullmatch(value))
    if key == "shopping_list":
        return isinstance(value, str) and bool(_TODO_ENTITY.fullmatch(value))
    if key in _HOME:
        return isinstance(value, str) and (not value or bool(_HOME[key].fullmatch(value)))
    if key in SERVER:
        from declan.core import configuration
        return configuration.valid_value(SERVER[key][0], value)
    return False


def _from_environment(key):
    if key in SERVER:
        value = os.environ.get(SERVER[key][0], "").strip()
        return value if value and _valid(key, value) else None
    if key in HOME:
        value = os.environ.get(ENVIRONMENT[key], "").replace(" ", "").strip()
        value = value.upper() if key == "default_country" else value
        return value if value and _valid(key, value) else None
    if key in {"wifi_name", "wifi_password", "shopping_list"}:
        value = os.environ.get(ENVIRONMENT[key], "").strip() if key == "shopping_list" else os.environ.get(ENVIRONMENT[key], "")
        return value if value and _valid(key, value) else None
    if key not in ENVIRONMENT:
        return None  # Settings only
    raw = os.environ.get(ENVIRONMENT[key], "").strip().lower()
    if key in {"guest_tone", "christmas", "quiet_start", "quiet_end"}:
        return raw if _valid(key, raw) else None
    if key in {"shelve_days", "quiet_volume", "quiet_voice"}:
        try:
            number = int(raw)
        except ValueError:
            return None
        return number if _valid(key, number) else None
    return True if raw in _ON else False if raw in _OFF else None


def _saved(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError, OSError):
        return {}
    return data if isinstance(data, dict) else {}


def _server_saved():
    from declan.core import configuration
    try:
        return {key: configuration.saved(variable) for key, (variable, _) in SERVER.items()}
    except (OSError, sqlite3.Error):
        return {}


def listing(path=None, *, server=True):
    """Every household setting with where it came from. server=False skips the names and helpers."""
    saved = {**_saved(PATH if path is None else path), **(_server_saved() if server else {})}
    settings, sources = {}, {}
    for key, default in DEFAULTS.items():
        environment = _from_environment(key)
        if _valid(key, saved.get(key)) and (saved[key] or key not in (*SERVER, *HOME)):
            settings[key], sources[key] = saved[key], "saved"
        elif environment is not None:
            settings[key], sources[key] = environment, "environment"
        else:
            settings[key], sources[key] = default, "default"
    return {"settings": settings, "sources": sources}


def _write(path, values):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(values, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def save(payload, path=None):
    """Save the settings sent. Older panels send only guest_tone; the rest are kept."""
    path = Path(PATH if path is None else path)
    if (not isinstance(payload, dict) or "guest_tone" not in payload or not set(payload) <= set(DEFAULTS)
            or not all(_valid(key, value) for key, value in payload.items())):
        raise ValueError("Choose a guest tone (home or polite), shelve days from 0 to 30, fresh lines on or off, "
                         "Christmas mode auto, on or off, quiet hours as HH:MM, a quiet hours volume from 0 to 100, "
                         "a quiet hours voice level from 5 to 100, a Wi-Fi name and password of up to 63 plain characters, "
                         "a shopping list that is a Home Assistant to-do entity (todo.…) or empty, names of "
                         "letters, spaces, apostrophes and hyphens (up to 8 pets of each kind, separated by "
                         "commas), and Home Assistant entities of the right kind.")
    server = {SERVER[key][0]: value for key, value in payload.items() if key in SERVER}
    payload = {key: value for key, value in payload.items() if key not in SERVER}
    if server:
        from declan.core import configuration
        try:
            configuration.store(server)
        except sqlite3.Error as error:
            raise OSError("Could not save the household names and helpers.") from error
    kept = {key: value for key, value in _saved(path).items()
            if key in DEFAULTS and key not in SERVER and _valid(key, value)}
    _write(path, {**kept, **payload})
    return listing(path)


def home(key, path=None):
    """A home detail saved in Settings -> Household, or None so callers keep their environment fallback."""
    if key not in HOME:
        raise KeyError(key)
    value = _saved(PATH if path is None else path).get(key)
    return value if value and _valid(key, value) else None


def guest_tone(path=None):
    return listing(path, server=False)["settings"]["guest_tone"]


def shelve_days(path=None):
    return listing(path, server=False)["settings"]["shelve_days"]


def quiet_volume(path=None):
    """Percent for the kiosks' Assistant volume in quiet hours; 0 leaves it alone."""
    return listing(path, server=False)["settings"]["quiet_volume"]


def quiet_rooms(path=None):
    """{Assistant volume entity: percent} for the kiosks with their own quiet hours volume."""
    return dict(listing(path, server=False)["settings"]["quiet_rooms"])


def guest_welcome(path=None):
    return listing(path, server=False)["settings"]["guest_welcome"]


def backup(path=None):
    """What's saved on this page, for the settings export. The Wi-Fi password stays out, like other credentials."""
    return {key: value for key, value in _saved(PATH if path is None else path).items()
            if key in DEFAULTS and key not in SERVER and key != "wifi_password" and _valid(key, value)}


def valid_backup(values):
    return (isinstance(values, dict) and all(isinstance(key, str) and key in DEFAULTS and key not in SERVER
                                             and key != "wifi_password" and _valid(key, value)
                                             for key, value in values.items()))


def restore(values, path=None):
    """Replace what's saved with a backup. The Wi-Fi password saved here is kept."""
    if not valid_backup(values):
        raise ValueError("Invalid household settings.")
    path = Path(PATH if path is None else path)
    password = {key: value for key, value in _saved(path).items() if key == "wifi_password"}
    _write(path, {**values, **password})


def fresh_lines(path=None):
    return listing(path, server=False)["settings"]["fresh_lines"]


def guest_lines(guest):
    """True when the gentler (guest) line set is wanted.

    That is Guest Mode on with the polite guest tone, or personality sliders
    (Settings -> Household -> Personality) turned down low for whoever is
    listening.
    """
    if bool(guest) and guest_tone() == "polite":
        return True
    from declan.turn import personality_dials
    return personality_dials.gentle(personality_dials.dials("guests" if guest else "household"))
