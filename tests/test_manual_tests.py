"""Manual tests on the Updates page: the shipped list, per-release results, routes and the HA proxy."""
import asyncio
import importlib.util
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock, patch

from declan.http import (
    get_access_gate_http, manual_tests_routes, post_origin_auth_http, post_route_gate_http, settings_read_routes,
)
from declan.updates import manual_tests
from declan.voice import settings_voice_post

ROOT = Path(__file__).resolve().parents[1]
ROUTE = "/api/settings/manual-tests"


class ShippedListTests(unittest.TestCase):
    def test_every_test_is_complete_and_ids_are_unique(self):
        ids = []
        for group in manual_tests.groups():
            self.assertTrue(group["id"] and group["title"] and group["when"] and group["tests"])
            for test in group["tests"]:
                with self.subTest(test=test.get("id")):
                    self.assertRegex(test["id"], r"^[a-z0-9-]{1,60}$")
                    self.assertLessEqual(set(test), {"id", "area", "do", "expect", "note", "if_it_fails"})
                    self.assertTrue(all(isinstance(test[key], str) and test[key].strip() for key in test))
                    self.assertTrue(test["area"] and test["do"] and test["expect"])
                    ids.append(test["id"])
        self.assertEqual(len(ids), len(set(ids)))


class StoreTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "manual-tests.sqlite3"

    def save(self, *args, version="2.20.0", **kwargs):
        manual_tests.save(*args, version=version, path=self.path, **kwargs)

    def listing(self, version="2.20.0"):
        return manual_tests.listing(version=version, path=self.path)

    def test_reading_before_any_result_creates_nothing(self):
        self.assertEqual(self.listing()["results"], {})
        self.assertFalse(self.path.exists())

    def test_result_is_saved_changed_and_undone(self):
        self.save("wake-word", "fail", " Kitchen was deaf ", now=10)
        self.assertEqual(self.listing()["results"], {"wake-word": {"result": "fail", "note": "Kitchen was deaf", "at": 10}})
        self.save("wake-word", "pass", now=11)
        self.assertEqual(self.listing()["results"]["wake-word"], {"result": "pass", "note": "", "at": 11})
        self.save("wake-word", None)
        self.assertEqual(self.listing()["results"], {})

    def test_new_release_starts_clean_and_remembers_the_last_real_result(self):
        self.save("wake-word", "pass", version="2.18.0", now=1)
        self.save("wake-word", "fail", "deaf", version="2.19.0", now=2)
        self.save("wake-word", "skipped", version="2.19.1", now=3)
        found = self.listing()
        self.assertEqual(found["results"], {})
        self.assertEqual(found["earlier"]["wake-word"], {"result": "fail", "note": "deaf", "at": 2, "version": "2.19.0"})

    def test_clear_only_touches_this_release(self):
        self.save("wake-word", "fail", version="2.19.0", now=1)
        self.save("wake-word", "pass", now=2)
        manual_tests.clear(version="2.20.0", path=self.path)
        self.assertEqual(self.listing()["results"], {})
        self.assertEqual(self.listing()["earlier"]["wake-word"]["version"], "2.19.0")

    def test_old_releases_are_dropped(self):
        for number in range(manual_tests.KEEP_RELEASES + 3):
            self.save("wake-word", "pass", version=f"2.{number}.0", now=number)
        self.assertEqual(self.listing("2.0.0")["results"], {})
        self.assertIn("wake-word", self.listing(f"2.{manual_tests.KEEP_RELEASES + 2}.0")["results"])

    def test_bad_input_is_refused(self):
        bad: tuple[tuple[Any, Any, Any], ...] = (
            ("nope", "pass", ""), (None, "pass", ""), ("wake-word", "maybe", ""), ("wake-word", [], ""),
            ("wake-word", "fail", "x" * 501), ("wake-word", "fail", None))
        for arguments in bad:
            with self.subTest(arguments=arguments), self.assertRaises(ValueError):
                self.save(*arguments)
        self.assertFalse(self.path.exists())

    def test_release_falls_back_for_a_checkout(self):
        with patch("declan.updates.updates.configured_release_version", return_value=None):
            self.assertEqual(manual_tests.release(), "development")


class RouteTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        patcher = patch.object(manual_tests, "PATH", Path(folder.name) / "manual-tests.sqlite3")
        patcher.start()
        self.addCleanup(patcher.stop)

    def post(self, body):
        handler = Mock(path=ROUTE)
        services: Any = dict.fromkeys(("spotify_save", "ai_replace_key", "ai_save", "ai_configured", "music",
                                       "spotify_playlists", "playlist_handler", "opener_factory", "preview", "apply"))
        settings_voice_post.dispatch(handler, body, **services)
        return handler.send_json.call_args.args

    def get(self):
        handler = Mock(path=ROUTE)
        services: Any = dict.fromkeys(("diagnostics", "history", "ai_budget", "ai_settings", "ai_credentials",
                                       "spotify_playlists"))
        settings_read_routes.dispatch(handler, **services)
        return handler.send_json.call_args.args

    def test_save_read_and_clear(self):
        status, payload = self.post({"test": "timer", "result": "fail", "note": "silent"})
        self.assertEqual((status, payload["results"]["timer"]["note"]), (200, "silent"))
        self.assertEqual(self.get()[1]["results"], payload["results"])
        self.assertEqual(self.post({"clear": True})[1]["results"], {})

    def test_bad_requests_and_storage_failures(self):
        for body in (None, {}, {"clear": False}, {"test": "timer", "result": "pass"},
                     {"test": "nope", "result": "pass", "note": ""}):
            with self.subTest(body=body):
                self.assertEqual(self.post(body)[0], 400)
        with patch.object(manual_tests, "save", side_effect=OSError):
            self.assertEqual(self.post({"test": "timer", "result": "pass", "note": ""})[0], 503)
        handler = Mock()
        with patch.object(manual_tests, "listing", side_effect=OSError):
            manual_tests_routes.handle_get(handler)
        self.assertEqual(handler.send_json.call_args.args[0], 503)

    def test_route_needs_the_bearer_token_from_home_assistant(self):
        token = "t" * 32
        self.assertIn(ROUTE, post_route_gate_http.POST_ROUTES)
        self.assertTrue(settings_voice_post.handles(ROUTE) and settings_read_routes.handles(ROUTE))
        self.assertTrue(post_origin_auth_http.has_scoped_bearer(ROUTE, f"Bearer {token}", token))
        self.assertFalse(post_origin_auth_http.has_scoped_bearer(ROUTE, "Bearer wrong", token))
        for supplied, allowed in ((f"Bearer {token}", True), ("", False)):
            handler = Mock(path=ROUTE, headers={"Authorization": supplied, "Host": "declan"},
                           client_address=("192.0.2.5", 1))
            self.assertIs(get_access_gate_http.enforce_access(handler, ingress=False, token=token), allowed)


class ProxyTests(unittest.TestCase):
    def setUp(self):
        self.status = 200
        self.payload: Any = {"version": "2.20.0", "groups": [], "results": {}, "earlier": {}, "secret": "no"}
        self.calls: list[tuple[str, Any, str]] = []
        test = self

        class Response:
            @property
            def status(self):
                return test.status

            async def json(self, content_type=None):
                return test.payload

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

        def session(method):
            def call(url, json=None, headers=None, **kwargs):
                test.calls.append((method, json, headers["Authorization"]))
                return Response()
            return call
        web = SimpleNamespace(json_response=lambda payload, status=200, headers=None: {"payload": payload, "status": status})
        stubs: Any = {
            "aiohttp": SimpleNamespace(web=web, ClientTimeout=lambda total: total, ClientError=OSError),
            "homeassistant": SimpleNamespace(), "homeassistant.components": SimpleNamespace(),
            "homeassistant.components.http": SimpleNamespace(HomeAssistantView=object),
            "homeassistant.helpers": SimpleNamespace(),
            "homeassistant.helpers.aiohttp_client": SimpleNamespace(async_get_clientsession=lambda hass: SimpleNamespace(
                get=session("GET"), post=session("POST"))),
        }
        with patch.dict("sys.modules", stubs):
            spec = importlib.util.spec_from_file_location(
                "manual_tests_view_fixture", ROOT / "custom_components/declan_two/manual_tests_view.py")
            assert spec is not None and spec.loader is not None
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
        self.view = module.DeclanManualTestsView()

    def request(self, body=None, *, admin=True, entries=1):
        entry = SimpleNamespace(data={"url": "http://declan:8765/", "token": "secret-token"})

        class Request(dict):
            app = {"hass": SimpleNamespace(config_entries=SimpleNamespace(async_entries=lambda domain: [entry] * entries))}
            content_length = 80
            content_type = "application/json"

            async def json(self):
                return body
        return Request(hass_user=SimpleNamespace(is_admin=admin))

    def test_admin_reads_and_saves_without_seeing_extra_fields(self):
        reply = asyncio.run(self.view.get(self.request()))
        self.assertEqual((reply["status"], set(reply["payload"])), (200, {"version", "groups", "results", "earlier"}))
        change = {"test": "timer", "result": None, "note": ""}
        self.assertEqual(asyncio.run(self.view.post(self.request(change)))["status"], 200)
        self.assertEqual(self.calls, [("GET", None, "Bearer secret-token"), ("POST", change, "Bearer secret-token")])

    def test_refusals(self):
        self.assertEqual(asyncio.run(self.view.get(self.request(admin=False)))["status"], 403)
        self.assertEqual(asyncio.run(self.view.get(self.request(entries=0)))["status"], 503)
        for body in ([1], {}, {"clear": 1}, {"test": "timer", "result": "maybe", "note": ""},
                     {"test": "timer", "result": [], "note": ""}, {"test": "timer", "result": "fail", "note": "x" * 501}):
            with self.subTest(body=body):
                self.assertEqual(asyncio.run(self.view.post(self.request(body)))["status"], 400)
        self.assertEqual(self.calls, [])

    def test_old_or_broken_backend(self):
        for backend, shown in ((404, 404), (403, 403), (503, 502)):
            self.status = backend
            self.assertEqual(asyncio.run(self.view.get(self.request()))["status"], shown)
        self.status, self.payload = 200, {"version": 1}
        self.assertEqual(asyncio.run(self.view.get(self.request()))["status"], 502)

    def test_view_is_registered(self):
        self.assertIn("register_view(DeclanManualTestsView())",
                      (ROOT / "custom_components/declan_two/__init__.py").read_text())


if __name__ == "__main__":
    unittest.main()
