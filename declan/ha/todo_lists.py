"""Shopping and to-do lists (FUT-27, #834), using Home Assistant's own to-do lists.

"Add milk and eggs to the shopping list", "what's on the shopping list?",
"take milk off the list", "add 'call the plumber' to my to-do list".

The shopping list is Declan's own (declan.turn.shopping_list), sorted into
aisles, unless Settings -> Household names a Home Assistant to-do list for it.
To-do lists live in Home Assistant's to-do entities (todo.*). "The list" means
the shopping list. A long shopping list isn't read out: Declan suggests asking
about one item instead. A long to-do list is cut short.

"Is milk on the list?" when it isn't: Declan offers to add it and listens for
the yes. The offer is only for the next thing that satellite hears. Guests may add to and read the
shopping list too.
"""
import json
import logging
import re
import sqlite3
import threading
from time import monotonic
from urllib.error import HTTPError
from urllib.request import Request

from declan.core.execution_results import ExecutionResult, Outcome
from declan.ha import ha_replies
from declan.turn.intent_preprocessing import strip_polite_request

LOGGER = logging.getLogger(__name__)
READ_LIMIT = 6
TOO_LONG = "It would be faster to ask me if something is on the shopping list."
# Reads are quick; writes to a list synced from iCloud (the shared iPhone list) can
# take well over 5 s, and timing out early made Declan say "couldn't" after HA had
# already added the item (27 Nov 2026).
READ_TIMEOUT = 5
WRITE_TIMEOUT = 15
# Only the to-do lists, not every entity: a big house's /api/states is far larger
# than the 256 KB read limit, and a cut-off reply can't be parsed (26 Nov 2026).
_TODO_LISTS = ("{% set ns = namespace(rows=[]) %}{% for s in states.todo %}"
               "{% set ns.rows = ns.rows + [{'entity_id': s.entity_id, 'state': s.state, "
               "'attributes': {'friendly_name': s.name}}] %}{% endfor %}{{ ns.rows | to_json }}")
OFFER_SECONDS = 60
_OFFERS: dict[str, tuple[list[str], float]] = {}
_OFFER_LOCK = threading.Lock()
_YES = re.compile(r"(?:yes|yeah|yep|yup|sure|ok|okay|ja|please|go on|go for it|do it|please do)?(?: |^)?"
                  r"(?:(?:please )?(?:add|put) (?:it|them|that|those|both)(?: (?:on|to)(?: (?:it|there|(?:the |my |our )?"
                  r"(?:shopping )?list))?)?)?(?: please| thanks| thank you| ja)?")
_NO = re.compile(r"(?:no|nope|nah|nee)(?: (?:thanks|thank you|don't|leave it|not now|it's fine))?|"
                 r"don't(?: bother| add (?:it|them))?|leave it|not (?:now|today)|never mind")
_LIST = r"(?:the |my |our )?(?P<list>shopping list|shopping|grocery list|groceries|to[- ]?do list|to[- ]?dos?|list)"
_ADD = re.compile(rf"(?:(?:i|we)(?:'ve)? )?(?:add|added|put|stick|pop) (?P<items>.+?) (?:to|on|onto) {_LIST}")
_REMOVE = re.compile(rf"(?:remove|delete|take|cross|tick) (?P<items>.+?) (?:off|from|of) {_LIST}|"
                     rf"(?:tick|cross) off (?P<items2>.+?)(?: (?:on|from) {_LIST.replace('?P<list>', '?P<list2>')})?|"
                     rf"(?:i've |we've |i |we )?(?:got|bought) (?P<items3>.+?) (?:off|from) {_LIST.replace('?P<list>', '?P<list3>')}")
_CHECK = re.compile(rf"(?:is|are) (?:there )?(?P<items>.+?) (?:on|in) {_LIST}|"
                    rf"(?:do|have|did) (?:i|we|you|someone|anyone) (?:have|got|put|added|add|already (?:have|got|put|added)) "
                    rf"(?P<items2>.+?) (?:on|in|to) {_LIST.replace('?P<list>', '?P<list2>')}(?: already)?")
_READ = re.compile(rf"(?:what(?:'s| is) on|read(?: me)?|what do (?:i|we) need (?:from|on)|check) {_LIST}|"
                   rf"what do (?:i|we) need(?: to buy| from the shops)?")


def _split(items):
    parts = re.split(r",\s*(?:and\s+)?|\s+and\s+", items)
    return [re.sub(r"^(?:some|any|a|an|the|more) ", "", part.strip(" .'\"")).strip()
            for part in parts if part.strip(" .'\"")][:10]


