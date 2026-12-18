"""Sensitive Assist confirmations: expiry, origin, replay, speaker and alias safety."""
from typing import Any
import os
import unittest
from unittest.mock import patch
from declan.turn import sensitive_confirmations as sc

class SensitiveConfirmationTests(unittest.TestCase):
    def setUp(self):
        self.now = [10.0]
        self.gate = sc.ConfirmationGate(clock=lambda: self.now[0])
        self.unknown = {"name":"Jaco","confidence":0.6}
    def check(self, session="s1", origin="assist_satellite.kitchen", phrase="run homelab shutdown", group="security", speaker=None):
        return self.gate.evaluate(session=session, origin=origin, phrase=phrase, group=group, speaker=speaker)
    def test_default_requires_confirmation(self):
        self.assertEqual(self.check()[0], "prompt")
        self.assertEqual(self.check(phrase="confirm"), ("confirmed","run homelab shutdown"))
        self.assertEqual(self.check(phrase="confirm")[0], "allow")
    def test_origin_and_session_isolation(self):
        self.check()
        self.assertEqual(self.check(origin="assist_satellite.bedroom",phrase="confirm")[0], "allow")
        self.assertEqual(self.check(session="other",phrase="confirm")[0], "allow")
        self.assertEqual(self.check(phrase="confirm")[0], "confirmed")
    def test_expiry_and_cancel(self):
        self.check()
        self.now[0] += 31
        self.assertEqual(self.check(phrase="confirm")[0], "allow")
        self.check()
        self.assertEqual(self.check(phrase="cancel")[0], "cancelled")
        self.assertEqual(self.check(phrase="confirm")[0], "allow")
    def test_missing_origin_fails_closed(self):
        self.assertEqual(self.check(origin=None)[0], "denied")
    def test_speaker_recognition_never_bypasses_confirmation(self):
        with patch.dict(os.environ, {"DECLAN_TRUSTED_SPEAKERS":"Jaco,Edd"}):
            self.assertEqual(self.check(speaker={"name":"Jaco","confidence":0.95})[0], "prompt")
            self.assertEqual(self.check(speaker={"name":"Jaco","confidence":0.7})[0], "prompt")
            self.assertEqual(self.check(speaker={"name":"Jaco","confidence":"0.99"})[0], "prompt")
            self.assertEqual(self.check(speaker={"name":"Jaco","confidence":float("nan")})[0], "prompt")
            self.assertEqual(self.check(speaker={"name":"Unknown","confidence":0.99})[0], "prompt")
    def test_owner_policy_good_night_free_security_confirmed(self):
        with patch.dict(os.environ, {}, clear=True), \
                patch("declan.turn.routine_registry.load", return_value={}):
            self.assertEqual(sc.groups(), {"guest", "security"})
            self.assertEqual(sc.sensitive_group("good night", None, {}), "night")
            self.assertEqual(self.gate.evaluate(session="s", origin="o", phrase="good night", group="night",
                                                speaker=None)[0], "allow")
            for phrase in ("run homelab shutdown", "turn off the cameras", "arm the alarm", "disarm the alarm",
                           "restart the proxmox server", "run security check", "turn off cctv"):
                with self.subTest(phrase=phrase):
                    self.assertEqual(sc.sensitive_group(phrase, None, {}), "security")
            for phrase in ("turn on the security light", "turn off the camera lamp", "good morning", "movie time"):
                with self.subTest(phrase=phrase):
                    self.assertNotEqual(sc.sensitive_group(phrase, None, {}), "security")

    def test_homelab_reports_need_no_confirmation_but_changes_do(self):
        with patch.dict(os.environ, {}, clear=True), \
                patch("declan.turn.routine_registry.load", return_value={}):
            for phrase in ("homelab report", "home lab report", "run the home lab report", "server status",
                           "what's the proxmox status", "how are the servers", "give me the homelab health score"):
                with self.subTest(phrase=phrase):
                    self.assertIsNone(sc.sensitive_group(phrase, None, {}))
            for phrase in ("run homelab shutdown", "run the server update", "run home lab update and restart", "restart the server",
                           "restart the server and give me a homelab report", "run security check"):
                with self.subTest(phrase=phrase):
                    self.assertEqual(sc.sensitive_group(phrase, None, {}), "security")

    def test_configurable_groups_and_chained_routines(self):
        with patch.dict(os.environ, {"DECLAN_SENSITIVE_ROUTINES":"night,guest,sexy,dinner,movie"}):
            self.assertEqual(sc.sensitive_group("good night and turn off the light",(("night",{}),"turn off the light"),{}),"night")
            self.assertEqual(sc.sensitive_group("bedroom mood",None,{},{"bedroom mood":"start"}),"sexy")
            self.assertEqual(sc.sensitive_group("guests have left",None,{"guests have left":"clear"}),"guest")
            self.assertEqual(sc.sensitive_group("dinner time",None,{},None,{"dinner time"}),"dinner")
    def test_good_night_respects_unchecked_confirmation_setting(self):
        routine: tuple[Any, ...]
        routine = (("night", {}), None)
        mapping = {"night": {"script": "script.good_night", "phrases": ["good night"],
                             "fields": {}, "sensitive": False}}
        with patch("declan.turn.routine_registry.load", return_value=mapping):
            self.assertIsNone(sc.sensitive_group("good night", routine, {}))
            self.assertIsNone(sc.sensitive_group("time for bed", None, {}))
        self.assertEqual(self.gate.evaluate(session="s1", origin="kitchen", phrase="good night",
                                            group=None, speaker=None)[0], "allow")

    def test_good_night_respects_checked_confirmation_setting(self):
        routine: tuple[Any, ...]
        routine = (("night", {}), None)
        mapping = {"night": {"script": "script.good_night", "phrases": ["good night"],
                             "fields": {}, "sensitive": True}}
        with patch("declan.turn.routine_registry.load", return_value=mapping):
            self.assertEqual(sc.sensitive_group("good night", routine, {}), "custom:night")
            self.assertEqual(sc.sensitive_group("time for bed", None, {}), "custom:night")

    def test_legacy_night_default_when_no_saved_mapping(self):
        with patch("declan.turn.routine_registry.load", return_value={}):
            self.assertEqual(sc.sensitive_group("good night", (("night", {}), None), {}), "night")


if __name__=="__main__":
    unittest.main()
