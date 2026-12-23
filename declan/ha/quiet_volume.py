"""Quieter satellites in quiet hours (Settings -> Household -> Quiet hours volume).

In quiet hours (23:00 to 07:00 unless changed in Settings) Declan turns each Kiosk Satellite's **Assistant volume**
(answers, announcements, chimes and timer sounds; music is left alone) down to
the level set in Settings, and afterwards puts back what it was. 0 leaves the
volume alone.

- Only turned down: a kiosk already at or below the level is left as it is.
- What it was is saved to disk, so a restart overnight still restores it.
- If someone changes the volume during the night, Declan leaves their choice
  in the morning instead of putting the old one back.
- A kiosk can have its own level in Settings; the others use the shared one.
- Changing a level during quiet hours applies within a minute.
- A kiosk that's offline when they start is turned down when it comes back.
"""
import json
import logging
import os
from pathlib import Path

from declan.ha import ha_reads, kiosks

LOGGER = logging.getLogger(__name__)
PATH = Path(__file__).resolve().parents[2] / ".data" / "quiet-volume.json"
_SAME = 0.5  # percent: the kiosk still has the level Declan set


def _load(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError, OSError):
        return {}
    return {entity: entry for entity, entry in data.items() if isinstance(entry, dict)
            and all(isinstance(entry.get(key), (int, float)) and not isinstance(entry.get(key), bool)
                    for key in ("before", "set"))} if isinstance(data, dict) else {}


def _save(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(data, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def _values(connection, entities):
    text = "{{ " + json.dumps(entities) + " | map('states') | list | to_json }}"
    values = ha_reads.template(connection, text, timeout=6)
    found = {}
    for entity, value in zip(entities, values if isinstance(values, list) else ()):
        try:
            found[entity] = float(value)
        except (TypeError, ValueError):
            continue  # unavailable or unknown: try again next minute
    return found


def _set(connection, entity, value):
    ha_reads.call(connection, "/api/services/number/set_value", {"entity_id": entity, "value": value}, timeout=6)


def due(connection, *, now=None, path=None):
    """Run about once a minute: turn down at the start of quiet hours, restore at the end."""
    from declan.turn import household_settings, personality_policy
    path = PATH if path is None else path
    shared, rooms = household_settings.quiet_volume(), household_settings.quiet_rooms()

    def level(entity):
        return rooms.get(entity, shared)
    saved = _load(path)
    quiet = personality_policy.quiet_hours(now)
    if quiet and (shared or any(rooms.values())):
        entities = [kiosk.assistant_volume for kiosk in kiosks.find(connection)
                    if kiosk.assistant_volume and level(kiosk.assistant_volume)]
        # Not turned down yet, or turned down to a level that has since been changed in Settings.
        waiting = [entity for entity in entities if entity not in saved
                   or saved[entity]["set"] != min(level(entity), saved[entity]["before"])]
        for entity, value in (_values(connection, waiting) if waiting else {}).items():
            entry = saved.get(entity)
            if entry is not None and abs(value - entry["set"]) >= _SAME:
                continue  # someone chose another volume tonight: leave theirs
            before = value if entry is None else entry["before"]
            target = min(level(entity), before)
            if value == target:
                continue
            try:
                _set(connection, entity, target)
            except (OSError, ValueError, TimeoutError) as error:
                LOGGER.info("Couldn't turn %s down for quiet hours (%s)", entity, type(error).__name__)
                continue
            saved[entity] = {"before": before, "set": target}
            _save(path, saved)
    # Quiet hours are over, or this kiosk has been switched to "leave alone" during them.
    finished = [entity for entity in saved if not quiet or not level(entity)]
    if not finished:
        return
    current = _values(connection, finished)
    for entity in finished:
        entry = saved[entity]
        if entity not in current:
            continue  # offline: put it back when it answers
        if abs(current[entity] - entry["set"]) < _SAME:
            try:
                _set(connection, entity, entry["before"])
            except (OSError, ValueError, TimeoutError) as error:
                LOGGER.info("Couldn't put %s back after quiet hours (%s)", entity, type(error).__name__)
                continue
        del saved[entity]  # restored, or someone chose another volume overnight: leave theirs
        _save(path, saved)
