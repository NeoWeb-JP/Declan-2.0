"""iCloud calendars read by Declan himself over CalDAV, with an app-specific password.

Home Assistant's own iCloud and CalDAV integrations kept failing, which silenced
calendar announcements, the briefing and bin night. Declan now signs in to
iCloud's CalDAV server himself with an Apple ID and an app-specific password
(appleid.apple.com -> Sign-In and Security -> App-Specific Passwords). Those
passwords don't expire, and a refusal is reported in Settings in plain words.

Chosen calendars get IDs like ``icloud.family`` and are read wherever a
calendar entity would be (briefing, announcements, bin night). The Declan 2.0
integration also shows them in Home Assistant as calendar.declan_icloud_*, for
automations. Events are cached for a few minutes so a busy morning doesn't ask
iCloud the same thing over and over.

Repeating events: the server is asked to expand them. If it sends a repeating
event back unexpanded, the common rules (daily, weekly, monthly, yearly, with
an interval, a count or an end date, weekdays, and skipped dates) are expanded
here.
"""
import base64
import json
import logging
import os
import re
import threading
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from xml.etree import (
    ElementTree,  # nosec B405 - parses replies from the configured CalDAV server only
)
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

LOGGER = logging.getLogger(__name__)
PATH = Path(__file__).resolve().parents[2] / ".data" / "icloud-calendar.json"
DEFAULT_SERVER = "https://caldav.icloud.com/"
PREFIX = "icloud."
TIMEOUT = 10
CACHE_SECONDS = 300
MAX_REPLY = 4 * 1024 * 1024
MAX_INSTANCES = 500
_LOCK = threading.Lock()
_CACHE: dict = {}
_DAV, _CAL = "{DAV:}", "{urn:ietf:params:xml:ns:caldav}"
_APPLE_ID = re.compile(r"[^@\s]{1,64}@[^@\s]{1,190}\.[A-Za-z]{2,24}")
_APP_PASSWORD = re.compile(r"[a-z]{4}-?[a-z]{4}-?[a-z]{4}-?[a-z]{4}")
_ID = re.compile(r"icloud\.[a-z0-9_]{1,60}")


class CalendarError(Exception):
    """A plain-words reason iCloud couldn't be read, for Settings and the logs."""


# ---- settings -------------------------------------------------------------------

