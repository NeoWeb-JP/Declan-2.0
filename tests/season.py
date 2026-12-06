"""Keep line tests independent of today's date.

Christmas mode is on automatically from 1 December to 2 January, and then
swaps in Christmas lines. Tests that check ordinary lines pin "today" to a day
outside the season, so they pass on any date. Tests that are about Christmas
(test_christmas.py) set their own dates.
"""
from datetime import date
from unittest.mock import patch

OUTSIDE_SEASON = date(2026, 7, 6)
_PATCH = patch("declan.turn.christmas.now_date", return_value=OUTSIDE_SEASON)


def pin_outside_christmas():
    """Call from setUpModule."""
    _PATCH.start()


def release():
    """Call from tearDownModule."""
    _PATCH.stop()
