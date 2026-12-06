"""Interesting facts, jokes and "on this day" (FUT-73, #834).

- "Tell me an interesting fact", "tell me a fact about sharks", "tell me
  something interesting about the moon".
- "Tell me a joke", "tell me a joke about braais", "make me laugh".
- "What happened on this day?", "what happened today in history?", "on this
  day in history".
- "Another one" / "one more" (within 10 minutes) gives the next of the same.

Facts and jokes come from the AI, in Declan's voice, with its own small
monthly slice of the AI budget (DECLAN_TRIVIA_BUDGET_USD, default $0.50,
inside the overall $20). They work with Conversation (general chat) off.
A fact is a line of sass first, then the fact straight, never instead of it;
only well-known facts, and "I'm not sure" rather than an invented one. Jokes
follow the personality sliders for whoever is listening (household or
guests): a joke the sliders rule out is cleaned up or replaced. Nothing is
told twice within the "rest days" in Settings -> Household, matched on the
topic too. With no AI (not set up, budget used up, OpenAI down) Declan falls
back to a few built-in ones, then says so.

"On this day" takes events from Wikipedia's free "On this day" feed, never
from the AI's memory: UK first, then South Africa, then anywhere, by the place
names in the event. The event and year are said exactly as the source has
them. The day's events are kept locally, so asking again is free and works
offline; "another one" moves down the same list. If Wikipedia can't be
reached: "My history books are offline, my bru."
"""
import json
import logging
import os
import secrets
from random import SystemRandom
import re
import sqlite3
import threading
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from time import time
from urllib.request import ProxyHandler, Request, build_opener

LOGGER = logging.getLogger(__name__)
PATH = Path(__file__).resolve().parents[2] / ".data" / "trivia.sqlite3"
BUDGET_ENVIRONMENT = "DECLAN_TRIVIA_BUDGET_USD"
DEFAULT_BUDGET_USD = "0.50"
AGAIN_SECONDS = 10 * 60
DAY = 86400
FEED = "https://en.wikipedia.org/api/rest_v1/feed/onthisday/events/{month:02d}/{day:02d}"
USER_AGENT = "Declan/2 (home voice butler; https://github.com/NeoWeb-JP/Declan-2.0)"
_LOCK = threading.Lock()
_RANDOM = SystemRandom()

_LEAD = r"(?:(?:can|could|would|will) you |please |go on,? |ok,? |okay,? )*"
_TAIL = r"(?: please| then| now| for me| declan)*"
_FACT = re.compile(
    rf"{_LEAD}(?:(?:tell|give|share with|say) (?:me|us) |what(?:'s| is) )?(?P<another>an? |another |one more |some |a )?"
    r"(?:interesting |random |fun |cool |good |weird |crazy |amazing )?(?:fact|bit of trivia|piece of trivia|trivia)"
    rf"(?: (?:about|on) (?P<topic>.+?))?{_TAIL}"
    rf"|{_LEAD}(?:tell|give) (?:me|us) something (?:interesting|i don't know|we don't know)(?: about (?P<topic2>.+?))?{_TAIL}"
    r"|did you know(?: anything)?(?: about (?P<topic3>.+?))?")
_JOKE = re.compile(
    rf"{_LEAD}(?:(?:tell|give|say) (?:me|us) |do you know |got |know )?(?P<another>an? |another |one more |any |a )?"
    r"(?:good |funny |bad |dad |random |terrible |cheesy )?jokes?(?: (?:about|on) (?P<topic>.+?))?" + _TAIL
    + rf"|{_LEAD}make (?:me|us) laugh{_TAIL}")
_HISTORY = re.compile(
    rf"{_LEAD}(?:what|anything|something) (?:interesting )?happened (?:on this day|today|on this date|on today's date)"
    r"(?: in history)?(?: in the past)?" + _TAIL
    + rf"|{_LEAD}(?:tell me |give me )?(?:what happened |something from )?(?:on )?(?:this day|today) in history{_TAIL}"
    + rf"|{_LEAD}(?:tell me |give me )?(?:something )?(?:from )?on this day{_TAIL}")
_AGAIN = re.compile(rf"{_LEAD}(?:(?:tell|give) (?:me|us) )?(?:another(?: one)?|one more|again|more|next){_TAIL}")
_NUMBERS = re.compile(r"\b\d")

