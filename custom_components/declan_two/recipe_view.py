"""Recipe page proxy: any signed-in household member (or kiosk) can read the open recipe.

Only the page's own changes pass through (Previous/Next and Done, and the recipe
browser's browse, view and cook); the backend token never reaches the page.
"""
import re

import aiohttp
from aiohttp import web
from homeassistant.components.http import HomeAssistantView
from homeassistant.helpers.aiohttp_client import async_get_clientsession

BACKEND_PATH = "/api/settings/recipe"
MAX_LINES = 120
MAX_TEXT = 2000
MAX_BROWSE = 3000
_UID = re.compile(r"[A-Za-z0-9-]{1,64}")
_PHOTO = re.compile(r"/api/paprika/photo/[A-Za-z0-9]{1,64}/[A-Za-z0-9-]{1,64}\?authSig=[A-Za-z0-9._-]{1,2000}")
_SATELLITE = re.compile(r"(?:assist_satellite\.[a-z0-9_]{1,120})?")


def valid_change(body):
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
    return (body.get("action") == "step" and set(body) == {"action", "step"}
            and type(body["step"]) is int and -1 <= body["step"] <= 500)


def _text(value, limit=MAX_TEXT):
    return value[:limit] if isinstance(value, str) else ""


def _photo(value):
    """Only the Paprika integration's own signed photo link on this Home Assistant, else None."""
    return value if isinstance(value, str) and _PHOTO.fullmatch(value) else None


def _lines(value):
    return [line[:MAX_TEXT] for line in value[:MAX_LINES] if isinstance(line, str)] if isinstance(value, list) else []


def tidy_recipe(recipe):
    """A recipe with only the fields the page shows, or None."""
    if not (isinstance(recipe, dict) and isinstance(recipe.get("name"), str)):
        return None
    return {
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
            "photo": _photo(recipe.get("photo")),
        }


def tidy(payload):
    """The page's state with only the fields it shows, or None when it isn't the expected shape."""
    if not isinstance(payload, dict) or type(payload.get("step")) is not int:
        return None
    page = {"recipe": tidy_recipe(payload.get("recipe")), "step": payload["step"],
            "room": _text(payload.get("room"), 80),
            "updated": payload.get("updated") if isinstance(payload.get("updated"), (int, float)) else 0,
            "opened": payload.get("opened") if isinstance(payload.get("opened"), (int, float)) else 0}
    if isinstance(payload.get("shown"), str):
        page["shown"] = _text(payload["shown"], 80)
    return page


def tidy_browse(payload):
    """The recipe browser's list, or None when it isn't the expected shape."""
    if not isinstance(payload, dict) or not isinstance(payload.get("recipes"), list):
        return None
    rows = []
    for row in payload["recipes"][:MAX_BROWSE]:
        if not (isinstance(row, dict) and isinstance(row.get("uid"), str) and _UID.fullmatch(row["uid"])
                and isinstance(row.get("name"), str) and row["name"].strip()):
            continue
        minutes = row.get("total_minutes")
        rating = row.get("rating")
        rows.append({
            "uid": row["uid"], "name": _text(row["name"], 200),
            "categories": [_text(name, 60) for name in row.get("categories") or [] if isinstance(name, str)][:10],
            "rating": rating if type(rating) is int and 0 <= rating <= 5 else 0,
            "favourite": row.get("favourite") is True,
            "total_minutes": minutes if type(minutes) is int and minutes > 0 else None,
            "total_time": _text(row.get("total_time"), 60),
            "ingredients": _text(row.get("ingredients"), 1200),
            "photo": _photo(row.get("photo")),
        })
    screens = [{"satellite": screen["satellite"], "area": _text(screen.get("area"), 80)}
               for screen in payload.get("screens") or [] if isinstance(screen, dict)
               and isinstance(screen.get("satellite"), str) and _SATELLITE.fullmatch(screen["satellite"])
               and screen["satellite"]][:20]
    unavailable = [{"area": _text(row.get("area"), 80), "reason": _text(row.get("reason"), 200)}
                   for row in payload.get("unavailable") or [] if isinstance(row, dict)
                   and isinstance(row.get("area"), str) and isinstance(row.get("reason"), str)][:20]
    total = payload.get("total")
    return {"recipes": rows, "unavailable": unavailable, "total": total if type(total) is int and total >= 0 else len(rows),
            "complete": payload.get("complete") is not False, "ready": payload.get("ready") is not False,
            "screens": screens}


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
    action = change.get("action") if isinstance(change, dict) else None
    if action == "browse":
        page = tidy_browse(payload)
    elif action == "view":
        preview = tidy_recipe(payload.get("preview")) if isinstance(payload, dict) else None
        page = {"preview": preview} if preview is not None else None
    else:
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
