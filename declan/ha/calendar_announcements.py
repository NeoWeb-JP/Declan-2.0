"""Calendar announcements (FUT-79, #834).

Declan says what's coming up on the household's calendar, unasked, on every
satellite that takes announcements:

- A meeting or event with a time: 15 minutes before you need to leave. When
  the event has a place, Declan asks Waze (Home Assistant's Waze Travel Time
  integration, live traffic) how long the drive from home is, and announces
  the drive time plus 15 minutes before it starts: "Heads up. Dentist at
  10:30 at Smile Dental. It's a 40 minute drive, so leave in 15 minutes."
  No place, an online meeting (a link, Teams, Zoom...), Waze not set up or not
  answering: 15 minutes before it starts, as before. The drive is checked
  again every 10 minutes as the event gets closer (every 5 in the last hour),
  so traffic counts.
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

Also (FUT-83 to FUT-85):

- Only the rooms where someone is hear it (``occupancy``), with every room as
  the fallback.
- Leave now: for an event with a drive, a second, short nudge when it's time
  to go ("Time to go. Dentist at 10:30 at Smile Dental, a 40 minute drive.").
- Traffic: if the drive grows by 10 minutes or more after the first reminder,
  and it isn't time to go yet, Declan says so once with the new leaving time.
- Bin night: at 19:00 the evening before a collection, "Bin night. Recycling
  goes out tonight." From the bins calendar or sensor in the briefing
  settings. Only skipped when nobody's home (Guest mode doesn't hide bins).
"""
import json
import logging
import secrets
import re
import sqlite3
from contextlib import closing
from datetime import date, datetime, time as day_time, timedelta
from pathlib import Path

from declan.ha import briefing, house_info, satellites

LOGGER = logging.getLogger(__name__)

PATH = Path(__file__).resolve().parents[2] / ".data" / "calendar-announcements.sqlite3"
LEAD = timedelta(minutes=15)
MAX_TRAVEL = timedelta(hours=3)  # longer than this is a wrong address, not a drive
TRAVEL_REFRESH = 10 * 60
CLOSE_REFRESH = 5 * 60  # in the last hour, so a traffic warning still comes in time
CLOSE = timedelta(hours=1)
LEAVE_WINDOW = timedelta(minutes=5)  # a late "time to go" is still useful for 5 minutes
TRAFFIC_WORSE = 10  # minutes added to the drive before Declan warns
_ONLINE = re.compile(r"https?://|www\.|\b(?:teams|zoom|google meet|meet\.google|webex|skype|online|virtual|"
                     r"phone|call|facetime|whatsapp)\b|^\+?[\d ()-]{6,}$", re.IGNORECASE)
_REGIONS = {"US": "us", "CA": "na", "MX": "na", "IL": "il", "AU": "au", "NZ": "au"}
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
    "leave": ("Time to go.", "Keys, wallet, phone. Go.", "Off you go, then."),
    "traffic": ("Traffic update, and it's not good.", "Bad news from the roads.", "The traffic has opinions today."),
    "bins": ("Bin night.", "It's bin night, my bru.", "The bins won't walk themselves out."),
}
TOPICS = {
    "soon": "a short heads-up that a calendar event is coming up and it's nearly time to go (the details are said straight after)",
    "eve": "a short warning that something is on the calendar tomorrow (the event is said straight after)",
    "day": "a short opener before saying what's on the calendar today (the event is said straight after)",
    "leave": "a short nudge that it's time to leave the house now for an appointment (details said straight after)",
    "traffic": "a short warning that traffic has got worse for a trip (the new timing is said straight after)",
    "bins": "a short reminder that tonight is bin night (which bins is said straight after)",
}
FACTS = {"eve": "Tomorrow: {events}.", "day": "Today: {events}."}


