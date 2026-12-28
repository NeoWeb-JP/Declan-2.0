"""Admin-only household settings proxy (personality sliders, FUT-60, FUT-61, FUT-42, FUT-44, FUT-46, FUT-31, FUT-29, FUT-32, FUT-89, FUT-90). Never expose backend tokens to the panel."""
import asyncio
import re

import aiohttp
from aiohttp import web
from homeassistant.components.http import HomeAssistantView
from homeassistant.helpers.aiohttp_client import async_get_clientsession

CHOICES = {"guest_tone": frozenset({"home", "polite"})}
# Keys every backend since 2.14 reports. Newer keys are optional so an older backend still loads.
REQUIRED = frozenset({"guest_tone", "shelve_days", "fresh_lines", "christmas", "wifi_name", "wifi_password"})
_NAME = re.compile(r"(?:[A-Za-z][A-Za-z '-]{0,47})?")
_NAMES = re.compile(r"(?:[A-Za-z][A-Za-z '-]{0,47}(?:, ?[A-Za-z][A-Za-z '-]{0,47}){0,7})?")
# People, pets, guest helpers and home details (Settings -> Household -> People & home).
PATTERNS = {
    "shopping_list": re.compile(r"(?:todo\.[a-z0-9_]{1,100})?"),
    "resident_one_name": _NAME, "resident_two_name": _NAME, "dogs": _NAMES, "cats": _NAMES, "chickens": _NAMES,
    "guest_mode_entity": re.compile(r"(?:input_boolean\.[a-z0-9_]+)?"),
    "guest_register_entity": re.compile(r"(?:input_text\.[a-z0-9_]+)?"),
    "visitors_entity": re.compile(r"(?:input_boolean\.[a-z0-9_]+)?"),
    "weather_entity": re.compile(r"(?:weather\.[a-z0-9_]{1,100})?"),
    "indoor_entity": re.compile(r"(?:(?:climate|sensor)\.[a-z0-9_]{1,100})?"),
    "reminder_notify": re.compile(r"(?:notify\.[a-z0-9_]{1,80}(?:,notify\.[a-z0-9_]{1,80}){0,9})?"),
    "default_country": re.compile(r"(?:[A-Z]{2})?"),
}
QUIET = frozenset({"quiet_volume", "quiet_start", "quiet_end", "quiet_voice", "quiet_weekend",
                   "quiet_weekend_start", "quiet_weekend_end", "quiet_rooms"})
_KIOSK_VOLUME = re.compile(r"number\.[a-z0-9_]{1,100}_assistant_volume")
KEYS = REQUIRED | frozenset(PATTERNS) | QUIET | {"guest_welcome"}
_CLOCK = re.compile(r"(?:[01]\d|2[0-3]):[0-5]\d")
SOURCES = frozenset({"saved", "environment", "default"})
# hass.data key holding the last guest tone read from the backend, for the TTS
# catalogue fallback. Missing means "home", the owner's default.
DATA_KEY = "declan_two_household"


def _valid_rooms(value):
    return (isinstance(value, dict) and len(value) <= 20
            and all(isinstance(entity, str) and _KIOSK_VOLUME.fullmatch(entity) and type(level) is int and 0 <= level <= 100
                    for entity, level in value.items()))


def valid_settings(settings, *, complete=True):
    """Every required key in a backend reply; a save may leave out the FUT-61 keys.

    An older backend has no shopping_list, names or home details yet, so a reply without them is still valid.
    """
    if not isinstance(settings, dict) or not set(settings) <= KEYS or "guest_tone" not in settings:
        return False
    if complete and not REQUIRED <= set(settings):
        return False
    return (settings["guest_tone"] in CHOICES["guest_tone"]
            and ("shelve_days" not in settings or (type(settings["shelve_days"]) is int and 0 <= settings["shelve_days"] <= 30))
            and ("fresh_lines" not in settings or type(settings["fresh_lines"]) is bool)
            and ("quiet_volume" not in settings
                 or (type(settings["quiet_volume"]) is int and 0 <= settings["quiet_volume"] <= 100))
            and ("quiet_voice" not in settings
                 or (type(settings["quiet_voice"]) is int and 5 <= settings["quiet_voice"] <= 100))
            and all(key not in settings or (isinstance(settings[key], str) and bool(_CLOCK.fullmatch(settings[key])))
                    for key in ("quiet_start", "quiet_end", "quiet_weekend_start", "quiet_weekend_end"))
            and all(key not in settings or type(settings[key]) is bool for key in ("quiet_weekend", "guest_welcome"))
            and ("quiet_rooms" not in settings or _valid_rooms(settings["quiet_rooms"]))
            and ("christmas" not in settings or settings["christmas"] in {"auto", "on", "off"})
            and all(name not in settings or (isinstance(settings[name], str) and len(settings[name]) <= 63
                                             and all(" " <= ch <= "~" for ch in settings[name]))
                    for name in ("wifi_name", "wifi_password"))
            and all(key not in settings or (isinstance(settings[key], str) and bool(pattern.fullmatch(settings[key])))
                    for key, pattern in PATTERNS.items()))


