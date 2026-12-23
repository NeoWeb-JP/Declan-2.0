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
import time
from datetime import datetime, timedelta
from datetime import time as day_time
from time import monotonic

from declan.ha import ha_reads

LOGGER = logging.getLogger(__name__)
TIMEOUT = 8
MAX_RESULTS = 50          # the most paprika.search_recipes returns at a time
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


def search(connection, *, query="", ingredients=(), max_minutes=None, favourites=False, min_rating=0, limit=5):
    """(matching recipe summaries, total matches, library ready) from paprika.search_recipes."""
    data = {"query": query[:200], "limit": max(1, min(int(limit), MAX_RESULTS))}
    if ingredients:
        data["ingredients"] = [item[:60] for item in ingredients][:6]
    if max_minutes:
        data["max_total_minutes"] = int(max_minutes)
    if favourites:
        data["favourites_only"] = True
    if min_rating:
        data["min_rating"] = int(min_rating)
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


# --- Settings -> Paprika -> Find duplicates ------------------------------------

DUPLICATE_GROUPS = 200    # groups sent to the page at most
GROUP_SIZE = 10           # recipes listed per group at most
# A copy's suffix: "(copy)", "(2)", "- Copy", "copy 2", or a lone " 2" to " 9" ("Chicken 65" keeps its 65).
_COPY = re.compile(r"\s*(?:\((?:copy|duplicate|\d{1,2})\)|-?\s*copy(?:\s+\d{1,2})?|\s[2-9])\s*$", re.IGNORECASE)
_WORD = re.compile(r"[^\w]+")


def _plain(text):
    """Lower case, accents and punctuation gone, single spaces: "Crème Brûlée!" -> "creme brulee"."""
    import unicodedata
    text = unicodedata.normalize("NFKD", text.casefold())
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return " ".join(_WORD.sub(" ", text).split())


def duplicate_name(name):
    """The name two copies of a recipe share: "Banana Bread (copy)", "banana bread 2" -> "banana bread"."""
    name = name.strip()
    while True:
        trimmed = _COPY.sub("", name)
        if trimmed == name or not trimmed.strip():
            break
        name = trimmed
    return _plain(name)


def _same_ingredients(row):
    """The ingredient list as one key, or None when there are too few lines to be sure."""
    lines = [_plain(line) for line in row.get("ingredients", "").split(" · ")]
    lines = sorted(line for line in lines if line)
    return "|".join(lines) if len(lines) >= 3 else None


def _keep_order(row):
    """Best copy first: favourite, then rating, photo, most ingredients, then name for a steady order."""
    return (not row["favourite"], -row["rating"], row["photo"] is None,
            -len(row.get("ingredients", "")), row["name"].casefold(), row["uid"])


def _group(rows, match):
    rows = sorted(rows, key=_keep_order)[:GROUP_SIZE]
    return {"match": match, "recipes": [
        {"uid": row["uid"], "name": row["name"], "rating": row["rating"], "favourite": row["favourite"],
         "categories": row["categories"][:5], "total_time": row["total_time"] or (
             f"{row['total_minutes']} min" if row["total_minutes"] else ""),
         "ingredients": len([line for line in row.get("ingredients", "").split(" · ") if line.strip()]),
         "keep": index == 0}
        for index, row in enumerate(rows)]}


def find_duplicates(rows):
    """Groups of recipes that look like copies of each other.

    "name": the same name once case, accents, punctuation and a trailing "(copy)"
    or number are ignored. These are almost always real duplicates.
    "ingredients": different names but the same ingredient lines (three or more).
    Only a best guess, so the page doesn't tick these for the bin.
    The first recipe in each group is the one to keep (see _keep_order).
    """
    by_name: dict = {}
    for row in rows:
        key = duplicate_name(row["name"])
        if key:
            by_name.setdefault(key, []).append(row)
    groups = [_group(found, "name") for found in by_name.values() if len(found) > 1]
    grouped = {recipe["uid"] for group in groups for recipe in group["recipes"]}
    by_ingredients: dict = {}
    for row in rows:
        key = _same_ingredients(row) if row["uid"] not in grouped else None
        if key:
            by_ingredients.setdefault(key, []).append(row)
    groups += [_group(found, "ingredients") for found in by_ingredients.values() if len(found) > 1]
    groups.sort(key=lambda group: (group["match"] != "name", group["recipes"][0]["name"].casefold()))
    return groups[:DUPLICATE_GROUPS]


