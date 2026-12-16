"""Announce only where someone is (FUT-83, #834).

Household announcements (calendar reminders, bin night) go to the rooms where
someone is, instead of every satellite in the house.

- A room counts as occupied when any presence, occupancy or motion sensor in
  it (Kiosk Satellite's **Presence** and **Motion** sensors, Frigate, PIR
  sensors) is on, or went off within the last 10 minutes.
- A room with no such sensor (or only unavailable ones) still gets the
  announcement: Declan can't tell, so he doesn't skip it.
- If no room looks occupied, every room gets it, so nothing is missed because
  a sensor didn't notice someone sitting still.
- Switch it off in Settings -> Household -> Morning briefing ("Only where
  someone is"); then every satellite gets every announcement, as before.
"""
import json

WINDOW_SECONDS = 10 * 60
_CLASSES = ("occupancy", "presence", "motion")
_TEMPLATE = (
    "{% set ns = namespace(rows=[]) %}"
    "{% for satellite in SATELLITES %}"
    "{% set area = area_id(satellite) %}"
    "{% set room = namespace(sensors=false, seen=false) %}"
    "{% for sensor in (area_entities(area) if area else []) | select('match', '^binary_sensor[.]') | list %}"
    "{% if state_attr(sensor, 'device_class') in CLASSES and states(sensor) in ['on', 'off'] %}"
    "{% set room.sensors = true %}"
    "{% if is_state(sensor, 'on') or (now() - states[sensor].last_changed).total_seconds() < WINDOW %}"
    "{% set room.seen = true %}{% endif %}"
    "{% endif %}{% endfor %}"
    "{% set ns.rows = ns.rows + [[satellite, room.sensors, room.seen]] %}"
    "{% endfor %}{{ ns.rows | to_json }}"
)


def enabled():
    from declan.ha import house_info
    try:
        return house_info.get("announce_where_people_are") is True
    except (OSError, ValueError, KeyError):
        return False


def rooms(call, satellites):
    """{satellite: (has sensors, someone there)} from Home Assistant."""
    template = (_TEMPLATE.replace("SATELLITES", json.dumps(list(satellites)))
                .replace("CLASSES", json.dumps(list(_CLASSES))).replace("WINDOW", str(WINDOW_SECONDS)))
    rows = call("/api/template", {"template": template})
    return {row[0]: (row[1], row[2]) for row in rows if isinstance(rows, list) and isinstance(row, list)
            and len(row) == 3 and isinstance(row[0], str) and type(row[1]) is bool and type(row[2]) is bool}


def caller(connection, *, timeout=8):
    """A ``call(path, data=None)`` for Declan's usual (url, headers, opener) connection."""
    from declan.ha import ha_reads
    return lambda path, data=None: ha_reads.call(connection, path, data, timeout=timeout)


def where_people_are(call, satellites):
    """The satellites to announce on: occupied rooms and rooms Declan can't tell about, else all of them."""
    satellites = list(dict.fromkeys(satellites))
    if len(satellites) < 2 or not enabled():
        return satellites
    try:
        found = rooms(call, satellites)
    except (OSError, ValueError, TypeError, TimeoutError):
        return satellites  # can't tell: everyone hears it
    occupied = [entity for entity in satellites if found.get(entity, (False, False))[1]]
    unknown = [entity for entity in satellites if not found.get(entity, (False, False))[0]]
    if not occupied:
        return satellites
    return [entity for entity in satellites if entity in occupied or entity in unknown]
