"""Recipes from Paprika: find them, put them on a screen and cook hands-free.

- "Show me the banana bread recipe", "pull up the recipe for flapjacks",
  "show tonight's dinner": the recipe opens on the Recipe page of the kiosk that
  heard you (or the kitchen's, or "on the lounge screen").
- "What can I make with chicken and rice?", "find me a quick pasta recipe":
  up to three names, then "the second one" or its name opens it.
- While a recipe is open: "next step", "previous step", "repeat that",
  "step 4", "read the ingredients", "how much flour?", "close the recipe".
  A step that says "bake for 40 minutes" gets "Want a 40-minute timer?".
- "Add the banana bread ingredients to the shopping list" (or "add the
  ingredients to the shopping list" while one is open).
- "What's for dinner tonight?" from the Paprika meal plan, then "want the
  recipe up?".

Recipes come through Home Assistant's Paprika actions (declan.ha.paprika).
What's open, the last choices and the pending offer are kept in a small file so
the Recipe page and a restart see the same state.
"""
import json
import logging
import re
import threading
from pathlib import Path
from random import SystemRandom
from time import time

LOGGER = logging.getLogger(__name__)
PATH = Path(__file__).resolve().parents[2] / ".data" / "recipes.json"
SESSION_SECONDS = 6 * 3600      # an untouched recipe is closed after this
CHOICE_SECONDS = 180            # "the second one" counts this long after the list
OFFER_SECONDS = 120             # "yes" to a timer or recipe offer
BARE_NEXT_SECONDS = 1800        # a plain "next" means the recipe this long after a step
MAX_SPOKEN_INGREDIENTS = 12
MAX_STEP_CHARS = 420
MAX_SHOPPING = 25
_LOCK = threading.Lock()
_RANDOM = SystemRandom()
TOP_RATING = 4                  # stars that make a recipe worth suggesting, heart or not

ORDINALS = {"first": 1, "1st": 1, "one": 1, "1": 1, "second": 2, "2nd": 2, "two": 2, "2": 2,
            "third": 3, "3rd": 3, "three": 3, "3": 3}
NUMBERS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
           "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
           "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20}
MEALS = {"dinner": "dinner", "tea": "dinner", "supper": "dinner", "lunch": "lunch", "breakfast": "breakfast"}

_SCREEN = r"(?: on (?:the )?(?P<room>[a-z][a-z ]{1,30}?)(?: screen| kiosk| tablet| display)?)?"
SHOW = re.compile(
    r"(?:show|pull up|bring up|open|put up|display|get|give)(?: me| us)? (?:the |a |my |our |that )?"
    r"(?:recipe (?:for|of) (?:the |a |some )?(?P<a>.+?)|(?P<b>.+?) recipe)" + _SCREEN)
LOOSE_SHOW = re.compile(
    r"(?:how do (?:i|you|we) (?:make|cook|bake)|(?:let's|lets|i want to|i'm going to|we're going to) "
    r"(?:make|cook|bake)) (?:a |an |some |the )?(?P<a>.+?)" + _SCREEN)
MEAL_SHOW = re.compile(
    r"(?:show|pull up|bring up|open|put up|get)(?: me| us)? (?:the )?(?:recipe for )?"
    r"(?P<when>tonight's|today's|tomorrow's) (?P<meal>dinner|tea|supper|lunch|breakfast)(?: recipe)?" + _SCREEN)
WITH = re.compile(r"what (?:can|could|should) (?:i|we) (?:make|cook|bake)(?: for (?:dinner|lunch|tea|supper))?"
                  r" (?:with|using|from) (?:the |some |my |our )?(?P<items>.+)")
FIND = re.compile(
    r"(?:find|search for|look for|look up|suggest|recommend|got|have we got|do we have|any|give me)"
    r"(?: me| us)? (?:a |an |some |any |me )?(?P<q>.+?) recipes?(?P<extra> .+)?")
RECIPES_WITH = re.compile(r"recipes? (?:with|using|for) (?P<q>.+)")
WHAT_TO_COOK = re.compile(r"what (?:should|can|shall) (?:i|we) (?:make|cook|have)"
                          r"(?: for (?:dinner|lunch|tea|supper))?(?: tonight| today)?")
DINNER = re.compile(
    r"what(?:'s| is| are we having| are we eating| am i cooking| are we cooking| am i making)(?: for)? "
    r"(?P<meal>dinner|tea|supper|lunch|breakfast)(?: (?P<when>tonight|today|tomorrow|tomorrow night))?"
    r"|what's (?P<when2>tonight's|today's|tomorrow's) (?P<meal2>dinner|tea|supper|lunch|breakfast)"
    r"|what's on the meal plan(?: (?P<when3>today|tonight|tomorrow))?")
SHOP = re.compile(
    r"add (?:the |all the )?(?:ingredients (?:for|of) (?:the |that |a )?(?P<a>.+?)|(?P<b>.+?) ingredients|ingredients)"
    r"(?: to (?:the |my |our )?(?:shopping )?list)")
NEXT = re.compile(r"(?:ok |okay |right |done |alright |cool )?(?:next(?: step| one)?|what's next|whats next|what next|"
                  r"what's the next step|what is the next step|then what|and then what|what now|what do i do next)")