def _connect(path=None):
    path = Path(PATH if path is None else path)
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=5)
    db.execute("CREATE TABLE IF NOT EXISTS announced (key TEXT PRIMARY KEY, at REAL NOT NULL)")
    db.execute("CREATE TABLE IF NOT EXISTS travel (key TEXT PRIMARY KEY, minutes REAL, checked REAL NOT NULL)")
    db.execute("CREATE TABLE IF NOT EXISTS reminded (key TEXT PRIMARY KEY, drive REAL NOT NULL, at REAL NOT NULL)")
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
    """[(calendar, start text, summary, location)] straight from calendar.get_events."""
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
                raw = row.get("location")
                location = raw if isinstance(raw, str) else ""
                rows.append((entity, _all_day_start(row["start"], row.get("end")), " ".join(row["summary"].split())[:60],
                             " ".join(location.split())[:200]))
    return rows


def _all_day_start(start, end):
    """Some calendars (CalDAV, iCloud, Outlook feeds) send an all-day event as midnight to
    midnight instead of a plain date. Treat it as the date, or it looks like a 00:00
    meeting whose reminder falls in quiet hours and is never said."""
    if len(start) == 10 or not isinstance(end, str) or len(end) == 10:
        return start
    try:
        first, last = datetime.fromisoformat(start), datetime.fromisoformat(end)
        if (first.time() == last.time() == day_time.min and first.utcoffset() == last.utcoffset()
                and last - first >= timedelta(hours=23)):
            return first.date().isoformat()  # midnight to midnight as sent (e.g. UTC in summer)
        if first.tzinfo:
            first = first.astimezone()
        if last.tzinfo:
            last = last.astimezone()
        if first.tzinfo is not None and last.tzinfo is None:
            last = last.replace(tzinfo=first.tzinfo)
        elif first.tzinfo is None and last.tzinfo is not None:
            first = first.replace(tzinfo=last.tzinfo)
    except (ValueError, TypeError):
        return start
    midnight = day_time.min
    if first.time() == midnight and last.time() == midnight and last - first >= timedelta(hours=23):
        return first.date().isoformat()
    return start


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


def travels(location):
    """True for a place you drive to; False for nothing, a link or an online meeting."""
    return bool(location) and not _ONLINE.search(location)


def place(location):
    """What to call the place out loud: the first part of the address ("Smile Dental")."""
    first = location.split(",")[0].strip()
    return first if 2 < len(first) <= 40 and not re.fullmatch(r"[\d\s\w]{0,8}\d[\d\s\w]{0,8}", first) else ""


def due_events(rows, now, travel=None):
    """[(key, kind, summary, moment, drive minutes or None, location)] due now.

    kind: soon (timed), eve or day (all day). ``travel(key, location)`` gives
    the drive in minutes (or None); it's only asked for timed events with a
    place that could be due within MAX_TRAVEL.
    """
    due = []
    for entity, start, summary, location in rows:
        day, moment = _parse(start, now.tzinfo)
        if day is None:
            continue
        if moment is not None:
            key = f"soon|{entity}|{start}|{summary}"
            drive = None
            if travel is not None and travels(location) and moment - MAX_TRAVEL - LEAD <= now < moment:
                drive = travel(key, location, close=now >= moment - CLOSE)
            lead = LEAD + timedelta(minutes=drive or 0)
            if moment - lead <= now < moment:
                due.append((key, "soon", summary, moment, drive, location))
            if drive and moment - timedelta(minutes=drive) <= now < min(moment, moment - timedelta(minutes=drive)
                                                                        + LEAVE_WINDOW):
                due.append(("leave" + key[4:], "leave", summary, moment, drive, location))
            continue
        for kind, when in (("eve", datetime.combine(day - timedelta(days=1), EVENING, tzinfo=now.tzinfo)),
                           ("day", datetime.combine(day, MORNING, tzinfo=now.tzinfo))):
            if when <= now < when + LATE:
                due.append((f"{kind}|{entity}|{start}|{summary}", kind, summary, None, None, location))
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
        return secrets.choice(LINES[kind])


