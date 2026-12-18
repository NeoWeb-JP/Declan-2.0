"""Regression coverage for approved per-area media player routing."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from declan.music import approved_media_players as approved
from declan.music import music
from result_pairs import pair_of


class ApprovedMediaPlayerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        env = patch.dict(os.environ, {"DECLAN_APPROVED_MEDIA_PLAYERS_FILE":
                                     str(Path(self.temp.name) / "players.json")})
        env.start()
        self.addCleanup(env.stop)

    def test_only_approved_players_are_selected(self):
        approved.save({"Kitchen": "media_player.kitchen_declan_voice_assistant",
                       "everywhere": "media_player.everywhere_2"})
        inventory = [
            {"entity_id": "media_player.kitchen_declan_voice_assistant",
             "state": "playing", "declan_music_assistant": True},
            {"entity_id": "media_player.kitchen_sonos",
             "state": "playing", "declan_music_assistant": True},
            {"entity_id": "media_player.everywhere_2",
             "state": "idle", "declan_music_assistant": True},
        ]
        destinations, players = music.music_players(inventory)
        self.assertEqual(destinations, {
            "kitchen": "media_player.kitchen_declan_voice_assistant",
            "everywhere": "media_player.everywhere_2"})
        self.assertNotIn("media_player.kitchen_sonos", players)

    def test_lounge_and_living_room_are_the_same_room(self):
        living = {"living room": "media_player.lounge", "kitchen": "media_player.kitchen"}
        self.assertEqual(music.known_room("lounge", living), "living room")
        self.assertEqual(music.known_room("living room", {"lounge": "media_player.lounge"}), "lounge")
        self.assertEqual(music.known_room("lounge", {**living, "lounge": "media_player.other"}), "lounge")
        self.assertEqual(music.known_room("garage", living), "garage")

    def test_volume_in_the_lounge_reaches_the_living_room_player(self):
        approved.save({"Living Room": "media_player.lounge"})
        inventory = [{"entity_id": "media_player.lounge", "state": "idle", "declan_music_assistant": True,
                      "attributes": {"volume_level": 0.25}}]
        result = music.control_result(("volume_set_25", "lounge"), ("url", {}, None), lambda _: (inventory, None))
        self.assertIn("already 25% in the lounge", result.reply)

    def test_missing_or_non_music_assistant_player_fails_closed(self):
        approved.save({"kitchen": "media_player.kitchen_sonos",
                       "study": "media_player.missing"})
        destinations, players = music.music_players([
            {"entity_id": "media_player.kitchen_sonos", "state": "playing",
             "declan_music_assistant": False}])
        self.assertEqual(destinations, {"kitchen": None, "study": None})
        self.assertEqual(players, {})

    def test_unconfigured_without_registration_never_uses_hardcoded_players(self):
        with patch.object(approved, "load", return_value=None):
            destinations, players = music.music_players([
                {"entity_id": "media_player.kitchen_declan_voice_assistant",
                 "state": "playing", "attributes": {"friendly_name": "Kitchen"}},
                {"entity_id": "media_player.everywhere",
                 "state": "playing", "attributes": {"friendly_name": "Everywhere"}},
            ])
        self.assertEqual(destinations, {})
        self.assertEqual(players, {})

    def test_registered_ma_players_are_not_implicitly_approved(self):
        with patch.object(approved, "load", return_value=None), \
             patch.dict(os.environ, {"DECLAN_ALLOW_UNCONFIGURED_MA": ""}):
            destinations, players = music.music_players([
                {"entity_id": "media_player.kitchen_ma", "state": "playing",
                 "declan_area": "Kitchen", "declan_music_assistant": True},
                {"entity_id": "media_player.everywhere_2", "state": "playing",
                 "declan_music_assistant": True,
                 "attributes": {"friendly_name": "Everywhere"}},
            ])
        self.assertEqual(destinations, {})
        self.assertEqual(players, {})

    def test_invalid_mapping_is_rejected(self):
        with self.assertRaises(ValueError):
            approved.save({"kitchen": "switch.kitchen"})
        with self.assertRaises(ValueError):
            approved.save({"kitchen": "media_player.kitchen;bad"})

    def test_playback_control_does_not_use_unapproved_player(self):
        approved.save({"kitchen": "media_player.kitchen_declan_voice_assistant"})
        inventory = [
            {"entity_id": "media_player.kitchen_declan_voice_assistant", "state": "idle",
             "declan_music_assistant": True, "attributes": {}},
            {"entity_id": "media_player.kitchen_sonos", "state": "playing",
             "declan_music_assistant": True, "attributes": {}},
        ]
        with patch.object(music, "request") as request:
            _, outcome = pair_of(music.control_result)(("media_next_track", "kitchen"), object(),
                                       lambda connection: (inventory, None))
        self.assertEqual(outcome, "unavailable")
        request.assert_not_called()


if __name__ == "__main__":
    unittest.main()
