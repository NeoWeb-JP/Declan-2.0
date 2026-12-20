"""/api/settings/recipe: the recipe open on a kiosk, for the Recipe page.

GET returns {"recipe": {...} or null, "step": -1.., "room": "Kitchen", "updated": seconds, "opened": seconds}.
POST takes {"action": "step", "step": n} (the page's Previous and Next buttons)
or {"action": "close"} (Done: the recipe closes and the kiosk goes back to its dashboard).

The page's recipe browser also POSTs here:
- {"action": "browse"} (add "fresh": true to skip the 2-minute cache): every recipe,
  {"recipes": [...], "total", "complete", "ready", "screens": [{"satellite", "area"}] (one per kiosk),
  "unavailable": [{"area", "reason"}] (rooms whose satellite can't show the Recipe page, and why)}.
- {"action": "view", "uid"}: one recipe in full, {"preview": {...}}, without opening it.
- {"action": "cook", "uid", "screen": "" or a kiosk}: open it (and put it on that kiosk),
  returning the page state plus "shown": the kiosk's area, or "".
"""
import logging
import re

PATH = "/api/settings/recipe"
LOGGER = logging.getLogger(__name__)
_EMPTY = {"recipe": None, "step": -1, "room": "", "updated": 0, "opened": 0}


def handle_get(handler):
    from declan.turn import recipes
    try:
        handler.send_json(200, recipes.current() or _EMPTY)
    except (OSError, ValueError) as error:
        LOGGER.warning("Recipe page state unavailable (%s)", type(error).__name__)
        handler.send_json(503, {"error": "The recipe is unavailable."})


_UID = re.compile(r"[A-Za-z0-9-]{1,64}")
_SATELLITE = re.compile(r"(?:assist_satellite\.[a-z0-9_]{1,120})?")


def _valid(body):
    if not isinstance(body, dict):
        return False
    action = body.get("action")
    if action == "close":
        return set(body) == {"action"}
    if action == "browse":
        return set(body) <= {"action", "fresh"} and type(body.get("fresh", False)) is bool
    if action == "view":
        return set(body) == {"action", "uid"} and isinstance(body["uid"], str) and bool(_UID.fullmatch(body["uid"]))
    if action == "cook":
        return (set(body) == {"action", "uid", "screen"} and isinstance(body["uid"], str)
                and bool(_UID.fullmatch(body["uid"])) and isinstance(body["screen"], str)
                and bool(_SATELLITE.fullmatch(body["screen"])))
    return (action == "step" and set(body) == {"action", "step"}
            and type(body["step"]) is int and -1 <= body["step"] <= 500)


def _connection(connection):
    from declan.ha import welcome_home
    return connection or welcome_home.connection()


def _browse(handler, body, connection):
    from declan.ha import paprika, recipe_screen
    connection = _connection(connection)
    if body["action"] == "browse":
        found = paprika.browse(connection, fresh=body.get("fresh") is True)
        try:
            kiosks, missing = recipe_screen.listing(connection, fresh=body.get("fresh") is True)
            screens = [{"satellite": screen.satellite, "area": screen.area} for screen in kiosks]
            unavailable = [{"area": area, "reason": reason} for area, reason in missing]
        except (OSError, ValueError, TypeError, TimeoutError) as error:
            LOGGER.info("Recipe screens unavailable (%s)", type(error).__name__)
            screens, unavailable = [], []
        handler.send_json(200, {**found, "screens": screens, "unavailable": unavailable})
    elif body["action"] == "view":
        handler.send_json(200, {"preview": paprika.get(connection, body["uid"])})
    else:
        from declan.turn import recipes
        page, shown = recipes.open_from_page(body["uid"], body["screen"], connection=connection)
        handler.send_json(200, {**(page or _EMPTY), "shown": shown})


def handle_post(handler, body, *, connection=None):
    from declan.ha import paprika
    from declan.turn import recipes
    if not _valid(body):
        handler.send_json(400, {"error": "Send one recipe page change."})
        return
    if body["action"] in {"browse", "view", "cook"}:
        try:
            _browse(handler, body, connection)
        except paprika.RecipesUnavailable:
            handler.send_json(503, {"error": "Can't get to the recipes. Check the Paprika integration in Home "
                                             "Assistant has Recipe search on."})
        except ValueError as error:
            handler.send_json(400, {"error": str(error)[:200]})
        except (OSError, TypeError, TimeoutError) as error:
            LOGGER.warning("Recipe browser failed (%s)", type(error).__name__)
            handler.send_json(503, {"error": "The recipes are unavailable."})
        return
    try:
        if body["action"] == "step":
            handler.send_json(200, recipes.set_step(body["step"]) or _EMPTY)
            return
        satellite = recipes.close_latest()
    except (OSError, ValueError) as error:
        LOGGER.warning("Recipe page change failed (%s)", type(error).__name__)
        handler.send_json(503, {"error": "The recipe is unavailable."})
        return
    if satellite:
        _back_to_dashboard(satellite, connection)
    handler.send_json(200, _EMPTY)


def _back_to_dashboard(satellite, connection):
    from declan.ha import recipe_screen, welcome_home
    try:
        connection = connection or welcome_home.connection()
        if connection is None:
            return
        screen = next((found for found in recipe_screen.screens(connection) if found.satellite == satellite), None)
        if screen is not None:
            recipe_screen.close(connection, screen)
    except (OSError, ValueError, TypeError, TimeoutError) as error:
        LOGGER.info("Couldn't send %s back to its dashboard (%s)", satellite, type(error).__name__)
