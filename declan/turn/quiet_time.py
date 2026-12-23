"""When it's quiet: the hours in Settings, the weekend's own hours, and "quiet time now" by voice.

- Every night has quiet hours (Settings -> Household -> Quiet hours and volume).
  Friday and Saturday nights can have their own. A night belongs to the evening
  it starts in, so 01:00 to 09:00 on "Saturday night" is Sunday morning.
- By voice: "quiet time now", "quiet time for 2 hours", "quiet time until 9",
  "end quiet time", "no quiet hours tonight", "quiet hours back to normal" and
  "when are quiet hours?". A change by voice always ends by itself, and the
  hours in Settings carry on after it.
- The morning starts at 07:00, or when that night's quiet hours end if that's
  later. The morning greeting and all-day calendar events use it.

Everything that asks "is it quiet?" comes through is_quiet(), so the voice
change and the weekend hours apply to all of it, in Home Assistant too (the
integration reads state() with its 30-second check).
"""
import json
import os
import re
from datetime import datetime, time, timedelta
from pathlib import Path

from declan.turn import household_settings

PATH = Path(__file__).resolve().parents[2] / ".data" / "quiet-override.json"
MORNING = time(7)
WEEKEND = (4, 5)  # the nights that start on Friday and Saturday
NAP = timedelta(hours=2)  # "quiet time now" during the day
_LEAD = r"(?:(?:hey |ok |okay |howzit )?declan,? )?(?:(?:can|could|would|will) you |please )?"
_TAIL = r"(?:,? please|,? thanks|,? thank you|,? declan)*[.!?]*"
_QUIET = r"(?:the )?quiet (?:time|hours?|mode)"
_NUMBERS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
            "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "a couple of": 2, "a few": 3}
_ON = re.compile(
    rf"{_LEAD}(?:(?:start|begin|turn on|switch on|put on) {_QUIET}(?: on)?(?: now)?|{_QUIET}(?: on| now| on now)?|it's {_QUIET}(?: now)?)"
    r"(?: (?:for (?:the next )?(?P<amount>half an|\d{1,3}|a couple of|a few|an?|one|two|three|four|five|six|seven|eight|nine|ten|"
    r"eleven|twelve) (?P<unit>hours?|minutes?|mins?)"
    r"|(?:until|till|til) (?P<hour>\d{1,2}|noon|midday|midnight)(?:[:.](?P<minute>[0-5]\d))? ?(?P<half>am|pm|a\.m\.|p\.m\.)?(?: o'clock)?))?"
    rf"{_TAIL}")
_OFF = re.compile(rf"{_LEAD}(?:(?:end|stop|cancel|turn off|switch off|skip|finish) {_QUIET}|{_QUIET} (?:off|over|is over)|"
                  rf"no (?:more )?quiet (?:time|hours?|mode))(?P<tonight> (?:for )?tonight)?(?: now)?{_TAIL}")
_NORMAL = re.compile(rf"{_LEAD}(?:(?:put |set |change )?{_QUIET} back to normal|reset {_QUIET}|"
                     rf"(?:go )?back to (?:the )?(?:normal|usual) quiet (?:time|hours?))(?: tonight)?{_TAIL}")
_STATUS = re.compile(rf"{_LEAD}(?:when (?:are|is) {_QUIET}(?: tonight)?|what (?:time )?(?:are|is) {_QUIET}(?: tonight)?|"
                     rf"(?:when|what time) (?:do|does|will) {_QUIET} (?:start|end|finish|begin)(?: tonight)?|"
                     rf"(?:is it|are we in) {_QUIET}(?: now| yet)?){_TAIL}")


