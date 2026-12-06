"""FUT-87: Home Assistant automations get fresh Declan lines instead of a fixed catalogue."""
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from declan.ha import automation_lines as lines
from tests.season import pin_outside_christmas, release


def setUpModule():
    pin_outside_christmas()


def tearDownModule():
    release()


def FIRST(pool):
    return pool[0]


def plain(line):
    return (line.replace("{pet_cat}", "Tux").replace("{pet_dog}", "Finn")
            .replace("{resident_one}", "Jaco").replace("{resident_two}", "Edd"))


class LineTests(unittest.TestCase):
    def setUp(self):
        render = patch("declan.ha.household_language.render", side_effect=plain)
        render.start()
        self.addCleanup(render.stop)

    def test_sass_only_context(self):
        self.assertEqual(lines.line("good_night", guest=False, choose=FIRST),
                         "Sleep lekker. Tux has probably stolen the bed already.")

    def test_fact_comes_first(self):
        self.assertEqual(lines.line("ev_unplugged", guest=False, choose=FIRST),
                         "The car's been unplugged. I hope that was deliberate, my bru.")

    def test_each_context_has_its_own_fresh_pool(self):
        with patch("declan.turn.line_freshness.pick", return_value="Lekker.") as pick:
            lines.line("Movie_Start", guest=False)
        self.assertEqual(pick.call_args.args[0], "ha:movie_start")
        self.assertEqual(pick.call_args.kwargs["topic"], "starting movie night")
        self.assertFalse(pick.call_args.kwargs["polite"])

    def test_unknown_context_still_gets_a_line(self):
        with patch("declan.turn.line_freshness.pick", return_value="Lekker.") as pick:
            self.assertEqual(lines.line("bins_out", guest=False), "Lekker.")
        self.assertEqual(pick.call_args.args[0], "ha:bins_out")
        self.assertIn("bins out", pick.call_args.kwargs["topic"])

    def test_empty_context_is_general(self):
        self.assertEqual(lines.line("", guest=False, choose=FIRST), "Sorted, my bru. You're welcome.")

    def test_bad_context_rejected(self):
        for context in ("good night", "../x", "x" * 80):
            with self.subTest(context=context), self.assertRaises(ValueError):
                lines.line(context, guest=False)

    def test_old_welcome_contexts_become_welcomes(self):
        text = lines.line("welcome_both_evening_finn", guest=False, choose=FIRST)
        self.assertTrue(text.startswith("Welcome home, Jaco and Edd."))
        self.assertTrue(text.endswith("And Finn's back too, so hide anything edible."))
        self.assertTrue(lines.line("welcome_edd_morning", guest=False, choose=FIRST).startswith("Welcome home, Edd."))

    def test_guests_get_guest_audience(self):
        seen = []
        from declan.turn import personality_dials

        def pick(*args, **kwargs):
            seen.append(personality_dials.current_audience())
            return "Lekker."
        with patch("declan.turn.line_freshness.pick", side_effect=pick):
            lines.line("music", guest=True)
            lines.line("music", guest=False)
        self.assertEqual(seen, ["guests", "household"])
        self.assertFalse(personality_dials.audience_known())  # reset after each line

    def test_guest_mode_read_from_home_assistant(self):
        class Response:
            def __init__(self, body):
                self.body = body

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self, limit):
                return json.dumps(self.body).encode()

        class HA:
            def open(self, request, timeout=None):
                return Response("off")
        self.assertEqual(lines._guest(("http://ha", {}, HA())), "off")
        self.assertEqual(lines._guest(None), "on")  # unknown keeps guest wording

    def test_built_in_lines_pass_the_fresh_line_rules(self):
        from declan.turn import line_freshness
        for context, (_, _, pool) in lines.CONTEXTS.items():
            for line in pool:
                with self.subTest(context=context, line=line):
                    self.assertIsNotNone(line_freshness.valid_line(line, [], max_words=30))


class RouteTests(unittest.TestCase):
    def test_line_action(self):
        from declan.voice import settings_voice_post
        handler = SimpleNamespace(path="/api/settings/household", sent=[])
        handler.send_json = lambda status, body: handler.sent.append((status, body))
        with patch("declan.ha.welcome_home.connection", return_value="conn"), \
                patch.object(lines, "line", return_value="Sleep lekker.") as said:
            settings_voice_post.dispatch(handler, {"line": {"context": "good_night"}}, **{name: None for name in (
                "spotify_save", "ai_replace_key", "ai_save", "ai_configured", "music", "spotify_playlists",
                "playlist_handler", "opener_factory", "voice_manage", "pipeline_error", "profiles_manage",
                "preview", "apply")})
        self.assertEqual(handler.sent, [(200, {"text": "Sleep lekker."})])
        said.assert_called_once_with("good_night", connection="conn")


if __name__ == "__main__":
    unittest.main()