def duplicates(connection):
    """Settings -> Paprika -> Find duplicates: {"groups", "checked", "complete", "ready"}.

    Reads every recipe fresh (a recipe binned a minute ago must not come back).
    "complete" is False when the Paprika integration couldn't list every recipe,
    and "ready" False while it's still reading the recipe book for the first time.
    """
    found = browse(connection, fresh=True)
    return {"groups": find_duplicates(found["recipes"]), "checked": len(found["recipes"]),
            "complete": found["complete"], "ready": found["ready"]}


class TrashUnsupported(RecipesUnavailable):
    """Home Assistant refused paprika.trash_recipe: usually an integration from before it existed."""


def trash(connection, uid):
    """Move one recipe to Paprika's trash (restorable in the Paprika app). Returns its name.

    Needs the Paprika integration's paprika.trash_recipe action. Home Assistant answers
    400 both for an unknown action and for a recipe it no longer has, so that error
    asks for an update or a sync; anything else is Paprika or Home Assistant not answering.
    """
    if not isinstance(uid, str) or not _UID.fullmatch(uid):
        raise RecipesUnavailable("That isn't a recipe ID.")
    try:
        response = _call(connection, "trash_recipe", {"uid": uid})
    except RecipesUnavailable as error:
        if "returned 400" in str(error):
            raise TrashUnsupported("Home Assistant wouldn't bin it. Update the Paprika integration in HACS, "
                                   "or Sync now if it's already gone.") from None
        raise
    forget_browse()
    trashed = response.get("trashed") if isinstance(response.get("trashed"), dict) else {}
    name = trashed.get("name")
    return name.strip()[:200] if isinstance(name, str) and name.strip() else ""


# --- binning a batch in the background -----------------------------------------
# Paprika stops taking saves after about five in a row (seen 17 Dec 2026: the sixth
# fails), then takes them again a little later. So one press queues every ticked
# recipe and this works through them: a pause between recipes, and after a refusal
# a longer wait before trying the same recipe again.

BIN_PAUSE = 3                          # seconds between recipes
BIN_WAITS = (30, 60, 120, 180, 300)    # after Paprika refuses, before the same recipe again
BIN_MAX = 200                          # recipes queued at once
_GONE_IN_A_ROW = 3                     # 400s in a row: the action is missing, not just one recipe
_BIN_LOCK = threading.Lock()
_BIN: dict = {"queue": [], "binned": [], "skipped": [], "waiting_until": 0.0, "problem": "", "running": False}
_sleep = time.sleep


def _start(target, *args):
    threading.Thread(target=target, args=args, name=f"paprika-{target.__name__}", daemon=True).start()


def bin_status():
    """{"running", "left", "binned" (uids), "skipped" (uids), "waiting" (seconds), "problem"}."""
    with _BIN_LOCK:
        return {"running": _BIN["running"], "left": len(_BIN["queue"]), "binned": list(_BIN["binned"][-BIN_MAX:]),
                "skipped": list(_BIN["skipped"][-BIN_MAX:]),
                "waiting": max(0, round(_BIN["waiting_until"] - monotonic())), "problem": _BIN["problem"]}


def bin_many(connection, uids):
    """Queue recipes for Paprika's trash and start working through them. Returns bin_status()."""
    uids = [uid for uid in uids if isinstance(uid, str) and _UID.fullmatch(uid)]
    with _BIN_LOCK:
        if not _BIN["running"]:
            _BIN.update(binned=[], skipped=[], problem="", waiting_until=0.0)
        for uid in uids:
            if uid not in _BIN["queue"] and len(_BIN["queue"]) < BIN_MAX:
                _BIN["queue"].append(uid)
        start = bool(_BIN["queue"]) and not _BIN["running"]
        if start:
            _BIN["running"] = True
    if start:
        _start(run_bins, connection)
    return bin_status()