SAYS = frozenset({"say_guest_welcome", "quiet_now", "calendar_mute"})


def valid_says(body):
    """Buttons whose reply is what Declan says: the guest welcome, quiet time and the calendar mute."""
    if not isinstance(body, dict) or len(body) != 1 or not set(body) <= SAYS:
        return False
    if "say_guest_welcome" in body:
        return body["say_guest_welcome"] is True
    if "quiet_now" in body:
        return isinstance(body["quiet_now"], str) and body["quiet_now"] in {"on", "off", "normal"}
    return body["calendar_mute"] == "tonight" or (type(body["calendar_mute"]) is int and 0 <= body["calendar_mute"] <= 60)


def _moment(value):
    return value is None or type(value) in (int, float)


def valid_quiet_now(value):
    return value is None or (isinstance(value, dict) and set(value) == {"on", "changes_at", "changed"}
                             and type(value["on"]) is bool and type(value["changed"]) is bool and _moment(value["changes_at"]))


def valid_calendar_mute(value):
    return value is None or (isinstance(value, dict) and set(value) == {"until"} and _moment(value["until"]))


def valid_delete(body):
    target = body.get("delete_line") if isinstance(body, dict) and set(body) == {"delete_line"} else None
    return (isinstance(target, dict) and set(target) == {"key", "line"}
            and all(isinstance(target[name], str) and 0 < len(target[name]) <= 400 for name in ("key", "line")))


def valid_forget(body):
    return (isinstance(body, dict) and set(body) == {"forget_item"} and isinstance(body["forget_item"], str)
            and 0 < len(body["forget_item"]) <= 80)


PERSONALITY_TRAITS = frozenset({"sass", "rudeness", "humour", "slang", "chattiness", "swearing", "insults"})
PERSONALITY_AUDIENCES = frozenset({"household", "guests"})


def _valid_dials(value):
    return (isinstance(value, dict) and set(value) == PERSONALITY_AUDIENCES
            and all(isinstance(value[audience], dict) and set(value[audience]) == PERSONALITY_TRAITS
                    and all(type(level) is int and 1 <= level <= 10 for level in value[audience].values())
                    for audience in PERSONALITY_AUDIENCES))


def valid_personality_change(body):
    """{"save_personality": {"household": {trait: 1-10}, "guests": {trait: 1-10}}}."""
    return isinstance(body, dict) and set(body) == {"save_personality"} and _valid_dials(body["save_personality"])


def valid_personality(value):
    """Personality listing from the backend, or None when it couldn't be read."""
    if value is None:
        return True
    return (isinstance(value, dict) and _valid_dials(value.get("settings"))
            and isinstance(value.get("sources"), dict) and set(value["sources"]) == PERSONALITY_AUDIENCES
            and set(value["sources"].values()) <= {"saved", "default"}
            and isinstance(value.get("traits"), list) and set(value["traits"]) == PERSONALITY_TRAITS
            and isinstance(value.get("labels"), dict) and set(value["labels"]) == PERSONALITY_TRAITS
            and all(isinstance(label, str) and len(label) <= 40 for label in value["labels"].values())
            and ("forgotten" not in value or value["forgotten"] is None or type(value["forgotten"]) is int))


USUAL_WINDOWS = frozenset({"morning", "afternoon", "evening", "night", "any"})


def _usual_room(value):
    return isinstance(value, str) and 0 < len(value) <= 40


def valid_usual_change(body):
    """FUT-44: {"save_usual": {room, window, steps}} or {"forget_usual": {room, window}}."""
    if not isinstance(body, dict) or len(body) != 1 or not set(body) <= {"save_usual", "forget_usual"}:
        return False
    target = next(iter(body.values()))
    if not isinstance(target, dict) or not _usual_room(target.get("room")) or target.get("window") not in USUAL_WINDOWS:
        return False
    if "forget_usual" in body:
        person = target.get("person", "")
        return (set(target) in ({"room", "window"}, {"room", "window", "person"})
                and isinstance(person, str) and len(person) <= 40)
    steps = target.get("steps")
    return (set(target) == {"room", "window", "steps"} and isinstance(steps, list) and 0 < len(steps) <= 5
            and all(isinstance(step, str) and 0 < len(step) <= 80 for step in steps))


def valid_usuals(value):
    if value is None:
        return True
    return (isinstance(value, list) and len(value) <= 100
            and all(isinstance(row, dict) and _usual_room(row.get("room")) and row.get("window") in USUAL_WINDOWS
                    and isinstance(row.get("steps"), list) and all(isinstance(step, str) for step in row["steps"])
                    and isinstance(row.get("saved_at"), (int, float))
                    and isinstance(row.get("person", ""), str) for row in value))


THEME_KEYS = frozenset({"save_theme", "save_joint_theme", "theme_satellite", "theme_delay", "try_theme"})


