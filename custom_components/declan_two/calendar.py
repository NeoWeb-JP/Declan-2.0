"""The iCloud calendars Declan reads, shown in Home Assistant as calendar.declan_icloud_* (read-only).

Declan signs in to iCloud himself (Settings -> Household -> iCloud calendars),
so these keep working for automations when Home Assistant's own iCloud and
CalDAV integrations don't. After choosing different calendars in Settings,
reload the Declan 2.0 integration to add or remove entities.
"""
from datetime import datetime, timedelta

import aiohttp
from homeassistant.components.calendar import CalendarEntity, CalendarEvent
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.util import dt as dt_util

SCAN_INTERVAL = timedelta(minutes=5)
PARALLEL_UPDATES = 1
BACKEND_PATH = "/api/settings/icloud"


async def _call(hass, entry, body=None):
    """The backend's JSON reply, or None when Declan can't be reached or refuses."""
    session = async_get_clientsession(hass)
    url = entry.data["url"].rstrip("/") + BACKEND_PATH
    kwargs = {"headers": {"Authorization": f"Bearer {entry.data['token']}"},
              "timeout": aiohttp.ClientTimeout(total=30), "allow_redirects": False}
    try:
        async with (session.get(url, **kwargs) if body is None else session.post(url, json=body, **kwargs)) as response:
            if response.status != 200:
                return None
            return await response.json(content_type=None)
    except (aiohttp.ClientError, TimeoutError, ValueError):
        return None


async def async_setup_entry(hass, entry, async_add_entities):
    listing = await _call(hass, entry)
    rows = listing.get("calendars") if isinstance(listing, dict) else None
    chosen = [row for row in rows or [] if isinstance(row, dict) and row.get("chosen") is True
              and isinstance(row.get("id"), str) and row["id"].startswith("icloud.")]
    async_add_entities([DeclanICloudCalendar(hass, entry, row["id"], str(row.get("name") or row["id"]))
                        for row in chosen], update_before_add=True)


def to_event(row, zone):
    """A CalendarEvent from Declan's event dict, or None if it doesn't make sense."""
    if not isinstance(row, dict) or not isinstance(row.get("start"), str) or not isinstance(row.get("end"), str):
        return None
    try:
        if len(row["start"]) == 10:
            start = datetime.fromisoformat(row["start"]).date()
            end = datetime.fromisoformat(row["end"]).date() if len(row["end"]) == 10 else start + timedelta(days=1)
            if end <= start:
                end = start + timedelta(days=1)
        else:
            start = datetime.fromisoformat(row["start"]).astimezone(zone)
            end = datetime.fromisoformat(row["end"]).astimezone(zone)
            if end <= start:
                end = start + timedelta(minutes=1)
    except (ValueError, TypeError):
        return None
    return CalendarEvent(start=start, end=end, summary=str(row.get("summary") or "Busy")[:200],
                         location=str(row.get("location") or "")[:300] or None)


class DeclanICloudCalendar(CalendarEntity):
    _attr_icon = "mdi:calendar-account"
    _attr_should_poll = True

    def __init__(self, hass, entry, calendar_id, name):
        self.hass = hass
        self._entry = entry
        self._calendar_id = calendar_id
        self._attr_name = f"Declan iCloud {name}"
        self._attr_unique_id = f"{entry.entry_id}_{calendar_id}"
        self.entity_id = "calendar.declan_" + calendar_id.replace(".", "_")
        self._event = None

    @property
    def event(self):
        return self._event

    async def _events(self, start, end):
        reply = await _call(self.hass, self._entry, {"events": {
            "ids": [self._calendar_id], "start": start.isoformat(), "end": end.isoformat()}})
        rows = ((reply or {}).get("events") or {}).get(self._calendar_id) if isinstance(reply, dict) else None
        if rows is None:
            return None
        zone = dt_util.get_default_time_zone()
        return [event for event in (to_event(row, zone) for row in rows) if event is not None]

    async def async_get_events(self, hass, start_date, end_date):
        return await self._events(start_date, end_date) or []

    async def async_update(self):
        now = dt_util.now()
        found = await self._events(now - timedelta(days=1), now + timedelta(days=14))
        self._attr_available = found is not None
        if found is None:
            return
        upcoming = []
        for event in found:
            end = event.end if isinstance(event.end, datetime) else dt_util.start_of_local_day(event.end)
            if end > now:
                upcoming.append(event)
        self._event = min(upcoming, key=lambda event: (
            event.start if isinstance(event.start, datetime) else dt_util.start_of_local_day(event.start)), default=None)
