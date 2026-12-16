"""iCloud calendars read by Declan over CalDAV: sign-in, discovery, repeating events, and where they're used."""
import json
import os
import unittest
from datetime import datetime, timedelta, timezone
from email.message import Message
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
from urllib.error import HTTPError
from zoneinfo import ZoneInfo

from declan.ha import briefing, house_info, icloud_calendar
from declan.http import icloud_routes

LONDON = ZoneInfo("Europe/London")
PASSWORD = "abcd-efgh-ijkl-mnop"
HOME = "https://p52-caldav.icloud.com:443/123/calendars/"
ICS = """BEGIN:VCALENDAR
BEGIN:VEVENT
UID:bins
DTSTART;VALUE=DATE:20261203
DTEND;VALUE=DATE:20261204
RRULE:FREQ=WEEKLY;INTERVAL=2
SUMMARY:Bins\\, black
END:VEVENT
BEGIN:VEVENT
UID:yoga
DTSTART;TZID=Europe/London:20261201T190000
DTEND;TZID=Europe/London:20261201T200000
RRULE:FREQ=WEEKLY;BYDAY=TU,TH;UNTIL=20261231T235959Z
EXDATE;TZID=Europe/London:20261217T190000
SUMMARY:Yoga
LOCATION:Village hall\\, Main
  St
END:VEVENT
BEGIN:VEVENT
UID:yoga
RECURRENCE-ID;TZID=Europe/London:20261222T190000
DTSTART;TZID=Europe/London:20261222T180000
DTEND;TZID=Europe/London:20261222T190000
SUMMARY:Yoga (early)
END:VEVENT
BEGIN:VEVENT
UID:club
DTSTART:20261208T180000Z
DURATION:PT2H
RRULE:FREQ=MONTHLY;BYDAY=2TU
SUMMARY:Book club
END:VEVENT
BEGIN:VEVENT
UID:gone
DTSTART:20261220T100000Z
DTEND:20261220T110000Z
STATUS:CANCELLED
SUMMARY:Cancelled thing
END:VEVENT
END:VCALENDAR"""


def headers(**values):
    message = Message()
    for key, value in values.items():
        message[key] = value
    return message


def multistatus(*responses):
    return ('<?xml version="1.0"?><d:multistatus xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">'
            + "".join(responses) + "</d:multistatus>").encode()


class Reply:
    def __init__(self, body):
        self.stream = BytesIO(body)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, limit):
        return self.stream.read(limit)


class FakeICloud:
    """caldav.icloud.com: redirects to a partition, then principal, home, calendars and events."""
    def __init__(self, password=PASSWORD, ics=ICS):
        self.password, self.ics, self.calls = password, ics, []

    def open(self, request, timeout=None):
        url, method = request.full_url, request.get_method()
        self.calls.append((method, url, request.headers.get("Depth")))
        import base64
        if base64.b64decode(request.headers["Authorization"][6:]).decode() != f"me@icloud.com:{self.password}":
            raise HTTPError(url, 401, "Unauthorized", headers(), None)
        if url == "https://caldav.icloud.com/":
            raise HTTPError(url, 301, "Moved", headers(Location="https://p52-caldav.icloud.com/"), None)
        if url == "https://p52-caldav.icloud.com/":
            return Reply(multistatus('<d:response><d:href>/</d:href><d:propstat><d:prop><d:current-user-principal>'
                                     '<d:href>/123/principal/</d:href></d:current-user-principal></d:prop></d:propstat>'
                                     '</d:response>'))
        if url.endswith("/123/principal/"):
            return Reply(multistatus(f'<d:response><d:href>/123/principal/</d:href><d:propstat><d:prop>'
                                     f'<c:calendar-home-set><d:href>{HOME}</d:href></c:calendar-home-set>'
                                     '</d:prop></d:propstat></d:response>'))
        if url == HOME and method == "PROPFIND":
            def calendar(path, name, comps="VEVENT"):
                parts = "".join(f'<c:comp name="{comp}"/>' for comp in comps.split(","))
                return (f'<d:response><d:href>{path}</d:href><d:propstat><d:prop><d:displayname>{name}</d:displayname>'
                        '<d:resourcetype><d:collection/><c:calendar/></d:resourcetype>'
                        f'<c:supported-calendar-component-set>{parts}</c:supported-calendar-component-set>'
                        '</d:prop></d:propstat></d:response>')
            return Reply(multistatus(
                '<d:response><d:href>/123/calendars/</d:href><d:propstat><d:prop><d:resourcetype><d:collection/>'
                '</d:resourcetype></d:prop></d:propstat></d:response>',
                calendar("/123/calendars/home/", "Edd &amp; Jaco"), calendar("/123/calendars/work/", "Work"),
                calendar("/123/calendars/tasks/", "Reminders", "VTODO")))
        if method == "REPORT":
            body = request.data.decode()
            assert "<c:expand" in body and "<c:time-range" in body
            data = self.ics.replace("&", "&amp;").replace("<", "&lt;")
            return Reply(multistatus(f'<d:response><d:href>/x.ics</d:href><d:propstat><d:prop>'
                                     f'<c:calendar-data>{data}</c:calendar-data></d:prop></d:propstat></d:response>'))
        raise HTTPError(url, 404, "Not found", headers(), None)


