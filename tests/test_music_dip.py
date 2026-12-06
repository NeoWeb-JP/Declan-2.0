"""FUT-10: announcements dip the room's music and put the previous volume back, once, after the last one."""
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from declan.ha import music_dip, satellites

KITCHEN, LOUNGE = "assist_satellite.kitchen", "assist_satellite.lounge"


class FakeHA:
    """Rooms: kitchen has media_player.kitchen_ma; lounge has media_player.lounge_ma."""

    def __init__(self):
        self.players = {"media_player.kitchen_ma": ["playing", 0.6, KITCHEN],
                        "media_player.lounge_ma": ["playing", 0.4, LOUNGE]}
        self.sets, self.announced = [], []
        self.sticky = None  # a satellite that puts its own ducked volume back after ours
        self.refuse = False

    def __call__(self, path, data=None):
        if path == "/api/template" and "SATELLITES" not in data["template"] and "area_entities" in data["template"]:
            wanted = json.loads(data["template"].split("{% for satellite in ", 1)[1].split(" %}", 1)[0])
            return [[satellite, player, volume] for player, (state, volume, satellite) in self.players.items()
                    if satellite in wanted and state == "playing"]
        if path == "/api/template":
            wanted = json.loads(data["template"].split("{% for player in ", 1)[1].split(" %}", 1)[0])
            return [[player, self.players[player][0], self.players[player][1]] for player in wanted]
        if path == "/api/services/media_player/volume_set":
            if self.refuse:
                raise OSError("refused")
            self.sets.append((data["entity_id"], data["volume_level"]))
            if self.sticky and data["volume_level"] > 0.3:
                self.players[data["entity_id"]][1] = self.sticky  # undone straight away
                self.sticky = None
            else:
                self.players[data["entity_id"]][1] = data["volume_level"]
            return []
        if path == "/api/services/assist_satellite/announce":
            self.announced.append(data)
            return []
        raise AssertionError(path)


class MusicDipTests(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(satellites, "PATH", folder / "satellites.json"))
        music_dip._DIPPED.clear()
        self.ha = FakeHA()

    def around(self, *rooms):
        return music_dip.around(self.ha, list(rooms), sleep=lambda seconds: None, wait=True)

    def volume(self, player):
        return self.ha.players[player][1]

    def test_dips_then_restores_the_previous_volume(self):
        with self.around(KITCHEN):
            self.assertEqual(self.volume("media_player.kitchen_ma"), 0.15)
            self.assertEqual(self.volume("media_player.lounge_ma"), 0.4)  # other rooms untouched
        self.assertEqual(self.volume("media_player.kitchen_ma"), 0.6)

    def test_everywhere_music_only_dips_in_the_rooms_announced_to(self):
        with self.around(KITCHEN, LOUNGE):
            self.assertEqual((self.volume("media_player.kitchen_ma"), self.volume("media_player.lounge_ma")),
                             (0.15, 0.1))
        self.assertEqual((self.volume("media_player.kitchen_ma"), self.volume("media_player.lounge_ma")), (0.6, 0.4))

    def test_paused_music_stays_paused_and_untouched(self):
        self.ha.players["media_player.kitchen_ma"][0] = "paused"
        with self.around(KITCHEN):
            pass
        self.assertEqual(self.ha.sets, [])

    def test_overlapping_announcements_restore_once_at_the_end(self):
        first = self.around(KITCHEN)
        first.__enter__()
        with self.around(KITCHEN):  # a reminder while the timer is still ringing
            self.assertEqual(self.volume("media_player.kitchen_ma"), 0.15)
        self.assertEqual(self.volume("media_player.kitchen_ma"), 0.15)  # still low: the first is still going
        first.__exit__(None, None, None)
        self.assertEqual(self.volume("media_player.kitchen_ma"), 0.6)  # the volume from before, not the dip
        self.assertEqual(self.ha.sets, [("media_player.kitchen_ma", 0.15), ("media_player.kitchen_ma", 0.6)])

    def test_a_satellite_putting_back_its_own_dip_is_corrected(self):
        with self.around(KITCHEN):
            self.ha.sticky = 0.15
        self.assertEqual(self.volume("media_player.kitchen_ma"), 0.6)
        self.assertEqual(self.ha.announced, [])

    def test_a_failed_restore_is_said_not_left_quiet(self):
        with self.around(KITCHEN):
            self.ha.refuse = True
        self.assertEqual(self.volume("media_player.kitchen_ma"), 0.15)
        self.assertEqual(self.ha.announced[0]["entity_id"], KITCHEN)
        self.assertIn("couldn't turn the music back up", self.ha.announced[0]["message"])

    def test_switched_off_per_satellite(self):
        satellites.save(KITCHEN, {"dip": False})
        with self.around(KITCHEN):
            pass
        self.assertEqual(self.ha.sets, [])

    def test_home_assistant_down_never_stops_the_announcement(self):
        def broken(path, data=None):
            raise OSError("down")
        said = []
        with music_dip.around(broken, [KITCHEN], sleep=lambda seconds: None, wait=True):
            said.append("announced")
        self.assertEqual(said, ["announced"])

    def test_no_satellite_no_calls(self):
        with self.around(None):
            pass
        self.assertEqual(self.ha.sets, [])


class NoSpeakerTests(unittest.TestCase):
    def test_plain_reply_for_a_room_without_an_approved_player(self):
        from declan.music import music
        self.assertEqual(music._no_speaker("garage").reply,
                         "There's no speaker I'm allowed to use in the garage. Add one in Settings, Approved media players.")
        self.assertIn("no Everywhere speaker group", music._no_speaker("everywhere").reply)


if __name__ == "__main__":
    unittest.main()
