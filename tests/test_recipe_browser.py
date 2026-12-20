"""The Recipe page's browser (browse, view, cook) and Settings -> Paprika (status, Sync now)."""
import asyncio
import unittest
from unittest.mock import patch

from declan.ha import paprika, recipe_screen
from declan.http import recipe_routes
from declan.turn import recipes
from tests.test_recipe_ha import ENTRY, Session, load
from tests.test_recipes import BREAD, CONNECTION, KITCHEN, SCREENS, RecipeTestCase


def _summary(number):
    return {"uid": f"UID-{number:04d}", "name": f"Recipe {number:04d}", "categories": ["Dinner"], "rating": 3,
            "favourite": number % 2 == 0, "total_minutes": 20 + number, "total_time": "", "ingredients": ["eggs"]}


class FakePaprika:
    """paprika.search_recipes and sync_recipes through ha_reads.call; ``offset`` refused when old."""

    def __init__(self, count, *, old=False, sync=True, last_synced="2026-12-16T18:00:00+00:00"):
        self.rows = [_summary(number) for number in range(count)]
        self.old, self.sync, self.sent = old, sync, []
        self.library = {"recipes": count, "ready": True, "syncing": False}
        if last_synced is not None:
            self.library["last_synced"] = last_synced

    def __call__(self, connection, path, data, timeout):
        action = path.split("/")[-1].split("?")[0]
        self.sent.append((action, dict(data)))
        if action == "sync_recipes":
            if not self.sync:
                raise OSError("Home Assistant returned 400")
            return {"service_response": {"library": {**self.library, "syncing": True}}}
        if "offset" in data and self.old:
            raise OSError("Home Assistant returned 400")
        start = data.get("offset", 0)
        return {"service_response": {"recipes": self.rows[start:start + data["limit"]],
                                     "total_matches": len(self.rows), "library": self.library}}


class BrowseClientTests(unittest.TestCase):
    def setUp(self):
        paprika.forget_browse()
        self.addCleanup(paprika.forget_browse)

    def test_pages_through_every_recipe_sorted_by_name(self):
        fake = FakePaprika(123)
        with patch.object(paprika.ha_reads, "call", side_effect=fake):
            found = paprika.browse(CONNECTION)
        self.assertEqual((len(found["recipes"]), found["total"], found["complete"], found["ready"]),
                         (123, 123, True, True))
        self.assertEqual([data.get("offset") for _, data in fake.sent], [None, 50, 100])
        self.assertEqual(found["recipes"][0], {"uid": "UID-0000", "name": "Recipe 0000", "categories": ["Dinner"],
                                               "rating": 3, "favourite": True, "total_minutes": 20,
                                               "total_time": "", "ingredients": "eggs", "photo": None})

    def test_cached_for_a_while_unless_fresh(self):
        fake = FakePaprika(3)
        with patch.object(paprika.ha_reads, "call", side_effect=fake):
            paprika.browse(CONNECTION)
            paprika.browse(CONNECTION)
            self.assertEqual(len(fake.sent), 1)
            paprika.browse(CONNECTION, fresh=True)
        self.assertEqual(len(fake.sent), 2)

    def test_older_integration_lists_the_first_fifty(self):
        fake = FakePaprika(80, old=True)
        with patch.object(paprika.ha_reads, "call", side_effect=fake):
            found = paprika.browse(CONNECTION)
        self.assertEqual((len(found["recipes"]), found["total"], found["complete"]), (50, 80, False))

    def test_unreachable_paprika_raises(self):
        with patch.object(paprika.ha_reads, "call", side_effect=OSError("Home Assistant returned 400")), \
                self.assertRaises(paprika.RecipesUnavailable):
            paprika.browse(CONNECTION)

    def test_status_and_sync(self):
        fake = FakePaprika(12)
        with patch.object(paprika.ha_reads, "call", side_effect=fake):
            self.assertEqual(paprika.status(CONNECTION),
                             {"recipes": 12, "ready": True, "syncing": False,
                              "last_synced": "2026-12-16T18:00:00+00:00", "reports_last_synced": True})
            self.assertTrue(paprika.sync(CONNECTION)["syncing"])
        self.assertEqual(fake.sent[-1], ("sync_recipes", {}))

    def test_older_integration_status_and_sync(self):
        fake = FakePaprika(12, sync=False, last_synced=None)
        with patch.object(paprika.ha_reads, "call", side_effect=fake):
            info = paprika.status(CONNECTION)
            self.assertEqual((info["last_synced"], info["reports_last_synced"]), (None, False))
            with self.assertRaises(paprika.SyncUnsupported):
                paprika.sync(CONNECTION)
        with patch.object(paprika.ha_reads, "call", side_effect=OSError("Home Assistant returned 400")), \
                self.assertRaises(paprika.RecipesUnavailable) as caught:
            paprika.sync(CONNECTION)
        self.assertNotIsInstance(caught.exception, paprika.SyncUnsupported)