class StoreCase(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(icloud_calendar, "PATH", self.folder / "icloud.json"))
        icloud_calendar._CACHE.clear()
        self.icloud = FakeICloud()

    def sign_in(self, **extra):
        return icloud_calendar.save({"apple_id": "me@icloud.com", "password": PASSWORD, **extra}, opener=self.icloud)


class SignInTests(StoreCase):
    def test_first_sign_in_finds_event_calendars_and_never_shows_the_password(self):
        listing = self.sign_in()
        self.assertEqual([(row["id"], row["name"], row["chosen"]) for row in listing["calendars"]],
                         [("icloud.edd_jaco", "Edd & Jaco", True), ("icloud.work", "Work", True)])
        self.assertTrue(listing["password_saved"])
        self.assertNotIn(PASSWORD, json.dumps(listing))
        self.assertEqual(os.stat(self.folder / "icloud.json").st_mode & 0o777, 0o600)
        self.assertEqual(self.icloud.calls[0][1], "https://caldav.icloud.com/")
        self.assertEqual(self.icloud.calls[1][1], "https://p52-caldav.icloud.com/")
        # Picking calendars keeps their IDs and doesn't sign in again.
        before = len(self.icloud.calls)
        listing = icloud_calendar.save({"chosen": ["icloud.edd_jaco"]}, opener=self.icloud)
        self.assertEqual(len(self.icloud.calls), before)
        self.assertEqual(icloud_calendar.ids(), ["icloud.edd_jaco"])
        self.assertEqual(icloud_calendar.save({"forget": True})["calendars"], [])
        self.assertEqual(icloud_calendar.ids(), [])

    def test_refusals_are_plain_and_save_nothing(self):
        self.icloud.password = "zzzz-zzzz-zzzz-zzzz"
        with self.assertRaises(icloud_calendar.CalendarError) as caught:
            self.sign_in()
        self.assertIn("refused the Apple ID or app-specific password", str(caught.exception))
        self.assertFalse(icloud_calendar.configured())
        for payload in ({"apple_id": "not an email", "password": PASSWORD},
                        {"apple_id": "me@icloud.com", "password": "MyRealPassword1"},
                        {"apple_id": "me@icloud.com"}, {"surprise": 1}, None):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                icloud_calendar.save(payload, opener=self.icloud)

    def test_redirects_only_to_icloud(self):
        class Elsewhere(FakeICloud):
            def open(self, request, timeout=None):
                raise HTTPError(request.full_url, 302, "Found", headers(Location="https://evil.example/"), None)
        with self.assertRaises(icloud_calendar.CalendarError) as caught:
            icloud_calendar.save({"apple_id": "me@icloud.com", "password": PASSWORD}, opener=Elsewhere())
        self.assertIn("redirected somewhere unexpected", str(caught.exception))


