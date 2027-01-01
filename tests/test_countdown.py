"""Counting down out loud: the voice command, and one number exactly every second."""
import sys
import unittest
from array import array
from importlib import import_module
from pathlib import Path
from tempfile import TemporaryDirectory
from types import ModuleType
from unittest.mock import AsyncMock, patch

from declan.core.execution_results import Outcome
from declan.ha import automation_lines
from declan.turn import countdown, line_freshness, local_help, turn_http_entry

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = "declan_countdown_tests"
package = ModuleType(PACKAGE)
package.__path__ = [str(ROOT / "custom_components/declan_two")]
sys.modules[PACKAGE] = package
phrases = import_module(PACKAGE + ".phrase_library")
cache_module = import_module(PACKAGE + ".voice_cache")
IDENTITY = {"provider": "tts.elevenlabs", "voice_id": "declan-v1", "model": "m"}
RATE = phrases.RATE


def clip(seconds, *, lead=0.0, level=8000):
    """A tone after ``lead`` seconds of faint hiss."""
    samples = array("h", [90, -90] * int(lead * RATE / 2)) + array("h", [level, -level] * int(seconds * RATE / 2))
    return phrases.pcm_wave(samples.tobytes())


def samples(audio):
    return array("h", phrases.read_pcm(audio))


def loud(track, second):
    return abs(track[int(second * RATE)]) > 1000


class CommandTests(unittest.TestCase):
    def test_what_counts(self):
        for phrase, number in (("count down from ten", 10), ("Declan, countdown from 5!", 5), ("count us down", 10),
                               ("can you count down from twenty please", 20), ("do a countdown", 10),
                               ("count down from 10 to 1", 10), ("count down from 500", 500)):
            self.assertEqual(countdown.match(phrase), number, phrase)

    def test_timers_and_sleeps_are_left_alone(self):
        for phrase in ("set a 10 second countdown", "set a countdown timer for 10 minutes", "countdown to christmas",
                       "turn down the music", "count the lights", None):
            self.assertIsNone(countdown.match(phrase), phrase)

    def test_the_reply_is_one_the_voice_recognises(self):
        with patch.object(line_freshness, "pick", return_value="Go on then."):
            for number in (3, 10, 20):
                words, finish = phrases.countdown_parts(countdown.answer(number))
                self.assertEqual((len(words), finish), (number, "Go on then."))
            result = turn_http_entry._countdown(3)
        self.assertEqual((result.reply, result.outcome), ("Three. Two. One. Go on then.", Outcome.CHAT_ANSWER))
        for number in (0, 2, 21):
            self.assertIn("between 3 and 20", countdown.answer(number))

    def test_help_knows_about_it(self):
        self.assertEqual(local_help.match("help with the countdown"), ("topic", "countdown"))


class SpeechTests(unittest.IsolatedAsyncioTestCase):
    def test_only_real_countdowns_are_recognised(self):
        self.assertEqual(phrases.countdown_parts("Three... Two, one! Go!"), (["Three", "Two", "one"], "Go!"))
        for text in ("Two. One.", "Three lights are on.", "Ten. Eight. Seven.", "Three. Two.", "One. Two. Three.",
                     "Dinner is served.", "", "Three, two, onerous"):
            self.assertIsNone(phrases.countdown_parts(text), text)

    def test_every_number_starts_on_its_second(self):
        # Different lengths, and different amounts of hiss before the word.
        track = samples(phrases.countdown_clip([clip(0.3, lead=0.4), clip(0.6), clip(2.5, lead=0.1)], clip(0.5, lead=0.3)))
        for second in (0, 1, 2, 3):
            self.assertTrue(loud(track, second + 0.011), second)
        self.assertFalse(loud(track, 0.5))
        self.assertFalse(loud(track, 1.8))
        self.assertLess(abs(track[3 * RATE - 1]), 50)  # a slow number fades out, it doesn't push the next one back
        self.assertEqual(len(samples(phrases.countdown_clip([clip(0.3)] * 10))), 10 * RATE)

    def test_silence_and_endless_countdowns_are_refused(self):
        with self.assertRaises(ValueError):
            phrases.countdown_clip([phrases.pcm_wave(b"\0\0" * RATE)])
        with self.assertRaises(ValueError):
            phrases.countdown_clip([clip(0.3)] * 20, clip(12))

    async def test_numbers_are_paid_for_once(self):
        with TemporaryDirectory() as folder:
            library = phrases.PhraseLibrary(cache_module.VoiceCache(Path(folder) / "cache", min_free_bytes=0))
            generate = AsyncMock(return_value=("wav", clip(0.4)))
            await library.countdown("Three. Two. One. Go!", IDENTITY, generate)
            self.assertEqual(generate.await_count, 4)
            extension, audio = await library.countdown("Three. Two. One. Cheers!", IDENTITY, generate)
            self.assertEqual((extension, generate.await_count), ("wav", 5))
            self.assertGreater(len(samples(audio)), 3 * RATE)
            self.assertIsNone(await library.countdown("Dinner is served.", IDENTITY, generate))


class NewYearAutomationTests(unittest.TestCase):
    TEXT = (ROOT / "home_assistant/new_year_countdown.automation.yaml").read_text()

    def test_its_countdown_is_recognised_and_its_lines_exist(self):
        self.assertIn("'" + countdown.spoken(10) + " Happy New Year! '", self.TEXT)
        for context in ("new_year_warning", "new_year"):
            self.assertIn(f"context: {context}\n", self.TEXT)
            self.assertIn(context, automation_lines.CONTEXTS)


if __name__ == "__main__":
    unittest.main()
