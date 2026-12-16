"""Admin-only proxy for Settings -> Household -> iCloud calendars. The password goes one way only.

The app-specific password is sent to Declan when it's saved and never comes back:
the backend only says whether one is saved.
"""
import re

import aiohttp
from aiohttp import web
from homeassistant.components.http import HomeAssistantView
from homeassistant.helpers.aiohttp_client import async_get_clientsession

BACKEND_PATH = "/api/settings/icloud"
_APPLE_ID = re.compile(r"[^@\s]{1,64}@[^@\s]{1,190}\.[A-Za-z]{2,24}")
_PASSWORD = re.compile(r"[A-Za-z]{4}-?[A-Za-z]{4}-?[A-Za-z]{4}-?[A-Za-z]{4}")
_ID = re.compile(r"icloud\.[a-z0-9_]{1,60}")


def valid_save(body):
    """{"save": {"apple_id"?, "password"?, "chosen"?}} or {"save": {"forget": true}}."""
    save = body.get("save") if isinstance(body, dict) and set(body) == {"save"} else None
    if not isinstance(save, dict) or not save:
        return False
    if save == {"forget": True}:
        return True
    return (set(save) <= {"apple_id", "password", "chosen"}
            and ("apple_id" not in save or (isinstance(save["apple_id"], str) and bool(_APPLE_ID.fullmatch(save["apple_id"]))))
            and ("password" not in save or (isinstance(save["password"], str) and bool(_PASSWORD.fullmatch(save["password"]))))
            and ("chosen" not in save or (isinstance(save["chosen"], list) and len(save["chosen"]) <= 50
                                          and all(isinstance(item, str) and _ID.fullmatch(item) for item in save["chosen"]))))


def tidy(listing):
    """The listing without anything unexpected; never a password."""
    if not isinstance(listing, dict):
        return None
    rows: list = listing["calendars"] if isinstance(listing.get("calendars"), list) else []
    return {
        "apple_id": listing.get("apple_id") if isinstance(listing.get("apple_id"), str) else "",
        "password_saved": listing.get("password_saved") is True,
        "calendars": [{"id": row["id"], "name": str(row.get("name") or "")[:60], "chosen": row.get("chosen") is True}
                      for row in rows[:50] if isinstance(row, dict) and isinstance(row.get("id"), str)
                      and _ID.fullmatch(row["id"])],
        "last_error": str(listing.get("last_error") or "")[:200],
        "last_ok": listing.get("last_ok") if isinstance(listing.get("last_ok"), str) else None,
    }


class DeclanICloudView(HomeAssistantView):
    url = "/api/declan_two/icloud"
    name = "api:declan_two:icloud"
    requires_auth = True

    async def get(self, request):
        return await self._relay(request)

    async def post(self, request):
        try:
            body = await request.json()
        except (ValueError, TypeError):
            body = None
        if not valid_save(body):
            return web.json_response({"error": "Enter your Apple ID email and an app-specific password "
                                               "(xxxx-xxxx-xxxx-xxxx)."}, status=400)
        return await self._relay(request, body)

    async def _relay(self, request, body=None):
        user = request.get("hass_user")
        if user is None or not user.is_admin:
            return web.json_response({"error": "Admin required"}, status=403)
        entries = request.app["hass"].config_entries.async_entries("declan_two")
        if len(entries) != 1:
            return web.json_response({"error": "Not configured"}, status=503)
        entry = entries[0]
        session = async_get_clientsession(request.app["hass"])
        url = entry.data["url"].rstrip("/") + BACKEND_PATH
        kwargs = {"headers": {"Authorization": f"Bearer {entry.data['token']}"},
                  # Signing in asks iCloud three things in a row.
                  "timeout": aiohttp.ClientTimeout(total=45), "allow_redirects": False}
        try:
            async with (session.get(url, **kwargs) if body is None else session.post(url, json=body, **kwargs)) as response:
                data = await response.json(content_type=None)
                status = response.status
        except (aiohttp.ClientError, TimeoutError, ValueError):
            return web.json_response({"error": "Can't reach Declan."}, status=502)
        listing = tidy(data)
        problem = data.get("error") if isinstance(data, dict) else None
        if status == 200 and listing is not None:
            return web.json_response(listing, headers={"Cache-Control": "no-store"})
        reply = {"error": problem[:300] if isinstance(problem, str) else "Declan couldn't save that."}
        if status == 409 and listing is not None:
            reply["listing"] = listing
        return web.json_response(reply, status=400 if status in (400, 409) else 502)