class EventTests(StoreCase):
    def test_repeating_events_exceptions_and_moves(self):
        start = datetime(2026, 12, 15, tzinfo=LONDON)
        rows = icloud_calendar.rows_from([ICS], start, start + timedelta(days=30))
        self.assertEqual([(row["summary"], row["start"]) for row in rows], [
            ("Yoga", "2026-12-15T19:00:00+00:00"), ("Bins, black", "2026-12-17"),
            ("Yoga (early)", "2026-12-22T18:00:00+00:00"), ("Yoga", "2026-12-24T19:00:00+00:00"),
            ("Yoga", "2026-12-29T19:00:00+00:00"), ("Bins, black", "2026-12-31"),
            ("Yoga", "2026-12-31T19:00:00+00:00"), ("Book club", "2027-01-12T18:00:00+00:00")])
        self.assertEqual(rows[0]["location"], "Village hall, Main St")
        self.assertEqual(rows[-1]["end"], "2027-01-12T20:00:00+00:00")

    def test_server_expanded_instances(self):
        expanded = """BEGIN:VCALENDAR
BEGIN:VEVENT
UID:a
RECURRENCE-ID:20261216T090000Z
DTSTART:20261216T090000Z
DTEND:20261216T100000Z
SUMMARY:Standup
END:VEVENT
BEGIN:VEVENT
UID:a
RECURRENCE-ID:20261217T090000Z
DTSTART:20261217T090000Z
DTEND:20261217T100000Z
SUMMARY:Standup
END:VEVENT
END:VCALENDAR"""
        start = datetime(2026, 12, 16, tzinfo=timezone.utc)
        self.assertEqual(len(icloud_calendar.rows_from([expanded], start, start + timedelta(days=1))), 1)

    def test_events_are_cached_and_problems_noted(self):
        self.sign_in()
        start = datetime(2026, 12, 15, tzinfo=LONDON)
        found = icloud_calendar.events(["icloud.edd_jaco", "calendar.other"], start, start + timedelta(days=3),
                                       opener=self.icloud, now=1000)
        self.assertEqual(list(found), ["icloud.edd_jaco"])
        self.assertEqual([row["summary"] for row in found["icloud.edd_jaco"]], ["Yoga", "Bins, black"])
        reports = sum(1 for call in self.icloud.calls if call[0] == "REPORT")
        icloud_calendar.events(["icloud.edd_jaco"], start, start + timedelta(days=3), opener=self.icloud, now=1100)
        self.assertEqual(sum(1 for call in self.icloud.calls if call[0] == "REPORT"), reports)
        self.icloud.password = "revoked-revoked"
        with self.assertRaises(icloud_calendar.CalendarError):
            icloud_calendar.events(["icloud.edd_jaco"], start, start + timedelta(days=3), opener=self.icloud, now=2000)
        self.assertIn("refused", icloud_calendar.listing()["last_error"])


