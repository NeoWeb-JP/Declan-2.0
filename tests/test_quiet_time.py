"""Quiet hours: weekend nights, "quiet time now" by voice, and when the morning starts."""
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from declan.turn import household_settings, quiet_time


def at(day, hour, minute=0):
    """December 2026: the 16th is a Wednesday, the 18th a Friday."""
    return datetime(2026, 12, day, hour, minute, tzinfo=timezone.utc)


class QuietTime(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(household_settings, "PATH", folder / "household.json"))
        self.enterContext(patch.object(quiet_time, "PATH", folder / "override.json"))

    def save(self, **settings):
        household_settings.save({"guest_tone": "home", **settings})

    def say(self, phrase, now):
        request = quiet_time.match(phrase)
        self.assertIsNotNone(request, phrase)
        return quiet_time.answer(request, now)


class ScheduleTests(QuietTime):
    def test_weekend_nights_have_their_own_hours(self):
        self.save(quiet_weekend=True, quiet_weekend_start="00:30", quiet_weekend_end="09:30")
        for when, quiet in ((at(17, 23), True), (at(18, 6, 59), True), (at(18, 7), False),
                            (at(18, 23, 30), False),  # Friday night starts after midnight
                            (at(19, 0, 29), False), (at(19, 0, 30), True), (at(19, 9, 29), True), (at(19, 9, 30), False),
                            (at(20, 9), True), (at(20, 9, 30), False),  # Saturday night
                            (at(20, 23), True), (at(21, 6), True), (at(21, 7), False)):  # Sunday night is a week night
            self.assertEqual(quiet_time.is_quiet(when), quiet, when)
        self.save(quiet_weekend=False)
        self.assertTrue(quiet_time.is_quiet(at(18, 23, 30)))

    def test_weekend_only_and_never(self):
        self.save(quiet_start="07:00", quiet_end="07:00", quiet_weekend=True)
        self.assertFalse(quiet_time.is_quiet(at(16, 23, 30)))
        self.assertEqual(quiet_time.next_change(at(16, 12)), at(19, 0))
        self.save(quiet_weekend=False)
        self.assertEqual(quiet_time.state(at(16, 23, 30)), {"on": False, "changes_at": None})
        self.assertEqual(self.say("when are quiet hours", at(16, 12)), "There aren't any quiet hours.")

    def test_morning_starts_at_seven_or_when_quiet_ends(self):
        self.assertEqual(quiet_time.morning(at(16, 12)), at(16, 7))
        self.save(quiet_end="06:00", quiet_weekend=True, quiet_weekend_end="09:00")
        self.assertEqual(quiet_time.morning(at(16, 6, 30)), at(16, 7))
        self.assertEqual(quiet_time.morning(at(19, 7, 30)), at(19, 9))
        self.say("quiet time until 10", at(19, 6))
        self.assertEqual(quiet_time.morning(at(19, 10, 5)), at(19, 10))

    def test_state_for_home_assistant(self):
        self.assertEqual(quiet_time.state(at(16, 22)), {"on": False, "changes_at": at(16, 23).timestamp()})
        self.assertEqual(quiet_time.state(at(16, 23)), {"on": True, "changes_at": at(17, 7).timestamp()})