def _valid_joint(value):
    return (isinstance(value, dict) and set(value) == {"media_id", "enabled"}
            and isinstance(value["media_id"], str) and len(value["media_id"]) <= 300
            and type(value["enabled"]) is bool)


def valid_theme_change(body):
    """FUT-46: {"save_theme": {person, media_id, enabled, and optionally together and guest}},
    {"theme_satellite": str}, {"theme_delay": seconds},
    {"save_joint_theme": {media_id, enabled}} or {"try_theme": person or "joint"}."""
    if not isinstance(body, dict) or len(body) != 1:
        return False
    if "theme_satellite" in body:
        value = body["theme_satellite"]
        return isinstance(value, str) and (value == "" or bool(re.fullmatch(r"assist_satellite\.[a-z0-9_]{1,80}", value)))
    if "theme_delay" in body:
        return type(body["theme_delay"]) is int and 0 <= body["theme_delay"] <= 120
    if "try_theme" in body:
        return isinstance(body["try_theme"], str) and bool(
            re.fullmatch(r"joint|person\.[a-z0-9_]{1,80}", body["try_theme"]))
    if "save_joint_theme" in body:
        return _valid_joint(body["save_joint_theme"])
    target = body.get("save_theme")
    return (isinstance(target, dict) and set(target) - {"together", "guest"} == {"person", "media_id", "enabled"}
            and all(type(target.get(key, False)) is bool for key in ("together", "guest"))
            and isinstance(target["person"], str) and bool(re.fullmatch(r"person\.[a-z0-9_]{1,80}", target["person"]))
            and isinstance(target["media_id"], str) and len(target["media_id"]) <= 300
            and type(target["enabled"]) is bool)


def valid_themes(value):
    if value is None:
        return True
    return (isinstance(value, dict) and isinstance(value.get("satellite"), str)
            and (type(value.get("delay", 40)) is int)
            and ("joint" not in value or _valid_joint(value["joint"]))
            and isinstance(value.get("people"), list) and len(value["people"]) <= 50
            and all(isinstance(row, dict) and isinstance(row.get("person"), str) and isinstance(row.get("name"), str)
                    and isinstance(row.get("media_id"), str) and type(row.get("enabled")) is bool
                    and type(row.get("home")) is bool for row in value["people"]))


HOUSE_INFO_KEYS = frozenset({"car_name", "car_battery", "car_in_sunrise", "briefing", "calendars", "bins",
                             "briefing_in_good_morning", "calendar_announcements", "morning_greeting",
                             "morning_music", "announce_where_people_are", "bin_night", "leave_now"})
BRIEFING_ITEMS = frozenset({"weather", "calendar", "dinner", "car", "bins"})


def _items(value):
    return [item.strip() for item in value.split(",") if item.strip()]


def _valid_house_value(key, value):
    if key == "car_name":
        return isinstance(value, str) and bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 '\-]{0,29}", value))
    if key == "car_battery":
        return isinstance(value, str) and (value == "" or bool(re.fullmatch(r"sensor\.[a-z0-9_]{1,100}", value)))
    if key in {"car_in_sunrise", "briefing_in_good_morning", "calendar_announcements", "morning_greeting",
               "announce_where_people_are", "bin_night", "leave_now"}:
        return type(value) is bool
    if key == "morning_music":
        return isinstance(value, str) and bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 '&,.\-]{0,59}", value))
    if key == "briefing":
        return isinstance(value, str) and len(value) <= 60 and set(_items(value)) <= BRIEFING_ITEMS
    if key == "calendars":
        return isinstance(value, str) and len(value) <= 600 and all(
            re.fullmatch(r"(?:calendar\.[a-z0-9_]{1,100}|icloud\.[a-z0-9_]{1,60})", item) for item in _items(value))
    if key == "bins":
        return isinstance(value, str) and (value == "" or bool(re.fullmatch(r"(?:(?:calendar|sensor)\.[a-z0-9_]{1,100}|icloud\.[a-z0-9_]{1,60})", value)))
    return False


def valid_house_info_change(body):
    """#834 P2: {"save_house_info": {...}} with any of HOUSE_INFO_KEYS (car FUT-31, briefing FUT-29)."""
    target = body.get("save_house_info") if isinstance(body, dict) and set(body) == {"save_house_info"} else None
    return (isinstance(target, dict) and bool(target) and set(target) <= HOUSE_INFO_KEYS
            and all(_valid_house_value(key, value) for key, value in target.items()))


def valid_house_info(value):
    if value is None:
        return True
    settings = value.get("settings") if isinstance(value, dict) else None
    sources = value.get("sources") if isinstance(value, dict) else None
    return (isinstance(settings, dict) and set(settings) == HOUSE_INFO_KEYS
            and all(_valid_house_value(key, item) for key, item in settings.items())
            and isinstance(sources, dict) and set(sources) == HOUSE_INFO_KEYS and set(sources.values()) <= SOURCES)