class PhotoTests(unittest.TestCase):
    LINK = "/api/paprika/photo/01MA02W9HW4R2M2A837WPM77JT/ECA15BBD-8820?authSig=eyJhbGci.eyJpc3Mi.c2lnbmF0dXJl"
    BAD = ("x.jpg", "https://evil.example/api/paprika/photo/E/A?authSig=x", "/api/paprika/photo/E/A",
           "/api/paprika/photo/E/A?authSig=x&next=/", "/api/paprika/photo/E/../../x?authSig=x", 7)

    def test_only_the_integrations_signed_link_is_kept(self):
        self.assertEqual(paprika.photo({"photo": self.LINK}), self.LINK)
        for bad in self.BAD:
            with self.subTest(bad):
                self.assertIsNone(paprika.photo({"photo": bad}))
        self.assertIsNone(paprika.photo({}))

    def test_browse_rows_carry_the_photo(self):
        paprika.forget_browse()
        self.addCleanup(paprika.forget_browse)
        fake = FakePaprika(2)
        fake.rows[0]["photo"] = self.LINK
        with patch.object(paprika.ha_reads, "call", side_effect=fake):
            rows = paprika.browse(CONNECTION)["recipes"]
        self.assertEqual([row["photo"] for row in rows], [self.LINK, None])

    def test_proxy_keeps_only_signed_links(self):
        view, _ = load("recipe_view", {"session": Session(payload={})})
        self.assertEqual(view.tidy_recipe({"name": "A", "photo": self.LINK})["photo"], self.LINK)
        for bad in self.BAD:
            with self.subTest(bad):
                self.assertIsNone(view.tidy_recipe({"name": "A", "photo": bad})["photo"])
        self.assertEqual(view.tidy({"recipe": None, "step": -1, "opened": 12.5})["opened"], 12.5)
        self.assertEqual(view.tidy({"recipe": None, "step": -1})["opened"], 0, "an older Declan doesn't send it")
        rows = view.tidy_browse({"recipes": [{"uid": "A", "name": "A", "photo": self.LINK},
                                             {"uid": "B", "name": "B", "photo": "javascript:alert(1)"}]})["recipes"]
        self.assertEqual([row["photo"] for row in rows], [self.LINK, None])


class ScreenListingTests(unittest.TestCase):
    @staticmethod
    def row(satellite, area, view, options):
        stem = view.split(".", 1)[-1].removesuffix("_dashboard_view")
        return [satellite, area, view, options, f"button.{stem}_close_overlays", f"button.{stem}_go_to_dashboard",
                f"button.{stem}_postpone_screensaver", f"light.{stem}_screen"]


    def setUp(self):
        ok = ["lovelace/0", "declan-recipe"]
        self.rows = [
            self.row("assist_satellite.lounge_kiosk", "Living Room", "select.lounge_dashboard_view", ok),
            self.row("assist_satellite.lounge_kiosk_2", "Living Room", "select.lounge_dashboard_view", ok),
            self.row("assist_satellite.kitchen_kiosk", "Kitchen", "select.kitchen_dashboard_view", ["lovelace/0"]),
            self.row("assist_satellite.kitchen_wyoming", "Kitchen", "", []),
            self.row("assist_satellite.garage_wyoming", "", "", []),
            self.row("assist_satellite.bedroom_wyoming", "Living Room", "", []),
        ]

    def test_one_button_per_kiosk_and_why_rooms_are_missing(self):
        with patch.object(recipe_screen.ha_reads, "template", return_value=self.rows):
            kiosks, missing = recipe_screen.listing(CONNECTION, fresh=True)
        self.assertEqual([(screen.satellite, screen.area) for screen in kiosks],
                         [("assist_satellite.lounge_kiosk", "Living Room")])
        self.assertEqual(missing, [("Garage Wyoming", recipe_screen.NO_KIOSK),
                                   ("Kitchen", recipe_screen.NO_OPTION)])
        # Voice from either of a kiosk's satellites still finds its screen.
        self.assertEqual(len(recipe_screen.parse(self.rows)), 2)

    def tearDown(self):
        recipe_screen.forget()


