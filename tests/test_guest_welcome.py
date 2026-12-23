"""FUT-88: the guest welcome, once per Guest mode, never in quiet hours or to an empty house."""
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from declan.ha import guest_welcome
from declan.turn import household_settings, quiet_time

NOON = datetime(2026, 12, 23, 12, tzinfo=timezone.utc)


class GuestWelcomeTests(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(household_settings, "PATH", folder / "household.json"))
        self.enterContext(patch.object(quiet_time, "PATH", folder / "override.json"))
        self.path = folder / "welcome.json"
        self.house = {"guest": "off", "people": 2, "home": 2}
        self.enterContext(patch.object(guest_welcome.ha_reads, "template", side_effect=lambda *a, **k: dict(self.house)))
        self.said = []
        self.enterContext(patch.object(guest_welcome.calendar_announcements, "announce",
                                       side_effect=self.announce))

    def announce(self, connection, text):
        self.said.append(text)
        return True

    def run_at(self, when=NOON, **house):
        self.house.update(house)
        return guest_welcome.due(object(), now=when, choose=lambda lines: lines[0], path=self.path)

    def test_says_it_once_when_guest_mode_comes_on(self):
        household_settings.save({"guest_tone": "home", "wifi_name": "Guests", "wifi_password": "secret123"})
        self.assertEqual(self.run_at(), "")
        text = self.run_at(guest="on")
        self.assertIn("Howzit Declan", text)
        self.assertIn("The Wi-Fi is Guests.", text)
        self.assertNotIn("secret123", text)
        self.assertIn("Quiet hours are 23:00 to 07:00", text)
        self.assertEqual(self.run_at(NOON + timedelta(minutes=1)), "")
        self.run_at(NOON + timedelta(minutes=2), guest="off")
        self.assertEqual(self.run_at(NOON + timedelta(minutes=3), guest="on"), "")  # flicked off and on
        self.run_at(NOON + timedelta(hours=7), guest="off")
        self.assertTrue(self.run_at(NOON + timedelta(hours=8), guest="on"))

    def test_already_on_at_startup_or_home_assistant_restarting_says_nothing(self):
        self.assertEqual(self.run_at(guest="on"), "")
        self.assertEqual(self.run_at(guest="unavailable"), "")
        self.assertEqual(self.run_at(guest="on"), "")
        self.assertEqual(self.said, [])

    def test_waits_for_the_morning_and_for_someone_to_be_home(self):
        night = NOON.replace(hour=23, minute=30)
        self.run_at(night)
        self.assertEqual(self.run_at(night, guest="on"), "")
        self.assertEqual(self.run_at(night + timedelta(hours=7, minutes=29), home=0), "")
        self.assertEqual(self.run_at(night + timedelta(hours=8)), "")
        self.assertTrue(self.run_at(night + timedelta(hours=9), home=1))

    def test_dropped_when_guests_go_or_after_twelve_hours_or_switched_off(self):
        self.run_at(home=0)
        self.run_at(guest="on")
        self.run_at(NOON + timedelta(minutes=5), guest="off")
        self.assertEqual(self.run_at(NOON + timedelta(minutes=6), home=2), "")
        self.run_at(home=0, guest="on")
        self.assertEqual(self.run_at(NOON + timedelta(days=2), home=2), "")
        household_settings.save({"guest_tone": "home", "guest_welcome": False})
        self.run_at(guest="off")
        self.assertEqual(self.run_at(guest="on"), "")
        self.assertEqual(self.said, [])

    def test_by_voice_it_is_the_reply(self):
        from declan.turn import turn_http_entry
        for phrase in ("Welcome our guests", "say hello to the guests please", "Declan, tell the guests how it works"):
            self.assertTrue(guest_welcome.match(phrase), phrase)
        for phrase in ("tell the guests dinner's ready", "welcome", "welcome home", ""):
            self.assertFalse(guest_welcome.match(phrase), phrase)
        self.assertIn("Howzit Declan", turn_http_entry._guest_welcome().reply)
        self.assertEqual(self.said, [])

    def test_no_wifi_and_no_quiet_hours_are_left_out(self):
        household_settings.save({"guest_tone": "home", "quiet_start": "07:00", "quiet_end": "07:00"})
        text = guest_welcome.compose(now=NOON, choose=lambda lines: lines[0])
        self.assertNotIn("Wi-Fi", text)
        self.assertNotIn("Quiet hours", text)


if __name__ == "__main__":
    unittest.main()
