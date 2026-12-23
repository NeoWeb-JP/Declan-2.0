"""Guest welcome (FUT-88): when Guest mode comes on, Declan tells the visitors how the house works, once.

He says the guest Wi-Fi's name (the password only when someone asks for it, so
it isn't read out to every room), what to say to him, and tonight's quiet hours.

- Only when Guest mode goes from off to on. Declan starting up, or Home
  Assistant restarting, with it already on says nothing.
- It waits until quiet hours are over and someone is home, for up to 12 hours,
  and is dropped if Guest mode goes off first.
- Not again within 6 hours, so flicking the switch doesn't repeat it.
- On the satellites in the rooms where people are, like calendar announcements.
- Settings -> Household -> Guest welcome switches it off, or says it now.
- "Welcome our guests" gets it as the reply, in the room that heard it.
"""
import json
import logging
import os
import re
import secrets
from datetime import datetime
from pathlib import Path

from declan.ha import calendar_announcements, ha_reads

LOGGER = logging.getLogger(__name__)
PATH = Path(__file__).resolve().parents[2] / ".data" / "guest-welcome.json"
WAIT_SECONDS = 12 * 3600
REPEAT_SECONDS = 6 * 3600
LINES = ("Oh good, visitors. I'm Declan, and I run this place.", "Howzit, guests. I'm Declan. Try not to break anything.",
         "More people to look after. Lekker. I'm Declan, the one who does all the work around here.")
TOPIC = "a short hello from Declan to guests who have just arrived in the house (how things work is said straight after)"
HELP = 'Say "Howzit Declan", then something like "lights on", "play some music", "louder" or "stop".'


_MATCH = re.compile(r"(?:(?:hey |ok |okay )?declan,? )?(?:(?:can|could|would|will) you |please )?"
                    r"(?:(?:welcome|greet|say (?:hello|hi|howzit) to) (?:the |our |my )?(?:guests?|visitors?)|"
                    r"(?:tell|show) (?:the |our |my )?(?:guests?|visitors?) how (?:it all works|it works|you work|this works|to use you))"
                    r"(?:,? please|,? declan)*")


def match(phrase):
    return bool(_MATCH.fullmatch(" ".join(str(phrase or "").casefold().split()).strip(" .!?")))


def _load(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(data, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def _number(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _hello(choose):
    if choose is not None:
        return choose(LINES)
    try:
        from declan.turn import line_freshness
        return line_freshness.pick("guests:welcome", LINES, topic=TOPIC) or LINES[0]
    except Exception:  # noqa: BLE001 - a line store problem must never stop the welcome
        return secrets.choice(LINES)


def compose(*, now=None, choose=None):
    from declan.ha import household_language
    from declan.turn import household_settings, quiet_time
    settings = household_settings.listing(server=False)["settings"]
    parts = [_hello(choose), HELP]
    if settings["wifi_name"] and settings["wifi_password"]:
        parts.append(f"The Wi-Fi is {settings['wifi_name']}. Ask me for the password when you're ready to type it.")
    night = quiet_time.tonight(now)
    if night:
        parts.append(f"Quiet hours are {night[0]:%H:%M} to {night[1]:%H:%M}, so keep it down.")
    return household_language.render(" ".join(parts))


def say(connection, *, now=None, choose=None):
    """Settings' "Say it now" button, and due() below. Returns the text, or "" when no satellite took it."""
    text = compose(now=now, choose=choose)
    return text if calendar_announcements.announce(connection, text) else ""


def due(connection, *, now=None, choose=None, path=None):
    """Watch Guest mode. Called every 15 seconds or so; returns the text said (or "")."""
    from declan.ha import household_entities
    from declan.turn import household_settings, quiet_time
    if connection is None:
        return ""
    path = PATH if path is None else path
    now = now or datetime.now().astimezone()
    stamp = now.timestamp()
    try:
        guest_entity = household_entities.guest_mode()
    except ValueError:
        guest_entity = "input_boolean.guest_mode"
    try:
        house = ha_reads.template(connection, calendar_announcements.house_template(guest_entity), timeout=5)
    except (OSError, ValueError, TypeError, TimeoutError):
        return ""
    guest = house.get("guest") if isinstance(house, dict) else None
    if guest not in {"on", "off"}:
        return ""  # Home Assistant restarting isn't Guest mode changing
    before = _load(path)
    data = dict(before)
    if guest == "off":
        data["waiting"] = None
    elif before.get("guest") == "off":
        said = _number(before.get("said"))
        if household_settings.guest_welcome() and (said is None or stamp - said >= REPEAT_SECONDS):
            data["waiting"] = stamp
    data["guest"] = guest
    waiting = _number(data.get("waiting"))
    ready = False
    if waiting is not None:
        if stamp - waiting > WAIT_SECONDS or not household_settings.guest_welcome():
            data["waiting"] = None
        elif not quiet_time.is_quiet(now) and not calendar_announcements.nobody_home(house):
            ready = True
            data.update(waiting=None, said=stamp)  # used up before speaking, so a slow satellite can't repeat it
    if data != before:
        _save(path, data)
    if not ready:
        return ""
    text = say(connection, now=now, choose=choose)
    LOGGER.info("Guest welcome said" if text else "The guest welcome could not be said on any satellite")
    return text
