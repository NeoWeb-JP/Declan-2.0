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
        self.bins, self.bins_state = [], None
        self.rooms = {}  # satellite -> (has sensors, someone there); missing = no sensors

    def open(self, request, timeout=None):
        path = request.full_url.removeprefix("http://ha")
        data = json.loads(request.data) if request.data else {}
        if self.down:
            raise OSError("down")
        if path == "/api/template" and "device_class" in data["template"]:
            wanted = json.loads(data["template"].split("{% for satellite in ", 1)[1].split(" %}", 1)[0])
            return Response([[satellite, *self.rooms.get(satellite, (False, False))] for satellite in wanted])
        if path == "/api/template" and "volume_level" in data["template"]:
            return Response([])  # FUT-10: no music playing in these rooms
        if path == "/api/template" and "states.person" in data["template"]:
            return Response({"guest": self.guest, "people": self.people, "home": self.home})
        if path == "/api/template" and "states.calendar" in data["template"]:
            return Response(["calendar.family", "calendar.bins"])
        if path.startswith("/api/services/calendar/get_events"):
            return Response({"service_response": {entity: {"events": self.events if entity == "calendar.family"
                                                            else self.bins if entity == "calendar.bins" else []}
                                                  for entity in data["entity_id"]}})
        if path.startswith("/api/states/"):
            return Response(self.bins_state or {})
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
        from declan.ha import announcement_mute
        self.enterContext(patch.object(announcement_mute, "PATH", folder / "mute.sqlite3"))
        self.enterContext(patch.dict(os.environ, {key: "" for key in house_info.ENVIRONMENT.values()}))
        self.enterContext(patch.object(calendar.satellites, "from_connection", return_value=SATELLITES))
        house_info.save({"bins": "calendar.bins"})

    def run_at(self, ha, year, month, day, hour, minute, quiet=False):
        return calendar.due(("http://ha", {}, ha), now=datetime(year, month, day, hour, minute, tzinfo=UTC),
                            quiet=quiet, choose=FIRST)

    def test_timed_event_fifteen_minutes_before_once_on_every_announcing_satellite(self):
        ha = FakeHA(EVENTS)
        self.assertEqual(self.run_at(ha, 2026, 12, 7, 10, 14), "")  # 16 minutes before: not yet
        self.assertEqual(self.run_at(ha, 2026, 12, 7, 10, 15), "Heads up. Dentist at 10:30, in 15 minutes.")
        self.assertEqual(ha.announced[0]["entity_id"], ["assist_satellite.kitchen", "assist_satellite.lounge"])
        self.assertEqual(self.run_at(ha, 2026, 12, 7, 10, 16), "")  # said once
        self.assertEqual(len(ha.announced), 1)

    def test_a_broken_calendar_does_not_stop_the_others_being_announced(self):
        class BrokenICloud(FakeHA):
            def open(self, request, timeout=None):
                data = json.loads(request.data) if request.data else {}
                if request.full_url.endswith("/api/template") and "states.calendar" in data.get("template", ""):
                    return Response(["calendar.family", "calendar.icloud", "calendar.bins"])
                if "calendar/get_events" in request.full_url and "calendar.icloud" in data["entity_id"]:
                    raise OSError("Home Assistant returned 500")
                return super().open(request, timeout)

        ha = BrokenICloud(EVENTS)
        with self.assertLogs("declan.ha.briefing", "WARNING"):
            said = self.run_at(ha, 2026, 12, 7, 10, 15)
        self.assertEqual(said, "Heads up. Dentist at 10:30, in 15 minutes.")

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

    def test_muted_for_days_drops_reminders_until_it_ends(self):
        from declan.ha import announcement_mute
        announcement_mute.mute(1, datetime(2026, 12, 7, 6, 0, tzinfo=UTC))  # until Tue 06:00
        ha = FakeHA(EVENTS)
        self.assertEqual(self.run_at(ha, 2026, 12, 7, 10, 15), "")
        self.assertEqual(self.run_at(ha, 2026, 12, 7, 19, 0), "")
        self.assertEqual(ha.announced, [])
        self.assertEqual(self.run_at(ha, 2026, 12, 8, 7, 0), "Morning diary check. Today: Edd's birthday.")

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
        self.assertEqual(self.run_at(ha, 2026, 12, 7, 10, 5), "")  # still cached (more than an hour out)
        self.assertEqual(len(ha.waze), 1)
        self.assertEqual(self.run_at(ha, 2026, 12, 7, 10, 10), "")  # rechecked: 60 + 15 = leave at 10:45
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

    def test_time_to_go_nudge_at_leaving_time(self):
        events = [{"start": "2026-12-07T10:30:00+00:00", "summary": "Dentist", "location": "Smile Dental, Guildford"}]
        ha = FakeHA(events, drive=40)
        self.assertTrue(self.run_at(ha, 2026, 12, 7, 9, 35).endswith("so leave in 15 minutes."))
        self.assertEqual(self.run_at(ha, 2026, 12, 7, 9, 49), "")
        self.assertEqual(self.run_at(ha, 2026, 12, 7, 9, 50),
                         "Time to go. Dentist at 10:30 at Smile Dental, a 40 minute drive.")
        self.assertEqual(self.run_at(ha, 2026, 12, 7, 9, 51), "")  # once
        house_info.save({"leave_now": False})
        calendar.PATH.unlink()
        ha = FakeHA(events, drive=40)
        self.run_at(ha, 2026, 12, 7, 9, 35)
        self.assertEqual(self.run_at(ha, 2026, 12, 7, 9, 50), "")

    def test_no_time_to_go_after_a_late_first_reminder_that_already_said_leave_now(self):
        events = [{"start": "2026-12-07T10:30:00+00:00", "summary": "Dentist", "location": "Smile Dental, Guildford"}]
        ha = FakeHA(events, drive=40)
        self.assertTrue(self.run_at(ha, 2026, 12, 7, 9, 50).endswith("so leave now."))
        self.assertEqual(self.run_at(ha, 2026, 12, 7, 9, 51), "")

    def test_traffic_getting_worse_is_said_once(self):
        events = [{"start": "2026-12-07T12:00:00+00:00", "summary": "Lunch", "location": "The Swan, Ripley"}]
        ha = FakeHA(events, drive=20)
        self.assertTrue(self.run_at(ha, 2026, 12, 7, 11, 25))  # first reminder: 20 minute drive, leave at 11:40
        ha.drive = 26  # not 10 minutes worse
        self.assertEqual(self.run_at(ha, 2026, 12, 7, 11, 28), "")  # cached (checked every 5 minutes now)
        ha.drive = 28
        self.assertEqual(self.run_at(ha, 2026, 12, 7, 11, 30), "")  # 8 minutes worse: nothing yet
        ha.drive = 33
        self.assertEqual(self.run_at(ha, 2026, 12, 7, 11, 35),
                         "Traffic update, and it's not good. It's now a 33 minute drive to Lunch, "
                         "so you should already be on your way.")
        self.assertEqual(self.run_at(ha, 2026, 12, 7, 11, 36), "")  # once

    def test_traffic_warning_in_time_to_leave(self):
        events = [{"start": "2026-12-07T12:00:00+00:00", "summary": "Lunch", "location": "The Swan, Ripley"}]
        ha = FakeHA(events, drive=20)
        self.run_at(ha, 2026, 12, 7, 11, 25)
        ha.drive = 30
        self.assertTrue(self.run_at(ha, 2026, 12, 7, 11, 30).endswith(
            "It's now a 30 minute drive to Lunch, so leave now."))

    def test_traffic_warning_replaces_the_time_to_go_nudge(self):
        events = [{"start": "2026-12-07T12:00:00+00:00", "summary": "Lunch", "location": "The Swan, Ripley"}]
        ha = FakeHA(events, drive=20)
        self.run_at(ha, 2026, 12, 7, 11, 25)
        ha.drive = 30
        text = self.run_at(ha, 2026, 12, 7, 11, 31)  # leaving time (11:30) and worse traffic together
        self.assertNotIn("Time to go", text)
        self.assertIn("It's now a 30 minute drive", text)
        self.assertEqual(self.run_at(ha, 2026, 12, 7, 11, 32), "")

    def test_traffic_past_leaving_time_says_you_should_be_on_your_way(self):
        events = [{"start": "2026-12-07T12:00:00+00:00", "summary": "Lunch", "location": "The Swan, Ripley"}]
        ha = FakeHA(events, drive=20)
        self.run_at(ha, 2026, 12, 7, 11, 25)
        ha.drive = 40
        self.assertTrue(self.run_at(ha, 2026, 12, 7, 11, 35).endswith(
            "It's now a 40 minute drive to Lunch, so you should already be on your way."))

    def test_bin_night_at_seven_the_evening_before(self):
        house_info.save({"bins": "calendar.bins"})
        ha = FakeHA([])
        ha.bins = [{"start": "2026-12-08", "summary": "Recycling"}, {"start": "2026-12-08", "summary": "Garden waste"}]
        self.assertEqual(self.run_at(ha, 2026, 12, 7, 18, 59), "")
        self.assertEqual(self.run_at(ha, 2026, 12, 7, 19, 0), "Bin night. Recycling and Garden waste go out tonight.")
        self.assertEqual(self.run_at(ha, 2026, 12, 7, 19, 5), "")
        ha.guest = "on"  # guests don't hide the bins
        calendar.PATH.unlink()
        self.assertTrue(self.run_at(ha, 2026, 12, 7, 19, 0))
        ha.home = 0  # nobody home: nobody to take them out
        calendar.PATH.unlink()
        self.assertEqual(self.run_at(ha, 2026, 12, 7, 19, 0), "")

    def test_bin_night_from_a_sensor_and_switched_off(self):
        house_info.save({"bins": "sensor.recycling"})
        ha = FakeHA([])
        ha.bins_state = {"state": "1", "attributes": {"daysTo": 1, "friendly_name": "Recycling"}}
        self.assertEqual(self.run_at(ha, 2026, 12, 7, 19, 0), "Bin night. Recycling goes out tonight.")
        house_info.save({"bin_night": False})
        calendar.PATH.unlink()
        self.assertEqual(self.run_at(ha, 2026, 12, 7, 19, 0), "")

    def test_only_rooms_where_someone_is(self):
        ha = FakeHA(EVENTS)
        ha.rooms = {"assist_satellite.kitchen": (True, True), "assist_satellite.lounge": (True, False)}
        self.run_at(ha, 2026, 12, 7, 10, 15)
        self.assertEqual(ha.announced[0]["entity_id"], ["assist_satellite.kitchen"])

    def test_rooms_without_sensors_still_hear_it_and_nobody_seen_means_everyone(self):
        ha = FakeHA(EVENTS)
        ha.rooms = {"assist_satellite.kitchen": (True, True)}  # the lounge has no sensors
        self.run_at(ha, 2026, 12, 7, 10, 15)
        self.assertEqual(ha.announced[0]["entity_id"], ["assist_satellite.kitchen", "assist_satellite.lounge"])
        calendar.PATH.unlink()
        ha = FakeHA(EVENTS)
        ha.rooms = {"assist_satellite.kitchen": (True, False), "assist_satellite.lounge": (True, False)}
        self.run_at(ha, 2026, 12, 7, 10, 15)
        self.assertEqual(ha.announced[0]["entity_id"], ["assist_satellite.kitchen", "assist_satellite.lounge"])
        house_info.save({"announce_where_people_are": False})
        calendar.PATH.unlink()
        ha = FakeHA(EVENTS)
        ha.rooms = {"assist_satellite.kitchen": (True, True), "assist_satellite.lounge": (True, False)}
        self.run_at(ha, 2026, 12, 7, 10, 15)
        self.assertEqual(ha.announced[0]["entity_id"], ["assist_satellite.kitchen", "assist_satellite.lounge"])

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