class BrowseRouteTests(RecipeTestCase):
    def run_route(self, body):
        sent = []
        handler = type("Handler", (), {"send_json": lambda self, status, payload: sent.append((status, payload))})()
        with patch.object(recipes, "time", return_value=self.now):
            recipe_routes.handle_post(handler, body, connection=CONNECTION)
        return sent[-1]

    def test_browse_lists_recipes_and_screens(self):
        listing = {"recipes": [{"uid": "A", "name": "A"}], "total": 1, "complete": True, "ready": True}
        missing = [("Kitchen", recipe_screen.NO_OPTION)]
        with patch.object(paprika, "browse", return_value=listing) as browse, \
                patch.object(recipe_screen, "listing", return_value=(SCREENS, missing)) as screens:
            status, payload = self.run_route({"action": "browse", "fresh": True})
        browse.assert_called_once_with(CONNECTION, fresh=True)
        screens.assert_called_once_with(CONNECTION, fresh=True)
        self.assertEqual((status, payload["screens"]), (200, [{"satellite": KITCHEN, "area": "Kitchen"}]))
        self.assertEqual(payload["unavailable"], [{"area": "Kitchen", "reason": recipe_screen.NO_OPTION}])

    def test_view_doesnt_open_the_recipe(self):
        status, payload = self.run_route({"action": "view", "uid": BREAD["uid"]})
        self.assertEqual((status, payload["preview"]["name"]), (200, "Banana Bread"))
        self.assertIsNone(recipes.current(path=self.path, now=self.now))
        self.show.assert_not_called()

    def test_cook_here_opens_it_without_a_kiosk(self):
        status, payload = self.run_route({"action": "cook", "uid": BREAD["uid"], "screen": ""})
        self.assertEqual((status, payload["recipe"]["name"], payload["step"], payload["shown"]),
                         (200, "Banana Bread", -1, ""))
        self.show.assert_not_called()
        self.assertEqual(self.state()["latest"], "panel")
        # "next step" by voice then follows the recipe opened here.
        self.assertIn("Step 1", self.say("next step", KITCHEN).reply)

    def test_cook_on_a_kiosk_puts_it_on_that_screen(self):
        status, payload = self.run_route({"action": "cook", "uid": BREAD["uid"], "screen": KITCHEN})
        self.assertEqual((status, payload["room"], payload["shown"]), (200, "Kitchen", "Kitchen"))
        self.show.assert_called_once_with(CONNECTION, SCREENS[0])

    def test_unknown_kiosk_and_bad_bodies(self):
        self.assertEqual(self.run_route({"action": "cook", "uid": BREAD["uid"], "screen": "assist_satellite.attic"})[0],
                         400)
        for body in ({"action": "view"}, {"action": "view", "uid": "../x"}, {"action": "browse", "fresh": "yes"}, {"action": "browse", "fresh": 1},
                     {"action": "cook", "uid": BREAD["uid"]}, {"action": "cook", "uid": BREAD["uid"], "screen": "x"}):
            with self.subTest(body):
                self.assertEqual(self.run_route(body)[0], 400)

    def test_paprika_unavailable(self):
        with patch.object(paprika, "browse", side_effect=paprika.RecipesUnavailable("no")):
            status, payload = self.run_route({"action": "browse"})
        self.assertEqual(status, 503)
        self.assertIn("Recipe search", payload["error"])


