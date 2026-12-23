"""What follows quiet hours: all-day events, the morning greeting, the car reminders and the integration's view."""
import unittest
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from declan.ha import calendar_announcements, morning_greeting
from declan.turn import household_settings, quiet_time

ROOT = Path(__file__).resolve().parents[1]


def at(hour, minute=0):
    return datetime(2026, 12, 19, hour, minute, tzinfo=timezone.utc)  # a Saturday morning


class FollowerTests(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(household_settings, "PATH", folder / "household.json"))
        self.enterContext(patch.object(quiet_time, "PATH", folder / "override.json"))
        self.folder = folder
        household_settings.save({"guest_tone": "home", "quiet_weekend": True, "quiet_weekend_end": "09:00"})

    def test_all_day_events_wait_for_the_end_of_quiet_hours(self):
        rows = [("calendar.home", "2026-12-19", "Birthday", "")]
        for now, kinds in ((at(7), []), (at(8, 59), []), (at(9), ["day"]), (at(9, 29), ["day"]), (at(9, 30), [])):
            found = calendar_announcements.due_events(rows, now, morning=quiet_time.morning(now))
            self.assertEqual([event[1] for event in found], kinds, now)

    def test_the_morning_greeting_waits_too(self):
        with patch.object(morning_greeting, "enabled", return_value=True), \
                patch.object(morning_greeting.briefing.ha_reads, "template", return_value=None) as looked:
            def looks(now):
                looked.reset_mock()
                morning_greeting.due(object(), now=now, path=self.folder / "greeting.sqlite3")
                return looked.called
            self.assertFalse(looks(at(8, 30)))
            self.assertTrue(looks(at(9)))
            self.assertFalse(looks(at(12)))
            quiet_time.answer(quiet_time.match("quiet time for 1 hour"), at(10))
            self.assertFalse(looks(at(10, 30)))
            self.assertTrue(looks(at(11)))

    def test_car_reminders_ask_the_quiet_sensor(self):
        text = (ROOT / "home_assistant/ev_charging_reminders.automation.yaml").read_text(encoding="utf-8")
        self.assertIn("binary_sensor.declan_2_0_quiet_hours", text)
        self.assertEqual(text, (ROOT / "custom_components/declan_two/declan_scripts/ev_charging_reminders.automation.yaml")
                         .read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