class MidnightAllDayEvents(unittest.TestCase):
    """CalDAV/iCloud send all-day events as midnight to midnight; they're still all-day."""

    def test_midnight_to_midnight_is_all_day(self):
        from datetime import datetime, timezone
        from declan.ha import calendar_announcements as ca
        start = ca._all_day_start("2026-12-07T00:00:00+00:00", "2026-12-08T00:00:00+00:00")
        self.assertEqual(start, "2026-12-07")
        morning = datetime(2026, 12, 7, 7, 1, tzinfo=timezone.utc)
        self.assertEqual([e[1] for e in ca.due_events([("calendar.shared", start, "Edd's birthday", "")], morning)],
                         ["day"])
        evening = datetime(2026, 12, 6, 19, 1, tzinfo=timezone.utc)
        self.assertEqual([e[1] for e in ca.due_events([("calendar.shared", start, "Edd's birthday", "")], evening)],
                         ["eve"])

    def test_timed_event_unchanged(self):
        from declan.ha import calendar_announcements as ca
        self.assertEqual(ca._all_day_start("2026-12-07T10:30:00+00:00", "2026-12-07T11:00:00+00:00"),
                         "2026-12-07T10:30:00+00:00")
        self.assertEqual(ca._all_day_start("2026-12-07T00:00:00+00:00", "2026-12-07T01:00:00+00:00"),
                         "2026-12-07T00:00:00+00:00")
