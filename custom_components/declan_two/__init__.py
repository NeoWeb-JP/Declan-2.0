"""Expose the standalone Declan service as a separate Assist agent."""

import logging
import re
from datetime import datetime, time

import aiohttp
from homeassistant.helpers.aiohttp_client import async_get_clientsession


from .capabilities_view import DeclanCapabilitiesView
from .history_view import DeclanHistoryView
from .chat_view import DeclanChatView
from .media_players_view import DeclanMediaPlayersView
from .music_playlists_view import DeclanMusicPlaylistsView
from .ai_settings_view import DeclanAISettingsView
from .music_settings_view import DeclanMusicSettingsView
from .command_style_view import DeclanCommandStyleView
from .chat_settings_view import DeclanChatSettingsView
from .household_view import DeclanHouseholdView, quiet_settings, refresh_until_read as refresh_household
from .quiet_speech import known_quiet
from .ai_locations_view import DeclanAILocationsView
from .updates_view import DeclanUpdatesView
from .microphone_view import DeclanMicrophoneView
from .settings_status_view import DeclanSettingsStatusView
from .management_view import DeclanManagementView
from .script_discovery_view import DeclanScriptDiscoveryView
from .ha_audit_view import DeclanHAAuditView, DeclanAuditReviewView, DeclanAuditYamlView
from .script_result_view import DeclanScriptResultView
from .routine_jobs import DeclanRoutineJobsView
from .script_sync_view import DeclanScriptSyncView
from .manual_tests_view import DeclanManualTestsView
from .shopping_view import DeclanShoppingView
from .recipe_view import DeclanRecipeView
from .icloud_view import DeclanICloudView

_LOGGER = logging.getLogger(__name__)
PLATFORMS = ["binary_sensor", "calendar", "conversation", "stt", "todo", "tts"]


async def async_setup(hass, config):
    """Register the authenticated API route once per HA integration."""
    hass.http.register_view(DeclanCapabilitiesView())
    hass.http.register_view(DeclanHistoryView())
    hass.http.register_view(DeclanChatView())
    hass.http.register_view(DeclanMediaPlayersView())
    hass.http.register_view(DeclanMusicPlaylistsView())
    hass.http.register_view(DeclanAISettingsView())
    hass.http.register_view(DeclanMusicSettingsView())
    hass.http.register_view(DeclanCommandStyleView())
    hass.http.register_view(DeclanChatSettingsView())
    hass.http.register_view(DeclanHouseholdView())
    hass.http.register_view(DeclanAILocationsView())
    hass.http.register_view(DeclanUpdatesView())
    hass.http.register_view(DeclanManualTestsView())
    hass.http.register_view(DeclanMicrophoneView())
    hass.http.register_view(DeclanSettingsStatusView())
    hass.http.register_view(DeclanManagementView())
    hass.http.register_view(DeclanScriptDiscoveryView())
    hass.http.register_view(DeclanHAAuditView())
    hass.http.register_view(DeclanAuditReviewView())
    hass.http.register_view(DeclanAuditYamlView())
    hass.http.register_view(DeclanScriptResultView())
    hass.http.register_view(DeclanRoutineJobsView())
    hass.http.register_view(DeclanScriptSyncView())
    hass.http.register_view(DeclanShoppingView())
    hass.http.register_view(DeclanRecipeView())
    hass.http.register_view(DeclanICloudView())
    from .native_panel import async_register_native_panel
    await async_register_native_panel(hass)
    from .shopping_panel import async_register_shopping_panel
    await async_register_shopping_panel(hass)
    from .recipe_panel import async_register_recipe_panel
    await async_register_recipe_panel(hass)
    return True


async def _forward_assist_history(hass, entry, data):
    """Forward validated reply data; callable without publishing a global bus event."""
    message = data.get("message")
    reply = data.get("reply")
    if not all(isinstance(value, str) and 0 < len(value.strip()) <= 1000 for value in (message, reply)):
        return
    # Bus events can be emitted by other integrations and automations.
    # Reject malformed or oversized metadata before forwarding to history.
    session_id = data.get("session_id")
    outcome = data.get("outcome")
    routine_status = data.get("routine_status")
    steps = data.get("steps")
    if any(value is not None and (not isinstance(value, str) or len(value) > 128)
           for value in (session_id, outcome, routine_status)):
        return
    if steps is not None and (not isinstance(steps, list) or len(steps) > 50
                              or any(not isinstance(step, str) or len(step) > 256 for step in steps)):
        return
    try:
        async with async_get_clientsession(hass).post(
            entry.data["url"] + "/api/assist/history",
            json={
                "message": message,
                "reply": reply,
                "session_id": session_id,
                "outcome": outcome,
                "routine_status": routine_status,
                "steps": steps,
            },
            headers={"Authorization": f"Bearer {entry.data['token']}"},
            allow_redirects=False,
            timeout=aiohttp.ClientTimeout(total=3),
        ) as response:
            if response.status != 200:
                _LOGGER.warning("Declan could not save a Home Assistant sentence reply (HTTP %s)", response.status)
    except (aiohttp.ClientError, TimeoutError):
        _LOGGER.warning("Declan could not save a Home Assistant sentence reply")


