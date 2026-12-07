"""FUT-07: Kiosk Satellite Ground Control's Voice Match personalises Declan.

Who is talking reaches the AI agent, "my usual", and "what's on my calendar".
Recognition never permits anything: it is not a trusted speaker.
"""
import sqlite3
import unittest
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from declan.ai import conversation_agent
from declan.core.execution_results import Outcome
from declan.turn import heard_person, line_freshness, sensitive_confirmations, usual
from declan.turn.turn_dispatch_orchestration import DispatchResult

EVENING = datetime(2026, 12, 7, 19, 0, tzinfo=timezone.utc)


def kiosk(name):
    return {"heard": {"via": "ground_control", "name": name}}


class HeardPersonTests(unittest.TestCase):
    def test_reads_ground_control_only_from_assist(self):
        self.assertEqual(heard_person.from_body(kiosk("Jaco"), source="assist").name, "Jaco")
        self.assertEqual(heard_person.from_body(kiosk("Jaco"), source="assist").key, "jaco")
        self.assertIsNone(heard_person.from_body(kiosk("Jaco"), source="browser_keyboard").name)
        self.assertIsNone(heard_person.from_body({"heard": {"name": "Jaco"}}, source="assist").name)

    def test_an_unknown_voice_on_a_voice_match_kiosk(self):
        for name in ("", "unknown", "unavailable", "  ", "<script>", "1234"):
            heard = heard_person.from_body(kiosk(name), source="assist")
            self.assertIsNone(heard.name, name)
            self.assertTrue(heard.unrecognised, name)
        self.assertFalse(heard_person.from_body({}, source="assist").unrecognised)  # not a kiosk at all

    def test_recognition_never_skips_a_confirmation(self):
        self.assertFalse(hasattr(sensitive_confirmations, "trusted_speaker"))
        gate = sensitive_confirmations.ConfirmationGate()
        decision, _ = gate.evaluate(session="s", origin="kitchen", phrase="run open garage", group="security",
                                    speaker=heard_person.record(kiosk("Jaco")))
        self.assertEqual(decision, "prompt")

    def test_history_record_is_the_recognised_name(self):
        self.assertEqual(heard_person.record(kiosk("Jaco")), {"name": "Jaco"})
        self.assertIsNone(heard_person.record(kiosk("")))
        self.assertIsNone(heard_person.record({}))


class AgentContextTests(unittest.TestCase):
    def build(self, heard, utterance="turn on the lights"):
        payload, _ = conversation_agent.build_context(
            utterance, you_are_in="Lounge", dialogue=[], devices=[], areas={"Lounge"}, music_rooms=set(),
            routines=(), heard=heard)
        return payload

    def test_the_agent_hears_who_is_talking(self):
        payload = self.build(heard_person.Heard("Jaco", kiosk=True))
        self.assertEqual((payload["speaking"], payload["unrecognised_voice"]), ("Jaco", False))
        payload = self.build(heard_person.Heard(None, kiosk=True))
        self.assertEqual((payload["speaking"], payload["unrecognised_voice"]), (None, True))
        payload = self.build(None, utterance="where is peru")
        self.assertEqual((payload["speaking"], payload["unrecognised_voice"]), (None, False))
        self.assertIn("A name is never permission", conversation_agent.instructions())