def _read(path=None):
    try:
        data = json.loads(Path(PATH if path is None else path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write(data, path=None):
    path = Path(PATH if path is None else path)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as handle:
        temporary = Path(handle.name)
        os.chmod(temporary, 0o600)
        handle.write(json.dumps(data, sort_keys=True) + "\n")
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def configured(path=None):
    data = _read(path)
    return bool(data.get("apple_id") and data.get("password"))


def chosen(path=None):
    """[{"id": "icloud.family", "name": "Family", "href": ...}] for the calendars Declan reads."""
    rows = _read(path).get("calendars")
    return [row for row in rows if isinstance(row, dict) and row.get("chosen") and _ID.fullmatch(str(row.get("id")))] \
        if isinstance(rows, list) and configured(path) else []


def ids(path=None):
    return [row["id"] for row in chosen(path)]


def listing(path=None):
    """What Settings shows. Never the password."""
    data = _read(path)
    rows = data.get("calendars") if isinstance(data.get("calendars"), list) else []
    return {"apple_id": data.get("apple_id", ""), "password_saved": bool(data.get("password")),
            "server": data.get("server", DEFAULT_SERVER),
            "calendars": [{key: row.get(key) for key in ("id", "name", "chosen")} for row in rows if isinstance(row, dict)],
            "last_error": data.get("last_error", ""), "last_ok": data.get("last_ok")}


def _slug(name, taken):
    base = re.sub(r"[^a-z0-9]+", "_", name.casefold()).strip("_")[:50] or "calendar"
    slug, number = base, 2
    while PREFIX + slug in taken:
        slug, number = f"{base}_{number}", number + 1
    return PREFIX + slug


def save(payload, *, path=None, opener=None):
    """Save the Apple ID, a new app-specific password (or keep the saved one) and the chosen calendars.

    A new Apple ID or password is checked with iCloud straight away; a refusal
    raises CalendarError and nothing is saved. Returns listing().
    """
    if not isinstance(payload, dict) or not set(payload) <= {"apple_id", "password", "chosen", "forget"}:
        raise ValueError("Send the Apple ID, app-specific password and calendars.")
    if payload.get("forget") is True:
        with _LOCK:
            _write({}, path)
            _CACHE.clear()
        return listing(path)
    data = _read(path)
    apple_id = payload.get("apple_id", data.get("apple_id", ""))
    password = payload.get("password") or data.get("password", "")
    if not isinstance(apple_id, str) or not _APPLE_ID.fullmatch(apple_id.strip()):
        raise ValueError("Enter the Apple ID email address you sign in to iCloud with.")
    if not isinstance(password, str) or not _APP_PASSWORD.fullmatch(password.strip().casefold()):
        raise ValueError("Enter an app-specific password (xxxx-xxxx-xxxx-xxxx) from appleid.apple.com, "
                         "not your Apple ID password.")
    apple_id, password = apple_id.strip(), password.strip().casefold()
    server = data.get("server") or DEFAULT_SERVER
    if apple_id != data.get("apple_id") or password != data.get("password") or not data.get("calendars"):
        found = discover(apple_id, password, server, opener=opener)
        old = {row.get("href"): row for row in data.get("calendars", []) if isinstance(row, dict)}
        taken: set = set()
        rows = []
        for href, name in found:
            previous = old.get(href, {})
            row_id = previous.get("id") if _ID.fullmatch(str(previous.get("id"))) else _slug(name, taken)
            taken.add(row_id)
            rows.append({"id": row_id, "name": name, "href": href, "chosen": bool(previous.get("chosen"))})
        data.update(calendars=rows, last_error="", last_ok=datetime.now(timezone.utc).isoformat(timespec="seconds"))
    wanted = payload.get("chosen")
    if wanted is not None:
        if not isinstance(wanted, list) or not all(isinstance(item, str) for item in wanted):
            raise ValueError("Choose calendars by their IDs.")
        for row in data.get("calendars", []):
            row["chosen"] = row["id"] in wanted
    elif not any(row.get("chosen") for row in data.get("calendars", [])):
        for row in data.get("calendars", []):
            row["chosen"] = True  # first sign-in: read them all until some are picked
    data.update(apple_id=apple_id, password=password, server=server)
    with _LOCK:
        _write(data, path)
        _CACHE.clear()
    return listing(path)


def _note(error=None, path=None):
    """Remember the last problem (or success) for Settings; only writes when something changed."""
    with _LOCK:
        data = _read(path)
        if not data:
            return
        now = datetime.now(timezone.utc)
        if error is None:
            try:
                fresh = now - datetime.fromisoformat(data.get("last_ok") or "") < timedelta(hours=1)
            except ValueError:
                fresh = False
            if not data.get("last_error") and fresh:
                return
            data.update(last_error="", last_ok=now.isoformat(timespec="seconds"))
        elif data.get("last_error") == str(error)[:200]:
            return
        else:
            data["last_error"] = str(error)[:200]
        _write(data, path)


# ---- CalDAV -----------------------------------------------------------------------

class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _opener():
    return build_opener(ProxyHandler({}), _NoRedirect())


def _request(method, url, body, apple_id, password, *, depth="0", opener=None):
    """(final url, XML root). Follows up to three redirects on iCloud's own hosts, keeping the method."""
    token = base64.b64encode(f"{apple_id}:{password}".encode()).decode()
    for _ in range(4):
        parts = urlsplit(url)
        if parts.scheme != "https" or not parts.hostname:
            raise CalendarError("The calendar server must use https.")
        request = Request(url, data=body.encode(), method=method, headers={
            "Authorization": "Basic " + token, "Depth": depth, "Content-Type": "application/xml; charset=utf-8"})
        try:
            with (opener or _opener()).open(request, timeout=TIMEOUT) as response:
                raw = response.read(MAX_REPLY + 1)
        except HTTPError as error:
            location = error.headers.get("Location") if error.code in (301, 302, 307, 308) else None
            error.close()
            if location:
                target = urljoin(url, location)
                host = urlsplit(target).hostname or ""
                if not (host == "icloud.com" or host.endswith(".icloud.com") or host == parts.hostname):
                    raise CalendarError("The calendar server redirected somewhere unexpected.") from None
                url = target
                continue
            if error.code in (401, 403):
                raise CalendarError("iCloud refused the Apple ID or app-specific password. Make a new app-specific "
                                    "password at appleid.apple.com and save it again.") from None
            raise CalendarError(f"iCloud answered with an error (HTTP {error.code}). Try again later.") from None
        except (URLError, TimeoutError, OSError):
            raise CalendarError("Couldn't reach iCloud. Check Declan's internet connection.") from None
        if len(raw) > MAX_REPLY:
            raise CalendarError("iCloud sent more than Declan can read in one go.")
        try:
            return url, ElementTree.fromstring(raw)  # nosec B314 - size-limited reply from the CalDAV server
        except ElementTree.ParseError:
            raise CalendarError("iCloud sent a reply Declan couldn't read.") from None
    raise CalendarError("The calendar server redirected too many times.")


def _href(root, tag, base):
    for found in root.iter(tag):
        href = found.find(_DAV + "href")
        if href is not None and href.text:
            return urljoin(base, href.text.strip())
    return None


def discover(apple_id, password, server=DEFAULT_SERVER, *, opener=None):
    """[(calendar url, name)] for the account's event calendars. Raises CalendarError."""
    body = ('<?xml version="1.0"?><d:propfind xmlns:d="DAV:"><d:prop><d:current-user-principal/>'
            '</d:prop></d:propfind>')
    url, root = _request("PROPFIND", server, body, apple_id, password, opener=opener)
    principal = _href(root, _DAV + "current-user-principal", url)
    if not principal:
        raise CalendarError("iCloud didn't say where this account's calendars are.")
    body = ('<?xml version="1.0"?><d:propfind xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav"><d:prop>'
            '<c:calendar-home-set/></d:prop></d:propfind>')
    url, root = _request("PROPFIND", principal, body, apple_id, password, opener=opener)
    home = _href(root, _CAL + "calendar-home-set", url)
    if not home:
        raise CalendarError("iCloud didn't list a calendar home for this account.")
    body = ('<?xml version="1.0"?><d:propfind xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav"><d:prop>'
            '<d:displayname/><d:resourcetype/><c:supported-calendar-component-set/></d:prop></d:propfind>')
    url, root = _request("PROPFIND", home, body, apple_id, password, depth="1", opener=opener)
    calendars = []
    for response in root.iter(_DAV + "response"):
        href = response.find(_DAV + "href")
        if href is None or not href.text:
            continue
        kinds = response.find(f".//{_DAV}resourcetype")
        if kinds is None or kinds.find(_CAL + "calendar") is None:
            continue
        components = [item.get("name") for item in response.iter(_CAL + "comp")]
        if components and "VEVENT" not in components:
            continue  # a reminders-only list
        name = response.findtext(f".//{_DAV}displayname") or ""
        calendars.append((urljoin(url, href.text.strip()), " ".join(name.split())[:60] or "Calendar"))
    if not calendars:
        raise CalendarError("Signed in, but this Apple ID has no calendars.")
    return calendars


def _stamp(moment):
    return moment.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _fetch(href, start, end, apple_id, password, *, opener=None):
    """Raw iCalendar texts for events overlapping start..end."""
    window = f'start="{_stamp(start)}" end="{_stamp(end)}"'
    body = ('<?xml version="1.0"?><c:calendar-query xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">'
            f'<d:prop><c:calendar-data><c:expand {window}/></c:calendar-data></d:prop>'
            f'<c:filter><c:comp-filter name="VCALENDAR"><c:comp-filter name="VEVENT"><c:time-range {window}/>'
            '</c:comp-filter></c:comp-filter></c:filter></c:calendar-query>')
    _, root = _request("REPORT", href, body, apple_id, password, depth="1", opener=opener)
    return [found.text for found in root.iter(_CAL + "calendar-data") if found.text]


# ---- iCalendar ------------------------------------------------------------------------

def _lines(text):
    """Unfolded (name, {params}, value) lines."""
    unfolded = re.sub(r"\r?\n[ \t]", "", text.replace("\r\n", "\n"))
    for line in unfolded.split("\n"):
        head, _, value = line.partition(":")
        if not head or not _:
            continue
        name, *params = head.split(";")
        yield name.upper(), {key.upper(): val.strip('"') for key, _, val in (p.partition("=") for p in params)}, value


def _unescape(value):
    return re.sub(r"\\([\\;,nN])", lambda m: "\n" if m[1] in "nN" else m[1], value)


def _when(value, params, local):
    """date for all-day, else an aware datetime."""
    value = value.strip()
    if params.get("VALUE") == "DATE" or re.fullmatch(r"\d{8}", value):
        return date(int(value[:4]), int(value[4:6]), int(value[6:8]))
    found = re.fullmatch(r"(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})Z?", value)
    if not found:
        raise ValueError("Bad date-time")
    year, month, day, hour, minute, second = (int(part) for part in found.groups())
    moment = datetime(year, month, day, hour, minute, second)  # noqa: DTZ001 - the zone is added just below
    if value.endswith("Z"):
        return moment.replace(tzinfo=timezone.utc)
    try:
        zone = ZoneInfo(params["TZID"]) if params.get("TZID") else local
    except (ZoneInfoNotFoundError, ValueError):
        zone = local
    return moment.replace(tzinfo=zone)


def parse(text, local=None):
    """Events in one iCalendar text: dicts with uid, summary, location, start, end, rrule, exdates, recurrence_id."""
    local = local or datetime.now().astimezone().tzinfo
    events: list[dict] = []
    current: dict | None = None
    for name, params, value in _lines(text):
        if name == "BEGIN" and value.strip().upper() == "VEVENT":
            current = {"exdates": set(), "rrule": None, "recurrence_id": None, "location": "", "summary": ""}
        elif name == "END" and value.strip().upper() == "VEVENT" and current is not None:
            if current.get("start") is not None:
                events.append(current)
            current = None
        elif current is None:
            continue
        else:
            try:
                if name == "SUMMARY":
                    current["summary"] = " ".join(_unescape(value).split())
                elif name == "LOCATION":
                    current["location"] = " ".join(_unescape(value).split())
                elif name == "UID":
                    current["uid"] = value.strip()
                elif name == "DTSTART":
                    current["start"] = _when(value, params, local)
                elif name == "DTEND":
                    current["end"] = _when(value, params, local)
                elif name == "DURATION":
                    current["duration"] = _duration(value)
                elif name == "RRULE":
                    current["rrule"] = dict(part.partition("=")[::2] for part in value.strip().split(";") if part)
                elif name == "EXDATE":
                    current["exdates"].update(_when(item, params, local) for item in value.split(",") if item.strip())
                elif name == "RECURRENCE-ID":
                    current["recurrence_id"] = _when(value, params, local)
                elif name == "STATUS" and value.strip().upper() == "CANCELLED":
                    current["cancelled"] = True
            except (ValueError, KeyError):
                continue
    for event in events:
        if event.get("end") is None:
            start = event["start"]
            event["end"] = start + (event.pop("duration", None) or
                                    (timedelta(days=1) if isinstance(start, date) and not isinstance(start, datetime)
                                     else timedelta()))
    return events


def _duration(value):
    found = re.fullmatch(r"([+-])?P(?:(\d+)W)?(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?", value.strip())
    if not found:
        raise ValueError("Bad duration")
    sign, weeks, days, hours, minutes, seconds = found.groups()
    span = timedelta(weeks=int(weeks or 0), days=int(days or 0), hours=int(hours or 0),
                     minutes=int(minutes or 0), seconds=int(seconds or 0))
    return -span if sign == "-" else span


_DAYS = {"MO": 0, "TU": 1, "WE": 2, "TH": 3, "FR": 4, "SA": 5, "SU": 6}


def _add_months(moment, months):
    month = moment.month - 1 + months
    year, month = moment.year + month // 12, month % 12 + 1
    try:
        return moment.replace(year=year, month=month)
    except ValueError:
        return None  # 31st in a short month: no occurrence that month


def occurrences(event, start, end):
    """(start, end) pairs of ``event`` overlapping start..end, expanding a simple RRULE."""
    first, span = event["start"], event["end"] - event["start"]
    rule = event.get("rrule")

    def overlaps(moment):
        a, b = _as_datetime(moment, start.tzinfo), _as_datetime(moment + span, start.tzinfo)
        return a < end and (b > start or (a == b and a >= start))
    if not rule:
        return [(first, first + span)] if overlaps(first) else []
    freq = rule.get("FREQ", "").upper()
    try:
        interval = max(1, int(rule.get("INTERVAL", 1)))
        count = int(rule["COUNT"]) if "COUNT" in rule else None
    except ValueError:
        return []
    until = None
    if rule.get("UNTIL"):
        try:
            until = _as_datetime(_when(rule["UNTIL"], {}, start.tzinfo), start.tzinfo)
        except ValueError:
            until = None
    byday = [day.strip().upper() for day in rule.get("BYDAY", "").split(",") if day.strip()[-2:].upper() in _DAYS]
    weekdays = sorted(_DAYS[day[-2:]] for day in byday)
    nth = [(int(day[:-2]), _DAYS[day[-2:]]) for day in byday if re.fullmatch(r"[+-]?[1-5]", day[:-2])]
    if freq not in {"DAILY", "WEEKLY", "MONTHLY", "YEARLY"}:
        return [(first, first + span)] if overlaps(first) else []
    found, made, step = [], 0, 0
    while made < MAX_INSTANCES * 4:
        if freq == "DAILY":
            batch = [first + timedelta(days=step * interval)]
        elif freq == "WEEKLY":
            week = first + timedelta(weeks=step * interval)
            monday = week - timedelta(days=week.weekday())
            batch = ([monday + timedelta(days=day) for day in weekdays] if weekdays else [week])
            batch = [moment for moment in batch if moment >= first]
        elif freq == "MONTHLY" and nth:
            month = _add_months(first.replace(day=1), step * interval)
            batch = sorted(moment for moment in (_nth_weekday(month, which, day) for which, day in nth)
                           if moment is not None and moment >= first)
        elif freq == "MONTHLY":
            batch = [moment for moment in [_add_months(first, step * interval)] if moment is not None]
        else:
            batch = [moment for moment in [_add_months(first, step * interval * 12)] if moment is not None]
        step += 1
        if step > MAX_INSTANCES * 10:
            break
        stop = False
        for moment in batch:
            made += 1
            if (count is not None and made > count) or (until is not None and _as_datetime(moment, start.tzinfo) > until):
                stop = True
                break
            if _as_datetime(moment, start.tzinfo) >= end:
                stop = True
                break
            if moment not in event["exdates"] and overlaps(moment):
                found.append((moment, moment + span))
                if len(found) >= MAX_INSTANCES:
                    return found
        if stop:
            break
    return found


def _nth_weekday(month_start, which, weekday):
    """The ``which``-th ``weekday`` of the month (``which`` -1 is the last), keeping the time of day."""
    if month_start is None:
        return None
    if which > 0:
        offset = (weekday - month_start.weekday()) % 7 + (which - 1) * 7
        moment = month_start + timedelta(days=offset)
    else:
        following = _add_months(month_start, 1)
        if following is None:
            return None
        last = following - timedelta(days=1)
        moment = last - timedelta(days=(last.weekday() - weekday) % 7 + (-which - 1) * 7)
    return moment if moment.month == month_start.month else None


def _as_datetime(moment, tz):
    if isinstance(moment, datetime):
        return moment.astimezone(tz) if moment.tzinfo else moment.replace(tzinfo=tz)
    return datetime.combine(moment, time.min, tzinfo=tz)


def _iso(moment, tz):
    if isinstance(moment, datetime):
        return moment.astimezone(tz).isoformat()
    return moment.isoformat()


def rows_from(texts, start, end):
    """Home Assistant style event dicts (summary, start, end, location), sorted, from raw iCalendar texts."""
    tz = start.tzinfo
    masters, overrides = [], {}
    for text in texts:
        for event in parse(text, tz):
            if event.get("recurrence_id") is not None:
                overrides[(event.get("uid"), _as_datetime(event["recurrence_id"], tz))] = event
            else:
                masters.append(event)
    rows = []
    for event in masters:
        for first, last in occurrences(event, start, end):
            if (event.get("uid"), _as_datetime(first, tz)) in overrides:
                continue  # a moved or changed instance: added below from its own entry
            if not event.get("cancelled"):
                rows.append(_row(event, first, last, tz))
    for event in overrides.values():  # moved instances (and already-expanded replies)
        for first, last in occurrences({**event, "rrule": None}, start, end):
            if not event.get("cancelled"):
                rows.append(_row(event, first, last, tz))
    rows.sort(key=lambda row: (row["start"] if len(row["start"]) > 10 else row["start"] + "T00:00", row["summary"]))
    return rows


def _row(event, first, last, tz):
    return {"summary": event.get("summary") or "Busy", "start": _iso(first, tz), "end": _iso(last, tz),
            "location": event.get("location", "")}


# ---- reading ----------------------------------------------------------------------------

def events(calendar_ids, start, end, *, path=None, opener=None, now=None):
    """{calendar id: [event dicts]} for chosen iCloud calendars. Raises CalendarError only if none could be read."""
    data = _read(path)
    rows = {row["id"]: row for row in chosen(path)}
    found, error = {}, None
    clock = now if now is not None else datetime.now(timezone.utc).timestamp()
    for calendar_id in dict.fromkeys(calendar_ids):
        row = rows.get(calendar_id)
        if row is None:
            continue
        key = (row["href"], start.isoformat(), end.isoformat())
        with _LOCK:
            cached = _CACHE.get(key)
        if cached and clock - cached[0] < CACHE_SECONDS:
            found[calendar_id] = cached[1]
            continue
        try:
            texts = _fetch(row["href"], start, end, data["apple_id"], data["password"], opener=opener)
            found[calendar_id] = rows_from(texts, start, end)
        except CalendarError as caught:
            error = caught
            LOGGER.warning("iCloud calendar %s unreadable: %s", calendar_id, caught)
            continue
        with _LOCK:
            if len(_CACHE) > 200:
                _CACHE.clear()
            _CACHE[key] = (clock, found[calendar_id])
    if error is not None:
        _note(error, path)
    elif found:
        _note(None, path)
    if not found and error is not None:
        raise error
    return found


def names(path=None):
    """{calendar id: display name} for the chosen calendars."""
    return {row["id"]: row["name"] for row in chosen(path)}
