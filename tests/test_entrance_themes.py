"""FUT-46: entrance themes play once per real arrival, never in quiet hours, Guest mode or over music."""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from typing import ClassVar
from unittest.mock import AsyncMock, MagicMock, patch

from declan.ha import entrance_themes as themes

CLIP = "media-source://media_source/local/themes/jaco.mp3"
EDD = "media-source://media_source/local/themes/edd.mp3"
SIAN = "media-source://media_source/local/themes/sian.mp3"
TOGETHER = "media-source://media_source/local/themes/together.mp3"
T0 = 1_800_000_000.0


class FakeHA:
    def __init__(self):
        self.people = {"person.jaco": "home", "person.edd": "home"}
        self.guest, self.busy = "off", False
        self.calls = []

    def __call__(self, api, data=None):
        self.calls.append((api, data))
        if api == "/api/template":
            return {"people": [[person, state, person.split(".")[1].capitalize()] for person, state in self.people.items()],
                    "guest": self.guest, "busy": self.busy}
        return []

    def played(self):
        return [data for api, data in self.calls if api == "/api/services/assist_satellite/announce"]


class EntranceThemeTests(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(themes, "PATH", folder / "themes.sqlite3"))
        self.enterContext(patch.dict("os.environ", {"DECLAN_ENTRANCE_SATELLITE": ""}))
        self.ha = FakeHA()

    def due(self, now, quiet=False):
        return themes.due(self.ha, now=now, quiet=quiet, guest_entity="input_boolean.guest_mode")

    def setup_jaco(self):
        self.due(T0)  # first sight: recorded only
        themes.save_satellite("assist_satellite.hallway")
        themes.save_theme("person.jaco", CLIP, True)
        themes.save_delay(0)  # most tests check the arrival rules, not the wait

    def leave_and_return(self, away_for=30 * 60, start=T0 + 60, quiet=False):
        self.ha.people["person.jaco"] = "not_home"
        self.due(start)
        self.ha.people["person.jaco"] = "home"
        return self.due(start + away_for, quiet=quiet)

    def test_first_sight_and_restart_never_play(self):
        self.setup_jaco()
        self.assertEqual(self.ha.played(), [])
        self.ha.people["person.jaco"] = "unavailable"  # HA restarting
        self.due(T0 + 10)
        self.ha.people["person.jaco"] = "home"
        self.assertEqual(self.due(T0 + 20), [])

    def test_a_real_arrival_plays_once(self):
        self.setup_jaco()
        self.assertEqual(self.leave_and_return(), ["person.jaco"])
        self.assertEqual(self.ha.played(), [{"entity_id": "assist_satellite.hallway", "media_id": CLIP,
                                             "preannounce": False}])
        self.assertEqual(self.due(T0 + 4000), [])  # still home: nothing more

    def test_short_trips_and_quick_repeats_do_not_play(self):
        self.setup_jaco()
        self.assertEqual(self.leave_and_return(away_for=5 * 60), [])  # phone flicked to away
        self.assertEqual(self.leave_and_return(start=T0 + 1000), ["person.jaco"])
        # Played at T0 + 2800; back again 11 minutes later is within the 30-minute repeat guard.
        self.assertEqual(self.leave_and_return(away_for=11 * 60, start=T0 + 2810), [])

    def test_quiet_hours_guest_mode_and_music_block_it_and_it_is_not_played_later(self):
        self.setup_jaco()
        self.assertEqual(self.leave_and_return(quiet=True), [])
        self.ha.guest = "on"
        self.assertEqual(self.leave_and_return(start=T0 + 10_000), [])
        self.ha.guest, self.ha.busy = "off", True
        self.assertEqual(self.leave_and_return(start=T0 + 20_000), [])
        self.ha.busy = False
        self.assertEqual(self.due(T0 + 30_000), [])
        self.assertEqual(self.ha.played(), [])

    def test_unknown_guest_mode_counts_as_on(self):
        self.setup_jaco()
        self.ha.guest = "unavailable"
        self.assertEqual(self.leave_and_return(), [])

    def test_switched_off_or_no_satellite_does_not_play(self):
        self.setup_jaco()
        themes.save_theme("person.jaco", CLIP, False)
        self.assertEqual(self.leave_and_return(), [])
        themes.save_theme("person.jaco", CLIP, True)
        themes.save_satellite("")
        self.assertEqual(self.leave_and_return(start=T0 + 10_000), [])

    def test_someone_first_seen_away_gets_a_theme_when_they_arrive(self):
        self.ha.people["person.jaco"] = "not_home"
        self.due(T0)
        themes.save_satellite("assist_satellite.hallway")
        themes.save_theme("person.jaco", CLIP, True)
        themes.save_delay(0)
        self.ha.people["person.jaco"] = "home"
        self.assertEqual(self.due(T0 + 20 * 60), ["person.jaco"])

    def test_the_theme_waits_so_you_are_out_of_the_car(self):
        self.setup_jaco()
        themes.save_delay(20)
        arrived = T0 + 60 + 30 * 60
        self.assertEqual(self.leave_and_return(), [])  # phone is home, still in the car
        self.assertEqual(self.due(arrived + 10), [])
        self.assertEqual(self.due(arrived + 20), ["person.jaco"])
        self.assertEqual(len(self.ha.played()), 1)
        self.assertEqual(self.due(arrived + 30), [])  # once only

    def test_default_wait_is_40_seconds(self):
        self.setup_jaco()
        with closing_settings() as db:
            db.execute("DELETE FROM settings WHERE key = 'delay'")
        self.assertEqual(themes.delay(), 40)
        self.assertEqual(themes.listing()["delay"], 40)

    def test_leaving_again_or_music_starting_during_the_wait_drops_it(self):
        self.setup_jaco()
        themes.save_delay(20)
        self.leave_and_return()
        self.ha.people["person.jaco"] = "not_home"
        self.assertEqual(self.due(T0 + 60 + 30 * 60 + 15), [])
        self.assertEqual(self.due(T0 + 60 + 30 * 60 + 75), [])  # a minute away: they've left
        self.ha.people["person.jaco"] = "home"
        self.assertEqual(self.due(T0 + 60 + 30 * 60 + 80), [])
        self.assertEqual(self.due(T0 + 60 + 30 * 60 + 200), [])
        self.assertEqual(self.ha.played(), [])
        arrived = T0 + 10_000 + 30 * 60
        self.leave_and_return(start=T0 + 10_000)
        self.ha.busy = True  # music started while they were walking in
        self.assertEqual(self.due(arrived + 20), [])
        self.ha.busy = False
        self.assertEqual(self.due(arrived + 30), [])  # dropped, not played later
        self.assertEqual(self.ha.played(), [])

    def both_out(self, joint=True):
        self.setup_jaco()
        themes.save_theme("person.jaco", CLIP, True, True)
        themes.save_theme("person.edd", EDD, True, True)
        themes.save_joint(TOGETHER, joint)
        themes.save_delay(40)
        self.ha.people.update({"person.jaco": "not_home", "person.edd": "not_home"})
        self.due(T0 + 60)
        return T0 + 60 + 30 * 60  # when the first phone gets home

    def arrive(self, person, now, **kwargs):
        self.ha.people[person] = "home"
        return self.due(now, **kwargs)

    def clips(self):
        return [data["media_id"] for data in self.ha.played()]

    def test_both_home_within_the_wait_play_the_joint_theme_once(self):
        first = self.both_out()
        self.assertEqual(self.arrive("person.jaco", first), [])
        self.assertEqual(self.arrive("person.edd", first + 35), [])
        self.assertEqual(self.due(first + 40), ["joint"])
        self.assertEqual(self.due(first + 80), [])  # Edd's own wait ends: already used
        self.assertEqual(self.clips(), [TOGETHER])

    def test_both_phones_at_the_same_moment(self):
        first = self.both_out()
        self.ha.people["person.edd"] = "home"
        self.arrive("person.jaco", first)
        self.assertEqual(self.due(first + 40), ["joint"])

    def test_only_one_or_the_second_too_late_plays_their_own(self):
        first = self.both_out()
        self.arrive("person.jaco", first)
        self.assertEqual(self.due(first + 40), ["person.jaco"])
        self.assertEqual(self.arrive("person.edd", first + 45), [])
        self.assertEqual(self.due(first + 85), ["person.edd"])
        self.assertEqual(self.clips(), [CLIP, EDD])

    def test_joint_off_or_one_left_again_falls_back(self):
        first = self.both_out(joint=False)
        self.arrive("person.jaco", first)
        self.arrive("person.edd", first + 10)
        self.assertEqual(self.due(first + 40), ["person.jaco"])
        self.assertEqual(self.due(first + 50), [])  # Jaco's is still playing
        self.assertEqual(self.due(first + 55), ["person.edd"])

    def test_second_person_leaving_during_the_wait_is_not_together(self):
        first = self.both_out()
        self.arrive("person.jaco", first)
        self.arrive("person.edd", first + 10)
        self.ha.people["person.edd"] = "not_home"
        self.assertEqual(self.due(first + 40), ["person.jaco"])

    def test_blocked_joint_theme_is_dropped_for_both(self):
        first = self.both_out()
        self.arrive("person.jaco", first)
        self.arrive("person.edd", first + 10)
        self.assertEqual(self.due(first + 40, quiet=True), [])
        self.assertEqual(self.due(first + 60), [])
        self.assertEqual(self.clips(), [])

    def test_a_phone_that_loses_the_wifi_for_a_moment_keeps_its_theme(self):
        self.setup_jaco()
        themes.save_delay(40)
        arrived = T0 + 60 + 30 * 60
        self.leave_and_return()
        self.ha.people["person.jaco"] = "not_home"
        self.assertEqual(self.due(arrived + 30), [])
        self.assertEqual(self.due(arrived + 45), [])  # due, but the phone isn't there
        self.ha.people["person.jaco"] = "home"
        self.assertEqual(self.due(arrived + 50), ["person.jaco"])
        self.assertEqual(self.due(arrived + 100), [])

    def sian_visits(self, **choices):
        first = self.both_out()
        self.ha.people["person.sian"] = "not_home"
        self.due(T0 + 70)
        themes.save_theme("person.sian", SIAN, True, **choices)
        return first

    def test_a_visitor_does_not_set_off_the_joint_theme(self):
        first = self.sian_visits()
        self.ha.people["person.sian"] = "home"
        self.arrive("person.jaco", first)
        self.assertEqual(self.due(first + 40), ["person.jaco"])
        self.ha.busy = True  # the player says "playing" because of Jaco's clip
        self.assertEqual(self.due(first + 45), [])
        self.assertEqual(self.due(first + 56), [])
        self.ha.busy = False
        self.assertEqual(self.due(first + 60), ["person.sian"])
        self.assertEqual(self.clips(), [CLIP, SIAN])

    def test_a_visitor_with_both_of_us_gets_hers_after_the_joint_theme(self):
        first = self.sian_visits()
        self.ha.people.update({"person.sian": "home", "person.edd": "home"})
        self.arrive("person.jaco", first)
        self.assertEqual(self.due(first + 40), ["joint"])
        self.assertEqual(self.due(first + 55), ["person.sian"])
        self.assertEqual(self.due(first + 90), [])
        self.assertEqual(self.clips(), [TOGETHER, SIAN])

    def test_guest_mode_only_plays_for_people_allowed_in_it(self):
        first = self.sian_visits(guest=True)
        self.ha.guest = "on"
        self.ha.people.update({"person.sian": "home", "person.edd": "home"})
        self.arrive("person.jaco", first)
        self.assertEqual(self.due(first + 40), ["person.sian"])
        notes = {row["name"]: row["note"] for row in themes.listing()["people"]}
        self.assertIn("Guest mode", notes["Jaco"])
        self.assertEqual(notes["Sian"], "Played.")
        self.assertEqual(self.due(first + 100), [])

    def test_the_last_arrival_says_why_nothing_played(self):
        self.setup_jaco()

        def note():
            return next(row["note"] for row in themes.listing()["people"] if row["name"] == "Jaco")
        self.assertEqual(note(), "")
        self.leave_and_return(away_for=5 * 60)
        self.assertIn("less than 10 minutes", note())
        self.leave_and_return(start=T0 + 10_000, quiet=True)
        self.assertIn("quiet hours", note())
        self.leave_and_return(away_for=11 * 60, start=T0 + 11_900)
        self.assertIn("30 minutes", note())
        self.ha.busy = True
        self.leave_and_return(start=T0 + 20_000)
        self.assertIn("music", note())
        self.ha.busy = False
        with patch.object(themes, "_play", side_effect=ValueError):
            self.leave_and_return(start=T0 + 30_000)
        self.assertIn("couldn't play", note())
        with patch.object(themes, "_play"):
            self.leave_and_return(start=T0 + 40_000)
        self.assertEqual(note(), "Played.")

    def test_a_long_clip_still_counts_as_played(self):
        def slow(api, data=None):
            raise TimeoutError
        self.setup_jaco()
        themes.try_theme("person.jaco", slow)

    def test_a_longer_wait_saved_before_goes_back_to_the_default(self):
        self.setup_jaco()
        with closing_settings() as db:
            db.execute("UPDATE settings SET value = '300' WHERE key = 'delay'")
        self.assertEqual(themes.delay(), 40)
        old = themes.backup()
        old["delay"] = 300
        old["people"] = [{key: row[key] for key in ("person", "name", "media_id", "enabled")} for row in old["people"]]
        themes.restore(old)
        self.assertEqual(themes.delay(), 40)
        self.assertTrue(next(row for row in themes.listing()["people"] if row["name"] == "Jaco")["together"])

    def test_upgrade_keeps_the_joint_theme_for_people_who_had_clips(self):
        import sqlite3
        db = sqlite3.connect(themes.PATH)
        db.execute("CREATE TABLE people (person TEXT PRIMARY KEY, name TEXT NOT NULL, media_id TEXT NOT NULL DEFAULT '', "
                   "enabled INTEGER NOT NULL DEFAULT 0, state TEXT, left_at REAL, played_at REAL, pending_at REAL)")
        db.executemany("INSERT INTO people (person, name, media_id) VALUES (?, ?, ?)",
                       [("person.jaco", "Jaco", CLIP), ("person.sian", "Sian", "")])
        db.commit()
        db.close()
        for _ in range(2):  # it's kept, not redone
            people = themes.listing()["people"]
            self.assertEqual([row["together"] for row in people], [True, False])
            self.assertEqual([row["guest"] for row in people], [False, False])

    def test_joint_settings(self):
        self.assertEqual(themes.listing()["joint"], {"media_id": "", "enabled": False})
        for media_id, enabled in (("", True), ("https://example.com/x.mp3", False), (TOGETHER, "yes"), (None, False)):
            with self.subTest(media_id=media_id), self.assertRaises(ValueError):
                themes.save_joint(media_id, enabled)
        themes.save_satellite("assist_satellite.hallway")
        with self.assertRaises(ValueError):
            themes.try_theme("joint", self.ha)
        themes.save_joint(TOGETHER, False)
        self.assertEqual(themes.listing()["joint"], {"media_id": TOGETHER, "enabled": False})
        themes.try_theme("joint", self.ha)
        self.assertEqual(self.clips(), [TOGETHER])

    def test_wait_validation(self):
        for bad in (-1, 121, 2.5, "20", True, None):
            with self.assertRaises(ValueError):
                themes.save_delay(bad)
        self.assertEqual(themes.save_delay(45), 45)
        self.assertEqual(themes.delay(), 45)

    def test_settings_validation_listing_and_try_it(self):
        self.due(T0)
        with self.assertRaises(ValueError):
            themes.save_theme("person.jaco", "https://example.com/x.mp3", True)
        with self.assertRaises(ValueError):
            themes.save_theme("person.jaco", "", True)
        with self.assertRaises(ValueError):
            themes.save_theme("person.nobody", CLIP, True)
        with self.assertRaises(ValueError):
            themes.save_satellite("media_player.hallway")
        with self.assertRaises(ValueError):
            themes.try_theme("person.jaco", self.ha)  # no satellite yet
        themes.save_satellite("assist_satellite.hallway")
        themes.save_theme("person.jaco", CLIP, True)
        listing = themes.listing()
        self.assertEqual(listing["satellite"], "assist_satellite.hallway")
        self.assertEqual([row["name"] for row in listing["people"]], ["Edd", "Jaco"])
        self.assertTrue(listing["people"][1]["enabled"])
        themes.try_theme("person.jaco", self.ha)
        self.assertEqual(self.ha.played()[0]["media_id"], CLIP)
        with self.assertRaises(ValueError):
            themes.try_theme("person.edd", self.ha)

    def test_home_assistant_unavailable_touches_nothing(self):
        def broken(api, data=None):
            raise ValueError("Home Assistant is not configured")
        self.assertEqual(themes.due(broken, now=T0, quiet=False, guest_entity="input_boolean.guest_mode"), [])
        self.assertFalse(themes.PATH.exists())

    def test_environment_satellite_until_saved(self):
        with patch.dict("os.environ", {"DECLAN_ENTRANCE_SATELLITE": "assist_satellite.front_door"}):
            self.assertEqual(themes.satellite(), "assist_satellite.front_door")
            themes.save_satellite("")
            self.assertEqual(themes.satellite(), "")