PREVIOUS = re.compile(r"(?:previous step|go back(?: a step| one step| one)?|back a step|step back|"
                      r"what was the (?:last|previous) step)")
REPEAT = re.compile(r"(?:repeat(?: that| the step| this step| step)?|say (?:that|it) again|what was that|"
                    r"what step am i on|where am i|where was i|read (?:that|the step) again)")
GOTO = re.compile(r"(?:go to |read |what's |what is |skip to |jump to )?step (?P<n>\d{1,2}|[a-z]+)")
START = re.compile(r"(?:start cooking|let's start|lets start|let's cook|first step|from the top|start from the beginning|"
                   r"what's the first step|what is the first step)")
INGREDIENTS = re.compile(r"(?:read(?: me| out)? the ingredients|what (?:ingredients )?do (?:i|we) need|"
                         r"what are the ingredients|ingredients(?: please)?|list the ingredients)")
AMOUNT = re.compile(r"how (?:much|many) (?P<x>[a-z][a-z ]{1,40}?)(?: do (?:i|we) need| does it need| goes in| is it|"
                    r" do (?:i|we) use| do (?:i|we) put in)?")
CLOSE = re.compile(r"(?:close|hide|clear|put away|exit) (?:the |that )?recipe|(?:i'm|im|we're|i am|we are) "
                   r"(?:done|finished) cooking|(?:done|finished) cooking|stop cooking")
YES = frozenset({"yes", "yeah", "yep", "yes please", "please", "go on", "do it", "sure", "ok", "okay", "go for it",
                 "ja", "ja please", "yes thanks", "set it", "set the timer", "put it up", "show me", "show it"})
NO = frozenset({"no", "nah", "no thanks", "not yet", "no thank you", "nope", "don't", "leave it", "nee"})
PICK = re.compile(r"(?:the |number |option )?(?P<n>first|second|third|1st|2nd|3rd|one|two|three|1|2|3)(?: one)?"
                  r"|(?:the )?last one")
QUICK = re.compile(r"\b(?:quick|fast|speedy)\b")
UNDER = re.compile(r"(?:in |that takes? |taking )?(?:under|less than|within) (?P<n>\d{1,3}|[a-z]+) "
                   r"(?P<unit>minutes?|mins?|hours?|hrs?)")
DURATION = re.compile(r"(?P<n>\d{1,3}(?:\.\d)?)(?:\s*(?:-|–|to)\s*\d{1,3})?\s*(?P<unit>hours?|hrs?|minutes?|mins?)\b",
                      re.IGNORECASE)
_LEAD = re.compile(r"^(?:hey |ok |okay )?(?:declan[, ]+)?(?:can you |could you |would you |will you |please )?")
_UNITS = (r"(?:g|kg|grams?|kilos?|ml|l|litres?|liters?|cl|oz|lb|lbs|pounds?|cups?|tbsp|tsp|tablespoons?|teaspoons?|"
          r"pinch(?:es)?|handfuls?|tins?|cans?|jars?|packs?|packets?|bunch(?:es)?|cloves?|sticks?|slices?|"
          r"pieces?|large|medium|small|heaped|level|x)")
_QUANTITY = re.compile(r"^(?:about |approx\.? |roughly )?(?:[\d¼½¾⅓⅔⅛.,/\- ]+|a |an |one |two |three |four |half )"
                       r"(?:" + _UNITS + r"\b\.?\s*)*(?:of\s+)?", re.IGNORECASE)
_SKIP = frozenset({"water", "salt", "pepper", "salt and pepper", "black pepper", "boiling water", "cold water",
                   "warm water", "ice"})

LINES = {
    "show": ("Right, chef. Try not to burn the place down.",
             "Apron on, boet. I'm watching you.",
             "Ag, look at you, cooking instead of ordering in.",
             "Lekker. Wash your hands first, you animal."),
    "close": ("Kitchen's closed. Somebody wash up.",
              "Done? Lekker. The dishes won't do themselves.",
              "Right, I'll pretend that went perfectly."),
    "shop": ("Now you've got no excuse.",
             "There. Try to actually buy them this time."),
}
TOPICS = {"show": "putting a recipe up on the kitchen screen for someone about to cook",
          "close": "someone has finished cooking and closed the recipe",
          "shop": "after adding a recipe's ingredients to the shopping list"}


# --- state -----------------------------------------------------------------

def _empty():
    return {"sessions": {}, "latest": "", "choices": {}, "offers": {}}


def _load(path=None):
    path = Path(PATH if path is None else path)
    try:
        data = json.loads(path.read_text())
    except FileNotFoundError:
        return _empty()
    except (OSError, ValueError) as error:
        LOGGER.warning("Recipe state unreadable, starting afresh (%s)", type(error).__name__)
        return _empty()
    if not isinstance(data, dict):
        return _empty()
    state = _empty()
    for key in ("sessions", "choices", "offers"):
        if isinstance(data.get(key), dict):
            state[key] = data[key]
    state["latest"] = data.get("latest") if isinstance(data.get("latest"), str) else ""
    return state


def _save(state, path=None):
    path = Path(PATH if path is None else path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(state))
    temporary.replace(path)