RENEWAL_KEYS = frozenset({"save_renewals", "renewals_connect", "renewals_callback", "renewals_client",
                          "renewals_check"})
RENEWAL_SETTINGS = {"enabled": bool, "notify": str, "client_id": str, "redirect_uri": str, "ignore": list,
                    "twentyi_key": str, "client_secret": str}


def valid_renewals_change(body):
    """FUT-89: domain renewal settings. The backend checks the values; this checks the shape."""
    if not isinstance(body, dict) or len(body) != 1 or not set(body) <= RENEWAL_KEYS:
        return False
    value = next(iter(body.values()))
    if "save_renewals" in body:
        return (isinstance(value, dict) and bool(value) and set(value) <= set(RENEWAL_SETTINGS)
                and all(type(item) is RENEWAL_SETTINGS[key] for key, item in value.items())
                and all(len(item) <= 300 for item in value.values() if isinstance(item, str))
                and (not isinstance(value.get("ignore"), list) or (
                    len(value["ignore"]) <= 200 and all(isinstance(item, str) and len(item) <= 253
                                                        for item in value["ignore"]))))
    if "renewals_callback" in body:
        return isinstance(value, str) and 0 < len(value) <= 3000
    if "renewals_client" in body:
        return (isinstance(value, dict) and set(value) == {"domain", "customer_id"}
                and isinstance(value["domain"], str) and len(value["domain"]) <= 253
                and isinstance(value["customer_id"], str) and bool(re.fullmatch(r"\d{0,20}", value["customer_id"])))
    return value is True  # renewals_connect, renewals_check


PAPRIKA_KEYS = frozenset({"paprika_status", "paprika_sync"})
DUPLICATE_KEYS = frozenset({"paprika_duplicates", "paprika_trash", "paprika_bins", "paprika_bin_status"})
_RECIPE_UID = re.compile(r"[A-Za-z0-9-]{1,64}")


def valid_paprika_change(body):
    """Settings -> Paprika: read the status, Sync now, Find duplicates, or bin one recipe."""
    if not (isinstance(body, dict) and len(body) == 1):
        return False
    if set(body) <= PAPRIKA_KEYS or set(body) <= {"paprika_duplicates", "paprika_bin_status"}:
        return next(iter(body.values())) is True
    if "paprika_bins" in body:
        value = body["paprika_bins"]
        return (isinstance(value, list) and 0 < len(value) <= 200
                and all(isinstance(uid, str) and bool(_RECIPE_UID.fullmatch(uid)) for uid in value))
    value = body.get("paprika_trash")
    return isinstance(value, str) and bool(_RECIPE_UID.fullmatch(value))


def valid_binning(value):
    """The background bin job: how many are left, which went, which were skipped, and any wait."""
    return (isinstance(value, dict) and set(value) == {"running", "left", "binned", "skipped", "waiting", "problem"}
            and type(value["running"]) is bool and _text(value["problem"], 200)
            and all(type(value[key]) is int and value[key] >= 0 for key in ("left", "waiting"))
            and all(isinstance(value[key], list) and len(value[key]) <= 200
                    and all(isinstance(uid, str) and bool(_RECIPE_UID.fullmatch(uid)) for uid in value[key])
                    for key in ("binned", "skipped")))


def _text(value, limit):
    return isinstance(value, str) and len(value) <= limit


def valid_duplicates(value):
    """Find duplicates' groups (names, ratings and counts only), or None when Paprika can't be reached."""
    if value is None:
        return True
    if not (isinstance(value, dict) and set(value) == {"groups", "checked", "complete", "ready"}
            and type(value["checked"]) is int and value["checked"] >= 0
            and type(value["complete"]) is bool and type(value["ready"]) is bool
            and isinstance(value["groups"], list) and len(value["groups"]) <= 200):
        return False
    for group in value["groups"]:
        if not (isinstance(group, dict) and set(group) == {"match", "recipes"}
                and group["match"] in {"name", "ingredients"} and isinstance(group["recipes"], list)
                and 2 <= len(group["recipes"]) <= 10):
            return False
        for recipe in group["recipes"]:
            if not (isinstance(recipe, dict) and set(recipe) == {"uid", "name", "rating", "favourite", "categories",
                                                                  "total_time", "ingredients", "keep"}
                    and isinstance(recipe["uid"], str) and bool(_RECIPE_UID.fullmatch(recipe["uid"]))
                    and _text(recipe["name"], 200) and _text(recipe["total_time"], 60)
                    and type(recipe["rating"]) is int and 0 <= recipe["rating"] <= 5
                    and type(recipe["ingredients"]) is int and recipe["ingredients"] >= 0
                    and type(recipe["favourite"]) is bool and type(recipe["keep"]) is bool
                    and isinstance(recipe["categories"], list) and len(recipe["categories"]) <= 5
                    and all(_text(name, 60) for name in recipe["categories"])):
                return False
    return True


