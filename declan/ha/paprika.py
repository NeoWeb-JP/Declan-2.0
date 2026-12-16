"""Paprika recipes and meal plan, read through Home Assistant.

The Paprika integration (NeoWeb-JP/paprika-ha, with **Recipe search** switched
on in its options) gives Home Assistant two actions that return data:
``paprika.search_recipes`` and ``paprika.get_recipe``. Its meal plan appears as
one calendar per meal type (Dinner, Lunch...), named after the meal type.

Declan never talks to Paprika itself: no Paprika login is stored on his side.
"""
import logging
import re
from datetime import datetime, timedelta
from datetime import time as day_time

from declan.ha import ha_reads

LOGGER = logging.getLogger(__name__)
TIMEOUT = 8
MAX_RESULTS = 10
_UID = re.compile(r"[A-Za-z0-9-]{1,64}")
MEAL_CALENDARS = ("{% set ns = namespace(rows=[]) %}"
                  "{% for entity in integration_entities('paprika') if entity.startswith('calendar.') %}"
                  "{% set ns.rows = ns.rows + [[state_attr(entity, 'friendly_name') or '', entity]] %}"
                  "{% endfor %}{{ ns.rows | to_json }}")


class RecipesUnavailable(Exception):
    """Home Assistant refused the Paprika action: not installed, search off, or not answering."""


def _response(reply):
    if isinstance(reply, dict) and isinstance(reply.get("service_response"), dict):
        return reply["service_response"]
    if isinstance(reply, dict):
        return reply
    raise RecipesUnavailable("Paprika didn't answer.")


def _call(connection, action, data):
    if connection is None:
        raise RecipesUnavailable("The Home Assistant connection isn't configured.")
    try:
        reply = ha_reads.call(connection, f"/api/services/paprika/{action}?return_response", data, timeout=TIMEOUT)
    except (OSError, ValueError, TypeError, TimeoutError) as error:
        LOGGER.warning("Paprika %s failed (%s)", action, error)
        raise RecipesUnavailable(str(error)) from None
    return _response(reply)


def search(connection, *, query="", ingredients=(), max_minutes=None, favourites=False, limit=5):
    """(matching recipe summaries, total matches, library ready) from paprika.search_recipes."""
    data = {"query": query[:200], "limit": max(1, min(int(limit), MAX_RESULTS))}
    if ingredients:
        data["ingredients"] = [item[:60] for item in ingredients][:6]
    if max_minutes:
        data["max_total_minutes"] = int(max_minutes)
    if favourites:
        data["favourites_only"] = True
    response = _call(connection, "search_recipes", data)
    recipes = [row for row in response.get("recipes") or () if _valid(row)]
    total = response.get("total_matches")
    library = response.get("library") if isinstance(response.get("library"), dict) else {}
    return recipes, total if type(total) is int else len(recipes), library.get("ready") is not False


def get(connection, uid):
    """One recipe in full (with directions) from paprika.get_recipe."""
    if not isinstance(uid, str) or not _UID.fullmatch(uid):
        raise RecipesUnavailable("That isn't a recipe ID.")
    recipe = _call(connection, "get_recipe", {"uid": uid}).get("recipe")
    if not _valid(recipe):
        raise RecipesUnavailable("Paprika didn't send the recipe.")
    return recipe


def _valid(row):
    return (isinstance(row, dict) and isinstance(row.get("uid"), str) and _UID.fullmatch(row["uid"]) is not None
            and isinstance(row.get("name"), str) and row["name"].strip() != "")


def meal_calendars(connection):
    """[(meal type name, calendar entity)] for Paprika's meal plan calendars."""
    rows = ha_reads.template(connection, MEAL_CALENDARS, timeout=6)
    found = []
    for row in rows if isinstance(rows, list) else ():
        if (isinstance(row, list) and len(row) == 2 and isinstance(row[1], str)
                and row[1].startswith("calendar.")):
            name = row[0] if isinstance(row[0], str) and row[0].strip() else row[1].split(".", 1)[1].replace("_", " ")
            # "Paprika Dinner" -> "Dinner"
            name = re.sub(r"^paprika\s+", "", name.strip(), flags=re.IGNORECASE) or name.strip()
            found.append((name, row[1]))
    return found


def meals(connection, *, day=0, now=None, meal=None):
    """[(meal type, meal name)] planned for today (0) or tomorrow (1), in meal type order.

    ``meal`` ("dinner") keeps only calendars whose name contains that word.
    """
    from declan.ha import briefing
    now = now or datetime.now().astimezone()
    calendars = meal_calendars(connection)
    if meal:
        calendars = [(name, entity) for name, entity in calendars if meal in name.casefold()]
    if not calendars:
        return []
    target = now.date() + timedelta(days=day)
    start = datetime.combine(target, day_time.min, tzinfo=now.tzinfo)
    end = start + timedelta(days=1)
    found = briefing.calendar_rows(connection, [entity for _, entity in calendars], start, end, timeout=4)
    planned = []
    for name, entity in calendars:
        for row in found.get(entity) or ():
            summary = row.get("summary") if isinstance(row, dict) else None
            if isinstance(summary, str) and summary.strip():
                planned.append((name, summary.strip()[:80]))
    return planned