def _prune(state, now):
    state["sessions"] = {key: session for key, session in state["sessions"].items()
                         if isinstance(session, dict) and now - session.get("touched", 0) < SESSION_SECONDS}
    state["choices"] = {key: choice for key, choice in state["choices"].items()
                        if isinstance(choice, dict) and now - choice.get("at", 0) < CHOICE_SECONDS}
    state["offers"] = {key: offer for key, offer in state["offers"].items()
                       if isinstance(offer, dict) and now - offer.get("at", 0) < OFFER_SECONDS}
    if state["latest"] not in state["sessions"]:
        state["latest"] = max(state["sessions"], key=lambda key: state["sessions"][key].get("touched", 0),
                              default="")
    return state


def _session_key(state, key):
    """The session a cooking command means: this satellite's, else the most recent one."""
    return key if key in state["sessions"] else (state["latest"] or None)


def current(*, path=None, now=None):
    """What the Recipe page shows: the most recently used open recipe, or None."""
    now = now or time()
    with _LOCK:
        state = _prune(_load(path), now)
    key = state["latest"]
    if not key:
        return None
    session = state["sessions"][key]
    return {"recipe": session["recipe"], "step": session["step"], "room": session.get("room", ""),
            "updated": session.get("touched", 0), "opened": session.get("opened", 0)}


def set_step(step, *, path=None, now=None):
    """The Recipe page's Previous and Next buttons. Returns the page's state, or None."""
    now = now or time()
    with _LOCK:
        state = _prune(_load(path), now)
        key = state["latest"]
        if not key:
            return None
        session = state["sessions"][key]
        total = len(session["recipe"].get("directions") or [])
        session["step"] = max(-1, min(int(step), total - 1))
        session["touched"] = now
        _save(state, path)
    return current(path=path, now=now)


def close_latest(*, path=None, now=None):
    """The Recipe page's Done button: (screen satellite) of the closed recipe, or None."""
    now = now or time()
    with _LOCK:
        state = _prune(_load(path), now)
        key = state["latest"]
        if not key:
            return None
        session = state["sessions"].pop(key)
        state["offers"].pop(key, None)
        _prune(state, now)
        _save(state, path)
    return session.get("screen") or ""


def open_from_page(uid, satellite, *, connection, path=None, now=None):
    """The Recipe page's browser: Cook this (here, or on a kiosk). Returns (page state, screen area or "").

    ``satellite`` is a kiosk from ``recipe_screen.screens`` to put the recipe on, or "" to
    open it only on the Recipe page that asked. Either way it becomes the open recipe,
    so "next step" works by voice. Raises ValueError for an unknown kiosk.
    """
    from declan.ha import paprika, recipe_screen
    now = now or time()
    screen = None
    if satellite:
        screen = next((found for found in recipe_screen.screens(connection) if found.satellite == satellite), None)
        if screen is None:
            raise ValueError("That kiosk can't show recipes.")
    recipe = paprika.get(connection, uid)
    key = screen.satellite if screen else "panel"
    with _LOCK:
        state = _state(path, now)
        state["sessions"][key] = {"recipe": recipe, "step": -1, "touched": now, "opened": now,
                                  "screen": screen.satellite if screen else "",
                                  "room": screen.area if screen else ""}
        state["latest"] = key
        state["choices"].pop(key, None)
        state["offers"].pop(key, None)
        _save(state, path)
    shown = ""
    if screen is not None:
        try:
            recipe_screen.show(connection, screen)
            shown = screen.area or "kiosk"
        except (OSError, ValueError, TypeError, TimeoutError) as error:
            LOGGER.warning("Couldn't open the Recipe page on %s (%s)", screen.satellite, type(error).__name__)
    return current(path=path, now=now), shown


# --- matching --------------------------------------------------------------

def _normalise(message):
    text = " ".join(str(message or "").casefold().replace("’", "'").split()).strip(" ?.!,")
    text = _LEAD.sub("", text)
    return re.sub(r"\s+please$", "", text).strip(" ,")


def _room(found):
    room = found.groupdict().get("room")
    return room.strip() if room else None


def _clean_query(text):
    text = re.sub(r"^(?:the|a|an|some|my|our|that)\s+", "", text.strip())
    return re.sub(r"\s+(?:recipe|recipes)$", "", text).strip()


def _under(text):
    found = UNDER.search(text)
    if found:
        amount = found["n"]
        number = int(amount) if amount.isdigit() else NUMBERS.get(amount)
        if number:
            return number * (60 if found["unit"].startswith("h") else 1)
    return 30 if QUICK.search(text) else None


def _strip_time_words(text):
    text = UNDER.sub("", text)
    return " ".join(QUICK.sub("", text).split())


