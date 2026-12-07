"""Transcript text that carries the capture level measured while it was heard.

Duplicate-capture arbitration compares how loudly each satellite heard a
request. Home Assistant passes STT results to the conversation agent as text,
so the level rides along on a ``str`` subclass. String operations create plain
strings and drop it: read it with ``capture_payload`` before changing the text.

Who is speaking comes from Kiosk Satellite Ground Control (``kiosk_people``),
not from speech-to-text.
"""
import math


class CaptureTranscript(str):
    capture_level: dict[str, float] | None

    def __new__(cls, text, capture_level=None):
        obj = super().__new__(cls, text)
        obj.capture_level = capture_level
        return obj

    def __reduce__(self):
        return (type(self), (str(self), self.capture_level))


def transcript_for_ha(text: str, capture_level) -> CaptureTranscript:
    return CaptureTranscript(str(text), dict(capture_level) if type(capture_level) is dict else None)


def capture_payload(transcript):
    """{"capture": {...}} with only finite, non-negative numbers, or {}."""
    capture = getattr(transcript, "capture_level", None)
    if type(capture) is not dict:
        return {}
    safe = {key: value for key, value in capture.items()
            if type(key) is str and key and type(value) in (int, float)
            and 0 <= value <= 1e308 and math.isfinite(value)}
    return {"capture": safe} if safe else {}
