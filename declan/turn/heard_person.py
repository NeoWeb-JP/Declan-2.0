"""Who is talking, from Kiosk Satellite Ground Control's Voice Match (FUT-07, #834).

The Declan integration reads the Speaker sensor of the kiosk that heard the
command and sends it as ``heard``:

- ``{"via": "ground_control", "name": "Jaco"}``: Voice Match recognised Jaco.
- ``{"via": "ground_control", "name": ""}``: the kiosk runs Voice Match but
  didn't recognise the voice (a guest, or a household voice below the
  threshold).
- no ``heard``: not a Kiosk Satellite, or Voice Match is off.

Recognition personalises replies, "my usual" and greetings. It is never
permission: it never skips a confirmation, and Ground Control says the same
of its own faces and voices (a recording or photo can pass as someone).
Only trusted for Assist requests, which come from Home Assistant with the
integration's token.
"""
import re
from dataclasses import dataclass

_NAME = re.compile(r"[^\W\d_][\w' .\-]{0,39}")
_NOBODY = frozenset({"unknown", "unavailable", "none", "nobody"})


@dataclass(frozen=True)
class Heard:
    name: str | None = None
    kiosk: bool = False  # the satellite runs Voice Match

    @property
    def unrecognised(self):
        """A Voice Match kiosk heard a voice it doesn't know."""
        return self.kiosk and self.name is None

    @property
    def key(self):
        """Storage key for this person, or "" for the household."""
        return self.name.casefold() if self.name else ""


NOBODY = Heard()


def clean_name(value):
    """A spoken name, or None."""
    if not isinstance(value, str):
        return None
    name = " ".join(value.split())
    if not _NAME.fullmatch(name) or name.casefold() in _NOBODY:
        return None
    return name


def record(body):
    """History's speaker for an Assist turn: {"name": ...} when Voice Match recognised someone, else None.

    Only Assist turns keep it (History drops it for every other source).
    """
    heard = from_body(body, source="assist")
    return {"name": heard.name} if heard.name else None


def from_body(body, *, source):
    if source != "assist" or not isinstance(body, dict):
        return NOBODY
    raw = body.get("heard")
    if not isinstance(raw, dict) or raw.get("via") != "ground_control":
        return NOBODY
    return Heard(name=clean_name(raw.get("name")), kiosk=True)