def match(message, origin=None, *, path=None, now=None):
    """The recipe request in ``message``, or None.

    Follow-ups ("the second one", "yes", "next step") only match while there is
    something to follow up: a list of choices, an offer or an open recipe.
    """
    text = _normalise(message)
    if not text or len(text) > 200:
        return None
    key = origin if isinstance(origin, str) and origin else "house"
    now = now or time()
    try:
        with _LOCK:
            state = _prune(_load(path), now)
    except OSError:
        state = _empty()
    offer = state["offers"].get(key)
    if offer is not None and (text in YES or text in NO):
        return ("offer", text in YES)
    choice = state["choices"].get(key)
    if choice is not None:
        picked = _pick(text, choice.get("options") or [])
        if picked is not None:
            return ("pick", picked)
    if found := MEAL_SHOW.fullmatch(text):
        day = 1 if found["when"].startswith("tomorrow") else 0
        return ("meal_show", MEALS[found["meal"]], day, _room(found))
    if found := DINNER.fullmatch(text):
        meal = found["meal"] or found["meal2"]
        when = found["when"] or found["when2"] or found["when3"] or ""
        return ("meals", MEALS[meal] if meal else None, 1 if when.startswith("tomorrow") else 0)
    if found := SHOP.fullmatch(text):
        name = found["a"] or found["b"]
        if name and _clean_query(name) in {"the", "these", "those", "this", "that", "its", "the recipe's"}:
            name = None
        return ("shop", _clean_query(name) if name else None)
    if found := WITH.fullmatch(text):
        items = [item.strip() for item in re.split(r",| and | or ", _strip_time_words(found["items"])) if item.strip()]
        return ("search", "", items[:6], _under(found["items"])) if items else None
    if WHAT_TO_COOK.fullmatch(text):
        return ("suggest",)
    session_key = _session_key(state, key)
    session = state["sessions"].get(session_key) if session_key else None
    if session is not None:
        cooking = _cooking(text, session, now)
        if cooking is not None:
            return cooking
    if found := SHOW.fullmatch(text):
        query = _clean_query(found["a"] or found["b"])
        if query and query not in {"a", "the", "that", "this", "it"}:
            return ("show", query, _room(found), True)
    if found := RECIPES_WITH.fullmatch(text):
        query = _strip_time_words(found["q"])
        return ("search", _clean_query(query), [], _under(found["q"])) if query else None
    if found := FIND.fullmatch(text):
        whole = found["q"] + (found["extra"] or "")
        query = _clean_query(_strip_time_words(found["q"]))
        if found["extra"] and (extra := re.fullmatch(r"(?:with|using) (?P<i>.+)", _strip_time_words(found["extra"]))):
            items = [item.strip() for item in re.split(r",| and ", extra["i"]) if item.strip()]
            return ("search", query, items[:6], _under(whole))
        if found["extra"] and _strip_time_words(found["extra"]):
            return None
        return ("search", query, [], _under(whole))
    if found := LOOSE_SHOW.fullmatch(text):
        query = _clean_query(found["a"])
        if query:
            return ("show", query, _room(found), False)
    return None


def _pick(text, options):
    if not options:
        return None
    if text in YES and len(options) == 1:
        return options[0]
    if found := PICK.fullmatch(text):
        index = len(options) if found["n"] is None else ORDINALS[found["n"]]
        return options[index - 1] if 1 <= index <= len(options) else None
    cleaned = _clean_query(text)
    named = [option for option in options if cleaned and cleaned == option["name"].casefold()]
    if not named:
        words = set(cleaned.split())
        named = [option for option in options if words and words <= set(option["name"].casefold().split())]
    return named[0] if len(named) == 1 else None


def _cooking(text, session, now):
    recent = now - session.get("touched", 0) < BARE_NEXT_SECONDS
    if CLOSE.fullmatch(text):
        return ("close",)
    if NEXT.fullmatch(text) and (text not in {"next", "next one"} or recent):
        return ("step", "next")
    if PREVIOUS.fullmatch(text):
        return ("step", "previous")
    if REPEAT.fullmatch(text) and (recent or "step" in text):
        return ("step", "repeat")
    if START.fullmatch(text):
        return ("step", 1)
    if found := GOTO.fullmatch(text):
        number = int(found["n"]) if found["n"].isdigit() else NUMBERS.get(found["n"])
        return ("step", number) if number else None
    if INGREDIENTS.fullmatch(text):
        return ("ingredients",)
    if found := AMOUNT.fullmatch(text):
        return ("amount", found["x"].strip())
    return None


# --- answering -------------------------------------------------------------

def line(kind, polite=False):
    from declan.turn import line_freshness
    return line_freshness.pick("recipes:" + kind, LINES[kind], topic=TOPICS[kind], polite=polite)


def _spoken_list(names):
    names = list(names)
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def _minutes(recipe):
    minutes = recipe.get("total_minutes")
    if type(minutes) is not int or minutes <= 0:
        return ""
    if minutes < 60:
        return f"about {minutes} minutes"
    hours, rest = divmod(minutes, 60)
    hours_text = "an hour" if hours == 1 else f"{hours} hours"
    return f"about {hours_text}" + (f" {rest} minutes" if rest else "")


def _ingredient_lines(recipe):
    """Ingredient lines without Paprika's section headings ("For the sauce:")."""
    return [line for line in recipe.get("ingredients") or ()
            if isinstance(line, str) and line.strip() and not line.strip().endswith(":")
            and not re.fullmatch(r"[A-Z0-9 ]{3,}:?", line.strip())]