def _timed(summary, moment, drive, location, now):
    """"Dentist at 10:30, in 15 minutes." or, with a drive, when to leave."""
    if drive is None:
        return f"{summary} at {moment:%H:%M}, {_minutes(moment, now)}."
    where = place(location)
    head = f"{summary} at {moment:%H:%M}" + (f" at {where}" if where else "") + "."
    minutes = max(1, round(drive))
    trip = "It's a minute's drive" if minutes == 1 else f"It's a {minutes} minute drive"
    leave = (moment - timedelta(minutes=drive) - now).total_seconds() / 60
    if leave >= 1.5:
        return f"{head} {trip}, so leave in {round(leave)} minutes."
    if leave > -1:
        return f"{head} {trip}, so leave now."
    return f"{head} {trip}, so you should already be on your way."


def _leave(summary, moment, drive, location):
    where = place(location)
    minutes = max(1, round(drive))
    return (f"{summary} at {moment:%H:%M}" + (f" at {where}" if where else "")
            + (", a minute's drive." if minutes == 1 else f", a {minutes} minute drive."))


def _traffic(summary, moment, drive, now):
    minutes = max(1, round(drive))
    leave = (moment - timedelta(minutes=drive) - now).total_seconds() / 60
    when = (f"leave in {round(leave)} minutes" if leave >= 1.5 else "leave now" if leave > -1
            else "you should already be on your way")
    return f"It's now a {minutes} minute drive to {summary}, so {when}."


