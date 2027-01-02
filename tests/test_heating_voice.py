"""FUT-90: the heating by voice, through the same script as the Settings buttons."""
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from declan.core.execution_results import Outcome
from declan.ha import heating, heating_voice
from declan.turn import conversation_turn, house_questions, turn_http_entry
from tests.test_heating import CONNECTION, SCHEDULE, STATUS

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)  # a Thursday


class FakeScript:
    """Home Assistant with the Hive script: each command changes the helpers it really changes."""

    def __init__(self):
        self.status = dict(STATUS)
        self.commands: list = []
        self.requested = 0.0
        self.works = True
        self.error: Exception | None = None

    def __call__(self, connection, path, data=None, *, timeout=8):
        if path == "/api/template":
            return dict(self.status)
        if path.startswith("/api/config/"):
            return {}
        if self.error:
            raise self.error
        if path.endswith("input_number/set_value"):
            self.requested = data["value"]
            return []
        if "/services/timer/" in path or "/services/hive/" in path:
            self.commands.append((path.rsplit("/", 1)[1], data.get("duration") or data.get("time_period")))
            if path.endswith("timer/start") and self.works:
                hours, minutes, _ = map(int, data["duration"].split(":"))
                until = NOW + timedelta(hours=hours, minutes=minutes)
                self.status.update(boost="active", boost_until=until.isoformat())
            return []
        command = data["command"]
        self.commands.append((command, self.requested) if command == "hold" else command)
        if self.works:
            self.status.update({
                "hold": {"hold": "active", "held": str(self.requested), "hold_until": "2026-12-10T15:30:00+00:00"},
                "resume": {"hold": "idle"}, "boost": {"boost": "active", "boost_until": "2026-12-10T12:30:00+00:00"},
                "stop_boost": {"boost": "idle"}}[command])
        return []


