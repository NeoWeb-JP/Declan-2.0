"""Morning briefing (FUT-29, #834).

"What's my day look like?", "morning briefing", "brief me": a short briefing
of the weather, today's calendar, the car's charge and bin day. It's added to
the Good Morning routine's reply too (Settings -> Household -> Briefing), and
never on the first wake word of the day.

- Reads only the sources switched on in Settings (``house_info.briefing``).
  A source that's missing, empty or not answering is skipped silently.
- Short: at most about 45 words (roughly 15 seconds spoken). Parts are added
  in order (weather, bins, calendar, car) and the rest dropped if it runs long.
- Guest mode: weather and bins only. The calendar and the car stay private.
- Bins are only mentioned when a collection is today or tomorrow.

"What's on my calendar?", "what have I got on tomorrow?": the briefing's
calendars for today or tomorrow (FUT-07). The household shares one calendar, so
"my" and "our" read the same one whoever asks. Private in guest mode.
"""
import logging
import os
import re
import time
from datetime import date, datetime, timedelta
from datetime import time as day_time

from declan.core.execution_results import ExecutionResult, Outcome
from declan.ha import car, ha_reads, house_info, icloud_calendar

LOGGER = logging.getLogger(__name__)
MAX_WORDS = 45
MAX_EVENTS = 3
_ASK = re.compile(r"(?:what(?:'s| is| does) (?:my|our|the) day (?:look(?:ing)? like|got in store|have in store)"
                  r"|what(?:'s| is) (?:on |happening )?(?:for |on )?today|what(?:'s| is) (?:on )?the plan (?:for )?today"
                  r"|(?:give me |read me |do )?(?:the |my |a |our )?(?:morning |daily )?briefing(?: please)?"
                  r"|brief me(?: please)?|what do i need to know (?:about )?today)")
_DAY = r"(?: for)?(?: (?P<day>today|tonight|tomorrow))?"
_CALENDAR_ASK = re.compile(
    rf"(?:what(?:'s| is)(?: on)? (?:my|our|the) (?:calendar|diary|schedule|agenda)|read (?:me )?(?:my|our|the) calendar"
    rf"|what(?:'s| is) on (?:my|our|the) calendar){_DAY}"
    r"|what (?:have|do) (?:i|we) (?:got |have |got on |have on |on )?(?:on )?(?P<when>today|tonight|tomorrow)"
    r"|what(?:'ve| have) (?:i|we) got (?:on )?(?P<when2>today|tonight|tomorrow)"
    r"|(?:am i|are we) (?:doing anything|busy) (?P<when3>today|tonight|tomorrow)")
_CONDITIONS = {
    "clear-night": "clear", "cloudy": "cloudy", "exceptional": "unusual weather", "fog": "foggy", "hail": "hail",
    "lightning": "thunderstorms", "lightning-rainy": "thunderstorms and rain", "partlycloudy": "partly cloudy",
    "pouring": "heavy rain", "rainy": "rain", "snowy": "snow", "snowy-rainy": "sleet", "sunny": "sunny",
    "windy": "windy", "windy-variant": "windy and cloudy",
}
_UNKNOWN = frozenset({"unknown", "unavailable", "", "none"})


def _saved_home(key):
    """Settings -> Household wins over declan.env for this home detail."""
    from declan.turn import household_settings
    return household_settings.home(key)


def match(phrase):
    """("briefing",) | ("calendar", 0 today or 1 tomorrow) | None."""
    if not isinstance(phrase, str):
        return None
    text = " ".join(phrase.casefold().replace("’", "'").split()).strip(" ?.!")
    text = re.sub(r"^(?:declan,? |hey declan,? |howzit declan,? |morning declan,? |good morning declan,? )", "", text)
    text = re.sub(r",? declan$", "", text)
    if _ASK.fullmatch(text):
        return ("briefing",)
    found = _CALENDAR_ASK.fullmatch(text)
    if found:
        day = next((word for word in found.groups() if word), "today")
        return ("calendar", 1 if day == "tomorrow" else 0)
    return None


def _number(value):
    return round(value) if type(value) in (int, float) else None


