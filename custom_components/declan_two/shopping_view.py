"""Shopping page proxy: any signed-in household member can read and change Declan's shopping list.

Unlike the settings views this isn't admin-only, so Edd (or anyone with a Home
Assistant login) can use the list in the shop. Only list changes pass through;
the backend token never reaches the page. Items are tagged with the name of the
person who added them.
"""
import re

import aiohttp
from aiohttp import web
from homeassistant.components.http import HomeAssistantView
from homeassistant.helpers.aiohttp_client import async_get_clientsession

BACKEND_PATH = "/api/settings/shopping"
_ID = re.compile(r"[0-9a-f]{16}")
ACTIONS = {
    "add": {"names"}, "done": {"id", "done"}, "remove": {"id"},
    "rename": {"id", "name"}, "move": {"id", "aisle"}, "clear_done": set(),
    "edit": {"id", "name", "quantity"}, "add_aisle": {"aisle", "after"}, "remove_aisle": {"aisle"},
    "edit_aisle": {"aisle", "name", "after"},
}


def valid_change(body):
    """One list change from the page, in the shape the backend accepts (added_by is added here)."""
    if not isinstance(body, dict) or body.get("action") not in ACTIONS:
        return False
    # An edit names the category only when it changes.
    optional = {"aisle"} if body["action"] == "edit" else set()
    if set(body) - optional != {"action"} | ACTIONS[body["action"]]:
        return False
    if "quantity" in body and not (isinstance(body["quantity"], str) and len(body["quantity"]) <= 20):
        return False
    if "id" in body and not (isinstance(body["id"], str) and _ID.fullmatch(body["id"])):
        return False
    if "names" in body and not (isinstance(body["names"], list) and 0 < len(body["names"]) <= 20
                                and all(isinstance(name, str) and 0 < len(name) <= 80 for name in body["names"])):
        return False
    # "after" is the category a new one follows; empty means first.
    if "after" in body and not (isinstance(body["after"], str) and len(body["after"]) <= 80):
        return False
    if "done" in body and type(body["done"]) is not bool:
        return False
    return all(key not in body or (isinstance(body[key], str) and 0 < len(body[key]) <= 80) for key in ("name", "aisle"))


def valid_listing(payload):
    return (isinstance(payload, dict) and isinstance(payload.get("aisles"), list)
            and isinstance(payload.get("items"), list) and type(payload.get("revision")) is int
            and all(isinstance(item, dict) and isinstance(item.get("id"), str) and isinstance(item.get("name"), str)
                    and isinstance(item.get("aisle"), str) and type(item.get("done")) is bool
                    for item in payload["items"]))


def tidy_listing(payload):
    return {"aisles": [aisle for aisle in payload["aisles"] if isinstance(aisle, str)][:30],
            "revision": payload["revision"],
            "items": [{key: item.get(key) for key in ("id", "name", "aisle", "done", "added_by", "quantity")}
                      for item in payload["items"][:300]]}


def _entry(request):
    entries = request.app["hass"].config_entries.async_entries("declan_two")
    return entries[0] if len(entries) == 1 else None


async def call_backend(hass, entry, change=None):
    """(status, listing or None) from Declan; status 502 when he can't be reached."""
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
    if valid_listing(payload):
        return status, tidy_listing(payload)
    error = payload.get("error") if isinstance(payload, dict) else None
    return (status if status != 200 else 502), ({"error": error[:200]} if isinstance(error, str) else None)


class DeclanShoppingView(HomeAssistantView):
    url = "/api/declan_two/shopping"
    name = "api:declan_two:shopping"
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
            return web.json_response({"error": "Send one shopping list change."}, status=400)
        user = request.get("hass_user")
        if body["action"] == "add" and user is not None and isinstance(user.name, str):
            body = {**body, "added_by": user.name[:40]}
        status, payload = await call_backend(request.app["hass"], entry, body)
        hass = request.app["hass"]
        for callback in list(hass.data.get("declan_two", {}).get("shopping_changed", ())):
            callback()
        return web.json_response(payload or {"error": "Can't reach Declan."}, status=status,
                                 headers={"Cache-Control": "no-store"})
