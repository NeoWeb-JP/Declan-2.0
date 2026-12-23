"""Morning greeting by face (FUT-80, #834).

After 07:00, the first time a Kiosk Satellite recognises someone's face,
Declan greets them on that satellite, says what's on the calendar today and
the weather, and asks whether to put some music on everywhere. "Yes" (or
"yes, play Afrikaans") plays the morning music on every speaker; "no" is fine.

- Faces come from Kiosk Satellite's Vision Match (its ESPHome **Face** and
  **People in view** sensors, switched on with Ground Control -> Vision Match
  -> Enable face recognition). Only a recognised face counts, so a guest or
  the dog walking past doesn't start it. Recognising a face is never
  authorisation: the greeting only reads and offers music.
- Once a day per person, between 07:00 (or the end of quiet hours, if that's
  later) and 12:00 (FUT-07). Jaco seen in the
  kitchen at 07:10 gets his good morning; Edd seen in the lounge at 08:30 gets
  his own. Everyone in view together shares one greeting. A missed morning
  isn't made up later.
- Guest mode: still a greeting, the weather and the music offer, but not the
  calendar (it stays private, as in the briefing).
- Satellites that can listen for a reply (START_CONVERSATION) ask and listen
  straight away. Others announce it, and the answer works for 3 minutes after
  "Howzit Declan".
- The music is Settings -> Household -> Morning briefing -> Morning music
  (default "something good"), played with "play <music> everywhere".
- Switch it off in Settings -> Household -> Morning briefing.

No double good morning (FUT-82): the Good Morning routine, a sunrise wake-up
and this greeting note that they've said good morning today. If the routine
or sunrise has already given the briefing, the greeting leaves it out (someone
greeted earlier by face doesn't count: the next person wasn't there to hear
it); if music is already playing anywhere, the music offer is left out; and if
the routine said good morning and that leaves nothing but a name, nothing is
said at all.
"""
import json
import secrets
import re
import sqlite3
from contextlib import closing
from datetime import datetime, time as day_time
from pathlib import Path

from declan.ha import briefing, house_info, satellites

PATH = Path(__file__).resolve().parents[2] / ".data" / "morning-greeting.sqlite3"
END = day_time(12)
OFFER_SECONDS = 3 * 60
_OFFLINE = frozenset({"unavailable", "unknown", "none", ""})
_TEMPLATE = (
    "{% set ns = namespace(rows=[]) %}"
    "{% for face in integration_entities('esphome') | select('match', '^sensor[.].+_face$') | list %}"
    "{% set device = device_id(face) %}"
    "{% set own = device_entities(device) if device else [] %}"
    "{% set satellite = own | select('match', '^assist_satellite[.]') | list %}"
    "{% set view = own | select('match', '^sensor[.].+_people_in_view$') | list %}"
    "{% if satellite %}{% set ns.rows = ns.rows + [[face, states(face), "
    "(states(view[0]) if view else ''), satellite[0], device]] %}{% endif %}"
    "{% endfor %}{{ {'faces': ns.rows, 'guest': states(GUEST), "
    "'music': states.media_player | selectattr('state', 'eq', 'playing') | list | count} | to_json }}"
)
_FACE = re.compile(r"sensor\.[a-z0-9_]{1,100}")
_SATELLITE = re.compile(r"assist_satellite\.[a-z0-9_]{1,80}")
_NAME = re.compile(r"[^\W\d_][\w' .\-]{0,39}")

