"""POST body parsing and authorization ordering regression tests."""

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from declan.http import post_payload_validation


class PostPayloadValidationTests(unittest.TestCase):
    def setUp(self):
        self.handler = SimpleNamespace(path="/api/chat")

    def test_body_is_returned_unchanged(self):
        body = {"message": "hello"}
        with patch.object(post_payload_validation.post_payload_http, "read_json_body", return_value=body) as read:
            self.assertEqual(post_payload_validation.read_authorized_body(self.handler, ingress=True), (True, body))
        read.assert_called_once_with(self.handler)

    def test_parsing_error_propagates(self):
        with patch.object(post_payload_validation.post_payload_http, "read_json_body", side_effect=ValueError("invalid")):
            with self.assertRaises(ValueError):
                post_payload_validation.read_authorized_body(self.handler, ingress=False)

    def test_message_validation_preserves_result_and_exception(self):
        with patch.object(post_payload_validation.request_validation, "message_and_session", return_value=("hi", "s")) as validate:
            self.assertEqual(post_payload_validation.message_and_session({"message": "hi"}), ("hi", "s"))
        validate.assert_called_once_with({"message": "hi"})
        with patch.object(post_payload_validation.request_validation, "message_and_session", side_effect=ValueError("bad")):
            with self.assertRaises(ValueError):
                post_payload_validation.message_and_session({})

    def test_validation_error_uses_existing_response_contract(self):
        with patch.object(post_payload_validation.post_validation_errors_http, "send_validation_error") as error:
            post_payload_validation.send_validation_error(self.handler)
        error.assert_called_once_with(self.handler)


if __name__ == "__main__":
    unittest.main()