def _kind(name):
    if not name:
        return "shopping"
    return "todo" if re.search(r"to[- ]?do", name) else "shopping"


def match(phrase):
    """("add" | "remove" | "read", list kind, items) or None."""
    if not isinstance(phrase, str):
        return None
    text = " ".join(phrase.casefold().replace("’", "'").split()).strip(" ?.!")
    # "Can you add shampoo to our shopping list, please?" (27 Nov 2026: went to the AI agent).
    text = strip_polite_request(text)
    if found := _ADD.fullmatch(text):
        return ("add", _kind(found["list"]), _split(found["items"]))
    if found := _REMOVE.fullmatch(text):
        items = found["items"] or found["items2"] or found["items3"]
        name = found["list"] or found["list2"] or found["list3"]
        return ("remove", _kind(name), _split(items))
    if found := _CHECK.fullmatch(text):
        items = _split(found["items"] or found["items2"])
        if items and not set(item.casefold() for item in items) <= {"anything", "something", "much", "a lot"}:
            return ("check", _kind(found["list"] or found["list2"]), items)
        return ("read", _kind(found["list"] or found["list2"]), [])
    if found := _READ.fullmatch(text):
        return ("read", _kind(found.groupdict().get("list")), [])
    return None


def _add_offer(missing, on_list, offer):
    """" Want me to add it?" when these can be offered, else "". ``offer`` is told what they are."""
    if offer is None or any(item.casefold() in {"it", "that", "this", "they", "them", "these", "those"} for item in missing):
        return ""
    offer(missing)
    what = _names(missing) if on_list else "it" if len(missing) == 1 else "them"
    return f" Want me to add {what}?"


def remember_offer(key, items):
    with _OFFER_LOCK:
        _OFFERS[key] = (list(items), monotonic())


def offered(key):
    """True while Declan is waiting to hear whether to add something."""
    with _OFFER_LOCK:
        return key in _OFFERS and monotonic() - _OFFERS[key][1] <= OFFER_SECONDS


def take_offer(phrase, key):
    """("yes" | "no", items) when ``phrase`` answers the offer just made to ``key``, else None.

    Whatever was said uses the offer up, so a later "yes" can't add something.
    """
    with _OFFER_LOCK:
        items, made = _OFFERS.pop(key, ([], 0.0))
    if not items or monotonic() - made > OFFER_SECONDS or not isinstance(phrase, str):
        return None
    text = " ".join(re.sub(r"[^a-z' ]", " ", phrase.casefold().replace("\u2019", "'")).split())
    text = re.sub(r"^(?:howzit declan|hey declan|declan) | declan$", "", text)
    if text and _YES.fullmatch(text):
        return "yes", items
    return ("no", items) if _NO.fullmatch(text) else None


def _call(connection, path, data=None, timeout=READ_TIMEOUT):
    url, headers, opener = connection
    request = Request(url + path, data=json.dumps(data).encode() if data is not None else None,
                      headers=headers, method="POST" if data is not None else "GET")
    with opener.open(request, timeout=timeout) as response:
        return ha_replies.decode(response, path, 262144)


def _timed_out(error):
    return isinstance(error, TimeoutError) or isinstance(getattr(error, "reason", None), TimeoutError)


def _add(connection, entity, item):
    """Add one item; if HA is too slow to answer, check the list before calling it a failure."""
    name = item[:1].upper() + item[1:]
    try:
        _call(connection, "/api/services/todo/add_item", {"entity_id": entity, "item": name}, WRITE_TIMEOUT)
    except OSError as error:
        if not _timed_out(error):
            raise
        LOGGER.warning("To-do add timed out; checking whether %s landed anyway", entity)
        if not any(value.casefold() == name.casefold() for value in _items(connection, entity)):
            raise


def _todo_states(connection):
    rows = _call(connection, "/api/template", {"template": _TODO_LISTS})
    return rows if isinstance(rows, list) else []


def chosen_shopping_list():
    """The to-do entity picked in Settings -> Household, or "" to find one by name."""
    try:
        from declan.turn import household_settings
        return household_settings.listing()["settings"].get("shopping_list") or ""
    except (OSError, ValueError, KeyError, TypeError):
        return ""


