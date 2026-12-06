"""Calendar announcements (FUT-79, #834).

Declan says what's coming up on the household's calendar, unasked, on every
satellite that takes announcements:

- A meeting or event with a time: 15 minutes before it starts.
- An all-day event: the evening before at 19:00 ("Tomorrow: Edd's birthday.")
  and again on the day at 07:00 ("Today: Edd's birthday.").

Rules:

- The calendars are the briefing's (Settings -> Household -> Morning briefing):
  the ones listed there, or every calendar except the bins one.
- Suspended while Guest mode is on (or can't be read) and while nobody is
  home (every ``person`` is away). A suspended announcement is dropped, not
  said later.
- Timed events are never announced in quiet hours (23:00 to 07:00).
- Said as a line of sass, then the facts straight: "Heads up. Dentist at
  10:30, in 15 minutes."
- Each announcement is said once. If Declan was down, an event already started
  (or an all-day announcement more than 30 minutes late) is skipped instead of
  being announced late. A restart in the 15 minutes before an event still
  announces it, with the real minutes left.
- Several events due at once are said together, in one announcement.
- Switch it off in Settings -> Household -> Morning briefing
  ("Announce calendar events").
"""
import json
import random as _random
import sqlite3
from contextlib import closing
from datetime import date, datetime, time as day_time, timedelta
from pathlib import Path

from declan.ha import briefing, house_info, satellites

PATH = Path(__file__).resolve().parents[2] / ".data" / "calendar-announcements.sqlite3"
LEAD = timedelta(minutes=15)
LATE = timedelta(minutes=30)
EVENING, MORNING = day_time(19), day_time(7)
KEEP_DAYS = 3
MAX_EVENTS = 4
CHECK_SECONDS = 60
_OFFLINE = frozenset({"unavailable", "unknown", ""})

_HOUSE = (
    "{{ {'guest': states(GUEST), 'people': states.person | count, "
    "'home': states.person | selectattr('state', 'eq', 'home') | list | count} | to_json }}"
)

# A line of sass first, then the facts straight (the facts are never left to a generated line).
LINES = {
    "soon": ("Heads up.", "Oi, diary check.", "Don't say I didn't warn you.", "Shoes on, people."),
    "eve": ("Diary check for tomorrow.", "Something for tomorrow, before you forget.",
            "Tomorrow's sorted, I'm just telling you about it."),
    "day": ("Morning diary check.", "Here's today, whether you like it or not.", "Today's big news."),
}
TOPICS = {
    "soon": "a short heads-up just before a calendar event starts (the event is said straight after)",
    "eve": "a short warning that something is on the calendar tomorrow (the event is said straight after)",
    "day": "a short opener before saying what's on the calendar today (the event is said straight after)",
}
FACTS = {"soon": "{events}.", "eve": "Tomorrow: {events}.", "day": "Today: {events}."}


def _connect(path=None):
    path = Path(PATH if path is None else path)
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=5)
    db.execute("CREATE TABLE IF NOT EXISTS announced (key TEXT PRIMARY KEY, at REAL NOT NULL)")
    return db


def enabled():
    try:
        return house_info.get("calendar_announcements") is True
    except (OSError, ValueError, KeyError):
        return False


def _calendars(connection):
    chosen = house_info.split(house_info.get("calendars"))
    if chosen:
        return chosen
    bins = house_info.get("bins")
    return [entity for entity in briefing._calendars(connection) if entity != bins]


def _read_events(connection, entities, start, end, *, timeout=6):
    """[(calendar, start text, summary)] straight from calendar.get_events."""
    data = briefing.ha_reads.call(connection, "/api/services/calendar/get_events?return_response",
                                  {"entity_id": entities, "start_date_time": start.isoformat(),
                                   "end_date_time": end.isoformat()}, timeout=timeout)
    response = data.get("service_response") if isinstance(data, dict) else None
    rows = []
    for entity in entities:
        events = ((response or {}).get(entity) or {}).get("events") if isinstance(response, dict) else None
        for row in events if isinstance(events, list) else ():
            if (isinstance(row, dict) and isinstance(row.get("summary"), str) and row["summary"].strip()
                    and isinstance(row.get("start"), str)):
                rows.append((entity, row["start"], " ".join(row["summary"].split())[:60]))
    return rows


def _parse(start, tz):
    """(date, aware datetime or None for all day)."""
    try:
        if len(start) == 10:
            return date.fromisoformat(start), None
        moment = datetime.fromisoformat(start)
    except ValueError:
        return None, None
    moment = moment.astimezone(tz) if moment.tzinfo else moment.replace(tzinfo=tz)
    return moment.date(), moment