class PersonalUsualTests(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.path = folder / "usuals.sqlite3"
        self.enterContext(patch.object(usual, "PATH", self.path))
        self.enterContext(patch.object(line_freshness, "PATH", folder / "fresh.sqlite3"))
        self.enterContext(patch.object(line_freshness, "_start_top_up", Mock()))

    def test_my_usual_is_mine_and_the_room_usual_is_the_fallback(self):
        self.assertTrue(usual.personal("my usual for the lounge in the evening is lamps to 40%"))
        self.assertFalse(usual.personal("the usual for here is kitchen lights on"))
        usual.save("lounge", "evening", ["lamps to 40%"])
        usual.save("lounge", "evening", ["play braai music"], person="jaco")
        self.assertEqual(usual.find("lounge", EVENING, person="jaco"), ("evening", ["play braai music"]))
        self.assertEqual(usual.find("lounge", EVENING, person="edd"), ("evening", ["lamps to 40%"]))
        self.assertEqual(usual.find("lounge", EVENING), ("evening", ["lamps to 40%"]))
        self.assertEqual({row.get("person", "") for row in usual.listing()}, {"", "jaco"})

    def test_answers_say_your_usual(self):
        request = usual.match("my usual for the lounge in the evening is play braai music")
        reply = usual.answer(request, here="lounge", person="jaco")
        self.assertIn("The usual for your lounge in the evening: play braai music.", reply)
        self.assertIsNone(usual.get("lounge", "evening"))
        self.assertTrue(usual.forget("lounge", "evening", person="jaco"))

    def test_running_uses_the_speakers_usual(self):
        usual.save("lounge", "any", ["lamps on"])
        usual.save("lounge", "any", ["play jazz"], person="edd")
        dispatch = Mock(return_value=DispatchResult("Done.", Outcome.CONFIRMED, *([None] * 7)))
        usual.run("lounge", dispatch, person="edd", moment=EVENING)
        dispatch.assert_called_once_with("play jazz")

    def test_room_usuals_from_before_are_kept_for_the_household(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("CREATE TABLE usuals (room TEXT NOT NULL, window TEXT NOT NULL, steps TEXT NOT NULL, "
                       "saved_at REAL NOT NULL, PRIMARY KEY (room, window))")
            db.execute("INSERT INTO usuals VALUES ('kitchen', 'any', '[\"kitchen lights on\"]', 1)")
        self.assertEqual(usual.find("kitchen", EVENING, person="jaco"), ("any", ["kitchen lights on"]))
        self.assertEqual(usual.listing()[0], {"room": "kitchen", "window": "any", "steps": ["kitchen lights on"],
                                              "saved_at": 1})


class MyCalendarTests(unittest.TestCase):
    def test_phrases(self):
        from declan.ha import briefing
        for phrase, day in (("what's on my calendar", 0), ("what's on my calendar tomorrow", 1),
                            ("what have I got on tomorrow", 1), ("what do I have today", 0),
                            ("am I busy tomorrow", 1), ("read me our calendar", 0)):
            self.assertEqual(briefing.match(phrase), ("calendar", day), phrase)
        self.assertEqual(briefing.match("what's on today"), ("briefing",))

    def test_private_for_guests_and_reads_tomorrow(self):
        from declan.ha import briefing
        self.assertIn("private", briefing.result(("calendar", 0), object(), guest=True).reply)
        with patch.object(briefing, "calendar", return_value="Nothing on the calendar tomorrow.") as read:
            self.assertEqual(briefing.result(("calendar", 1), object(), guest=False).reply,
                             "Nothing on the calendar tomorrow.")
        self.assertEqual(read.call_args.kwargs["day"], 1)


class KioskPeopleTests(unittest.TestCase):
    def test_reads_the_kiosks_speaker_sensor(self):
        import sys
        from types import ModuleType
        entries = [SimpleNamespace(platform="esphome", entity_id="sensor.kitchen_kiosk_face"),
                   SimpleNamespace(platform="esphome", entity_id="sensor.kitchen_kiosk_speaker")]
        registry = ModuleType("homeassistant.helpers.entity_registry")
        setattr(registry, "async_get", lambda hass: "registry")
        setattr(registry, "async_entries_for_device", lambda reg, device: entries if device == "kitchen" else [])
        helpers = ModuleType("homeassistant.helpers")
        setattr(helpers, "entity_registry", registry)
        modules = {"homeassistant": ModuleType("homeassistant"), "homeassistant.helpers": helpers,
                   "homeassistant.helpers.entity_registry": registry}
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "kiosk_people", Path(__file__).resolve().parents[1] / "custom_components/declan_two/kiosk_people.py")
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        states: dict[str, SimpleNamespace] = {}
        hass = SimpleNamespace(states=SimpleNamespace(get=lambda entity: states.get(entity)))
        with patch.dict(sys.modules, modules):
            states["sensor.kitchen_kiosk_speaker"] = SimpleNamespace(state="Jaco")
            self.assertEqual(module.kiosk_person(hass, "kitchen"), {"via": "ground_control", "name": "Jaco"})
            states["sensor.kitchen_kiosk_speaker"] = SimpleNamespace(state="")
            self.assertEqual(module.kiosk_person(hass, "kitchen"), {"via": "ground_control", "name": ""})
            states["sensor.kitchen_kiosk_speaker"] = SimpleNamespace(state="unavailable")
            self.assertIsNone(module.kiosk_person(hass, "kitchen"))
            self.assertIsNone(module.kiosk_person(hass, "bedroom"))
            self.assertIsNone(module.kiosk_person(hass, None))


if __name__ == "__main__":
    unittest.main()


class CaptureTranscriptTests(unittest.TestCase):
    """The capture level still rides on the transcript for duplicate-capture arbitration."""

    def load(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "transcript_metadata",
            Path(__file__).resolve().parents[1] / "custom_components/declan_two/transcript_metadata.py")
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_capture_survives_until_text_is_changed(self):
        module = self.load()
        text = module.transcript_for_ha("lights on", {"duration": 1.5, "rms": 0.2})
        self.assertEqual(module.capture_payload(text), {"capture": {"duration": 1.5, "rms": 0.2}})
        self.assertEqual(module.capture_payload(text.lower()), {})
        self.assertEqual(module.capture_payload("plain"), {})

    def test_bad_capture_values_are_dropped(self):
        module = self.load()
        text = module.transcript_for_ha("x", {"rms": float("nan"), "duration": -1, "": 1, "level": True, "ok": 2})
        self.assertEqual(module.capture_payload(text), {"capture": {"ok": 2}})
