"""History lookup index and recording-review fast path regression tests."""

import tempfile
import unittest
from pathlib import Path

from declan.core import history


class HistoryReviewQueryTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        original = history.DATABASE
        self.addCleanup(setattr, history, "DATABASE", original)
        history.DATABASE = Path(directory.name) / "history.sqlite3"

    def test_source_time_index_created_for_new_database(self):
        with history.database() as connection:
            indexes = {row[1] for row in connection.execute("PRAGMA index_list(turns)")}
        self.assertIn("turns_source_created", indexes)

if __name__ == "__main__":
    unittest.main()