class BrowseProxyTests(unittest.TestCase):
    def setUp(self):
        self.box = {"session": Session(payload={})}
        self.view, _ = load("recipe_view", self.box)

    def test_changes_are_checked(self):
        good = ({"action": "browse"}, {"action": "browse", "fresh": True}, {"action": "view", "uid": "ABC-1"},
                {"action": "cook", "uid": "ABC-1", "screen": ""}, {"action": "cook", "uid": "ABC-1", "screen": KITCHEN})
        for body in good:
            self.assertTrue(self.view.valid_change(body), body)
        bad: tuple = ({"action": "browse", "fresh": 1}, {"action": "view", "uid": "a b"},
                      {"action": "cook", "uid": "A", "screen": "light.x"}, {"action": "cook", "uid": "A"},
                      {"action": "view", "uid": "A", "extra": 1})
        for body in bad:
            self.assertFalse(self.view.valid_change(body), body)

    def test_list_and_preview_are_tidied(self):
        self.box["session"] = Session(payload={
            "recipes": [{**_summary(1), "ingredients": "eggs", "photo": "x"}, {"uid": "bad uid", "name": "x"}],
            "total": 1, "complete": False, "ready": True,
            "screens": [{"satellite": KITCHEN, "area": "Kitchen"}, {"satellite": "light.x", "area": "?"}],
            "unavailable": [{"area": "Kitchen", "reason": "restart"}, {"area": 1}]})
        status, page = asyncio.run(self.view.call_backend(None, ENTRY, {"action": "browse"}))
        self.assertEqual(status, 200)
        self.assertEqual([row["uid"] for row in page["recipes"]], ["UID-0001"])
        self.assertIsNone(page["recipes"][0]["photo"])
        self.assertEqual((page["complete"], page["screens"]), (False, [{"satellite": KITCHEN, "area": "Kitchen"}]))
        self.assertEqual(page["unavailable"], [{"area": "Kitchen", "reason": "restart"}])
        self.box["session"] = Session(payload={"preview": {**BREAD, "photo": "x"}})
        status, page = asyncio.run(self.view.call_backend(None, ENTRY, {"action": "view", "uid": "A"}))
        self.assertEqual((status, page["preview"]["name"]), (200, "Banana Bread"))
        self.assertIsNone(page["preview"]["photo"])
        self.box["session"] = Session(payload={"recipe": None, "step": -1, "room": "Kitchen", "updated": 1,
                                               "shown": "Kitchen"})
        status, page = asyncio.run(self.view.call_backend(None, ENTRY, {"action": "cook", "uid": "A", "screen": ""}))
        self.assertEqual(page["shown"], "Kitchen")


def _row(uid, name, ingredients="eggs · flour · milk", **extra):
    return {"uid": uid, "name": name, "categories": [], "rating": 0, "favourite": False, "total_minutes": None,
            "total_time": "", "ingredients": ingredients, "photo": None, **extra}


class DuplicateTests(unittest.TestCase):
    def test_copies_by_name_keep_the_favourite_and_ignore_case_accents_and_copy_suffixes(self):
        groups = paprika.find_duplicates([
            _row("A", "Banana Bread (copy)"), _row("B", "banana bread"), _row("C", "Banana Bread 2", favourite=True),
            _row("D", "Crème Brûlée"), _row("E", "Creme Brulee - Copy", rating=4), _row("F", "Chicken 65"),
            _row("G", "Chicken", ingredients="x")])
        self.assertEqual([[r["uid"] for r in g["recipes"]] for g in groups], [["C", "B", "A"], ["E", "D"]])
        self.assertEqual({g["match"] for g in groups}, {"name"})
        self.assertEqual([r["keep"] for r in groups[0]["recipes"]], [True, False, False])

    def test_same_ingredients_under_different_names_are_a_separate_guess(self):
        same = "200g rice · 1 onion · 2 tbsp curry paste"
        groups = paprika.find_duplicates([_row("A", "Curry", same), _row("B", "Weeknight curry", same),
                                          _row("C", "Toast", "bread · butter"), _row("D", "Jam toast", "bread · butter")])
        self.assertEqual([(g["match"], [r["uid"] for r in g["recipes"]]) for g in groups], [("ingredients", ["A", "B"])])

    def test_duplicates_reads_fresh_and_bin_sends_one_recipe(self):
        paprika.forget_browse()
        fake = FakePaprika(3)
        fake.rows[1]["name"] = "Recipe 0000"
        with patch.object(paprika.ha_reads, "call", side_effect=fake):
            paprika.browse(CONNECTION)
            found = paprika.duplicates(CONNECTION)
        self.assertEqual(len([action for action, _ in fake.sent if action == "search_recipes"]), 2, "not the cache")
        self.assertEqual((found["checked"], found["complete"], len(found["groups"])), (3, True, 1))
        reply = {"service_response": {"trashed": {"uid": "UID-0001", "name": "Recipe 0000"}}}
        with patch.object(paprika.ha_reads, "call", return_value=reply) as call:
            self.assertEqual(paprika.trash(CONNECTION, "UID-0001"), "Recipe 0000")
        self.assertEqual(call.call_args.args[1:3], ("/api/services/paprika/trash_recipe?return_response",
                                                   {"uid": "UID-0001"}))
        with (patch.object(paprika.ha_reads, "call", side_effect=OSError("Home Assistant returned 400")),
              self.assertRaises(paprika.TrashUnsupported)):
            paprika.trash(CONNECTION, "UID-0001")
        with self.assertRaises(paprika.RecipesUnavailable):
            paprika.trash(CONNECTION, "../x")