def _wait(seconds):
    with _BIN_LOCK:
        _BIN["waiting_until"] = monotonic() + seconds
    _sleep(seconds)
    with _BIN_LOCK:
        _BIN["waiting_until"] = 0.0


def run_bins(connection):
    """Bin every queued recipe, one at a time, waiting out Paprika's limit."""
    gone, refusals = 0, 0
    try:
        while True:
            with _BIN_LOCK:
                if not _BIN["queue"]:
                    break
                uid = _BIN["queue"][0]
            try:
                trash(connection, uid)
            except TrashUnsupported as error:
                gone += 1
                with _BIN_LOCK:
                    _BIN["queue"].pop(0)
                    _BIN["skipped"].append(uid)
                    if gone >= _GONE_IN_A_ROW:
                        _BIN["skipped"] += _BIN["queue"]
                        _BIN["queue"].clear()
                        _BIN["problem"] = str(error)
                continue
            except (RecipesUnavailable, OSError, ValueError, TypeError, TimeoutError) as error:
                if refusals >= len(BIN_WAITS):
                    LOGGER.warning("Paprika still refusing to bin recipes (%s); giving up", error)
                    with _BIN_LOCK:
                        _BIN["skipped"] += _BIN["queue"]
                        _BIN["queue"].clear()
                        _BIN["problem"] = "Paprika kept refusing. Try the rest again later."
                    break
                LOGGER.info("Paprika refused a bin (%s); waiting %ss", error, BIN_WAITS[refusals])
                _wait(BIN_WAITS[refusals])
                refusals += 1
                continue
            gone, refusals = 0, 0
            with _BIN_LOCK:
                _BIN["queue"].pop(0)
                _BIN["binned"].append(uid)
                more = bool(_BIN["queue"])
            if more:
                _wait(BIN_PAUSE)
    finally:
        with _BIN_LOCK:
            _BIN["running"] = False
            _BIN["waiting_until"] = 0.0
        forget_duplicate_count()


# --- the duplicate count in Settings -> Paprika ------------------------------------
# Worked out again whenever Paprika has synced since the last count, in the background
# so the Settings page doesn't wait for every recipe to be read.

_COUNT_LOCK = threading.Lock()
_COUNT: dict = {"key": None, "copies": None, "maybe": None, "running": False}


def count_duplicates(rows):
    """(spare same-name copies, recipes in same-ingredient maybes beyond the first of each)."""
    groups = find_duplicates(rows)
    copies = sum(len(group["recipes"]) - 1 for group in groups if group["match"] == "name")
    maybe = sum(len(group["recipes"]) - 1 for group in groups if group["match"] == "ingredients")
    return copies, maybe


def _count(connection, key):
    try:
        copies, maybe = count_duplicates(browse(connection, fresh=True)["recipes"])
    except (RecipesUnavailable, OSError, ValueError, TypeError, TimeoutError) as error:
        LOGGER.info("Couldn't count duplicate recipes (%s)", type(error).__name__)
        copies = maybe = None
        key = None
    with _COUNT_LOCK:
        _COUNT.update(key=key, copies=copies, maybe=maybe, running=False)


def forget_duplicate_count():
    with _COUNT_LOCK:
        _COUNT["key"] = None


def with_duplicates(connection, info):
    """The status with "duplicates" and "maybe_duplicates" (None until counted) and "counting".

    Counted again after each sync (last synced or the recipe count moved) or a bin.
    """
    if not isinstance(info, dict):
        return info
    key = (info.get("last_synced"), info.get("recipes"))
    with _COUNT_LOCK:
        fresh = _COUNT["key"] == key and _COUNT["copies"] is not None
        start = not fresh and not _COUNT["running"] and info.get("ready") is not False and not info.get("syncing")
        if start:
            _COUNT["running"] = True
        reply = {**info, "duplicates": _COUNT["copies"], "maybe_duplicates": _COUNT["maybe"],
                 "counting": start or _COUNT["running"]}
    if start:
        _start(_count, connection, key)
    return reply
