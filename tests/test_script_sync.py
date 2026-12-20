"""FUT-62: HA script sync. HA is master; nothing is written without a confirmed request."""
import importlib.util
import json
import re
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import ModuleType, SimpleNamespace
from typing import ClassVar
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[1]
COMPONENT = ROOT / "custom_components/declan_two"


def load(name):
    spec = importlib.util.spec_from_file_location(f"declan_two_fixture.{name}", COMPONENT / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


sync = load("script_sync")
A = {"alias": "Declan - Good Night", "sequence": [{"action": "light.turn_off", "target": {"entity_id": "light.x"}}]}
A_REFORMATTED = {"alias": "Declan - Good Night",
                 "sequence": [{"action": "light.turn_off", "target": {"entity_id": "light.x"}}]}
B = {"alias": "Declan - Good Night", "sequence": [{"action": "light.turn_off", "target": {"entity_id": "light.y"}}]}
C = {"alias": "Declan - Good Night", "sequence": []}


class LogicTests(unittest.TestCase):
    def test_formatting_only_differences_are_in_sync(self):
        folded = {"alias": "x", "wait_template": "{{ a\n   and b }}\n"}
        flat = {"alias": "x", "wait_template": "{{ a and b }}"}
        self.assertEqual(sync.fingerprint(folded), sync.fingerprint(flat))
        self.assertEqual(sync.state(A, A_REFORMATTED, None), "in_sync")

    def test_states(self):
        base = {"repo": sync.fingerprint(A), "ha": sync.fingerprint(A)}
        self.assertEqual(sync.state(A, None, base), "missing")
        self.assertEqual(sync.state(A, B, base), "ha_changed")        # HA edited, repo not
        self.assertEqual(sync.state(B, A, base), "repo_changed")      # release changed, HA not
        self.assertEqual(sync.state(B, C, base), "both_changed")
        self.assertEqual(sync.state(A, B, None), "different")         # no earlier sync

    def test_matching_by_alias_then_slug(self):
        live = {"my_night": "declan - good night", "other": "Something else"}
        self.assertEqual(sync.object_id("Declan - Good Night", live), "my_night")
        self.assertEqual(sync.object_id("Declan - Sexy Time Controller", live), "declan_sexy_time_controller")

    def test_report_and_merge(self):
        rows = sync.report({"good_night.script.yaml": ("Declan - Good Night", A)},
                           {"declan_good_night": ("Declan - Good Night", B)},
                           {"good_night.script.yaml": {"repo": sync.fingerprint(A), "ha": sync.fingerprint(A)}})
        self.assertEqual([(row["entity_id"], row["state"]) for row in rows],
                         [("script.declan_good_night", "ha_changed")])
        self.assertEqual(sync.merge_script({"keep": {"alias": "k"}}, "new", A), {"keep": {"alias": "k"}, "new": A})
        self.assertEqual(sync.merge_script(None, "new", A), {"new": A})
        with self.assertRaises(ValueError):
            sync.merge_script(["not", "a", "mapping"], "new", A)
        self.assertIn("+++ home-assistant/x", sync.unified_diff("a: 1\n", "a: 2\n", "x"))

    def test_shipped_scripts_match_the_repo_copies(self):
        shipped = sorted(path.name for path in (COMPONENT / "declan_scripts").glob("*.script.yaml"))
        self.assertEqual(shipped, sorted(path.name for path in (ROOT / "home_assistant").glob("*.script.yaml")))
        for name in shipped:
            with self.subTest(name=name):
                self.assertEqual((COMPONENT / "declan_scripts" / name).read_text(),
                                 (ROOT / "home_assistant" / name).read_text())
        automations = list((COMPONENT / "declan_scripts").glob("*.automation.yaml"))
        self.assertGreater(len(automations), 10)
        for path in automations:
            with self.subTest(name=path.name):
                text = path.read_text()
                self.assertEqual(text, (ROOT / "home_assistant" / path.name).read_text())
                self.assertRegex(text, r"(?m)^id: ")

    def test_nothing_private_is_in_the_public_repo(self):
        private = re.compile(r"nabu\.casa|webhook_id|alarm_control_panel|person\.|\b(?:\d{1,3}\.){3}\d{1,3}\b"
                             r"|psl_\d|borough|adhd|(?<![a-z0-9])[a-z0-9]{17}_(?:battery|vehicle)"
                             r"|config_entry_id: (?!CHARGER_ENTRY_ID)")
        for folder in (COMPONENT / "declan_scripts", ROOT / "home_assistant"):
            for path in folder.glob("*.yaml"):
                with self.subTest(path=str(path)):
                    self.assertIsNone(private.search(path.read_text()))

    def test_private_values_are_masked_and_filled(self):
        car = "ab1cdefghjk234567"
        names = [f"sensor.{car}_battery", "sensor.phone_battery", "binary_sensor.psl_42_cable_status",
                 "notify.mobile_app_edds_phone", "notify.mobile_app_other"]
        values = sync.private_values(names, ["01FAKEENTRY"])
        self.assertEqual(values, {"CAR_ID": car, "CHARGER_ID": "psl_42", "EDDS_PHONE_ID": "edds_phone",
                                  "CHARGER_ENTRY_ID": "01FAKEENTRY"})
        live = {"a": [f"{{{{ states('sensor.{car}_battery') }}}}", {"config_entry_id": "01FAKEENTRY"}], "n": 1}
        repo = {"a": ["{{ states('sensor.CAR_ID_battery') }}", {"config_entry_id": "CHARGER_ENTRY_ID"}], "n": 1}
        self.assertEqual(sync.mask(live, values), repo)
        self.assertEqual(sync.fill(repo, values), live)
        with self.assertRaisesRegex(ValueError, "CAR_ID"):
            sync.fill(repo, {})
        # Two cars: can't tell which, so neither is used.
        self.assertNotIn("CAR_ID", sync.private_values([*names, "sensor.zz1cdefghjk234567_battery"]))

    def test_automations_match_by_id_then_alias(self):
        repo = {"bins.automation.yaml": ("Bins", {"id": "1", "alias": "Bins", "actions": []})}
        same = {"id": "9", "alias": "bins", "actions": []}
        row = sync.automation_report(repo, {"9": ("bins", same, "automation.old_name")}, {})[0]
        self.assertEqual((row["target"], row["entity_id"]), ("9", "automation.old_name"))
        renamed = {"id": "1", "alias": "Bins", "actions": []}
        row = sync.automation_report(repo, {"1": ("Bins", renamed, "automation.x"), "9": ("bins", same, "automation.y")}, {})[0]
        self.assertEqual((row["target"], row["state"]), ("1", "in_sync"))
        self.assertEqual(sync.automation_report(repo, {}, {})[0]["state"], "missing")

    def test_merge_automation_keeps_order_and_the_live_id(self):
        existing = [{"id": "1", "alias": "a"}, {"id": "2", "alias": "b"}, {"id": "3", "alias": "c"}]
        merged = sync.merge_automation(existing, "2", {"id": "7", "alias": "new"})
        self.assertEqual(merged, [existing[0], {"id": "2", "alias": "new"}, existing[2]])
        self.assertEqual(len(sync.merge_automation(existing, "4", {"alias": "d"})), 4)
        for bad in ({"a": 1}, [{"id": "2"}, {"id": "2"}]):
            with self.assertRaises(ValueError):
                sync.merge_automation(bad, "2", {"alias": "new"})


def stub_modules():
    """Minimal aiohttp/HA stand-ins: YAML is JSON here, storage is in memory."""
    web = SimpleNamespace(json_response=lambda payload, status=200, headers=None: {"payload": payload, "status": status},
                          HTTPForbidden=type("HTTPForbidden", (Exception,), {}))
    ha_yaml = SimpleNamespace(parse_yaml=json.loads, dump=lambda value: json.dumps(value, sort_keys=True, indent=1))

    class Store:
        saved: ClassVar[dict] = {}

        def __init__(self, hass, version, key):
            self.key = key

        async def async_load(self):
            return dict(Store.saved)

        async def async_save(self, data):
            Store.saved = dict(data)
    util = ModuleType("homeassistant.util")
    util.yaml = ha_yaml  # type: ignore[attr-defined]
    return {"aiohttp": SimpleNamespace(web=web), "homeassistant": SimpleNamespace(),
            "homeassistant.components": SimpleNamespace(),
            "homeassistant.components.http": SimpleNamespace(HomeAssistantView=object),
            "homeassistant.util": util, "homeassistant.util.yaml": ha_yaml,
            "homeassistant.helpers": SimpleNamespace(),
            "homeassistant.helpers.storage": SimpleNamespace(Store=Store)}, Store


class ViewTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        modules, self.Store = stub_modules()
        self.enterContext(patch.dict("sys.modules", modules))
        sys.modules["declan_two_fixture"] = ModuleType("declan_two_fixture")
        sys.modules["declan_two_fixture"].__path__ = []  # type: ignore[attr-defined]
        sys.modules["declan_two_fixture.script_sync"] = sync
        self.view_module = load("script_sync_view")
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.scripts = folder / "declan_scripts"
        self.scripts.mkdir()
        (self.scripts / "good_night.script.yaml").write_text(json.dumps(A))
        self.view_module.FOLDER = self.scripts
        self.scripts_yaml = folder / "scripts.yaml"
        self.automations_yaml = folder / "automations.yaml"
        self.entities: dict = {}
        self.entity_ids: list = []
        self.reload = AsyncMock(side_effect=self.reload_scripts)
        self.hass = SimpleNamespace(
            data={"script": SimpleNamespace(entities=self.entities.values())},
            config=SimpleNamespace(path=lambda name: str(folder / name)),
            services=SimpleNamespace(async_call=self.reload, async_services=lambda: {"notify": {}}),
            states=SimpleNamespace(async_entity_ids=lambda: list(self.entity_ids)),
            config_entries=SimpleNamespace(async_entries=lambda domain: []),
            async_add_executor_job=self.executor)
        self.Store.saved = {}

    async def executor(self, function, *args):
        return function(*args)

    async def reload_scripts(self, domain, service, blocking=False):
        if domain == "automation":
            self.hass.data["automation"] = SimpleNamespace(entities=[
                SimpleNamespace(entity_id=f"automation.a{item['id']}", raw_config=item)
                for item in json.loads(self.automations_yaml.read_text())])
            return
        data = json.loads(self.scripts_yaml.read_text()) if self.scripts_yaml.exists() else {}
        self.entities.clear()
        for object_id, config in data.items():
            self.entities[object_id] = SimpleNamespace(entity_id="script." + object_id, raw_config=config)
        self.hass.data["script"] = SimpleNamespace(entities=list(self.entities.values()))

    def request(self, body=None, admin=True):
        hass = self.hass

        class Request(dict):
            app = {"hass": hass}  # noqa: RUF012
            content_type = "application/json"
            content_length = 60

            async def json(self):
                return body
        return Request(hass_user=SimpleNamespace(is_admin=admin))

    async def get_rows(self):
        result = await self.view_module.DeclanScriptSyncView().get(self.request())
        return result["payload"]["scripts"]

    async def test_missing_script_is_created_with_confirmation_and_verified(self):
        self.assertEqual((await self.get_rows())[0]["state"], "missing")
        view = self.view_module.DeclanScriptSyncView()
        result = await view.post(self.request({"action": "apply", "file": "good_night.script.yaml"}))
        self.assertEqual(result["payload"]["result"], "applied")
        self.assertIsNone(result["payload"]["backup"])  # there was no scripts.yaml to back up
        self.assertEqual(json.loads(self.scripts_yaml.read_text()), {"declan_good_night": A})
        self.assertEqual((await self.get_rows())[0]["state"], "in_sync")

    async def test_apply_backs_up_and_keeps_other_scripts(self):
        self.scripts_yaml.write_text(json.dumps({"declan_good_night": B, "kitchen": {"alias": "Kitchen"}}))
        await self.reload_scripts("script", "reload")
        rows = await self.get_rows()
        self.assertEqual(rows[0]["state"], "different")
        self.assertIn("light.y", rows[0]["diff"])
        result = await self.view_module.DeclanScriptSyncView().post(
            self.request({"action": "apply", "file": "good_night.script.yaml"}))
        self.assertEqual(result["payload"]["result"], "applied")
        backup = Path(result["payload"]["backup"])
        self.assertEqual(json.loads(backup.read_text())["declan_good_night"], B)
        self.assertEqual(json.loads(self.scripts_yaml.read_text()), {"declan_good_night": A, "kitchen": {"alias": "Kitchen"}})

    async def test_ha_edits_are_detected_and_can_be_kept(self):
        self.scripts_yaml.write_text(json.dumps({"declan_good_night": A}))
        await self.reload_scripts("script", "reload")
        self.assertEqual((await self.get_rows())[0]["state"], "in_sync")  # baseline remembered
        self.entities["declan_good_night"].raw_config = B                  # edited in HA
        row = (await self.get_rows())[0]
        self.assertEqual(row["state"], "ha_changed")
        self.assertIn("light.y", row["ha_yaml"])
        result = await self.view_module.DeclanScriptSyncView().post(
            self.request({"action": "keep_ha", "file": "good_night.script.yaml"}))
        self.assertEqual(result["payload"]["result"], "kept")
        self.assertEqual(self.Store.saved["good_night.script.yaml"]["ha"], sync.fingerprint(B))
        self.reload.assert_not_called()

    async def test_scripts_outside_scripts_yaml_are_never_overwritten(self):
        self.entities["declan_good_night"] = SimpleNamespace(entity_id="script.declan_good_night", raw_config=B)
        result = await self.view_module.DeclanScriptSyncView().post(
            self.request({"action": "apply", "file": "good_night.script.yaml"}))
        self.assertEqual(result["status"], 409)
        self.assertFalse(self.scripts_yaml.exists())

    async def test_automation_is_applied_with_the_real_ids_and_shown_without_them(self):
        (self.scripts / "good_night.script.yaml").unlink()
        repo = {"id": "1", "alias": "Car", "actions": [{"e": "sensor.CAR_ID_battery"}]}
        (self.scripts / "car.automation.yaml").write_text(json.dumps(repo))
        car = "ab1cdefghjk234567"
        other = {"id": "2", "alias": "Other"}
        self.automations_yaml.write_text(json.dumps([{"id": "1", "alias": "Car", "actions": [f"sensor.{car}_battery"]}, other]))
        await self.reload_scripts("automation", "reload")
        view, body = self.view_module.DeclanScriptSyncView(), {"action": "apply", "file": "car.automation.yaml"}
        before = self.automations_yaml.read_text()
        self.assertEqual((await view.post(self.request(body)))["status"], 409)  # car not known yet
        self.assertEqual(self.automations_yaml.read_text(), before)
        self.entity_ids = [f"sensor.{car}_battery"]
        row = (await self.get_rows())[0]
        self.assertEqual((row["state"], row["entity_id"]), ("different", "automation.a1"))
        self.assertNotIn(car, json.dumps(row))
        result = await view.post(self.request(body))
        self.assertEqual(result["payload"]["result"], "applied")
        self.assertEqual(Path(result["payload"]["backup"]).read_text(), before)
        self.assertEqual(json.loads(self.automations_yaml.read_text()),
                         [{"id": "1", "alias": "Car", "actions": [{"e": f"sensor.{car}_battery"}]}, other])
        self.assertEqual((await self.get_rows())[0]["state"], "in_sync")

    async def test_requests_are_validated_and_admin_only(self):
        view = self.view_module.DeclanScriptSyncView()
        with self.assertRaises(sys.modules["aiohttp"].web.HTTPForbidden):
            await view.get(self.request(admin=False))
        for body in ({"action": "delete", "file": "good_night.script.yaml"}, {"action": "apply", "file": "../x.yaml"},
                     {"action": "apply"}, [1]):
            with self.subTest(body=body):
                self.assertEqual((await view.post(self.request(body)))["status"], 400)
        self.assertEqual((await view.post(self.request({"action": "apply", "file": "nope.script.yaml"})))["status"], 404)

    def test_panel_and_integration_are_wired(self):
        js = (COMPONENT / "frontend/panel.js").read_text()
        for needle in ("declan_two/script-sync", "loadScriptSync()", "renderScriptSync(", "scriptSyncAction(",
                       "Apply in Home Assistant", "Keep Home Assistant's version"):
            self.assertIn(needle, js)
        self.assertIn("DeclanScriptSyncView()", (COMPONENT / "__init__.py").read_text())


if __name__ == "__main__":
    unittest.main()