def step_duration(text):
    """Seconds named in a step ("bake for 35-40 minutes" -> 2100, "1 hour 15 minutes" -> 4500), or None."""
    found = list(DURATION.finditer(text or ""))
    if not found:
        return None
    first = found[0]
    seconds = float(first["n"]) * (3600 if first["unit"].lower().startswith("h") else 60)
    if len(found) > 1 and first["unit"].lower().startswith("h") and not found[1]["unit"].lower().startswith("h"):
        between = text[first.end():found[1].start()].strip(" ,").casefold()
        if between in {"", "and"}:
            seconds += float(found[1]["n"]) * 60
    seconds = round(seconds)
    return seconds if 60 <= seconds <= 12 * 3600 else None


def timer_label(recipe):
    words = re.findall(r"[a-z]+", (recipe.get("name") or "").casefold())
    return " ".join(words[:2]) or "recipe"


def shopping_name(ingredient):
    """'500g chicken thighs, diced' -> 'Chicken thighs'; None for water, salt and pepper."""
    text = re.sub(r"\([^)]*\)", "", ingredient)
    text = text.split(",")[0].split(";")[0]
    for _ in range(3):  # "1 x 400g can coconut milk": each pass takes one quantity off
        shorter = _QUANTITY.sub("", text.strip()).strip(" -.")
        if shorter == text:
            break
        text = shorter
    text = re.sub(r"\s+(?:to taste|for (?:serving|garnish|frying|greasing).*|optional)$", "", text, flags=re.IGNORECASE)
    text = " ".join(text.split())
    if not text or text.casefold() in _SKIP or len(text) > 60 or not re.search(r"[a-z]", text, re.IGNORECASE):
        return None
    return text[:1].upper() + text[1:]


class Answer:
    """What a recipe turn says, and whether the microphone stays open for an answer."""

    def __init__(self, reply, outcome, listen=False):
        self.reply, self.outcome, self.listen = reply, outcome, listen


def answer(request, *, connection, origin=None, guest=False, dispatch=None, add_to_list=None,
           path=None, now=None):
    """Answer one recipe request. ``dispatch`` runs another Declan command (for timers)."""
    from declan.core.execution_results import Outcome
    from declan.ha import paprika
    now = now or time()
    key = origin if isinstance(origin, str) and origin else "house"
    kind = request[0]
    try:
        if kind == "offer":
            return _offer(request[1], key, connection=connection, origin=origin, guest=guest,
                          dispatch=dispatch, path=path, now=now)
        if kind == "pick":
            return _after_pick(request[1], key, connection=connection, origin=origin, guest=guest,
                               add_to_list=add_to_list, path=path, now=now)
        if kind == "show":
            _, query, room, strict = request
            return _show(query, key, room, strict=strict, connection=connection, origin=origin, guest=guest,
                         path=path, now=now)
        if kind == "meal_show":
            _, meal, day, room = request
            planned = paprika.meals(connection, day=day, meal=meal)
            if not planned:
                when = "tomorrow" if day else "today"
                return Answer(f"There's no {meal} planned for {when} in Paprika.", Outcome.CHAT_ANSWER)
            return _show(planned[0][1], key, room, strict=True, connection=connection, origin=origin,
                         guest=guest, path=path, now=now)
        if kind == "meals":
            return _meals(request[1], request[2], key, connection=connection, path=path, now=now)
        if kind == "search":
            _, query, items, minutes = request
            return _search(query, items, minutes, key, connection=connection, path=path, now=now)
        if kind == "suggest":
            return _suggest(key, connection=connection, path=path, now=now)
        if kind == "shop":
            return _shop(request[1], key, connection=connection, guest=guest, add_to_list=add_to_list,
                         path=path, now=now)
        if kind == "close":
            return _close(key, connection=connection, guest=guest, path=path, now=now)
        if kind == "step":
            return _step(request[1], key, connection=connection, path=path, now=now)
        if kind == "ingredients":
            return _ingredients(key, connection=connection, path=path, now=now)
        if kind == "amount":
            return _amount(request[1], key, path=path, now=now)
    except paprika.RecipesUnavailable:
        return Answer("I can't get into the Paprika recipes right now. Check the Paprika integration is "
                      "running in Home Assistant with Recipe search switched on.", Outcome.UNAVAILABLE)
    raise ValueError("Unknown recipe request")


def _state(path, now):
    return _prune(_load(path), now)


def _remember_choices(key, options, purpose, *, path, now):
    with _LOCK:
        state = _state(path, now)
        state["choices"][key] = {"options": options, "purpose": purpose, "at": now}
        state["offers"].pop(key, None)
        _save(state, path)


def _choose_from(found, query, purpose, key, *, path, now):
    """One clear match, or (None, Answer asking which)."""
    from declan.core.execution_results import Outcome
    wanted = query.casefold()
    exact = [row for row in found if row["name"].casefold() in {wanted, "the " + wanted}]
    if len(exact) == 1:
        return exact[0], None
    words = set(re.findall(r"[a-z0-9]+", wanted))
    named = [row for row in found if words and words <= set(re.findall(r"[a-z0-9]+", row["name"].casefold()))]
    if len(named) == 1 or (len(found) == 1):
        return (named or found)[0], None
    options = [{"uid": row["uid"], "name": row["name"]} for row in (named or found)[:3]]
    _remember_choices(key, options, purpose, path=path, now=now)
    names = [option["name"] for option in options]
    return None, Answer(f"I've got {_spoken_list(names)}. Which one?", Outcome.UNRESOLVED, listen=True)