def closing_settings():
    import sqlite3

    class _Ctx:
        def __enter__(self):
            self.db = sqlite3.connect(themes.PATH)
            return self.db

        def __exit__(self, *exc):
            self.db.commit()
            self.db.close()
    return _Ctx()


class HouseholdProxyThemeTests(unittest.TestCase):
    def test_change_bodies(self):
        from tests.test_household_settings import load_view
        view, _ = load_view()
        self.assertTrue(view.valid_theme_change({"save_theme": {"person": "person.jaco", "media_id": CLIP, "enabled": True}}))
        self.assertTrue(view.valid_theme_change({"theme_satellite": ""}))
        self.assertTrue(view.valid_theme_change({"theme_satellite": "assist_satellite.hallway"}))
        self.assertTrue(view.valid_theme_change({"try_theme": "person.jaco"}))
        self.assertTrue(view.valid_theme_change({"theme_delay": 0}))
        self.assertTrue(view.valid_theme_change({"theme_delay": 120}))
        self.assertFalse(view.valid_theme_change({"theme_delay": 121}))
        self.assertFalse(view.valid_theme_change({"theme_delay": "20"}))
        self.assertFalse(view.valid_theme_change({"theme_delay": True}))
        self.assertFalse(view.valid_theme_change({"theme_satellite": "media_player.x"}))
        self.assertFalse(view.valid_theme_change({"save_theme": {"person": "light.x", "media_id": CLIP, "enabled": True}}))
        self.assertFalse(view.valid_theme_change({"save_theme": {"person": "person.jaco", "media_id": CLIP, "enabled": "yes"}}))
        extras = {"person": "person.sian", "media_id": CLIP, "enabled": True, "together": False, "guest": True}
        self.assertTrue(view.valid_theme_change({"save_theme": extras}))
        self.assertFalse(view.valid_theme_change({"save_theme": {**extras, "guest": 1}}))
        self.assertFalse(view.valid_theme_change({"save_theme": {**extras, "other": True}}))
        self.assertTrue(view.valid_themes(None))
        self.assertTrue(view.valid_themes({"satellite": "", "delay": 20, "people": [
            {"person": "person.jaco", "name": "Jaco", "media_id": "", "enabled": False, "home": True, "played_at": None}]}))
        self.assertFalse(view.valid_themes({"satellite": "", "people": [{"person": "person.jaco"}]}))
        joint = {"media_id": TOGETHER, "enabled": True}
        self.assertTrue(view.valid_theme_change({"save_joint_theme": joint}))
        self.assertTrue(view.valid_theme_change({"try_theme": "joint"}))
        for bad in (None, {"media_id": TOGETHER}, {**joint, "enabled": 1}, {**joint, "person": "person.jaco"}):
            self.assertFalse(view.valid_theme_change({"save_joint_theme": bad}))
        self.assertTrue(view.valid_themes({"satellite": "", "delay": 40, "joint": joint, "people": []}))
        self.assertFalse(view.valid_themes({"satellite": "", "delay": 40, "joint": None, "people": []}))


