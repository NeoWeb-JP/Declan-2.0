"""FUT-90: Declan is the controller for the Hive heating script and publishes the schedule it follows."""
import json
import unittest
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

from declan.ha import heating

WEEKDAYS = [0, 1, 2, 3, 4]
SCHEDULE = [
    {"days": WEEKDAYS, "start": "06:30", "end": "08:30", "temperature": 20},
    {"days": WEEKDAYS, "start": "17:00", "end": "22:30", "temperature": 21},
    {"days": [5, 6], "start": "08:00", "end": "00:00", "temperature": 20.5},
]
STATUS = {"mode": "heat", "current": 19.4, "target": 20.0, "action": "heating", "preset": None,
          "hold": "idle", "hold_until": None, "held": "21.0", "requested": "20.5",
          "requested_min": 7, "requested_max": 25, "requested_step": 0.5,
          "boost": "idle", "boost_until": None, "ha_schedule": "18.0", "declan_fresh": True}
CONNECTION: tuple[str, dict[str, str], None] = ("http://ha", {}, None)


def at(text):
    return datetime.fromisoformat(text)  # 2026-12-10 is a Thursday


class FakeHA:
    def __init__(self):
        self.calls: list[tuple[str, Any]] = []
        self.fail = False
        self.status = dict(STATUS)
        self.script: dict[str, Any] = {"sequence": []}

    def __call__(self, connection, path, data=None, *, timeout=8):
        if self.fail:
            raise OSError("Home Assistant returned 500")
        if path == "/api/template":
            return self.status
        if path.startswith("/api/config/script/config/"):
            return self.script
        self.calls.append((path, data))
        return []


class HeatingTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        for name, value in (("SETTINGS_PATH", root / "heating-settings.json"),
                            ("STATE_PATH", root / "heating-state.json")):
            patcher = patch.object(heating, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.ha = FakeHA()
        calls = patch("declan.ha.ha_reads.call", new=self.ha)
        calls.start()
        self.addCleanup(calls.stop)

    def save(self, **changes):
        payload = {"enabled": True, "between": 15, "periods": SCHEDULE}
        payload.update(changes)
        return heating.save(payload)

    def test_slots_cross_midnight_and_weekends(self):
        self.save()
        current = heating.settings()
        morning = heating.slot(current, at("2026-12-10T07:00"))
        self.assertEqual((morning["temperature"], morning["until"].strftime("%H:%M"), morning["next"]), (20, "08:30", 15))
        night = heating.slot(current, at("2026-12-11T23:00"))  # Friday night into Saturday
        self.assertEqual((night["temperature"], night["until"].isoformat(), night["next"]),
                         (15, "2026-12-12T08:00:00", 20.5))
        saturday = heating.slot(current, at("2026-12-12T23:59"))
        self.assertEqual((saturday["temperature"], saturday["until"].isoformat()), (20.5, "2026-12-13T00:00:00"))
        self.assertEqual(heating.slot(heating.DEFAULTS, at("2026-12-10T07:00"))["temperature"], 15.0)

    def test_publishes_the_schedule_sensor_and_never_sets_the_hive(self):
        self.save()
        self.assertEqual(heating.publish(CONNECTION, now=at("2026-12-10T07:00")), 20.0)
        (path, data), = self.ha.calls
        self.assertEqual(path, "/api/states/sensor.declan_heating_schedule")
        self.assertEqual(data["state"], "20")
        self.assertEqual((data["attributes"]["until"], data["attributes"]["next"], data["attributes"]["period"]),
                         ("2026-12-10T08:30", 15.0, True))
        self.assertEqual(data["attributes"]["published"], "2026-12-10T07:00:00")
        heating.publish(CONNECTION, now=at("2026-12-10T07:01"))
        self.assertEqual(self.ha.calls[1][1]["attributes"]["published"], "2026-12-10T07:01:00")
        self.assertFalse(any("/services/climate" in call[0] for call in self.ha.calls))

    def test_switched_off_or_unreachable_publishes_nothing(self):
        self.save(enabled=False)
        self.assertIsNone(heating.publish(CONNECTION, now=at("2026-12-10T07:00")))
        self.assertIsNone(heating.publish(None, now=at("2026-12-10T07:00")))
        self.assertEqual(self.ha.calls, [])
        self.save()
        self.ha.fail = True
        self.assertIsNone(heating.publish(CONNECTION, now=at("2026-12-10T07:00")))
        self.assertIn("Could not reach Home Assistant", heating.listing()["error"])
        self.ha.fail = False
        heating.publish(CONNECTION, now=at("2026-12-10T07:01"))
        self.assertEqual(heating.listing()["error"], "")

    def test_saving_publishes_straight_away(self):
        heating.save({"enabled": True, "between": 16, "periods": []}, CONNECTION)
        self.assertEqual(self.ha.calls[0][1]["state"], "16")

    def test_controller_commands_run_the_script(self):
        heating.control(CONNECTION, {"command": "hold", "temperature": 21.5})
        heating.control(CONNECTION, {"command": "resume"})
        heating.control(CONNECTION, {"command": "boost"})
        heating.control(CONNECTION, {"command": "stop_boost"})
        self.assertEqual(self.ha.calls, [
            ("/api/services/input_number/set_value",
             {"entity_id": "input_number.hive_requested_temperature", "value": 21.5}),
            ("/api/services/script/hive_heating_control", {"command": "hold"}),
            ("/api/services/script/hive_heating_control", {"command": "resume"}),
            ("/api/services/script/hive_heating_control", {"command": "boost"}),
            ("/api/services/script/hive_heating_control", {"command": "stop_boost"})])
        for bad in ({"command": "hold"}, {"command": "hold", "temperature": 40}, {"command": "sync"},
                    {"command": "boost", "temperature": 22}, "boost"):
            with self.assertRaises(ValueError):
                heating.control(CONNECTION, bad)
        with self.assertRaises(OSError):
            heating.control(None, {"command": "boost"})

    def test_a_refused_timed_boost_lets_the_script_carry_on(self):
        calls = []

        def refuse(connection, path, data=None, *, timeout=8):
            calls.append(path.removeprefix("/api/services/"))
            if "hive" in path:
                raise OSError("400")
        with patch("declan.ha.ha_reads.call", new=refuse), self.assertRaises(OSError):
            heating.control(CONNECTION, {"command": "boost", "minutes": 45})
        self.assertEqual(calls, ["timer/start", "hive/boost_heating_on", "timer/cancel"])
        for minutes in (0, 400, 20.5, True, "20"):
            with self.assertRaises(ValueError):
                heating.control(CONNECTION, {"command": "boost", "minutes": minutes})

    def test_status_reads_the_hive_hold_boost_and_script(self):
        listing = heating.listing(CONNECTION)
        status = listing["status"]
        self.assertEqual((status["current"], status["target"], status["action"], status["requested"]),
                         (19.4, 20.0, "heating", 20.5))
        self.assertEqual((status["hold"], status["boost"], status["linked"], status["ha_schedule"]),
                         (False, False, False, 18.0))
        self.ha.script = {"sequence": [{"variables": {"desired": "states.sensor.declan_heating_schedule"}}]}
        self.ha.status.update(hold="active", hold_until="2026-12-10T09:00:00+00:00", preset="boost")
        status = heating.status(CONNECTION)
        assert status is not None
        self.assertEqual((status["hold"], status["boost"], status["linked"]), (True, True, True))
        self.ha.status.update(current="unavailable", held="unknown")
        status = heating.status(CONNECTION)
        assert status is not None
        self.assertEqual((status["current"], status["held"]), (None, None))
        self.ha.fail = True
        self.assertIsNone(heating.status(CONNECTION))
        self.assertIsNone(heating.status(None))

    def test_save_rejects_bad_schedules(self):
        for bad in ({"periods": [{"days": [0], "start": "09:00", "end": "08:00", "temperature": 20}]},
                    {"periods": [{"days": [], "start": "06:00", "end": "08:00", "temperature": 20}]},
                    {"periods": [{"days": [0], "start": "06:00", "end": "08:00", "temperature": 40}]},
                    {"periods": [{"days": [0], "start": "06:00", "end": "08:00", "temperature": 20.3}]},
                    {"between": None}, {"between": 2}, {"entity": "climate.home"}, {}):
            with self.assertRaises(ValueError):
                heating.save(bad)
        with self.assertRaisesRegex(ValueError, "Mon 06:00-08:00 overlaps 07:30-09:00"):
            heating.save({"periods": [{"days": [0], "start": "06:00", "end": "08:00", "temperature": 20},
                                      {"days": [0, 1], "start": "07:30", "end": "09:00", "temperature": 20}]})
        self.assertEqual(heating.settings(), heating.DEFAULTS)

    def test_script_change_reads_declan_then_falls_back(self):
        change = heating.SCRIPT_CHANGE
        self.assertIn("timer.hive_manual_hold", change)
        self.assertLess(change.index("declan_heating_schedule"), change.index("sensor.hive_schedule_temperature"))
        self.assertIn("< 300", change)

    def test_listing_matches_what_home_assistant_accepts(self):
        from tests.test_household_settings import load_view
        view, _ = load_view()
        listing = self.save()
        json.dumps(listing)
        self.assertTrue(view.valid_heating(listing))
        self.assertTrue(view.valid_heating(heating.listing(CONNECTION)))
        self.assertTrue(view.valid_heating(None))
        self.assertFalse(view.valid_heating({"settings": {}}))
        self.assertTrue(view.valid_heating_change({"save_heating": {"enabled": True, "between": 15,
                                                                    "periods": SCHEDULE}}))
        self.assertTrue(view.valid_heating_change({"heating_control": {"command": "hold", "temperature": 21}}))
        self.assertTrue(view.valid_heating_change({"heating_control": {"command": "boost"}}))
        self.assertFalse(view.valid_heating_change({"heating_control": {"command": "boost", "temperature": 21}}))
        self.assertFalse(view.valid_heating_change({"heating_control": {"command": "off"}}))
        self.assertFalse(view.valid_heating_change({"save_heating": {}}))
        self.assertFalse(view.valid_heating_change({"save_heating": {"periods": [{"days": [7], "start": "06:00",
                                                                                  "end": "07:00", "temperature": 20}]}}))
        self.assertFalse(view.valid_heating_change({"save_heating": {"enabled": "yes"}}))

    def test_settings_routes_read_save_and_control(self):
        from declan.http import settings_read_routes
        from declan.voice import settings_voice_post
        handler = SimpleNamespace(path="/api/settings/household", sent=[])
        handler.send_json = lambda status, payload: handler.sent.append((status, payload))
        names = ("spotify_save", "ai_replace_key", "ai_save", "ai_configured", "music", "spotify_playlists",
                 "playlist_handler", "opener_factory", "preview", "apply")
        with patch.object(heating, "connection", return_value=CONNECTION):
            settings_voice_post.dispatch(handler, {"save_heating": {"enabled": True, "between": 16}},
                                         **dict.fromkeys(names))
            settings_voice_post.dispatch(handler, {"save_heating": {"between": 50}}, **dict.fromkeys(names))
            settings_voice_post.dispatch(handler, {"heating_control": {"command": "boost"}}, **dict.fromkeys(names))
            self.ha.fail = True
            settings_voice_post.dispatch(handler, {"heating_control": {"command": "resume"}}, **dict.fromkeys(names))
            self.ha.fail = False
            settings_read_routes.dispatch(handler, diagnostics=None, history=None, ai_budget=None, ai_settings=None,
                                          ai_credentials=None, spotify_playlists=None)
        self.assertEqual(handler.sent[0][0], 200)
        self.assertEqual(handler.sent[0][1]["heating"]["settings"]["between"], 16.0)
        self.assertEqual(handler.sent[1][0], 400)
        self.assertEqual(handler.sent[2][0], 200)
        self.assertIn(("/api/services/script/hive_heating_control", {"command": "boost"}), self.ha.calls)
        self.assertEqual(handler.sent[3], (503, {"error": "Home Assistant didn't answer. Try again."}))
        self.assertEqual(handler.sent[-1][1]["heating"]["status"]["current"], 19.4)


if __name__ == "__main__":
    unittest.main()
