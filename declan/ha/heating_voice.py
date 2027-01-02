"""The heating by voice (FUT-90): what the buttons in Settings -> Household -> Heating do, and questions.

- "Boost the heating", "boost the heating for 2 hours", "stop the boost".
- "Hold the heating at 21", "set the heating temp to 19 and a half", "turn the
  heating up", "turn it down by 2 degrees" (with "the heating").
- "Put the heating back on schedule".
- "Is the heating on?", "what's the heating set to?", "when does the heating
  come on?".

Changes go through the same Home Assistant script as the buttons, except a boost
for a chosen time (see ``heating``). By voice he only holds 10 to 25 degrees: a
misheard number shouldn't roast or freeze the house. Guests can ask, and can
boost it for half an hour, but not hold a temperature or change the schedule.
"""
import re
from datetime import datetime, timedelta

from declan.core.execution_results import ExecutionResult, Outcome
from declan.ha import heating
from declan.timers import timers

LOWEST, HIGHEST = 10.0, 25.0
GUEST_BOOST = 30  # minutes
_LEAD = r"(?:(?:hey |ok |okay )?declan,? )?(?:(?:can|could|would|will) you |please )?"
_TAIL = r"(?:,? please|,? thanks|,? thank you|,? declan)*"
_IT = r"(?:the )?(?:heating|central heating|thermostat)(?: temperature| temp)?"
_SETTING = rf"(?:{_IT}|(?:the )?(?:house )?(?:temperature|temp))"  # "set the temperature to 21"
_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "a": 1, "half a": 0.5, "ten": 10, "eleven": 11, "twelve": 12,
          "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19,
          "twenty": 20, "twenty one": 21, "twenty two": 22, "twenty three": 23, "twenty four": 24, "twenty five": 25}
_NUMBER = (r"(?P<number>\d{1,2}(?:[.]\d)?|" + "|".join(sorted((re.escape(word) for word in _WORDS), key=len, reverse=True))
           + r")(?P<and_half> and a half|(?: |\.| point )five)?(?: ?(?:degrees?|°c?|c))?(?: celsius)?")
_BOOST = re.compile(rf"{_LEAD}(?:boost {_IT}|give {_IT} a boost|(?:start |turn on |switch on )?(?:a |the )?heating boost)"
                    rf"(?: for (?P<duration>.+?))?{_TAIL}")
_STOP_BOOST = re.compile(rf"{_LEAD}(?:stop|cancel|end|turn off|switch off) (?:the )?(?:(?:heating )?boost|boosting {_IT}){_TAIL}")
_RESUME = re.compile(rf"{_LEAD}(?:(?:put |set |turn |switch )?{_IT} back (?:on |to )(?:the |its )?(?:schedule|normal)|"
                     rf"(?:put|set) {_IT} (?:on|to) (?:the |its )?schedule|resume (?:the )?heating(?: schedule)?|"
                     rf"stop holding {_IT}|(?:go )?back to (?:the )?heating schedule){_TAIL}")
_HOLD = re.compile(rf"{_LEAD}(?:(?:hold|keep|set|put|turn|change) {_SETTING}(?: up| down)? (?:at|to|on) {_NUMBER}|hold it at {_NUMBER.replace('number', 'number2').replace('and_half', 'and_half2')}){_TAIL}")
_NUDGE = re.compile(rf"{_LEAD}(?:(?:turn|put) {_IT} (?P<way>up|down)|(?:turn|put) (?P<way2>up|down) {_IT})"
                    rf"(?: (?:a bit|a little|a touch|a notch|by {_NUMBER}))?{_TAIL}")
_NEXT = re.compile(rf"(?:when|what time) (?:does|will|is|do) {_IT} (?:next )?(?:come on|go on|start|turn on|coming on|go off|turn off|"
                   rf"stop|finish|going off)(?: (?:next|again|today|tonight|tomorrow))?{_TAIL}")
_ASK = re.compile(rf"(?:is {_IT} (?:on|off|running|working|boosted)(?: now| right now)?|what(?:'s| is) {_IT} (?:set to|at|on|doing)|"
                  rf"what temperature is {_IT}(?: set to| at)?|(?:what(?:'s| is) the )?heating status){_TAIL}")


