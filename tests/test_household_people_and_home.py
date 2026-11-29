"""Settings -> Household -> People and pets / Guests and home, and routine lines never saying {pet_dog}."""
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch

from declan.core import conditions, configuration, history
from declan.ha import household_entities, household_language, washing
from declan.timers import timers
from declan.turn import household_settings, response_library, routine_responses

BASE = {"guest_tone": "home"}


class Isolated(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(household_settings, "PATH", folder / "household-settings.json"))
        self.enterContext(patch.object(history, "DATABASE", folder / "history.sqlite3"))
        self.enterContext(patch.dict(os.environ, {}, clear=True))


class PeopleAndPetsTests(Isolated):
    def test_defaults_are_generic_and_helpers_keep_their_old_entities(self):
        listing = household_settings.listing()
        for key in ("resident_one_name", "resident_two_name", "dog_name", "cat_name"):
            self.assertEqual((listing["settings"][key], listing["sources"][key]), ("", "default"))
        self.assertEqual(listing["settings"]["guest_mode_entity"], "input_boolean.guest_mode")
        self.assertEqual(listing["settings"]["guest_register_entity"], "input_text.guests_in_charge")
        self.assertEqual(listing["settings"]["visitors_entity"], "input_boolean.visitors_present")
        self.assertEqual(household_language.render("{pet_dog} and {pet_cat}."), "the dog and the cat.")

    def test_names_saved_in_household_are_used_in_lines_and_beat_declan_env(self):
        with patch.dict(os.environ, {"DECLAN_DOG_NAME": "Rex", "DECLAN_CAT_NAME": "Tom"}):
            listing = household_settings.listing()
            self.assertEqual((listing["settings"]["dog_name"], listing["sources"]["dog_name"]), ("Rex", "environment"))
            saved = household_settings.save({**BASE, "dog_name": "Scout", "resident_one_name": "Anne-Marie"})
            self.assertEqual((saved["settings"]["dog_name"], saved["sources"]["dog_name"]), ("Scout", "saved"))
            self.assertEqual(household_language.render("{resident_one} fed {pet_dog} and {pet_cat}."),
                             "Anne-Marie fed Scout and Tom.")
            # Emptying a name goes back to declan.env.
            household_settings.save({**BASE, "dog_name": ""})
            self.assertEqual(household_language.render("{pet_dog}"), "Rex")
        # Kept with the other saved server settings, so export carries it.
        self.assertEqual(configuration.export()["settings"]["DECLAN_RESIDENT_ONE_NAME"], "Anne-Marie")
        self.assertNotIn("resident_one_name", household_settings.PATH.read_text())

    def test_guest_helpers_saved_in_household_are_used(self):
        household_settings.save({**BASE, "guest_mode_entity": "input_boolean.guests_here",
                                 "guest_register_entity": "input_text.guest_names"})
        self.assertEqual(household_entities.guest_mode(), "input_boolean.guests_here")
        self.assertEqual(household_entities.guest_register(), "input_text.guest_names")
        self.assertEqual(configuration.get("DECLAN_VISITORS_ENTITY", "x"), "x")

    def test_bad_names_and_helpers_are_rejected_and_nothing_is_saved(self):
        for payload in ({"dog_name": "<script>"}, {"dog_name": "A\nB"}, {"cat_name": "x" * 60},
                        {"dog_name": 3}, {"guest_mode_entity": "light.kitchen"},
                        {"visitors_entity": "input_text.visitors"}, {"guest_register_entity": "input_boolean.x"}):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                household_settings.save({**BASE, "resident_two_name": "Sam", **payload})
        self.assertEqual(household_settings.listing()["sources"]["resident_two_name"], "default")
        self.assertFalse(household_settings.PATH.exists())


