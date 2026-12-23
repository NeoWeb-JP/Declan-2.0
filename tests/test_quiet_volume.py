"""Kiosks turn down in quiet hours and come back at 07:00."""
import json
import unittest
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from declan.ha import kiosks, quiet_volume
from declan.turn import household_settings, personality_policy

NIGHT = datetime(2026, 12, 16, 23, 5, tzinfo=timezone.utc)
MORNING = datetime(2026, 12, 17, 7, 1, tzinfo=timezone.utc)
KIOSKS = [kiosks.Kiosk("assist_satellite.kitchen", "Kitchen", "kitchen", "number.kitchen_assistant_volume"),
          kiosks.Kiosk("assist_satellite.bedroom", "Bedroom", "bedroom", "number.bedroom_assistant_volume"),
          kiosks.Kiosk("assist_satellite.garage", "Garage", None, None)]


class FakeHA:
    def __init__(self, values):
        self.values = dict(values)
        self.sets = []

    def template(self, connection, text, **kwargs):
        entities = json.loads(text.removeprefix("{{ ").split(" | map", 1)[0])
        return [str(self.values[entity]) if entity in self.values else "unavailable" for entity in entities]

    def call(self, connection, path, data=None, **kwargs):
        assert path == "/api/services/number/set_value"
        self.sets.append((data["entity_id"], data["value"]))
        self.values[data["entity_id"]] = data["value"]


class QuietVolumeTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "quiet.json"
        self.ha = FakeHA({"number.kitchen_assistant_volume": 70.0, "number.bedroom_assistant_volume": 15.0})
        self.enterContext(patch.object(kiosks, "find", return_value=KIOSKS))
        self.enterContext(patch.object(quiet_volume.ha_reads, "template", side_effect=self.ha.template))
        self.enterContext(patch.object(quiet_volume.ha_reads, "call", side_effect=self.ha.call))
        self.level = self.enterContext(patch.object(household_settings, "quiet_volume", return_value=20))

    def run_at(self, when):
        quiet_volume.due(None, now=when, path=self.path)

    def test_down_at_night_and_back_in_the_morning(self):
        self.run_at(NIGHT)
        self.assertEqual(self.ha.sets, [("number.kitchen_assistant_volume", 20)])  # the bedroom is already quieter
        self.run_at(NIGHT)
        self.assertEqual(len(self.ha.sets), 1)  # once, not every minute
        self.run_at(MORNING)
        self.assertEqual(self.ha.sets[-1], ("number.kitchen_assistant_volume", 70.0))
        self.run_at(MORNING)
        self.assertEqual(len(self.ha.sets), 2)

    def test_a_change_during_the_night_is_kept(self):
        self.run_at(NIGHT)
        self.ha.values["number.kitchen_assistant_volume"] = 45.0  # someone turned it up
        self.run_at(NIGHT)
        self.run_at(MORNING)
        self.assertEqual(self.ha.sets, [("number.kitchen_assistant_volume", 20)])
        self.assertEqual(self.ha.values["number.kitchen_assistant_volume"], 45.0)

    def test_survives_a_restart_and_waits_for_an_offline_kiosk(self):
        self.run_at(NIGHT)
        self.ha.values.pop("number.kitchen_assistant_volume")  # offline at 07:00
        self.run_at(MORNING)
        self.assertEqual(len(self.ha.sets), 1)
        self.ha.values["number.kitchen_assistant_volume"] = 20.0  # back, still at the night level
        self.run_at(MORNING)  # a later run (the file kept what it was)
        self.assertEqual(self.ha.sets[-1], ("number.kitchen_assistant_volume", 70.0))

    def test_off_leaves_it_alone_and_turning_it_off_restores(self):
        self.level.return_value = 0
        self.run_at(NIGHT)
        self.assertEqual(self.ha.sets, [])
        self.level.return_value = 20
        self.run_at(NIGHT)
        self.level.return_value = 0  # switched off at midnight
        self.run_at(NIGHT)
        self.assertEqual(self.ha.values["number.kitchen_assistant_volume"], 70.0)

    def test_a_room_with_its_own_level(self):
        rooms = {"number.bedroom_assistant_volume": 5, "number.kitchen_assistant_volume": 0}
        self.enterContext(patch.object(household_settings, "quiet_rooms", side_effect=lambda: dict(rooms)))
        self.run_at(NIGHT)
        self.assertEqual(self.ha.sets, [("number.bedroom_assistant_volume", 5)])  # the kitchen is left alone
        rooms["number.kitchen_assistant_volume"] = 30
        self.level.return_value = 0  # nobody else is turned down, but these two still are
        self.run_at(NIGHT)
        self.assertEqual(self.ha.values["number.kitchen_assistant_volume"], 30)
        rooms["number.bedroom_assistant_volume"] = 0  # left alone from now on: put back during the night
        self.run_at(NIGHT)
        self.assertEqual(self.ha.values["number.bedroom_assistant_volume"], 15.0)
        self.assertEqual(self.ha.values["number.kitchen_assistant_volume"], 30)
        self.run_at(MORNING)
        self.assertEqual(self.ha.values["number.kitchen_assistant_volume"], 70.0)

    def test_changing_the_level_during_the_night_applies(self):
        self.run_at(NIGHT)
        self.level.return_value = 40
        self.run_at(NIGHT)
        self.assertEqual(self.ha.values["number.kitchen_assistant_volume"], 40)
        self.level.return_value = 90  # louder than it was: back to its own level, never above
        self.run_at(NIGHT)
        self.assertEqual(self.ha.values["number.kitchen_assistant_volume"], 70.0)
        count = len(self.ha.sets)
        self.run_at(NIGHT)
        self.assertEqual(len(self.ha.sets), count)
        self.level.return_value = 10
        self.run_at(NIGHT)
        self.assertEqual(self.ha.values["number.bedroom_assistant_volume"], 10)
        self.run_at(MORNING)
        self.assertEqual(self.ha.values, {"number.kitchen_assistant_volume": 70.0,
                                          "number.bedroom_assistant_volume": 15.0})


