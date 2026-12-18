"""Admin-only proxy for the manual tests on the Updates page. Never exposes the backend token."""
import aiohttp
from aiohttp import web
from homeassistant.components.http import HomeAssistantView
from homeassistant.helpers.aiohttp_client import async_get_clientsession

RESULTS = frozenset({"pass", "fail", "skipped"})


def valid_change(body):
    if not isinstance(body, dict):
        return False
    if set(body) == {"clear"}:
        return body["clear"] is True
    return (set(body) == {"test", "result", "note"}
            and isinstance(body["test"], str) and 0 < len(body["test"]) <= 60
            and (body["result"] is None or isinstance(body["result"], str) and body["result"] in RESULTS)
            and isinstance(body["note"], str) and len(body["note"]) <= 500)


def valid_listing(payload):
    return (isinstance(payload, dict) and isinstance(payload.get("version"), str)
            and isinstance(payload.get("groups"), list)
            and isinstance(payload.get("results"), dict) and isinstance(payload.get("earlier"), dict))


class DeclanManualTestsView(HomeAssistantView):
    url = "/api/declan_two/manual-tests"
    name = "api:declan_two:manual-tests"
    requires_auth = True

    async def get(self, request):
        return await self._relay(request)

    async def post(self, request):
        if (request.content_type != "application/json" or request.content_length is None
                or not 0 < request.content_length <= 4096):
            return web.json_response({"error": "Invalid content"}, status=400)
        try:
            body = await request.json()
        except (ValueError, TypeError):
            return web.json_response({"error": "Invalid JSON"}, status=400)
        if not valid_change(body):
            return web.json_response({"error": "Send one test result."}, status=400)
        return await self._relay(request, body)

    async def _relay(self, request, body=None):
        user = request.get("hass_user")
        if user is None or not user.is_admin:
            return web.json_response({"error": "Admin required"}, status=403)
        hass = request.app["hass"]
        entries = hass.config_entries.async_entries("declan_two")
        if len(entries) != 1:
            return web.json_response({"error": "Not configured"}, status=503)
        entry = entries[0]
        try:
            session = async_get_clientsession(hass)
            url = entry.data["url"].rstrip("/") + "/api/settings/manual-tests"
            kwargs = {"headers": {"Authorization": f"Bearer {entry.data['token']}"},
                      "timeout": aiohttp.ClientTimeout(total=10), "allow_redirects": False}
            async with (session.get(url, **kwargs) if body is None else session.post(url, json=body, **kwargs)) as response:
                if response.status != 200:
                    # An older backend doesn't know the route: 403 or 404.
                    known = response.status in {400, 403, 404}
                    return web.json_response({"error": "Backend refused" if known else "Backend unavailable"},
                                             status=response.status if known else 502)
                data = await response.json(content_type="application/json")
                if not valid_listing(data):
                    raise ValueError("Invalid response")
                return web.json_response({key: data[key] for key in ("version", "groups", "results", "earlier")},
                                         headers={"Cache-Control": "no-store"})
        except (aiohttp.ClientError, TimeoutError, ValueError, KeyError, TypeError, AttributeError):
            return web.json_response({"error": "Backend unavailable"}, status=502)