class HomeDetailsTests(Isolated):
    def test_defaults_then_environment_then_saved(self):
        listing = household_settings.listing()
        self.assertEqual({key: listing["settings"][key] for key in household_settings.HOME},
                         {"weather_entity": "weather.forecast_home", "indoor_entity": "climate.home",
                          "reminder_notify": "", "default_country": "GB"})
        with patch.dict(os.environ, {"DECLAN_WEATHER_ENTITY": "weather.met_office",
                                     "DECLAN_DEFAULT_COUNTRY": "za",
                                     "DECLAN_REMINDER_NOTIFY": "notify.mobile_app_jaco, notify.mobile_app_edd"}):
            listing = household_settings.listing()
            self.assertEqual(listing["settings"]["weather_entity"], "weather.met_office")
            self.assertEqual(listing["settings"]["default_country"], "ZA")
            self.assertEqual(listing["settings"]["reminder_notify"], "notify.mobile_app_jaco,notify.mobile_app_edd")
            self.assertEqual(listing["sources"]["weather_entity"], "environment")
            self.assertIsNone(household_settings.home("weather_entity"))
            self.assertEqual(washing._entity(), "weather.met_office")
            household_settings.save({**BASE, "weather_entity": "weather.home", "indoor_entity": "sensor.lounge"})
            self.assertEqual(washing._entity(), "weather.home")
            self.assertEqual(household_settings.listing()["sources"]["indoor_entity"], "saved")
            # Saving it empty goes back to declan.env.
            household_settings.save({**BASE, "weather_entity": ""})
            self.assertEqual(washing._entity(), "weather.met_office")

    def test_bad_home_details_are_rejected(self):
        for payload in ({"weather_entity": "sensor.rain"}, {"indoor_entity": "light.x"},
                        {"default_country": "gb"}, {"default_country": "GBR"},
                        {"reminder_notify": "notify.a, notify.b"}, {"reminder_notify": "light.x"},
                        {"reminder_notify": ",".join(f"notify.p{n}" for n in range(11))}):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                household_settings.save({**BASE, **payload})
        with self.assertRaises(KeyError):
            household_settings.home("dog_name")

    def test_saved_country_and_reminder_phones_are_used(self):
        household_settings.save({**BASE, "default_country": "ZA", "reminder_notify": "notify.mobile_app_jaco"})
        self.assertEqual(conditions._saved_home("default_country"), "ZA")
        calls: list[str] = []
        with patch.object(timers, "ha_json", side_effect=lambda opener, path, **kwargs: calls.append(path)):
            timers._notify_phones(MagicMock(), "Bins out")
        self.assertEqual(calls, ["/api/services/notify/mobile_app_jaco"])


class RoutineLinesTests(Isolated):
    def test_good_morning_routine_lines_say_the_pets_names_not_the_token(self):
        household_settings.save({**BASE, "dog_name": "Scout", "cat_name": "Mittens"})
        item = {"entity_id": "script.good_morning", "name": "good morning"}
        line = "I'll handle the morning setup. {pet_dog} would like breakfast, {pet_cat} would like better staff."
        with patch.object(response_library, "snapshot", return_value={"profile": {"requested": {"sass": {
                "default": [line]}}}}), \
                patch("declan.turn.line_freshness.pick", side_effect=lambda key, lines, **kwargs: lines[0]):
            spoken = response_library.select(item, "requested", False, defaults=routine_responses.defaults)
        self.assertEqual(spoken, "I'll handle the morning setup. Scout would like breakfast, "
                                 "Mittens would like better staff.")
        self.assertNotIn("{", spoken)


class IntegrationTests(unittest.TestCase):
    def test_view_accepts_the_new_keys_from_new_backends_and_still_loads_old_ones(self):
        from tests.test_household_settings import load_view
        view, _ = load_view()
        old = {"guest_tone": "home", "shelve_days": 3, "fresh_lines": True, "christmas": "auto",
               "wifi_name": "", "wifi_password": ""}
        self.assertTrue(view.valid_settings(old))
        new = {**old, "shopping_list": "", **{key: value for key, value in household_settings.DEFAULTS.items()
                                              if key in view.PATTERNS}}
        self.assertEqual(set(new), set(household_settings.DEFAULTS))
        self.assertTrue(view.valid_settings(new))
        self.assertTrue(view.valid_settings({**new, "dog_name": "Scout", "resident_one_name": "Anne-Marie",
                                             "reminder_notify": "notify.mobile_app_jaco,notify.mobile_app_edd",
                                             "indoor_entity": "sensor.lounge", "default_country": ""}))
        for bad in ({"dog_name": "<b>"}, {"guest_mode_entity": "switch.x"}, {"weather_entity": "sensor.x"},
                    {"default_country": "gb"}, {"reminder_notify": "notify.a, notify.b"}, {"cat_name": 1},
                    {"unknown": ""}):
            with self.subTest(bad=bad):
                self.assertFalse(view.valid_settings({**new, **bad}))
        self.assertFalse(view.valid_settings({"guest_tone": "home", "dog_name": "Scout"}))
        self.assertTrue(view.valid_settings({"guest_tone": "home", "dog_name": "Scout"}, complete=False))

    def test_panel_has_the_fields(self):
        js = (Path(__file__).resolve().parents[1] / "custom_components/declan_two/frontend/panel.js").read_text()
        for key in household_settings.DEFAULTS:
            self.assertIn(f'name="{key}"', js)
        self.assertIn("People and pets", js)
        self.assertIn("HOUSEHOLD_EXTRAS", js)


if __name__ == "__main__":
    unittest.main()
