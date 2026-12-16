"""Putting the Recipe page on a Kiosk Satellite's screen, and taking it off again.

Kiosk Satellite (with **Expose kiosk entities** on) gives each kiosk a
**Dashboard view** select that can open any Home Assistant page, including the
Recipe page the Declan 2.0 integration adds to the sidebar (``declan-recipe``).
The kiosk is already signed in to Home Assistant, so the page needs no login of
its own, and it updates itself while you cook.

Other kiosk entities used when they exist: **Screen** (wake it), **Close
overlays** (out of the screensaver), **Postpone screensaver** (each time you ask
for a step) and **Go to dashboard** (when you close the recipe).
"""
import logging
import threading
from dataclasses import dataclass
from time import monotonic

from declan.ha import ha_reads

LOGGER = logging.getLogger(__name__)
PANEL = "declan-recipe"
CACHE_SECONDS = 300
_TEMPLATE = (
    "{% set ns = namespace(rows=[]) %}"
    "{% for entity in states.assist_satellite %}"
    "{% set device = device_id(entity.entity_id) %}"
    "{% set mine = device_entities(device) if device else [] %}"
    "{% set view = mine | select('match', '^select[.].*_dashboard_view$') | first | default('') %}"
    "{% set ns.rows = ns.rows + [[entity.entity_id, area_name(entity.entity_id) or '', view, "
    "(state_attr(view, 'options') or []) if view else [], "
    "mine | select('match', '^button[.].*_close_overlays$') | first | default(''), "
    "mine | select('match', '^button[.].*_go_to_dashboard$') | first | default(''), "
    "mine | select('match', '^button[.].*_postpone_screensaver$') | first | default(''), "
    "mine | select('match', '^light[.].*_screen$') | first | default('')]] %}"
    "{% endfor %}{{ ns.rows | to_json }}"
)
_LOCK = threading.Lock()
_CACHE: dict = {}


@dataclass(frozen=True)
class Screen:
    satellite: str
    area: str
    view_select: str
    option: str          # the select option that opens the Recipe page
    close_overlays: str = ""
    go_home: str = ""
    postpone: str = ""
    light: str = ""


def parse(rows):
    """[Screen] for kiosks that can open the Recipe page (pure, for tests)."""
    screens = []
    for row in rows if isinstance(rows, list) else ():
        if not (isinstance(row, list) and len(row) == 8 and all(isinstance(value, str) for value in row[:3])
                and isinstance(row[3], list) and all(isinstance(value, str) for value in row[4:])):
            continue
        satellite, area, view, options, close_overlays, go_home, postpone, light = row
        if not satellite.startswith("assist_satellite.") or not view:
            continue
        option = next((value for value in options if isinstance(value, str) and PANEL in value), "")
        if not option:
            LOGGER.info("%s can't open the Recipe page yet (no %s option): update the Declan 2.0 "
                        "integration and restart the kiosk app", view, PANEL)
            continue
        screens.append(Screen(satellite, area, view, option, close_overlays, go_home, postpone, light))
    return screens


def screens(connection, *, fresh=False):
    with _LOCK:
        cached = _CACHE.get("screens")
        if cached and not fresh and monotonic() - cached[0] < CACHE_SECONDS:
            return cached[1]
    found = parse(ha_reads.template(connection, _TEMPLATE, timeout=6))
    with _LOCK:
        _CACHE["screens"] = (monotonic(), found)
    return found


def forget():
    with _LOCK:
        _CACHE.clear()


def choose(found, *, satellite=None, room=None):
    """The screen for a recipe: the room asked for, else the kiosk that heard you, else the kitchen."""
    if room:
        wanted = room.casefold().removeprefix("the ").strip()
        return next((screen for screen in found if screen.area.casefold() == wanted), None)
    here = next((screen for screen in found if screen.satellite == satellite), None)
    if here is not None:
        return here
    return next((screen for screen in found if "kitchen" in screen.area.casefold()), found[0] if found else None)


def _press(connection, button):
    if button:
        ha_reads.call(connection, "/api/services/button/press", {"entity_id": button}, timeout=6)


def show(connection, screen):
    """Wake the kiosk and open the Recipe page. Raises OSError if the page couldn't be opened."""
    if screen.light:
        try:
            ha_reads.call(connection, "/api/services/light/turn_on", {"entity_id": screen.light}, timeout=6)
        except (OSError, ValueError, TypeError, TimeoutError) as error:
            LOGGER.info("Couldn't wake %s (%s)", screen.light, type(error).__name__)
    try:
        _press(connection, screen.close_overlays)
    except (OSError, ValueError, TypeError, TimeoutError) as error:
        LOGGER.info("Couldn't close overlays on %s (%s)", screen.satellite, type(error).__name__)
    ha_reads.call(connection, "/api/services/select/select_option",
                  {"entity_id": screen.view_select, "option": screen.option}, timeout=6)


def keep_awake(connection, screen):
    """Push the screensaver back while someone is cooking; problems are only logged."""
    try:
        _press(connection, screen.postpone)
    except (OSError, ValueError, TypeError, TimeoutError) as error:
        LOGGER.info("Couldn't postpone the screensaver on %s (%s)", screen.satellite, type(error).__name__)


def close(connection, screen):
    """Back to the kiosk's own dashboard."""
    _press(connection, screen.go_home)