def compose(due, now, *, choose=None):
    """One announcement for everything due, timed events first, or ""."""
    parts = []
    for kind in ("leave", "traffic", "soon", "day", "eve", "bins"):
        items = [item for item in due if item[1] == kind][:MAX_EVENTS]
        if not items:
            continue
        parts.append(_pick(kind, choose))
        if kind == "soon":
            parts.extend(_timed(summary, moment, drive, location, now)
                         for _, _, summary, moment, drive, location in items)
        elif kind == "leave":
            parts.extend(_leave(summary, moment, drive, location) for _, _, summary, moment, drive, location in items)
        elif kind == "traffic":
            parts.extend(_traffic(summary, moment, drive, now) for _, _, summary, moment, drive, _ in items)
        elif kind == "bins":
            names = _join([item[2] for item in items])
            parts.append(f"{names} {'go' if len(items) > 1 or names.endswith('s') else 'goes'} out tonight.")
        else:
            parts.append(FACTS[kind].replace("{events}", _join([item[2] for item in items])))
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
    if connection is None or not (enabled() or _setting("bin_night")):
        return ""
    now = now or datetime.now().astimezone()
    from declan.ha import household_entities
    try:
        guest_entity = household_entities.guest_mode()
    except ValueError:
        guest_entity = "input_boolean.guest_mode"
    rows = []
    try:
        house = briefing.ha_reads.template(connection, _HOUSE.replace("GUEST", json.dumps(guest_entity)), timeout=5)
        calendars = _calendars(connection) if enabled() else []
        if calendars:
            start = datetime.combine(now.date(), day_time.min, tzinfo=now.tzinfo)
            rows = _read_events(connection, calendars, start, start + timedelta(days=2))
    except (OSError, ValueError, TypeError, TimeoutError):
        return ""  # Home Assistant isn't answering: try again next minute
    found = due_events(rows, now, travel=_traveller(connection, now, path))
    if not _setting("leave_now"):
        found = [event for event in found if event[1] != "leave"]
    if quiet is None:
        from declan.turn import personality_policy
        quiet = personality_policy.quiet_hours(now)
    if quiet:
        found = [event for event in found if event[1] not in {"soon", "leave"}]
    with closing(_connect(path)) as db, db:
        db.execute("DELETE FROM announced WHERE at < ?", (now.timestamp() - KEEP_DAYS * 86400,))
        db.execute("DELETE FROM reminded WHERE at < ?", (now.timestamp() - KEEP_DAYS * 86400,))
        fresh = [event for event in found
                 if db.execute("SELECT 1 FROM announced WHERE key = ?", (event[0],)).fetchone() is None]
        # A first reminder that's already at (or past) leaving time makes the "time to go" redundant.
        for event in fresh:
            if event[1] == "soon" and event[4] and (event[3] - timedelta(minutes=event[4]) - now) <= timedelta(
                    minutes=1.5):
                fresh = [other for other in fresh if other[0] != "leave" + event[0][4:]]
                db.execute("INSERT OR IGNORE INTO announced VALUES (?, ?)", ("leave" + event[0][4:], now.timestamp()))
        if not quiet and _setting("leave_now"):
            worse = _worse_traffic(db, found, now)
            warned = {event[0][len("traffic"):] for event in worse}
            fresh = [event for event in fresh if not (event[1] == "leave" and event[0][len("leave"):] in warned)]
            db.executemany("INSERT OR IGNORE INTO announced VALUES (?, ?)",
                           [("leave" + suffix, now.timestamp()) for suffix in warned])  # the warning says when to go
            fresh += worse
        # Used up whether or not it's said, so a suspended reminder never turns up late.
        db.executemany("INSERT OR IGNORE INTO announced VALUES (?, ?)",
                       [(event[0], now.timestamp()) for event in fresh])
        db.executemany("INSERT OR IGNORE INTO reminded VALUES (?, ?, ?)",
                       [(event[0], event[4], now.timestamp()) for event in fresh if event[1] == "soon" and event[4]])
    nobody_home = suspended({**house, "guest": "off"}) if isinstance(house, dict) else True
    if suspended(house):
        if fresh:
            LOGGER.info("Calendar announcement skipped (%s): %d event(s)",
                        "nobody home" if nobody_home else "guest mode on or unreadable", len(fresh))
        fresh = []  # Guest mode or nobody home: the calendar stays quiet
    bins = [] if nobody_home else _bin_night(connection, now, path=path)
    fresh += bins
    if fresh and _muted(now):
        # "Mute announcements for 3 days": dropped, not said late (already marked announced).
        LOGGER.info("Calendar announcement muted: %s", ", ".join(sorted({event[1] for event in fresh})))
        fresh = []
    if not fresh:
        return ""
    text = compose(fresh, now, choose=choose)
    if not announce(connection, text):
        LOGGER.warning("Calendar announcement could not be said on any satellite: %s",
                       ", ".join(sorted({event[1] for event in fresh})))
    else:
        LOGGER.info("Calendar announcement said: %s", ", ".join(sorted({event[1] for event in fresh})))
    return text


def _muted(now):
    from declan.ha import announcement_mute
    return announcement_mute.muted(now)


def _setting(key):
    try:
        return house_info.get(key) is True
    except (OSError, ValueError, KeyError):
        return False


def _worse_traffic(db, found, now):
    """FUT-85: events reminded about whose drive has grown by TRAFFIC_WORSE minutes, before leaving time."""
    worse = []
    for event in found:
        key, kind, summary, moment, drive, location = event
        if kind != "soon" or not drive:
            continue
        row = db.execute("SELECT drive FROM reminded WHERE key = ?", (key,)).fetchone()
        if row is None or drive - row[0] < TRAFFIC_WORSE or now >= moment:
            continue
        warn = "traffic" + key[4:]
        if db.execute("SELECT 1 FROM announced WHERE key = ?", (warn,)).fetchone() is None:
            worse.append((warn, "traffic", summary, moment, drive, location))
    return worse


