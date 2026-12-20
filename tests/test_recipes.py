"""Recipes from Paprika: matching, the kiosk screen, hands-free steps, timers, shopping and the meal plan."""
import json
import unittest
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch
from zoneinfo import ZoneInfo

from declan.core.execution_results import Outcome
from declan.ha import briefing, house_info, paprika, recipe_screen
from declan.http import recipe_routes
from declan.turn import line_freshness, recipes

KITCHEN = "assist_satellite.kitchen_kiosk"
LOUNGE = "assist_satellite.lounge_kiosk"
CONNECTION: tuple = ("http://ha", {}, object())
NOW = 1_800_000_000.0
BREAD: dict = {"uid": "ECA15BBD-8820", "name": "Banana Bread", "categories": [], "rating": 4, "favourite": False,
         "servings": "Serves 4-6", "prep_time": "30 min", "cook_time": "1 hr", "total_time": "", "total_minutes": 90,
         "source": "example.com", "source_url": "", "description": "",
         "ingredients": ["For the loaf:", "3 ripe bananas", "200g plain flour", "2 large eggs", "Salt and pepper",
                         "100g butter, melted"],
         "directions": ["Heat the oven to 180C.", "Mash the bananas and mix everything.",
                        "Bake for 50-55 minutes until golden."], "notes": ""}
MUFFINS: dict = {**BREAD, "uid": "11111111-2222", "name": "Banana Muffins", "total_minutes": 35}
PANCAKES: dict = {**BREAD, "uid": "33333333-4444", "name": "Banana Pancakes", "total_minutes": 20}
SCREENS = [recipe_screen.Screen(KITCHEN, "Kitchen", "select.kitchen_kiosk_dashboard_view", "declan-recipe",
                                "button.kitchen_kiosk_close_overlays", "button.kitchen_kiosk_go_to_dashboard",
                                "button.kitchen_kiosk_postpone_screensaver", "light.kitchen_kiosk_screen")]
DISPATCHED = SimpleNamespace(reply="Banana bread timer set for 50 minutes.", outcome=Outcome.TIMER_SET)