UK = re.compile(r"\b(?:UK|U\.K\.|United Kingdom|Great Britain|Britain|British|England|English(?! Channel)|Scotland|"
                r"Scottish|Wales|Welsh|Northern Ireland|London|Manchester|Liverpool|Birmingham|Edinburgh|Glasgow|"
                r"Cardiff|Belfast|Leeds|Bristol|Oxford|Cambridge|Westminster|Yorkshire|Kent|Cornwall|Sheffield|"
                r"Newcastle|Nottingham|Royal Navy|Royal Air Force|House of Commons)\b")
SOUTH_AFRICA = re.compile(r"\b(?:South Africa|South African|Johannesburg|Cape Town|Durban|Pretoria|Soweto|Transvaal|"
                          r"Natal|Orange Free State|Boers?|Port Elizabeth|Gqeberha|Bloemfontein|Kimberley|Mandela|"
                          r"apartheid|Robben Island|Springboks?|Cape Colony|Zulu)\b")

LINES = {
    "fact": ("Right, brain food.", "Listen and learn.", "Here's one for the pub quiz.",
             "Prepare to be mildly impressed."),
    "history": ("History lesson.", "Gather round.", "Back in the day."),
}
TOPICS = {
    "fact": "a short cheeky lead-in before Declan tells an interesting fact (the fact is said straight after)",
    "history": "a short cheeky lead-in before Declan says what happened on this day in history (said straight after)",
}
FALLBACK = {
    "fact": ("Octopuses have three hearts and blue blood.",
             "Honey doesn't go off: pots of it found in ancient Egyptian tombs were still edible.",
             "Bananas are berries, but strawberries aren't.",
             "A day on Venus is longer than its year.",
             "Wombats do cube-shaped poo."),
    "joke": ("I told the chickens a joke about the oven. They didn't find it funny.",
             "Why don't skeletons fight each other? They don't have the guts.",
             "I'm reading a book about anti-gravity. It's impossible to put down.",
             "Why did the scarecrow win an award? He was outstanding in his field.",
             "I'd tell you a joke about the Wi-Fi, but you'd have to be closer to the router."),
}
OFFLINE = "My history books are offline, my bru. Try again in a bit."


# --- matching ---------------------------------------------------------------------------------------------------

def _clean(phrase):
    text = " ".join(phrase.casefold().replace("’", "'").split()).strip(" ?.!,")
    text = re.sub(r"^(?:howzit declan|hey declan|declan|ok declan),? ", "", text)
    return re.sub(r",? declan$", "", text)


def _topic(found, *names):
    for name in names:
        value = found.groupdict().get(name)
        if value:
            value = re.sub(r"^(?:the |a |an )", "", value.strip(" ,"))
            return value[:60] if value and value not in {"it", "that", "this", "anything"} else None
    return None


def match(phrase, *, now=None, path=None):
    """("fact", topic) | ("joke", topic) | ("history",) | None. "Another one" repeats the last kind."""
    if not isinstance(phrase, str):
        return None
    text = _clean(phrase)
    if not text or len(text) > 120:
        return None
    if _HISTORY.fullmatch(text):
        return ("history",)
    if found := _JOKE.fullmatch(text):
        return ("joke", _topic(found, "topic"))
    if found := _FACT.fullmatch(text):
        return ("fact", _topic(found, "topic", "topic2", "topic3"))
    if _AGAIN.fullmatch(text):
        last = _last(now=now, path=path)
        if last is not None:
            return (last[0],) if last[0] == "history" else (last[0], last[1] or None)
    return None


# --- storage ----------------------------------------------------------------------------------------------------

def _connect(path=None):
    path = Path(PATH if path is None else path)
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=5)
    db.execute("CREATE TABLE IF NOT EXISTS told (kind TEXT NOT NULL, topic TEXT NOT NULL, text TEXT NOT NULL, "
               "at REAL NOT NULL)")
    db.execute("CREATE TABLE IF NOT EXISTS budget (month TEXT PRIMARY KEY, spent INTEGER NOT NULL)")
    db.execute("CREATE TABLE IF NOT EXISTS days (day TEXT PRIMARY KEY, events TEXT NOT NULL, next INTEGER NOT NULL)")
    db.execute("CREATE TABLE IF NOT EXISTS last (id INTEGER PRIMARY KEY CHECK (id = 1), kind TEXT NOT NULL, "
               "topic TEXT NOT NULL, at REAL NOT NULL)")
    return db


def _remember(kind, topic, *, now, path=None):
    with closing(_connect(path)) as db, db:
        db.execute("INSERT INTO last VALUES (1, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET kind = excluded.kind, "
                   "topic = excluded.topic, at = excluded.at", (kind, topic or "", now))