def _show(query, key, room, *, strict, connection, origin, guest, path, now):
    from declan.core.execution_results import Outcome
    from declan.ha import paprika
    found, _, ready = paprika.search(connection, query=query, limit=5)
    if not found:
        if not strict:
            return None
        waiting = "" if ready else " I'm still reading the recipe book, so try again in a few minutes."
        return Answer(f"There's no {query} recipe in Paprika.{waiting}", Outcome.UNRESOLVED)
    chosen, asked = _choose_from(found, query, "show", key, path=path, now=now)
    if asked is not None:
        return asked
    return _open(chosen["uid"], key, room, connection=connection, origin=origin, guest=guest, path=path, now=now)


def _open(uid, key, room, *, connection, origin, guest, path, now):
    from declan.core.execution_results import Outcome
    from declan.ha import paprika, recipe_screen
    recipe = paprika.get(connection, uid)
    screen = None
    try:
        screen = recipe_screen.choose(recipe_screen.screens(connection), satellite=origin, room=room)
    except (OSError, ValueError, TypeError, TimeoutError) as error:
        LOGGER.warning("Couldn't find a screen for the recipe (%s)", type(error).__name__)
    with _LOCK:
        state = _state(path, now)
        state["sessions"][key] = {"recipe": recipe, "step": -1, "touched": now, "opened": now,
                                  "screen": screen.satellite if screen else "",
                                  "room": screen.area if screen else ""}
        state["latest"] = key
        state["choices"].pop(key, None)
        state["offers"].pop(key, None)
        _save(state, path)
    facts = [f"{len(_ingredient_lines(recipe))} ingredients"] if _ingredient_lines(recipe) else []
    if _minutes(recipe):
        facts.append(_minutes(recipe))
    about = f" {_spoken_list(facts)}." if facts else ""
    if room and screen is None:
        return Answer(f"There's no recipe screen in the {room}. I've got {recipe['name']} open, so ask me for the "
                      "ingredients or the first step.", Outcome.PARTIAL)
    if screen is None:
        return Answer(f"I've got {recipe['name']} open, but none of the kiosks can show it. Ask me for the "
                      "ingredients or the first step.", Outcome.PARTIAL)
    try:
        recipe_screen.show(connection, screen)
    except (OSError, ValueError, TypeError, TimeoutError) as error:
        LOGGER.warning("Couldn't open the Recipe page on %s (%s)", screen.satellite, type(error).__name__)
        return Answer(f"I couldn't put {recipe['name']} on the {screen.area or 'kiosk'} screen, but I've got it "
                      "open. Ask me for the ingredients or the first step.", Outcome.PARTIAL)
    where = f"the {screen.area.casefold()}" if screen.area else "the"
    return Answer(f"{line('show', guest)} {recipe['name']} is up on {where} screen.{about} Say next step "
                  "when you're ready.", Outcome.CONFIRMED)


def _after_pick(option, key, *, connection, origin, guest, add_to_list, path, now):
    with _LOCK:
        state = _state(path, now)
        choice = state["choices"].pop(key, None) or {}
        _save(state, path)
    if choice.get("purpose") == "shop":
        return _shop_recipe(option["uid"], connection=connection, guest=guest, add_to_list=add_to_list)
    return _open(option["uid"], key, None, connection=connection, origin=origin, guest=guest, path=path, now=now)


def _search(query, items, minutes, key, *, connection, path, now):
    from declan.core.execution_results import Outcome
    from declan.ha import paprika
    found, total, ready = paprika.search(connection, query=query, ingredients=items, max_minutes=minutes, limit=3)
    what = query or _spoken_list(items) if (query or items) else "that"
    if not found:
        waiting = "" if ready else " I'm still reading the recipe book, so try again in a few minutes."
        quick = f" in under {minutes} minutes" if minutes else ""
        return Answer(f"Nothing in Paprika with {what}{quick}.{waiting}", Outcome.CHAT_ANSWER)
    options = [{"uid": row["uid"], "name": row["name"]} for row in found]
    _remember_choices(key, options, "show", path=path, now=now)
    names = _spoken_list([option["name"] for option in options])
    if len(options) == 1:
        return Answer(f"Just one: {names}. Want it up?", Outcome.CHAT_ANSWER, listen=True)
    more = f" out of {total}" if total > len(options) else ""
    return Answer(f"Try {names}{more}. Which one?", Outcome.CHAT_ANSWER, listen=True)


def _suggest(key, *, connection, path, now):
    from declan.core.execution_results import Outcome
    from declan.ha import paprika
    # Paprika keeps hearts and star ratings apart: suggest from both, each recipe once.
    hearted, _, _ = paprika.search(connection, favourites=True, limit=paprika.MAX_RESULTS)
    rated, _, _ = paprika.search(connection, min_rating=TOP_RATING, limit=paprika.MAX_RESULTS)
    found = list({row["uid"]: row for row in [*hearted, *rated]}.values())
    if len(found) < 3:
        found, _, _ = paprika.search(connection, limit=paprika.MAX_RESULTS)
    if not found:
        return Answer("Paprika's recipe book is empty, so it's toast.", Outcome.CHAT_ANSWER)
    picks = _RANDOM.sample(found, min(3, len(found)))
    options = [{"uid": row["uid"], "name": row["name"]} for row in picks]
    _remember_choices(key, options, "show", path=path, now=now)
    return Answer(f"How about {_spoken_list([option['name'] for option in options])}? Which one?",
                  Outcome.CHAT_ANSWER, listen=True)


