"""What follows quiet hours: all-day events, the morning greeting, the car reminders and the integration's view."""
import unittest
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from declan.ha import announcement_mute, calendar_announcements, morning_greeting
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

    def test_mute_tonight_lasts_until_the_morning_starts(self):
        path = self.folder / "mute.sqlite3"
        for phrase in ("mute announcements tonight", "mute the calendar for tonight please", "silence announcements this evening"):
            self.assertEqual(announcement_mute.match(phrase), ("mute", "tonight"), phrase)
        friday = at(20).replace(day=18)
        self.assertEqual(announcement_mute.answer(("mute", "tonight"), friday, path=path),
                         "Calendar announcements muted until tomorrow at 09:00. Timers and alarms still ring.")
        self.assertTrue(announcement_mute.muted(at(8, 59), path=path))
        self.assertFalse(announcement_mute.muted(at(9), path=path))
        self.assertEqual(announcement_mute.mute_tonight(at(1), path=path), at(9))
        self.assertIn("until 09:00.", announcement_mute.answer(("status",), at(2), path=path))


class HelpTests(unittest.TestCase):
    def test_help_with_one_thing(self):
        from declan.turn import local_help
        for phrase, needle in (("help with the shopping list", "add 2 milk"), ("how do I use quiet time?", "quiet time now"),
                               ("what can you do with recipes", "next step"), ("help me with the heating", "boost the heating")):
            request = local_help.match(phrase)
            self.assertIsNotNone(request, phrase)
            self.assertIn(needle, local_help.answer(request, rows=[], context={}, conversation_on=False) or "")
        for phrase in ("tell me about sharks", "help with my homework", "how do i set the table"):
            self.assertIsNone(local_help.match(phrase), phrase)

    def test_the_examples_really_work(self):
        from declan.ha import guest_welcome, heating_voice, todo_lists
        from declan.turn import local_help, pantry, quiet_time
        examples = [part for _, text in local_help.TOPICS for part in text.split('"')[1::2]]
        for matcher, words in ((heating_voice.match, "heating"), (quiet_time.match, "quiet"), (announcement_mute.match, "announcements"),
                               (guest_welcome.match, "guests"), (todo_lists.match, "shopping list"), (pantry.match, "low")):
            chosen = [example for example in examples if words in example]
            self.assertTrue(chosen, words)
            for example in chosen:
                self.assertTrue(matcher(example), example)


class SettingsButtonTests(unittest.TestCase):
    def test_quiet_and_mute_buttons(self):
        from declan.voice import settings_voice_post
        from tests.test_household_settings import load_view
        view, _ = load_view()
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(household_settings, "PATH", folder / "h.json"))
        self.enterContext(patch.object(quiet_time, "PATH", folder / "q.json"))
        self.enterContext(patch.object(announcement_mute, "PATH", folder / "m.sqlite3"))

        def post(body):
            sent: list = []
            handler = SimpleNamespace(path="/api/settings/household", send_json=lambda status, data: sent.append((status, data)))
            settings_voice_post.dispatch(handler, body, **dict.fromkeys((
                "spotify_save", "ai_replace_key", "ai_save", "ai_configured", "music", "spotify_playlists",
                "playlist_handler", "opener_factory", "preview", "apply")))
            return sent[0]
        status, data = post({"quiet_now": "on"})
        self.assertEqual((status, data["quiet_now"]["on"]), (200, True))
        self.assertTrue(view.valid_quiet_now(data["quiet_now"]))
        self.assertFalse(post({"quiet_now": "off"})[1]["quiet_now"]["on"])
        self.assertFalse(post({"quiet_now": "normal"})[1]["quiet_now"]["changed"])
        for days in ("tonight", 3):
            data = post({"calendar_mute": days})[1]
            self.assertTrue(view.valid_calendar_mute(data["calendar_mute"]))
            self.assertIsNotNone(data["calendar_mute"]["until"])
        self.assertIsNone(post({"calendar_mute": 0})[1]["calendar_mute"]["until"])
        refused: tuple[dict[str, object], ...] = ({"quiet_now": "x"}, {"quiet_now": []}, {"calendar_mute": 61},
                                                  {"calendar_mute": True}, {"calendar_mute": "x"})
        for body in refused:
            self.assertEqual(post(body)[0], 400)
            self.assertFalse(view.valid_says(body))
        accepted: tuple[dict[str, object], ...] = ({"quiet_now": "off"}, {"calendar_mute": "tonight"},
                                                   {"calendar_mute": 0}, {"say_guest_welcome": True})
        for body in accepted:
            self.assertTrue(view.valid_says(body))


if __name__ == "__main__":
    unittest.main()