def _clean(phrase):
    return " ".join(str(phrase or "").casefold().replace("’", "'").split()).strip(" ?.!,")


def _degrees(number, half):
    value = float(number) if number[0].isdigit() else float(_WORDS[number])
    return value + 0.5 if half else value


def _boost_minutes(text):
    """Minutes in "20 minutes", "an hour and a half", "2 and a half hours", or None."""
    text = re.sub(r"\bhalf an hour\b", "30 minutes", text)
    text = re.sub(r"\b(?:a )?quarter of an hour\b", "15 minutes", text)
    text = re.sub(r"\ba couple of\b", "2", text)
    text = re.sub(r"\ban? (?=hour|minute)", "1 ", text)
    text = re.sub(r"^(\w+) and a half hours?$|^(\w+) hours? and a half$",
                  lambda found: f"{found[1] or found[2]} hours 30 minutes", text)
    if decimal := re.fullmatch(r"(\d{1,2}[.]\d{1,2}) hours?", text):
        return round(float(decimal[1]) * 60)
    seconds = timers.duration_seconds(text)
    return None if seconds is None else round(seconds / 60)


def match(phrase):
    """("boost",) / ("boost", minutes) / ("stop_boost",) / ("resume",) / ("hold", degrees) / ("nudge", change) / ("next",) / ("ask",), or None."""
    text = _clean(phrase)
    for kind, pattern in (("stop_boost", _STOP_BOOST), ("boost", _BOOST), ("resume", _RESUME), ("next", _NEXT), ("ask", _ASK)):
        if found := pattern.fullmatch(text):
            if kind == "boost" and found["duration"]:
                minutes = _boost_minutes(found["duration"])
                return None if minutes is None else (kind, minutes)
            return (kind,)
    if found := _HOLD.fullmatch(text):
        return ("hold", _degrees(found["number"] or found["number2"], found["and_half"] or found["and_half2"]))
    if found := _NUDGE.fullmatch(text):
        change = _degrees(found["number"], found["and_half"]) if found["number"] else 1.0
        return ("nudge", change if (found["way"] or found["way2"]) == "up" else -change)
    return None


def _clock(text, now):
    """"until 19:30" from a timer's finish time, in house time, or ""."""
    try:
        moment = datetime.fromisoformat(text)
    except (TypeError, ValueError):
        return ""
    if moment.tzinfo is not None:
        moment = moment.astimezone(now.tzinfo)
    return f" until {moment:%H:%M}"


def _ends_in(text, minutes, now):
    try:
        moment = datetime.fromisoformat(text)
        return abs(moment - now - timedelta(minutes=minutes)) < timedelta(minutes=2)
    except (TypeError, ValueError):
        return False


def _day(moment, now):
    days = (moment.date() - now.date()).days
    return "" if days == 0 else " tomorrow" if days == 1 else f" on {moment:%A}"


def _describe(state, now):
    if state["boost"]:
        return f"The heating's on boost{_clock(state['boost_until'], now)}."
    running = {"heating": "The heating's on", "idle": "The heating's not running right now"}.get(state["action"], "")
    if state["mode"] == "off":
        running = "The heating's off"
    target = state["held"] if state["hold"] else state["target"]
    parts = [running or "The heating's ready"]
    if target is not None and state["mode"] != "off":
        parts.append(f"held at {target:g}{_clock(state['hold_until'], now)}" if state["hold"] else f"set to {target:g}")
    reply = ", ".join(parts) + "."
    return reply + (f" It's {state['current']:g} degrees in here." if state["current"] is not None else "")


def _next(connection, now):
    current = heating.settings()
    if not current["enabled"] or not current["periods"]:
        return "I'm not running the heating schedule, so I can't say. Home Assistant has it."
    slot = heating.slot(current, now)
    state = heating.status(connection)
    note = (" It's being held at the moment, so that comes first." if state and state["hold"] else "")
    until = slot["until"]
    if slot["period"]:
        when = f" until {until:%H:%M}{_day(until, now)}" if until else ""
        after = f", then {slot['next']:g}" if slot["next"] is not None else ""
        return f"The schedule has it at {slot['temperature']:g} now{when}{after}.{note}"
    if until is None:
        return "Nothing's on the heating schedule for the next week."
    return f"It comes on at {until:%H:%M}{_day(until, now)}, to {slot['next']:g} degrees.{note}"


