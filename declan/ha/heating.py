"""Heating controller and schedule (FUT-90, #834).

The owner's Hive (``climate.home``, one zone) is already run by Home Assistant:
the ``Hive heating control`` script (``script.hive_heating_control``) and the
``Hive heating schedule reconciliation`` automation, which runs the script every
minute. The script sets the Hive to the held temperature while
``timer.hive_manual_hold`` runs, otherwise to the schedule temperature; it also
does a 30-minute boost (``timer.hive_boost_guard``). Declan doesn't replace any
of that. He is the visual controller for it, and the place the schedule is edited:

- Settings -> Household -> Heating shows what the Hive is doing (temperature,
  target, heating or idle, schedule / held until / boost until) with buttons
  for the script's commands: hold at a temperature, back to the schedule,
  boost, stop boost.
- The weekly schedule (periods with days, start, end and temperature, and a
  temperature between periods) is edited there too. About once a minute Declan
  publishes the temperature it wants now as ``sensor.declan_heating_schedule``
  (with ``until`` and ``next``). The script reads that sensor while it's fresh
  (updated in the last 5 minutes) and falls back to
  ``sensor.hive_schedule_temperature`` otherwise, so the heating carries on
  from Home Assistant's own schedule if Declan is down or his schedule is
  switched off. That is a one-off change to the script (``SCRIPT_CHANGE``);
  Settings says whether it's been made.
- The script stays the only thing that sets the Hive's temperature. The one
  exception is a boost for a chosen time: the script only does 30 minutes, so
  Declan takes the same two steps himself (boost timer, then Hive boost).
- A change made on a satellite, in the Hive app or on the thermostat isn't the
  script's, so the script would undo it within a minute. The automation
  ``hive_manual_changes.automation.yaml`` turns it into a hold instead.
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

LOGGER = logging.getLogger(__name__)

DATA = Path(__file__).resolve().parents[2] / ".data"
SETTINGS_PATH = DATA / "heating-settings.json"
STATE_PATH = DATA / "heating-state.json"
MIN_TEMP = 5.0
MAX_TEMP = 32.0
MAX_PERIODS = 42
DAY_NAMES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
DEFAULTS: dict[str, Any] = {"enabled": False, "between": 15.0, "periods": []}

CLIMATE = "climate.home"
SCRIPT = "script.hive_heating_control"
SENSOR = "sensor.declan_heating_schedule"
HA_SCHEDULE = "sensor.hive_schedule_temperature"
REQUESTED = "input_number.hive_requested_temperature"
HELD = "input_number.hive_held_temperature"
HOLD_TIMER = "timer.hive_manual_hold"
BOOST_TIMER = "timer.hive_boost_guard"
COMMANDS = ("hold", "resume", "boost", "stop_boost")
BOOST_TEMP = 22  # what the script boosts to
MIN_BOOST, MAX_BOOST = 5, 360  # minutes

# The one-off change to the script's "desired" variable (Settings shows it until it's made).
SCRIPT_CHANGE = """  - variables:
      desired: |-
        {% set declan = states.sensor.declan_heating_schedule %}
        {% if is_state('timer.hive_manual_hold', 'active') %}
          {{ states('input_number.hive_held_temperature') | float(none) }}
        {% elif declan is not none and (now() - declan.last_updated).total_seconds() < 300 %}
          {{ declan.state | float(none) }}
        {% else %}
          {{ states('sensor.hive_schedule_temperature') | float(none) }}
        {% endif %}"""

_STATUS = """{% set c = 'climate.home' %}{% set d = states.sensor.declan_heating_schedule %}
{{ {"mode": states(c), "current": state_attr(c, 'current_temperature'), "target": state_attr(c, 'temperature'),
    "action": state_attr(c, 'hvac_action'), "preset": state_attr(c, 'preset_mode'),
    "hold": states('timer.hive_manual_hold'), "hold_until": state_attr('timer.hive_manual_hold', 'finishes_at'),
    "held": states('input_number.hive_held_temperature'),
    "requested": states('input_number.hive_requested_temperature'),
    "requested_min": state_attr('input_number.hive_requested_temperature', 'min'),
    "requested_max": state_attr('input_number.hive_requested_temperature', 'max'),
    "requested_step": state_attr('input_number.hive_requested_temperature', 'step'),
    "boost": states('timer.hive_boost_guard'), "boost_until": state_attr('timer.hive_boost_guard', 'finishes_at'),
    "ha_schedule": states('sensor.hive_schedule_temperature'),
    "declan_fresh": d is not none and (now() - d.last_updated).total_seconds() < 300} | to_json }}"""

_TIME = re.compile(r"([01]\d|2[0-3]):([0-5]\d)")
_FILE_LOCK = threading.Lock()


# ---------- storage ----------

def _load(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError, OSError):
        return {}
    return data if isinstance(data, dict) else {}


def _write(path: Path, data: dict[str, Any]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(data, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(temporary, path)


# ---------- validation ----------

def _minutes(text: str, *, end: bool = False) -> int:
    match = _TIME.fullmatch(text)
    if not match:
        raise ValueError(text)
    value = int(match.group(1)) * 60 + int(match.group(2))
    return 1440 if end and value == 0 else value  # an end of 00:00 is midnight


def _temperature(value: Any) -> bool:
    return (type(value) in (int, float) and MIN_TEMP <= value <= MAX_TEMP
            and abs(value * 2 - round(value * 2)) < 1e-9)


def _period_ok(period: Any) -> bool:
    if not isinstance(period, dict) or set(period) != {"days", "start", "end", "temperature"}:
        return False
    days = period["days"]
    if not (isinstance(days, list) and days and len(days) <= 7 and len(set(days)) == len(days)
            and all(type(day) is int and 0 <= day <= 6 for day in days)):
        return False
    try:
        start, end = _minutes(period["start"]), _minutes(period["end"], end=True)
    except (ValueError, TypeError):
        return False
    return start < end and _temperature(period["temperature"])


def _overlap(periods: list[dict[str, Any]]) -> str:
    """A description of the first clash, or "" when no two periods overlap on the same day."""
    for day in range(7):
        spans = sorted((_minutes(p["start"]), _minutes(p["end"], end=True), p) for p in periods if day in p["days"])
        for (_, first_end, first), (second_start, _, second) in zip(spans, spans[1:]):
            if second_start < first_end:
                return f"{DAY_NAMES[day]} {first['start']}-{first['end']} overlaps {second['start']}-{second['end']}"
    return ""


def _valid(key: str, value: Any) -> bool:
    if key == "enabled":
        return type(value) is bool
    if key == "between":
        return _temperature(value)
    if key == "periods":
        return (isinstance(value, list) and len(value) <= MAX_PERIODS and all(_period_ok(p) for p in value)
                and not _overlap(value))
    return False


def settings(path: Path | None = None) -> dict[str, Any]:
    saved = _load(SETTINGS_PATH if path is None else path)
    return {key: saved[key] if key in saved and _valid(key, saved[key]) else default
            for key, default in DEFAULTS.items()}


def state(path: Path | None = None) -> dict[str, Any]:
    return _load(STATE_PATH if path is None else path)


def _update_state(changes: dict[str, Any], path: Path | None = None) -> None:
    path = Path(STATE_PATH if path is None else path)
    with _FILE_LOCK:
        current = _load(path)
        current.update(changes)
        _write(path, current)


# ---------- the schedule ----------

def slot(current: dict[str, Any], now: datetime) -> dict[str, Any]:
    """What the schedule wants at ``now``: since when, until when, the temperature and the next one.

    Worked in local wall-clock time (``now`` without its offset), so periods stay put when the clocks change.
    """
    now = now.replace(tzinfo=None)
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    spans = []  # every period from a week back to a week ahead, so "since" and "until" can cross days
    for offset in range(-8, 9):
        day = midnight + timedelta(days=offset)
        for period in current["periods"]:
            if day.weekday() in period["days"]:
                spans.append((day + timedelta(minutes=_minutes(period["start"])),
                              day + timedelta(minutes=_minutes(period["end"], end=True)),
                              float(period["temperature"])))
    spans.sort()
    for start, end, temperature in spans:
        if start <= now < end:
            following = [s for s in spans if s[0] >= end]
            adjacent = bool(following) and following[0][0] == end
            return {"since": start, "until": end, "temperature": temperature, "period": True,
                    "next": following[0][2] if adjacent else current["between"]}
    earlier = [s for s in spans if s[1] <= now]
    later = [s for s in spans if s[0] > now]
    since: datetime | None = max((s[1] for s in earlier), default=None)
    return {"since": since, "until": later[0][0] if later else None, "temperature": current["between"],
            "period": False, "next": later[0][2] if later else None}


def _iso(moment: datetime | None) -> str:
    return moment.isoformat(timespec="minutes") if moment else ""


def publish(connection, *, now: datetime | None = None, settings_path: Path | None = None,
            state_path: Path | None = None) -> float | None:
    """Called about once a minute: publish the schedule's temperature to Home Assistant. Returns it (None: off)."""
    current = settings(settings_path)
    if connection is None or not current["enabled"]:
        return None
    from declan.ha import ha_reads
    now = now or datetime.now().astimezone()
    wanted = slot(current, now)
    attributes = {"friendly_name": "Declan heating schedule", "unit_of_measurement": "°C",
                  "device_class": "temperature", "icon": "mdi:calendar-clock", "period": wanted["period"],
                  "until": _iso(wanted["until"]), "next": wanted["next"],
                  "published": now.isoformat(timespec="seconds")}  # changes every minute, so last_updated does
    try:
        ha_reads.call(connection, f"/api/states/{SENSOR}",
                      {"state": f"{wanted['temperature']:g}", "attributes": attributes}, timeout=8)
    except (OSError, ValueError, TimeoutError) as error:
        LOGGER.warning("Heating schedule could not be published: %s", error)
        _update_state({"error": f"Could not reach Home Assistant ({str(error)[:80]})"}, state_path)
        return None
    _update_state({"published_at": now.timestamp(), "error": ""}, state_path)
    return float(wanted["temperature"])