LINES = {
    "hello": ("Look who's up.", "Rise and shine. Mostly rise.", "Ah, signs of life.",
              "You look like you need coffee. Just saying."),
    "offer": ("Shall I put some music on everywhere?", "Want some music on everywhere?",
              "Music everywhere, or are we suffering in silence?"),
    "no": ("Fine. Silence it is.", "Suit yourself. Peace and quiet.", "No music. Very monk of you."),
}
TOPICS = {
    "hello": "a cheeky one-line good morning to someone Declan has just seen first thing (their name is said before it)",
    "offer": "asking, as a yes-or-no question, whether to put some music on in every room this morning",
    "no": "accepting that someone doesn't want music on this morning",
}
_POLITE = r"(?:,? (?:please|thanks|thank you|declan|boet|bru|my bru|mate))*"
_YES_WORDS = (r"(?:yes|yeah|yea|yep|yup|ja|jaa|ja nee|sure|ok|okay|please|go on|go for it|do it|why not|"
              r"lekker|of course|definitely|absolutely|sounds good|go ahead|let's go|put it on|"
              r"(?:put |play )?(?:some )?music(?: on)?(?: everywhere)?)")
_YES = re.compile(rf"{_YES_WORDS}(?:,? {_YES_WORDS})*" + _POLITE)
_PLAY = re.compile(r"(?:(?:yes|yeah|yep|ja|sure|ok|okay),? )?(?:please )?(?:put on|play) (?P<music>.+?)"
                   r"(?: (?:everywhere|in every room|all over|in all the rooms))?" + _POLITE)
_NO_WORDS = (r"(?:no|nah|nope|nee|not now|not today|no thanks|no thank you|maybe later|later|leave it|"
             r"don't|do not|not yet|no music|silence|quiet|i'm good|we're good|all good)")
_NO = re.compile(rf"{_NO_WORDS}(?:,? {_NO_WORDS})*" + _POLITE)


def _connect(path=None):
    path = Path(PATH if path is None else path)
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=5)
    db.row_factory = sqlite3.Row
    db.execute("CREATE TABLE IF NOT EXISTS greeted (day TEXT PRIMARY KEY, at REAL NOT NULL, names TEXT NOT NULL, "
               "satellite TEXT NOT NULL, device TEXT NOT NULL, offer_until REAL NOT NULL, answered INTEGER NOT NULL "
               "DEFAULT 0)")
    db.execute("CREATE TABLE IF NOT EXISTS said (day TEXT NOT NULL, source TEXT NOT NULL, briefed INTEGER NOT NULL, "
               "at REAL NOT NULL)")
    # FUT-07: one greeting per person per day. ``greeted`` keeps one row per day for the
    # music offer (the latest greeting's); ``people`` records who has been greeted.
    db.execute("CREATE TABLE IF NOT EXISTS people (day TEXT NOT NULL, person TEXT NOT NULL, "
               "PRIMARY KEY (day, person))")
    return db


def _today(now=None):
    moment = datetime.fromtimestamp(now).astimezone() if isinstance(now, (int, float)) else (
        now or datetime.now().astimezone())
    return moment.date().isoformat(), moment.timestamp()


def note(source, *, briefed, now=None, path=None):
    """FUT-82: record that a good morning was said today (routine, sunrise or face) and whether it briefed."""
    day, stamp = _today(now)
    try:
        with closing(_connect(path)) as db, db:
            db.execute("DELETE FROM said WHERE day != ?", (day,))
            db.execute("INSERT INTO said VALUES (?, ?, ?, ?)", (day, source, int(bool(briefed)), stamp))
    except (OSError, sqlite3.Error):
        pass  # a missed note only risks a repeat


def said_today(*, now=None, path=None, household_only=False):
    """(any good morning today, briefing already given today).

    ``household_only`` counts only the routine and sunrise, which the whole
    house hears, not a face greeting given to someone else.
    """
    if not Path(PATH if path is None else path).exists():
        return False, False
    day, _ = _today(now)
    try:
        with closing(_connect(path)) as db:
            rows = db.execute("SELECT briefed FROM said WHERE day = ? AND (? = 0 OR source != 'face')",
                              (day, int(household_only))).fetchall()
    except (OSError, sqlite3.Error):
        return False, False
    return bool(rows), any(row[0] for row in rows)


def enabled():
    try:
        return house_info.get("morning_greeting") is True
    except (OSError, ValueError, KeyError):
        return False


def morning_music():
    try:
        value = house_info.get("morning_music")
    except (OSError, ValueError, KeyError):
        value = ""
    return value if isinstance(value, str) and value.strip() else "something good"