def _last(*, now=None, path=None):
    if not Path(PATH if path is None else path).exists():
        return None
    now = time() if now is None else now
    with closing(_connect(path)) as db:
        row = db.execute("SELECT kind, topic, at FROM last WHERE id = 1").fetchone()
    return (row[0], row[1]) if row and now - row[2] <= AGAIN_SECONDS else None


def _shelve_days():
    try:
        from declan.turn import line_freshness
        return line_freshness._settings()[0]
    except Exception:  # noqa: BLE001 - fall back to a week
        return 7


def _norm(text):
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", text.casefold()).split())


def _recent(kind, topic, *, now, path=None):
    """What was told for this kind and topic inside the rest period, newest first."""
    since = now - _shelve_days() * DAY
    with closing(_connect(path)) as db:
        return [text for (text,) in db.execute(
            "SELECT text FROM told WHERE kind = ? AND topic = ? AND at >= ? ORDER BY at DESC LIMIT 40",
            (kind, topic, since))]


def _told(kind, topic, text, *, now, path=None):
    with closing(_connect(path)) as db, db:
        db.execute("INSERT INTO told VALUES (?, ?, ?, ?)", (kind, topic, text, now))
        db.execute("DELETE FROM told WHERE at < ?", (now - 60 * DAY,))


# --- budget -----------------------------------------------------------------------------------------------------

def _month(now):
    return datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m")


def budget_micro_usd():
    raw = os.environ.get(BUDGET_ENVIRONMENT, DEFAULT_BUDGET_USD).strip()
    try:
        dollars = float(raw)
    except ValueError:
        dollars = float(DEFAULT_BUDGET_USD)
    return max(0, round(min(dollars, 20.0) * 1_000_000))


def month_spent(*, now=None, path=None):
    if not Path(PATH if path is None else path).exists():
        return 0
    now = time() if now is None else now
    with closing(_connect(path)) as db:
        row = db.execute("SELECT spent FROM budget WHERE month = ?", (_month(now),)).fetchone()
    return row[0] if row else 0


def spend_summary(*, now=None, path=None):
    """For the Understanding card."""
    return {"spent_micro_usd": month_spent(now=now, path=path), "budget_micro_usd": budget_micro_usd()}


# --- facts and jokes --------------------------------------------------------------------------------------------

def _values(guest):
    from declan.turn import personality_dials
    try:
        return personality_dials.dials(personality_dials.current_audience(fallback_guest=guest))
    except Exception:  # noqa: BLE001 - the defaults if the sliders can't be read
        return None


def instructions(kind, topic, avoid, values):
    from declan.turn import personality_dials
    persona = ("Declan is a rude, sassy South African home butler." if values is None
               else "Declan is a home butler. " + personality_dials.describe(values))
    length = "" if values is None else f" Keep it {personality_dials.reply_length(values)}."
    subject = f"about {topic}" if topic else "on any subject (pick something surprising)"
    avoid_text = (" Don't tell any of these again, or the same thing in other words: " + json.dumps(avoid[:15])
                  if avoid else "")
    if kind == "fact":
        return (f"{persona} Write ONE interesting fact {subject}, to be spoken aloud in a home. "
                "Only well-known facts you're confident are true; no made-up numbers, dates or quotes. "
                'Reply with JSON only: {"sass": "<a short in-character lead-in, under 12 words, with no facts in it>", '
                '"fact": "<the fact, plain and accurate, one or two short sentences>"}. '
                'If you are not confident of a true fact on this subject, reply {"unsure": true}.' + avoid_text)
    return (f"{persona} Tell ONE joke {subject}, in Declan's voice, to be spoken aloud in a home.{length} "
            "Follow the personality rules above exactly, including swearing and insults. "
            'Reply with JSON only: {"joke": "<the joke>"}.' + avoid_text)