def match(phrase):
    """("on", length or None, clock or None) / ("off", tonight) / ("normal",) / ("status",), or None."""
    text = " ".join(str(phrase or "").casefold().replace("’", "'").split())
    if _STATUS.fullmatch(text):
        return ("status",)
    if _NORMAL.fullmatch(text):
        return ("normal",)
    if found := _OFF.fullmatch(text):
        return ("off", bool(found["tonight"]) or bool(re.search(r"\bno (?:more )?quiet|\bskip ", text)))
    if not (found := _ON.fullmatch(text)):
        return None
    if amount := found["amount"]:
        count = 0.5 if amount == "half an" else int(amount) if amount.isdigit() else _NUMBERS[amount]
        length = timedelta(hours=count) if found["unit"].startswith("hour") else timedelta(minutes=count)
        return ("on", length, None) if timedelta(0) < length <= timedelta(days=1) else None
    if hour := found["hour"]:
        named = {"noon": 12, "midday": 12, "midnight": 0}
        number, minute, half = named.get(hour, None), int(found["minute"] or 0), (found["half"] or "")[:1]
        if number is not None:
            return ("on", None, (number, minute, "exact"))
        number = int(hour)
        if number > 23 or (half and not 1 <= number <= 12):
            return None
        if half:
            return ("on", None, (number % 12 + (12 if half == "p" else 0), minute, "exact"))
        return ("on", None, (number, minute, "exact" if number > 12 or number == 0 else "either"))
    return ("on", None, None)


# ---------- The schedule ----------

def _hours():
    settings = household_settings.listing(server=False)["settings"]
    every = settings["quiet_start"], settings["quiet_end"]
    weekend = ((settings["quiet_weekend_start"], settings["quiet_weekend_end"]) if settings["quiet_weekend"] else every)
    return tuple((time.fromisoformat(start), time.fromisoformat(end)) for start, end in (every, weekend))


def _night(day, hours):
    """(start, end) of the quiet hours of the night that begins on ``day``, or None."""
    start, end = hours[1 if day.weekday() in WEEKEND else 0]
    if start == end:
        return None
    opens = datetime.combine(day if start >= time(12) else day + timedelta(days=1), start)
    closes = datetime.combine(opens.date(), end)
    return opens, closes if closes > opens else closes + timedelta(days=1)


def _nights(now, hours, ahead=8):
    found = (_night(now.date() + timedelta(days=offset), hours) for offset in range(-2, ahead))
    return [night for night in found if night]


def _override(path=None):
    try:
        data = json.loads(Path(PATH if path is None else path).read_text(encoding="utf-8"))
        mode, since, until = data["mode"], float(data["since"]), float(data["until"])
    except (OSError, ValueError, KeyError, TypeError):
        return None  # a broken file must never change the house's quiet hours
    return (mode, since, until) if mode in {"on", "off"} and since < until else None


def _save_override(mode, since, until, path=None):
    path = Path(PATH if path is None else path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps({"mode": mode, "since": since.timestamp(), "until": until.timestamp()}) + "\n",
                         encoding="utf-8")
    os.replace(temporary, path)


def _clear_override(path=None):
    Path(PATH if path is None else path).unlink(missing_ok=True)


def _wall(moment):
    return moment.replace(tzinfo=None)


def _scheduled(now, hours):
    """The quiet hours ``now`` is in, or None."""
    return next((night for night in _nights(now, hours, 1) if night[0] <= _wall(now) < night[1]), None)


def _quiet(now, hours, override):
    if override and override[1] <= now.timestamp() < override[2]:
        return override[0] == "on"
    return _scheduled(now, hours) is not None


def _next_change(now, hours, override):
    moments = [moment.replace(tzinfo=now.tzinfo) for night in _nights(now, hours) for moment in night]
    if override:
        moments += [datetime.fromtimestamp(stamp, tz=now.tzinfo) for stamp in override[1:]]
    current = _quiet(now, hours, override)
    return next((moment for moment in sorted(moments) if moment > now
                 and _quiet(moment, hours, override) != current), None)


def is_quiet(now=None, *, path=None):
    now = now or datetime.now().astimezone()
    return _quiet(now, _hours(), _override(path))


def next_change(now=None, *, path=None):
    """When quiet next starts or ends, or None when nothing is coming up."""
    now = now or datetime.now().astimezone()
    return _next_change(now, _hours(), _override(path))


def state(now=None, *, path=None):
    """For Home Assistant: is it quiet, and until when (epoch seconds) that holds."""
    now = now or datetime.now().astimezone()
    change = next_change(now, path=path)
    return {"on": is_quiet(now, path=path), "changes_at": change.timestamp() if change else None}


