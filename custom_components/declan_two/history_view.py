"""Admin-only read-only conversation history proxy for the native HA panel."""
import logging

import aiohttp
from aiohttp import web
from homeassistant.components.http import HomeAssistantView
from homeassistant.helpers.aiohttp_client import async_get_clientsession

_LOGGER = logging.getLogger(__name__)


class DeclanHistoryView(HomeAssistantView):
    url = "/api/declan_two/history"
    name = "api:declan_two:history"
    requires_auth = True

    async def get(self, request):
        user = request.get("hass_user")
        if user is None or not user.is_admin:
            return web.json_response({"status": "forbidden"}, status=403)
        hass = request.app["hass"]
        entries = hass.config_entries.async_entries("declan_two")
        if len(entries) != 1:
            return web.json_response({"status": "not_configured"}, status=503)
        if request.query.get("quality") == "1":
            return await self._quality(hass, entries[0])
        before = request.query.get("before")
        if before is not None and (not before.isascii() or not before.isdecimal()
                                   or not 0 < int(before) < 2**63):
            return web.json_response({"status": "invalid_cursor"}, status=400)
        entry = entries[0]
        path = "/api/history" + (f"?before={before}" if before else "")
        try:
            async with async_get_clientsession(hass).get(
                entry.data["url"] + path,
                headers={"Authorization": f"Bearer {entry.data['token']}"},
                timeout=aiohttp.ClientTimeout(total=8),
                allow_redirects=False,
            ) as response:
                if response.status != 200:
                    return web.json_response({"status": "backend_unavailable"}, status=502)
                payload = await response.json(content_type="application/json")
                if not isinstance(payload, dict) or not isinstance(payload.get("turns"), list):
                    raise ValueError("Invalid history payload")
                # Return only display fields. Never pass learning, metadata or credentials.
                turns = []
                for item in payload["turns"][:50]:
                    if not isinstance(item, dict):
                        continue
                    turns.append({
                        "id": item.get("id") if type(item.get("id")) is int else None,
                        "created_at": str(item.get("created_at") or "")[:50],
                        # Who spoke, when Ground Control Voice Match recognised them.
                        "speaker": str((item.get("speaker_match") or {}).get("name") or "")[:40],
                        "message": str(item.get("message") or "")[:1000],
                        "reply": str(item.get("reply") or "")[:4000],
                        "source": str(item.get("source") or "")[:50],
                        "teachable": item.get("teachable") is True,
                        "action_results": [{
                            "entity_id": str(step.get("entity_id") or "")[:120],
                            "action": str(step.get("action") or "")[:80],
                            "status": str(step.get("status") or "")[:60],
                            "detail": str(step.get("detail") or "")[:240],
                            "ai_generated": step.get("ai_generated") is True,
                        } for step in (item.get("action_results") or [])[:8]
                            if isinstance(step, dict)],
                    })
                next_cursor = payload.get("next")
                return web.json_response({
                    "turns": turns,
                    "next": next_cursor if type(next_cursor) is int and next_cursor > 0 else None,
                }, headers={"Cache-Control": "no-store"})
        except (aiohttp.ClientError, TimeoutError, ValueError, TypeError):
            _LOGGER.debug("Declan history proxy request failed")
            return web.json_response({"status": "backend_unavailable"}, status=502)

    async def _quality(self, hass, entry):
        """VOI-12 summary: counts, rates and phrases only; never raw turns."""
        def number(value, *, ratio=False):
            if type(value) not in (int, float) or value != value or value < 0:
                return None
            return min(float(value), 1.0) if ratio else int(value)
        try:
            async with async_get_clientsession(hass).get(
                entry.data["url"] + "/api/history/quality",
                headers={"Authorization": f"Bearer {entry.data['token']}"},
                timeout=aiohttp.ClientTimeout(total=8),
                allow_redirects=False,
            ) as response:
                if response.status != 200:
                    return web.json_response({"status": "backend_unavailable"}, status=502)
                payload = await response.json(content_type="application/json")
                if (not isinstance(payload, dict) or not isinstance(payload.get("weeks"), list)
                        or not isinstance(payload.get("voice_match"), dict)):
                    raise ValueError("Invalid quality payload")
                weeks = [{"turns": number(item.get("turns")) or 0,
                          "not_understood": number(item.get("not_understood")) or 0,
                          "rate": number(item.get("rate"), ratio=True)}
                         for item in payload["weeks"][:5] if isinstance(item, dict)]
                phrases = [{"phrase": str(item.get("phrase") or "")[:120],
                            "count": number(item.get("count")) or 0,
                            "learned": item.get("learned") is True}
                           for item in (payload.get("top_not_understood") or [])[:10] if isinstance(item, dict)]
                voice_match = payload["voice_match"]
                raw_conversation = payload.get("conversation")
                conversation = None
                if isinstance(raw_conversation, dict):
                    conversation = {key: number(raw_conversation.get(key)) or 0
                                    for key in ("turns", "act", "ask", "answer", "failed",
                                                "general_questions", "spent_micro_usd")}
                    conversation["median_ms"] = number(raw_conversation.get("median_ms"))
                raw_trivia = payload.get("trivia")
                trivia = ({key: number(raw_trivia.get(key)) or 0 for key in ("spent_micro_usd", "budget_micro_usd")}
                          if isinstance(raw_trivia, dict) else None)
                return web.json_response({
                    "conversation": conversation,
                    "trivia": trivia,
                    "weeks": weeks,
                    "top_not_understood": phrases,
                    "voice_match": {
                        "satellite_requests": number(voice_match.get("satellite_requests")) or 0,
                        "recognised": number(voice_match.get("recognised")) or 0,
                    },
                }, headers={"Cache-Control": "no-store"})
        except (aiohttp.ClientError, TimeoutError, ValueError, TypeError, AttributeError):
            return web.json_response({"status": "backend_unavailable"}, status=502)
