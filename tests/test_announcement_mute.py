import unittest
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from declan.ha import announcement_mute as mute

NOW = datetime(2026, 12, 7, 10, 9, tzinfo=timezone.utc)  # a Monday


class MatchTests(unittest.TestCase):
    def test_phrases(self):
        cases = {
            "mute announcements for 3 days": ("mute", 3),
            "Mute the announcements for three days, please.": ("mute", 3),
            "can you mute the calendar for a week": ("mute", 7),
            "silence all announcements for 2 weeks": ("mute", 14),
            "mute announcements for a day": ("mute", 1),
            "mute announcements until tomorrow": ("mute", 1),
            "mute announcements": ("mute", None),
            "unmute announcements": ("unmute",),
            "turn announcements back on": ("unmute",),
            "are announcements muted?": ("status",),
            "when are announcements back": ("status",),
        }
        for phrase, expected in cases.items():
            with self.subTest(phrase=phrase):
                self.assertEqual(mute.match(phrase), expected)

    def test_not_ours(self):
        for phrase in ("pause the music", "mute the tv", "add a reminder to buy milk", "stop"):
            with self.subTest(phrase=phrase):
                self.assertIsNone(mute.match(phrase))


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())) / "mute.sqlite3"

    def test_mute_status_unmute(self):
        reply = mute.answer(("mute", 3), NOW, path=self.path)
        self.assertEqual(reply, "Calendar announcements muted for 3 days. They're back Thursday at 10:09. "
                                "Timers and alarms still ring.")
        self.assertTrue(mute.muted(NOW, path=self.path))
        self.assertEqual(mute.answer(("status",), NOW, path=self.path),
                         "Calendar announcements are muted until Thursday at 10:09.")
        self.assertFalse(mute.muted(datetime(2026, 12, 10, 10, 10, tzinfo=timezone.utc), path=self.path))
        self.assertEqual(mute.answer(("unmute",), NOW, path=self.path), "Calendar announcements are back on.")
        self.assertFalse(mute.muted(NOW, path=self.path))

    def test_no_length_asks_and_changes_nothing(self):
        self.assertIn("For how long?", mute.answer(("mute", None), NOW, path=self.path))
        self.assertFalse(mute.muted(NOW, path=self.path))

    def test_one_day_and_long_mutes(self):
        self.assertIn("back tomorrow at 10:09", mute.answer(("mute", 1), NOW, path=self.path))
        self.assertIn("back Monday 21 December", mute.answer(("mute", 14), NOW, path=self.path))
        self.assertIn("at most", mute.answer(("mute", 90), NOW, path=self.path))

    def test_broken_store_never_silences(self):
        self.assertFalse(mute.muted(NOW, path=Path("/proc/nope/mute.sqlite3")))


if __name__ == "__main__":
    unittest.main()
