"""FUT-80: each recognised face after 07:00 gets a greeting, today's calendar and weather, and a music offer.

FUT-07: once a day per person, not once a day for the house.
"""
import json
import os
import unittest
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from declan.ha import house_info, morning_greeting as morning

UTC = timezone.utc
def FIRST(lines):
    return lines[0]  # pick the first sass line, so replies are predictable

KITCHEN = ["sensor.kitchen_kiosk_face", "Jaco", "", "assist_satellite.kitchen_kiosk", "device-kitchen"]


class Response:
    def __init__(self, body):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, limit):
        return json.dumps(self.body).encode()


class FakeHA:
    def __init__(self, faces=None, *, guest="off", listens=True, music=0):
        self.faces = [list(KITCHEN)] if faces is None else faces
        self.guest, self.listens, self.music = guest, listens, music
        self.calls = []

    def open(self, request, timeout=None):
        path = request.full_url.removeprefix("http://ha")
        data = json.loads(request.data) if request.data else {}
        self.calls.append((path, data))
        if path == "/api/template" and "volume_level" in data["template"]:
            return Response([])  # FUT-10: no music playing in these rooms
        if path == "/api/template" and "_face" in data["template"]:
            return Response({"faces": self.faces, "guest": self.guest, "music": self.music})
        if path == "/api/template" and "states.calendar" in data["template"]:
            return Response(["calendar.family"])
        if path.startswith("/api/services/calendar/"):
            return Response({"service_response": {"calendar.family": {"events": [
                {"start": "2026-12-07T10:30:00+00:00", "summary": "Dentist"}]}}})
        if path.startswith("/api/services/weather/"):
            return Response({"service_response": {"weather.home": {"forecast": [
                {"condition": "rainy", "temperature": 9, "templow": 3}]}}})
        if path.startswith("/api/services/assist_satellite/"):
            return Response([])
        raise AssertionError(path)

    def spoken(self):
        return [(path.rsplit("/", 1)[1], data) for path, data in self.calls if "/assist_satellite/" in path]


