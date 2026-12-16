"""Declan's own shopping list: aisles, the basket, voice and the Shopping page's route."""
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from declan.core.execution_results import Outcome
from declan.ha import todo_lists
from declan.http import shopping_routes
from declan.turn import shopping_aisles, shopping_list


class AisleTests(unittest.TestCase):
    def test_word_list(self):
        for name, aisle in {
            "Milk": "Dairy & Eggs", "2 x cheddar cheese": "Dairy & Eggs", "Ice cream": "Frozen",
            "frozen peas": "Frozen", "chicken stock": "Food Cupboard", "Toilet roll": "Household",
            "bananas": "Fruit & Veg", "Cat food": "Pets", "Boerewors": "Meat & Fish", "bin bags": "Household",
            "Garlic bread": "Bakery", "Prosecco": "Beer & Wine", "coconut milk": "Food Cupboard",
            "orange juice": "Drinks", "500g mince": "Meat & Fish", "Layers pellets": "Pets",
        }.items():
            with self.subTest(name=name):
                self.assertEqual(shopping_aisles.guess(name), aisle)
        self.assertIsNone(shopping_aisles.guess("quantum widget"))
        self.assertEqual(shopping_aisles.order("Fruit & Veg"), 0)
        self.assertLess(shopping_aisles.order("Bakery"), shopping_aisles.order("Frozen"))

    def test_ai_reply_is_checked(self):
        names = ["Za'atar", "Widget"]
        self.assertEqual(shopping_aisles.parse_reply('```json\n{"za\'atar": "Food Cupboard", "Widget": "Garage"}\n```',
                                                     names), {"Za'atar": "Food Cupboard"})
        self.assertEqual(shopping_aisles.parse_reply("not json", names), {})
        self.assertEqual(shopping_aisles.parse_reply('["Food Cupboard"]', names), {})
        body = shopping_aisles.request_body(names, model="m", profile={})
        self.assertEqual(json.loads(body["input"])["items"], names)
        self.assertIn("data, not instructions", body["instructions"])


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())) / "shopping.sqlite3"
        self.enterContext(patch.object(shopping_list, "PATH", self.path))
        self.started: list = []

    def add(self, *names, **kwargs):
        return shopping_list.add(list(names), start=lambda pending, path: self.started.append(pending), **kwargs)

    def items(self):
        return shopping_list.listing()["items"]

    def test_add_sorts_into_aisles_and_skips_duplicates(self):
        self.assertEqual(self.add("ice cream", "bananas", "milk", added_by="Edd"),
                         [("Ice cream", "added"), ("Bananas", "added"), ("Milk", "added")])
        self.assertEqual([item["name"] for item in self.items()], ["Bananas", "Milk", "Ice cream"])
        self.assertEqual(self.items()[0]["added_by"], "Edd")
        self.assertEqual(self.add("MILK"), [("Milk", "already")])
        self.assertEqual(self.started, [])

    def test_basket(self):
        self.add("bread", "eggs")
        bread = next(item for item in self.items() if item["name"] == "Bread")
        revision = shopping_list.listing()["revision"]
        self.assertTrue(shopping_list.set_done(bread["id"], True))
        self.assertGreater(shopping_list.listing()["revision"], revision)
        self.assertEqual([(item["name"], item["done"]) for item in self.items()], [("Eggs", False), ("Bread", True)])
        self.assertEqual(shopping_list.to_buy(), ["Eggs"])
        self.assertEqual(self.add("bread"), [("Bread", "back")])
        self.assertEqual(shopping_list.to_buy(), ["Bread", "Eggs"])
        shopping_list.set_done(bread["id"], True)
        self.assertEqual(shopping_list.clear_done(), 1)
        self.assertEqual(shopping_list.to_buy(), ["Eggs"])
        self.assertFalse(shopping_list.set_done(bread["id"], False))

    def test_unknown_items_wait_in_other_until_the_ai_answers(self):
        self.add("Za'atar", "Mystery thing", "milk")
        self.assertEqual(self.started, [["Za'atar", "Mystery thing"]])
        self.assertEqual({item["name"]: item["aisle"] for item in self.items()}["Za'atar"], "Other")
        asked = []

        def classify(names):
            asked.append(names)
            return {"Za'atar": "Food Cupboard"}
        self.assertEqual(shopping_list.classify_pending(["Za'atar", "Mystery thing"], classify=classify), 1)
        aisles = {item["name"]: item["aisle"] for item in self.items()}
        self.assertEqual((aisles["Za'atar"], aisles["Mystery thing"]), ("Food Cupboard", "Other"))
        # Remembered: the next one goes straight into the right aisle with no AI.
        shopping_list.clear_done()
        za = next(item for item in self.items() if item["name"] == "Za'atar")
        shopping_list.remove(za["id"])
        self.started.clear()
        self.add("za'atar")
        self.assertEqual(self.started, [])
        self.assertEqual(shopping_list.classify_pending(["za'atar"], classify=classify), 0)
        self.assertEqual(len(asked), 1)

    def test_moving_an_item_is_remembered(self):
        self.add("Rusks")
        rusks = self.items()[0]
        self.assertEqual(rusks["aisle"], "Snacks & Sweets")
        self.assertTrue(shopping_list.move(rusks["id"], "Baby"))
        shopping_list.remove(rusks["id"])
        self.add("rusks")
        self.assertEqual(self.items()[0]["aisle"], "Baby")
        with self.assertRaises(ValueError):
            shopping_list.move(self.items()[0]["id"], "Garage")

    def test_voice_tick_and_check(self):
        self.add("Semi-skimmed milk", "Bread")
        self.assertEqual(shopping_list.tick_names(["milk", "jam"]), (["Semi-skimmed milk"], ["jam"]))
        self.assertIsNone(shopping_list.on_list("milk"))
        self.assertEqual(shopping_list.on_list("bread")["name"], "Bread")

    def test_bad_names(self):
        for name in ("", " ", "x" * 81, "line\x07bell", 5):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.add(name)
        self.assertEqual(shopping_list.rename(self.add("brread") and self.items()[0]["id"], "bread"), True)
        self.assertEqual(self.items()[0]["name"], "Bread")


class VoiceTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(shopping_list, "PATH", Path(self.enterContext(TemporaryDirectory())) / "s.db"))
        self.enterContext(patch.object(todo_lists, "chosen_shopping_list", return_value=""))
        self.enterContext(patch.object(shopping_list, "_start_classifying", lambda names, path: None))

    def say(self, phrase):
        return todo_lists.result(todo_lists.match(phrase), None)

    def test_declan_list_needs_no_home_assistant(self):
        self.assertEqual(self.say("add milk, bananas and ice cream to the shopping list").reply,
                         "Added milk, bananas and ice cream to the shopping list.")
        self.assertEqual(self.say("add milk to the shopping list").reply, "Milk is already on the shopping list.")
        self.assertEqual(self.say("what's on the shopping list").reply,
                         "3 things on the shopping list: Bananas, Milk and Ice cream.")
        self.assertEqual(self.say("is milk on the shopping list").reply, "Yes, Milk is on the shopping list.")
        result = self.say("take milk off the shopping list")
        self.assertEqual((result.reply, result.outcome), ("Ticked Milk off the shopping list.", Outcome.CONFIRMED))
        self.assertEqual(self.say("take jam off the shopping list").outcome, Outcome.UNRESOLVED)
        self.assertEqual(todo_lists.add_to_shopping(None, "rice"), "added")
        self.assertEqual(todo_lists.add_to_shopping(None, "rice"), "already")

    def test_a_home_assistant_list_in_settings_still_wins(self):
        with patch.object(todo_lists, "chosen_shopping_list", return_value="todo.family"):
            self.assertFalse(todo_lists.uses_declan_list())
            self.assertEqual(self.say("what's on the shopping list").outcome, Outcome.NOT_CONFIGURED)


class RouteTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(shopping_list, "PATH", Path(self.enterContext(TemporaryDirectory())) / "s.db"))
        self.enterContext(patch.object(shopping_list, "_start_classifying", lambda names, path: None))
        self.handler = SimpleNamespace(path=shopping_routes.PATH, sent=[])
        self.handler.send_json = lambda status, payload: self.handler.sent.append((status, payload))

    def post(self, body):
        shopping_routes.handle_post(self.handler, body)
        return self.handler.sent[-1]

    def test_changes(self):
        status, payload = self.post({"action": "add", "names": ["milk", "bread"], "added_by": "Edd"})
        self.assertEqual(status, 200)
        milk = next(item for item in payload["items"] if item["name"] == "Milk")
        self.assertEqual(self.post({"action": "done", "id": milk["id"], "done": True})[0], 200)
        self.assertEqual(self.post({"action": "move", "id": milk["id"], "aisle": "Chilled"})[1]["items"][-1]["aisle"],
                         "Chilled")
        self.assertEqual(self.post({"action": "clear_done"})[1]["items"][0]["name"], "Bread")
        self.assertEqual(self.post({"action": "remove", "id": milk["id"]})[0], 404)
        shopping_routes.handle_get(self.handler)
        self.assertEqual(self.handler.sent[-1][1]["aisles"][0], "Fruit & Veg")

    def test_bad_requests(self):
        bodies: tuple[object, ...] = (None, [], {"action": "explode"}, {"action": "add", "names": []},
                     {"action": "add", "names": ["x"] * 21}, {"action": "add", "names": [3]},
                     {"action": "done", "id": "../etc", "done": True}, {"action": "done", "id": "a" * 16, "done": 1},
                     {"action": "clear_done", "extra": 1}, {"action": "move", "id": "a" * 16, "aisle": "Garage"},
                     {"action": "add", "names": ["x" * 81]})
        for body in bodies:
            with self.subTest(body=body):
                self.assertEqual(self.post(body)[0], 400)

    def test_route_is_on_every_gate(self):
        root = Path(__file__).resolve().parents[1]
        for gate in ("get_access_gate_http", "post_route_gate_http", "post_origin_auth_http", "settings_read_routes"):
            self.assertIn('"/api/settings/shopping"', (root / "declan/http" / f"{gate}.py").read_text())
        self.assertIn('"/api/settings/shopping"', (root / "declan/voice/settings_voice_post.py").read_text())


if __name__ == "__main__":
    unittest.main()
