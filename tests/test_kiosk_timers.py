"""Timers live on the Kiosk Satellite that heard you; Declan keeps the rest."""
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from declan.core.execution_results import Outcome
from declan.ha import kiosks
from declan.timers import kiosk_timers, timers

KITCHEN = "assist_satellite.kitchen_kiosk_assist_satellite"
ROWS = [[KITCHEN, "Kitchen", "Kitchen Kiosk",
         ["number.kitchen_kiosk_assistant_volume", "sensor.kitchen_kiosk_face", "light.kitchen_kiosk_screen"]],
        ["assist_satellite.lounge_kiosk", "Lounge", "Lounge Kiosk", ["number.lounge_kiosk_assistant_volume"]],
        ["assist_satellite.garage_voice_pe", "Garage", "Voice PE", []]]


class Response:
    def __init__(self, body):
        self.body = json.dumps(body).encode()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, limit):
        return self.body


class FakeHA:
    """Two kiosks: kitchen (entity IDs match its node) and lounge (node ks-amazon-x, matched by elimination)."""

    def __init__(self, nodes=("kitchen_kiosk", "ks_amazon_x")):
        self.nodes = nodes
        self.calls: list[tuple[str, dict]] = []
        self.timers: dict[str, list[dict]] = {node: [] for node in nodes}
        self.refuse = False

    def open(self, request, timeout=None):
        path = request.full_url.split("http://ha:8123", 1)[1]
        data: dict = json.loads(request.data) if request.data else {}
        if path == "/api/template":
            return Response(ROWS)
        if path == "/api/services":
            return Response([{"domain": "light", "services": {"turn_on": {}}},
                             {"domain": "esphome", "services": {
                                 **{f"{node}_vs_start_timer": {} for node in self.nodes},
                                 **{f"{node}_vs_list_timers": {} for node in self.nodes},
                                 "kitchen_kiosk_announce": {}}}])
        self.calls.append((path, data))
        if self.refuse:
            from urllib.error import HTTPError
            from email.message import Message
            raise HTTPError(request.full_url, 400, "no", Message(), None)
        action = path.removeprefix("/api/services/esphome/").split("?")[0]
        node = next(node for node in self.nodes if action.startswith(node + "_"))
        name = action[len(node) + 1:]
        if name == "vs_list_timers":
            return Response({"changed_states": [], "service_response": {"timers": self.timers[node]}})
        if name == "vs_start_timer":
            total = data["hours"] * 3600 + data["minutes"] * 60 + data["seconds"]
            self.timers[node].append({"timer_id": f"T{len(self.calls)}", "name": data["name"].lower(),
                                      "total_seconds": total, "seconds_left": total, "is_active": True,
                                      "finished": False})
        if name == "vs_cancel_timer":
            self.timers[node] = [timer for timer in self.timers[node] if timer["timer_id"] != data["timer_id"]]
        if name in {"vs_add_time", "vs_remove_time"}:
            for timer in self.timers[node]:
                if timer["timer_id"] == data["timer_id"]:
                    change = data["hours"] * 3600 + data["minutes"] * 60 + data["seconds"]
                    timer["seconds_left"] += change if name == "vs_add_time" else -change
        return Response([])


class KioskTimerTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(patch.object(timers, "DATABASE", Path(tmp.name) / "timers.db"))
        self.enterContext(patch.dict("os.environ", {"DECLAN_HA_URL": "http://ha:8123", "DECLAN_HA_TOKEN": "t"}))
        self.enterContext(patch.object(timers, "time", return_value=1000))
        self.enterContext(patch.object(kiosk_timers, "time", return_value=1000))
        kiosks.forget()
        self.addCleanup(kiosks.forget)
        self.ha = FakeHA()
        self.output = (KITCHEN, "Kitchen")
        self.enterContext(patch.object(timers, "resolve_output", side_effect=lambda *a, **k: self.output))

    def say(self, phrase):
        return timers.handle_result(phrase, self.ha, satellite=self.output[0])

    def declan_rows(self):
        return timers._declan_rows()

    def test_nodes_are_matched_to_their_kiosks(self):
        found = kiosks.match(ROWS, ["kitchen_kiosk", "ks_amazon_x"])
        self.assertEqual([(kiosk.satellite, kiosk.node, kiosk.assistant_volume) for kiosk in found], [
            (KITCHEN, "kitchen_kiosk", "number.kitchen_kiosk_assistant_volume"),
            ("assist_satellite.lounge_kiosk", "ks_amazon_x", "number.lounge_kiosk_assistant_volume"),  # elimination
            ("assist_satellite.garage_voice_pe", None, None)])
        self.assertEqual(kiosks.match(ROWS, ["ks_kitchen_kiosk"])[0].node, "ks_kitchen_kiosk")  # by device name
        two_left = kiosks.match(ROWS, ["kitchen_kiosk", "ks_a", "ks_b"])
        self.assertIsNone(two_left[1].node)  # can't tell which: Declan keeps the lounge's timers

    def test_a_named_timer_goes_on_the_kiosk(self):
        result = self.say("set a pasta timer for 8 minutes")
        self.assertEqual((result.outcome, result.reply), (Outcome.TIMER_SET, "Set Pasta for 8 minutes. Alarm output: Kitchen."))
        self.assertIn(("/api/services/esphome/kitchen_kiosk_vs_start_timer",
                       {"name": "Pasta", "hours": 0, "minutes": 8, "seconds": 0}), self.ha.calls)
        self.assertEqual(self.declan_rows(), [])  # Declan doesn't ring it

    def test_an_unnamed_timer_is_unnamed_on_the_kiosk(self):
        self.say("set a timer for 1 hour and 30 minutes")
        self.assertIn(("/api/services/esphome/kitchen_kiosk_vs_start_timer",
                       {"name": "", "hours": 1, "minutes": 30, "seconds": 0}), self.ha.calls)
        self.assertEqual(self.say("how much time is left on the 1-hour 30-minute timer").reply,
                         "The 1-hour 30-minute timer in Kitchen has 1 hour 30 minutes left.")

    def test_braai_timers_list_adjust_and_cancel(self):
        self.say("set a boerewors timer for 12 minutes")
        self.say("set a chops timer for 8 minutes")
        self.assertEqual(self.say("set a chops timer for 5 minutes").outcome, Outcome.UNRESOLVED)  # same name
        self.assertEqual(self.say("list timers").reply, "The Chops timer in Kitchen has 8 minutes left. "
                                                         "The Boerewors timer in Kitchen has 12 minutes left.")
        self.assertEqual(self.say("increase the chops timer by 2 minutes").reply,
                         "The Chops timer in Kitchen now has 10 minutes left.")
        self.assertIn(("/api/services/esphome/kitchen_kiosk_vs_add_time",
                       {"timer_id": "T4", "hours": 0, "minutes": 2, "seconds": 0}), self.ha.calls)
        self.say("decrease the boerewors timer by 1 minute")
        self.assertEqual(self.ha.calls[-1][0], "/api/services/esphome/kitchen_kiosk_vs_remove_time")
        self.assertEqual(self.say("cancel the chops timer").reply, "Cancelled Chops.")
        self.assertEqual([timer["name"] for timer in self.ha.timers["kitchen_kiosk"]], ["boerewors"])

    def test_a_ringing_kiosk_timer_is_stopped_by_name(self):
        self.ha.timers["kitchen_kiosk"].append({"timer_id": "R1", "name": "turkey", "total_seconds": 10800,
                                                "seconds_left": 0, "is_active": False, "finished": True})
        self.assertEqual(self.say("stop the turkey timer").outcome, Outcome.TIMER_STOPPED)
        self.assertEqual(self.ha.timers["kitchen_kiosk"], [])

    def test_kiosk_and_declan_timers_listed_together(self):
        self.output = ("assist_satellite.garage_voice_pe", "Garage")  # not a kiosk: Declan keeps it
        self.say("set a glue timer for 30 minutes")
        self.assertEqual(len(self.declan_rows()), 1)
        self.output = (KITCHEN, "Kitchen")
        self.say("set a tea timer for 4 minutes")
        self.assertEqual(self.say("list timers").reply, "The Tea timer in Kitchen has 4 minutes left. "
                                                         "The Glue timer in Garage has 30 minutes left.")
        self.assertEqual(self.say("cancel the glue timer").reply, "Cancelled Glue.")
        self.assertEqual(self.declan_rows(), [])

    def test_a_refusing_kiosk_leaves_the_timer_with_declan(self):
        self.ha.refuse = True
        result = self.say("set an oven timer for 20 minutes")
        self.assertEqual(result.outcome, Outcome.TIMER_SET)
        self.assertEqual([row["name"] for row in self.declan_rows()], ["Oven"])

    def test_switched_off(self):
        with patch.dict("os.environ", {"DECLAN_KIOSK_TIMERS": "off"}):
            self.say("set a pasta timer for 8 minutes")
        self.assertEqual(self.ha.calls, [])
        self.assertEqual([row["name"] for row in self.declan_rows()], ["Pasta"])

    def test_reminders_stay_with_declan(self):
        with patch("declan.timers.reminders.parse", return_value=("set", "reminder: bins", 1600)):
            self.assertEqual(self.say("remind me in 10 minutes to put the bins out").outcome, Outcome.TIMER_SET)
        self.assertFalse(any("vs_start_timer" in path for path, _ in self.ha.calls))


if __name__ == "__main__":
    unittest.main()
