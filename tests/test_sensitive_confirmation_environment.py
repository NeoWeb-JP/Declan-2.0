"""Verify legacy confirmation settings remain explicit and fail closed."""
import os
import unittest
from unittest.mock import patch

from declan.turn.sensitive_confirmations import groups


class SensitiveConfirmationEnvironmentTests(unittest.TestCase):
    def test_unset_groups_default_to_night_and_guest(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(groups(), {"guest", "security"})

    def test_empty_and_normalized_group_overrides(self):
        with patch.dict(os.environ, {"DECLAN_SENSITIVE_ROUTINES": ""}):
            self.assertEqual(groups(), set())
        with patch.dict(os.environ, {"DECLAN_SENSITIVE_ROUTINES": " Night , GUEST, movie, "}):
            self.assertEqual(groups(), {"night", "guest", "movie"})

if __name__ == "__main__":
    unittest.main()
