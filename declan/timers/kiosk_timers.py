"""Timers on the Kiosk Satellite that heard you.

Declan still understands every timer request ("boerewors 12 minutes, chops 8",
"how long on the chops?", "add 2 minutes to the pasta timer"), but a timer for a
Kiosk Satellite now lives on that kiosk, through its Voice Satellite actions:
it counts down full screen, rings with the kiosk's timer sound, "stop" (the
kiosk's stop word) or Dismiss silences it, and "Silence after" / "Dismiss
after" in the kiosk's settings stop it ringing forever. Home Assistant holds
the timer, so it survives a Declan restart too.

Declan keeps a timer himself only where a kiosk can't take it: a satellite that
isn't a Kiosk Satellite, a kiosk whose actions he couldn't match, or a kiosk
that refused. Reminders stay Declan's (they speak a message and can go to your
phone). DECLAN_KIOSK_TIMERS=off keeps every timer in Declan.

Changing a timer by its ID needs Home Assistant 2026.12 or later; older
versions can only find it by name (see the Kiosk Satellite docs).
"""
import logging
import os
import re
from time import time

from declan.ha import ha_reads, kiosks

LOGGER = logging.getLogger(__name__)
_TIMER_ID = re.compile(r"[A-Za-z0-9_-]{1,80}")


def enabled():
    return os.environ.get("DECLAN_KIOSK_TIMERS", "").strip().lower() not in {"0", "off", "false", "no"}


def _action(connection, kiosk, name, data, *, response=False):
    path = f"/api/services/esphome/{kiosk.node}_{name}" + ("?return_response" if response else "")
    reply = ha_reads.call(connection, path, data, timeout=8)
    if not response:
        return None
    if isinstance(reply, dict) and isinstance(reply.get("service_response"), dict):
        reply = reply["service_response"]
    if not isinstance(reply, dict):
        raise ValueError("The kiosk didn't list its timers.")
    return reply


def _split(seconds):
    hours, rest = divmod(int(seconds), 3600)
    minutes, seconds = divmod(rest, 60)
    return {"hours": hours, "minutes": minutes, "seconds": seconds}


def kiosk_for(connection, satellite):
    """The Kiosk Satellite that will hold a timer for this satellite, or None."""
    if connection is None or not enabled():
        return None
    try:
        return kiosks.for_satellite(connection, satellite)
    except (OSError, ValueError, TypeError, TimeoutError) as error:
        LOGGER.info("Couldn't look for Kiosk Satellites (%s); Declan keeps the timer.", type(error).__name__)
        return None


def start(connection, kiosk, name, seconds):
    """Start a timer on the kiosk. ``name`` "" for an unnamed timer ("Your timer is up")."""
    _action(connection, kiosk, "vs_start_timer", {"name": name, **_split(seconds)})


def records(connection, kiosk_list=None, *, now=None):
    """Every running, paused or ringing timer on the kiosks, in the timer engine's shape.

    A kiosk that doesn't answer is left out (its timers still ring on the kiosk).
    """
    if connection is None or not enabled():
        return []
    from declan.timers import timers
    now = time() if now is None else now
    try:
        found = kiosks.find(connection) if kiosk_list is None else kiosk_list
    except (OSError, ValueError, TypeError, TimeoutError):
        return []
    rows = []
    for kiosk in found:
        if not kiosk.node:
            continue
        try:
            listed = _action(connection, kiosk, "vs_list_timers", {}, response=True).get("timers")
        except (OSError, ValueError, TypeError, TimeoutError, AttributeError) as error:
            LOGGER.info("Kiosk %s didn't list its timers (%s)", kiosk.node, type(error).__name__)
            continue
        for timer in listed if isinstance(listed, list) else ():
            if not (isinstance(timer, dict) and isinstance(timer.get("timer_id"), str)
                    and _TIMER_ID.fullmatch(timer["timer_id"])):
                continue
            left = timer.get("seconds_left")
            total = timer.get("total_seconds")
            left = left if isinstance(left, (int, float)) and not isinstance(left, bool) and left >= 0 else 0
            finished = timer.get("finished") is True
            given = timer.get("name")
            name = given if isinstance(given, str) else ""
            if not name.strip() and isinstance(total, (int, float)) and not isinstance(total, bool) and total > 0:
                name = timers.format_duration(int(total), hyphen=True) + " timer"
            name = name.strip() or "timer"
            rows.append({"source": "kiosk", "kiosk": kiosk, "timer_id": timer["timer_id"],
                         "name": name[0].upper() + name[1:], "room": kiosk.area or kiosk.satellite,
                         "satellite": kiosk.satellite, "deadline": now if finished else now + left,
                         "last_alarm_ok": 1 if finished else None, "paused": timer.get("is_active") is False})
    return rows


def cancel(connection, record):
    """Cancel a kiosk timer; a ringing one is silenced."""
    _action(connection, record["kiosk"], "vs_cancel_timer", {"timer_id": record["timer_id"]})


def adjust(connection, record, seconds):
    """Add (positive) or take off (negative) time."""
    name = "vs_add_time" if seconds >= 0 else "vs_remove_time"
    _action(connection, record["kiosk"], name, {"timer_id": record["timer_id"], **_split(abs(seconds))})