def _meals(meal, day, key, *, connection, path, now):
    from declan.core.execution_results import Outcome
    from declan.ha import paprika
    try:
        calendars = paprika.meal_calendars(connection)
    except (OSError, ValueError, TypeError, TimeoutError):
        return Answer("I couldn't read the meal plan just now.", Outcome.FAILED)
    if not calendars:
        return Answer("There's no Paprika meal plan in Home Assistant yet.", Outcome.NOT_CONFIGURED)
    try:
        planned = paprika.meals(connection, day=day, meal=meal)
    except (OSError, ValueError, TypeError, TimeoutError):
        return Answer("I couldn't read the meal plan just now.", Outcome.FAILED)
    when = "tomorrow" if day else ("tonight" if meal == "dinner" else "today")
    if not planned:
        thing = meal or "anything"
        return Answer(f"Nothing's planned for {thing} {when}. Ask me what you can make.", Outcome.CHAT_ANSWER)
    if meal:
        names = _spoken_list([name for _, name in planned])
        reply = f"{meal.capitalize()} {when} is {names}."
    else:
        reply = "On the meal plan " + ("tomorrow" if day else "today") + ": " + _spoken_list(
            [f"{name} for {kind.casefold()}" for kind, name in planned]) + "."
    with _LOCK:
        state = _state(path, now)
        state["offers"][key] = {"kind": "recipe", "name": planned[0][1], "at": now}
        _save(state, path)
    return Answer(reply + " Want the recipe up?", Outcome.CHAT_ANSWER, listen=True)


def _offer(accepted, key, *, connection, origin, guest, dispatch, path, now):
    from declan.core.execution_results import Outcome
    with _LOCK:
        state = _state(path, now)
        offer = state["offers"].pop(key, None)
        _save(state, path)
    if offer is None:
        return Answer("Too late, I've forgotten what I asked.", Outcome.UNRESOLVED)
    if not accepted:
        return Answer("Fine.", Outcome.CHAT_ANSWER)
    if offer.get("kind") == "recipe":
        return _show(offer.get("name") or "", key, None, strict=True, connection=connection, origin=origin,
                     guest=guest, path=path, now=now)
    if dispatch is None:
        return Answer("I can't set timers from here.", Outcome.UNAVAILABLE)
    from declan.timers import timers
    seconds = int(offer.get("seconds") or 0)
    label = re.sub(r"[^a-z ]", "", str(offer.get("label") or "recipe"))[:30] or "recipe"
    result = dispatch(f"set a {label} timer for {timers.format_duration(seconds)}")
    return Answer(result.reply, result.outcome)


def _session(state, key):
    session_key = _session_key(state, key)
    return session_key, state["sessions"].get(session_key) if session_key else None


def _step(which, key, *, connection, path, now):
    from declan.core.execution_results import Outcome
    with _LOCK:
        state = _state(path, now)
        session_key, session = _session(state, key)
        if session is None:
            return Answer("There's no recipe open. Ask me to show one.", Outcome.UNRESOLVED)
        steps = [step for step in session["recipe"].get("directions") or () if isinstance(step, str)]
        if not steps:
            return Answer(f"{session['recipe']['name']} has no steps written down.", Outcome.CHAT_ANSWER)
        position = session["step"]
        if which == "next":
            position = position + 1
        elif which == "previous":
            position = position - 1
        elif which == "repeat":
            position = max(position, 0)
        else:
            position = int(which) - 1
        if position >= len(steps):
            session["touched"] = now
            _save(state, path)
            return Answer(f"That was the last step. {session['recipe']['name']} is done. Say close the recipe "
                          "when you've finished.", Outcome.CHAT_ANSWER)
        position = max(position, 0)
        session["step"] = position
        session["touched"] = now
        state["latest"] = session_key
        text = steps[position][:MAX_STEP_CHARS]
        seconds = step_duration(text)
        if seconds:
            state["offers"][key] = {"kind": "timer", "seconds": seconds, "label": timer_label(session["recipe"]),
                                    "at": now}
        else:
            state["offers"].pop(key, None)
        _save(state, path)
        screen_satellite = session.get("screen")
    _keep_awake(connection, screen_satellite)
    reply = f"Step {position + 1} of {len(steps)}: {text}"
    if seconds:
        from declan.timers import timers
        return Answer(f"{reply} Want a {timers.format_duration(seconds, hyphen=True)} timer?",
                      Outcome.CHAT_ANSWER, listen=True)
    return Answer(reply, Outcome.CHAT_ANSWER)


def _keep_awake(connection, satellite):
    if not satellite or connection is None:
        return
    from declan.ha import recipe_screen
    try:
        screen = next((found for found in recipe_screen.screens(connection) if found.satellite == satellite), None)
    except (OSError, ValueError, TypeError, TimeoutError):
        return
    if screen is not None:
        recipe_screen.keep_awake(connection, screen)