def _names(face, in_view):
    """Recognised names, the person at the kiosk first: People in view, else Face."""
    raw = in_view if isinstance(in_view, str) and in_view.strip().casefold() not in _OFFLINE else face
    if not isinstance(raw, str) or raw.strip().casefold() in _OFFLINE:
        return []
    names = [" ".join(part.split()) for part in raw.split(",")]
    return list(dict.fromkeys(name for name in names if _NAME.fullmatch(name)))[:4]


def seen(rows, greeted=()):
    """(names, satellite, device) for the first kiosk that recognises someone not yet greeted, or None."""
    done = {name.casefold() for name in greeted}
    for row in rows if isinstance(rows, list) else ():
        if not (isinstance(row, list) and len(row) == 5 and all(isinstance(value, str) for value in row)
                and _FACE.fullmatch(row[0]) and _SATELLITE.fullmatch(row[3])):
            continue
        names = [name for name in _names(row[1], row[2]) if name.casefold() not in done]
        if names:
            return names, row[3], row[4]
    return None


def _join(items):
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def _pick(kind, choose):
    if choose is not None:
        return choose(LINES[kind])
    try:
        from declan.turn import line_freshness
        return line_freshness.pick(f"morning:{kind}", LINES[kind], topic=TOPICS[kind])
    except Exception:  # noqa: BLE001 - a line store problem must never stop the greeting
        return secrets.choice(LINES[kind])


def compose(connection, names, *, guest, now=None, choose=None, brief=True, offer=True):
    """Greeting, today's calendar (household only), today's weather, then the music offer.

    ``brief`` False leaves out the calendar and weather; ``offer`` False the music question.
    """
    parts = [f"Morning, {_join(names)}.", _pick("hello", choose)]
    readers = [] if guest or not brief else [lambda: briefing.calendar(connection, now=now, timeout=5)]
    if brief:
        readers.append(lambda: briefing.weather(connection, timeout=5))
    for read in readers:
        try:
            part = read()
        except (OSError, ValueError, TypeError, KeyError, AttributeError, TimeoutError):
            part = None  # a missing source is skipped silently, as in the briefing
        if part:
            parts.append(part)
    if offer:
        question = _pick("offer", choose)
        parts.append(question if question.rstrip().endswith("?") else LINES["offer"][0])
    from declan.ha import household_language
    return household_language.render(" ".join(parts))


def _speak(connection, satellite, text):
    """Ask and listen where the satellite can; otherwise announce it. Kiosk Satellite ducks the music itself."""
    return _say(connection, satellite, text)


def _say(connection, satellite, text):
    try:
        listens = satellites.can(satellites.from_connection(connection), satellite, "reply")
    except (OSError, ValueError, TypeError, TimeoutError):
        listens = None
    if listens is not False:
        try:
            briefing.ha_reads.call(connection, "/api/services/assist_satellite/start_conversation",
                                   {"entity_id": satellite, "start_message": text, "preannounce": False}, timeout=60)
            return "asked"
        except (OSError, ValueError, TimeoutError):
            pass  # an older satellite without START_CONVERSATION: announce instead
    briefing.ha_reads.call(connection, "/api/services/assist_satellite/announce",
                           {"entity_id": satellite, "message": text, "preannounce": False}, timeout=60)
    return "announced"


