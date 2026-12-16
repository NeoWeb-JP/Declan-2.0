"""The Home Assistant side of the iCloud calendars: the Settings proxy and calendar.declan_icloud_* entities."""
import asyncio
import importlib.util
import sys
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import ModuleType, SimpleNamespace
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
INTEGRATION = ROOT / "custom_components" / "declan_two"
LONDON = ZoneInfo("Europe/London")
ENTRY = SimpleNamespace(entry_id="abc", data={"url": "http://declan:8765", "token": "t" * 40})


class Response:
    def __init__(self, status, payload):
        self.status, self.payload = status, payload

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def json(self, content_type=None):
        return self.payload


class Session:
    def __init__(self, replies):
        self.replies, self.calls = list(replies), []

    def _go(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs.get("json")))
        return Response(*self.replies.pop(0))

    def get(self, url, **kwargs):
        return self._go("GET", url, **kwargs)

    def post(self, url, **kwargs):
        return self._go("POST", url, **kwargs)


def load(name, box, now):
    stubs = {}

    def module(module_name, **attrs):
        stubs[module_name] = ModuleType(module_name)
        for key, value in attrs.items():
            setattr(stubs[module_name], key, value)
        return stubs[module_name]

    class ClientError(Exception):
        pass
    web = SimpleNamespace(json_response=lambda payload, status=200, headers=None: {"payload": payload, "status": status})
    module("aiohttp", web=web, ClientError=ClientError, ClientTimeout=lambda total: total)
    module("aiohttp.web", json_response=web.json_response)
    module("homeassistant")
    module("homeassistant.components")
    module("homeassistant.components.http", HomeAssistantView=object)
    module("homeassistant.helpers")
    module("homeassistant.helpers.aiohttp_client", async_get_clientsession=lambda hass: box["session"])
    module("homeassistant.components.calendar", CalendarEntity=object,
           CalendarEvent=lambda **kwargs: SimpleNamespace(**kwargs))
    dt = SimpleNamespace(get_default_time_zone=lambda: LONDON, now=lambda: now,
                         start_of_local_day=lambda day: datetime.combine(day, datetime.min.time(), tzinfo=LONDON))
    module("homeassistant.util", dt=dt)
    saved = {key: sys.modules.get(key) for key in stubs}
    sys.modules.update(stubs)
    try:
        spec = importlib.util.spec_from_file_location(f"declan_two_{name}_under_test", INTEGRATION / f"{name}.py")
        assert spec is not None and spec.loader is not None
        loaded = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(loaded)
        return loaded
    finally:
        for key, value in saved.items():
            if value is None:
                sys.modules.pop(key, None)
            else:
                sys.modules[key] = value


LISTING = {"apple_id": "me@icloud.com", "password_saved": True, "server": "https://caldav.icloud.com/",
           "calendars": [{"id": "icloud.edd_jaco", "name": "Edd & Jaco", "chosen": True},
                         {"id": "icloud.work", "name": "Work", "chosen": False}],
           "last_error": "", "last_ok": "2026-12-16T04:00:00+00:00", "password": "should-never-appear"}


class ViewTests(unittest.TestCase):
    def setUp(self):
        self.box = {"session": Session([])}
        self.view = load("icloud_view", self.box, None)

    def test_saves_are_checked(self):
        good = [{"save": {"apple_id": "me@icloud.com", "password": "abcd-efgh-ijkl-mnop"}},
                {"save": {"apple_id": "me@icloud.com", "chosen": ["icloud.edd_jaco"]}}, {"save": {"forget": True}},
                {"save": {"chosen": []}}]
        for body in good:
            with self.subTest(body=body):
                self.assertTrue(self.view.valid_save(body))
        bad: list[object] = [None, {}, {"save": {}}, {"save": {"apple_id": "nope"}}, {"save": {"password": "hunter2"}},
               {"save": {"chosen": ["calendar.x"]}}, {"save": {"forget": False}}, {"save": {"server": "x"}},
               {"save": {"forget": True, "apple_id": "me@icloud.com"}}]
        for body in bad:
            with self.subTest(body=body):
                self.assertFalse(self.view.valid_save(body))

    def test_listing_is_tidied_and_never_carries_a_password(self):
        tidy = self.view.tidy(LISTING)
        self.assertNotIn("password", tidy)
        self.assertEqual(tidy["calendars"][0], {"id": "icloud.edd_jaco", "name": "Edd & Jaco", "chosen": True})
        self.assertIsNone(self.view.tidy("nope"))

    def test_admin_only_and_refusals_pass_through(self):
        hass = SimpleNamespace(config_entries=SimpleNamespace(async_entries=lambda domain: [ENTRY]))

        class Request(dict):
            app: dict | None = None
            body: object = None

            async def json(self):
                return self.body
        request = Request(hass_user=SimpleNamespace(is_admin=False))
        request.app = {"hass": hass}
        self.assertEqual(asyncio.run(self.view.DeclanICloudView().get(request))["status"], 403)
        request = Request(hass_user=SimpleNamespace(is_admin=True))
        request.app = {"hass": hass}
        request.body = {"save": {"apple_id": "me@icloud.com", "password": "abcd-efgh-ijkl-mnop"}}
        self.box["session"] = Session([(409, {"error": "iCloud refused the Apple ID or app-specific password.",
                                              **LISTING})])
        reply = asyncio.run(self.view.DeclanICloudView().post(request))
        self.assertEqual(reply["status"], 400)
        self.assertIn("refused", reply["payload"]["error"])
        self.assertEqual(reply["payload"]["listing"]["apple_id"], "me@icloud.com")
        self.assertEqual(self.box["session"].calls[-1][1], "http://declan:8765/api/settings/icloud")


class CalendarEntityTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 16, 9, 0, tzinfo=LONDON)
        self.box = {"session": Session([])}
        self.calendar = load("calendar", self.box, self.now)

    def test_only_chosen_calendars_become_entities(self):
        self.box["session"] = Session([(200, LISTING)])
        added = []
        asyncio.run(self.calendar.async_setup_entry(None, ENTRY, lambda entities, update_before_add: added.extend(entities)))
        self.assertEqual([entity.entity_id for entity in added], ["calendar.declan_icloud_edd_jaco"])
        self.assertEqual(added[0]._attr_name, "Declan iCloud Edd & Jaco")

    def test_events_and_the_next_one(self):
        entity = self.calendar.DeclanICloudCalendar(None, ENTRY, "icloud.edd_jaco", "Edd & Jaco")
        rows = [{"summary": "Breakfast", "start": "2026-12-16T07:00:00+00:00", "end": "2026-12-16T08:00:00+00:00"},
                {"summary": "Bins", "start": "2026-12-17", "end": "2026-12-18"},
                {"summary": "Dentist", "start": "2026-12-16T15:00:00+00:00", "end": "2026-12-16T16:00:00+00:00",
                 "location": "Smile Dental"},
                {"summary": "Broken", "start": "nonsense", "end": "x"}]
        self.box["session"] = Session([(200, {"events": {"icloud.edd_jaco": rows}})])
        asyncio.run(entity.async_update())
        self.assertTrue(entity._attr_available)
        self.assertEqual((entity.event.summary, entity.event.location), ("Dentist", "Smile Dental"))
        self.assertEqual(self.box["session"].calls[-1][2]["events"]["ids"], ["icloud.edd_jaco"])
        self.box["session"] = Session([(200, {"events": {"icloud.edd_jaco": rows}})])
        found = asyncio.run(entity.async_get_events(None, self.now, self.now + timedelta(days=2)))
        self.assertEqual([event.summary for event in found], ["Breakfast", "Bins", "Dentist"])
        self.assertEqual((found[1].start, found[1].end), (date(2026, 12, 17), date(2026, 12, 18)))
        self.box["session"] = Session([(502, {"error": "iCloud refused"})])
        asyncio.run(entity.async_update())
        self.assertFalse(entity._attr_available)

    def test_bad_times_are_tidied(self):
        event = self.calendar.to_event({"start": "2026-12-16T10:00:00+00:00", "end": "2026-12-16T10:00:00+00:00"}, timezone.utc)
        self.assertEqual(event.end - event.start, timedelta(minutes=1))
        self.assertEqual(event.summary, "Busy")
        self.assertIsNone(self.calendar.to_event({"start": 5, "end": "x"}, timezone.utc))


class WiringTests(unittest.TestCase):
    def test_registered_at_setup(self):
        setup = (INTEGRATION / "__init__.py").read_text()
        self.assertIn("register_view(DeclanICloudView())", setup)
        self.assertIn('"calendar"', setup)
        panel = (INTEGRATION / "frontend" / "panel.js").read_text()
        self.assertIn("callApi('GET', 'declan_two/icloud')", panel)
        self.assertIn('type="password"', panel)


if __name__ == "__main__":
    unittest.main()
