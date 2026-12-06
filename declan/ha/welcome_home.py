"""Welcome home (FUT-86, #834).

A Home Assistant automation decides that someone has really got home (for
example a Frigate face match plus their phone) and calls the
``declan_two.welcome`` action with who arrived. Declan says the welcome
himself, in his own voice, on the satellite it names:

- The line comes from the fresh-lines pool (FUT-61), so it follows the
  personality sliders, rests for the household's rest days once said, and is
  topped up by the AI when the pool runs low. The few built-in lines below are
  only examples and a fallback; nothing has to be hard-coded in Home Assistant.
- One person or two get separate pools, and each time of day (morning,
  afternoon, evening, night) has its own, so a morning welcome sounds like a
  morning one.
- ``dog`` adds a second line about the dog coming in too, from its own pool.
- Never during quiet hours (23:00 to 07:00), like entrance themes. A skipped
  welcome isn't said later.
- The room's music dips while Declan speaks (FUT-10).
"""
import re
import secrets
from datetime import datetime

MAX_PEOPLE = 4
_NAME = re.compile(r"[^\W\d_](?:[^\W\d_]|[' .\-]){0,39}")
_SATELLITE = re.compile(r"assist_satellite\.[a-z0-9_]{1,80}")

LINES = {
    "one": (
        "Welcome home, {name}. The house was peaceful. Briefly.",
        "Ah, {name}'s back. Hide the biscuits.",
        "Howzit, {name}. I kept everything running. You're welcome.",
        "{name}, you're home. Try not to break anything for at least an hour.",
        "Look who it is. {name}, {pet_cat} has noticed you and is unimpressed.",
    ),
    "both": (
        "Welcome home, {name}. The peace and quiet was lekker while it lasted.",
        "Ah, the management is back. Howzit, {name}.",
        "{name}, you're home. {pet_cat} would like an explanation for the disturbance.",
        "Both of you at once? Eish. Welcome home, {name}.",
        "Welcome back, {name}. I held the fort, as usual. No applause needed. Some would be nice.",
    ),
    "dog": (
        "And {pet_dog}'s back too, so hide anything edible.",
        "{pet_dog} came along as well. Brace yourselves.",
        "I see {pet_dog} is home. The floors were clean, briefly.",
        "{pet_dog} is back and already on snack patrol.",
    ),
}
_WHO = {"one": "one person", "both": "two or more people together"}


def topic(group, period):
    """Plain words for the fresh-line writer."""
    if group == "dog":
        return ("a second line after a welcome home, about the dog ({pet_dog}) coming in with them; "
                "say nothing about the people")
    return (f"welcoming {_WHO[group]} home in the {period} as they walk in "
            "({name} stands for who just got in; always use {name})")


def period(now=None):
    hour = (now or datetime.now().astimezone()).hour
    if 5 <= hour < 12:
        return "morning"
    return "afternoon" if 12 <= hour < 17 else "evening" if 17 <= hour < 22 else "night"


def names(value):
    """Valid names, in order, without repeats: a list or "Jaco, Edd"."""
    items = value.split(",") if isinstance(value, str) else value if isinstance(value, list) else []
    cleaned = [" ".join(item.split()) for item in items if isinstance(item, str)]
    valid = [name for name in cleaned if _NAME.fullmatch(name)]
    if len(valid) != len(cleaned) or not valid:
        raise ValueError("Say who got home: one to four names.")
    unique = list(dict.fromkeys(valid))
    if len(unique) > MAX_PEOPLE:
        raise ValueError("Say who got home: one to four names.")
    return unique


def _join(items):
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def _pick(key, group, when, choose):
    if choose is not None:
        return choose(LINES[group])
    try:
        from declan.turn import line_freshness
        return line_freshness.pick(key, LINES[group], topic=topic(group, when))
    except Exception:  # noqa: BLE001 - a line store problem must never stop the welcome
        return secrets.choice(LINES[group])


def compose(people, *, dog=False, now=None, choose=None):
    """The welcome for ``people`` (a list of names), with a dog line when ``dog``."""
    group = "one" if len(people) == 1 else "both"
    when = period(now)
    line = _pick(f"welcome:{group}:{when}", group, when, choose)
    who = _join(people)
    if "{name}" in line:
        line = line.replace("{name}", who)
    else:
        line = f"Welcome home, {who}. {line}"  # a generated line that forgot the name still greets them
    parts = [line]
    if dog:
        parts.append(_pick("welcome:dog", "dog", when, choose))
    from declan.ha import household_language
    return " ".join(household_language.render(part) for part in parts)


def target(connection, entity_id):
    """The satellite to speak on: the one asked for, else the entrance-theme satellite."""
    if isinstance(entity_id, str) and entity_id.strip():
        entity_id = entity_id.strip()
        if not _SATELLITE.fullmatch(entity_id):
            raise ValueError("Choose an assist satellite to welcome people on.")
        return entity_id
    from declan.ha import entrance_themes
    chosen = entrance_themes.satellite()
    if not chosen:
        raise ValueError("Choose an assist satellite to welcome people on.")
    return chosen


def welcome(connection, people, *, dog=False, entity_id=None, now=None, choose=None, quiet=None):
    """Say the welcome. Returns the text said, or "" when it was skipped (quiet hours)."""
    people = names(people)
    satellite = target(connection, entity_id)
    if connection is None:
        raise ValueError("Home Assistant isn't configured.")
    if quiet is None:
        from declan.turn import personality_policy
        quiet = personality_policy.quiet_hours(now)
    if quiet:
        return ""
    text = compose(people, dog=bool(dog), now=now, choose=choose)
    from declan.ha import briefing, music_dip
    with music_dip.around(music_dip.caller(connection), [satellite]):
        briefing.ha_reads.call(connection, "/api/services/assist_satellite/announce",
                               {"entity_id": satellite, "message": text, "preannounce": False}, timeout=60)
    return text


def connection():
    """Declan's usual Home Assistant connection, for the settings route."""
    import os
    from urllib.request import HTTPRedirectHandler, ProxyHandler, build_opener

    from declan.ha import ha_speech_transport

    class NoRedirect(HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):
            return None

    return ha_speech_transport.ha_device_connection(
        environ=os.environ, redirect_handler=NoRedirect, proxy_handler=ProxyHandler, opener_factory=build_opener)