def valid_trashed(data):
    """A bin reply: {"trashed": {"uid", "name"}} or {"trashed": None, "problem": "..."}."""
    if not isinstance(data, dict) or "trashed" not in data:
        return False
    trashed = data["trashed"]
    if trashed is None:
        return set(data) == {"trashed", "problem"} and _text(data["problem"], 200)
    return (set(data) == {"trashed"} and isinstance(trashed, dict) and set(trashed) == {"uid", "name"}
            and isinstance(trashed["uid"], str) and bool(_RECIPE_UID.fullmatch(trashed["uid"]))
            and _text(trashed["name"], 200))


def valid_paprika(value):
    """The Paprika library status, or None when Paprika can't be reached."""
    if value is None:
        return True
    return (isinstance(value, dict)
            and set(value) <= {"recipes", "ready", "syncing", "last_synced", "reports_last_synced", "problem",
                               "duplicates", "maybe_duplicates", "counting"}
            and all(value.get(key) is None or (type(value[key]) is int and value[key] >= 0)
                    for key in ("duplicates", "maybe_duplicates"))
            and type(value.get("counting", False)) is bool
            and type(value.get("recipes")) is int and value["recipes"] >= 0
            and all(type(value.get(key)) is bool for key in ("ready", "syncing", "reports_last_synced"))
            and (value.get("last_synced") is None or (isinstance(value["last_synced"], str)
                                                      and len(value["last_synced"]) <= 40))
            and ("problem" not in value or (isinstance(value["problem"], str) and len(value["problem"]) <= 200)))


def valid_renewals(value):
    """The backend's renewals listing (never any secret), or None when it couldn't be read."""
    if value is None:
        return True
    if not isinstance(value, dict):
        return False
    settings, configured = value.get("settings"), value.get("configured")
    rows, customers = value.get("renewals"), value.get("customers")
    return (isinstance(settings, dict) and type(settings.get("enabled")) is bool
            and all(isinstance(settings.get(key), str) for key in ("notify", "client_id", "redirect_uri"))
            and isinstance(settings.get("ignore"), list) and all(isinstance(item, str) for item in settings["ignore"])
            and isinstance(settings.get("corrections"), dict)
            and isinstance(configured, dict) and all(type(flag) is bool for flag in configured.values())
            and (value.get("checked_at") is None or isinstance(value.get("checked_at"), (int, float)))
            and isinstance(value.get("error"), str) and type(value.get("reconnect")) is bool
            and isinstance(rows, list) and len(rows) <= 500
            and all(isinstance(row, dict) and all(isinstance(row.get(key), str) for key in (
                "domain", "expiry", "client", "customer_id", "status", "label", "detail"))
                and type(row.get("days")) is int for row in rows)
            and isinstance(customers, list) and len(customers) <= 500
            and all(isinstance(row, dict) and isinstance(row.get("id"), str) and isinstance(row.get("name"), str)
                    for row in customers))


HEATING_SETTINGS = frozenset({"enabled", "between", "periods"})
HEATING_KEYS = frozenset({"save_heating", "heating_control"})
HEATING_COMMANDS = frozenset({"hold", "resume", "boost", "stop_boost"})
HEATING_TIME = re.compile(r"(?:[01]\d|2[0-3]):[0-5]\d")
HEATING_STATUS_NUMBERS = ("current", "target", "held", "requested", "requested_min", "requested_max",
                          "requested_step", "ha_schedule")
HEATING_STATUS_TEXT = ("mode", "action", "hold_until", "boost_until")


def _heating_temperature(value):
    return type(value) in (int, float) and 5 <= value <= 32


def _heating_number(value):
    return value is None or type(value) in (int, float)


def _heating_period(period):
    return (isinstance(period, dict) and set(period) == {"days", "start", "end", "temperature"}
            and isinstance(period["days"], list) and 0 < len(period["days"]) <= 7
            and all(type(day) is int and 0 <= day <= 6 for day in period["days"])
            and all(isinstance(period[key], str) and HEATING_TIME.fullmatch(period[key]) for key in ("start", "end"))
            and _heating_temperature(period["temperature"]))


def valid_heating_change(body):
    """FUT-90: heating schedule settings or a controller command. The backend checks the details."""
    if not isinstance(body, dict) or len(body) != 1 or not set(body) <= HEATING_KEYS:
        return False
    value = next(iter(body.values()))
    if "heating_control" in body:
        return (isinstance(value, dict) and value.get("command") in HEATING_COMMANDS
                and (set(value) == {"command"} or (value["command"] == "hold"
                                                   and set(value) == {"command", "temperature"}
                                                   and _heating_temperature(value["temperature"]))))
    return (isinstance(value, dict) and bool(value) and set(value) <= HEATING_SETTINGS
            and ("enabled" not in value or type(value["enabled"]) is bool)
            and ("between" not in value or _heating_temperature(value["between"]))
            and ("periods" not in value or (isinstance(value["periods"], list) and len(value["periods"]) <= 42
                                            and all(_heating_period(item) for item in value["periods"]))))