def _target(state):
    if state is None:
        return None
    return state["held"] if state["hold"] and state["held"] is not None else state["target"]


def _reply(text, outcome):
    # A refusal is REJECTED, not UNRESOLVED: UNRESOLVED hands the phrase to the AI, which then answers instead.
    return ExecutionResult(text, outcome)


def result(request, connection, *, guest=False, now=None):
    now = now or datetime.now().astimezone()
    kind = request[0]
    if connection is None:
        return _reply("The Home Assistant connection isn't configured.", Outcome.NOT_CONFIGURED)
    if kind == "next":
        return _reply(_next(connection, now), Outcome.CHAT_ANSWER)
    if kind == "ask":
        state = heating.status(connection)
        if state is None:
            return _reply("I can't read the heating right now.", Outcome.UNAVAILABLE)
        return _reply(_describe(state, now), Outcome.CHAT_ANSWER)
    if guest and kind not in {"boost", "stop_boost"}:
        return _reply("Guest mode's on, and guests don't touch the thermostat, boet. I can boost it for half an hour.", Outcome.REJECTED)
    payload = {"command": kind}
    if kind == "boost" and len(request) > 1:
        minutes = request[1]
        if guest and minutes > GUEST_BOOST:
            return _reply("Guest mode's on, and guests get half an hour of boost at a time, boet.", Outcome.REJECTED)
        if not heating.MIN_BOOST <= minutes <= heating.MAX_BOOST:
            return _reply(f"I can boost it for {heating.MIN_BOOST} minutes to {heating.MAX_BOOST // 60} hours.", Outcome.REJECTED)
        payload["minutes"] = minutes
    if kind in {"hold", "nudge"}:
        if kind == "hold":
            wanted = request[1]
            before = heating.status(connection)
        else:
            before = heating.status(connection)
            target = _target(before)
            if target is None:
                return _reply("I can't read what the heating's set to, so tell me a temperature.", Outcome.UNAVAILABLE)
            wanted = target + request[1]
        wanted = round(wanted * 2) / 2
        # Home Assistant refuses a hold outside its own helper's range.
        lowest = max(LOWEST, before["requested_min"]) if before else LOWEST
        highest = min(HIGHEST, before["requested_max"]) if before else HIGHEST
        if not lowest <= wanted <= highest:
            return _reply(f"By voice I only do {lowest:g} to {highest:g} degrees.", Outcome.REJECTED)
        payload = {"command": "hold", "temperature": wanted}
    try:
        heating.control(connection, payload)
    except TimeoutError:
        return _reply("I asked for the heating change, but Home Assistant hasn't confirmed it.", Outcome.UNVERIFIED)
    except (OSError, ValueError):
        return _reply("Home Assistant didn't take the heating change.", Outcome.UNAVAILABLE)
    # The script has finished by now, so the helpers show whether it worked.
    state = heating.status(connection)
    command = payload["command"]
    done = state is not None and {"boost": state["boost"], "stop_boost": not state["boost"], "resume": not state["hold"],
                                  "hold": state["hold"] and state["held"] == payload.get("temperature")}[command]
    if done and state is not None and "minutes" in payload:  # an earlier boost still running doesn't count
        done = _ends_in(state["boost_until"], payload["minutes"], now)
    if not done or state is None:
        return _reply("I asked for the heating change, but I can't see that it's happened yet.", Outcome.UNVERIFIED)
    text = {"boost": f"Heating's on boost{_clock(state['boost_until'], now)}.", "stop_boost": "Boost's off.",
            "resume": "The heating's back on its schedule.",
            "hold": f"Holding the heating at {payload.get('temperature', 0):g}{_clock(state['hold_until'], now)}."}[command]
    return _reply(text, Outcome.CONFIRMED)
