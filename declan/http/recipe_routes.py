"""/api/settings/recipe: the recipe open on a kiosk, for the Recipe page.

GET returns {"recipe": {...} or null, "step": -1.., "room": "Kitchen", "updated": seconds}.
POST takes {"action": "step", "step": n} (the page's Previous and Next buttons)
or {"action": "close"} (Done: the recipe closes and the kiosk goes back to its dashboard).
"""
import logging

PATH = "/api/settings/recipe"
LOGGER = logging.getLogger(__name__)
_EMPTY = {"recipe": None, "step": -1, "room": "", "updated": 0}


def handle_get(handler):
    from declan.turn import recipes
    try:
        handler.send_json(200, recipes.current() or _EMPTY)
    except (OSError, ValueError) as error:
        LOGGER.warning("Recipe page state unavailable (%s)", type(error).__name__)
        handler.send_json(503, {"error": "The recipe is unavailable."})


def _valid(body):
    if not isinstance(body, dict):
        return False
    if body.get("action") == "close":
        return set(body) == {"action"}
    return (body.get("action") == "step" and set(body) == {"action", "step"}
            and type(body["step"]) is int and -1 <= body["step"] <= 500)


def handle_post(handler, body, *, connection=None):
    from declan.turn import recipes
    if not _valid(body):
        handler.send_json(400, {"error": "Send one recipe page change."})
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
