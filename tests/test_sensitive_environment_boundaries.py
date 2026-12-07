"""Verify legacy sensitive routine and trusted speaker environment boundaries."""
import os
import unittest
from unittest.mock import patch

from declan.turn import sensitive_confirmations as confirmations


class SensitiveEnvironmentBoundariesTests(unittest.TestCase):
    def test_default_groups_and_explicit_empty_override(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(confirmations.groups(), {"guest", "security"})
        with patch.dict(os.environ, {"DECLAN_SENSITIVE_ROUTINES": ""}, clear=True):
            self.assertEqual(confirmations.groups(), set())

    def test_group_names_are_trimmed_normalized_and_deduplicated(self):
        with patch.dict(os.environ, {
                "DECLAN_SENSITIVE_ROUTINES": " Night, GUEST, night, , Movie "} , clear=True):
            self.assertEqual(confirmations.groups(), {"night", "guest", "movie"})

if __name__ == "__main__":
    unittest.main()