def _bin_night(connection, now, *, path=None):
    """FUT-84: at 19:00 the evening before a collection, which bins go out. Once per evening."""
    evening = datetime.combine(now.date(), EVENING, tzinfo=now.tzinfo)
    if not _setting("bin_night") or not evening <= now < evening + LATE:
        return []
    key = f"bins|{now.date().isoformat()}"
    with closing(_connect(path)) as db, db:
        if db.execute("SELECT 1 FROM announced WHERE key = ?", (key,)).fetchone():
            return []
        try:
            names = briefing.bins_tomorrow(connection, now=now)
        except (OSError, ValueError, TypeError, TimeoutError):
            return []  # try again next minute
        db.execute("INSERT OR IGNORE INTO announced VALUES (?, ?)", (key, now.timestamp()))
    return [(key, "bins", name, None, None, "") for name in names]


def _region(connection):
    """Waze's server for the home country in Home Assistant (eu unless it says otherwise)."""
    try:
        config = briefing.ha_reads.call(connection, "/api/config", timeout=5)
    except (OSError, ValueError, TimeoutError):
        config = None
    country = config.get("country") if isinstance(config, dict) else None
    return _REGIONS.get(country.upper(), "eu") if isinstance(country, str) else "eu"


def drive_minutes(connection, location, region):
    """Live drive from home with Waze, in minutes, or None (not set up, no route, silly answer)."""
    data = briefing.ha_reads.call(connection, "/api/services/waze_travel_time/get_travel_times?return_response",
                                  {"origin": "zone.home", "destination": location, "region": region,
                                   "realtime": True}, timeout=15)
    response = data.get("service_response") if isinstance(data, dict) else None
    routes = response.get("routes") if isinstance(response, dict) else None
    times = [route["duration"] for route in routes if isinstance(route, dict)
             and type(route.get("duration")) in (int, float) and route["duration"] >= 0] if isinstance(routes, list) else []
    if not times or min(times) > MAX_TRAVEL.total_seconds() / 60:
        return None
    return float(min(times))


def _traveller(connection, now, path):
    """travel(key, location): the drive in minutes, cached and refreshed every TRAVEL_REFRESH seconds."""
    region: list[str] = []

    def travel(key, location, close=False):
        stamp = now.timestamp()
        with closing(_connect(path)) as db:
            row = db.execute("SELECT minutes, checked FROM travel WHERE key = ?", (key,)).fetchone()
        if row is not None and stamp - row[1] < (CLOSE_REFRESH if close else TRAVEL_REFRESH):
            return row[0]
        if not region:
            region.append(_region(connection))
        try:
            minutes = drive_minutes(connection, location, region[0])
        except (OSError, ValueError, TypeError, TimeoutError):
            minutes = row[0] if row is not None else None  # keep the last answer if Waze is down
        with closing(_connect(path)) as db, db:
            db.execute("INSERT INTO travel VALUES (?, ?, ?) ON CONFLICT(key) DO UPDATE SET "
                       "minutes = excluded.minutes, checked = excluded.checked", (key, minutes, stamp))
            db.execute("DELETE FROM travel WHERE checked < ?", (stamp - KEEP_DAYS * 86400,))
        return minutes
    return travel


def targets(connection):
    """Satellites that can take announcements and are online, in the rooms where someone is (FUT-83)."""
    from declan.ha import music_dip, occupancy
    rows = satellites.from_connection(connection)
    online = [row["entity_id"] for row in rows if row["capabilities"]["announce"] and row["state"] not in _OFFLINE]
    return occupancy.where_people_are(music_dip.caller(connection), online)


def announce(connection, text):
    """One call for every satellite, so the rooms hear it together."""
    try:
        entities = targets(connection)
    except (OSError, ValueError, TypeError, TimeoutError):
        return False
    if not entities:
        return False
    from declan.ha import music_dip
    try:
        with music_dip.around(music_dip.caller(connection), entities):  # FUT-10
            briefing.ha_reads.call(connection, "/api/services/assist_satellite/announce",
                                   {"entity_id": entities, "message": text, "preannounce": True}, timeout=60)
    except (OSError, ValueError, TimeoutError):
        return False
    return True
