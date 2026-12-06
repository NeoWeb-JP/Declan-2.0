"""Announcements over music (FUT-10, #834).

When Declan announces something on a satellite (a timer or reminder, the
intercom, an entrance theme, a calendar reminder, the morning greeting) and
music is playing in that room, the music dips while he speaks and comes back
to the volume it had before.

- Only players that are **playing** in the satellite's room are touched:
  paused music stays paused, and "everywhere" music only dips in the rooms
  being announced to (each room's own player in the group).
- The satellite's own speaker is left alone: satellites already duck their own
  playback (ESPHome satellites and Kiosk Satellite's Sendspin player do), and
  turning that volume down would make the announcement quieter too.
- The volume restored is the one Declan saw before the first announcement.
  Announcements that overlap dip once and restore once, after the last one.
- After restoring, Declan checks again a moment later (a satellite that ducked
  by itself may put back the dipped volume) and sets it once more if needed.
  If the music still isn't back, he says so on that satellite (FUT-24)
  instead of leaving it quiet.
- Per satellite, Settings -> Household -> Satellites -> "Dip the room's
  music" (automatic: yes) switches it off, e.g. for a satellite whose music
  speaker is the same device as its voice.
"""
import json
import logging
import threading
from contextlib import contextmanager
from time import sleep as _sleep

LOGGER = logging.getLogger(__name__)
DIP = 0.25  # the music plays at a quarter of its volume while Declan speaks
MIN_VOLUME = 0.02
SETTLE_SECONDS = 1.0  # let the satellite finish (and undo its own ducking) first
CHECK_SECONDS = 2.0
TOLERANCE = 0.02

_LOCK = threading.Lock()
_DIPPED: dict[str, dict] = {}  # player -> {"volume": before, "count": announcements still running}

_TEMPLATE = (
    "{% set ns = namespace(rows=[]) %}"
    "{% for satellite in SATELLITES %}"
    "{% set device = device_id(satellite) %}"
    "{% set own = device_entities(device) if device else [] %}"
    "{% set area = area_id(satellite) %}"
    "{% for player in (area_entities(area) if area else []) | select('match', '^media_player[.]') | list %}"
    "{% if player not in own and is_state(player, 'playing') and state_attr(player, 'volume_level') is number %}"
    "{% set ns.rows = ns.rows + [[satellite, player, state_attr(player, 'volume_level')]] %}"
    "{% endif %}{% endfor %}{% endfor %}{{ ns.rows | to_json }}"
)
_VOLUMES = (
    "{% set ns = namespace(rows=[]) %}{% for player in PLAYERS %}"
    "{% set ns.rows = ns.rows + [[player, states(player), state_attr(player, 'volume_level')]] %}"
    "{% endfor %}{{ ns.rows | to_json }}"
)


def _wanted(satellites):
    """Satellites whose room music should dip (the per-satellite switch, default on)."""
    from declan.ha import satellites as registry
    overrides = registry._overrides()
    return [entity for entity in dict.fromkeys(satellites)
            if isinstance(entity, str) and registry._SATELLITE.fullmatch(entity)
            and overrides.get(entity, {}).get("dip", True)]


def playing(call, satellites):
    """{player: (satellite, volume)} for music playing in those satellites' rooms."""
    wanted = _wanted(satellites)
    if not wanted:
        return {}
    rows = call("/api/template", {"template": _TEMPLATE.replace("SATELLITES", json.dumps(wanted))})
    found: dict[str, tuple[str, float]] = {}
    for row in rows if isinstance(rows, list) else ():
        if (isinstance(row, list) and len(row) == 3 and isinstance(row[0], str) and isinstance(row[1], str)
                and row[1].startswith("media_player.") and type(row[2]) in (int, float) and 0 <= row[2] <= 1):
            found.setdefault(row[1], (row[0], float(row[2])))
    return found


def _set(call, player, volume):
    call("/api/services/media_player/volume_set", {"entity_id": player, "volume_level": round(volume, 3)})


def dip(call, satellites):
    """Turn the music down in those rooms. Returns the players this announcement holds."""
    try:
        found = playing(call, satellites)
    except Exception:  # noqa: BLE001 - a dip that can't be worked out never stops the announcement
        return {}
    lower = []
    with _LOCK:
        for player, (satellite, volume) in found.items():
            held = _DIPPED.get(player)
            if held is not None:
                held["count"] += 1  # already dipped by an announcement still running: keep its volume
                continue
            _DIPPED[player] = {"volume": volume, "count": 1, "satellite": satellite}
            lower.append((player, volume))
    for player, volume in lower:
        try:
            _set(call, player, max(MIN_VOLUME, volume * DIP))
        except (OSError, ValueError, TimeoutError):
            LOGGER.warning("Couldn't dip the music on %s", player)
    return {player: satellite for player, (satellite, _) in found.items()}


