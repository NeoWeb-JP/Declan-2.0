"""A routine's music request must survive landing on the blocked-songs check."""
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from declan.core.execution_results import Outcome
from declan.music import music
from declan.music.music_runtime_state import MusicRuntimeState


class BackgroundCheckTests(unittest.TestCase):
    def test_play_waits_while_blocked_songs_are_checked(self):
        with tempfile.TemporaryDirectory() as folder:
            preferences = Path(folder) / "preferences.sqlite3"
            with patch.object(music, "PREFERENCES", preferences), patch.object(music, "RUNTIME", MusicRuntimeState()):
                with music.preference_db() as db:
                    db.execute("INSERT INTO preferences VALUES ('spotify://track/blocked', 0)")
                checking, finish, results = threading.Event(), threading.Event(), []

                def slow_inventory(connection):
                    checking.set()
                    finish.wait(5)
                    return [], None
                check = threading.Thread(target=music.skip_blocked_tracks, args=(("http://ha", {}, None), slow_inventory))
                check.start()
                self.assertTrue(checking.wait(5))
                play = threading.Thread(target=lambda: results.append(music.play_result(
                    ("bedroom", "sexy time music", "spotify"), ("http://ha", {}, None), lambda _: ([], None))))
                play.start()
                play.join(0.05)
                self.assertTrue(play.is_alive())
                finish.set()
                check.join(5)
                play.join(5)
        self.assertEqual(len(results), 1)
        self.assertIsNot(results[0].outcome, Outcome.BUSY)

    def test_a_broken_check_never_blocks_music(self):
        with tempfile.TemporaryDirectory() as folder:
            preferences = Path(folder) / "preferences.sqlite3"
            runtime = MusicRuntimeState()
            with patch.object(music, "PREFERENCES", preferences), patch.object(music, "RUNTIME", runtime):
                preferences.touch()
                with patch.object(music, "preference_db", side_effect=sqlite3.Error):
                    music.skip_blocked_tracks(("http://ha", {}, None), lambda _: ([], None))
            self.assertTrue(runtime.claim_handoff(wait=0))


if __name__ == "__main__":
    unittest.main()