def _ingredients(key, *, connection, path, now):
    from declan.core.execution_results import Outcome
    with _LOCK:
        state = _state(path, now)
        _, session = _session(state, key)
        if session is not None:
            session["touched"] = now
            _save(state, path)
    if session is None:
        return Answer("There's no recipe open. Ask me to show one.", Outcome.UNRESOLVED)
    lines = _ingredient_lines(session["recipe"])
    if not lines:
        return Answer(f"{session['recipe']['name']} has no ingredients written down.", Outcome.CHAT_ANSWER)
    spoken = lines[:MAX_SPOKEN_INGREDIENTS]
    more = len(lines) - len(spoken)
    tail = f", and {more} more on the screen" if more else ""
    _keep_awake(connection, session.get("screen"))
    return Answer(f"{session['recipe']['name']} needs {_spoken_list(spoken)}{tail}.", Outcome.CHAT_ANSWER)


def _amount(thing, key, *, path, now):
    from declan.core.execution_results import Outcome
    with _LOCK:
        state = _state(path, now)
        _, session = _session(state, key)
    if session is None:
        return Answer("There's no recipe open. Ask me to show one.", Outcome.UNRESOLVED)
    wanted = thing.casefold().removeprefix("the ").strip()
    stems = {wanted, wanted.removesuffix("s"), wanted.removesuffix("es")}
    lines = [line for line in _ingredient_lines(session["recipe"])
             if any(stem and re.search(r"\b" + re.escape(stem), line.casefold()) for stem in stems)]
    if not lines:
        return Answer(f"{session['recipe']['name']} doesn't use {thing}.", Outcome.CHAT_ANSWER)
    return Answer(_spoken_list(lines[:3]) + ".", Outcome.CHAT_ANSWER)


def _close(key, *, connection, guest, path, now):
    from declan.core.execution_results import Outcome
    from declan.ha import recipe_screen
    with _LOCK:
        state = _state(path, now)
        session_key, session = _session(state, key)
        if session is None:
            return Answer("There's no recipe open.", Outcome.CHAT_ANSWER)
        state["sessions"].pop(session_key, None)
        state["offers"].pop(key, None)
        _prune(state, now)
        _save(state, path)
    satellite = session.get("screen")
    if satellite and connection is not None:
        try:
            screen = next((found for found in recipe_screen.screens(connection) if found.satellite == satellite), None)
            if screen is not None:
                recipe_screen.close(connection, screen)
        except (OSError, ValueError, TypeError, TimeoutError) as error:
            LOGGER.info("Couldn't take the recipe off %s (%s)", satellite, type(error).__name__)
    return Answer(line("close", guest), Outcome.CONFIRMED)


def _shop(name, key, *, connection, guest, add_to_list, path, now):
    from declan.core.execution_results import Outcome
    from declan.ha import paprika
    if name is None:
        with _LOCK:
            state = _state(path, now)
            _, session = _session(state, key)
        if session is None:
            return Answer("Which recipe? There's none open.", Outcome.UNRESOLVED)
        return _add_ingredients(session["recipe"], guest=guest, add_to_list=add_to_list)
    found, _, _ = paprika.search(connection, query=name, limit=5)
    if not found:
        return Answer(f"There's no {name} recipe in Paprika.", Outcome.UNRESOLVED)
    chosen, asked = _choose_from(found, name, "shop", key, path=path, now=now)
    if asked is not None:
        return asked
    return _shop_recipe(chosen["uid"], connection=connection, guest=guest, add_to_list=add_to_list)


def _shop_recipe(uid, *, connection, guest, add_to_list):
    from declan.ha import paprika
    return _add_ingredients(paprika.get(connection, uid), guest=guest, add_to_list=add_to_list)


def _add_ingredients(recipe, *, guest, add_to_list):
    from declan.core.execution_results import Outcome
    if add_to_list is None:
        return Answer("I can't reach the shopping list from here.", Outcome.UNAVAILABLE)
    names = list(dict.fromkeys(name for name in (shopping_name(line) for line in _ingredient_lines(recipe)) if name))
    if not names:
        return Answer(f"{recipe['name']} has no ingredients to add.", Outcome.CHAT_ANSWER)
    added: list[str] = []
    already: list[str] = []
    failed: list[str] = []
    for name in names[:MAX_SHOPPING]:
        result = add_to_list(name)
        (added if result == "added" else already if result == "already" else failed).append(name)
    if failed and not added and not already:
        return Answer("I couldn't get to the shopping list just now.", Outcome.FAILED)
    parts = []
    if added:
        count = len(added)
        parts.append(f"Added {count} thing{'s' if count != 1 else ''} for {recipe['name']} to the shopping list")
    if already:
        count = len(already)
        joiner = "; " if added else ""
        parts.append(f"{joiner}{count} {'was' if count == 1 else 'were'} already on it")
    reply = "".join(parts) + "."
    if failed:
        reply += f" I couldn't add {_spoken_list(failed[:3])}."
    if not added:
        return Answer(f"Everything for {recipe['name']} is already on the shopping list.", Outcome.CHAT_ANSWER)
    return Answer(f"{reply} {line('shop', guest)}", Outcome.PARTIAL if failed else Outcome.CONFIRMED)
