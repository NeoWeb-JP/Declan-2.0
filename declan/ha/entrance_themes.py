"""Entrance themes (FUT-46, #834).

When someone gets home, their theme song plays for about ten seconds on the
entrance satellite.

- Arrivals come from Home Assistant ``person`` entities (their phone), never
  from voice. A person who appears for the first time, or after HA restarts,
  is only recorded, so nobody gets a theme just because Declan started up.
- A real arrival: away for at least 10 minutes, and no theme for them in the
  last 30 minutes, so a phone flicking between home and away doesn't replay it.
- The theme is a short clip in Home Assistant's media (a media-source:// ID,
  e.g. media-source://media_source/local/themes/jaco.mp3) announced on the
  satellite, not Spotify, so the household's Spotify stream is untouched.
- It waits after the arrival (40 seconds by default, 0 to 300 in Settings),
  because a phone joins the home Wi-Fi before anyone is out of the car. It is
  dropped if they leave again before then.
- Joint theme: if two or more people whose own themes are switched on get home
  within that wait, the joint clip plays once instead of theirs. Otherwise, or
  with the joint theme off, each person's own theme plays.
- Never during quiet hours (Settings) or Guest mode, and not while music
  is playing in the entrance room, so playing music is never stopped or
  changed. These are checked when the theme is due, and a skipped arrival
  isn't played later.
- Opt-in per person, in Settings -> Household -> Entrance themes, where each
  theme can be switched off or tried out.
"""
import json
import os
import re
import sqlite3
from contextlib import closing
from pathlib import Path
from time import time

PATH = Path(__file__).resolve().parents[2] / ".data" / "entrance-themes.sqlite3"
MIN_AWAY_SECONDS = 10 * 60
REPEAT_SECONDS = 30 * 60
DEFAULT_DELAY = 40
JOINT = "joint"  # what due() and try_theme() call the joint theme, where a person would be
MAX_DELAY = 300
PERSON = re.compile(r"person\.[a-z0-9_]{1,80}")
SATELLITE = re.compile(r"assist_satellite\.[a-z0-9_]{1,80}")
MEDIA = re.compile(r"media-source://[^\x00-\x1f\x7f]{1,280}")  # file names can have spaces and accents
_UNKNOWN = frozenset({"unknown", "unavailable", ""})

_TEMPLATE = (
    "{% set ns = namespace(people=[]) %}"
    "{% for person in states.person %}"
    "{% set ns.people = ns.people + [[person.entity_id, person.state, person.name]] %}"
    "{% endfor %}"
    "{% set satellite = SATELLITE %}"
    "{% set busy = satellite and (area_entities(area_id(satellite)) | select('match', '^media_player[.]') "
    "| select('is_state', 'playing') | list | count > 0) %}"
    "{{ {'people': ns.people, 'guest': states(GUEST), 'busy': busy} | to_json }}"
)


def _connect(path=None):
    path = Path(PATH if path is None else path)
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=5)
    db.row_factory = sqlite3.Row
    db.execute("CREATE TABLE IF NOT EXISTS people (person TEXT PRIMARY KEY, name TEXT NOT NULL, media_id TEXT NOT NULL "
               "DEFAULT '', enabled INTEGER NOT NULL DEFAULT 0, state TEXT, left_at REAL, played_at REAL)")
    db.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    if "pending_at" not in {row[1] for row in db.execute("PRAGMA table_info(people)")}:
        db.execute("ALTER TABLE people ADD COLUMN pending_at REAL")
    return db


def satellite(*, path=None):
    """The satellite themes play on: Settings first, then DECLAN_ENTRANCE_SATELLITE."""
    saved = None
    if Path(PATH if path is None else path).exists():
        with closing(_connect(path)) as db:
            row = db.execute("SELECT value FROM settings WHERE key = 'satellite'").fetchone()
            saved = row[0] if row else None
    value = saved if saved is not None else os.environ.get("DECLAN_ENTRANCE_SATELLITE", "").strip()
    return value if SATELLITE.fullmatch(value or "") else ""