class BinQueueTests(unittest.TestCase):
    """One press bins every ticked recipe, waiting out Paprika's limit (about five saves in a row)."""

    def setUp(self):
        paprika._BIN.update(queue=[], binned=[], skipped=[], waiting_until=0.0, problem="", running=False)
        self.waits: list[float] = []
        patcher = patch.object(paprika, "_sleep", side_effect=self.waits.append)
        patcher.start()
        self.addCleanup(patcher.stop)
        start = patch.object(paprika, "_start", side_effect=lambda target, *args: target(*args))
        start.start()
        self.addCleanup(start.stop)

    def test_one_press_bins_them_all_and_waits_when_paprika_stops(self):
        sent = []

        def trash(connection, uid):
            sent.append(uid)
            if len(sent) == 6:   # the sixth save in a row is refused, then works after a wait
                raise paprika.RecipesUnavailable("Home Assistant returned 500")
        uids = [f"UID-{n}" for n in range(8)]
        with patch.object(paprika, "trash", side_effect=trash):
            job = paprika.bin_many(CONNECTION, uids + ["UID-0", "bad uid"])
        self.assertEqual(job["binned"], uids, "every one binned once, in order")
        self.assertEqual((job["running"], job["left"], job["skipped"], job["problem"]), (False, 0, [], ""))
        self.assertEqual(sent, uids[:6] + uids[5:], "the refused recipe is tried again")
        self.assertIn(paprika.BIN_WAITS[0], self.waits)
        self.assertEqual(self.waits.count(paprika.BIN_PAUSE), 7, "a pause between recipes")

    def test_gives_up_after_the_last_wait_and_keeps_the_rest_flagged(self):
        with patch.object(paprika, "trash", side_effect=paprika.RecipesUnavailable("Home Assistant returned 500")):
            job = paprika.bin_many(CONNECTION, ["A", "B"])
        self.assertEqual((job["binned"], job["skipped"]), ([], ["A", "B"]))
        self.assertIn("kept refusing", job["problem"])
        self.assertEqual([wait for wait in self.waits if wait != paprika.BIN_PAUSE], list(paprika.BIN_WAITS))

    def test_one_missing_recipe_is_skipped_but_three_in_a_row_means_the_action_is_missing(self):
        gone = paprika.TrashUnsupported("Update the Paprika integration.")
        with patch.object(paprika, "trash", side_effect=[gone, None]):
            job = paprika.bin_many(CONNECTION, ["A", "B"])
        self.assertEqual((job["binned"], job["skipped"], job["problem"]), (["B"], ["A"], ""))
        with patch.object(paprika, "trash", side_effect=gone):
            job = paprika.bin_many(CONNECTION, ["A", "B", "C", "D"])
        self.assertEqual((job["skipped"], job["problem"]), (["A", "B", "C", "D"], "Update the Paprika integration."))