class MorningGreetingTests(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(house_info, "PATH", folder / "house-info.json"))
        self.enterContext(patch.object(morning, "PATH", folder / "morning.sqlite3"))
        self.enterContext(patch.dict(os.environ, {key: "" for key in house_info.ENVIRONMENT.values()}
                                     | {"DECLAN_WEATHER_ENTITY": "weather.home"}))
        self.listens = True
        self.enterContext(patch.object(morning.satellites, "from_connection", side_effect=lambda connection: [
            {"entity_id": "assist_satellite.kitchen_kiosk", "capabilities": {"reply": self.listens}}]))

    def at(self, ha, year, month, day, hour, minute):
        return morning.due(("http://ha", {}, ha), now=datetime(year, month, day, hour, minute, tzinfo=UTC),
                           choose=FIRST)

    def test_greets_once_with_calendar_weather_and_music_offer(self):
        ha = FakeHA()
        self.assertEqual(self.at(ha, 2026, 12, 7, 6, 59), "")  # before 07:00
        text = self.at(ha, 2026, 12, 7, 7, 12)
        self.assertEqual(text, "Morning, Jaco. Look who's up. On the calendar: Dentist at 10:30. "
                               "Today: rain, a high of 9 and a low of 3. Shall I put some music on everywhere?")
        self.assertEqual(ha.spoken(), [("start_conversation", {"entity_id": "assist_satellite.kitchen_kiosk",
                                                               "start_message": text, "preannounce": False})])
        self.assertEqual(self.at(ha, 2026, 12, 7, 8, 0), "")  # once a day for Jaco
        ha.faces = [["sensor.lounge_kiosk_face", "Edd", "", "assist_satellite.lounge_kiosk", "device-lounge"]]
        edd = self.at(ha, 2026, 12, 7, 8, 30)  # Edd wasn't there: his own greeting, briefing included
        self.assertTrue(edd.startswith("Morning, Edd.") and "Dentist" in edd, edd)
        self.assertEqual(self.at(ha, 2026, 12, 7, 9, 0), "")  # and once for Edd
        ha.faces = [list(KITCHEN)]
        self.assertTrue(self.at(ha, 2026, 12, 8, 7, 0))  # next morning again

    def test_once_a_day_even_after_a_restart_on_another_kiosk_or_when_speaking_failed(self):
        ha = FakeHA()
        self.assertTrue(self.at(ha, 2026, 12, 7, 7, 5))
        ha.faces = [["sensor.lounge_kiosk_face", "Jaco", "", "assist_satellite.lounge_kiosk", "device-lounge"]]
        for minute in (6, 30, 59):
            self.assertEqual(self.at(ha, 2026, 12, 7, 9, minute), "")
        self.assertEqual(len(ha.spoken()), 1)
        class Mute(FakeHA):
            def open(self, request, timeout=None):
                if "assist_satellite" in request.full_url:
                    raise OSError("down")
                return super().open(request, timeout)
        broken = Mute()
        self.assertEqual(self.at(broken, 2026, 12, 8, 7, 0), "")  # couldn't speak: the day is still used up
        self.assertEqual(self.at(FakeHA(), 2026, 12, 8, 7, 1), "")

    def test_nobody_recognised_or_after_noon_or_switched_off(self):
        for face in ("", "unknown", "unavailable"):
            with self.subTest(face=face):
                self.assertEqual(self.at(FakeHA([[*KITCHEN[:1], face, "", *KITCHEN[3:]]]), 2026, 12, 7, 7, 30), "")
        self.assertEqual(self.at(FakeHA(), 2026, 12, 7, 12, 0), "")
        house_info.save({"morning_greeting": False})
        self.assertEqual(self.at(FakeHA(), 2026, 12, 7, 7, 30), "")

    def test_everyone_in_view_is_greeted(self):
        ha = FakeHA([["sensor.kitchen_kiosk_face", "Jaco", "Jaco, Edd", "assist_satellite.kitchen_kiosk", "d"]])
        self.assertTrue(self.at(ha, 2026, 12, 7, 7, 30).startswith("Morning, Jaco and Edd."))
        self.assertEqual(self.at(ha, 2026, 12, 7, 8, 0), "")  # both used up together

    def test_only_the_people_not_yet_greeted_are_named(self):
        ha = FakeHA()
        self.at(ha, 2026, 12, 7, 7, 10)
        ha.faces = [["sensor.kitchen_kiosk_face", "Jaco", "Jaco, Edd", "assist_satellite.kitchen_kiosk", "d"]]
        self.assertTrue(self.at(ha, 2026, 12, 7, 7, 40).startswith("Morning, Edd."))

    def test_the_music_offer_answers_the_latest_greeting(self):
        ha = FakeHA()
        self.at(ha, 2026, 12, 7, 7, 10)
        self.assertEqual(morning.answer("no", None, now=datetime(2026, 12, 7, 7, 11, tzinfo=UTC).timestamp()), ("no",))
        ha.faces = [["sensor.lounge_kiosk_face", "Edd", "", "assist_satellite.lounge_kiosk", "device-lounge"]]
        self.at(ha, 2026, 12, 7, 9, 0)
        with patch.object(morning, "time_now", return_value=datetime(2026, 12, 7, 9, 1, tzinfo=UTC).timestamp()):
            self.assertIsNone(morning.answer("yes", "assist_satellite.kitchen_kiosk"))  # Edd was asked in the lounge
            self.assertEqual(morning.answer("yes", "assist_satellite.lounge_kiosk"), ("yes", "something good"))

    def test_guest_mode_keeps_the_calendar_private(self):
        text = self.at(FakeHA(guest="on"), 2026, 12, 7, 7, 30)
        self.assertNotIn("Dentist", text)
        self.assertIn("Today: rain", text)

    def test_announces_when_the_satellite_cannot_listen(self):
        self.listens = False
        ha = FakeHA()
        self.at(ha, 2026, 12, 7, 7, 30)
        self.assertEqual([name for name, _ in ha.spoken()], ["announce"])

    def test_answers_to_the_offer(self):
        self.at(FakeHA(), 2026, 12, 7, 7, 30)
        asked = datetime(2026, 12, 7, 7, 30, tzinfo=UTC).timestamp()
        self.assertIsNone(morning.answer("yes", "assist_satellite.lounge_kiosk", now=asked))  # another room
        self.assertIsNone(morning.answer("turn on the lights", "assist_satellite.kitchen_kiosk", now=asked))
        self.assertEqual(morning.answer("Yes please, Declan.", "assist_satellite.kitchen_kiosk", now=asked + 30),
                         ("yes", "something good"))
        self.assertIsNone(morning.answer("yes", "assist_satellite.kitchen_kiosk", now=asked + 40))  # only once

    def test_answer_names_the_music_or_says_no_and_expires(self):
        asked = datetime(2026, 12, 7, 7, 30, tzinfo=UTC).timestamp()
        house_info.save({"morning_music": "Afrikaans"})
        self.at(FakeHA(), 2026, 12, 7, 7, 30)
        self.assertEqual(morning.answer("ja", "device-kitchen", now=asked), ("yes", "Afrikaans"))
        for day, phrase, expected in ((8, "yes, play some jazz", ("yes", "some jazz")),
                                      (9, "nah, not now", ("no",)), (10, "sure", None)):
            with self.subTest(phrase=phrase):
                self.at(FakeHA(), 2026, 12, day, 7, 30)
                moment = datetime(2026, 12, day, 7, 30, tzinfo=UTC).timestamp()
                late = moment + morning.OFFER_SECONDS + 1 if expected is None else moment
                self.assertEqual(morning.answer(phrase, None, now=late), expected)

    def test_no_store_means_no_offer(self):
        self.assertIsNone(morning.answer("yes", None))