class VoiceTests(QuietTime):
    def test_phrases(self):
        hours = timedelta(hours=2)
        for phrase, request in (("Quiet time now", ("on", None, None)), ("Declan, start quiet time please", ("on", None, None)),
                                ("turn on quiet hours", ("on", None, None)), ("quiet time for 2 hours", ("on", hours, None)),
                                ("quiet time for the next half an hour", ("on", timedelta(minutes=30), None)),
                                ("quiet mode until 9", ("on", None, (9, 0, "either"))),
                                ("quiet time until 9:30 pm", ("on", None, (21, 30, "exact"))),
                                ("quiet time until 21:30", ("on", None, (21, 30, "exact"))),
                                ("End quiet time.", ("off", False)), ("turn off quiet hours tonight", ("off", True)),
                                ("no quiet hours tonight", ("off", True)), ("quiet hours back to normal", ("normal",)),
                                ("when are quiet hours?", ("status",)), ("what time do quiet hours start", ("status",)),
                                ("is it quiet time", ("status",))):
            self.assertEqual(quiet_time.match(phrase), request, phrase)
        for phrase in ("quieter", "play quiet music", "be quiet", "quiet time until 25", "quiet time for 40 hours", "quiet", "",
                       "play quiet time", "what is quiet", "stop"):
            self.assertIsNone(quiet_time.match(phrase), phrase)

    def test_now_in_the_day_lasts_two_hours_and_in_the_evening_until_morning(self):
        self.assertEqual(self.say("quiet time now", at(16, 14)), "Quiet time it is, until 16:00.")
        self.assertTrue(quiet_time.is_quiet(at(16, 15, 59)))
        self.assertFalse(quiet_time.is_quiet(at(16, 16)))
        self.assertEqual(self.say("quiet time now", at(16, 20)), "Quiet time it is, until 07:00 tomorrow.")
        self.assertTrue(quiet_time.is_quiet(at(16, 21)))
        self.assertFalse(quiet_time.is_quiet(at(17, 7)))
        self.assertEqual(self.say("quiet time now", at(16, 23, 30)), "It's already quiet time, until 07:00 tomorrow.")

    def test_until_a_time_and_joining_up_with_tonight(self):
        self.assertEqual(self.say("quiet time until 9", at(16, 19)), "Quiet time it is, until 21:00.")
        self.assertEqual(self.say("quiet time for 5 hours", at(16, 19)), "Quiet time it is, until 07:00 tomorrow.")

    def test_ending_it(self):
        self.say("quiet time now", at(16, 14))
        self.assertEqual(self.say("end quiet time", at(16, 14, 30)), "Quiet time's over. Quiet hours start at 23:00.")
        self.assertFalse(quiet_time.is_quiet(at(16, 14, 31)))
        self.assertTrue(quiet_time.is_quiet(at(16, 23)))
        self.assertTrue(self.say("no quiet hours tonight", at(16, 18)).startswith("No quiet hours tonight."))
        self.assertFalse(quiet_time.is_quiet(at(17, 2)))
        self.assertTrue(quiet_time.is_quiet(at(17, 23)))  # tomorrow is back to normal
        self.assertEqual(quiet_time.next_change(at(16, 18)), at(17, 23))
        self.assertIn("already off", self.say("no quiet hours tonight", at(16, 19)))
        self.assertEqual(self.say("quiet hours back to normal", at(16, 19)),
                         "Quiet hours are back to normal. Quiet hours start at 23:00 and end at 07:00 tomorrow.")
        self.assertIn("rest of tonight", self.say("turn off quiet hours", at(17, 1)))
        self.assertFalse(quiet_time.is_quiet(at(17, 1, 1)))

    def test_status(self):
        self.assertEqual(self.say("is it quiet time", at(16, 23, 30)), "It's quiet time until 07:00 tomorrow.")

    def test_a_broken_file_changes_nothing(self):
        for text in ("nope", "[]", "{}", '{"mode": "off", "since": 5, "until": 1}', '{"mode": "x", "since": 1, "until": 9}'):
            quiet_time.PATH.write_text(text)
            self.assertTrue(quiet_time.is_quiet(at(16, 23)))

    def test_a_spoken_turn_reaches_it(self):
        from declan.core.execution_results import Outcome
        from declan.turn import turn_http_entry
        result = turn_http_entry._quiet_time(("on", timedelta(hours=1), None))
        self.assertIs(result.outcome, Outcome.CONFIRMED)
        self.assertTrue(quiet_time.is_quiet())
        self.assertIs(turn_http_entry._quiet_time(("status",)).outcome, Outcome.CHAT_ANSWER)
        with patch.object(quiet_time, "answer", side_effect=OSError):
            self.assertIs(turn_http_entry._quiet_time(("status",)).outcome, Outcome.FAILED)


if __name__ == "__main__":
    unittest.main()