def find_list(states, kind):
    """The todo entity for "shopping" or "todo", or None."""
    lists = [row for row in states if isinstance(row, dict) and str(row.get("entity_id", "")).startswith("todo.")
             and row.get("state") not in ("unavailable", "unknown")]
    if kind == "shopping" and (chosen := chosen_shopping_list()):
        # The shared iPhone list, synced into HA, may not have "shopping" in its name.
        return chosen if any(row["entity_id"] == chosen for row in lists) else None

    def name(row):
        return f"{row['entity_id']} {(row.get('attributes') or {}).get('friendly_name', '')}".casefold()
    if kind == "shopping":
        wanted = [row for row in lists if "shop" in name(row) or "grocer" in name(row)]
    else:
        wanted = [row for row in lists if re.search(r"to.?do|task|chore", name(row)) and "shop" not in name(row)]
    if len(wanted) == 1:
        return wanted[0]["entity_id"]
    return None


def _items(connection, entity):
    result = _call(connection, "/api/services/todo/get_items?return_response",
                   {"entity_id": entity, "status": "needs_action"})
    response = result.get("service_response", {}) if isinstance(result, dict) else {}
    items = (response.get(entity) or {}).get("items") if isinstance(response, dict) else None
    return [item["summary"] for item in items or [] if isinstance(item, dict) and isinstance(item.get("summary"), str)]


def _names(values):
    return values[0] if len(values) == 1 else ", ".join(values[:-1]) + " and " + values[-1]


def uses_declan_list():
    """True when "the shopping list" is Declan's own list (Settings -> Household leaves it empty)."""
    return chosen_shopping_list() in ("", "declan")


def _declan_result(kind, items, offer=None):
    """The shopping list kept by Declan himself (declan.turn.shopping_list)."""
    from declan.turn import shopping_list
    label = "shopping list"
    try:
        if kind == "read":
            current = shopping_list.to_buy()
            if not current:
                return ExecutionResult(f"The {label} is empty. Miracles happen.", Outcome.CHAT_ANSWER)
            if len(current) > READ_LIMIT:
                return ExecutionResult(TOO_LONG, Outcome.CHAT_ANSWER)
            count = f"{len(current)} things" if len(current) > 1 else "One thing"
            return ExecutionResult(f"{count} on the {label}: {_names(current)}.", Outcome.CHAT_ANSWER)
        if kind == "check":
            found = {item: shopping_list.on_list(item) for item in items}
            on = [row["name"] for row in found.values() if row]
            off = [item for item, row in found.items() if row is None]

            def verb(values, yes):
                return ("is" if yes else "isn't") if len(values) == 1 else ("are" if yes else "aren't")
            if not off:
                return ExecutionResult(f"Yes, {_names(on)} {verb(on, True)} on the {label}.", Outcome.CHAT_ANSWER)
            if not on:
                return ExecutionResult(f"No, {_names(off)} {verb(off, False)} on the {label}."
                                       f"{_add_offer(off, False, offer)}", Outcome.CHAT_ANSWER)
            return ExecutionResult(f"{_names(on).capitalize()} {verb(on, True)} on the {label}, but not {_names(off)}."
                                   f"{_add_offer(off, True, offer)}",
                                   Outcome.CHAT_ANSWER)
        if not items:
            return ExecutionResult(f"What should I {'add to' if kind == 'add' else 'take off'} the {label}?", Outcome.UNRESOLVED)
        if kind == "add":
            results = shopping_list.add(items)
            added = [said for said, (_, status) in zip(items, results) if status != "already"]
            already = [name for name, status in results if status == "already"]
            if not added:
                return ExecutionResult(f"{_names(already).capitalize()} {'is' if len(already) == 1 else 'are'} "
                                       f"already on the {label}.", Outcome.CONFIRMED)
            tail = f" {_names(already).capitalize()} was already on it." if already else ""
            return ExecutionResult(f"Added {_names(added)} to the {label}.{tail}", Outcome.CONFIRMED)
        removed, missing = shopping_list.tick_names(items)
        if not removed:
            return ExecutionResult(f"{_names(missing).capitalize()} isn't on the {label}.", Outcome.UNRESOLVED)
        tail = f" {_names(missing).capitalize()} wasn't on it." if missing else ""
        return ExecutionResult(f"Ticked {_names(removed)} off the {label}.{tail}",
                               Outcome.CONFIRMED if not missing else Outcome.PARTIAL)
    except ValueError as error:
        return ExecutionResult(str(error), Outcome.UNRESOLVED)
    except (OSError, sqlite3.Error) as error:
        LOGGER.warning("Shopping list %s failed (%s)", kind, type(error).__name__)
        return ExecutionResult(f"I couldn't open the {label}.", Outcome.UNAVAILABLE)