async def async_setup_entry(hass, entry):
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    # Guest tone for the TTS catalogue fallback (FUT-60) and quiet hours; best effort, defaults until read.
    hass.async_create_background_task(refresh_household(hass, entry), "declan_two household settings")

    # Central gate for unsolicited speech. Home Assistant automations can
    # invoke declan_two.announce, but never bypass the overnight allowlist.
    async def announce(call):
        kind = call.data.get("kind", "routine")
        message = call.data.get("message", "")
        # Only known safety categories can trigger overnight speech. Treat
        # unexpected values as noncritical rather than trusting free text.
        if not isinstance(kind, str):
            kind = "routine"
        # An arbitrary service caller must not be able to bypass quiet hours
        # by putting an unknown category into a free-text safety label.
        kind = kind.strip().lower()
        if kind not in {"security", "smoke", "carbon_monoxide", "critical_safety",
                        "routine", "reminder", "dinner", "ev_reminder", "music"}:
            kind = "routine"
        # Use Home Assistant's configured household timezone rather than the
        # host/container timezone (often UTC, which differs during BST).
        zone_name = getattr(getattr(hass, "config", None), "time_zone", None)
        if zone_name is not None and (not isinstance(zone_name, str) or not zone_name.strip()):
            _LOGGER.warning("Invalid Home Assistant timezone; suppressing announcement")
            return
        if isinstance(zone_name, str) and zone_name:
            from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
            try:
                clock = datetime.now(ZoneInfo(zone_name)).time()
            except (ZoneInfoNotFoundError, ValueError, TypeError):
                # An invalid configured timezone makes overnight classification
                # unreliable. Fail closed rather than using the host's clock.
                _LOGGER.warning("Invalid Home Assistant timezone; suppressing announcement")
                return
        else:
            clock = datetime.now().astimezone().time()
        overnight = known_quiet(hass)
        if overnight is None:
            start, end = (time.fromisoformat(value) for value in quiet_settings(hass)[:2])
            overnight = start <= clock < end if start <= end else clock >= start or clock < end
        allowed = {"security", "smoke", "carbon_monoxide", "critical_safety"}
        if overnight and kind not in allowed:
            _LOGGER.info("Suppressed noncritical overnight announcement: %s", kind)
            return
        configured_outputs = entry.options.get("overnight_announcement_outputs", "")
        if not isinstance(configured_outputs, str):
            _LOGGER.warning("Declan overnight speaker configuration is invalid")
            return
        approved = {
            name.strip() for name in configured_outputs.split(",") if name.strip()
        }
        destination = call.data.get("entity_id", "")
        # Route announcements through Declan's own speech entity so quiet-hour
        # PCM attenuation applies without altering the Music Assistant volume.
        # Never bypass that policy by calling the raw upstream TTS provider.
        provider = ""
        if entry.options.get("tts_enabled", False):
            from homeassistant.helpers import entity_registry
            registry = entity_registry.async_get(hass)
            provider = registry.async_get_entity_id(
                "tts", "declan_two", f"{entry.entry_id}_voice_manager"
            ) or ""
            # A disabled or unavailable entity must not silently fall back
            # to an upstream TTS provider that bypasses quiet-hour handling.
            if provider:
                state = hass.states.get(provider) if hasattr(hass, "states") else None
                if state is not None and state.state in {"unavailable", "unknown"}:
                    provider = ""
        if not isinstance(destination, str) or not re.fullmatch(r"media_player\.[a-z0-9_]+", destination) or (
            overnight and destination not in approved
        ):
            _LOGGER.warning("Declan announcement destination is not approved: %s", destination)
            return
        if not isinstance(message, str) or not message.strip() or len(message) > 1000:
            _LOGGER.warning("Declan announcement message is empty or too long")
            return
        if not isinstance(provider, str) or not provider.startswith("tts."):
            _LOGGER.warning("Declan announcements require the Declan voice manager to be enabled")
            return
        await hass.services.async_call(
            "tts", "speak",
            {"entity_id": provider,
             "media_player_entity_id": destination,
             "message": message},
            blocking=True,
        )

    hass.services.async_register("declan_two", "announce", announce)
    entry.async_on_unload(lambda: hass.services.async_remove("declan_two", "announce"))

    # FUT-86: an arrival automation says who got home; Declan picks a fresh
    # welcome line (personality sliders, rest days, AI top-ups) and says it.
    async def welcome(call):
        people = call.data.get("people", "")
        if isinstance(people, str):
            people = [name.strip() for name in people.split(",") if name.strip()]
        if (not isinstance(people, list) or not 0 < len(people) <= 4
                or not all(isinstance(name, str) and re.fullmatch(r"[^\W\d_](?:[^\W\d_]|[' .\-]){0,39}", name) for name in people)):
            _LOGGER.warning("Declan welcome needs one to four names")
            return {"said": "", "skipped": True}
        entity_id = call.data.get("entity_id", "")
        if isinstance(entity_id, list):
            entity_id = entity_id[0] if len(entity_id) == 1 else ""
        if entity_id and (not isinstance(entity_id, str) or not re.fullmatch(r"assist_satellite\.[a-z0-9_]+", entity_id)):
            _LOGGER.warning("Declan welcome needs an assist satellite")
            return {"said": "", "skipped": True}
        payload = {"people": people, "dog": call.data.get("dog") is True, "entity_id": entity_id or ""}
        try:
            async with async_get_clientsession(hass).post(
                entry.data["url"] + "/api/settings/household",
                json={"welcome": payload},
                headers={"Authorization": f"Bearer {entry.data['token']}"},
                allow_redirects=False,
                timeout=aiohttp.ClientTimeout(total=75),
            ) as response:
                data = await response.json(content_type=None) if response.status in {200, 400} else {}
                if response.status != 200:
                    _LOGGER.warning("Declan didn't say the welcome: %s",
                                    data.get("error") if isinstance(data, dict) else f"HTTP {response.status}")
                    return {"said": "", "skipped": True}
        except (aiohttp.ClientError, TimeoutError, ValueError):
            _LOGGER.warning("Declan didn't say the welcome: backend unavailable")
            return {"said": "", "skipped": True}
        said = data.get("said") if isinstance(data, dict) and isinstance(data.get("said"), str) else ""
        return {"said": said, "skipped": not said}

    # FUT-87: a fresh line for any Home Assistant automation context
    # (good_night, movie_start, ev_unplugged...). Returns {"text": ...}; it doesn't speak.
    async def line(call):
        context = call.data.get("context", "general")
        if not isinstance(context, str) or not re.fullmatch(r"[a-z][a-z0-9_]{0,59}", context.strip().lower() or "general"):
            _LOGGER.warning("Declan line needs a context such as good_night")
            return {"text": ""}
        try:
            async with async_get_clientsession(hass).post(
                entry.data["url"] + "/api/settings/household",
                json={"line": {"context": context.strip().lower() or "general"}},
                headers={"Authorization": f"Bearer {entry.data['token']}"},
                allow_redirects=False,
                timeout=aiohttp.ClientTimeout(total=15),
            ) as response:
                data = await response.json(content_type=None) if response.status == 200 else {}
        except (aiohttp.ClientError, TimeoutError, ValueError):
            data = {}
        text = data.get("text") if isinstance(data, dict) else None
        if not isinstance(text, str) or not text.strip():
            _LOGGER.warning("Declan didn't give a line for %s", context)
            return {"text": ""}
        return {"text": text.strip()[:1000]}

    async def prepare(call):
        """Fetch the speech for a message now, so it starts without a wait when it's announced."""
        message = call.data.get("message")
        voice = hass.data.get("declan_two", {}).get("voice_manager")
        if voice is None or not isinstance(message, str) or not 0 < len(message.strip()) <= 1000:
            _LOGGER.warning("Nothing was prepared: Declan's voice is off, or the message is empty or too long")
            return
        try:
            await voice.async_prepare(message.strip())
        except Exception as error:  # noqa: BLE001 - preparing is optional; the announcement itself will try again
            _LOGGER.warning("Declan couldn't prepare that speech (%s)", type(error).__name__)

    hass.services.async_register("declan_two", "prepare", prepare)
    entry.async_on_unload(lambda: hass.services.async_remove("declan_two", "prepare"))

    try:
        from homeassistant.core import SupportsResponse
        hass.services.async_register("declan_two", "welcome", welcome, supports_response=SupportsResponse.OPTIONAL)
        hass.services.async_register("declan_two", "line", line, supports_response=SupportsResponse.ONLY)
    except ImportError:  # older Home Assistant without action responses
        hass.services.async_register("declan_two", "welcome", welcome)
    entry.async_on_unload(lambda: hass.services.async_remove("declan_two", "welcome"))
    entry.async_on_unload(lambda: hass.services.async_remove("declan_two", "line"))

    # Internal callers can record replies without publishing a spoofable global event.
    # Never subscribe to the global HA event bus: other integrations can spoof events.
    async def record_internal_reply(data):
        if isinstance(data, dict):
            await _forward_assist_history(hass, entry, data)

    hass.data.setdefault("declan_two", {})["record_assist_reply"] = record_internal_reply
    def unregister_internal_reply():
        callbacks = hass.data.get("declan_two", {})
        if callbacks.get("record_assist_reply") is record_internal_reply:
            callbacks.pop("record_assist_reply", None)

    entry.async_on_unload(unregister_internal_reply)

    return True


async def async_unload_entry(hass, entry):
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)

