"""Who a Kiosk Satellite heard, from Ground Control's Voice Match (FUT-07).

Reads the Speaker sensor on the ESPHome device that heard the command. The
sensor holds the recognised person's name from about a second into the
command, and is empty for a voice Ground Control doesn't know.

Only the registry and state machine are read: never the event bus, which other
integrations can spoof. Recognition is never sent as a trusted speaker, so it
can't skip a confirmation.
"""
import re

_SPEAKER = re.compile(r"sensor\.[a-z0-9_]{1,120}_speaker")
_EMPTY = frozenset({"", "unknown", "unavailable", "none"})


def kiosk_person(hass, device_id):
    """{"via": "ground_control", "name": str} for a Voice Match kiosk, else None."""
    if not isinstance(device_id, str) or not device_id or hass is None:
        return None
    try:
        from homeassistant.helpers import entity_registry as er
        entries = er.async_entries_for_device(er.async_get(hass), device_id)
    except Exception:  # noqa: BLE001 - recognition is optional; never fail the command
        return None
    for entry in entries:
        if entry.platform != "esphome" or not _SPEAKER.fullmatch(entry.entity_id or ""):
            continue
        state = hass.states.get(entry.entity_id)
        if state is None or state.state == "unavailable":
            return None  # Voice Match isn't answering: treat like any satellite
        name = str(state.state or "").strip()
        return {"via": "ground_control", "name": "" if name.casefold() in _EMPTY else name[:40]}
    return None
