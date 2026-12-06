"""Admin-only read-only conversation history proxy for the native HA panel."""
import logging
import re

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
        recording_ids = request.query.get("recording_ids")
        if recording_ids is not None:
            identifiers = recording_ids.split(",")
            if (not 1 <= len(identifiers) <= 100 or any(
                not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", value) for value in identifiers
            )):
                return web.json_response({"status": "invalid_recording_ids"}, status=400)
            entry = entries[0]
            try:
                async with async_get_clientsession(hass).get(
                    entry.data["url"] + "/api/history/recording-links?ids=" + recording_ids,
                    headers={"Authorization": f"Bearer {entry.data['token']}"},
                    timeout=aiohttp.ClientTimeout(total=8),
                    allow_redirects=False,
                ) as response:
                    if response.status != 200:
                        return web.json_response({"status": "backend_unavailable"}, status=502)
                    payload = await response.json(content_type="application/json")
                    links = payload.get("links") if isinstance(payload, dict) else None
                    if not isinstance(links, dict):
                        raise ValueError("Invalid recording links")
                    verified = {key: value for key, value in links.items()
                                if key in identifiers and type(value) is int and value > 0}
                    turns = payload.get("turns", {})
                    safe_turns = {str(value): {"reply": str(turns.get(str(value), {}).get("reply") or "")[:4000],
                                               "message": str(turns.get(str(value), {}).get("message") or "")[:1000]}
                                  for value in verified.values()}
                    return web.json_response({"links": verified, "turns": safe_turns}, headers={"Cache-Control": "no-store"})
            except (aiohttp.ClientError, TimeoutError, ValueError, TypeError):
                return web.json_response({"status": "backend_unavailable"}, status=502)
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
                        "recording_id": str((item.get("speaker_match") or {}).get("interaction_id") or "")[:80],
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
                        or not isinstance(payload.get("speaker"), dict)):
                    raise ValueError("Invalid quality payload")
                weeks = [{"turns": number(item.get("turns")) or 0,
                          "not_understood": number(item.get("not_understood")) or 0,
                          "rate": number(item.get("rate"), ratio=True)}
                         for item in payload["weeks"][:5] if isinstance(item, dict)]
                phrases = [{"phrase": str(item.get("phrase") or "")[:120],
                            "count": number(item.get("count")) or 0,
                            "learned": item.get("learned") is True}
                           for item in (payload.get("top_not_understood") or [])[:10] if isinstance(item, dict)]
                speaker = payload["speaker"]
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
                    "speaker": {
                        "threshold": number(speaker.get("threshold"), ratio=True),
                        "samples": number(speaker.get("samples")) or 0,
                        "median_confidence": number(speaker.get("median_confidence"), ratio=True),
                        "highest_confidence": number(speaker.get("highest_confidence"), ratio=True),
                        "recognised_share": number(speaker.get("recognised_share"), ratio=True),
                    },
                }, headers={"Cache-Control": "no-store"})
        except (aiohttp.ClientError, TimeoutError, ValueError, TypeError, AttributeError):
            return web.json_response({"status": "backend_unavailable"}, status=502)
