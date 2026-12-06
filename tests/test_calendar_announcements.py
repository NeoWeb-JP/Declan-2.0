"""FUT-79: calendar events announced 15 minutes before; all-day events at 19:00 the day before and 07:00 on the day."""
import json
import os
import unittest
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from declan.ha import calendar_announcements as calendar, house_info

UTC = timezone.utc
def FIRST(lines):
    return lines[0]  # pick the first sass line, so replies are predictable



class Response:
    def __init__(self, body):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, limit):
        return json.dumps(self.body).encode()


class FakeHA:
    def __init__(self, events, *, guest="off", home=2, people=2, down=False):
        self.events, self.guest, self.home, self.people, self.down = events, guest, home, people, down
        self.announced = []

    def open(self, request, timeout=None):
        path = request.full_url.removeprefix("http://ha")
        data = json.loads(request.data) if request.data else {}
        if self.down:
            raise OSError("down")
        if path == "/api/template" and "states.person" in data["template"]:
            return Response({"guest": self.guest, "people": self.people, "home": self.home})
        if path == "/api/template" and "states.calendar" in data["template"]:
            return Response(["calendar.family", "calendar.bins"])
        if path.startswith("/api/services/calendar/get_events"):
            return Response({"service_response": {entity: {"events": self.events if entity == "calendar.family" else []}
                                                  for entity in data["entity_id"]}})
        if path == "/api/services/assist_satellite/announce":
            self.announced.append(data)
            return Response([])
        raise AssertionError(path)


SATELLITES = [
    {"entity_id": "assist_satellite.kitchen", "state": "idle", "capabilities": {"announce": True}},
    {"entity_id": "assist_satellite.lounge", "state": "idle", "capabilities": {"announce": True}},
    {"entity_id": "assist_satellite.utility", "state": "unavailable", "capabilities": {"announce": True}},
    {"entity_id": "assist_satellite.car", "state": "idle", "capabilities": {"announce": False}},
]
EVENTS = [
    {"start": "2026-12-07T10:30:00+00:00", "end": "2026-12-07T11:00:00+00:00", "summary": "Dentist"},
    {"start": "2026-12-08", "end": "2026-12-09", "summary": "Edd's birthday"},
]