class QuietVolumeSettingTests(unittest.TestCase):
    def test_the_setting(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "household.json"
            self.assertEqual(household_settings.quiet_volume(path), 0)
            household_settings.save({"guest_tone": "home", "quiet_volume": 25}, path)
            self.assertEqual(household_settings.quiet_volume(path), 25)
            for bad in (101, -1, "20", 2.5, True):
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    household_settings.save({"guest_tone": "home", "quiet_volume": bad}, path)
            with patch.dict("os.environ", {"DECLAN_QUIET_VOLUME": "30"}):
                self.assertEqual(household_settings.quiet_volume(Path(folder) / "none.json"), 30)

    def test_quiet_hours_and_voice_settings(self):
        def at(hour, minute=0):
            return datetime(2026, 12, 16, hour, minute, tzinfo=timezone.utc)
        with TemporaryDirectory() as folder, patch.object(household_settings, "PATH", Path(folder) / "h.json"):
            def window(start, end):
                household_settings.save({"guest_tone": "home", "quiet_start": start, "quiet_end": end})
            self.assertTrue(personality_policy.quiet_hours(at(23)))
            self.assertFalse(personality_policy.quiet_hours(at(7)))
            window("21:30", "08:15")
            for when, quiet in ((at(21, 29), False), (at(21, 30), True), (at(2), True), (at(8, 14), True),
                                (at(8, 15), False)):
                self.assertEqual(personality_policy.quiet_hours(when), quiet, when)
            window("01:00", "06:00")
            self.assertFalse(personality_policy.quiet_hours(at(23, 30)))
            self.assertTrue(personality_policy.quiet_hours(at(1)))
            window("07:00", "07:00")
            self.assertFalse(any(personality_policy.quiet_hours(at(hour)) for hour in range(24)))
            refused: tuple[dict[str, object], ...] = ({"quiet_start": "24:00"}, {"quiet_end": "7:00"}, {"quiet_start": ""}, {"quiet_voice": 0},
                        {"quiet_voice": 101}, {"quiet_voice": "20"}, {"quiet_weekend": 1}, {"quiet_weekend_end": "9"},
                        {"quiet_rooms": {"light.kitchen": 10}}, {"quiet_rooms": []},
                        {"quiet_rooms": {"number.kitchen_assistant_volume": 101}})
            for bad in refused:
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    household_settings.save({"guest_tone": "home", **bad})
            with patch.dict("os.environ", {"DECLAN_QUIET_START": "22:00", "DECLAN_QUIET_VOICE": "35"}):
                settings = household_settings.listing(Path(folder) / "none.json", server=False)["settings"]
            self.assertEqual((settings["quiet_start"], settings["quiet_end"], settings["quiet_voice"]),
                             ("22:00", "07:00", 35))


if __name__ == "__main__":
    unittest.main()
