"""FUT-90: Declan runs the heating schedule and sets the Hive thermostat at each change."""
import json
import unittest
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from declan.ha import heating

WEEKDAYS = [0, 1, 2, 3, 4]
SCHEDULE = [
    {"days": WEEKDAYS, "start": "06:30", "end": "08:30", "temperature": 20},
    {"days": WEEKDAYS, "start": "17:00", "end": "22:30", "temperature": 21},
    {"days": [5, 6], "start": "08:00", "end": "00:00", "temperature": 20.5},
]


def at(text):
    return datetime.fromisoformat(text)  # 2026-12-10 is a Thursday


class FakeHA:
    def __init__(self, fail=False):
        self.calls, self.fail = [], fail

    def __call__(self, connection, path, data=None, *, timeout=8):
        if path.startswith("/api/states/"):
            return {"state": "heat", "attributes": {"current_temperature": 19.4, "temperature": 20.0,
                                                     "hvac_action": "heating"}}
        if self.fail:
            raise OSError("Home Assistant returned 500")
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
        payload = {"enabled": True, "entity": "climate.heating", "between": 15, "periods": SCHEDULE}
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

    def test_sets_the_thermostat_once_per_change_so_manual_changes_hold(self):
        self.save()
        self.assertEqual(heating.due(("u", {}, None), now=at("2026-12-10T07:00")), "20°C")
        self.assertEqual(self.ha.calls, [("/api/services/climate/set_temperature",
                                          {"entity_id": "climate.heating", "temperature": 20.0, "hvac_mode": "heat"})])
        # Still the same period a minute later (someone turned it up by hand): leave it alone.
        self.assertEqual(heating.due(("u", {}, None), now=at("2026-12-10T07:01")), "")
        self.assertEqual(len(self.ha.calls), 1)
        self.assertEqual(heating.due(("u", {}, None), now=at("2026-12-10T08:30")), "15°C")
        self.assertEqual(heating.state()["thermostat"],
                         {"mode": "heat", "current": 19.4, "target": 20.0, "action": "heating"})

    def test_off_between_periods(self):
        self.save(between=None)
        self.assertEqual(heating.due(("u", {}, None), now=at("2026-12-10T12:00")), "off")
        self.assertEqual(self.ha.calls, [("/api/services/climate/set_hvac_mode",
                                          {"entity_id": "climate.heating", "hvac_mode": "off"})])

    def test_saving_applies_straight_away_and_disabled_does_nothing(self):
        self.save()
        heating.due(("u", {}, None), now=at("2026-12-10T07:00"))
        self.save(periods=[{"days": WEEKDAYS, "start": "06:00", "end": "09:00", "temperature": 19}])
        self.assertEqual(heating.due(("u", {}, None), now=at("2026-12-10T07:02")), "19°C")
        self.save(enabled=False)
        self.assertEqual(heating.due(("u", {}, None), now=at("2026-12-10T09:30")), "")
        self.assertEqual(len(self.ha.calls), 2)
        self.assertEqual(heating.due(None, now=at("2026-12-10T09:30")), "")

    def test_failure_is_retried_and_shown(self):
        self.save()
        self.ha.fail = True
        self.assertEqual(heating.due(("u", {}, None), now=at("2026-12-10T07:00")), "")
        self.assertIn("Could not set the thermostat", heating.listing(now=at("2026-12-10T07:00"))["error"])
        self.ha.fail = False
        self.assertEqual(heating.due(("u", {}, None), now=at("2026-12-10T07:01")), "20°C")
        self.assertEqual(heating.listing(now=at("2026-12-10T07:01"))["error"], "")

    def test_save_rejects_bad_schedules(self):
        for bad in ({"periods": [{"days": [0], "start": "09:00", "end": "08:00", "temperature": 20}]},
                    {"periods": [{"days": [], "start": "06:00", "end": "08:00", "temperature": 20}]},
                    {"periods": [{"days": [0], "start": "06:00", "end": "08:00", "temperature": 40}]},
                    {"periods": [{"days": [0], "start": "06:00", "end": "08:00", "temperature": 20.3}]},
                    {"entity": "sensor.hall"}, {"between": 2}, {"colour": "red"}, {}):
            with self.assertRaises(ValueError):
                heating.save(bad)
        with self.assertRaisesRegex(ValueError, "Mon 06:00-08:00 overlaps 07:30-09:00"):
            heating.save({"periods": [{"days": [0], "start": "06:00", "end": "08:00", "temperature": 20},
                                      {"days": [0, 1], "start": "07:30", "end": "09:00", "temperature": 20}]})
        self.assertEqual(heating.settings(), heating.DEFAULTS)

    def test_thermostat_falls_back_to_the_indoor_climate_entity(self):
        with patch("declan.turn.household_settings.home", return_value="climate.hive"):
            self.assertEqual(heating.entity(), "climate.hive")
        with patch("declan.turn.household_settings.home", return_value="sensor.hall"):
            self.assertEqual(heating.entity(), "")
        self.save(entity="")
        with patch("declan.turn.household_settings.home", return_value=None), \
                patch.dict("os.environ", {"DECLAN_INDOOR_TEMPERATURE_ENTITY": ""}):
            heating.due(("u", {}, None), now=at("2026-12-10T07:00"))
        self.assertEqual(heating.state()["error"], "Pick the thermostat.")

    def test_listing_matches_what_home_assistant_accepts(self):
        from tests.test_household_settings import load_view
        view, _ = load_view()
        listing = self.save()
        json.dumps(listing)
        self.assertTrue(view.valid_heating(listing))
        self.assertTrue(view.valid_heating(heating.listing()))
        self.assertTrue(view.valid_heating(None))
        self.assertFalse(view.valid_heating({"settings": {}}))
        self.assertTrue(view.valid_heating_change({"save_heating": {"enabled": True, "entity": "climate.heating",
                                                                    "between": None, "periods": SCHEDULE}}))
        self.assertFalse(view.valid_heating_change({"save_heating": {}}))
        self.assertFalse(view.valid_heating_change({"save_heating": {"periods": [{"days": [7], "start": "06:00",
                                                                                  "end": "07:00", "temperature": 20}]}}))
        self.assertFalse(view.valid_heating_change({"save_heating": {"enabled": "yes"}}))

    def test_settings_routes_read_and_save(self):
        from types import SimpleNamespace
        from declan.http import settings_read_routes
        from declan.voice import settings_voice_post
        handler = SimpleNamespace(path="/api/settings/household", sent=[])
        handler.send_json = lambda status, payload: handler.sent.append((status, payload))
        names = ("spotify_save", "ai_replace_key", "ai_save", "ai_configured", "music", "spotify_playlists",
                 "playlist_handler", "opener_factory", "preview", "apply")
        settings_voice_post.dispatch(handler, {"save_heating": {"enabled": True, "entity": "climate.heating"}},
                                     **dict.fromkeys(names))
        settings_voice_post.dispatch(handler, {"save_heating": {"entity": "light.x"}}, **dict.fromkeys(names))
        self.assertEqual(handler.sent[0][0], 200)
        self.assertEqual(handler.sent[0][1]["heating"]["entity"], "climate.heating")
        self.assertEqual(handler.sent[1], (400, {"error": "The thermostat must be a climate entity, like "
                                                          "climate.heating."}))
        settings_read_routes.dispatch(handler, diagnostics=None, history=None, ai_budget=None, ai_settings=None,
                                      ai_credentials=None, spotify_playlists=None)
        self.assertEqual(handler.sent[-1][1]["heating"]["settings"]["entity"], "climate.heating")

if __name__ == "__main__":
    unittest.main()
