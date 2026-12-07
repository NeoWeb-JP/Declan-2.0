"""Assist capture arbitration and duplicate HTTP response handling."""
from declan.turn import heard_person


def suppress_duplicate(handler, *, source, body, message, session_id,
                       satellite, origin_device, arbiter, normalize, new_session_id):
    """Return True when a duplicate Assist capture has been answered."""
    if source != "assist":
        return False
    # Two satellites that recognised different people heard two requests, not one.
    speaker_name = heard_person.from_body(body, source=source).name
    if arbiter.claim(
        normalize(message), satellite or origin_device,
        body.get("capture"), speaker_name,
    ):
        return False
    handler.send_json(
        200,
        {"reply": "", "session_id": session_id or new_session_id(24),
         "outcome": "duplicate"},
    )
    return True
