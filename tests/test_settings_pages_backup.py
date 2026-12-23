"""The settings export carries Settings -> Household and the entrance themes, and an import puts them back."""
import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from declan.core import configuration, history
from declan.ha import entrance_themes
from declan.turn import household_settings

CLIP = "media-source://media_source/local/My themes/caf\u00e9.mp3"


class PagesBackupTests(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(history, "DATABASE", folder / "history.sqlite3"))
        self.enterContext(patch.object(household_settings, "PATH", folder / "household.json"))
        self.enterContext(patch.object(entrance_themes, "PATH", folder / "themes.sqlite3"))
        self.enterContext(patch.dict(os.environ, {}, clear=True))

    def ha(self, state):
        return lambda api, data=None: ({"people": [["person.jaco", state, "Jaco"]], "guest": "off", "busy": False}
                                       if api == "/api/template" else [])

    def fill(self):
        entrance_themes.due(self.ha("home"), now=1000.0, quiet=False, guest_entity="input_boolean.guest_mode")
        entrance_themes.save_satellite("assist_satellite.utility")
        entrance_themes.save_delay(45)
        entrance_themes.save_joint(CLIP, True)
        entrance_themes.save_theme("person.jaco", CLIP, True)
        household_settings.save({"guest_tone": "home", "quiet_start": "22:00", "quiet_weekend": True, "wifi_name": "Guests",
                                 "wifi_password": "secret123", "quiet_rooms": {"number.kitchen_assistant_volume": 15}})

    def load(self, document):
        configuration.apply(document, configuration.preview(document)["expected"])

    def test_round_trip_to_a_fresh_install(self):
        self.fill()
        document = json.loads(json.dumps(configuration.export()))
        self.assertNotIn("secret123", json.dumps(document))
        entrance_themes.PATH.unlink()
        household_settings.PATH.unlink()
        self.assertEqual(configuration.preview(document)["settings"]["household"]["quiet_start"], "22:00")
        self.load(document)
        settings = household_settings.listing()["settings"]
        self.assertEqual((settings["quiet_start"], settings["quiet_weekend"], settings["quiet_rooms"], settings["wifi_password"]),
                         ("22:00", True, {"number.kitchen_assistant_volume": 15}, ""))
        listing = entrance_themes.listing()
        self.assertEqual((listing["satellite"], listing["delay"], listing["joint"]),
                         ("assist_satellite.utility", 45, {"media_id": CLIP, "enabled": True}))
        self.assertEqual(listing["people"][0]["media_id"], CLIP)
        # First seen away after the import: the next real arrival still gets a theme.
        entrance_themes.save_delay(0)
        for state, now, played in (("not_home", 5000.0, []), ("home", 9000.0, ["person.jaco"])):
            self.assertEqual(entrance_themes.due(self.ha(state), now=now, quiet=False,
                                                 guest_entity="input_boolean.guest_mode"), played)

    def test_import_keeps_the_wifi_password_and_recovery_brings_the_old_settings_back(self):
        self.fill()
        document = configuration.export()
        household_settings.save({"guest_tone": "polite", "quiet_start": "21:00", "wifi_password": "newer456"})
        entrance_themes.save_delay(10)
        self.load(document)
        settings = household_settings.listing()["settings"]
        self.assertEqual((settings["quiet_start"], settings["wifi_password"]), ("22:00", "newer456"))
        self.load(configuration.recovery())
        self.assertEqual(household_settings.listing()["settings"]["quiet_start"], "21:00")
        self.assertEqual(entrance_themes.delay(), 10)

    def test_older_files_and_nothing_saved(self):
        document = configuration.export()
        self.assertFalse({"household", "entrance_themes"} & set(document))
        self.fill()
        self.load(document)  # an export from before this leaves these pages alone
        self.assertEqual(entrance_themes.delay(), 45)
        self.assertEqual(household_settings.listing()["settings"]["quiet_start"], "22:00")

    def test_bad_sections_are_refused(self):
        self.fill()
        good = configuration.export()
        for name, change in (("household", {"quiet_start": "99:00"}), ("household", {"wifi_password": "x"}),
                             ("household", {"unknown": 1}), ("entrance_themes", {"delay": 9999}),
                             ("entrance_themes", {"satellite": "light.x"}), ("entrance_themes", {"joint": {}}),
                             ("entrance_themes", {"people": [{"person": "light.x"}]})):
            with self.subTest(change=change), self.assertRaises(ValueError):
                configuration.validate({**good, name: {**good[name], **change}})
        with self.assertRaises(ValueError):
            configuration.validate({**good, "household": None})

    def test_a_change_since_the_preview_or_a_failed_write_imports_nothing(self):
        self.fill()
        document = configuration.export()
        expected = configuration.preview(document)["expected"]
        entrance_themes.save_delay(10)
        with self.assertRaises(ValueError):
            configuration.apply(document, expected)
        household_settings.save({"guest_tone": "home", "quiet_start": "20:00"})
        document["settings"]["DECLAN_DOG_NAME"] = "Scout"
        expected = configuration.preview(document)["expected"]
        with patch.object(entrance_themes, "restore", side_effect=OSError), self.assertRaises(OSError):
            configuration.apply(document, expected)
        self.assertEqual(household_settings.listing()["settings"]["quiet_start"], "20:00")
        self.assertEqual(configuration.saved("DECLAN_DOG_NAME"), "")


if __name__ == "__main__":
    unittest.main()