def valid_heating(value):
    """The backend's heating listing, or None when it couldn't be read."""
    if value is None:
        return True
    if not isinstance(value, dict):
        return False
    settings, schedule, status = value.get("settings"), value.get("schedule"), value.get("status")
    return (isinstance(settings, dict) and type(settings.get("enabled")) is bool
            and _heating_temperature(settings.get("between"))
            and isinstance(settings.get("periods"), list) and len(settings["periods"]) <= 42
            and all(_heating_period(item) for item in settings["periods"])
            and isinstance(value.get("error"), str) and _heating_number(value.get("published_at"))
            and isinstance(value.get("script_change"), str) and len(value["script_change"]) <= 2000
            and isinstance(schedule, dict) and _heating_number(schedule.get("temperature"))
            and _heating_number(schedule.get("next")) and type(schedule.get("period")) is bool
            and isinstance(schedule.get("until"), str)
            and (status is None or (isinstance(status, dict)
                                    and all(_heating_number(status.get(key)) for key in HEATING_STATUS_NUMBERS)
                                    and all(isinstance(status.get(key), str) for key in HEATING_STATUS_TEXT)
                                    and all(type(status.get(key)) is bool for key in ("hold", "boost", "declan_fresh"))
                                    and status.get("linked") in (True, False, None))))


SATELLITE_CAPABILITIES = frozenset({"audio", "announce", "reply", "screen"})


def valid_satellites(value):
    """An older Declan server still lists the satellites; the panel no longer shows them."""
    if value is None:
        return True

    def flags(item, partial):
        # A server from 2.15 to the Kiosk Satellite switch still reports the old "dip" setting.
        known = SATELLITE_CAPABILITIES | {"dip"}
        return (isinstance(item, dict) and (set(item) <= known if partial
                                            else set(item) in (SATELLITE_CAPABILITIES, known))
                and all(type(flag) is bool for flag in item.values()))
    return (isinstance(value, list) and len(value) <= 40
            and all(isinstance(row, dict) and isinstance(row.get("entity_id"), str) and isinstance(row.get("area"), str)
                    and isinstance(row.get("name"), str) and isinstance(row.get("state"), str)
                    and flags(row.get("detected"), False) and flags(row.get("capabilities"), False)
                    and flags(row.get("overrides"), True) for row in value))


def valid_whereabouts(value):
    if value is None:
        return True
    return (isinstance(value, list) and len(value) <= 500
            and all(isinstance(row, dict) and isinstance(row.get("item"), str) and isinstance(row.get("place"), str)
                    and isinstance(row.get("saved_at"), (int, float)) for row in value))


def valid_pantry(value):
    """Pantry stock listing (FUT-76), or None when the backend couldn't read it."""
    if value is None:
        return True
    return (isinstance(value, list) and len(value) <= 300
            and all(isinstance(row, dict) and isinstance(row.get("item"), str) and isinstance(row.get("unit"), str)
                    and type(row.get("count")) is int and type(row.get("minimum")) is int
                    and isinstance(row.get("updated_at"), (int, float)) for row in value))


def valid_generated(value):
    """Generated lines listing, or None when the backend couldn't read it."""
    if value is None:
        return True
    return (isinstance(value, dict) and isinstance(value.get("lines"), list) and len(value["lines"]) <= 5000
            and all(isinstance(row, dict) and isinstance(row.get("key"), str) and isinstance(row.get("line"), str)
                    and isinstance(row.get("created"), (int, float)) for row in value["lines"])
            and all(type(value.get(name)) is int for name in ("spent_micro_usd", "budget_micro_usd")))


def remember(hass, settings):
    hass.data[DATA_KEY] = dict(settings)


def guest_tone(hass):
    stored = getattr(hass, "data", {}).get(DATA_KEY, {})  # guest_tone only
    tone = stored.get("guest_tone") if isinstance(stored, dict) else None
    return tone if tone in CHOICES["guest_tone"] else "home"


def quiet_settings(hass):
    """(start, end, voice level in percent) of quiet hours, as last read from the backend."""
    stored = getattr(hass, "data", {}).get(DATA_KEY, {})
    stored = stored if isinstance(stored, dict) else {}
    return stored.get("quiet_start", "23:00"), stored.get("quiet_end", "07:00"), stored.get("quiet_voice", 20)


async def refresh_until_read(hass, entry, waits=(30, 120, 600)):
    """At startup, keep trying for a while: after a power cut Home Assistant can be up before Declan."""
    for wait in waits:
        if await refresh(hass, entry):
            return
        await asyncio.sleep(wait)
    await refresh(hass, entry)


