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
from declan.turn import shopping_aisles, shopping_list, shopping_quantity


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


    def test_new_aisle_request_and_reply(self):
        terms = {"spaghetti": "Food Cupboard", "milk": "Dairy & Eggs"}
        body = shopping_aisles.learn_body("Pasta", terms, model="m", profile={"reasoning_effort": "low"})
        self.assertEqual(json.loads(body["input"]), {"new_aisle": "Pasta", "items": {
            "Food Cupboard": ["spaghetti"], "Dairy & Eggs": ["milk"]}})
        self.assertIn("data, not instructions", body["instructions"].replace("data, \n", "data, "))
        self.assertEqual(shopping_aisles.parse_terms('```json\n["spaghetti", "gravel", 3]\n```', terms), {"spaghetti"})
        self.assertIsNone(shopping_aisles.parse_terms("{}", terms))
        self.assertIsNone(shopping_aisles.parse_terms("nope", terms))
        self.assertIsNone(shopping_aisles.learn_with_ai("Pasta", {}))
        with patch.object(shopping_aisles, "_ask", return_value='["milk"]'):
            self.assertEqual(shopping_aisles.learn_with_ai("Pasta", terms), {"milk"})
        self.assertNotIn("cat food", shopping_aisles.terms_for_name("Tinned Food", shopping_aisles.known_terms()))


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

    def test_quantities(self):
        for text, wanted in {
            "2 milk": ("milk", "2"), "2 x cheddar": ("cheddar", "2"), "500 g mince": ("mince", "500g"),
            "two tins of beans": ("beans", "2 tins"), "Eggs x12": ("Eggs", "12"), "1.5l water": ("water", "1.5l"),
            "two lemons": ("lemons", "2"), "7 Up": ("7 Up", ""), "five spice": ("five spice", ""),
            "3 ply tissues": ("3 ply tissues", ""), "50 50 bread": ("50 50 bread", ""), "milk": ("milk", ""),
            "3 in 1 tablets": ("3 in 1 tablets", ""), "1664 beer": ("1664 beer", ""), "box": ("box", ""),
        }.items():
            with self.subTest(text=text):
                self.assertEqual(shopping_quantity.split(text), wanted)
        for pair, total in {("2", "3"): "5", ("500g", "250g"): "750g", ("1 tin", "2 tins"): "3 tins",
                            ("2", "500g"): "2 + 500g", ("", "2"): "2", ("2", ""): "2",
                            ("a good few of them", "500g"): "500g"}.items():
            with self.subTest(pair=pair):
                self.assertEqual(shopping_quantity.combine(*pair), total)

    def test_adding_more_adds_up(self):
        self.assertEqual(self.add("2 milk", "1 bread"), [("Milk", "added"), ("Bread", "added")])
        self.assertEqual(self.add("milk", "3 x milk"), [("Milk", "already"), ("Milk", "more")])
        self.assertEqual(shopping_list.to_buy(), ["Bread", "5 Milk"])
        self.assertEqual(shopping_list.on_list("2 milk")["name"], "Milk")
        shopping_list.tick_names(["milk"])
        self.assertEqual(self.add("milk"), [("Milk", "back")])
        self.assertEqual(shopping_list.to_buy(), ["Bread", "Milk"])
        self.add("6 pack thing", quantities=False)
        self.assertIn("6 pack thing", [item["name"] for item in self.items()])

    def test_editing_an_item(self):
        self.add("2 brread")
        item = self.items()[0]
        self.assertEqual((item["aisle"], item["quantity"]), ("Other", "2"))
        self.assertTrue(shopping_list.edit(item["id"], "bread", "3"))
        item = self.items()[0]
        self.assertEqual((item["name"], item["quantity"], item["aisle"]), ("Bread", "3", "Bakery"))
        shopping_list.edit(item["id"], "Bread", "", aisle="Frozen")
        shopping_list.edit(item["id"], "Milk loaf", "500g")  # placed by hand, so it stays
        item = self.items()[0]
        self.assertEqual((item["name"], item["quantity"], item["aisle"]), ("Milk loaf", "500g", "Frozen"))
        shopping_list.edit(item["id"], "Zzyzx", "1", start=lambda names, path: self.started.append(names))
        self.assertEqual((self.started[-1], self.items()[0]["quantity"]), (["Zzyzx"], ""))
        shopping_list.rename(item["id"], "4 x milk")
        self.assertEqual(shopping_list.to_buy(), ["4 Milk"])
        for bad in ({"quantity": "x" * 21}, {"quantity": None}, {"quantity": "2", "aisle": "Garage"}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                shopping_list.edit(item["id"], "Gone wrong", **bad)
        self.assertEqual(shopping_list.to_buy(), ["4 Milk"])
        self.assertFalse(shopping_list.edit("0" * 16, "Bread", "1"))

    def aisles(self):
        return {item["name"]: item["aisle"] for item in self.items()}

    def add_aisle(self, name, **kwargs):
        return shopping_list.add_aisle(name, start=lambda aisle, path: self.started.append(aisle), **kwargs)

    def test_a_new_aisle_takes_what_belongs_in_it(self):
        self.add("pasta", "soy sauce", "spaghetti", "rice", "fresh pasta", "cat food", "tomato ketchup")
        ketchup = next(item for item in self.items() if item["name"] == "Tomato ketchup")
        shopping_list.move(ketchup["id"], "Food Cupboard")
        self.assertEqual(self.add_aisle("  pasta &  Sauces ", after="Food Cupboard"), "Pasta & Sauces")
        names = shopping_list.listing()["aisles"]
        self.assertEqual(names[names.index("Food Cupboard") + 1], "Pasta & Sauces")
        self.assertEqual(self.started, ["Pasta & Sauces"])
        aisles = self.aisles()
        self.assertEqual([aisles[name] for name in ("Pasta", "Soy sauce", "Spaghetti", "Fresh pasta")],
                         ["Pasta & Sauces", "Pasta & Sauces", "Food Cupboard", "Chilled"])
        offered = {}

        def learn(aisle, terms):
            offered.update(terms)
            return {"spaghetti", "passata", "tomato ketchup"}
        self.assertEqual(shopping_list.learn_aisle("Pasta & Sauces", learn=learn), 1)
        self.assertEqual((offered["spaghetti"], offered["pasta"]), ("Food Cupboard", "Food Cupboard"))
        self.add("2 x passata", "pasta sauce")
        self.assertEqual(shopping_list.to_buy().count("2 Passata"), 1)
        aisles = self.aisles()
        for name in ("Spaghetti", "Passata", "Pasta sauce", "Pasta"):
            self.assertEqual(aisles[name], "Pasta & Sauces", name)
        # Moved by hand, so it stays; the rest was never its business.
        self.assertEqual((aisles["Tomato ketchup"], aisles["Rice"], aisles["Cat food"]),
                         ("Food Cupboard", "Food Cupboard", "Pets"))

    def test_removing_an_aisle_keeps_its_items(self):
        self.add("pasta", "nappies")
        self.add_aisle("Pasta")
        self.assertEqual(self.aisles()["Pasta"], "Pasta")
        self.assertTrue(shopping_list.remove_aisle("Pasta"))
        self.assertFalse(shopping_list.remove_aisle("Pasta"))
        self.assertEqual(self.aisles()["Pasta"], "Food Cupboard")
        # An answer that arrives after the category has gone changes nothing.
        self.assertEqual(shopping_list.learn_aisle("Pasta", learn=lambda aisle, terms: {"spaghetti"}), 0)
        # A built-in one: no word list entry fits now, so the AI is asked to pick another.
        asked: list = []
        shopping_list.remove_aisle("Baby", start=lambda names, path: asked.append(names))
        self.assertEqual((asked, self.aisles()["Nappies"]), ([["Nappies"]], "Other"))
        self.assertEqual(shopping_list.classify_pending(["Nappies"], classify=lambda names: {"Nappies": "Baby"}), 0)
        shopping_list.classify_pending(["Nappies"], classify=lambda names: {"Nappies": "Household"})
        self.assertEqual(self.aisles()["Nappies"], "Household")
        self.started.clear()
        self.assertEqual(self.add_aisle("baby"), "Baby")
        self.assertEqual((self.started, self.aisles()["Nappies"]), ([], "Baby"))

    def edit_aisle(self, aisle, name, **kwargs):
        return shopping_list.edit_aisle(aisle, name, start=lambda aisle, path: self.started.append(aisle), **kwargs)

    def test_renaming_an_aisle_keeps_everything_in_it(self):
        self.add("frozen peas", "ice cream", "za'atar", "bread")
        self.started.clear()
        bread = next(item for item in self.items() if item["name"] == "Bread")
        shopping_list.move(bread["id"], "Frozen")
        shopping_list.classify_pending(["Za'atar"], classify=lambda names: {"Za'atar": "Frozen"})
        before = shopping_list.listing()["aisles"]
        self.assertTrue(self.edit_aisle("Frozen", " freezer "))
        self.assertEqual(shopping_list.listing()["aisles"], ["Freezer" if a == "Frozen" else a for a in before])
        self.assertEqual(set(self.aisles().values()), {"Freezer"})
        for item in self.items():
            shopping_list.remove(item["id"])
        self.add("frozen peas", "ice cream", "za'atar", "bread", "sorbet")
        self.assertEqual((set(self.aisles().values()), self.started), ({"Freezer"}, []))
        # The old name is free again, and starts like any new category.
        self.assertEqual(self.add_aisle("frozen"), "Frozen")
        self.assertEqual((self.started, set(self.aisles().values())), (["Frozen"], {"Freezer"}))
        shopping_list.remove_aisle("Frozen")
        self.assertTrue(self.edit_aisle("Freezer", "Frozen"))
        self.assertEqual(set(self.aisles().values()), {"Frozen"})

    def test_renaming_an_added_aisle_fills_it_again(self):
        self.add("pasta", "spaghetti", "soy sauce")
        self.add_aisle("Pasta")
        shopping_list.learn_aisle("Pasta", learn=lambda aisle, terms: {"spaghetti"})
        self.started.clear()
        self.edit_aisle("Pasta", "PASTA")
        self.assertEqual(self.started, [])
        self.edit_aisle("PASTA", "Pasta & Sauces", after="")
        self.assertEqual((self.started, shopping_list.listing()["aisles"][0]), (["Pasta & Sauces"], "Pasta & Sauces"))
        self.assertEqual(set(self.aisles().values()), {"Pasta & Sauces"})
        # A new answer only adds to it.
        shopping_list.learn_aisle("Pasta & Sauces", learn=lambda aisle, terms: {"passata"})
        self.add("passata", "penne", "more spaghetti")
        aisles = self.aisles()
        self.assertEqual((aisles["Passata"], aisles["More spaghetti"], aisles["Penne"]),
                         ("Pasta & Sauces", "Pasta & Sauces", "Food Cupboard"))

    def test_moving_an_aisle_and_bad_edits(self):
        names = shopping_list.listing()["aisles"]
        self.edit_aisle("Pets", "Pets", after="Bakery")
        self.assertEqual(shopping_list.listing()["aisles"][:4], ["Fruit & Veg", "Bakery", "Pets", "Meat & Fish"])
        self.edit_aisle("Pets", "Pets", after="Baby")
        self.assertEqual(shopping_list.listing()["aisles"], names)
        self.edit_aisle("Pets", "Pets", after="Other")
        self.assertEqual(shopping_list.listing()["aisles"], names)
        for aisle, name in (("Pets", "BABY"), ("Pets", ""), ("Pets", "other"), ("Other", "Misc"), ("Pets", "x" * 41)):
            with self.subTest(aisle=aisle, name=name), self.assertRaises(ValueError):
                self.edit_aisle(aisle, name)
        self.assertFalse(self.edit_aisle("Garage", "Shed"))
        self.assertEqual((shopping_list.listing()["aisles"], self.started), (names, []))

    def test_aisle_limits(self):
        for name in ("", "  ", "x" * 41, "fruit & veg", "OTHER", "a\x07b", None):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.add_aisle(name)
        with self.assertRaises(ValueError):
            shopping_list.remove_aisle("Other")
        self.add_aisle("Entrance", after="")
        self.add_aisle("Last", after="Other")
        names = shopping_list.listing()["aisles"]
        self.assertEqual((names[0], names[-2:]), ("Entrance", ["Last", "Other"]))
        for number in range(shopping_list.MAX_AISLES - len(names)):
            self.add_aisle(f"Extra {number}")
        with self.assertRaises(ValueError):
            self.add_aisle("One too many")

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

    def test_offers_to_add_what_is_missing(self):
        self.say("add milk to the shopping list")

        def ask(phrase):
            return todo_lists.result(todo_lists.match(phrase), None,
                                     offer=lambda items: todo_lists.remember_offer("kitchen", items)).reply
        self.assertEqual(ask("is there any bread on the shopping list"),
                         "No, bread isn't on the shopping list. Want me to add it?")
        self.assertIsNone(todo_lists.take_offer("yes", "lounge"))
        self.assertEqual(todo_lists.take_offer("Yes, please.", "kitchen"), ("yes", ["bread"]))
        self.assertIsNone(todo_lists.take_offer("yes", "kitchen"), "only once")
        self.assertEqual(ask("are milk, eggs and jam on the list"),
                         "Milk is on the shopping list, but not eggs and jam. Want me to add eggs and jam?")
        self.assertIsNone(todo_lists.take_offer("what time is it", "kitchen"))
        self.assertIsNone(todo_lists.take_offer("yes", "kitchen"), "something else was said in between")
        for phrase, answer in {"yes add them": "yes", "add it to the list please": "yes", "ja": "yes", "go on": "yes",
                               "Yes, put it on the shopping list": "yes", "no thanks": "no", "leave it": "no",
                               "yesterday": None, "add milk to the list": None, "": None, "no idea": None}.items():
            with self.subTest(phrase=phrase):
                todo_lists.remember_offer("kitchen", ["jam"])
                found = todo_lists.take_offer(phrase, "kitchen")
                self.assertEqual(found and found[0], answer)
        todo_lists.remember_offer("kitchen", ["jam"])
        with patch.object(todo_lists, "OFFER_SECONDS", -1):
            self.assertIsNone(todo_lists.take_offer("yes", "kitchen"))
        self.assertEqual(ask("is milk on the list"), "Yes, Milk is on the shopping list.")
        self.assertEqual(ask("is it on the list"), "No, it isn't on the shopping list.")
        self.assertFalse(todo_lists.offered("kitchen"))

    def test_a_long_list_is_not_read_out(self):
        shopping_list.add([f"Item number {word}" for word in "a b c d e f".split()])
        self.assertIn("Item number f", self.say("what's on the shopping list").reply)
        shopping_list.add(["milk"])
        self.assertEqual(self.say("what's on the shopping list").reply,
                         "It would be faster to ask me if something is on the shopping list.")
        self.assertEqual(self.say("is milk on the shopping list").reply, "Yes, Milk is on the shopping list.")
        shopping_list.tick_names(["milk"])  # what's in the basket doesn't count
        self.assertIn("6 things", self.say("what's on the shopping list").reply)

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
        edited = self.post({"action": "edit", "id": milk["id"], "name": "Oat milk", "quantity": "2"})[1]["items"][-1]
        self.assertEqual((edited["name"], edited["quantity"]), ("Oat milk", "2"))
        self.assertEqual(self.post({"action": "edit", "id": milk["id"], "name": "Oat milk", "quantity": 2})[0], 400)
        self.assertEqual(self.post({"action": "clear_done"})[1]["items"][0]["name"], "Bread")
        self.assertEqual(self.post({"action": "remove", "id": milk["id"]})[0], 404)
        shopping_routes.handle_get(self.handler)
        self.assertEqual(self.handler.sent[-1][1]["aisles"][0], "Fruit & Veg")

    def test_categories(self):
        with patch.object(shopping_list, "_start_learning") as learning:
            status, payload = self.post({"action": "add_aisle", "aisle": "Pasta & Sauces", "after": "Bakery"})
        learning.assert_called_once()
        self.assertEqual((status, payload["aisles"][2]), (200, "Pasta & Sauces"))
        self.assertEqual(self.post({"action": "add_aisle", "aisle": "pasta & sauces"}),
                         (400, {"error": "Pasta & Sauces is already a category."}))
        edit = {"action": "edit_aisle", "aisle": "Bakery", "name": "Bread", "after": "Pasta & Sauces"}
        self.assertEqual(self.post(edit)[1]["aisles"][:3], ["Fruit & Veg", "Pasta & Sauces", "Bread"])
        self.assertEqual(self.post(edit)[0], 404)
        self.assertEqual(self.post({"action": "edit_aisle", "aisle": "Bread"})[0], 400)
        status, payload = self.post({"action": "remove_aisle", "aisle": "Pasta & Sauces"})
        self.assertEqual((status, "Pasta & Sauces" in payload["aisles"]), (200, False))
        self.assertEqual(self.post({"action": "remove_aisle", "aisle": "Pasta & Sauces"})[0], 404)
        self.assertEqual(self.post({"action": "remove_aisle", "aisle": "Other"})[0], 400)
        self.assertEqual(self.post({"action": "add_aisle", "aisle": "X", "after": 3})[0], 400)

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