def weather(connection, *, timeout=4):
    entity = (_saved_home("weather_entity") or os.environ.get("DECLAN_WEATHER_ENTITY", "weather.forecast_home").strip())
    if not re.fullmatch(r"weather\.[a-z0-9_]+", entity):
        return None
    data = ha_reads.call(connection, "/api/services/weather/get_forecasts?return_response",
                         {"entity_id": entity, "type": "daily"}, timeout=timeout)
    response = data.get("service_response") if isinstance(data, dict) else None
    forecast = ((response or {}).get(entity) or {}).get("forecast") if isinstance(response, dict) else None
    if not isinstance(forecast, list) or not forecast or not isinstance(forecast[0], dict):
        return None
    today = forecast[0]
    raw_condition = today.get("condition")
    condition = _CONDITIONS.get(raw_condition) if isinstance(raw_condition, str) else None
    high, low, rain = _number(today.get("temperature")), _number(today.get("templow")), _number(
        today.get("precipitation_probability"))
    parts = []
    if condition:
        parts.append(condition)
    if high is not None:
        parts.append(f"a high of {high}" + (f" and a low of {low}" if low is not None else ""))
    if rain is not None and rain >= 20:
        parts.append(f"{rain}% chance of rain")
    return "Today: " + ", ".join(parts) + "." if parts else None


def _when(value):
    """(date, "10:30" or None for all day) from an event's start."""
    if not isinstance(value, str):
        return None, None
    try:
        if len(value) == 10:
            return date.fromisoformat(value), None
        moment = datetime.fromisoformat(value)
    except ValueError:
        return None, None
    moment = moment.astimezone() if moment.tzinfo else moment
    return moment.date(), f"{moment:%H:%M}"