class RecipeTestCase(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.path = folder / "recipes.json"
        self.enterContext(patch.object(recipes, "PATH", self.path))
        self.enterContext(patch.object(line_freshness, "PATH", folder / "fresh.sqlite3"))
        self.enterContext(patch.object(line_freshness, "_start_top_up", Mock()))
        self.book = {row["uid"]: row for row in (BREAD, MUFFINS, PANCAKES)}
        self.search = self.enterContext(patch.object(paprika, "search", side_effect=self._search))
        self.enterContext(patch.object(paprika, "get", side_effect=lambda connection, uid: self.book[uid]))
        self.enterContext(patch.object(recipe_screen, "screens", return_value=SCREENS))
        self.show = self.enterContext(patch.object(recipe_screen, "show"))
        self.close = self.enterContext(patch.object(recipe_screen, "close"))
        self.awake = self.enterContext(patch.object(recipe_screen, "keep_awake"))
        self.dispatch = Mock(return_value=DISPATCHED)
        self.added: list[str] = []
        self.now = NOW

    def _search(self, connection, *, query="", ingredients=(), max_minutes=None, favourites=False, min_rating=0, limit=5):
        words = query.casefold().split()
        found = [row for row in self.book.values() if all(word in row["name"].casefold() for word in words)
                 and all(item in " ".join(row["ingredients"]).casefold() for item in ingredients)]
        if max_minutes:
            found = [row for row in found if row["total_minutes"] <= max_minutes]
        if favourites:
            found = [row for row in found if row["favourite"]]
        found = [row for row in found if row["rating"] >= min_rating]
        return found[:limit], len(found), True

    def add_to_list(self, name):
        if name in self.added:
            return "already"
        self.added.append(name)
        return "added"

    def say(self, text, origin=KITCHEN, *, guest=False, connection=CONNECTION):
        request = recipes.match(text, origin, path=self.path, now=self.now)
        self.assertIsNotNone(request, text)
        result = recipes.answer(request, connection=connection, origin=origin, guest=guest, dispatch=self.dispatch,
                                add_to_list=self.add_to_list, path=self.path, now=self.now)
        self.now += 5
        return result

    def state(self):
        return json.loads(self.path.read_text())


class MatchTests(RecipeTestCase):
    def test_requests(self):
        cases = {
            "Show me the banana bread recipe": ("show", "banana bread", None, True),
            "can you pull up the recipe for flapjacks on the lounge screen please": ("show", "flapjacks", "lounge", True),
            "what can I make with chicken and rice": ("search", "", ["chicken", "rice"], None),
            "find me a quick pasta recipe": ("search", "pasta", [], 30),
            "any chicken recipes under 45 minutes": ("search", "chicken", [], 45),
            "find me a chicken recipe with rice": ("search", "chicken", ["rice"], None),
            "recipes with spinach": ("search", "spinach", [], None),
            "what should we have for dinner tonight": ("suggest",),
            "what's for dinner": ("meals", "dinner", 0),
            "what's for tea tomorrow": ("meals", "dinner", 1),
            "what's on the meal plan": ("meals", None, 0),
            "show tonight's dinner": ("meal_show", "dinner", 0, None),
            "add the banana bread ingredients to the shopping list": ("shop", "banana bread"),
            "add the ingredients to the shopping list": ("shop", None),
            "how do I make flapjacks": ("show", "flapjacks", None, False),
        }
        for text, expected in cases.items():
            with self.subTest(text):
                self.assertEqual(recipes.match(text, KITCHEN, path=self.path), expected)

    def test_other_commands_are_left_alone(self):
        for text in ("add milk to the shopping list", "next song", "next", "next step", "play some music",
                     "show me the lights", "find my phone", "find the movie Inception", "what can you do",
                     "yes", "the second one", "turn on the kitchen lights", "what time is it"):
            with self.subTest(text):
                self.assertIsNone(recipes.match(text, KITCHEN, path=self.path))

    def test_cooking_words_only_while_a_recipe_is_open(self):
        self.say("show me the banana bread recipe")
        for text, expected in {"next": ("step", "next"), "what's next": ("step", "next"),
                               "previous step": ("step", "previous"), "repeat that": ("step", "repeat"),
                               "go to step four": ("step", 4), "step 2": ("step", 2), "start cooking": ("step", 1),
                               "read the ingredients": ("ingredients",), "how much flour do i need": ("amount", "flour"),
                               "close the recipe": ("close",), "I'm done cooking": ("close",)}.items():
            with self.subTest(text):
                self.assertEqual(recipes.match(text, KITCHEN, path=self.path, now=self.now), expected)
        self.assertIsNone(recipes.match("next song", KITCHEN, path=self.path, now=self.now))

    def test_bare_next_goes_back_to_music_once_cooking_has_gone_quiet(self):
        self.say("show me the banana bread recipe")
        later = self.now + recipes.BARE_NEXT_SECONDS + 1
        self.assertIsNone(recipes.match("next", KITCHEN, path=self.path, now=later))
        self.assertEqual(recipes.match("next step", KITCHEN, path=self.path, now=later), ("step", "next"))


class ShowTests(RecipeTestCase):
    def test_opens_on_the_kiosk_that_heard_you(self):
        result = self.say("show me the banana bread recipe")
        self.assertIs(result.outcome, Outcome.CONFIRMED)
        self.assertIn("Banana Bread is up on the kitchen screen. 5 ingredients and about an hour 30 minutes.",
                      result.reply)
        self.show.assert_called_once_with(CONNECTION, SCREENS[0])
        page = recipes.current(path=self.path, now=self.now)
        self.assertEqual((page["recipe"]["name"], page["step"], page["room"]), ("Banana Bread", -1, "Kitchen"))
        self.assertEqual(page["opened"], NOW)
        self.assertEqual(recipes.set_step(1, path=self.path, now=self.now + 60)["opened"], NOW,
                         "a step isn't a new opening, so struck-through ingredients stay")

    def test_a_satellite_without_a_screen_uses_the_kitchen(self):
        self.say("show me the banana bread recipe", origin="assist_satellite.utility_puck")
        self.show.assert_called_once_with(CONNECTION, SCREENS[0])

    def test_a_room_without_a_screen_still_opens_the_recipe_for_voice(self):
        result = self.say("pull up the banana bread recipe on the lounge screen")
        self.assertIs(result.outcome, Outcome.PARTIAL)
        self.assertIn("There's no recipe screen in the lounge", result.reply)
        self.show.assert_not_called()
        self.assertIn("Step 1 of 3", self.say("next step").reply)

    def test_screen_failure_is_said_plainly(self):
        self.show.side_effect = OSError("Home Assistant returned 400")
        result = self.say("show me the banana bread recipe")
        self.assertIs(result.outcome, Outcome.PARTIAL)
        self.assertIn("I couldn't put Banana Bread on the Kitchen screen", result.reply)

    def test_several_matches_ask_which_and_listen(self):
        result = self.say("show me the banana recipe")
        self.assertEqual(result.reply, "I've got Banana Bread, Banana Muffins and Banana Pancakes. Which one?")
        self.assertTrue(result.listen)
        self.assertIn("Banana Muffins is up", self.say("the second one").reply)

    def test_answer_by_name(self):
        self.say("show me the banana recipe")
        self.assertIn("Banana Pancakes is up", self.say("pancakes").reply)

    def test_nothing_found(self):
        result = self.say("show me the lasagne recipe")
        self.assertEqual(result.reply, "There's no lasagne recipe in Paprika.")
        self.assertIs(result.outcome, Outcome.UNRESOLVED)

    def test_loose_phrases_fall_through_when_paprika_has_nothing(self):
        request = recipes.match("how do I make a negroni", KITCHEN, path=self.path)
        self.assertIsNone(recipes.answer(request, connection=CONNECTION, origin=KITCHEN, path=self.path))

    def test_paprika_unavailable(self):
        self.search.side_effect = paprika.RecipesUnavailable("Home Assistant returned 400")
        result = self.say("show me the banana bread recipe")
        self.assertIs(result.outcome, Outcome.UNAVAILABLE)
        self.assertIn("Recipe search switched on", result.reply)


class CookingTests(RecipeTestCase):
    def setUp(self):
        super().setUp()
        self.say("show me the banana bread recipe")

    def test_steps_forward_back_repeat_and_jump(self):
        self.assertEqual(self.say("next step").reply, "Step 1 of 3: Heat the oven to 180C.")
        self.assertEqual(self.say("next").reply, "Step 2 of 3: Mash the bananas and mix everything.")
        self.assertEqual(self.say("go back").reply, "Step 1 of 3: Heat the oven to 180C.")
        self.assertEqual(self.say("repeat that").reply, "Step 1 of 3: Heat the oven to 180C.")
        self.assertIn("Step 3 of 3", self.say("step 3").reply)
        self.assertIn("That was the last step", self.say("next").reply)
        self.assertEqual(recipes.current(path=self.path, now=self.now)["step"], 2)
        self.awake.assert_called()

    def test_another_room_follows_the_open_recipe(self):
        self.assertEqual(self.say("next step", origin=LOUNGE).reply, "Step 1 of 3: Heat the oven to 180C.")

    def test_a_timed_step_offers_a_timer(self):
        result = self.say("step 3")
        self.assertEqual(result.reply, "Step 3 of 3: Bake for 50-55 minutes until golden. Want a 50-minute timer?")
        self.assertTrue(result.listen)
        result = self.say("yes please")
        self.dispatch.assert_called_once_with("set a banana bread timer for 50 minutes")
        self.assertEqual((result.reply, result.outcome), (DISPATCHED.reply, Outcome.TIMER_SET))

    def test_no_thanks_and_late_answers(self):
        self.say("step 3")
        self.assertEqual(self.say("no thanks").reply, "Fine.")
        self.say("step 3")
        self.now += recipes.OFFER_SECONDS + 1
        self.assertIsNone(recipes.match("yes", KITCHEN, path=self.path, now=self.now))
        self.dispatch.assert_not_called()

    def test_ingredients_skip_headings(self):
        self.assertEqual(self.say("read the ingredients").reply,
                         "Banana Bread needs 3 ripe bananas, 200g plain flour, 2 large eggs, Salt and pepper and "
                         "100g butter, melted.")

    def test_how_much(self):
        self.assertEqual(self.say("how much flour do i need").reply, "200g plain flour.")
        self.assertEqual(self.say("how many eggs").reply, "2 large eggs.")
        self.assertEqual(self.say("how much sugar").reply, "Banana Bread doesn't use sugar.")

    def test_close_goes_back_to_the_dashboard(self):
        result = self.say("close the recipe")
        self.assertIs(result.outcome, Outcome.CONFIRMED)
        self.assertIn(result.reply, recipes.LINES["close"])
        self.close.assert_called_once_with(CONNECTION, SCREENS[0])
        self.assertIsNone(recipes.current(path=self.path, now=self.now))
        self.assertIsNone(recipes.match("next step", KITCHEN, path=self.path, now=self.now))

    def test_untouched_recipes_close_themselves(self):
        self.assertIsNone(recipes.current(path=self.path, now=self.now + recipes.SESSION_SECONDS + 1))


class SearchTests(RecipeTestCase):
    def test_lists_three_and_listens(self):
        result = self.say("find me a banana recipe")
        self.assertEqual(result.reply, "Try Banana Bread, Banana Muffins and Banana Pancakes. Which one?")
        self.assertTrue(result.listen)
        self.assertIn("Banana Pancakes is up", self.say("the last one").reply)

    def test_quick_means_thirty_minutes(self):
        result = self.say("find me a quick banana recipe")
        self.assertEqual(result.reply, "Just one: Banana Pancakes. Want it up?")
        self.assertIn("Banana Pancakes is up", self.say("yes").reply)

    def test_nothing_matches(self):
        self.assertEqual(self.say("what can I make with kale").reply, "Nothing in Paprika with kale.")

    def test_suggestions_are_hearted_or_four_stars_and_up(self):
        self.book = {name: {**BREAD, "uid": name, "name": name, "rating": rating, "favourite": heart}
                     for name, rating, heart in (("Heart", 0, True), ("Four", 4, False), ("Both", 5, True),
                                                 ("Three", 3, False), ("Plain", 0, False))}
        with patch.object(recipes, "_RANDOM") as chosen:
            chosen.sample.side_effect = lambda found, count: found[:count]
            self.say("what should we cook tonight")
        offered = [row["name"] for row in chosen.sample.call_args.args[0]]
        self.assertEqual(sorted(offered), ["Both", "Four", "Heart"], "each once, and nothing else")

    def test_suggestions(self):
        result = self.say("what should we cook tonight")
        self.assertTrue(result.reply.startswith("How about "))
        self.assertTrue(result.listen)


class ShoppingTests(RecipeTestCase):
    def test_named_recipe_ingredients_without_quantities(self):
        result = self.say("add the banana bread ingredients to the shopping list")
        self.assertEqual(self.added, ["Ripe bananas", "Plain flour", "Eggs", "Butter"])
        self.assertTrue(result.reply.startswith("Added 4 things for Banana Bread to the shopping list."))
        self.assertIs(result.outcome, Outcome.CONFIRMED)

    def test_open_recipe_and_things_already_on_the_list(self):
        self.added.append("Eggs")
        self.say("show me the banana bread recipe")
        result = self.say("add the ingredients to the shopping list")
        self.assertTrue(result.reply.startswith("Added 3 things for Banana Bread to the shopping list; 1 was already "
                                                "on it."))

    def test_everything_already_there(self):
        self.say("add the banana bread ingredients to the shopping list")
        self.assertEqual(self.say("add the banana bread ingredients to the shopping list").reply,
                         "Everything for Banana Bread is already on the shopping list.")

    def test_no_recipe_open(self):
        self.assertEqual(self.say("add the ingredients to the shopping list").reply, "Which recipe? There's none open.")

    def test_ambiguous_name_asks_then_adds(self):
        self.assertTrue(self.say("add the banana ingredients to the shopping list").listen)
        self.assertIn("for Banana Muffins", self.say("muffins").reply)
        self.show.assert_not_called()

    def test_item_names(self):
        for line, name in {"500g chicken thighs, diced": "Chicken thighs", "1 x 400g can coconut milk": "Coconut milk",
                           "2 cloves garlic": "Garlic", "½ tsp bay leaves": "Bay leaves",
                           "200ml double cream (or single)": "Double cream", "Olive oil, for frying": "Olive oil",
                           "a pinch of salt": None, "Water": None}.items():
            with self.subTest(line):
                self.assertEqual(recipes.shopping_name(line), name)


class MealPlanTests(RecipeTestCase):
    def setUp(self):
        super().setUp()
        self.calendars = self.enterContext(patch.object(paprika, "meal_calendars",
                                                        return_value=[("Dinner", "calendar.paprika_dinner")]))
        self.meals = self.enterContext(patch.object(paprika, "meals", return_value=[("Dinner", "Banana Bread")]))

    def test_dinner_then_the_recipe(self):
        result = self.say("what's for dinner tonight")
        self.assertEqual(result.reply, "Dinner tonight is Banana Bread. Want the recipe up?")
        self.assertTrue(result.listen)
        self.assertIn("Banana Bread is up", self.say("yes").reply)

    def test_tomorrow_and_nothing_planned(self):
        self.meals.return_value = []
        self.assertEqual(self.say("what's for dinner tomorrow").reply,
                         "Nothing's planned for dinner tomorrow. Ask me what you can make.")
        self.assertEqual(self.meals.call_args.kwargs["day"], 1)

    def test_show_tonights_dinner(self):
        self.assertIn("Banana Bread is up", self.say("show tonight's dinner").reply)

    def test_no_meal_plan(self):
        self.calendars.return_value = []
        self.assertEqual(self.say("what's on the meal plan").outcome, Outcome.NOT_CONFIGURED)


class StepDurationTests(unittest.TestCase):
    def test_durations(self):
        for text, seconds in {"Bake for 35-40 minutes.": 2100, "Simmer for 1 hour 15 minutes.": 4500,
                              "Rest 2 hrs": 7200, "Mix well.": None, "Cook 30 seconds": None,
                              "Leave for 24 hours": None}.items():
            with self.subTest(text):
                self.assertEqual(recipes.step_duration(text), seconds)


class PageRouteTests(RecipeTestCase):
    def run_route(self, method, body=None):
        sent = []
        handler = SimpleNamespace(send_json=lambda status, payload: sent.append((status, payload)))
        with patch.object(recipes, "time", return_value=self.now):
            if method == "GET":
                recipe_routes.handle_get(handler)
            else:
                recipe_routes.handle_post(handler, body, connection=CONNECTION)
        return sent[-1]

    def test_empty_page(self):
        self.assertEqual(self.run_route("GET"), (200, recipe_routes._EMPTY))

    def test_page_steps_and_done(self):
        self.say("show me the banana bread recipe")
        status, page = self.run_route("GET")
        self.assertEqual((status, page["recipe"]["name"], page["step"]), (200, "Banana Bread", -1))
        self.assertEqual(self.run_route("POST", {"action": "step", "step": 7})[1]["step"], 2)
        self.assertEqual(self.run_route("POST", {"action": "step", "step": 0})[1]["step"], 0)
        self.assertEqual(self.run_route("POST", {"action": "close"}), (200, recipe_routes._EMPTY))
        self.close.assert_called_once_with(CONNECTION, SCREENS[0])

    def test_bad_changes(self):
        for body in (None, {}, {"action": "step"}, {"action": "step", "step": "2"}, {"action": "close", "x": 1},
                     {"action": "step", "step": 1000}):
            with self.subTest(body):
                self.assertEqual(self.run_route("POST", body)[0], 400)


class ScreenTests(unittest.TestCase):
    ROW = (KITCHEN, "Kitchen", "select.kitchen_kiosk_dashboard_view", ["lovelace/0", "declan-recipe", "declan-shopping"],
           "button.kitchen_kiosk_close_overlays", "button.kitchen_kiosk_go_to_dashboard",
           "button.kitchen_kiosk_postpone_screensaver", "light.kitchen_kiosk_screen")

    def test_parse(self):
        self.assertEqual(recipe_screen.parse([list(self.ROW)]), SCREENS)
        no_option = [*self.ROW[:3], ["lovelace/0"], *self.ROW[4:]]
        no_select = [self.ROW[0], "Lounge", "", [], "", "", "", ""]
        self.assertEqual(recipe_screen.parse([no_option, no_select, "junk", [1, 2]]), [])

    def test_choose(self):
        self.assertIsNone(recipe_screen.choose(SCREENS, room="lounge"))
        self.assertEqual(recipe_screen.choose(SCREENS, room="the kitchen"), SCREENS[0])
        self.assertEqual(recipe_screen.choose(SCREENS, satellite="assist_satellite.other"), SCREENS[0])
        self.assertIsNone(recipe_screen.choose([], satellite=KITCHEN))

    def test_show_wakes_closes_overlays_and_opens_the_page(self):
        calls = []
        with patch.object(recipe_screen.ha_reads, "call", side_effect=lambda c, path, data, timeout: calls.append(
                (path, data))):
            recipe_screen.show(CONNECTION, SCREENS[0])
            recipe_screen.keep_awake(CONNECTION, SCREENS[0])
            recipe_screen.close(CONNECTION, SCREENS[0])
        self.assertEqual(calls, [
            ("/api/services/light/turn_on", {"entity_id": "light.kitchen_kiosk_screen"}),
            ("/api/services/button/press", {"entity_id": "button.kitchen_kiosk_close_overlays"}),
            ("/api/services/select/select_option", {"entity_id": "select.kitchen_kiosk_dashboard_view",
                                                    "option": "declan-recipe"}),
            ("/api/services/button/press", {"entity_id": "button.kitchen_kiosk_postpone_screensaver"}),
            ("/api/services/button/press", {"entity_id": "button.kitchen_kiosk_go_to_dashboard"})])

    def test_a_failed_wake_still_opens_the_page(self):
        def call(connection, path, data, timeout):
            if path != "/api/services/select/select_option":
                raise OSError("Home Assistant returned 500")
        with patch.object(recipe_screen.ha_reads, "call", side_effect=call) as mocked:
            recipe_screen.show(CONNECTION, SCREENS[0])
        self.assertEqual(mocked.call_count, 3)


class PaprikaClientTests(unittest.TestCase):
    def test_search_and_get(self):
        replies = {"search_recipes": {"service_response": {"recipes": [BREAD, {"uid": "bad uid!", "name": "x"}],
                                                           "total_matches": 7, "library": {"ready": False}}},
                   "get_recipe": {"service_response": {"recipe": BREAD}}}
        sent = []

        def call(connection, path, data, timeout):
            sent.append((path, data))
            return replies[path.split("/")[-1].split("?")[0]]
        with patch.object(paprika.ha_reads, "call", side_effect=call):
            found, total, ready = paprika.search(CONNECTION, query="banana", ingredients=["eggs"], max_minutes=30,
                                                 favourites=True, min_rating=4, limit=80)
            recipe = paprika.get(CONNECTION, BREAD["uid"])
        self.assertEqual(([row["name"] for row in found], total, ready), (["Banana Bread"], 7, False))
        self.assertEqual(sent[0], ("/api/services/paprika/search_recipes?return_response",
                                   {"query": "banana", "limit": 50, "ingredients": ["eggs"], "max_total_minutes": 30,
                                    "favourites_only": True, "min_rating": 4}))
        self.assertEqual(recipe["name"], "Banana Bread")

    def test_refusals_become_recipes_unavailable(self):
        with patch.object(paprika.ha_reads, "call", side_effect=OSError("Home Assistant returned 400")), \
                self.assertRaises(paprika.RecipesUnavailable):
            paprika.search(CONNECTION, query="x")
        with self.assertRaises(paprika.RecipesUnavailable):
            paprika.search(None, query="x")
        with self.assertRaises(paprika.RecipesUnavailable):
            paprika.get(CONNECTION, "../etc")

    def test_meal_plan(self):
        rows = [["Paprika Dinner", "calendar.paprika_dinner"], ["", "calendar.paprika_lunch"], "junk"]
        events = {"calendar.paprika_dinner": [{"summary": "Spinach Dal", "start": "2026-12-16"}],
                  "calendar.paprika_lunch": [{"summary": "Soup", "start": "2026-12-16"}]}
        with patch.object(paprika.ha_reads, "template", return_value=rows), \
                patch.object(briefing, "calendar_rows", return_value=events) as read:
            self.assertEqual(paprika.meal_calendars(CONNECTION),
                             [("Dinner", "calendar.paprika_dinner"), ("lunch", "calendar.paprika_lunch")])
            now = datetime(2026, 12, 16, 8, 0, tzinfo=ZoneInfo("Europe/London"))
            self.assertEqual(paprika.meals(CONNECTION, now=now, meal="dinner"), [("Dinner", "Spinach Dal")])
            self.assertEqual(read.call_args.args[1], ["calendar.paprika_dinner"])
            self.assertEqual(len(paprika.meals(CONNECTION, now=now, day=1)), 2)


class BriefingDinnerTests(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(house_info, "PATH", folder / "house-info.json"))

    def test_dinner_line(self):
        with patch.object(paprika, "meals", return_value=[("Dinner", "Spinach Dal"), ("Dinner", "Naan")]):
            self.assertEqual(briefing.dinner(CONNECTION), "Dinner tonight: Spinach Dal and Naan.")
        with patch.object(paprika, "meals", return_value=[]):
            self.assertIsNone(briefing.dinner(CONNECTION))

    def test_dinner_is_a_briefing_item(self):
        self.assertIn("dinner", house_info.BRIEFING_ITEMS)
        house_info.save({"briefing": "dinner"})
        with patch.object(paprika, "meals", return_value=[("Dinner", "Spinach Dal")]):
            self.assertEqual(briefing.compose(CONNECTION), "Dinner tonight: Spinach Dal.")

    def test_meal_calendars_stay_out_of_on_the_calendar(self):
        with patch.object(briefing.ha_reads, "template", return_value=["calendar.family"]) as template, \
                patch.object(briefing.icloud_calendar, "ids", return_value=[]):
            briefing._calendars(CONNECTION)
        self.assertIn("reject('in', integration_entities('paprika'))", template.call_args.args[1])


if __name__ == "__main__":
    unittest.main()
