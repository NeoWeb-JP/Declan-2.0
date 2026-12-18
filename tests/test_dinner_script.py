"""The Dinner Is Served script announces on Declan's satellites (CI has no YAML parser, so the text is checked)."""
import re
import textwrap
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from jinja2.sandbox import SandboxedEnvironment

from declan.ha import automation_lines

TEXT = (Path(__file__).resolve().parents[1] / "home_assistant/dinner_is_served.script.yaml").read_text()


def render(name, **values):
    block = re.search(rf"^      {name}: >-\n((?:        .*\n)+)", TEXT, re.MULTILINE)
    assert block is not None
    environment = SandboxedEnvironment()
    environment.filters["int"] = lambda value, default=0: int(value)
    return environment.from_string(textwrap.dedent(block[1])).render(**values).strip()


class DinnerScriptTests(unittest.TestCase):
    def test_no_alexa_and_no_fixed_wait(self):
        self.assertNotIn("alexa", TEXT)
        self.assertNotIn("delay:", TEXT)
        self.assertIn("action: assist_satellite.announce", TEXT)
        self.assertNotIn("continue_on_timeout: false", TEXT)
        self.assertIn("text: Play romantic dinner music in the kitchen", TEXT)

    def test_message_uses_declans_line_and_survives_without_it(self):
        self.assertEqual(render("spoken_message", dinner_line={"text": "Eat."}), "Dinner is served. Eat.")
        self.assertEqual(render("spoken_message"), "Dinner is served.")
        self.assertEqual(render("spoken_message", dinner_message="Grub.", dinner_line={"text": "Eat."}), "Grub.")

    def test_only_free_satellites_that_take_announcements(self):
        def satellite(name, state, features):
            return SimpleNamespace(entity_id=f"assist_satellite.{name}", state=state,
                                   attributes={"supported_features": features})
        states: Any = SimpleNamespace(assist_satellite=[
            satellite("lounge", "idle", 3), satellite("kitchen", "processing", 3),
            satellite("old", "idle", 2), satellite("bedroom", "unavailable", 3)])
        self.assertEqual(render("dinner_satellites", states=states), "['assist_satellite.lounge']")

    def test_declan_has_dinner_lines_that_dont_repeat_the_announcement(self):
        self.assertIn("context: dinner_is_served", TEXT)
        fact, _, pool = automation_lines.CONTEXTS["dinner_is_served"]
        self.assertEqual(fact, "")
        self.assertFalse([line for line in pool if "served" in line.casefold()])


if __name__ == "__main__":
    unittest.main()
