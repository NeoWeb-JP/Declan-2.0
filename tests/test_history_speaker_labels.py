"""History keeps who spoke as Ground Control Voice Match named them (FUT-07)."""
import unittest

from declan.core.history import speaker_match


class SpeakerMatchTests(unittest.TestCase):
    def test_keeps_a_recognised_name_only(self):
        self.assertEqual(speaker_match({"name": "Edd"}), {"name": "Edd"})
        self.assertEqual(speaker_match({"name": "Jaco", "confidence": 0.2, "interaction_id": "x"}), {"name": "Jaco"})

    def test_no_name_means_no_label(self):
        for value in (None, {}, {"name": ""}, {"name": "unknown"}, {"name": "<b>"}, {"name": 7}):
            self.assertIsNone(speaker_match(value), value)


if __name__ == "__main__":
    unittest.main()
