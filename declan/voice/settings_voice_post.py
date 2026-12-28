"""Settings and media POST dispatch."""
import logging
import sqlite3
from declan.http import operational_post_routes
from declan.ai import ai_settings_post
from declan.music import media_settings_post
from declan.http import settings_import_post

LOGGER = logging.getLogger(__name__)

ROUTES = frozenset({
    "/api/native/spotify-credentials", "/api/settings/ai",
    "/api/settings/import", "/api/native/settings-import",
    "/api/settings/command-style", "/api/settings/chat",
    "/api/settings/household", "/api/settings/shopping", "/api/settings/recipe", "/api/settings/icloud", "/api/settings/manual-tests",
})


def handles(path):
    return path in ROUTES or media_settings_post.handles(path)


def dispatch(handler, body, *, spotify_save, ai_replace_key, ai_save,
             ai_configured, music, spotify_playlists, playlist_handler,
             opener_factory, preview, apply):
    path = handler.path
    if path == "/api/native/spotify-credentials":
        operational_post_routes.handle_spotify_credentials(
            handler, body, save=spotify_save,
        )
    elif path == "/api/settings/ai":
        ai_settings_post.handle_ai_settings(
            handler, body, replace_key=ai_replace_key,
            save=ai_save, configured=ai_configured,
        )
    elif media_settings_post.handles(path):
        media_settings_post.dispatch(
            handler, body, music=music,
            spotify_playlists=spotify_playlists,
            playlist_handler=playlist_handler, opener_factory=opener_factory,
        )
    elif path == "/api/settings/command-style":
        from declan.turn import command_style
        if not isinstance(body, dict) or set(body) != {"settings"}:
            handler.send_json(400, {"error": "Send command style settings."})
            return
        try:
            handler.send_json(200, command_style.save(body["settings"]))
        except ValueError as error:
            handler.send_json(400, {"error": str(error)})
        except OSError:
            handler.send_json(503, {"error": "Could not save the command style."})
    elif path == "/api/settings/household":
        from declan.turn import household_settings, line_freshness
        if isinstance(body, dict) and set(body) == {"delete_line"} and isinstance(body["delete_line"], dict):
            # FUT-61: remove one generated line from Settings -> Household.
            target = body["delete_line"]
            try:
                removed = line_freshness.delete(target.get("key"), target.get("line"))
            except ValueError as error:
                handler.send_json(400, {"error": str(error)})
                return
            except (OSError, sqlite3.Error):
                handler.send_json(503, {"error": "Could not delete the line."})
                return
            handler.send_json(200, {"deleted": removed})
            return
        if isinstance(body, dict) and set(body) == {"save_personality"}:
            # Personality sliders for the household and guests; a change forgets learned lines.
            from declan.turn import personality_dials
            try:
                saved = personality_dials.save(body["save_personality"])
            except ValueError as error:
                handler.send_json(400, {"error": str(error)})
                return
            except (OSError, sqlite3.Error):
                handler.send_json(503, {"error": "Could not save the personality sliders."})
                return
            handler.send_json(200, {"saved": True, "personality": saved})
            return
        if isinstance(body, dict) and set(body) == {"forget_item"} and isinstance(body["forget_item"], str):
            # FUT-42: remove one "where did I put" entry from Settings -> Household.
            from declan.turn import whereabouts
            try:
                removed = whereabouts.forget(body["forget_item"])
            except (OSError, sqlite3.Error):
                handler.send_json(503, {"error": "Could not forget that."})
                return
            handler.send_json(200, {"forgotten": removed is not None})
            return
        if isinstance(body, dict) and set(body) == {"save_house_info"}:
            # #834 P2: the car's name and battery sensor (FUT-31) in Settings -> Household.
            from declan.ha import house_info
            try:
                handler.send_json(200, {"saved": True, "house_info": house_info.save(body["save_house_info"])})
            except ValueError as error:
                handler.send_json(400, {"error": str(error)})
            except OSError:
                handler.send_json(503, {"error": "Could not save that."})
            return
        if isinstance(body, dict) and len(body) == 1 and set(body) <= {
                "save_theme", "save_joint_theme", "theme_satellite", "theme_delay", "try_theme"}:
            # FUT-46: entrance themes in Settings -> Household.
            from declan.ha import entrance_themes
            value = next(iter(body.values()))
            try:
                if "save_theme" in body:
                    value = value if isinstance(value, dict) else {}
                    handler.send_json(200, {"saved": True, "theme": entrance_themes.save_theme(
                        value.get("person"), value.get("media_id"), value.get("enabled"),
                        value.get("together"), value.get("guest"))})
                elif "save_joint_theme" in body:
                    value = value if isinstance(value, dict) else {}
                    handler.send_json(200, {"saved": True, "joint": entrance_themes.save_joint(
                        value.get("media_id"), value.get("enabled"))})
                elif "theme_satellite" in body:
                    handler.send_json(200, {"saved": True, "satellite": entrance_themes.save_satellite(value)})
                elif "theme_delay" in body:
                    handler.send_json(200, {"saved": True, "delay": entrance_themes.save_delay(value)})
                else:
                    from urllib.request import ProxyHandler, build_opener
                    from declan.timers import timers
                    opener = build_opener(ProxyHandler({}))
                    entrance_themes.try_theme(
                        value, lambda api, data=None: timers.ha_json(opener, api, data=data, timeout=7))
                    handler.send_json(200, {"played": True})
            except ValueError as error:
                handler.send_json(400, {"error": str(error)})
            except (OSError, sqlite3.Error):
                handler.send_json(503, {"error": "Could not change the entrance themes."})
            return
        if isinstance(body, dict) and len(body) == 1 and set(body) <= {"save_usual", "forget_usual"}:
            # FUT-44: add, change or forget "the usual" for a room in Settings -> Household.
            from declan.turn import usual
            target = next(iter(body.values()))
            target = target if isinstance(target, dict) else {}
            try:
                if "save_usual" in body:
                    steps = usual.save(target.get("room"), target.get("window"), target.get("steps"))
                    handler.send_json(200, {"saved": True, "steps": steps})
                else:
                    handler.send_json(200, {"forgotten": usual.forget(target.get("room"), target.get("window"),
                                                                   person=target.get("person") or "")})
            except ValueError as error:
                handler.send_json(400, {"error": str(error)})
            except (OSError, sqlite3.Error):
                handler.send_json(503, {"error": "Could not change the usual."})
            return
        if isinstance(body, dict) and set(body) == {"line"}:
            # FUT-87: the declan_two.line action; a fresh line for a Home Assistant automation.
            from declan.ha import automation_lines, welcome_home
            target = body["line"] if isinstance(body["line"], dict) else {}
            try:
                text = automation_lines.line(target.get("context"), connection=welcome_home.connection())
            except ValueError as error:
                handler.send_json(400, {"error": str(error)})
                return
            handler.send_json(200, {"text": text})
            return
        if isinstance(body, dict) and set(body) == {"welcome"}:
            # FUT-86: the declan_two.welcome action, called by a Home Assistant arrival automation.
            from declan.ha import welcome_home
            target = body["welcome"] if isinstance(body["welcome"], dict) else {}
            try:
                said = welcome_home.welcome(welcome_home.connection(), target.get("people"),
                                            dog=target.get("dog") is True, entity_id=target.get("entity_id"))
            except ValueError as error:
                handler.send_json(400, {"error": str(error)})
                return
            except (OSError, TimeoutError):
                handler.send_json(503, {"error": "Home Assistant didn't take the welcome."})
                return
            handler.send_json(200, {"said": said, "skipped": not said})
            return
        if isinstance(body, dict) and set(body) == {"quiet_now"}:
            # The buttons under Quiet hours do what "quiet time now" and "end quiet time" do.
            from declan.turn import quiet_time
            requests: dict = {"on": ("on", None, None), "off": ("off", False), "normal": ("normal",)}
            if not isinstance(body["quiet_now"], str) or body["quiet_now"] not in requests:
                handler.send_json(400, {"error": "Invalid settings"})
                return
            try:
                said = quiet_time.answer(requests[body["quiet_now"]])
                handler.send_json(200, {"said": said, "quiet_now": {**quiet_time.state(), "changed": quiet_time.overridden()}})
            except (OSError, ValueError):
                handler.send_json(503, {"error": "Could not change quiet time."})
            return
        if isinstance(body, dict) and set(body) == {"calendar_mute"}:
            # Settings' version of "mute announcements for 3 days": days, "tonight", or 0 to unmute.
            from declan.ha import announcement_mute
            days = body["calendar_mute"]
            if days != "tonight" and not (type(days) is int and 0 <= days <= announcement_mute.MAX_DAYS):
                handler.send_json(400, {"error": "Invalid settings"})
                return
            try:
                said = announcement_mute.answer(("mute", days) if days else ("unmute",))
            except (OSError, sqlite3.Error):
                handler.send_json(503, {"error": "Could not change the announcements."})
                return
            until = announcement_mute.muted_until()
            handler.send_json(200, {"said": said, "calendar_mute": {"until": until.timestamp() if until else None}})
            return
        if isinstance(body, dict) and set(body) == {"say_guest_welcome"}:
            # FUT-88: "Say it now" in Settings -> Household.
            from declan.ha import guest_welcome, welcome_home
            if body["say_guest_welcome"] is not True:
                handler.send_json(400, {"error": "Invalid settings"})
                return
            said = guest_welcome.say(welcome_home.connection())
            handler.send_json(200 if said else 503, {"said": said} if said else {"error": "No satellite took the welcome."})
            return
        if isinstance(body, dict) and len(body) == 1 and set(body) <= {
                "save_renewals", "renewals_connect", "renewals_callback", "renewals_client", "renewals_check"}:
            # FUT-89: domain renewals in Settings -> Household. Secrets go in, never come back out.
            from declan.ha import renewals
            value = next(iter(body.values()))
            try:
                if "save_renewals" in body:
                    handler.send_json(200, {"saved": True, "renewals": renewals.save(value)})
                elif "renewals_connect" in body:
                    handler.send_json(200, {"authorize_url": renewals.connect(), "renewals": renewals.listing()})
                elif "renewals_callback" in body:
                    handler.send_json(200, {"saved": True, "renewals": renewals.finish_connect(value)})
                elif "renewals_client" in body:
                    value = value if isinstance(value, dict) else {}
                    handler.send_json(200, {"saved": True, "renewals": renewals.set_client(
                        value.get("domain"), value.get("customer_id"))})
                else:
                    from declan.ha import welcome_home
                    renewals.check_soon(welcome_home.connection())
                    handler.send_json(200, {"started": True, "renewals": renewals.listing()})
            except ValueError as error:
                handler.send_json(400, {"error": str(error)})
            except OSError:
                handler.send_json(503, {"error": "Could not save the domain renewal settings."})
            return
        if isinstance(body, dict) and len(body) == 1 and set(body) <= {"paprika_status", "paprika_sync"}:
            # Settings -> Paprika: recipe count, last sync and Sync now, through Home Assistant.
            if next(iter(body.values())) is not True:
                handler.send_json(400, {"error": "Invalid settings"})
                return
            from declan.ha import paprika, welcome_home
            connection = welcome_home.connection()
            reply: dict = {"paprika": None}
            try:
                if "paprika_sync" in body:
                    try:
                        reply = {"started": True, "paprika": paprika.sync(connection)}
                    except paprika.SyncUnsupported as error:
                        reply = {"paprika": {**paprika.status(connection), "problem": str(error)}}
                else:
                    reply = {"paprika": paprika.status(connection)}
                reply["paprika"] = paprika.with_duplicates(connection, reply["paprika"])
            except (paprika.RecipesUnavailable, OSError, ValueError, TypeError, TimeoutError) as error:
                LOGGER.info("Paprika status unavailable (%s)", type(error).__name__)
            handler.send_json(200, reply)
            return
        if isinstance(body, dict) and len(body) == 1 and set(body) <= {"paprika_bins", "paprika_bin_status"}:
            # Settings -> Paprika -> Move ticked to Paprika's trash: one press queues them all,
            # binned in the background at Paprika's pace; the page polls paprika_bin_status.
            from declan.ha import paprika, welcome_home
            value = next(iter(body.values()))
            if "paprika_bin_status" in body:
                ok = value is True
            else:
                ok = (isinstance(value, list) and 0 < len(value) <= paprika.BIN_MAX
                      and all(isinstance(uid, str) and paprika._UID.fullmatch(uid) for uid in value))
            if not ok:
                handler.send_json(400, {"error": "Invalid settings"})
                return
            handler.send_json(200, {"binning": paprika.bin_status() if "paprika_bin_status" in body
                                    else paprika.bin_many(welcome_home.connection(), value)})
            return
        if isinstance(body, dict) and len(body) == 1 and set(body) <= {"paprika_duplicates", "paprika_trash"}:
            # Settings -> Paprika -> Find duplicates, and moving one recipe to Paprika's trash.
            from declan.ha import paprika, welcome_home
            value = next(iter(body.values()))
            if ("paprika_duplicates" in body and value is not True) or (
                    "paprika_trash" in body and not (isinstance(value, str) and paprika._UID.fullmatch(value))):
                handler.send_json(400, {"error": "Invalid settings"})
                return
            connection = welcome_home.connection()
            try:
                if "paprika_duplicates" in body:
                    handler.send_json(200, {"duplicates": paprika.duplicates(connection)})
                else:
                    trashed: dict = {"trashed": {"uid": value, "name": paprika.trash(connection, value)}}
                    handler.send_json(200, trashed)
            except paprika.TrashUnsupported as error:
                handler.send_json(200, {"trashed": None, "problem": str(error)})
            except (paprika.RecipesUnavailable, OSError, ValueError, TypeError, TimeoutError) as error:
                LOGGER.info("Paprika duplicates unavailable (%s)", type(error).__name__)
                failed: dict = ({"duplicates": None} if "paprika_duplicates" in body else
                                {"trashed": None, "problem": "Paprika didn't answer. Try again in a moment."})
                handler.send_json(200, failed)
            return
        if isinstance(body, dict) and len(body) == 1 and set(body) <= {"save_heating", "heating_control"}:
            # FUT-90: the heating controller and schedule in Settings -> Household.
            from declan.ha import heating
            connection = heating.connection()
            try:
                if "save_heating" in body:
                    handler.send_json(200, {"saved": True, "heating": heating.save(body["save_heating"], connection)})
                else:
                    heating.control(connection, body["heating_control"])
                    handler.send_json(200, {"saved": True, "heating": heating.listing(connection)})
            except ValueError as error:
                handler.send_json(400, {"error": str(error)})
            except (OSError, TimeoutError):
                handler.send_json(503, {"error": "Home Assistant didn't answer. Try again."})
            return
        if not isinstance(body, dict) or set(body) != {"settings"}:
            handler.send_json(400, {"error": "Send household settings."})
            return
        try:
            handler.send_json(200, household_settings.save(body["settings"]))
        except ValueError as error:
            handler.send_json(400, {"error": str(error)})
        except OSError:
            handler.send_json(503, {"error": "Could not save the household settings."})
    elif path == "/api/settings/icloud":
        from declan.http import icloud_routes
        icloud_routes.handle_post(handler, body)
    elif path == "/api/settings/manual-tests":
        from declan.http import manual_tests_routes
        manual_tests_routes.handle_post(handler, body)
    elif path == "/api/settings/shopping":
        from declan.http import shopping_routes
        shopping_routes.handle_post(handler, body)
    elif path == "/api/settings/recipe":
        from declan.http import recipe_routes
        recipe_routes.handle_post(handler, body)
    elif path == "/api/settings/chat":
        from declan.ai import general_chat
        if not isinstance(body, dict) or set(body) != {"settings"}:
            handler.send_json(400, {"error": "Send general chat settings."})
            return
        try:
            general_chat.save(body["settings"])
            handler.send_json(200, general_chat.listing())
        except ValueError as error:
            handler.send_json(400, {"error": str(error)})
        except OSError:
            handler.send_json(503, {"error": "Could not save general chat settings."})
    elif path in {"/api/settings/import", "/api/native/settings-import"}:
        settings_import_post.handle_settings_import(
            handler, body, preview=preview, apply=apply,
        )
    else:
        raise ValueError("Unsupported settings POST route")