class HeatingVoiceTests(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(heating, "SETTINGS_PATH", folder / "s.json"))
        self.enterContext(patch.object(heating, "STATE_PATH", folder / "t.json"))
        self.ha = FakeScript()
        self.enterContext(patch("declan.ha.ha_reads.call", new=self.ha))

    def say(self, phrase, guest=False):
        found = house_questions.match(phrase)
        assert found is not None and found[0] == "heating", phrase
        return heating_voice.result(found[1], CONNECTION, guest=guest, now=NOW)

    def test_phrases(self):
        for phrase, request in (("Boost the heating", ("boost",)), ("give the heating a boost please", ("boost",)),
                                ("stop the boost", ("stop_boost",)), ("put the heating back on schedule", ("resume",)),
                                ("can you hold the heating at 21", ("hold", 21.0)), ("hold it at 19", ("hold", 19.0)),
                                ("set the heating to 19 and a half degrees", ("hold", 19.5)),
                                ("turn the heating up to twenty one", ("hold", 21.0)), ("set the thermostat to 20.5", ("hold", 20.5)),
                                ("turn the heating up", ("nudge", 1.0)), ("turn down the heating", ("nudge", -1.0)),
                                ("turn the heating down by 2 degrees", ("nudge", -2.0)),
                                ("when does the heating come on?", ("next",)), ("is the heating on", ("ask",)),
                                ("what's the heating set to", ("ask",))):
            self.assertEqual(heating_voice.match(phrase), request, phrase)
        for phrase in ("turn the heating off", "turn it up", "hold it", "boost", "set the lights to 20", "is Heating home", "",
                       "back to normal", "stop", "how warm is it inside", "set the volume to 20"):
            self.assertIsNone(heating_voice.match(phrase), phrase)

    def test_hold_boost_and_schedule(self):
        result = self.say("hold the heating at 21")
        self.assertEqual((result.reply, result.outcome), ("Holding the heating at 21 until 15:30.", Outcome.CONFIRMED))
        self.assertEqual(self.say("turn the heating down").reply, "Holding the heating at 20 until 15:30.")
        self.assertEqual(self.say("put the heating back on schedule").reply, "The heating's back on its schedule.")
        self.assertEqual(self.say("turn the heating up by 2 degrees").reply, "Holding the heating at 22 until 15:30.")
        self.assertEqual(self.say("boost the heating").reply, "Heating's on boost until 12:30.")
        self.assertIn("on boost until 12:30", self.say("is the heating on").reply)
        self.assertEqual(self.say("stop the boost").reply, "Boost's off.")
        self.assertEqual(self.ha.commands, [("hold", 21.0), ("hold", 20.0), "resume", ("hold", 22.0), "boost", "stop_boost"])

    def test_boost_for_a_time(self):
        for words, minutes in (("20 minutes", 20), ("an hour", 60), ("half an hour", 30), ("an hour and a half", 90),
                               ("two and a half hours", 150), ("1.5 hours please", 90), ("1 hour 15 minutes", 75),
                               ("a couple of hours", 120), ("an hour and 15 minutes", 75)):
            self.assertEqual(heating_voice.match(f"Boost the heating for {words}"), ("boost", minutes), words)
        self.assertIsNone(heating_voice.match("boost the heating for Edd"))
        self.assertEqual(self.say("boost the heating for 2 hours").reply, "Heating's on boost until 14:00.")
        self.assertEqual(self.ha.commands, [("start", "02:00:00"), ("boost_heating_on", "02:00:00")])
        self.assertIs(self.say("boost the heating for 9 hours").outcome, Outcome.REJECTED)
        self.assertIs(self.say("boost the heating for 1 hour", guest=True).outcome, Outcome.REJECTED)
        self.assertEqual(len(self.ha.commands), 2)
        self.ha.works = False  # still on the first boost
        self.assertIs(self.say("boost the heating for 20 minutes").outcome, Outcome.UNVERIFIED)

    def test_set_the_temperature(self):
        for phrase in ("set the heating temp to 21", "set heating temperature to 21 degrees", "set the temperature to 21",
                       "change the heating to 21"):
            self.assertEqual(heating_voice.match(phrase), ("hold", 21.0), phrase)
        self.ha.status["requested_min"] = 15
        self.assertIn("15 to 25", self.say("set the heating to 12").reply)

    def test_misheard_temperatures_do_nothing(self):
        for phrase in ("hold the heating at 9", "set the heating to 30", "turn the heating up by 9 degrees"):
            self.assertIs(self.say(phrase).outcome, Outcome.REJECTED)
        self.assertEqual(self.ha.commands, [])

    def test_guests_can_ask_and_boost_only(self):
        for phrase in ("hold the heating at 21", "turn the heating up", "put the heating back on schedule"):
            self.assertIs(self.say(phrase, guest=True).outcome, Outcome.REJECTED)
        self.assertEqual(self.ha.commands, [])
        self.assertIs(self.say("is the heating on", guest=True).outcome, Outcome.CHAT_ANSWER)
        self.assertIs(self.say("boost the heating", guest=True).outcome, Outcome.CONFIRMED)

    def test_a_refusal_is_the_answer_not_a_question_for_the_ai(self):
        services = SimpleNamespace(read_guest_mode=lambda: "on", ha_device_connection=lambda: CONNECTION)
        for phrase in ("Set the heating temp to 18", "boost the heating for 2 hours"):
            answer = turn_http_entry._house_question(house_questions.match(phrase), services, None)
            self.assertIn("Guest mode's on", answer.reply)
            self.assertFalse(conversation_turn.needs_agent(answer))
        services.read_guest_mode = lambda: "off"
        answer = turn_http_entry._house_question(house_questions.match("set the heating to 30"), services, None)
        self.assertFalse(conversation_turn.needs_agent(answer))
        answer = turn_http_entry._house_question(house_questions.match("Set the heating temp to 18"), services, None)
        self.assertEqual((answer.outcome, self.ha.commands), (Outcome.CONFIRMED, [("hold", 18.0)]))

    def test_never_claims_what_it_cannot_see(self):
        self.ha.works = False
        self.assertIs(self.say("boost the heating").outcome, Outcome.UNVERIFIED)
        self.ha.error = TimeoutError()
        self.assertIs(self.say("boost the heating").outcome, Outcome.UNVERIFIED)
        self.ha.error = OSError()
        self.assertIs(self.say("boost the heating").outcome, Outcome.UNAVAILABLE)
        self.assertIs(heating_voice.result(("boost",), None).outcome, Outcome.NOT_CONFIGURED)

    def test_questions(self):
        self.assertEqual(self.say("what's the heating set to").reply, "The heating's on, set to 20. It's 19.4 degrees in here.")
        self.assertIn("not running the heating schedule", self.say("when does the heating come on").reply)
        heating.save({"enabled": True, "periods": SCHEDULE})
        self.assertEqual(self.say("when does the heating come on").reply, "It comes on at 17:00, to 21 degrees.")
        night = NOW.replace(hour=23)
        self.assertEqual(heating_voice.result(("next",), CONNECTION, now=night).reply, "It comes on at 06:30 tomorrow, to 20 degrees.")
        evening = NOW.replace(hour=18)
        self.assertEqual(heating_voice.result(("next",), CONNECTION, now=evening).reply,
                         "The schedule has it at 21 now until 22:30, then 15.")


if __name__ == "__main__":
    unittest.main()