def calendar_rows(connection, entities, start, end, *, timeout=4):
    """{calendar: [event dicts]} read one calendar at a time.

    One request for every calendar fails as a whole when any one of them fails (an
    iCloud login that has expired, a calendar whose integration was removed), and then
    nothing is said at all, not even the bins. So each calendar is asked for on its own
    and a calendar that fails is skipped and logged. All of them together get about
    twice ``timeout``; calendars not reached in that time are skipped. Raises the last
    error only when no calendar could be read, so callers still know Home Assistant
    isn't answering."""
    deadline = time.monotonic() + timeout * 2
    found: dict = {}
    failed: list[str] = []
    error: Exception | None = None
    icloud = [entity for entity in dict.fromkeys(entities) if entity.startswith(icloud_calendar.PREFIX)]
    if icloud:
        # Read by Declan himself over CalDAV, not through Home Assistant.
        try:
            found.update(icloud_calendar.events(icloud, start, end))
        except icloud_calendar.CalendarError as caught:
            error = caught
        failed.extend(entity for entity in icloud if entity not in found)
    for entity in dict.fromkeys(entities):
        if entity.startswith(icloud_calendar.PREFIX):
            continue
        left = deadline - time.monotonic()
        if left <= 0.5:
            failed.append(entity)
            continue
        try:
            data = ha_reads.call(connection, "/api/services/calendar/get_events?return_response",
                                 {"entity_id": [entity], "start_date_time": start.isoformat(),
                                  "end_date_time": end.isoformat()}, timeout=min(timeout, left))
        except (OSError, ValueError, TypeError, TimeoutError) as caught:
            failed.append(entity)
            error = caught
            continue
        response = data.get("service_response") if isinstance(data, dict) else None
        rows = ((response or {}).get(entity) or {}).get("events") if isinstance(response, dict) else None
        found[entity] = [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []
    if failed:
        LOGGER.warning("Calendar read skipped %s (%s)", ", ".join(failed), error or "out of time")
    if not found and error is not None:
        raise OSError(str(error)) if isinstance(error, icloud_calendar.CalendarError) else error
    return found


def _events(connection, entities, start, end, *, timeout=4):
    found = calendar_rows(connection, entities, start, end, timeout=timeout)
    events = []
    for entity in entities:
        rows = found.get(entity)
        for row in rows if isinstance(rows, list) else ():
            if isinstance(row, dict) and isinstance(row.get("summary"), str) and row["summary"].strip():
                day, clock = _when(row.get("start"))
                events.append((day, clock or "", row["summary"].strip()[:60]))
    return sorted(events, key=lambda event: (event[0] or date.min, event[1]))


def _calendars(connection):
    """Every calendar: Home Assistant's, then the iCloud ones Declan reads himself.

    The integration's calendar.declan_icloud_* entities are the same iCloud calendars
    shown to Home Assistant, so they're left out here to avoid saying events twice.
    Once Declan reads iCloud himself, Home Assistant's CalDAV calendars are left out
    too: they're the old copies of the same iCloud calendars (and the ones that keep
    failing with "Request failed to iCloud")."""
    own = icloud_calendar.ids()
    skip = " | reject('in', integration_entities('caldav'))" if own else ""
    # Paprika's meal plan calendars are meals, not events: the briefing says dinner on its own line.
    skip += " | reject('in', integration_entities('paprika'))"
    try:
        rows = ha_reads.template(connection, "{{ states.calendar | rejectattr('state', 'in', ['unavailable', 'unknown'])"
                                             " | map(attribute='entity_id')" + skip + " | list | to_json }}")
    except (OSError, ValueError, TypeError, TimeoutError):
        if not own:
            raise
        rows = []
    found = [row for row in rows if isinstance(row, str) and not row.startswith("calendar.declan_icloud_")] \
        if isinstance(rows, list) else []
    return found + own


def calendar(connection, *, now=None, timeout=4, day=0):
    """Events left today (``day`` 0) or all of tomorrow (1), or None with no calendars."""
    now = now or datetime.now().astimezone()
    chosen = house_info.split(house_info.get("calendars"))
    if not chosen:
        bins = house_info.get("bins")
        chosen = [entity for entity in _calendars(connection) if entity != bins]
    if not chosen:
        return None
    target = now.date() + timedelta(days=day)
    start = now if day == 0 else datetime.combine(target, day_time.min, tzinfo=now.tzinfo)
    end = datetime.combine(target + timedelta(days=1), day_time.min, tzinfo=now.tzinfo)
    events = [event for event in _events(connection, chosen, start, end, timeout=timeout)
              if event[0] in {None, target}]
    when = " tomorrow" if day else ""
    if not events:
        return f"Nothing on the calendar{when}."
    named = [f"{summary} at {clock}" if clock else summary for _, clock, summary in events[:MAX_EVENTS]]
    more = len(events) - len(named)
    listed = named[0] if len(named) == 1 else ", ".join(named[:-1]) + " and " + named[-1]
    if more:
        listed = ", ".join(named) + f" and {more} more"
    return f"On the calendar{when}: {listed}."


def dinner(connection, *, now=None):
    """Tonight's dinner from the Paprika meal plan ("Dinner tonight: Spinach Dal."), or None."""
    from declan.ha import paprika
    planned = paprika.meals(connection, day=0, now=now, meal="dinner")
    if not planned:
        return None
    names = [name for _, name in planned][:3]
    listed = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
    return f"Dinner tonight: {listed}."


def bins_tomorrow(connection, *, now=None, timeout=4):
    """FUT-84: the bins collected tomorrow (["Recycling"]), or [] when none or not set up."""
    entity = house_info.get("bins")
    if not entity:
        return []
    now = now or datetime.now().astimezone()
    tomorrow = now.date() + timedelta(days=1)
    if entity.startswith(("calendar.", icloud_calendar.PREFIX)):
        start = datetime.combine(now.date(), day_time.min, tzinfo=now.tzinfo)
        events = _events(connection, [entity], start, start + timedelta(days=2), timeout=timeout)
        return list(dict.fromkeys(summary for day, _, summary in events if day == tomorrow))[:3]
    state = ha_reads.call(connection, f"/api/states/{entity}", timeout=timeout)
    if not isinstance(state, dict) or not isinstance(state.get("state"), str):
        return []
    raw_attributes = state.get("attributes")
    attributes: dict = raw_attributes if isinstance(raw_attributes, dict) else {}
    days = attributes.get("daysTo")
    if days == 1 or re.search(r"\btomorrow\b", state["state"], re.IGNORECASE):
        name = attributes.get("friendly_name")
        return [name if isinstance(name, str) and name.strip() else "The bins"]
    return []


def bins(connection, *, now=None, timeout=4):
    entity = house_info.get("bins")
    if not entity:
        return None
    now = now or datetime.now().astimezone()
    if entity.startswith(("calendar.", icloud_calendar.PREFIX)):
        start = datetime.combine(now.date(), day_time.min, tzinfo=now.tzinfo)
        events = _events(connection, [entity], start, start + timedelta(days=2), timeout=timeout)
        today = [summary for day, _, summary in events if day == now.date()]
        tomorrow = [summary for day, _, summary in events if day == now.date() + timedelta(days=1)]
        if today:
            return f"Bins: {' and '.join(today[:2])} today."
        if tomorrow:
            return f"Bins: {' and '.join(tomorrow[:2])} tomorrow, so out they go tonight."
        return None
    state = ha_reads.call(connection, f"/api/states/{entity}", timeout=timeout)
    if not isinstance(state, dict):
        return None
    value = state.get("state")
    raw_attributes = state.get("attributes")
    attributes: dict = raw_attributes if isinstance(raw_attributes, dict) else {}
    if not isinstance(value, str) or value.casefold() in _UNKNOWN:
        return None
    days = attributes.get("daysTo")
    soon = (type(days) is int and 0 <= days <= 1) or bool(re.search(r"\b(?:today|tomorrow)\b", value, re.IGNORECASE))
    if not soon:
        return None
    name = attributes.get("friendly_name") if isinstance(attributes.get("friendly_name"), str) else "Bins"
    text = value if re.search(r"[a-z]", value, re.IGNORECASE) else f"in {value} days"
    if type(days) is int and not re.search(r"\b(?:today|tomorrow)\b", value, re.IGNORECASE):
        text = "today" if days == 0 else "tomorrow"
    return f"{name}: {text}."


def compose(connection, *, guest=False, now=None, timeout=4):
    """The briefing text, or "" when nothing is configured or answering."""
    try:
        items = house_info.split(house_info.get("briefing"))
    except (OSError, ValueError, KeyError):
        items = list(house_info.BRIEFING_ITEMS)
    order = [item for item in ("weather", "bins", "calendar", "dinner", "car") if item in items]
    if guest:
        order = [item for item in order if item in {"weather", "bins"}]
    readers = {"weather": lambda: weather(connection, timeout=timeout),
               "bins": lambda: bins(connection, now=now, timeout=timeout),
               "calendar": lambda: calendar(connection, now=now, timeout=timeout),
               "dinner": lambda: dinner(connection, now=now),
               "car": lambda: car.summary(connection)}
    parts, words = [], 0
    for item in order:
        try:
            part = readers[item]()
        except (OSError, ValueError, TypeError, KeyError, AttributeError, TimeoutError):
            part = None  # a missing source is skipped silently
        if not part:
            continue
        count = len(part.split())
        if words + count > MAX_WORDS:
            break
        parts.append(part)
        words += count
    return " ".join(parts)


def result(request, connection, *, guest):
    if request is None:
        return None
    if connection is None:
        return ExecutionResult("The Home Assistant connection isn't configured.", Outcome.NOT_CONFIGURED)
    if request[0] == "calendar":
        if guest:
            return ExecutionResult("The calendar stays private while guests are here.", Outcome.CHAT_ANSWER)
        try:
            text = calendar(connection, day=request[1])
        except (OSError, ValueError, TypeError, KeyError, AttributeError, TimeoutError):
            return ExecutionResult("I couldn't read the calendar just now.", Outcome.FAILED)
        if text is None:
            return ExecutionResult("There's no calendar set up. Pick one in Settings, Household, Briefing.",
                                   Outcome.NOT_CONFIGURED)
        return ExecutionResult(text, Outcome.CHAT_ANSWER)
    text = compose(connection, guest=guest)
    if not text:
        return ExecutionResult("I've got nothing for you. Switch on the briefing's weather, calendar, car or bins in "
                               "Settings, Household, Briefing.", Outcome.NOT_CONFIGURED)
    return ExecutionResult(text, Outcome.CHAT_ANSWER)


def for_good_morning(connection, *, guest):
    """The briefing to add after Good Morning, or "" (switched off, or nothing to say)."""
    try:
        if not house_info.get("briefing_in_good_morning"):
            return ""
    except (OSError, ValueError, KeyError):
        return ""
    try:
        return compose(connection, guest=guest, timeout=3)
    except (OSError, ValueError, TypeError):
        return ""
