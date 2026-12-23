"""The settings export carries Settings -> Household and the entrance themes, and an import puts them back."""
import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from declan.core import configuration, history, settings_pages
from declan.ha import entrance_themes, heating, house_info
from declan.music import approved_media_players, music, music_extras, spotify_playlists
from declan.turn import household_settings, line_freshness, personality_dials, usual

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


A, B, C = ("spotify://playlist/" + letter * 22 for letter in "ABC")


class OtherPagesTests(PagesBackupTests):
    """The same tests again with every page filled, plus each page's own rules."""

    def setUp(self):
        super().setUp()
        folder = Path(self.enterContext(TemporaryDirectory()))
        for module, name, file in ((personality_dials, "PATH", "p.json"), (house_info, "PATH", "i.json"),
                                   (heating, "SETTINGS_PATH", "h.json"), (usual, "PATH", "u.sqlite3"),
                                   (approved_media_players, "DEFAULT_PATH", "m.json"),
                                   (spotify_playlists, "DEFAULT_PATH", "s.json"), (music, "PREFERENCES", "prefs.sqlite3"),
                                   (line_freshness, "PATH", "l.sqlite3")):
            self.enterContext(patch.object(module, name, folder / file))
        self.folder = folder

    def fill(self):
        super().fill()
        dials = {audience: {**personality_dials.BASE, "sass": 3} for audience in personality_dials.AUDIENCES}
        personality_dials.save(dials)
        house_info.save({"car_name": "The Pug", "bin_night": False})
        heating.save({"enabled": True, "periods": [{"days": [0, 1], "start": "06:00", "end": "08:00", "temperature": 20}]})
        usual.save("lounge", "evening", ["lamps to 40%", "play chill music"])
        usual.save("lounge", "any", ["lights on"], person="Jaco")
        approved_media_players.save({"kitchen": "media_player.kitchen"})
        spotify_playlists.save(spotify_playlists.normalize({"braai": {"manual": [A], "excluded": [B], "discovered": [C],
                                                                      "titles": {A: "Braai", C: "Found"}}, "kwaito": {}}))
        music_extras.blocked_artists()
        with music.preference_db() as db:
            db.execute("INSERT INTO blocked_artists VALUES ('nickelback', 'Nickelback')")

    def test_every_page_comes_back(self):
        self.fill()
        document = json.loads(json.dumps(configuration.export()))
        self.assertEqual(set(settings_pages.PAGES) - set(document), set())
        self.assertNotIn(C, json.dumps(document))  # Declan's own finds aren't part of it
        for path in self.folder.iterdir():
            path.unlink()
        self.assertEqual(settings_pages.saved().keys(), {"household", "entrance_themes"})
        self.load(document)
        self.assertEqual(configuration.export(), document)
        self.assertEqual(personality_dials.dials()["sass"], 3)
        self.assertEqual(house_info.get("car_name"), "The Pug")
        self.assertEqual(usual.get("lounge", "any", person="jaco"), ["lights on"])
        self.assertEqual(spotify_playlists.load()["braai"]["playlists"], [A])
        self.assertIn("kwaito", spotify_playlists.load())
        self.assertEqual(music_extras.blocked_artists(), {"nickelback": "Nickelback"})
        self.load(configuration.recovery())  # undo: these pages had nothing saved
        self.assertEqual(settings_pages.saved().keys(), {"household", "entrance_themes"})

    def test_playlist_import_keeps_what_declan_found(self):
        self.fill()
        document = configuration.export()
        spotify_playlists.save(spotify_playlists.normalize({"braai": {"manual": [B], "discovered": [C]}}))
        self.load(document)
        braai = spotify_playlists.load()["braai"]
        self.assertEqual((braai["manual"], braai["excluded"], braai["discovered"]), ([A], [B], [C]))

    def test_each_page_refuses_nonsense(self):
        self.fill()
        good = configuration.export()
        for name, bad in (("personality", {"household": {}}), ("house_info", {"car_name": "<b>"}), ("heating", {"between": 90}),
                          ("heating", {"periods": [{"days": [9]}]}), ("usuals", {"rows": [{"room": "x"}]}),
                          ("usuals", {"rows": [{"person": "", "room": "lounge", "window": "any", "steps": ["the usual"]}]}),
                          ("media_players", {"kitchen": "light.kitchen"}), ("playlists", {"categories": {}}),
                          ("playlists", {"blocked_artists": {}, "categories": {"braai": {"manual": ["http://x"], "favourites": [],
                                                                                       "excluded": [], "titles": {}}}})):
            with self.subTest(name=name, bad=bad), self.assertRaises(ValueError):
                configuration.validate({**good, name: bad})

    def test_a_failure_on_the_last_page_puts_the_first_ones_back(self):
        self.fill()
        document = configuration.export()
        house_info.save({"car_name": "Newer"})
        usual.save("kitchen", "any", ["lights on"])
        expected = configuration.preview(document)["expected"]
        with patch.object(spotify_playlists, "save", side_effect=OSError), self.assertRaises(OSError):
            configuration.apply(document, expected)
        self.assertEqual(house_info.get("car_name"), "Newer")
        self.assertEqual(usual.get("kitchen", "any"), ["lights on"])


if __name__ == "__main__":
    unittest.main()
