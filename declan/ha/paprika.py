"""Paprika recipes and meal plan, read through Home Assistant.

The Paprika integration (NeoWeb-JP/paprika-ha, with **Recipe search** switched
on in its options) gives Home Assistant two actions that return data:
``paprika.search_recipes`` and ``paprika.get_recipe``. Its meal plan appears as
one calendar per meal type (Dinner, Lunch...), named after the meal type.

Declan never talks to Paprika itself: no Paprika login is stored on his side.
"""
import logging
import re
import threading
from datetime import datetime, timedelta
from datetime import time as day_time
from time import monotonic

from declan.ha import ha_reads

LOGGER = logging.getLogger(__name__)
TIMEOUT = 8
MAX_RESULTS = 10
BROWSE_PAGE = 50          # paprika.search_recipes returns at most 50 at a time
BROWSE_MAX = 3000         # recipes listed on the Recipe page's browser
BROWSE_SECONDS = 120      # the list is reused this long (Back to the list is instant)
_BROWSE_LOCK = threading.Lock()
_BROWSE_CACHE: dict = {}
_UID = re.compile(r"[A-Za-z0-9-]{1,64}")
# The Paprika integration's signed photo link (Recipe photos option), served by Home Assistant itself.
PHOTO = re.compile(r"/api/paprika/photo/[A-Za-z0-9]{1,64}/[A-Za-z0-9-]{1,64}\?authSig=[A-Za-z0-9._-]{1,2000}")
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


# --- the Recipe page's browser and Settings -> Paprika ----------------------

def _library(response):
    library = response.get("library")
    return library if isinstance(library, dict) else {}


def _row(recipe):
    """What the browser needs to list, filter and search one recipe."""
    minutes = recipe.get("total_minutes")
    rating = recipe.get("rating")
    ingredients = [line for line in recipe.get("ingredients") or () if isinstance(line, str)][:40]
    return {
        "uid": recipe["uid"],
        "name": recipe["name"].strip()[:200],
        "categories": [name[:60] for name in recipe.get("categories") or () if isinstance(name, str)][:10],
        "rating": rating if type(rating) is int and 0 <= rating <= 5 else 0,
        "favourite": recipe.get("favourite") is True,
        "total_minutes": minutes if type(minutes) is int and minutes > 0 else None,
        "total_time": recipe.get("total_time")[:60] if isinstance(recipe.get("total_time"), str) else "",
        "ingredients": " · ".join(line[:80] for line in ingredients)[:1200],
        "photo": photo(recipe),
    }


def photo(recipe):
    """The recipe's photo link from the Paprika integration, or None (no photo, or Recipe photos off)."""
    link = recipe.get("photo") if isinstance(recipe, dict) else None
    return link if isinstance(link, str) and PHOTO.fullmatch(link) else None


def browse(connection, *, fresh=False):
    """Every recipe for the Recipe page: {"recipes", "total", "complete", "ready"}.

    Pages through paprika.search_recipes 50 at a time with ``offset``. An older
    Paprika integration rejects ``offset``: then only the first 50 come back and
    ``complete`` is False, so the page can say why.
    """
    with _BROWSE_LOCK:
        cached = _BROWSE_CACHE.get("all")
        if cached and not fresh and monotonic() - cached[0] < BROWSE_SECONDS:
            return cached[1]
    rows, seen, total, ready = {}, 0, None, True
    while seen < BROWSE_MAX:
        data = {"query": "", "limit": BROWSE_PAGE}
        if seen:
            data["offset"] = seen
        try:
            response = _call(connection, "search_recipes", data)
        except RecipesUnavailable:
            if not seen:
                raise
            LOGGER.info("Paprika won't page its search (no offset): update the Paprika integration to list "
                        "every recipe")
            break
        page = response.get("recipes") if isinstance(response.get("recipes"), list) else []
        count = response.get("total_matches")
        total = count if type(count) is int else total
        ready = _library(response).get("ready") is not False
        for recipe in page:
            if _valid(recipe) and recipe["uid"] not in rows:
                rows[recipe["uid"]] = _row(recipe)
        seen += len(page)
        if not page or total is None or seen >= total:
            break
    total = total if total is not None else len(rows)
    found = {"recipes": sorted(rows.values(), key=lambda row: row["name"].casefold()), "total": total,
             "complete": seen >= total, "ready": ready}
    with _BROWSE_LOCK:
        _BROWSE_CACHE["all"] = (monotonic(), found)
    return found


def forget_browse():
    with _BROWSE_LOCK:
        _BROWSE_CACHE.clear()


def _status(library, fallback_count):
    count = library.get("recipes")
    synced = library.get("last_synced")
    return {
        "recipes": count if type(count) is int else fallback_count,
        "ready": library.get("ready") is not False,
        "syncing": library.get("syncing") is True,
        "last_synced": synced[:40] if isinstance(synced, str) else None,
        # An older Paprika integration doesn't report when it last synced.
        "reports_last_synced": "last_synced" in library,
    }


def status(connection):
    """Settings -> Paprika: recipe count, first sync done, syncing now, last synced (UTC ISO or None)."""
    response = _call(connection, "search_recipes", {"query": "", "limit": 1})
    total = response.get("total_matches")
    return _status(_library(response), total if type(total) is int else 0)


class SyncUnsupported(RecipesUnavailable):
    """The Paprika integration answers searches but has no sync_recipes action yet."""


def sync(connection):
    """Settings -> Paprika -> Sync now: ask the integration to check Paprika now. Returns status()."""
    try:
        response = _call(connection, "sync_recipes", {})
    except RecipesUnavailable:
        status(connection)  # raises RecipesUnavailable if Paprika isn't there at all
        raise SyncUnsupported("Update the Paprika integration in HACS to use Sync now.") from None
    forget_browse()
    library = _library(response)
    return _status(library, 0) if library else status(connection)
