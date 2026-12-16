"""Recipe page proxy: any signed-in household member (or kiosk) can read the open recipe.

Only the page's own changes pass through (Previous/Next and Done); the backend
token never reaches the page.
"""
import aiohttp
from aiohttp import web
from homeassistant.components.http import HomeAssistantView
from homeassistant.helpers.aiohttp_client import async_get_clientsession

BACKEND_PATH = "/api/settings/recipe"
MAX_LINES = 120
MAX_TEXT = 2000


def valid_change(body):
    if not isinstance(body, dict):
        return False
    if body.get("action") == "close":
        return set(body) == {"action"}
    return (body.get("action") == "step" and set(body) == {"action", "step"}
            and type(body["step"]) is int and -1 <= body["step"] <= 500)


def _text(value, limit=MAX_TEXT):
    return value[:limit] if isinstance(value, str) else ""


def _lines(value):
    return [line[:MAX_TEXT] for line in value[:MAX_LINES] if isinstance(line, str)] if isinstance(value, list) else []


def tidy(payload):
    """The page's state with only the fields it shows, or None when it isn't the expected shape."""
    if not isinstance(payload, dict) or type(payload.get("step")) is not int:
        return None
    recipe = payload.get("recipe")
    tidy_recipe = None
    if isinstance(recipe, dict) and isinstance(recipe.get("name"), str):
        tidy_recipe = {
            "name": _text(recipe["name"], 200),
            "categories": [_text(name, 60) for name in recipe.get("categories") or [] if isinstance(name, str)][:10],
            "servings": _text(recipe.get("servings"), 80),
            "prep_time": _text(recipe.get("prep_time"), 60),
            "cook_time": _text(recipe.get("cook_time"), 60),
            "total_time": _text(recipe.get("total_time"), 60),
            "total_minutes": recipe.get("total_minutes") if type(recipe.get("total_minutes")) is int else None,
            "source": _text(recipe.get("source"), 120),
            "description": _text(recipe.get("description")),
            "notes": _text(recipe.get("notes")),
            "ingredients": _lines(recipe.get("ingredients")),
            "directions": _lines(recipe.get("directions")),
        }
    return {"recipe": tidy_recipe, "step": payload["step"], "room": _text(payload.get("room"), 80),
            "updated": payload.get("updated") if isinstance(payload.get("updated"), (int, float)) else 0}


def _entry(request):
    entries = request.app["hass"].config_entries.async_entries("declan_two")
    return entries[0] if len(entries) == 1 else None


async def call_backend(hass, entry, change=None):
    """(status, page state or None) from Declan; status 502 when he can't be reached."""
    session = async_get_clientsession(hass)
    url = entry.data["url"].rstrip("/") + BACKEND_PATH
    headers = {"Authorization": f"Bearer {entry.data['token']}"}
    try:
        request = (session.post(url, json=change, headers=headers, allow_redirects=False,
                                timeout=aiohttp.ClientTimeout(total=10))
                   if change is not None else
                   session.get(url, headers=headers, allow_redirects=False, timeout=aiohttp.ClientTimeout(total=10)))
        async with request as response:
            payload = await response.json(content_type=None)
            status = response.status
    except (aiohttp.ClientError, TimeoutError, ValueError):
        return 502, None
    page = tidy(payload)
    if page is not None:
        return status, page
    error = payload.get("error") if isinstance(payload, dict) else None
    return (status if status != 200 else 502), ({"error": error[:200]} if isinstance(error, str) else None)


class DeclanRecipeView(HomeAssistantView):
    url = "/api/declan_two/recipe"
    name = "api:declan_two:recipe"
    requires_auth = True

    async def get(self, request):
        entry = _entry(request)
        if entry is None:
            return web.json_response({"error": "Declan isn't set up in Home Assistant."}, status=503)
        status, payload = await call_backend(request.app["hass"], entry)
        return web.json_response(payload or {"error": "Can't reach Declan."}, status=status,
                                 headers={"Cache-Control": "no-store"})

    async def post(self, request):
        entry = _entry(request)
        if entry is None:
            return web.json_response({"error": "Declan isn't set up in Home Assistant."}, status=503)
        try:
            body = await request.json()
        except ValueError:
            body = None
        if not valid_change(body):
            return web.json_response({"error": "Send one recipe page change."}, status=400)
        status, payload = await call_backend(request.app["hass"], entry, body)
        return web.json_response(payload or {"error": "Can't reach Declan."}, status=status,
                                 headers={"Cache-Control": "no-store"})