def due(connection, *, now=None, choose=None, path=None):
    """Greet each recognised face once a morning. Called every few seconds; returns the text said (or "")."""
    if connection is None or not enabled():
        return ""
    clock = None if now is None else now.timestamp()  # tests pass a fixed clock
    now = now or datetime.now().astimezone()
    from declan.turn import quiet_time
    starts = quiet_time.morning(now)
    if starts is None or not starts <= now or now.time() >= END or quiet_time.is_quiet(now):
        return ""
    day = now.date().isoformat()
    with closing(_connect(path)) as db:
        greeted = [row[0] for row in db.execute("SELECT person FROM people WHERE day = ?", (day,))]
    from declan.ha import household_entities
    try:
        guest_entity = household_entities.guest_mode()
    except ValueError:
        guest_entity = "input_boolean.guest_mode"
    try:
        house = briefing.ha_reads.template(connection, _TEMPLATE.replace("GUEST", json.dumps(guest_entity)), timeout=4)
    except (OSError, ValueError, TypeError, TimeoutError):
        return ""
    found = seen(house.get("faces"), greeted) if isinstance(house, dict) else None
    if found is None:
        return ""
    names, satellite, device = found
    with closing(_connect(path)) as db, db:
        # Used up before speaking, so a slow satellite can't get a second greeting.
        inserted = sum(db.execute("INSERT OR IGNORE INTO people VALUES (?, ?)", (day, name.casefold())).rowcount
                       for name in names)
        if inserted:
            db.execute("INSERT INTO greeted (day, at, names, satellite, device, offer_until) VALUES (?, ?, ?, ?, ?, ?) "
                       "ON CONFLICT(day) DO UPDATE SET at = excluded.at, names = excluded.names, "
                       "satellite = excluded.satellite, device = excluded.device, offer_until = excluded.offer_until, "
                       "answered = 0",
                       (day, now.timestamp(), ", ".join(names), satellite, device, now.timestamp() + OFFER_SECONDS))
    if not inserted:
        return ""
    guest = house.get("guest") != "off"  # unknown Guest mode keeps the calendar private
    already, briefed = said_today(now=now, path=path, household_only=True)
    offer = house.get("music") == 0  # music already on somewhere: don't offer more
    if already and briefed and not offer:
        return ""  # the routine or sunrise said it all; a bare "morning" isn't worth interrupting for
    text = compose(connection, names, guest=guest, now=now, choose=choose, brief=not briefed, offer=offer)
    if not offer:
        with closing(_connect(path)) as db, db:
            db.execute("UPDATE greeted SET answered = 1 WHERE day = ?", (day,))  # nothing was offered
    try:
        _speak(connection, satellite, text)
    except (OSError, ValueError, TimeoutError):
        return ""
    note("face", briefed=not briefed, now=now, path=path)
    with closing(_connect(path)) as db, db:
        # The offer runs from when the question was asked, not from when the face was seen.
        db.execute("UPDATE greeted SET offer_until = ? WHERE day = ?",
                   ((time_now() if clock is None else clock) + OFFER_SECONDS, day))
    return text


def _clean(phrase):
    text = " ".join(phrase.casefold().replace("’", "'").split()).strip(" ?.!,")
    text = re.sub(r"^(?:howzit declan|hey declan|declan),? ", "", text)
    return re.sub(r",? declan$", "", text)


def answer(phrase, origin=None, *, now=None, path=None):
    """("yes", music) or ("no",) when this answers the morning music offer, else None.

    Only within OFFER_SECONDS of the question, only once, and only from the
    satellite that asked (when the request says where it came from).
    """
    if not isinstance(phrase, str) or not Path(PATH if path is None else path).exists():
        return None
    text = _clean(phrase)
    played = _PLAY.fullmatch(text)
    kind = "yes" if _YES.fullmatch(text) else "play" if played else "no" if _NO.fullmatch(text) else None
    if kind is None:
        return None
    now = time_now() if now is None else now
    with closing(_connect(path)) as db, db:
        row = db.execute("SELECT * FROM greeted WHERE answered = 0 AND offer_until >= ? ORDER BY at DESC LIMIT 1",
                         (now,)).fetchone()
        if row is None:
            return None
        if isinstance(origin, str) and origin and origin not in {row["satellite"], row["device"]}:
            return None
        db.execute("UPDATE greeted SET answered = 1 WHERE day = ?", (row["day"],))
    if kind == "no":
        return ("no",)
    music = played["music"].strip() if played else ""
    if not music or music in {"music", "some music", "it", "something", "some", "it on"}:
        music = morning_music()
    return ("yes", music)


def time_now():
    from time import time
    return time()


def no_thanks(choose=None):
    return _pick("no", choose)