due = publish  # the background loop's name for it


# ---------- the controller ----------

def _number(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number else None  # NaN from "unknown"


def _text(value: Any) -> str:
    return value[:40] if isinstance(value, str) else ""


def _script_linked(connection) -> bool | None:
    """Whether the script reads Declan's schedule (None: couldn't tell, e.g. a non-admin token)."""
    from declan.ha import ha_reads
    try:
        config = ha_reads.call(connection, f"/api/config/script/config/{SCRIPT.split('.', 1)[1]}", timeout=4)
    except (OSError, ValueError, TimeoutError):
        return None
    return SENSOR in json.dumps(config) if isinstance(config, dict) else None


def status(connection) -> dict[str, Any] | None:
    """What the Hive and the script's helpers are doing now, or None when Home Assistant can't be read."""
    if connection is None:
        return None
    from declan.ha import ha_reads
    try:
        raw = ha_reads.template(connection, _STATUS, timeout=4)
    except (OSError, ValueError, TypeError, TimeoutError):
        return None
    if not isinstance(raw, dict):
        return None
    boost = raw.get("boost") == "active" or "boost" in str(raw.get("preset") or "").lower()
    return {
        "mode": _text(raw.get("mode")), "action": _text(raw.get("action")),
        "current": _number(raw.get("current")), "target": _number(raw.get("target")),
        "hold": raw.get("hold") == "active", "hold_until": _text(raw.get("hold_until")),
        "held": _number(raw.get("held")), "requested": _number(raw.get("requested")),
        "requested_min": _number(raw.get("requested_min")) or MIN_TEMP,
        "requested_max": _number(raw.get("requested_max")) or 25.0,
        "requested_step": _number(raw.get("requested_step")) or 0.5,
        "boost": boost, "boost_until": _text(raw.get("boost_until")),
        "ha_schedule": _number(raw.get("ha_schedule")), "declan_fresh": raw.get("declan_fresh") is True,
        "linked": _script_linked(connection),
    }


def _timed_boost(connection, minutes: int) -> None:
    """The script's boost steps with another length. The timer goes first: it keeps the script off the Hive."""
    from declan.ha import ha_reads
    length = f"{minutes // 60:02d}:{minutes % 60:02d}:00"
    ha_reads.call(connection, "/api/services/timer/start", {"entity_id": BOOST_TIMER, "duration": length}, timeout=8)
    try:
        ha_reads.call(connection, "/api/services/hive/boost_heating_on",
                      {"entity_id": CLIMATE, "time_period": length, "temperature": BOOST_TEMP}, timeout=8)
    except TimeoutError:
        raise  # it may still have worked, so leave the timer guarding it
    except (OSError, ValueError):
        ha_reads.call(connection, "/api/services/timer/cancel", {"entity_id": BOOST_TIMER}, timeout=8)
        raise


def control(connection, payload: Any) -> None:
    """Run one of the script's commands. Hold first sets the requested temperature; boost can have ``minutes``."""
    if not isinstance(payload, dict) or payload.get("command") not in COMMANDS:
        raise ValueError("Pick hold, back to schedule, boost or stop boost.")
    command = payload["command"]
    if command == "hold":
        temperature = payload.get("temperature")
        if not _temperature(temperature) or set(payload) != {"command", "temperature"}:
            raise ValueError(f"Hold needs a temperature from {MIN_TEMP:g} to {MAX_TEMP:g}°C in half degrees.")
    elif command == "boost" and "minutes" in payload:
        minutes = payload["minutes"]
        if type(minutes) is not int or not MIN_BOOST <= minutes <= MAX_BOOST or set(payload) != {"command", "minutes"}:
            raise ValueError(f"Boost for {MIN_BOOST} minutes to {MAX_BOOST // 60} hours.")
    elif set(payload) != {"command"}:
        raise ValueError("Send just the command.")
    if connection is None:
        raise OSError("Home Assistant isn't connected.")
    from declan.ha import ha_reads
    if "minutes" in payload:
        _timed_boost(connection, payload["minutes"])
        return
    if command == "hold":
        ha_reads.call(connection, "/api/services/input_number/set_value",
                      {"entity_id": REQUESTED, "value": float(payload["temperature"])}, timeout=8)
    ha_reads.call(connection, f"/api/services/script/{SCRIPT.split('.', 1)[1]}", {"command": command}, timeout=8)


# ---------- Settings ----------

def connection():
    """Declan's Home Assistant connection for the Settings routes, or None when it isn't set up."""
    try:
        from declan.ha import welcome_home
        return welcome_home.connection()
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def listing(connection=None, *, now: datetime | None = None) -> dict[str, Any]:
    """What Settings -> Household -> Heating shows."""
    current, saved = settings(), state()
    now = now or datetime.now().astimezone()
    wanted = slot(current, now)
    return {
        "settings": current,
        "schedule": {"temperature": wanted["temperature"], "period": wanted["period"],
                     "until": _iso(wanted["until"]), "next": wanted["next"]},
        "status": status(connection),
        "published_at": saved.get("published_at") if isinstance(saved.get("published_at"), (int, float)) else None,
        "error": saved.get("error") if isinstance(saved.get("error"), str) else "",
        "script_change": SCRIPT_CHANGE,
    }


def save(payload: Any, connection=None) -> dict[str, Any]:
    """Save the schedule. Declan publishes the new temperature at the next check, within a minute."""
    if not isinstance(payload, dict) or not payload or not set(payload) <= set(DEFAULTS):
        raise ValueError("Send heating settings.")
    payload = dict(payload)
    if "enabled" in payload and type(payload["enabled"]) is not bool:
        raise ValueError("Send heating settings.")
    if "between" in payload:
        if not _valid("between", payload["between"]):
            raise ValueError(f"Between periods: {MIN_TEMP:g} to {MAX_TEMP:g}°C in half degrees.")
        payload["between"] = float(payload["between"])
    if "periods" in payload:
        periods = payload["periods"]
        if not isinstance(periods, list) or len(periods) > MAX_PERIODS:
            raise ValueError(f"Up to {MAX_PERIODS} periods.")
        for period in periods:
            if not _period_ok(period):
                raise ValueError(f"Each period needs at least one day, a start before its end, and {MIN_TEMP:g} "
                                 f"to {MAX_TEMP:g}°C in half degrees.")
        clash = _overlap(periods)
        if clash:
            raise ValueError(f"Periods can't overlap: {clash}.")
        payload["periods"] = sorted(({"days": sorted(p["days"]), "start": p["start"], "end": p["end"],
                                      "temperature": float(p["temperature"])} for p in periods),
                                    key=lambda p: (p["days"][0], p["start"]))
    with _FILE_LOCK:
        current = settings()
        current.update(payload)
        _write(SETTINGS_PATH, current)
    if connection is not None and current["enabled"]:
        publish(connection)  # straight away, rather than at the next minute
    return listing(connection)
