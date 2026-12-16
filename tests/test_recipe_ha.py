"""The Home Assistant side of the Recipe page: the proxy view and the sidebar panel."""
import ast
import asyncio
import unittest
from types import SimpleNamespace

from tests.test_shopping_ha import ENTRY, INTEGRATION, Session, load

PAGE = {"recipe": {"name": "Banana Bread", "ingredients": ["3 bananas", 7], "directions": ["Mix.", "Bake."],
                   "total_minutes": 90, "photo": "x.jpg", "source_url": "https://example.com", "notes": None},
        "step": 1, "room": "Kitchen", "updated": 12.5}


class RecipeViewTests(unittest.TestCase):
    def setUp(self):
        self.box = {"session": Session(payload=PAGE)}
        self.view, self.kinds = load("recipe_view", self.box)

    def test_changes_are_checked(self):
        for body in ({"action": "step", "step": 0}, {"action": "step", "step": -1}, {"action": "close"}):
            with self.subTest(body=body):
                self.assertTrue(self.view.valid_change(body))
        bad: tuple = (None, {}, {"action": "step"}, {"action": "step", "step": True}, {"action": "step", "step": -2},
                      {"action": "close", "step": 1}, {"action": "add", "names": ["x"]})
        for body in bad:
            with self.subTest(body=body):
                self.assertFalse(self.view.valid_change(body))

    def test_backend_page_is_tidied(self):
        status, page = asyncio.run(self.view.call_backend(None, ENTRY))
        self.assertEqual(status, 200)
        self.assertEqual(page["recipe"]["ingredients"], ["3 bananas"])
        self.assertEqual(page["recipe"]["notes"], "")
        self.assertIsNone(page["recipe"]["photo"], "a Paprika photo filename isn't a link")
        self.assertEqual((page["step"], page["room"]), (1, "Kitchen"))
        method, url, _, headers = self.box["session"].calls[-1]
        self.assertEqual((method, url), ("GET", "http://declan:8765/api/settings/recipe"))
        self.assertEqual(headers, {"Authorization": "Bearer " + "t" * 40})
        self.box["session"] = Session(payload={"recipe": None, "step": -1, "room": "", "updated": 0})
        self.assertEqual(asyncio.run(self.view.call_backend(None, ENTRY))[1]["recipe"], None)
        self.box["session"] = Session(payload={"nonsense": True})
        self.assertEqual(asyncio.run(self.view.call_backend(None, ENTRY)), (502, None))
        self.box["session"] = Session(error=self.kinds.ClientError())
        self.assertEqual(asyncio.run(self.view.call_backend(None, ENTRY)), (502, None))

    def test_view_is_for_any_signed_in_user(self):
        source = (INTEGRATION / "recipe_view.py").read_text()
        tree = ast.parse(source)
        view = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "DeclanRecipeView")
        values = {target.id: node.value for node in view.body if isinstance(node, ast.Assign)
                  for target in node.targets if isinstance(target, ast.Name)}
        self.assertIs(ast.literal_eval(values["requires_auth"]), True)
        hass = SimpleNamespace(config_entries=SimpleNamespace(async_entries=lambda domain: [ENTRY]), data={})

        class Request(dict):
            app: dict | None = None

            async def json(self):
                return {"action": "step", "step": 2}
        request = Request()
        request.app = {"hass": hass}
        self.assertEqual(asyncio.run(self.view.DeclanRecipeView().post(request))["status"], 200)
        self.assertEqual(self.box["session"].calls[-1][2], {"action": "step", "step": 2})


class RecipePanelContractTests(unittest.TestCase):
    def test_panel_is_for_everyone_and_registered_at_setup(self):
        source = (INTEGRATION / "recipe_panel.py").read_text()
        self.assertIn('frontend_url_path=PANEL_PATH', source)
        self.assertIn('PANEL_PATH = "declan-recipe"', source)
        self.assertIn("require_admin=False", source)
        setup = (INTEGRATION / "__init__.py").read_text()
        self.assertIn("await async_register_recipe_panel(hass)", setup)
        self.assertIn("hass.http.register_view(DeclanRecipeView())", setup)
        script = (INTEGRATION / "frontend" / "recipe.js").read_text()
        self.assertIn("customElements.define('declan-recipe-panel'", script)
        from declan.ha import recipe_screen
        self.assertEqual(recipe_screen.PANEL, "declan-recipe")


if __name__ == "__main__":
    unittest.main()