class DuplicateCountTests(unittest.TestCase):
    def setUp(self):
        paprika.forget_browse()
        paprika._COUNT.update(key=None, copies=None, maybe=None, running=False)
        self.started: list[tuple] = []
        patcher = patch.object(paprika, "_start", side_effect=lambda target, *args: self.started.append((target, args)))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_counted_in_the_background_and_again_after_each_sync(self):
        info = {"recipes": 3, "ready": True, "syncing": False, "last_synced": "2026-12-17T05:00:00+00:00"}
        first = paprika.with_duplicates(CONNECTION, info)
        self.assertEqual((first["duplicates"], first["counting"]), (None, True))
        self.assertEqual(paprika.with_duplicates(CONNECTION, info)["counting"], True)
        self.assertEqual(len(self.started), 1, "one count at a time")
        rows = [_row("A", "Soup"), _row("B", "Soup (copy)"), _row("C", "Soup 2"),
                _row("D", "Curry", "rice · onion · paste"), _row("E", "Quick curry", "rice · onion · paste")]
        target, args = self.started.pop()
        with patch.object(paprika, "browse", return_value={"recipes": rows}):
            target(*args)
        counted = paprika.with_duplicates(CONNECTION, info)
        self.assertEqual((counted["duplicates"], counted["maybe_duplicates"], counted["counting"]), (2, 1, False))
        self.assertEqual(self.started, [])
        later = paprika.with_duplicates(CONNECTION, {**info, "last_synced": "2026-12-17T05:15:00+00:00"})
        self.assertEqual((later["duplicates"], later["counting"], len(self.started)), (2, True, 1))

    def test_not_counted_while_paprika_is_still_reading_or_syncing(self):
        for info in ({"recipes": 3, "ready": False, "syncing": False}, {"recipes": 3, "ready": True, "syncing": True}):
            self.assertFalse(paprika.with_duplicates(CONNECTION, info)["counting"])
        self.assertEqual(self.started, [])


