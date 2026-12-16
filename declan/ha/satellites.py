"""FUT-32: what each satellite can do, read from Home Assistant.

Everything is detected, so there is nothing to set by hand (the Settings ->
Household -> Satellites overrides went with the Kiosk Satellite switch):

- audio: a media player on the satellite's device or in its room;
- announce / reply: the Assist satellite's supported features;
- screen: the satellite's device has a screen light (Kiosk Satellite's
  **Screen** entity, ``light.<kiosk>_screen``).
"""
import re

CAPABILITIES = ("audio", "announce", "reply", "screen")
LABELS = {"audio": "play audio", "announce": "take announcements", "reply": "listen for a reply",
          "screen": "show pictures"}
ANNOUNCE, START_CONVERSATION = 1, 2  # AssistSatelliteEntityFeature
_SATELLITE = re.compile(r"assist_satellite\.[a-z0-9_]{1,80}")
_TEMPLATE = (
    "{% set ns = namespace(rows=[]) %}"
    "{% for entity in states.assist_satellite %}"
    "{% set device = device_id(entity.entity_id) %}"
    "{% set area = area_id(entity.entity_id) %}"
    "{% set mine = device_entities(device) if device else [] %}"
    "{% set own = mine | select('match', '^media_player[.]') | list %}"
    "{% set room = (area_entities(area) if area else []) | select('match', '^media_player[.]') | list %}"
    "{% set screens = mine | select('match', '^light[.].*_screen$') | list %}"
    "{% set ns.rows = ns.rows + [[entity.entity_id, area_name(entity.entity_id) or '', entity.name or '', "
    "entity.state, entity.attributes.supported_features | default(0) | int, (own + room) | length, "
    "screens | length]] %}"
    "{% endfor %}{{ ns.rows | to_json }}"
)


def read(fetch):
    """[{entity_id, area, name, state, capabilities}] from HA.

    ``fetch(template)`` renders a template in Home Assistant.
    """
    rows = fetch(_TEMPLATE)
    if not isinstance(rows, list):
        raise ValueError("Home Assistant didn't list the satellites.")
    satellites = []
    for row in rows:
        if not (isinstance(row, list) and len(row) == 7 and all(isinstance(value, str) for value in row[:4])
                and all(type(value) is int for value in row[4:]) and _SATELLITE.fullmatch(row[0])):
            continue
        entity, area, name, state, features, players, screens = row
        capabilities = {"audio": players > 0, "announce": bool(features & ANNOUNCE),
                        "reply": bool(features & START_CONVERSATION), "screen": screens > 0}
        satellites.append({"entity_id": entity, "area": area, "name": name, "state": state,
                           "capabilities": capabilities})
    return sorted(satellites, key=lambda row: (row["area"] or row["name"] or row["entity_id"]).casefold())


def can(satellites, entity_id, capability):
    """True/False for a known satellite, None when it isn't in the registry (callers then don't block)."""
    for row in satellites or ():
        if row["entity_id"] == entity_id:
            return row["capabilities"][capability]
    return None


def from_connection(connection):
    """The registry through Declan's usual HA connection tuple."""
    from declan.ha import ha_reads
    return read(lambda template: ha_reads.template(connection, template, timeout=4))


def describe(row):
    """'The kitchen can play audio, take announcements and listen for a reply, but can't show pictures.'"""
    place = f"The {row['area'].casefold()}" if row["area"] else row["name"] or row["entity_id"]
    yes = [LABELS[key] for key in CAPABILITIES if row["capabilities"][key]]
    no = [LABELS[key] for key in CAPABILITIES if not row["capabilities"][key]]

    def join(items):
        return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]
    if not yes:
        return f"{place} can't do anything useful, as far as Home Assistant says."
    return f"{place} can {join(yes)}" + (f", but can't {join(no)}." if no else ".")


_ASK = re.compile(r"what can (?:the |all the |my )?(?:satellites|speakers|screens|panels) do"
                  r"|what can (?:this|the) (?P<here>satellite|speaker|screen|panel) do"
                  r"|what can (?:the )?(?P<room>[a-z][a-z ]{1,30}?) (?:satellite|speaker|screen|panel) do")


def match(phrase):
    """("satellites", None) for all, ("satellites", "here") or ("satellites", room) | None."""
    if not isinstance(phrase, str):
        return None
    text = " ".join(phrase.casefold().replace("’", "'").split()).strip(" ?.!")
    text = re.sub(r"^(?:declan,? |hey declan,? |howzit declan,? )", "", text)
    found = _ASK.fullmatch(text)
    if not found:
        return None
    return ("satellites", "here" if found["here"] else found["room"])


def result(request, connection, *, origin=None):
    from declan.core.execution_results import ExecutionResult, Outcome
    if request is None:
        return None
    if connection is None:
        return ExecutionResult("The Home Assistant connection isn't configured.", Outcome.NOT_CONFIGURED)
    try:
        rows = from_connection(connection)
    except (OSError, ValueError, TypeError):
        return ExecutionResult("I couldn't ask Home Assistant about the satellites.", Outcome.UNAVAILABLE)
    if not rows:
        return ExecutionResult("I can't see any Assist satellites in Home Assistant.", Outcome.NOT_CONFIGURED)
    which = request[1]
    if which == "here":
        rows = [row for row in rows if origin and origin == row["entity_id"]]
        if not rows:
            return ExecutionResult("I can't tell which satellite this is.", Outcome.UNRESOLVED)
    elif which:
        wanted = " ".join(which.removeprefix("the ").split())
        rows = [row for row in rows if row["area"].casefold() == wanted]
        if not rows:
            return ExecutionResult(f"There's no satellite in the {wanted}.", Outcome.UNRESOLVED)
    return ExecutionResult(" ".join(describe(row) for row in rows), Outcome.CHAT_ANSWER)