class ThemeSaveThroughBothHalvesTests(unittest.IsolatedAsyncioTestCase):
    """Every theme change the panel can send, through the integration's view to the real backend and back.

    The wait used to save in the backend, but the view didn't know its reply, so Settings said it had failed.
    """

    async def test_every_save_comes_back_as_saved(self):
        from declan.voice import settings_voice_post
        from tests.test_household_settings import load_view
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(themes, "PATH", folder / "themes.sqlite3"))
        themes.due(FakeHA(), now=T0, quiet=False, guest_entity="input_boolean.guest_mode")
        module, session = load_view()

        def backend(url, *, json, **kwargs):
            sent = []
            handler = SimpleNamespace(path="/api/settings/household",
                                      send_json=lambda status, data: sent.append((status, data)))
            settings_voice_post.dispatch(handler, json, **dict.fromkeys((
                "spotify_save", "ai_replace_key", "ai_save", "ai_configured", "music", "spotify_playlists",
                "playlist_handler", "opener_factory", "preview", "apply")))
            context = MagicMock()
            context.__aenter__ = AsyncMock(return_value=MagicMock(status=sent[0][0],
                                                                  json=AsyncMock(return_value=sent[0][1])))
            context.__aexit__ = AsyncMock(return_value=False)
            return context
        session.post.side_effect = backend
        entry = SimpleNamespace(data={"url": "http://declan", "token": "t" * 40})
        hass = SimpleNamespace(data={}, config_entries=SimpleNamespace(async_entries=lambda domain: [entry]))

        class Request(dict):
            app: ClassVar[dict] = {"hass": hass}
            content_length = 40
            content_type = "application/json"
            body: object = None

            async def json(self):
                return self.body
        joint = {"media_id": TOGETHER, "enabled": True}
        jaco = {"person": "person.jaco", "media_id": CLIP, "enabled": True}
        for body, reply in (({"theme_delay": 40}, {"saved": True, "delay": 40}),
                            ({"theme_satellite": "assist_satellite.hallway"},
                             {"saved": True, "satellite": "assist_satellite.hallway"}),
                            ({"save_theme": jaco}, {"saved": True, "theme": jaco}),
                            ({"save_joint_theme": joint}, {"saved": True, "joint": joint})):
            with self.subTest(body=body):
                request = Request(hass_user=SimpleNamespace(is_admin=True))
                request.body = body
                result = await module.DeclanHouseholdView().post(request)
                self.assertEqual((result["status"], result["payload"]), (200, reply))
        self.assertEqual(themes.delay(), 40)


if __name__ == "__main__":
    unittest.main()