def save_satellite(value, *, path=None):
    value = (value or "").strip() if isinstance(value, str) else None
    if value is None or (value and not SATELLITE.fullmatch(value)):
        raise ValueError("Use an assist_satellite entity, like assist_satellite.hallway.")
    with closing(_connect(path)) as db, db:
        db.execute("INSERT INTO settings VALUES ('satellite', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                   (value,))
    return value


def delay(*, path=None):
    """Seconds between an arrival and its theme: Settings, else DEFAULT_DELAY."""
    if Path(PATH if path is None else path).exists():
        with closing(_connect(path)) as db:
            row = db.execute("SELECT value FROM settings WHERE key = 'delay'").fetchone()
        if row and row[0].isdigit() and int(row[0]) <= MAX_DELAY:
            return int(row[0])
    return DEFAULT_DELAY


def save_delay(value, *, path=None):
    if type(value) is not int or not 0 <= value <= MAX_DELAY:
        raise ValueError(f"Use a whole number of seconds from 0 to {MAX_DELAY}.")
    with closing(_connect(path)) as db, db:
        db.execute("INSERT INTO settings VALUES ('delay', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                   (str(value),))
    return value


def _clip(media_id, enabled):
    """A valid clip and on/off switch, or ValueError saying what's wrong."""
    media_id = media_id.strip() if isinstance(media_id, str) else None
    if media_id is None or (media_id and not MEDIA.fullmatch(media_id)):
        raise ValueError("Use a media-source:// clip from Home Assistant's Media, e.g. "
                         "media-source://media_source/local/themes/jaco.mp3.")
    if type(enabled) is not bool or (enabled and not media_id):
        raise ValueError("Choose a clip before switching the theme on.")
    return media_id


def joint(*, path=None):
    """The clip for getting home together, and whether it's on."""
    saved = {}
    if Path(PATH if path is None else path).exists():
        with closing(_connect(path)) as db:
            saved = dict(db.execute("SELECT key, value FROM settings WHERE key IN ('joint_media', 'joint_enabled')"))
    media_id = saved.get("joint_media", "")
    return {"media_id": media_id, "enabled": bool(media_id) and saved.get("joint_enabled") == "1"}


def save_joint(media_id, enabled, *, path=None):
    media_id = _clip(media_id, enabled)
    with closing(_connect(path)) as db, db:
        db.executemany("INSERT INTO settings VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                       [("joint_media", media_id), ("joint_enabled", str(int(enabled)))])
    return {"media_id": media_id, "enabled": enabled}


def save_theme(person, media_id, enabled, *, path=None):
    if not isinstance(person, str) or not PERSON.fullmatch(person):
        raise ValueError("That isn't a Home Assistant person.")
    media_id = _clip(media_id, enabled)
    with closing(_connect(path)) as db, db:
        changed = db.execute("UPDATE people SET media_id = ?, enabled = ? WHERE person = ?",
                             (media_id, int(enabled), person)).rowcount
    if not changed:
        raise ValueError("Declan hasn't seen that person in Home Assistant yet.")
    return {"person": person, "media_id": media_id, "enabled": enabled}


def listing(*, path=None):
    people = []
    if Path(PATH if path is None else path).exists():
        with closing(_connect(path)) as db:
            people = [{"person": row["person"], "name": row["name"], "media_id": row["media_id"],
                       "enabled": bool(row["enabled"]), "home": row["state"] == "home", "played_at": row["played_at"]}
                      for row in db.execute("SELECT * FROM people ORDER BY name")]
    return {"satellite": satellite(path=path), "delay": delay(path=path), "joint": joint(path=path),
            "people": people}


def backup(*, path=None):
    """The satellite, wait, joint theme and everyone's clips, for the settings export. {} when nothing's saved."""
    if not Path(PATH if path is None else path).exists():
        return {}
    with closing(_connect(path)) as db:
        saved = dict(db.execute("SELECT key, value FROM settings"))
        people = [{"person": row["person"], "name": row["name"], "media_id": row["media_id"],
                   "enabled": bool(row["enabled"])}
                  for row in db.execute("SELECT * FROM people WHERE media_id != '' ORDER BY person")]
    if not saved and not people:
        return {}
    return {"satellite": saved.get("satellite"), "delay": delay(path=path), "joint": joint(path=path), "people": people}


def valid_backup(values):
    if values == {}:
        return True
    if not isinstance(values, dict) or set(values) != {"satellite", "delay", "joint", "people"}:
        return False
    satellite_id, wait, together, people = (values[key] for key in ("satellite", "delay", "joint", "people"))
    if not (satellite_id is None or satellite_id == "" or (isinstance(satellite_id, str) and SATELLITE.fullmatch(satellite_id))):
        return False
    if type(wait) is not int or not 0 <= wait <= MAX_DELAY or not isinstance(together, dict) \
            or set(together) != {"media_id", "enabled"} or not isinstance(people, list) or len(people) > 50:
        return False
    try:
        _clip(together["media_id"], together["enabled"])
        for row in people:
            if (not isinstance(row, dict) or set(row) != {"person", "name", "media_id", "enabled"}
                    or not isinstance(row["person"], str) or not PERSON.fullmatch(row["person"])
                    or not isinstance(row["name"], str) or len(row["name"]) > 80):
                return False
            _clip(row["media_id"], row["enabled"])
    except ValueError:
        return False
    return True


def restore(values, *, path=None):
    """Put a backup back in one go. People it doesn't mention keep theirs switched off, clip and all."""
    if not valid_backup(values):
        raise ValueError("Invalid entrance themes.")
    with closing(_connect(path)) as db, db:
        db.execute("DELETE FROM settings")
        db.execute("UPDATE people SET enabled = 0")
        if not values:
            db.execute("UPDATE people SET media_id = ''")
            return
        rows = [("delay", str(values["delay"])), ("joint_media", values["joint"]["media_id"]),
                ("joint_enabled", str(int(values["joint"]["enabled"])))]
        if values["satellite"] is not None:
            rows.append(("satellite", values["satellite"]))
        db.executemany("INSERT INTO settings VALUES (?, ?)", rows)
        db.executemany("INSERT INTO people (person, name, media_id, enabled) VALUES (:person, :name, :media_id, :enabled) "
                       "ON CONFLICT(person) DO UPDATE SET media_id = excluded.media_id, enabled = excluded.enabled",
                       values["people"])


def _play(ha, entrance, media_id):
    ha("/api/services/assist_satellite/announce",
       {"entity_id": entrance, "media_id": media_id, "preannounce": False})


def try_theme(person, ha, *, path=None):
    """Settings' "Try it" button: play one person's clip, or the joint one, now."""
    entrance = satellite(path=path)
    if not entrance:
        raise ValueError("Choose the entrance satellite first.")
    if person == JOINT:
        media_id = joint(path=path)["media_id"]
        if not media_id:
            raise ValueError("There's no joint clip yet.")
        _play(ha, entrance, media_id)
        return
    with closing(_connect(path)) as db:
        row = db.execute("SELECT media_id FROM people WHERE person = ?", (person,)).fetchone()
    if row is None or not row[0]:
        raise ValueError("That person doesn't have a clip yet.")
    _play(ha, entrance, row[0])


def due_with_opener(opener):
    """Background entry point: Home Assistant calls go through Declan's usual HA connection."""
    from declan.timers import timers
    return due(lambda api, data=None: timers.ha_json(opener, api, data=data, timeout=5))


def due(ha, *, now=None, quiet=None, guest_entity=None, path=None):
    """Check who's home, and play a theme for each real arrival, or the joint one. Called every few seconds."""
    now = time() if now is None else now
    entrance = satellite(path=path)
    wait = delay(path=path)
    together = joint(path=path)
    if guest_entity is None:
        from declan.ha import household_entities
        try:
            guest_entity = household_entities.guest_mode()
        except ValueError:
            guest_entity = "input_boolean.guest_mode"
    template = _TEMPLATE.replace("SATELLITE", json.dumps(entrance or "")).replace("GUEST", json.dumps(guest_entity))
    try:
        house = ha("/api/template", {"template": template})
    except (OSError, ValueError, TimeoutError):
        return []  # Home Assistant isn't there (or isn't configured): nothing to do
    if not isinstance(house, dict) or not isinstance(house.get("people"), list):
        return []
    if quiet is None:
        from declan.turn import personality_policy
        quiet = personality_policy.quiet_hours()
    # Unknown Guest Mode counts as on: no surprise music for visitors.
    blocked = quiet or house.get("guest") != "off" or house.get("busy") is not False or not entrance
    played = []
    with closing(_connect(path)) as db, db:
        for entry in house["people"]:
            if not (isinstance(entry, list) and len(entry) == 3 and all(isinstance(value, str) for value in entry)
                    and PERSON.fullmatch(entry[0])):
                continue
            person, state, name = entry
            if state in _UNKNOWN:
                continue  # HA restarting or a phone dropping out isn't an arrival or a departure
            row = db.execute("SELECT * FROM people WHERE person = ?", (person,)).fetchone()
            if row is None:
                db.execute("INSERT INTO people (person, name, state, left_at) VALUES (?, ?, ?, ?)",
                           (person, name[:80], state, None if state == "home" else now))
                continue
            if row["name"] != name[:80]:
                db.execute("UPDATE people SET name = ? WHERE person = ?", (name[:80], person))
            previous = row["state"]
            if state == previous:
                continue
            if state != "home":
                # Leaving again before the theme was due drops it.
                if previous in {"home", None}:  # None: added by a settings import, not seen until now
                    db.execute("UPDATE people SET state = ?, left_at = ?, pending_at = NULL WHERE person = ?",
                               (state, now, person))
                else:
                    db.execute("UPDATE people SET state = ?, pending_at = NULL WHERE person = ?", (state, person))
                continue
            db.execute("UPDATE people SET state = 'home' WHERE person = ?", (person,))
            arrived = (previous is not None and row["left_at"] is not None
                       and now - row["left_at"] >= MIN_AWAY_SECONDS
                       and (row["played_at"] is None or now - row["played_at"] >= REPEAT_SECONDS))
            if not arrived or not row["enabled"] or not row["media_id"]:
                continue
            # This arrival is used up whether it plays or not: it waits for the delay, then plays or is dropped.
            db.execute("UPDATE people SET played_at = ?, pending_at = ? WHERE person = ?", (now, now + wait, person))
        waiting = [row for row in db.execute("SELECT person, media_id, state, enabled, pending_at FROM people "
                                             "WHERE pending_at IS NOT NULL ORDER BY pending_at")]
        due_now = [row for row in waiting if row["pending_at"] <= now]
        ready = [row for row in waiting if row["state"] == "home" and row["enabled"] and row["media_id"]]
        # Somebody's wait is up: anyone else still waiting got home within it, so they arrived together.
        as_one = bool(due_now) and together["enabled"] and len(ready) > 1
        used = waiting if as_one else due_now
        db.executemany("UPDATE people SET pending_at = NULL WHERE person = ?", [(row["person"],) for row in used])
        if as_one and not blocked:
            played.append((JOINT, together["media_id"]))
        elif not blocked:
            played.extend((row["person"], row["media_id"]) for row in due_now if row in ready)
    for person, media_id in played:
        try:
            _play(ha, entrance, media_id)
        except (OSError, ValueError, TimeoutError):
            continue
    return [person for person, _ in played]