class CalendarAnnouncementTests(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(house_info, "PATH", folder / "house-info.json"))
        self.enterContext(patch.object(calendar, "PATH", folder / "calendar.sqlite3"))
        self.enterContext(patch.dict(os.environ, {key: "" for key in house_info.ENVIRONMENT.values()}))
        self.enterContext(patch.object(calendar.satellites, "from_connection", return_value=SATELLITES))
        house_info.save({"bins": "calendar.bins"})

    def run_at(self, ha, *when, quiet=False):
        return calendar.due(("http://ha", {}, ha), now=datetime(*when, tzinfo=UTC), quiet=quiet, choose=FIRST)

    def test_timed_event_fifteen_minutes_before_once_on_every_announcing_satellite(self):
        ha = FakeHA(EVENTS)
        self.assertEqual(self.run_at(ha, 2026, 12, 7, 10, 14), "")  # 16 minutes before: not yet
        self.assertEqual(self.run_at(ha, 2026, 12, 7, 10, 15), "Heads up. Dentist at 10:30, in 15 minutes.")
        self.assertEqual(ha.announced[0]["entity_id"], ["assist_satellite.kitchen", "assist_satellite.lounge"])
        self.assertEqual(self.run_at(ha, 2026, 12, 7, 10, 16), "")  # said once
        self.assertEqual(len(ha.announced), 1)

    def test_restart_inside_the_window_says_the_real_minutes_but_never_after_it_started(self):
        ha = FakeHA(EVENTS)
        self.assertEqual(self.run_at(ha, 2026, 12, 7, 10, 29), "Heads up. Dentist at 10:30, in a minute.")
        calendar.PATH.unlink()
        self.assertEqual(self.run_at(FakeHA(EVENTS), 2026, 12, 7, 10, 31), "")

    def test_all_day_event_evening_before_and_morning_of(self):
        ha = FakeHA(EVENTS)
        self.assertEqual(self.run_at(ha, 2026, 12, 7, 18, 59), "")
        self.assertEqual(self.run_at(ha, 2026, 12, 7, 19, 0),
                         "Diary check for tomorrow. Tomorrow: Edd's birthday.")
        self.assertEqual(self.run_at(ha, 2026, 12, 7, 19, 5), "")
        self.assertEqual(self.run_at(ha, 2026, 12, 8, 7, 0), "Morning diary check. Today: Edd's birthday.")
        self.assertEqual(self.run_at(ha, 2026, 12, 8, 7, 45), "")
        self.assertEqual(len(ha.announced), 2)

    def test_all_day_reminder_more_than_thirty_minutes_late_is_skipped(self):
        self.assertEqual(self.run_at(FakeHA(EVENTS), 2026, 12, 8, 7, 31), "")

    def test_several_events_are_said_together(self):
        events = EVENTS + [{"start": "2026-12-07T10:35:00+00:00", "summary": "Call with Mum"}]
        self.assertEqual(self.run_at(FakeHA(events), 2026, 12, 7, 10, 20),
                         "Heads up. Dentist at 10:30, in 10 minutes and Call with Mum at 10:35, in 15 minutes.")

    def test_suspended_in_guest_mode_and_when_nobody_is_home_and_not_said_later(self):
        for ha in (FakeHA(EVENTS, guest="on"), FakeHA(EVENTS, guest="unavailable"), FakeHA(EVENTS, home=0)):
            with self.subTest(guest=ha.guest, home=ha.home):
                calendar.PATH.unlink(missing_ok=True)
                self.assertEqual(self.run_at(ha, 2026, 12, 7, 10, 15), "")
                self.assertEqual(ha.announced, [])
                ha.guest, ha.home = "off", 2
                self.assertEqual(self.run_at(ha, 2026, 12, 7, 10, 16), "")  # dropped, not said late

    def test_quiet_hours_skip_timed_events_but_not_the_07_00_all_day_reminder(self):
        early = [{"start": "2026-12-07T06:00:00+00:00", "summary": "Flight"}]
        self.assertEqual(self.run_at(FakeHA(early), 2026, 12, 7, 5, 50, quiet=True), "")
        self.assertTrue(self.run_at(FakeHA(EVENTS), 2026, 12, 8, 7, 0, quiet=False))

    def test_switched_off_and_home_assistant_down(self):
        house_info.save({"calendar_announcements": False})
        self.assertEqual(self.run_at(FakeHA(EVENTS), 2026, 12, 7, 10, 15), "")
        house_info.save({"calendar_announcements": True})
        self.assertEqual(self.run_at(FakeHA(EVENTS, down=True), 2026, 12, 7, 10, 15), "")
        self.assertEqual(calendar.due(None), "")

    def test_uses_the_briefing_calendars_when_set(self):
        house_info.save({"calendars": "calendar.shared"})
        ha = FakeHA(EVENTS)
        self.assertEqual(self.run_at(ha, 2026, 12, 7, 10, 15), "")  # calendar.shared has nothing in the fake

    def test_settings_validation(self):
        saved = house_info.save({"calendar_announcements": False, "morning_greeting": False,
                                 "morning_music": "Afrikaans"})["settings"]
        self.assertEqual((saved["calendar_announcements"], saved["morning_greeting"], saved["morning_music"]),
                         (False, False, "Afrikaans"))
        for bad in ({"calendar_announcements": "yes"}, {"morning_music": ""}, {"morning_music": "x" * 61}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                house_info.save(bad)
        from tests.test_household_settings import load_view
        view, _ = load_view()
        self.assertTrue(view.valid_house_info(house_info.listing()))
        self.assertTrue(view.valid_house_info_change({"save_house_info": {
            "calendar_announcements": True, "morning_greeting": True, "morning_music": "my morning playlist"}}))
        self.assertFalse(view.valid_house_info_change({"save_house_info": {"morning_music": "<script>"}}))


if __name__ == "__main__":
    unittest.main()
