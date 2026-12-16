"""Kiosk Satellite devices Declan hands work to: timers and the quiet-hours volume.

Each Kiosk Satellite is an ESPHome device in Home Assistant with its Assist
satellite on it. Declan needs two things from it:

- its **node name**, because its actions are called ``esphome.<node>_vs_start_timer``
  and so on. Home Assistant doesn't say which device an ESPHome action belongs
  to, so the node is matched to the satellite: first by the device's entity IDs
  (an entity called ``<node>_...``), then by the device's name, and finally, when
  exactly one kiosk and one node are left over, by elimination. A kiosk that
  can't be matched simply isn't used for timers (Declan keeps the timer himself);
- its **Assistant volume** number (``number.<...>_assistant_volume``), which sets
  how loud answers, announcements, chimes and timer sounds play.

Found once and kept for 5 minutes, so a new or renamed kiosk shows up soon.
"""
import logging
import re
import threading
from dataclasses import dataclass
from time import monotonic

from declan.ha import ha_reads, ha_replies

LOGGER = logging.getLogger(__name__)
CACHE_SECONDS = 300
_ACTION = re.compile(r"([a-z0-9_]{1,80})_vs_start_timer")
_TEMPLATE = (
    "{% set ns = namespace(rows=[]) %}"
    "{% for entity in states.assist_satellite %}"
    "{% set device = device_id(entity.entity_id) %}"
    "{% set mine = (device_entities(device) if device else []) | select('match', '^(number|sensor|light|switch)[.]') | list %}"
    "{% set ns.rows = ns.rows + [[entity.entity_id, area_name(entity.entity_id) or '', "
    "(device_attr(device, 'name_by_user') or device_attr(device, 'name') or '') if device else '', mine]] %}"
    "{% endfor %}{{ ns.rows | to_json }}"
)
_LOCK = threading.Lock()
_CACHE: dict = {}


@dataclass(frozen=True)
class Kiosk:
    satellite: str           # assist_satellite.*
    area: str                # the room, for replies ("in the Kitchen")
    node: str | None         # for esphome.<node>_vs_* actions; None when it couldn't be matched
    assistant_volume: str | None  # number.*_assistant_volume, or None


def _slug(text):
    return re.sub(r"[^a-z0-9]+", "_", text.casefold()).strip("_")


def _services(connection):
    """The ESPHome node names that have Voice Satellite timer actions."""
    url, headers, opener = connection
    from urllib.error import HTTPError
    from urllib.request import Request
    request = Request(url + "/api/services", headers=headers, method="GET")
    try:
        with opener.open(request, timeout=8) as response:
            domains = ha_replies.decode(response, "/api/services", ha_replies.SERVICE_RESPONSE_LIMIT)
    except HTTPError as error:
        error.close()
        raise OSError(f"Home Assistant returned {error.code}") from None
    nodes = []
    for domain in domains if isinstance(domains, list) else ():
        if isinstance(domain, dict) and domain.get("domain") == "esphome" and isinstance(domain.get("services"), dict):
            nodes += [found[1] for name in domain["services"] if (found := _ACTION.fullmatch(name))]
    return sorted(set(nodes))


def match(rows, nodes):
    """[Kiosk] from the template rows and the node names (pure, for tests)."""
    kiosks, left = [], list(nodes)
    for row in rows if isinstance(rows, list) else ():
        if not (isinstance(row, list) and len(row) == 4 and all(isinstance(value, str) for value in row[:3])
                and isinstance(row[3], list) and re.fullmatch(r"assist_satellite\.[a-z0-9_]{1,80}", row[0])):
            continue
        satellite, area, device_name, entities = row
        entities = [entity for entity in entities if isinstance(entity, str)]
        volume = next((entity for entity in entities if re.fullmatch(r"number\.[a-z0-9_]+_assistant_volume", entity)), None)
        objects = [entity.split(".", 1)[1] for entity in entities] + [satellite.split(".", 1)[1]]
        node = next((node for node in sorted(left, key=len, reverse=True)
                     if any(name == node or name.startswith(node + "_") for name in objects)), None)
        if node is None and device_name:
            node = next((node for node in left if node in {_slug(device_name), "ks_" + _slug(device_name)}), None)
        if node is not None:
            left.remove(node)
        kiosks.append(Kiosk(satellite, area, node, volume))
    unmatched = [index for index, kiosk in enumerate(kiosks) if kiosk.node is None and kiosk.assistant_volume]
    if len(unmatched) == 1 and len(left) == 1:  # the only kiosk without a node gets the only node left
        kiosk = kiosks[unmatched[0]]
        kiosks[unmatched[0]] = Kiosk(kiosk.satellite, kiosk.area, left.pop(), kiosk.assistant_volume)
    if left:
        LOGGER.info("Kiosk Satellite timer actions not matched to a satellite: %s", ", ".join(left))
    return kiosks


def find(connection, *, fresh=False):
    """Every Assist satellite as a Kiosk (node and volume None where it isn't a Kiosk Satellite)."""
    with _LOCK:
        cached = _CACHE.get("kiosks")
        if cached and not fresh and monotonic() - cached[0] < CACHE_SECONDS:
            return cached[1]
    rows = ha_reads.template(connection, _TEMPLATE, timeout=6)
    try:
        nodes = _services(connection)
    except (OSError, ValueError, TypeError, TimeoutError):
        nodes = []  # still useful for the volume
    kiosks = match(rows, nodes)
    with _LOCK:
        _CACHE["kiosks"] = (monotonic(), kiosks)
    return kiosks


def forget():
    with _LOCK:
        _CACHE.clear()


def for_satellite(connection, satellite):
    """The Kiosk with this satellite's timer actions, or None."""
    kiosk = next((kiosk for kiosk in find(connection) if kiosk.satellite == satellite), None)
    return kiosk if kiosk is not None and kiosk.node else None
