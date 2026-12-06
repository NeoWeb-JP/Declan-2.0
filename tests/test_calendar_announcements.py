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
    def __init__(self, events, *, guest="off", home=2, people=2, down=False, drive=None, country="GB"):
        self.events, self.guest, self.home, self.people, self.down = events, guest, home, people, down
        self.drive, self.country = drive, country  # drive: minutes, or an exception to raise
        self.announced, self.waze = [], []

    def open(self, request, timeout=None):
        path = request.full_url.removeprefix("http://ha")
        data = json.loads(request.data) if request.data else {}
        if self.down:
            raise OSError("down")
        if path == "/api/template" and "volume_level" in data["template"]:
            return Response([])  # FUT-10: no music playing in these rooms
        if path == "/api/template" and "states.person" in data["template"]:
            return Response({"guest": self.guest, "people": self.people, "home": self.home})
        if path == "/api/template" and "states.calendar" in data["template"]:
            return Response(["calendar.family", "calendar.bins"])
        if path.startswith("/api/services/calendar/get_events"):
            return Response({"service_response": {entity: {"events": self.events if entity == "calendar.family" else []}
                                                  for entity in data["entity_id"]}})
        if path == "/api/config":
            return Response({"country": self.country})
        if path.startswith("/api/services/waze_travel_time/get_travel_times"):
            self.waze.append(data)
            if isinstance(self.drive, Exception) or self.drive is None:
                raise OSError("Waze Travel Time isn't set up")
            return Response({"service_response": {"routes": [{"duration": self.drive + 5, "name": "A1"},
                                                             {"duration": self.drive, "name": "M25"}]}})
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
                         "Heads up. Dentist at 10:30, in 10 minutes. Call with Mum at 10:35, in 15 minutes.")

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

    def test_a_place_means_drive_time_plus_fifteen_minutes(self):
        events = [{"start": "2026-12-07T10:30:00+00:00", "summary": "Dentist",
                   "location": "Smile Dental, 12 High Street, Guildford GU1 3AA"}]
        ha = FakeHA(events, drive=40)
        self.assertEqual(self.run_at(ha, 2026, 12, 7, 9, 34), "")  # 56 minutes before: not yet
        self.assertEqual(ha.waze[0], {"origin": "zone.home", "destination": events[0]["location"],
                                      "region": "eu", "realtime": True})
        self.assertEqual(self.run_at(ha, 2026, 12, 7, 9, 35),
                         "Heads up. Dentist at 10:30 at Smile Dental. It's a 40 minute drive, so leave in 15 minutes.")
        self.assertEqual(len(ha.waze), 1)  # the drive is cached, not asked every minute
        self.assertEqual(self.run_at(ha, 2026, 12, 7, 9, 40), "")  # said once

    def test_traffic_is_rechecked_as_it_gets_closer(self):
        events = [{"start": "2026-12-07T12:00:00+00:00", "summary": "Lunch", "location": "The Swan, Ripley"}]
        ha = FakeHA(events, drive=20)
        self.assertEqual(self.run_at(ha, 2026, 12, 7, 10, 0), "")
        ha.drive = 60  # traffic got worse
        self.assertEqual(self.run_at(ha, 2026, 12, 7, 10, 10), "")  # still cached
        self.assertEqual(self.run_at(ha, 2026, 12, 7, 10, 20), "")  # rechecked: 60 + 15 = leave at 10:45
        self.assertEqual(len(ha.waze), 2)
        self.assertTrue(self.run_at(ha, 2026, 12, 7, 10, 45).endswith("It's a 60 minute drive, so leave in 15 minutes."))

    def test_late_start_says_leave_now_or_already_on_your_way(self):
        events = [{"start": "2026-12-07T10:30:00+00:00", "summary": "Dentist", "location": "Smile Dental, Guildford"}]
        self.assertTrue(self.run_at(FakeHA(events, drive=40), 2026, 12, 7, 9, 50).endswith("so leave now."))
        calendar.PATH.unlink()
        self.assertTrue(self.run_at(FakeHA(events, drive=40), 2026, 12, 7, 10, 0).endswith(
            "so you should already be on your way."))

    def test_online_meetings_no_place_or_no_waze_fall_back_to_fifteen_minutes(self):
        for location, drive in (("https://teams.microsoft.com/l/meetup-join/abc", 40), ("Zoom", 40), ("", 40),
                                ("Smile Dental, Guildford", None), ("Somewhere far", 500)):
            with self.subTest(location=location, drive=drive):
                calendar.PATH.unlink(missing_ok=True)
                ha = FakeHA([{"start": "2026-12-07T10:30:00+00:00", "summary": "Standup", "location": location}],
                            drive=drive)
                self.assertEqual(self.run_at(ha, 2026, 12, 7, 10, 0), "")
                self.assertEqual(self.run_at(ha, 2026, 12, 7, 10, 15), "Heads up. Standup at 10:30, in 15 minutes.")
                if not location or "Zoom" in location or "teams" in location:
                    self.assertEqual(ha.waze, [])

    def test_waze_region_follows_the_home_country(self):
        events = [{"start": "2026-12-07T10:30:00+00:00", "summary": "Braai", "location": "Camps Bay"}]
        ha = FakeHA(events, drive=10, country="AU")
        self.run_at(ha, 2026, 12, 7, 10, 0)
        self.assertEqual(ha.waze[0]["region"], "au")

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
