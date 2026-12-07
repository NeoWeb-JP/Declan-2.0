"""Regression tests for independent sensitive write gate ownership."""

import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from declan.ai import ai_credentials
from declan.turn.sensitive_write_state import SensitiveWriteState


class SensitiveWriteStateTests(unittest.TestCase):
    def test_credential_read_waits_for_in_process_writer_and_keeps_permissions(self):
        state = SensitiveWriteState()
        with tempfile.TemporaryDirectory() as folder, \
             patch.object(ai_credentials, "PATH", Path(folder) / "key"), \
             patch.object(ai_credentials, "DEFAULT_SENSITIVE_WRITE_STATE", state):
            key = "sk-" + "a" * 24
            ai_credentials.replace_key(key)
            started = threading.Event()
            finished = threading.Event()
            values = []

            def read():
                started.set()
                values.append(ai_credentials.get_key())
                finished.set()

            state.ai_credentials.acquire()
            try:
                thread = threading.Thread(target=read)
                thread.start()
                self.assertTrue(started.wait(5))
                self.assertFalse(finished.wait(0.05))
            finally:
                state.ai_credentials.release()
            thread.join(timeout=5)
            self.assertFalse(thread.is_alive())
            self.assertEqual(values, [key])

if __name__ == "__main__":
    unittest.main()
