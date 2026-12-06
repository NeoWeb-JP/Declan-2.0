"""FUT-86: arrival automations hand Declan who got home; he says a fresh welcome."""
import json
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

from declan.ha import welcome_home as welcome
from tests.season import pin_outside_christmas, release

UTC = timezone.utc
EVENING = datetime(2026, 7, 6, 18, 30, tzinfo=UTC)


def setUpModule():
    pin_outside_christmas()


def tearDownModule():
    release()


def FIRST(lines):
    return lines[0]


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
    def __init__(self):
        self.calls = []

    def open(self, request, timeout=None):
        path = request.full_url.removeprefix("http://ha")
        data = json.loads(request.data) if request.data else {}
        self.calls.append((path, data))
        if path == "/api/template":
            return Response([])  # FUT-10: no music playing
        return Response([])


def connection(ha):
    return ("http://ha", {"Authorization": "Bearer t"}, ha)


def no_names(line):
    return line.replace("{pet_cat}", "Tux").replace("{pet_dog}", "Finn")


class NamesTests(unittest.TestCase):
    def test_list_or_commas(self):
        self.assertEqual(welcome.names(["Jaco", " Edd "]), ["Jaco", "Edd"])
        self.assertEqual(welcome.names("Jaco, Edd, Jaco"), ["Jaco", "Edd"])

    def test_rejects_bad_names(self):
        for value in ("", [], ["Jaco", "{pet_dog}"], "A,B,C,D,E", None, ["R2D2"]):
            with self.subTest(value=value), self.assertRaises(ValueError):
                welcome.names(value)


class ComposeTests(unittest.TestCase):
    def setUp(self):
        render = patch("declan.ha.household_language.render", side_effect=no_names)
        render.start()
        self.addCleanup(render.stop)

    def test_one_person_by_name(self):
        text = welcome.compose(["Jaco"], now=EVENING, choose=FIRST)
        self.assertEqual(text, "Welcome home, Jaco. The house was peaceful. Briefly.")

    def test_two_people_joined(self):
        text = welcome.compose(["Jaco", "Edd"], now=EVENING, choose=FIRST)
        self.assertTrue(text.startswith("Welcome home, Jaco and Edd."))

    def test_dog_line_added(self):
        text = welcome.compose(["Edd"], dog=True, now=EVENING, choose=FIRST)
        self.assertTrue(text.endswith("And Finn's back too, so hide anything edible."))

    def test_line_without_name_still_greets(self):
        text = welcome.compose(["Edd"], now=EVENING, choose=lambda lines: "The kettle missed you.")
        self.assertEqual(text, "Welcome home, Edd. The kettle missed you.")

    def test_fresh_pool_per_group_and_time_of_day(self):
        with patch("declan.turn.line_freshness.pick", return_value="Howzit, {name}.") as pick:
            welcome.compose(["Jaco", "Edd"], dog=True, now=EVENING)
        keys = [call.args[0] for call in pick.call_args_list]
        self.assertEqual(keys, ["welcome:both:evening", "welcome:dog"])
        self.assertIn("evening", pick.call_args_list[0].kwargs["topic"])
        self.assertIn("{name}", pick.call_args_list[0].kwargs["topic"])

    def test_periods(self):
        for hour, expected in ((7, "morning"), (13, "afternoon"), (19, "evening"), (22, "night"), (3, "night")):
            with self.subTest(hour=hour):
                self.assertEqual(welcome.period(EVENING.replace(hour=hour)), expected)

    def test_built_in_lines_are_valid_fresh_line_examples(self):
        from declan.turn import line_freshness
        for lines in welcome.LINES.values():
            for line in lines:
                with self.subTest(line=line):
                    self.assertIsNotNone(line_freshness.valid_line(line, [], max_words=30))


class WelcomeTests(unittest.TestCase):
    def setUp(self):
        render = patch("declan.ha.household_language.render", side_effect=no_names)
        render.start()
        self.addCleanup(render.stop)

    def test_announces_on_the_satellite(self):
        ha = FakeHA()
        said = welcome.welcome(connection(ha), "Jaco", entity_id="assist_satellite.kitchen",
                               now=EVENING, choose=FIRST, quiet=False)
        self.assertEqual(said, "Welcome home, Jaco. The house was peaceful. Briefly.")
        announced = [data for path, data in ha.calls if path == "/api/services/assist_satellite/announce"]
        self.assertEqual(announced, [{"entity_id": "assist_satellite.kitchen", "message": said, "preannounce": False}])

    def test_quiet_hours_skip(self):
        ha = FakeHA()
        self.assertEqual(welcome.welcome(connection(ha), "Jaco", entity_id="assist_satellite.kitchen",
                                         choose=FIRST, quiet=True), "")
        self.assertEqual(ha.calls, [])

    def test_bad_satellite_rejected(self):
        with self.assertRaises(ValueError):
            welcome.welcome(connection(FakeHA()), "Jaco", entity_id="media_player.kitchen", quiet=False)

    def test_falls_back_to_entrance_satellite(self):
        with patch("declan.ha.entrance_themes.satellite", return_value="assist_satellite.hall"):
            self.assertEqual(welcome.target(None, ""), "assist_satellite.hall")
        with patch("declan.ha.entrance_themes.satellite", return_value=""), self.assertRaises(ValueError):
            welcome.target(None, "")


class RouteTests(unittest.TestCase):
    def handler(self):
        handler = SimpleNamespace(path="/api/settings/household", sent=[])
        handler.send_json = lambda status, body: handler.sent.append((status, body))
        return handler

    def dispatch(self, body):
        from declan.voice import settings_voice_post
        handler = self.handler()
        settings_voice_post.dispatch(handler, body, **{name: None for name in (
            "spotify_save", "ai_replace_key", "ai_save", "ai_configured", "music", "spotify_playlists",
            "playlist_handler", "opener_factory", "voice_manage", "pipeline_error", "profiles_manage",
            "preview", "apply")})
        return handler.sent

    def test_welcome_action(self):
        with patch.object(welcome, "connection", return_value="conn"), \
                patch.object(welcome, "welcome", return_value="Howzit, Edd.") as said:
            self.assertEqual(self.dispatch({"welcome": {"people": ["Edd"], "dog": True,
                                                        "entity_id": "assist_satellite.kitchen"}}),
                             [(200, {"said": "Howzit, Edd.", "skipped": False})])
        said.assert_called_once_with("conn", ["Edd"], dog=True, entity_id="assist_satellite.kitchen")

    def test_bad_request(self):
        with patch.object(welcome, "connection", return_value="conn"):
            sent = self.dispatch({"welcome": {"people": []}})
        self.assertEqual(sent[0][0], 400)


class PronunciationTests(unittest.TestCase):
    def test_names_said_properly(self):
        import importlib.util
        from pathlib import Path
        spec = importlib.util.spec_from_file_location(
            "voice_text", Path(__file__).resolve().parents[1] / "custom_components/declan_two/voice_text.py")
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertEqual(module.spoken_text("Welcome home, Jaco and Edd. jaco's tea."),
                         "Welcome home, Yahko and Ed. Yahko's tea.")
        self.assertEqual(module.spoken_text("person.jaco_mare"), "person.jaco_mare")


if __name__ == "__main__":
    unittest.main()