def _parse(text):
    found = re.search(r"\{.*\}", text or "", re.DOTALL)
    try:
        data = json.loads(found.group(0)) if found else None
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def ask_ai(kind, topic, avoid, *, values, now, path=None, config=None, send=None):
    """The model's dict, None when it couldn't be asked (no AI, budget), or {} when it failed."""
    from declan.ai import ai_budget, ai_pricing, general_chat
    from declan.ai.model_response_results import ModelResponseResult, ModelResponseStatus
    from declan.core import history
    try:
        config = config or general_chat.model_config()
    except general_chat.ModelUnavailable:
        return None
    body = {"model": config["model"], "store": False, "max_output_tokens": 300,
            "instructions": instructions(kind, topic, avoid, values), "input": f"{kind}: {topic or 'anything'}"}
    if config["profile"].get("reasoning_effort"):
        body["reasoning"] = {"effort": "low"}
    input_rate, output_rate = ai_pricing.rate_pair(config["model"], config["profile"])
    worst = (len(json.dumps(body).encode("utf-8")) * input_rate
             + body["max_output_tokens"] * output_rate + 999999) // 1000000
    ceiling = min(config["ceiling"], max(worst, 1))
    with _LOCK:
        if month_spent(now=now, path=path) + ceiling > budget_micro_usd():
            LOGGER.info("Facts and jokes budget reached for this month")
            return None
        with history.database() as ledger:
            try:
                reservation = ai_budget.reserve(ledger, limit_micro_usd=config["monthly"],
                                                max_request_micro_usd=ceiling,
                                                now=datetime.fromtimestamp(now, timezone.utc))
            except ai_budget.BudgetExhausted:
                return None
            charged, text = ceiling, None
            try:
                result = (send or general_chat._send)(body, key=config["key"], opener=None)
                try:
                    charged = min(ceiling, ai_pricing.charge(config["model"], result.get("usage"),
                                                             profile=config["profile"]))
                except (ValueError, TypeError, AttributeError):
                    charged = ceiling
                parsed = ModelResponseResult.parse(result)
                if parsed.status is ModelResponseStatus.COMPLETED and parsed.text:
                    text = parsed.text
            except (OSError, ValueError, TypeError, KeyError, AttributeError) as error:
                LOGGER.warning("Fact or joke request failed (%s)", type(error).__name__)
            try:
                ai_budget.settle(ledger, reservation, charged)
            except (ValueError, sqlite3.Error):
                LOGGER.warning("Fact or joke spend could not be settled; reservation retained")
        with closing(_connect(path)) as db, db:
            db.execute("INSERT INTO budget VALUES (?, ?) ON CONFLICT(month) DO UPDATE SET spent = spent + ?",
                       (_month(now), charged, charged))
    return _parse(text) or {}


def _fits(line, values):
    from declan.turn import personality_dials
    if values is None:
        return line
    return personality_dials.shape(line, {**values, "chattiness": max(values["chattiness"], 8)})


def _sentence(text):
    text = " ".join(str(text).split()).strip()
    return text if not text or text[-1] in ".!?…" else text + "."


def _pick(kind, choose=None):
    if choose is not None:
        return choose(LINES[kind])
    try:
        from declan.turn import line_freshness
        return line_freshness.pick(f"trivia:{kind}", LINES[kind], topic=TOPICS[kind])
    except Exception:  # noqa: BLE001
        return secrets.choice(LINES[kind])


def _fallback(kind, topic, avoid, values):
    """A built-in one when the AI can't be asked. Only for random requests: a topic needs the AI."""
    if topic:
        return None
    seen = {_norm(text) for text in avoid}
    for line in _RANDOM.sample(FALLBACK[kind], len(FALLBACK[kind])):
        if _norm(line) not in seen and (kind == "fact" or _fits(line, values)):
            return line
    return None


def fact_or_joke(kind, topic, *, guest=False, now=None, path=None, config=None, send=None, choose=None):
    now = time() if now is None else now
    stored_topic = _norm(topic or "")
    values = _values(guest)
    avoid = _recent(kind, stored_topic, now=now, path=path)
    for _ in range(2):  # one more try if the model repeats itself
        data = ask_ai(kind, topic, avoid, values=values, now=now, path=path, config=config, send=send)
        if data is None:
            break  # no AI: built-in ones below
        if kind == "fact" and data.get("unsure") is True:
            return f"Honestly? I don't know anything good about {topic}, and I'm not making it up." if topic else \
                "My mind's gone blank. Ask me again in a minute."
        said = data.get("fact" if kind == "fact" else "joke")
        if not isinstance(said, str) or not said.strip() or len(said) > 400:
            continue
        said = _sentence(said)
        if kind == "joke":
            shaped = _fits(said, values)
            if shaped is None:
                avoid = [said, *avoid]
                continue  # the sliders rule it out: ask for another
            said = shaped
        if _norm(said) in {_norm(text) for text in avoid}:
            avoid = [said, *avoid]
            continue
        _told(kind, stored_topic, said, now=now, path=path)
        _remember(kind, topic, now=now, path=path)
        if kind == "joke":
            return said
        sass = data.get("sass") if isinstance(data.get("sass"), str) else ""
        sass = _fits(_sentence(sass), values) if sass.strip() and not _NUMBERS.search(sass) else None
        return f"{sass or _pick('fact', choose)} {said}"
    built_in = _fallback(kind, topic, avoid, values)
    if built_in is not None:
        _told(kind, stored_topic, built_in, now=now, path=path)
        _remember(kind, topic, now=now, path=path)
        return built_in if kind == "joke" else f"{_pick('fact', choose)} {built_in}"
    if topic:
        return (f"I can't look up a {kind} about {topic} right now. My AI's switched off or out of pocket money "
                "this month.")
    return f"I've run out of {kind}s for now. Ask me again another day."


