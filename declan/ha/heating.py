"""Heating schedule (FUT-90, #834).

Declan runs the heating schedule himself and drives one whole-house thermostat
(the owner's Hive) through Home Assistant, so the times and temperatures are
changed in Declan's Settings rather than the Hive app.

- Settings -> Household -> Heating: switch, thermostat (a ``climate.`` entity),
  the periods (days, start, end, temperature) and what happens between them
  (a lower temperature, or off).
- About once a minute Declan works out which period is running. Only when that
  changes (a period starts or ends, or the schedule is saved) does he set the
  thermostat: ``climate.set_temperature`` with ``hvac_mode: heat``, or
  ``climate.set_hvac_mode: off``. So a manual change on the thermostat, in the
  Hive app or in Home Assistant holds until the next change in the schedule.
- Setting heat mode takes the Hive off its own schedule, so the Hive app's
  schedule stops fighting Declan's. Switching Declan's schedule off leaves the
  thermostat exactly as it is.
- Home Assistant not answering: tried again every minute; the error shows in
  Settings.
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
DEFAULTS: dict[str, Any] = {"enabled": False, "entity": "", "between": 15.0, "periods": []}
_ENTITY = re.compile(r"climate\.[a-z0-9_]{1,100}")
_TIME = re.compile(r"([01]\d|2[0-3]):([0-5]\d)")
_FILE_LOCK = threading.Lock()
_APPLY_LOCK = threading.Lock()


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
    if key == "entity":
        return isinstance(value, str) and (value == "" or bool(_ENTITY.fullmatch(value)))
    if key == "between":
        return value is None or _temperature(value)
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


def entity(current: dict[str, Any] | None = None) -> str:
    """The thermostat: the one saved here, else the indoor temperature entity when that's a climate entity."""
    current = settings() if current is None else current
    if current["entity"]:
        return current["entity"]
    try:
        from declan.turn import household_settings
        indoor = household_settings.home("indoor_entity") or os.environ.get("DECLAN_INDOOR_TEMPERATURE_ENTITY", "")
    except (OSError, ValueError, KeyError):
        indoor = ""
    return indoor if isinstance(indoor, str) and _ENTITY.fullmatch(indoor) else ""


# ---------- the schedule ----------

def _clean_period(period: dict[str, Any]) -> dict[str, Any]:
    return {"days": sorted(period["days"]), "start": period["start"], "end": period["end"],
            "temperature": float(period["temperature"])}


def slot(current: dict[str, Any], now: datetime) -> dict[str, Any]:
    """What the heating should be doing at ``now``: since when, until when, and the temperature (None is off).

    Worked in local wall-clock time (``now`` without its offset), so periods stay put when the clocks change.
    """
    now = now.replace(tzinfo=None)
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    # Every period from a week back to a week ahead, so "since" and "until" can cross days.
    spans = []
    for offset in range(-8, 9):
        day = midnight + timedelta(days=offset)
        for period in current["periods"]:
            if day.weekday() in period["days"]:
                start = day + timedelta(minutes=_minutes(period["start"]))
                end = day + timedelta(minutes=_minutes(period["end"], end=True))
                spans.append((start, end, float(period["temperature"])))
    spans.sort()
    for start, end, temperature in spans:
        if start <= now < end:
            following = [s for s in spans if s[0] >= end]
            nxt = following[0] if following else None
            until = end if not nxt or nxt[0] > end else nxt[0]
            return {"since": start, "until": until, "temperature": temperature, "period": True,
                    "next": current["between"] if not nxt or nxt[0] > end else nxt[2]}
    earlier = [s for s in spans if s[1] <= now]
    later = [s for s in spans if s[0] > now]
    since: datetime | None = max((s[1] for s in earlier), default=None)  # None: no periods at all
    return {"since": since, "until": later[0][0] if later else None, "temperature": current["between"], "period": False,
            "next": later[0][2] if later else None}


def _key(entity_id: str, now_slot: dict[str, Any]) -> str:
    since = now_slot["since"].isoformat() if now_slot["since"] else "always"
    return f"{entity_id}|{since}|{now_slot['temperature']}"


def _describe(temperature: float | None) -> str:
    return "off" if temperature is None else f"{temperature:g}°C"


def apply(connection, entity_id: str, temperature: float | None) -> None:
    from declan.ha import ha_reads
    if temperature is None:
        ha_reads.call(connection, "/api/services/climate/set_hvac_mode",
                      {"entity_id": entity_id, "hvac_mode": "off"}, timeout=15)
    else:
        ha_reads.call(connection, "/api/services/climate/set_temperature",
                      {"entity_id": entity_id, "temperature": temperature, "hvac_mode": "heat"}, timeout=15)