async def refresh(hass, entry):
    """Best effort: read the backend's household settings into hass.data. True when that worked."""
    try:
        session = async_get_clientsession(hass)
        async with session.get(entry.data["url"] + "/api/settings/household",
                               headers={"Authorization": f"Bearer {entry.data['token']}"},
                               timeout=aiohttp.ClientTimeout(total=10), allow_redirects=False) as response:
            if response.status != 200:
                return False
            data = await response.json(content_type="application/json")
    except (aiohttp.ClientError, TimeoutError, ValueError, KeyError, TypeError, AttributeError):
        return False
    if isinstance(data, dict) and valid_settings(data.get("settings")):
        remember(hass, data["settings"])
        return True
    return False


class DeclanHouseholdView(HomeAssistantView):
    url = "/api/declan_two/household"
    name = "api:declan_two:household"
    requires_auth = True

    async def get(self, request):
        return await self._relay(request)

    async def post(self, request):
        if request.content_type != "application/json" or request.content_length is None or not 0 < request.content_length <= 4096:
            return web.json_response({"error": "Invalid content"}, status=400)
        try:
            body = await request.json()
        except (ValueError, TypeError):
            return web.json_response({"error": "Invalid JSON"}, status=400)
        if (valid_delete(body) or valid_forget(body) or valid_usual_change(body) or valid_theme_change(body)
                or valid_house_info_change(body)
                or valid_personality_change(body) or valid_renewals_change(body)
                or valid_heating_change(body) or valid_paprika_change(body) or valid_says(body)):
            return await self._relay(request, body)
        if not isinstance(body, dict) or set(body) != {"settings"} or not valid_settings(body["settings"], complete=False):
            return web.json_response({"error": "Invalid settings"}, status=400)
        return await self._relay(request, body)

    async def _relay(self, request, body=None):
        user = request.get("hass_user")
        if user is None or not user.is_admin:
            return web.json_response({"error": "Admin required"}, status=403)
        hass = request.app["hass"]
        entries = hass.config_entries.async_entries("declan_two")
        if len(entries) != 1:
            return web.json_response({"error": "Not configured"}, status=503)
        entry = entries[0]
        try:
            session = async_get_clientsession(hass)
            url = entry.data["url"] + "/api/settings/household"
            kwargs = {"headers": {"Authorization": f"Bearer {entry.data['token']}"},
                      # Find duplicates reads every recipe through Home Assistant, 50 at a time.
                      "timeout": aiohttp.ClientTimeout(total=60 if body and set(body) & {"paprika_duplicates", "say_guest_welcome"} else 10),
                      "allow_redirects": False}
            async with (session.get(url, **kwargs) if body is None else session.post(url, json=body, **kwargs)) as response:
                if body is not None and (
                        (response.status == 400 and set(body) & (RENEWAL_KEYS | HEATING_KEYS))
                        or (response.status == 503 and set(body) & HEATING_KEYS)):
                    # FUT-89: say what's wrong ("Click Connect QuickBooks again"), not just "invalid".
                    try:
                        problem = (await response.json(content_type="application/json")).get("error")
                    except (aiohttp.ClientError, ValueError, TypeError, AttributeError):
                        problem = None
                    return web.json_response({"error": problem[:300] if isinstance(problem, str) else "Invalid settings"},
                                             status=400)
                if response.status != 200:
                    return web.json_response({"error": "Invalid settings" if response.status == 400 else "Backend unavailable"},
                                             status=400 if response.status == 400 else 502)
                data = await response.json(content_type="application/json")
                if body is not None and set(body) & SAYS:
                    if (not isinstance(data, dict) or not isinstance(data.get("said"), str)
                            or not valid_quiet_now(data.get("quiet_now")) or not valid_calendar_mute(data.get("calendar_mute"))):
                        raise ValueError("Invalid response")
                    return web.json_response({"said": data["said"][:1000],
                                              **{key: data[key] for key in ("quiet_now", "calendar_mute") if key in data}},
                                             headers={"Cache-Control": "no-store"})
                if body is not None and "forget_item" in body:
                    if not isinstance(data, dict) or type(data.get("forgotten")) is not bool:
                        raise ValueError("Invalid response")
                    return web.json_response({"forgotten": data["forgotten"]}, headers={"Cache-Control": "no-store"})
                if body is not None and "save_usual" in body:
                    steps = data.get("steps") if isinstance(data, dict) else None
                    if data.get("saved") is not True or not isinstance(steps, list) or not all(
                            isinstance(step, str) for step in steps):
                        raise ValueError("Invalid response")
                    return web.json_response({"saved": True, "steps": steps}, headers={"Cache-Control": "no-store"})
                if body is not None and "save_house_info" in body:
                    if not isinstance(data, dict) or data.get("saved") is not True or not valid_house_info(
                            data.get("house_info")) or data.get("house_info") is None:
                        raise ValueError("Invalid response")
                    return web.json_response({"saved": True, "house_info": data["house_info"]},
                                             headers={"Cache-Control": "no-store"})
                if body is not None and set(body) & THEME_KEYS:
                    if not isinstance(data, dict) or not (data.get("saved") is True or data.get("played") is True):
                        raise ValueError("Invalid response")
                    reply = {key: data[key] for key in ("saved", "played", "satellite", "theme", "delay", "joint") if key in data}
                    return web.json_response(reply, headers={"Cache-Control": "no-store"})
                if body is not None and set(body) & HEATING_KEYS:
                    if (not isinstance(data, dict) or data.get("saved") is not True or data.get("heating") is None
                            or not valid_heating(data["heating"])):
                        raise ValueError("Invalid response")
                    return web.json_response({"saved": True, "heating": data["heating"]},
                                             headers={"Cache-Control": "no-store"})
                if body is not None and "paprika_duplicates" in body:
                    if not isinstance(data, dict) or "duplicates" not in data or not valid_duplicates(data["duplicates"]):
                        raise ValueError("Invalid response")
                    return web.json_response({"duplicates": data["duplicates"]}, headers={"Cache-Control": "no-store"})
                if body is not None and set(body) & {"paprika_bins", "paprika_bin_status"}:
                    if not isinstance(data, dict) or not valid_binning(data.get("binning")):
                        raise ValueError("Invalid response")
                    return web.json_response({"binning": data["binning"]}, headers={"Cache-Control": "no-store"})
                if body is not None and "paprika_trash" in body:
                    if not valid_trashed(data):
                        raise ValueError("Invalid response")
                    return web.json_response(data, headers={"Cache-Control": "no-store"})
                if body is not None and set(body) & PAPRIKA_KEYS:
                    if not isinstance(data, dict) or "paprika" not in data or not valid_paprika(data["paprika"]):
                        raise ValueError("Invalid response")
                    reply = {key: data[key] for key in ("started", "paprika") if key in data}
                    return web.json_response(reply, headers={"Cache-Control": "no-store"})
                if body is not None and set(body) & RENEWAL_KEYS:
                    link = data.get("authorize_url") if isinstance(data, dict) else None
                    if (not isinstance(data, dict) or data.get("renewals") is None or not valid_renewals(data["renewals"])
                            or (link is not None and not (isinstance(link, str) and link.startswith(
                                "https://appcenter.intuit.com/connect/oauth2?") and len(link) <= 2000))):
                        raise ValueError("Invalid response")
                    reply = {key: data[key] for key in ("saved", "started", "authorize_url", "renewals") if key in data}
                    return web.json_response(reply, headers={"Cache-Control": "no-store"})
                if body is not None and "save_personality" in body:
                    personality = data.get("personality") if isinstance(data, dict) else None
                    if data.get("saved") is not True or personality is None or not valid_personality(personality):
                        raise ValueError("Invalid response")
                    reply = {key: personality[key] for key in ("settings", "sources", "traits", "labels", "forgotten")
                             if key in personality}
                    return web.json_response({"saved": True, "personality": reply},
                                             headers={"Cache-Control": "no-store"})
                if body is not None and "forget_usual" in body:
                    if not isinstance(data, dict) or type(data.get("forgotten")) is not bool:
                        raise ValueError("Invalid response")
                    return web.json_response({"forgotten": data["forgotten"]}, headers={"Cache-Control": "no-store"})
                if body is not None and "delete_line" in body:
                    if not isinstance(data, dict) or type(data.get("deleted")) is not bool:
                        raise ValueError("Invalid response")
                    return web.json_response({"deleted": data["deleted"]}, headers={"Cache-Control": "no-store"})
                sources = data.get("sources") if isinstance(data, dict) else None
                if (not valid_settings(data.get("settings")) or not isinstance(sources, dict)
                        or set(sources) != set(data["settings"]) or not set(sources.values()) <= SOURCES
                        or not valid_generated(data.get("generated"))
                        or not valid_whereabouts(data.get("whereabouts"))
                        or not valid_pantry(data.get("pantry"))
                        or not valid_usuals(data.get("usuals"))
                        or not valid_themes(data.get("themes"))
                        or not valid_quiet_now(data.get("quiet_now"))
                        or not valid_calendar_mute(data.get("calendar_mute"))
                        or not valid_house_info(data.get("house_info"))
                        or not valid_satellites(data.get("satellites"))
                        or not valid_renewals(data.get("renewals"))
                        or not valid_heating(data.get("heating"))
                        or not valid_personality(data.get("personality"))):
                    raise ValueError("Invalid response")
                remember(hass, data["settings"])
                payload = {"settings": data["settings"], "sources": sources}
                for extra in ("generated", "whereabouts", "pantry", "usuals", "themes", "house_info", "renewals",
                              "heating", "quiet_now", "calendar_mute"):
                    if extra in data:
                        payload[extra] = data[extra]
                if isinstance(data.get("personality"), dict):
                    payload["personality"] = {key: data["personality"][key] for key in
                                              ("settings", "sources", "traits", "labels")}
                return web.json_response(payload, headers={"Cache-Control": "no-store"})
        except (aiohttp.ClientError, TimeoutError, ValueError, KeyError, TypeError, AttributeError):
            return web.json_response({"error": "Backend unavailable"}, status=502)