def result(request, connection, *, offer=None):
    """Answer a list request. ``offer`` is called with the items Declan offers to add to the shopping list."""
    kind, which, items = request
    label = "shopping list" if which == "shopping" else "to-do list"
    if which == "shopping" and uses_declan_list():
        return _declan_result(kind, items, offer)
    offer = offer if which == "shopping" else None
    if connection is None:
        return ExecutionResult("The Home Assistant connection isn't configured.", Outcome.NOT_CONFIGURED)
    try:
        entity = find_list(_todo_states(connection), which)
        if entity is None:
            return ExecutionResult(f"I can't find one {label} in Home Assistant. Add a to-do list called "
                                   f"'{label.capitalize()}' there.", Outcome.NOT_CONFIGURED)
        if kind == "read":
            current = _items(connection, entity)
            if not current:
                return ExecutionResult(f"The {label} is empty. Miracles happen.", Outcome.CHAT_ANSWER)
            if which == "shopping" and len(current) > READ_LIMIT:
                return ExecutionResult(TOO_LONG, Outcome.CHAT_ANSWER)
            more = f", and {len(current) - READ_LIMIT} more" if len(current) > READ_LIMIT else ""
            count = f"{len(current)} things" if len(current) > 1 else "One thing"
            return ExecutionResult(f"{count} on the {label}: {_names(current[:READ_LIMIT])}{more}.", Outcome.CHAT_ANSWER)
        if kind == "check":
            current = _items(connection, entity)

            def listed(item):
                return next((value for value in current if item.casefold() in value.casefold()), None)

            def verb(values, yes):
                return ("is" if yes else "isn't") if len(values) == 1 else ("are" if yes else "aren't")
            on = [value for value in (listed(item) for item in items) if value]
            off = [item for item in items if listed(item) is None]
            if not off:
                return ExecutionResult(f"Yes, {_names(on)} {verb(on, True)} on the {label}.", Outcome.CHAT_ANSWER)
            if not on:
                return ExecutionResult(f"No, {_names(off)} {verb(off, False)} on the {label}."
                                       f"{_add_offer(off, False, offer)}", Outcome.CHAT_ANSWER)
            return ExecutionResult(f"{_names(on).capitalize()} {verb(on, True)} on the {label}, but not {_names(off)}."
                                   f"{_add_offer(off, True, offer)}",
                                   Outcome.CHAT_ANSWER)
        if not items:
            return ExecutionResult(f"What should I {'add to' if kind == 'add' else 'take off'} the {label}?", Outcome.UNRESOLVED)
        if kind == "add":
            for item in items:
                _add(connection, entity, item)
            return ExecutionResult(f"Added {_names(items)} to the {label}.", Outcome.CONFIRMED)
        current = _items(connection, entity)
        lookup = {value.casefold(): value for value in current}
        removed, missing = [], []
        for item in items:
            match_name = lookup.get(item.casefold()) or next(
                (value for value in current if item.casefold() in value.casefold()), None)
            if match_name is None:
                missing.append(item)
                continue
            _call(connection, "/api/services/todo/update_item",
                  {"entity_id": entity, "item": match_name, "status": "completed"}, WRITE_TIMEOUT)
            removed.append(match_name)
        if not removed:
            return ExecutionResult(f"{_names(missing).capitalize()} isn't on the {label}.", Outcome.UNRESOLVED)
        tail = f" {_names(missing).capitalize()} wasn't on it." if missing else ""
        return ExecutionResult(f"Ticked {_names(removed)} off the {label}.{tail}",
                               Outcome.CONFIRMED if not missing else Outcome.PARTIAL)
    except HTTPError as error:
        error.close()
        return ExecutionResult(f"Home Assistant didn't accept that change to the {label}.", Outcome.UNAVAILABLE)
    except (OSError, ValueError, TypeError, AttributeError) as error:
        LOGGER.warning("To-do list %s failed (%s)", kind, type(error).__name__)
        return ExecutionResult(f"I couldn't reach the {label} in Home Assistant.", Outcome.UNAVAILABLE)


def add_to_shopping(connection, item):
    """Put one item on the shopping list unless it's already there (FUT-76 pantry).

    Returns "added", "already" or "unavailable".
    """
    if uses_declan_list():
        from declan.turn import shopping_list
        try:
            return "already" if shopping_list.add([item], quantities=False)[0][1] == "already" else "added"
        except (ValueError, OSError, sqlite3.Error):
            return "unavailable"
    if connection is None:
        return "unavailable"
    try:
        entity = find_list(_todo_states(connection), "shopping")
        if entity is None:
            return "unavailable"
        wanted = item.casefold()
        if any(wanted == value.casefold() or wanted in value.casefold() for value in _items(connection, entity)):
            return "already"
        _add(connection, entity, item)
        return "added"
    except HTTPError as error:
        error.close()
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    return "unavailable"
