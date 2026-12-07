"""POST JSON body validation."""

from declan.http import post_payload_http
from declan.http import post_validation_errors_http
from declan.http import request_validation


def read_authorized_body(handler, *, ingress):
    """Return (authorized, body), keeping a valid JSON null distinct from denial."""
    return True, post_payload_http.read_json_body(handler)


def message_and_session(body):
    """Preserve the existing conversation input-validation contract."""
    return request_validation.message_and_session(body)


def send_validation_error(handler):
    """Preserve the existing HTTP validation error response."""
    return post_validation_errors_http.send_validation_error(handler)
