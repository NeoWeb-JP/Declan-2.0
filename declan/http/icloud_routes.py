"""/api/settings/icloud: the iCloud calendar sign-in (Settings) and event reads for Home Assistant.

GET: the sign-in state and calendars, never the password.
POST {"save": {"apple_id", "password", "chosen"}} or {"save": {"forget": true}}: sign in and pick calendars.
POST {"events": {"ids": [...], "start": iso, "end": iso}}: {"events": {id: [event dicts]}} for the
Declan 2.0 integration's calendar entities.
"""
from datetime import datetime, timedelta

PATH = "/api/settings/icloud"
MAX_SPAN = timedelta(days=400)


def handle_get(handler):
    from declan.ha import icloud_calendar
    handler.send_json(200, icloud_calendar.listing())


def _moment(value):
    if not isinstance(value, str) or len(value) > 40:
        raise ValueError("Bad time")
    moment = datetime.fromisoformat(value)
    if moment.tzinfo is None:
        raise ValueError("Times need a time zone")
    return moment


def handle_post(handler, body):
    from declan.ha import icloud_calendar
    if isinstance(body, dict) and set(body) == {"save"}:
        try:
            handler.send_json(200, icloud_calendar.save(body["save"]))
        except icloud_calendar.CalendarError as error:
            handler.send_json(409, {"error": str(error), **icloud_calendar.listing()})
        except ValueError as error:
            handler.send_json(400, {"error": str(error)})
        except OSError:
            handler.send_json(503, {"error": "Could not save the iCloud sign-in."})
        return
    request = body.get("events") if isinstance(body, dict) and set(body) == {"events"} else None
    try:
        if not isinstance(request, dict) or set(request) != {"ids", "start", "end"}:
            raise ValueError("Bad request")
        ids = request["ids"]
        if not (isinstance(ids, list) and 0 < len(ids) <= 20 and all(isinstance(item, str) for item in ids)):
            raise ValueError("Bad calendars")
        start, end = _moment(request["start"]), _moment(request["end"])
        if not start < end or end - start > MAX_SPAN:
            raise ValueError("Bad range")
    except ValueError:
        handler.send_json(400, {"error": "Send calendar IDs and a start and end time."})
        return
    try:
        handler.send_json(200, {"events": icloud_calendar.events(ids, start, end)})
    except icloud_calendar.CalendarError as error:
        handler.send_json(502, {"error": str(error)})