class PaprikaSettingsTests(unittest.TestCase):
    NAMES = ("spotify_save", "ai_replace_key", "ai_save", "ai_configured", "music", "spotify_playlists",
             "playlist_handler", "opener_factory", "preview", "apply")

    def dispatch(self, body):
        from declan.voice import settings_voice_post
        sent = []
        handler = type("Handler", (), {"path": "/api/settings/household",
                                       "send_json": lambda self, status, payload: sent.append((status, payload))})()
        with (patch("declan.ha.welcome_home.connection", return_value=CONNECTION),
              patch.object(paprika, "_start")):  # no background duplicate count during these tests
            settings_voice_post.dispatch(handler, body, **dict.fromkeys(self.NAMES))
        return sent[-1]

    def test_status_sync_and_old_integration(self):
        paprika.forget_browse()
        fake = FakePaprika(7)
        with patch.object(paprika.ha_reads, "call", side_effect=fake):
            self.assertEqual(self.dispatch({"paprika_status": True})[1]["paprika"]["recipes"], 7)
            status, payload = self.dispatch({"paprika_sync": True})
        self.assertEqual((status, payload["started"], payload["paprika"]["syncing"]), (200, True, True))
        with patch.object(paprika.ha_reads, "call", side_effect=FakePaprika(7, sync=False)):
            payload = self.dispatch({"paprika_sync": True})[1]
        self.assertIn("Update the Paprika integration", payload["paprika"]["problem"])
        self.assertNotIn("started", payload)
        with patch.object(paprika.ha_reads, "call", side_effect=OSError("Home Assistant returned 400")):
            self.assertEqual(self.dispatch({"paprika_status": True}), (200, {"paprika": None}))
        self.assertEqual(self.dispatch({"paprika_status": 1})[0], 400)

    def test_find_duplicates_and_bin_through_settings(self):
        paprika.forget_browse()
        fake = FakePaprika(2)
        fake.rows[1]["name"] = "Recipe 0000 (copy)"
        with patch.object(paprika.ha_reads, "call", side_effect=fake):
            status, payload = self.dispatch({"paprika_duplicates": True})
        self.assertEqual((status, payload["duplicates"]["checked"], len(payload["duplicates"]["groups"])), (200, 2, 1))
        with patch.object(paprika, "trash", return_value="Recipe 0000 (copy)"):
            self.assertEqual(self.dispatch({"paprika_trash": "UID-0001"}),
                             (200, {"trashed": {"uid": "UID-0001", "name": "Recipe 0000 (copy)"}}))
        with patch.object(paprika, "trash", side_effect=paprika.TrashUnsupported("Update the Paprika integration.")):
            self.assertEqual(self.dispatch({"paprika_trash": "UID-0001"}),
                             (200, {"trashed": None, "problem": "Update the Paprika integration."}))
        with patch.object(paprika.ha_reads, "call", side_effect=OSError("down")):
            self.assertEqual(self.dispatch({"paprika_duplicates": True}), (200, {"duplicates": None}))
        for body in ({"paprika_duplicates": 1}, {"paprika_trash": "a b"}, {"paprika_trash": True}):
            self.assertEqual(self.dispatch(body)[0], 400, body)
        with patch.object(paprika, "bin_many", return_value={"running": True}) as many:
            self.assertEqual(self.dispatch({"paprika_bins": ["A", "B"]}), (200, {"binning": {"running": True}}))
        many.assert_called_once_with(CONNECTION, ["A", "B"])
        with patch.object(paprika, "bin_status", return_value={"running": False}):
            self.assertEqual(self.dispatch({"paprika_bin_status": True}), (200, {"binning": {"running": False}}))
        refused: tuple[dict, ...] = ({"paprika_bins": []}, {"paprika_bins": ["a b"]}, {"paprika_bin_status": 1})
        for change in refused:
            self.assertEqual(self.dispatch(change)[0], 400, change)

    def test_proxy_checks(self):
        from tests.test_household_settings import load_view
        view, _ = load_view()
        self.assertTrue(view.valid_paprika_change({"paprika_status": True}))
        self.assertTrue(view.valid_paprika_change({"paprika_sync": True}))
        for body in ({"paprika_status": 1}, {"paprika_sync": True, "paprika_status": True}, {"paprika": True}):
            self.assertFalse(view.valid_paprika_change(body), body)
        good = {"recipes": 7, "ready": True, "syncing": False, "last_synced": None, "reports_last_synced": False}
        self.assertTrue(view.valid_paprika(good))
        self.assertTrue(view.valid_paprika({**good, "problem": "Update the Paprika integration."}))
        self.assertTrue(view.valid_paprika(None))
        for bad in ({**good, "recipes": "7"}, {**good, "token": "x"}, {**good, "syncing": None}):
            self.assertFalse(view.valid_paprika(bad), bad)

        self.assertTrue(view.valid_paprika_change({"paprika_duplicates": True}))
        self.assertTrue(view.valid_paprika_change({"paprika_trash": "ABC-1"}))
        refused: tuple[dict, ...] = ({"paprika_duplicates": 1}, {"paprika_trash": "a/b"},
                                     {"paprika_trash": "A", "paprika_sync": True})
        for change in refused:
            self.assertFalse(view.valid_paprika_change(change), change)
        recipe: dict = {"uid": "A", "name": "Soup", "rating": 0, "favourite": False, "categories": [], "total_time": "",
                  "ingredients": 3, "keep": True}
        found: dict = {"groups": [{"match": "name", "recipes": [recipe, {**recipe, "uid": "B", "keep": False}]}],
                 "checked": 2, "complete": True, "ready": True}
        self.assertTrue(view.valid_duplicates(found))
        self.assertTrue(view.valid_duplicates(None))
        wrong: tuple[dict, ...] = (
            {**found, "token": "x"}, {**found, "groups": [{"match": "name", "recipes": [recipe]}]},
            {**found, "groups": [{"match": "name", "recipes": [recipe, {**recipe, "uid": "a b"}]}]})
        for listing in wrong:
            self.assertFalse(view.valid_duplicates(listing), listing)
        self.assertTrue(view.valid_trashed({"trashed": {"uid": "A", "name": "Soup"}}))
        self.assertTrue(view.valid_trashed({"trashed": None, "problem": "Update it."}))
        self.assertFalse(view.valid_trashed({"trashed": {"uid": "A", "name": "Soup"}, "extra": 1}))
        self.assertTrue(view.valid_paprika_change({"paprika_bins": ["A", "B-2"]}))
        self.assertTrue(view.valid_paprika_change({"paprika_bin_status": True}))
        for change in ({"paprika_bins": []}, {"paprika_bins": ["a/b"]}, {"paprika_bins": "A"}):
            self.assertFalse(view.valid_paprika_change(change), change)
        job = {"running": True, "left": 3, "binned": ["A"], "skipped": [], "waiting": 30, "problem": ""}
        self.assertTrue(view.valid_binning(job))
        for broken in ({**job, "token": "x"}, {**job, "binned": ["a b"]}, {**job, "left": -1}):
            self.assertFalse(view.valid_binning(broken), broken)
        self.assertTrue(view.valid_paprika({**good, "duplicates": 2, "maybe_duplicates": None, "counting": True}))
        self.assertFalse(view.valid_paprika({**good, "duplicates": "2"}))


if __name__ == "__main__":
    unittest.main()