class NoDoubleGoodMorningTests(MorningGreetingTests):
    """FUT-82: the routine, a sunrise and the face greeting don't repeat each other."""

    def test_after_the_good_morning_routine_briefed_only_the_music_offer(self):
        morning.note("routine", briefed=True, now=datetime(2026, 12, 7, 7, 5, tzinfo=UTC).timestamp())
        text = self.at(FakeHA(), 2026, 12, 7, 7, 30)
        self.assertEqual(text, "Morning, Jaco. Look who's up. Shall I put some music on everywhere?")

    def test_after_the_routine_with_music_already_on_nothing_is_said(self):
        morning.note("routine", briefed=True, now=datetime(2026, 12, 7, 7, 5, tzinfo=UTC).timestamp())
        ha = FakeHA(music=1)
        self.assertEqual(self.at(ha, 2026, 12, 7, 7, 30), "")
        self.assertEqual(ha.spoken(), [])
        self.assertEqual(self.at(FakeHA(), 2026, 12, 7, 8, 0), "")  # and the day is used up

    def test_after_a_sunrise_the_briefing_is_still_given_but_not_music_over_music(self):
        morning.note("sunrise", briefed=False, now=datetime(2026, 12, 7, 6, 45, tzinfo=UTC).timestamp())
        text = self.at(FakeHA(music=1), 2026, 12, 7, 7, 30)
        self.assertIn("Today: rain", text)
        self.assertNotIn("music", text)
        self.assertIsNone(morning.answer("yes", None, now=datetime(2026, 12, 7, 7, 30, tzinfo=UTC).timestamp()))

    def test_the_routine_after_the_face_greeting_skips_its_briefing(self):
        from declan.core.execution_results import ExecutionResult, Outcome
        from declan.ha import briefing
        from declan.turn import routine_execution_dispatch as dispatch
        self.at(FakeHA(), 2026, 12, 7, 7, 30)
        done = ExecutionResult("Good morning.", Outcome.REPORTED_SUCCESS)
        with patch.object(morning, "_today", return_value=("2026-12-07", 0.0)), \
                patch.object(briefing, "for_good_morning", return_value="Today: sunny.") as brief:
            self.assertIs(dispatch._with_briefing(done, "conn", {"guest_mode": "off"}), done)
        brief.assert_not_called()

    def test_a_new_day_starts_fresh(self):
        morning.note("routine", briefed=True, now=datetime(2026, 12, 6, 7, 5, tzinfo=UTC).timestamp())
        self.assertIn("Today: rain", self.at(FakeHA(), 2026, 12, 7, 7, 30))


class TurnWiringTests(unittest.TestCase):
    def test_yes_plays_everywhere_and_no_gets_a_line(self):
        from declan.turn import turn_http_entry
        played = []

        def dispatch(phrase):
            played.append(phrase)
            return "played"
        self.assertEqual(turn_http_entry._morning_answer(("yes", "Afrikaans"), dispatch), "played")
        self.assertEqual(played, ["play Afrikaans everywhere"])
        with patch.object(morning, "no_thanks", return_value="Fine. Silence it is."):  # no background line writer
            result = turn_http_entry._morning_answer(("no",), played.append)
        self.assertTrue(result.reply)


if __name__ == "__main__":
    unittest.main()