def restore(call, held, *, sleep=_sleep, report=None):
    """Put the volume back once the last announcement holding each player has finished.

    Returns the players that couldn't be restored.
    """
    ending = []
    with _LOCK:
        for player in held:
            entry = _DIPPED.get(player)
            if entry is None:
                continue
            entry["count"] -= 1
            if entry["count"] <= 0:
                ending.append((player, entry))  # kept until restored, so a new announcement doesn't save the dip
    if not ending:
        return []
    sleep(SETTLE_SECONDS)
    back = []
    with _LOCK:
        for player, entry in ending:
            if _DIPPED.get(player) is entry and entry["count"] <= 0:
                _DIPPED.pop(player, None)
                back.append((player, entry["volume"], entry["satellite"]))
            # otherwise another announcement started meanwhile and will restore at its end
    for player, volume, _ in back:
        try:
            _set(call, player, volume)
        except (OSError, ValueError, TimeoutError):
            pass  # checked below
    sleep(CHECK_SECONDS)
    failed = []
    for player, volume, satellite in back:
        try:
            now = _volumes(call, [player]).get(player)
        except (OSError, ValueError, TypeError, TimeoutError):
            now = None
        if now is None or now[0] != "playing" or abs(now[1] - volume) <= TOLERANCE:
            continue  # gone, paused or stopped since: nothing to put back
        try:
            _set(call, player, volume)  # the satellite put its own ducked volume back after ours
            again = _volumes(call, [player]).get(player)
            if again is not None and abs(again[1] - volume) <= TOLERANCE:
                continue
        except (OSError, ValueError, TypeError, TimeoutError):
            pass
        failed.append((player, satellite))
    for player, satellite in failed:
        LOGGER.warning("Couldn't put the music back up on %s", player)
        _report(call, satellite, report)
    return [player for player, _ in failed]


def _volumes(call, players):
    rows = call("/api/template", {"template": _VOLUMES.replace("PLAYERS", json.dumps(players))})
    return {row[0]: (row[1], float(row[2])) for row in rows if isinstance(rows, list)
            and isinstance(row, list) and len(row) == 3 and type(row[2]) in (int, float)}


def _report(call, satellite, report):
    text = "I couldn't turn the music back up. Sorry, you'll have to do it yourself."
    if report is not None:
        report(satellite, text)
        return
    try:
        call("/api/services/assist_satellite/announce", {"entity_id": satellite, "message": text, "preannounce": False})
    except (OSError, ValueError, TimeoutError):
        pass


@contextmanager
def around(call, satellites, *, sleep=_sleep, wait=False):
    """``with music_dip.around(call, [satellite]): announce(...)`` dips, then restores, the room's music.

    ``call(path, data)`` posts to Home Assistant and returns the decoded JSON.
    Dipping never stops the announcement: if it fails, the announcement goes ahead.
    The restore (with its short pauses) runs on its own thread unless ``wait``,
    so a timer ringing never holds up Declan's supervisor loop.
    """
    held = dip(call, satellites)
    try:
        yield held
    finally:
        if held:
            def work():
                try:
                    restore(call, held, sleep=sleep)
                except Exception:  # noqa: BLE001 - restoring must never break the caller
                    LOGGER.exception("Restoring the music after an announcement failed")
            if wait:
                work()
            else:
                threading.Thread(target=work, daemon=True, name="declan-music-dip").start()


def caller(connection, *, timeout=8):
    """A ``call`` for the usual (url, headers, opener) connection."""
    from declan.ha import ha_reads
    return lambda path, data=None: ha_reads.call(connection, path, data, timeout=timeout)


def opener_caller(opener, *, timeout=8):
    """A ``call`` for the timer engine's opener (its own requests, so the alarm's calls stay the alarm's)."""
    def call(path, data=None):
        import os
        from urllib.error import HTTPError
        from urllib.parse import urlsplit
        from urllib.request import Request
        from declan.ha import ha_replies
        url = os.environ.get("DECLAN_HA_URL", "").strip().rstrip("/")
        token = os.environ.get("DECLAN_HA_TOKEN", "").strip()
        parsed = urlsplit(url)
        if not token or parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError("Home Assistant is not configured")
        request = Request(url + path, data=json.dumps(data).encode() if data is not None else None,
                          headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
        try:
            with opener.open(request, timeout=timeout) as response:
                return ha_replies.decode(response, path, 262144)
        except HTTPError as error:
            error.close()
            raise ValueError("Home Assistant refused the request") from None
    return call