def _read_thermostat(connection, entity_id: str) -> dict[str, Any] | None:
    from declan.ha import ha_reads
    try:
        data = ha_reads.call(connection, f"/api/states/{entity_id}", timeout=5)
    except (OSError, ValueError, TimeoutError):
        return None
    if not isinstance(data, dict):
        return None
    raw = data.get("attributes")
    attributes: dict[str, Any] = raw if isinstance(raw, dict) else {}

    def number(value):
        return float(value) if type(value) in (int, float) else None
    action = attributes.get("hvac_action")
    return {"mode": str(data.get("state") or "")[:20], "current": number(attributes.get("current_temperature")),
            "target": number(attributes.get("temperature")), "action": action[:20] if isinstance(action, str) else ""}


def due(connection, *, now: datetime | None = None, settings_path: Path | None = None,
        state_path: Path | None = None) -> str:
    """Called about once a minute. Sets the thermostat when the schedule moves on; returns what it set ("" if nothing)."""
    current = settings(settings_path)
    if connection is None or not current["enabled"]:
        return ""
    entity_id = entity(current)
    if not entity_id:
        _update_state({"error": "Pick the thermostat."}, state_path)
        return ""
    now = now or datetime.now().astimezone()
    now_slot = slot(current, now)
    key = _key(entity_id, now_slot)
    with _APPLY_LOCK:
        saved = state(state_path)
        changes: dict[str, Any] = {}
        thermostat = _read_thermostat(connection, entity_id)
        if thermostat is not None:
            changes["thermostat"] = thermostat
        said = ""
        if saved.get("applied") != key:
            try:
                apply(connection, entity_id, now_slot["temperature"])
            except (OSError, ValueError, TimeoutError) as error:
                LOGGER.warning("Heating schedule could not set %s: %s", entity_id, error)
                changes["error"] = f"Could not set the thermostat ({str(error)[:80]})"
            else:
                said = _describe(now_slot["temperature"])
                changes.update({"applied": key, "applied_at": now.timestamp(), "applied_temperature":
                                now_slot["temperature"], "error": ""})
                LOGGER.info("Heating schedule set %s to %s", entity_id, said)
        _update_state(changes, state_path)
    return said


# ---------- Settings ----------

def _iso(moment: datetime | None) -> str:
    return moment.isoformat(timespec="minutes") if moment else ""


def listing(*, now: datetime | None = None) -> dict[str, Any]:
    """What Settings -> Household -> Heating shows."""
    current, saved = settings(), state()
    now = now or datetime.now().astimezone()
    now_slot = slot(current, now)
    thermostat = saved.get("thermostat") if isinstance(saved.get("thermostat"), dict) else None
    return {
        "settings": current,
        "entity": entity(current),
        "now": {"temperature": now_slot["temperature"], "period": now_slot["period"],
                "until": _iso(now_slot["until"]), "next": now_slot["next"]},
        "thermostat": thermostat,
        "applied_at": saved.get("applied_at") if isinstance(saved.get("applied_at"), (int, float)) else None,
        "error": saved.get("error") if isinstance(saved.get("error"), str) else "",
    }


def save(payload: Any) -> dict[str, Any]:
    """Save the heating settings. Saving makes the schedule apply at the next check, within a minute."""
    if not isinstance(payload, dict) or not payload or not set(payload) <= set(DEFAULTS):
        raise ValueError("Send heating settings.")
    payload = dict(payload)
    if isinstance(payload.get("entity"), str):
        payload["entity"] = payload["entity"].strip().lower()
    if not _valid("entity", payload.get("entity", "")):
        raise ValueError("The thermostat must be a climate entity, like climate.heating.")
    if "between" in payload and not _valid("between", payload["between"]):
        raise ValueError(f"Between periods: off, or {MIN_TEMP:g} to {MAX_TEMP:g}°C in half degrees.")
    if "enabled" in payload and type(payload["enabled"]) is not bool:
        raise ValueError("Send heating settings.")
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
        payload["periods"] = sorted((_clean_period(p) for p in periods), key=lambda p: (p["days"][0], p["start"]))
    if "between" in payload and payload["between"] is not None:
        payload["between"] = float(payload["between"])
    with _FILE_LOCK:
        current = settings()
        current.update(payload)
        _write(SETTINGS_PATH, current)
        saved = _load(STATE_PATH)
        saved.pop("applied", None)  # apply the new schedule at the next check, not the next boundary
        saved["error"] = ""
        _write(STATE_PATH, saved)
    return listing()
