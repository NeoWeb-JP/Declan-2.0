"""Mute calendar announcements for a few days (holidays, guests, a busy week).

- "Mute announcements for 3 days", "mute the calendar for a week",
  "silence announcements for two weeks", "mute announcements until tomorrow", "mute announcements tonight" (until
  the morning starts).
- "Unmute announcements", "turn announcements back on".
- "Are announcements muted?", "when are announcements back?"

Muted means the calendar reminders (timed events, all-day events, time to go,
traffic) and bin night are not said. What falls due while muted is dropped,
not said later, the same as Guest mode. Timers, alarms, the intercom and
welcomes are never muted. The mute ends by itself; "x days" counts from now.
"""
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

PATH = Path(__file__).resolve().parents[2] / ".data" / "announcement-mute.sqlite3"
MAX_DAYS = 60
_NUMBERS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
            "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "fourteen": 14, "a couple of": 2,
            "a few": 3}
_LEAD = r"(?:(?:hey |ok |okay )?declan,? )?(?:(?:can|could|would|will) you |please )?"
_TAIL = r"(?:,? please|,? thanks|,? thank you)?[.!?]*"
_WHAT = r"(?:the |all |all the )?(?:calendar |event |diary )?(?:announcements?|reminders?|calendar|diary)"
_AMOUNT = r"(\d{1,3}|a couple of|a few|an?|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|fourteen)"
_MUTE = re.compile(rf"{_LEAD}(?:mute|silence|pause|hold|stop|turn off|switch off) {_WHAT}"
                   rf"(?: (?:for (?:the next )?{_AMOUNT} (days?|weeks?|nights?)|(until|till) tomorrow|(?:for )?(tonight|this evening)))?{_TAIL}")
_UNMUTE = re.compile(rf"{_LEAD}(?:unmute {_WHAT}|(?:turn|switch|put) {_WHAT} (?:back )?on"
                     rf"|(?:resume|restart|bring back) {_WHAT}|{_WHAT} back on){_TAIL}")
_STATUS = re.compile(rf"{_LEAD}(?:are {_WHAT} (?:muted|off|on)|(?:when|what time) (?:are|do|will) {_WHAT}"
                     rf" (?:back|come back|start again|be back)|is the calendar muted){_TAIL}")


def match(phrase):
    """("mute", days, "tonight" or None) / ("unmute",) / ("status",), or None."""
    text = " ".join(str(phrase or "").casefold().replace("’", "'").split())
    if found := _MUTE.fullmatch(text):
        amount, unit, until, tonight = found.groups()
        if tonight:
            return ("mute", "tonight")
        if until:
            return ("mute", 1)
        if amount is None:
            return ("mute", None)
        days = int(amount) if amount.isdigit() else _NUMBERS[amount]
        return ("mute", days * 7 if unit.startswith("week") else days)
    if _UNMUTE.fullmatch(text):
        return ("unmute",)
    if _STATUS.fullmatch(text):
        return ("status",)
    return None


def _connect(path=None):
    path = Path(PATH if path is None else path)
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=5)
    db.execute("CREATE TABLE IF NOT EXISTS mute (id INTEGER PRIMARY KEY CHECK (id = 1), until REAL NOT NULL)")
    return db


def muted_until(now=None, *, path=None):
    """The aware datetime the mute ends, or None when announcements are on."""
    now = now or datetime.now().astimezone()
    try:
        with closing(_connect(path)) as db:
            row = db.execute("SELECT until FROM mute WHERE id = 1").fetchone()
    except (OSError, sqlite3.Error):
        return None  # a broken store must never silence the house
    if row is None or row[0] <= now.timestamp():
        return None
    return datetime.fromtimestamp(row[0], tz=now.tzinfo)


def muted(now=None, *, path=None):
    return muted_until(now, path=path) is not None


def mute(days, now=None, *, path=None):
    now = now or datetime.now().astimezone()
    days = max(1, min(MAX_DAYS, int(days)))
    until = now + timedelta(days=days)
    _store(until, path)
    return until


def mute_tonight(now=None, *, path=None):
    """Until the next morning starts: 07:00, or when quiet hours end if that's later."""
    from declan.turn import quiet_time
    now = now or datetime.now().astimezone()
    until = quiet_time.morning(now)
    if until is None or until <= now:
        tomorrow = now.replace(hour=12) + timedelta(days=1)
        until = quiet_time.morning(tomorrow) or tomorrow
    _store(until, path)
    return until


def _store(until, path):
    with closing(_connect(path)) as db, db:
        db.execute("INSERT INTO mute (id, until) VALUES (1, ?) ON CONFLICT(id) DO UPDATE SET until = excluded.until",
                   (until.timestamp(),))


def unmute(*, path=None):
    with closing(_connect(path)) as db, db:
        changed = db.execute("DELETE FROM mute").rowcount
    return bool(changed)


def _when(until, now):
    if until.date() == now.date():
        return f"{until:%H:%M}"
    day = ("tomorrow" if until.date() == (now + timedelta(days=1)).date()
           else f"{until:%A}" if until - now < timedelta(days=7) else f"{until:%A} {until.day} {until:%B}")
    return f"{day} at {until:%H:%M}"


def answer(request, now=None, *, path=None):
    """What Declan says. Changes the mute for "mute" and "unmute"."""
    now = now or datetime.now().astimezone()
    kind = request[0]
    if kind == "mute":
        days = request[1]
        if days is None:
            return "For how long? Say something like \"mute announcements for 3 days\"."
        if days == "tonight":
            until = mute_tonight(now, path=path)
            return f"Calendar announcements muted until {_when(until, now)}. Timers and alarms still ring."
        if days > MAX_DAYS:
            return f"I'll mute them for {MAX_DAYS} days at most. Say \"mute announcements for {MAX_DAYS} days\"."
        until = mute(days, now, path=path)
        length = "a day" if days == 1 else "a week" if days == 7 else f"{days} days"
        return (f"Calendar announcements muted for {length}. They're back {_when(until, now)}. "
                "Timers and alarms still ring.")
    if kind == "unmute":
        return ("Calendar announcements are back on." if unmute(path=path)
                else "Calendar announcements weren't muted.")
    until = muted_until(now, path=path)
    if until is None:
        return "Calendar announcements are on."
    return f"Calendar announcements are muted until {_when(until, now)}."