# --- on this day ------------------------------------------------------------------------------------------------

def fetch_events(day, *, opener=None, timeout=6):
    """[(year, text, context)] for this month and day, from Wikipedia's feed."""
    url = FEED.format(month=day.month, day=day.day)
    request = Request(url, headers={"User-Agent": USER_AGENT, "Api-User-Agent": USER_AGENT,
                                    "Accept": "application/json"})
    opener = opener or build_opener(ProxyHandler())
    with opener.open(request, timeout=timeout) as response:
        raw = response.read(2_000_001)
    if len(raw) > 2_000_000:
        raise ValueError("Oversized on-this-day feed")
    data = json.loads(raw)
    rows = data.get("events") if isinstance(data, dict) else None
    events = []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict) or type(row.get("year")) is not int or not isinstance(row.get("text"), str):
            continue
        text = " ".join(row["text"].split())
        if not text or len(text) > 400:
            continue
        raw_pages = row.get("pages")
        parts: list[str] = []
        for page in raw_pages if isinstance(raw_pages, list) else []:
            if not isinstance(page, dict):
                continue
            titles = page.get("titles")
            title = titles.get("normalized") if isinstance(titles, dict) else page.get("title")
            parts.extend(part for part in (title, page.get("description")) if isinstance(part, str))
        events.append((row["year"], text, " ".join(parts)[:2000]))
    return events


def order(events):
    """UK first, then South Africa, then the rest of the world; the feed's own order within each."""
    def place(event):
        year, text, context = event
        if UK.search(text) or UK.search(context):
            return 0
        if SOUTH_AFRICA.search(text) or SOUTH_AFRICA.search(context):
            return 1
        return 2
    return sorted(events, key=place)


def _day_events(today, *, path=None, opener=None):
    """(ordered events, next index) for today, fetching once a day."""
    key = today.isoformat()
    with closing(_connect(path)) as db:
        row = db.execute("SELECT events, next FROM days WHERE day = ?", (key,)).fetchone()
    if row is not None:
        return [tuple(event) for event in json.loads(row[0])], row[1]
    events = order(fetch_events(today, opener=opener))
    with closing(_connect(path)) as db, db:
        db.execute("DELETE FROM days WHERE day != ?", (key,))
        db.execute("INSERT OR REPLACE INTO days VALUES (?, ?, 0)", (key, json.dumps(events)))
    return events, 0


def on_this_day(*, now=None, path=None, opener=None, choose=None):
    now = time() if now is None else now
    today = datetime.fromtimestamp(now).astimezone().date()
    try:
        events, index = _day_events(today, path=path, opener=opener)
    except (OSError, ValueError, TypeError, KeyError) as error:
        LOGGER.warning("On this day unavailable (%s)", type(error).__name__)
        return OFFLINE
    if not events:
        return "Wikipedia's got nothing for today. Apparently nothing happened. Ever."
    if index >= len(events):
        return "That's all of today's history I've got. Come back tomorrow."
    year, text, _ = events[index]
    with closing(_connect(path)) as db, db:
        db.execute("UPDATE days SET next = ? WHERE day = ?", (index + 1, today.isoformat()))
    _remember("history", "", now=now, path=path)
    return f"{_pick('history', choose)} On this day in {year}: {_sentence(text)}"


def answer(request, *, guest=False, now=None, path=None, config=None, send=None, opener=None, choose=None):
    """The spoken reply for a matched request."""
    from declan.turn import personality_dials
    if request[0] == "history":
        reply = on_this_day(now=now, path=path, opener=opener, choose=choose)
    else:
        reply = fact_or_joke(request[0], request[1], guest=guest, now=now, path=path, config=config, send=send,
                             choose=choose)
    if reply == OFFLINE or reply.startswith(("I can't look up", "I've run out", "That's all of today")):
        values = _values(guest)
        return personality_dials.fixed(reply, values) if values is not None else reply
    return reply