def due_events(rows, now):
    """[(key, kind, summary, moment)] due now. kind: soon (timed), eve or day (all day)."""
    due = []
    for entity, start, summary in rows:
        day, moment = _parse(start, now.tzinfo)
        if day is None:
            continue
        if moment is not None:
            if moment - LEAD <= now < moment:
                due.append((f"soon|{entity}|{start}|{summary}", "soon", summary, moment))
            continue
        for kind, when in (("eve", datetime.combine(day - timedelta(days=1), EVENING, tzinfo=now.tzinfo)),
                           ("day", datetime.combine(day, MORNING, tzinfo=now.tzinfo))):
            if when <= now < when + LATE:
                due.append((f"{kind}|{entity}|{start}|{summary}", kind, summary, None))
    return due


def _minutes(moment, now):
    left = max(1, round((moment - now).total_seconds() / 60))
    return "in a minute" if left == 1 else f"in {left} minutes"


def _join(items):
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def _pick(kind, choose):
    if choose is not None:
        return choose(LINES[kind])
    try:
        from declan.turn import line_freshness
        return line_freshness.pick(f"calendar:{kind}", LINES[kind], topic=TOPICS[kind])
    except Exception:  # noqa: BLE001 - a line store problem must never stop the reminder
        return _random.choice(LINES[kind])


def compose(due, now, *, choose=None):
    """One announcement for everything due, timed events first, or ""."""
    parts = []
    for kind in ("soon", "day", "eve"):
        items = [(summary, moment) for _, found, summary, moment in due if found == kind][:MAX_EVENTS]
        if not items:
            continue
        if kind == "soon":
            names = [f"{summary} at {moment:%H:%M}, {_minutes(moment, now)}" for summary, moment in items]
        else:
            names = [summary for summary, _ in items]
        parts.append(_pick(kind, choose))
        parts.append(FACTS[kind].replace("{events}", _join(names)))
    from declan.ha import household_language
    return household_language.render(" ".join(parts))


def suspended(house):
    """True while Guest mode is on (or unknown) or nobody is home."""
    if not isinstance(house, dict) or house.get("guest") != "off":
        return True
    people, home = house.get("people"), house.get("home")
    return type(people) is int and type(home) is int and people > 0 and home == 0


def due(connection, *, now=None, quiet=None, choose=None, path=None):
    """Announce whatever is due. Called about once a minute; returns the text said (or "")."""
    if connection is None or not enabled():
        return ""
    now = now or datetime.now().astimezone()
    from declan.ha import household_entities
    try:
        guest_entity = household_entities.guest_mode()
    except ValueError:
        guest_entity = "input_boolean.guest_mode"
    try:
        house = briefing.ha_reads.template(connection, _HOUSE.replace("GUEST", json.dumps(guest_entity)), timeout=5)
        calendars = _calendars(connection)
        if not calendars:
            return ""
        start = datetime.combine(now.date(), day_time.min, tzinfo=now.tzinfo)
        rows = _read_events(connection, calendars, start, start + timedelta(days=2))
    except (OSError, ValueError, TypeError, TimeoutError):
        return ""  # Home Assistant isn't answering: try again next minute
    found = due_events(rows, now)
    if quiet is None:
        from declan.turn import personality_policy
        quiet = personality_policy.quiet_hours(now)
    if quiet:
        found = [event for event in found if event[1] != "soon"]
    with closing(_connect(path)) as db, db:
        db.execute("DELETE FROM announced WHERE at < ?", (now.timestamp() - KEEP_DAYS * 86400,))
        fresh = [event for event in found
                 if db.execute("SELECT 1 FROM announced WHERE key = ?", (event[0],)).fetchone() is None]
        # Used up whether or not it's said, so a suspended reminder never turns up late.
        db.executemany("INSERT OR IGNORE INTO announced VALUES (?, ?)",
                       [(event[0], now.timestamp()) for event in fresh])
    if not fresh or suspended(house):
        return ""
    text = compose(fresh, now, choose=choose)
    announce(connection, text)
    return text


def targets(connection):
    """Every satellite that can take announcements and is online."""
    rows = satellites.from_connection(connection)
    return [row["entity_id"] for row in rows if row["capabilities"]["announce"] and row["state"] not in _OFFLINE]


def announce(connection, text):
    """One call for every satellite, so the rooms hear it together."""
    try:
        entities = targets(connection)
    except (OSError, ValueError, TypeError, TimeoutError):
        return False
    if not entities:
        return False
    try:
        briefing.ha_reads.call(connection, "/api/services/assist_satellite/announce",
                               {"entity_id": entities, "message": text, "preannounce": True}, timeout=60)
    except (OSError, ValueError, TimeoutError):
        return False
    return True