def overridden(now=None, *, path=None):
    """True while a change by voice (or the button in Settings) is in force."""
    override = _override(path)
    return override is not None and override[1] <= (now or datetime.now().astimezone()).timestamp() < override[2]


def morning(now=None, *, path=None):
    """When today's morning starts: 07:00, or later if it's still quiet then. None if it's quiet all day."""
    now = now or datetime.now().astimezone()
    hours, override = _hours(), _override(path)
    moment = now.replace(hour=MORNING.hour, minute=MORNING.minute, second=0, microsecond=0)
    while _quiet(moment, hours, override):
        change = _next_change(moment, hours, override)
        if change is None or change.date() != now.date():
            return None
        moment = change
    return moment


def tonight(now=None):
    """(start, end) of the quiet hours it's in or that come next within a day, as set in Settings, or None."""
    now = now or datetime.now().astimezone()
    return next(((start, end) for start, end in _nights(now, _hours(), 2)
                 if end > _wall(now) and start - _wall(now) <= timedelta(days=1)), None)


# ---------- By voice ----------

def _clock(clock, now):
    hour, minute, how = clock
    base = now.replace(minute=minute, second=0, microsecond=0)
    options = [base.replace(hour=hour)] + ([base.replace(hour=(hour + 12) % 24)] if how == "either" else [])
    return min(option if option > now else option + timedelta(days=1) for option in options)


def _when(moment, now):
    if moment.date() == now.date():
        return f"{moment:%H:%M}"
    day = "tomorrow" if moment.date() == now.date() + timedelta(days=1) else f"{moment:%A}"
    return f"{moment:%H:%M} {day}"


def _turn_on(request, now, path):
    _, length, clock = request
    if length is not None:
        until = now + length
    elif clock is not None:
        until = _clock(clock, now)
    elif is_quiet(now, path=path):
        until = None  # already quiet: just say until when
    elif 5 <= now.hour < 17:
        until = now + NAP
    else:
        night = tonight(now)
        until = (night[1].replace(tzinfo=now.tzinfo) if night and night[0] - _wall(now) < timedelta(hours=12)
                 else _clock((MORNING.hour, 0, "exact"), now))
    if until is not None:
        _save_override("on", now, until, path)
    ends = next_change(now, path=path)
    already = "It's already quiet time" if until is None else "Quiet time it is"
    return f"{already}, until {_when(ends, now)}." if ends else f"{already}."


def _turn_off(tonight_too, now, path):
    override = _override(path)
    running = override is not None and override[0] == "on" and override[1] <= now.timestamp() < override[2]
    scheduled, coming = _scheduled(now, _hours()), tonight(now)
    if running and scheduled is None and not tonight_too:
        _clear_override(path)  # "quiet time now" is over; tonight's own hours still apply
        change = next_change(now, path=path)
        return "Quiet time's over." + (f" Quiet hours start at {_when(change, now)}." if change else "")
    night = scheduled or coming
    if override is not None and override[0] == "off" and override[1] <= now.timestamp() < override[2]:
        return "Quiet hours are already off for tonight."
    if night is None:
        _clear_override(path)
        return "There aren't any quiet hours coming up."
    _save_override("off", now, night[1].replace(tzinfo=now.tzinfo), path)
    return ("Quiet hours are off for the rest of tonight." if scheduled else "No quiet hours tonight.") + " Back to normal after that."


def answer(request, now=None, *, path=None):
    """What Declan says. Changes quiet time for "on", "off" and "normal"."""
    now = now or datetime.now().astimezone()
    if request[0] == "on":
        return _turn_on(request, now, path)
    if request[0] == "off":
        return _turn_off(request[1], now, path)
    if request[0] == "normal":
        _clear_override(path)
    change = next_change(now, path=path)
    if is_quiet(now, path=path):
        text = f"It's quiet time until {_when(change, now)}." if change else "It's quiet time."
    elif change is None:
        text = "There aren't any quiet hours."
    else:
        ends = next_change(change, path=path)
        text = f"Quiet hours start at {_when(change, now)}" + (f" and end at {_when(ends, now)}." if ends else ".")
    return f"Quiet hours are back to normal. {text}" if request[0] == "normal" else text