class WhereTheyAreUsedTests(StoreCase):
    def test_briefing_reads_icloud_calendars_without_home_assistant(self):
        self.sign_in(chosen=["icloud.edd_jaco"])
        now = datetime(2026, 12, 15, 8, 0, tzinfo=LONDON)
        real_events = icloud_calendar.events

        def events(ids, start, end, **kwargs):
            return real_events(ids, start, end, opener=self.icloud)
        with patch.object(icloud_calendar, "events", side_effect=events), \
                patch.object(briefing.ha_reads, "template", side_effect=OSError("HA down")), \
                patch.object(house_info, "get", side_effect=lambda key: {"calendars": "", "bins": ""}.get(key, "")):
            self.assertEqual(briefing._calendars(None), ["icloud.edd_jaco"])
            self.assertEqual(briefing.calendar(None, now=now), "On the calendar: Yoga at 19:00.")
            self.assertEqual(briefing.calendar(None, now=now, day=2), "On the calendar tomorrow: Bins, black.")

    def test_home_assistant_copies_are_not_read_twice(self):
        self.sign_in(chosen=["icloud.edd_jaco"])
        with patch.object(briefing.ha_reads, "template",
                          return_value=["calendar.family", "calendar.declan_icloud_edd_jaco"]):
            self.assertEqual(briefing._calendars(None), ["calendar.family", "icloud.edd_jaco"])

    def test_home_assistant_caldav_calendars_are_skipped_once_icloud_is_set_up(self):
        templates = []

        def template(connection, text, **kwargs):
            templates.append(text)
            return ["calendar.family"]
        with patch.object(briefing.ha_reads, "template", side_effect=template):
            briefing._calendars(None)  # no iCloud yet: HA's CalDAV calendars are still read
            self.sign_in(chosen=["icloud.edd_jaco"])
            self.assertEqual(briefing._calendars(None), ["calendar.family", "icloud.edd_jaco"])
        self.assertNotIn("caldav", templates[0])
        self.assertIn("reject('in', integration_entities('caldav'))", templates[1])

    def test_settings_accept_icloud_calendars(self):
        self.assertTrue(house_info._valid("calendars", "icloud.edd_jaco, calendar.work"))
        self.assertTrue(house_info._valid("bins", "icloud.bins"))
        self.assertFalse(house_info._valid("calendars", "icloud.Bad-Name"))


class RouteTests(StoreCase):
    def setUp(self):
        super().setUp()
        self.handler = SimpleNamespace(path=icloud_routes.PATH, sent=[])
        self.handler.send_json = lambda status, payload: self.handler.sent.append((status, payload))

    def post(self, body):
        with patch.object(icloud_calendar, "_opener", return_value=self.icloud):
            icloud_routes.handle_post(self.handler, body)
        return self.handler.sent[-1]

    def test_sign_in_and_events(self):
        status, listing = self.post({"save": {"apple_id": "me@icloud.com", "password": PASSWORD}})
        self.assertEqual(status, 200)
        self.assertNotIn(PASSWORD, json.dumps(listing))
        status, reply = self.post({"events": {"ids": ["icloud.work"], "start": "2026-12-15T00:00:00+00:00",
                                              "end": "2026-12-16T00:00:00+00:00"}})
        self.assertEqual((status, [row["summary"] for row in reply["events"]["icloud.work"]]), (200, ["Yoga"]))
        icloud_routes.handle_get(self.handler)
        self.assertEqual(self.handler.sent[-1][1]["apple_id"], "me@icloud.com")

    def test_refusal_and_bad_requests(self):
        self.icloud.password = "other-other-other-other"
        self.assertEqual(self.post({"save": {"apple_id": "me@icloud.com", "password": PASSWORD}})[0], 409)
        for body in ({"events": {"ids": [], "start": "x", "end": "y"}},
                     {"events": {"ids": ["icloud.a"], "start": "2026-12-15T00:00:00", "end": "2026-12-16T00:00:00"}},
                     {"events": {"ids": ["icloud.a"], "start": "2026-12-16T00:00:00+00:00",
                                 "end": "2026-12-15T00:00:00+00:00"}},
                     {"events": {"ids": ["icloud.a"], "start": "2020-01-01T00:00:00+00:00",
                                 "end": "2026-01-01T00:00:00+00:00"}},
                     {"what": 1}, None):
            with self.subTest(body=body):
                self.assertEqual(self.post(body)[0], 400)

    def test_route_is_on_every_gate(self):
        root = Path(__file__).resolve().parents[1]
        for gate in ("get_access_gate_http", "post_route_gate_http", "post_origin_auth_http", "settings_read_routes"):
            self.assertIn('"/api/settings/icloud"', (root / "declan/http" / f"{gate}.py").read_text())
        self.assertIn('"/api/settings/icloud"', (root / "declan/voice/settings_voice_post.py").read_text())


if __name__ == "__main__":
    unittest.main()
