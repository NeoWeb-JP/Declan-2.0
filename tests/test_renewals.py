"""FUT-89: client domain renewals checked against QuickBooks invoices, with reminders."""
import io
import json
import os
import unittest
from datetime import date, datetime, timedelta, timezone
from email.message import Message
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlparse

from declan.core.execution_results import Outcome
from declan.ha import renewal_rules as rules
from declan.ha import renewal_sources as sources
from declan.ha import renewals

TODAY = date(2026, 12, 10)


def day(offset):
    return (TODAY + timedelta(days=offset)).isoformat()


def domain(name, offset):
    return {"id": abs(hash(name)) % 10000, "name": name, "expiryDate": day(offset) + "T00:00:00+00:00"}


def customer(cid, name, email=""):
    row = {"Id": cid, "DisplayName": name, "Active": True}
    if email:
        row["PrimaryEmailAddr"] = {"Address": email}
    return row


def invoice(number, cid, when, text, *, paid=True, template=None):
    row = {"DocNumber": number, "TxnDate": when, "Balance": 0 if paid else 120.0,
           "CustomerRef": {"value": cid}, "Line": [{"Description": text}]}
    if template:
        row["RecurDataRef"] = {"value": template}
    return row


def recurring(tid, cid, name, next_date, text="Annual hosting", *, yearly=True, active=True):
    return {"Invoice": {"Id": tid, "CustomerRef": {"value": cid}, "Line": [{"Description": text}],
                        "RecurringInfo": {"Name": name, "Active": active, "ScheduleInfo": {
                            "IntervalType": "Yearly" if yearly else "Monthly", "NumInterval": 1,
                            "NextDate": next_date}}}}


# The owner's real situation on 10 Dec 2026, anonymised enough.
DOMAINS = [domain("crowmarsh.co.uk", 45 - 15), domain("gorsecovert.org.uk", 25), domain("ihateyoutoo.co.uk", 28),
           domain("arbroath-walking.football", 300), domain("truemobility.co.uk", 24),
           domain("brucenicholson.co.uk", -33), domain("later.com", 200), domain("hagbourne.org", 20)]
CUSTOMERS = [customer("1", "Crowmarsh Building Supplies"), customer("2", "Gorsecovert scouts"),
             customer("3", "jim@ihateyoutoo.co.uk", "jim@ihateyoutoo.co.uk"),
             customer("4", "Clearwell Mobility"), customer("5", "Bruce Nicholson", "bruce@brucenicholson.co.uk"),
             customer("6", "Hagbourne Pre-school", "office@hagbourne.org")]
INVOICES = [invoice("2640", "1", "2026-02-01", "Annual hosting", template="T1"),
            invoice("2500", "2", "2025-12-20", "gorsecovert.org.uk renewal"),
            invoice("2728", "3", day(-29), "Domain renewal arbroath-walking.football"),
            invoice("2100", "4", "2025-04-01", "truemobility.co.uk hosting"),
            invoice("2657", "4", "2026-04-01", "Annual hosting", template="T4"),
            invoice("2695", "6", "2026-08-01", "Annual hosting and domain", paid=False, template="T6")]
RECURRING = [recurring("T1", "1", "Crowmarsh Building Supplies", "2027-02-01"),
             recurring("T2", "2", "Gorsecovert scouts", day(20), "gorsecovert.org.uk renewal"),
             recurring("T4", "4", "True Mobility Hosting (Clearwell Mobility)", "2027-04-01"),
             recurring("T6", "6", "Hagbourne Pre-school", "2027-08-01")]


def classify(**changes):
    data = {"domains": DOMAINS, "customers": CUSTOMERS, "invoices": INVOICES, "recurring": RECURRING, **changes}
    found = rules.classify(data["domains"], data["customers"], data["invoices"], data["recurring"], today=TODAY,
                           ignore=changes.get("ignore", {"brucenicholson.co.uk"}),
                           corrections=changes.get("corrections"))
    return {row.domain: row for row in found}


class RulesTest(unittest.TestCase):
    def test_owner_cases(self):
        found = classify()
        self.assertEqual(found["crowmarsh.co.uk"].status, rules.RENEW)
        self.assertIn("2640", found["crowmarsh.co.uk"].detail)
        self.assertEqual(found["gorsecovert.org.uk"].status, rules.RECURRING)
        self.assertEqual(found["truemobility.co.uk"].status, rules.RENEW)
        self.assertEqual(found["truemobility.co.uk"].client, "Clearwell Mobility")  # renamed client
        self.assertEqual(found["brucenicholson.co.uk"].status, rules.IGNORED)
        self.assertEqual(found["hagbourne.org"].status, rules.CHASE_PLAN)  # annual invoice unpaid
        self.assertNotIn("later.com", found)
        self.assertNotIn("arbroath-walking.football", found)

    def test_invoice_for_another_domain_does_not_cover_this_one(self):
        found = classify()["ihateyoutoo.co.uk"]
        self.assertEqual(found.status, rules.INVOICE)
        self.assertEqual(found.client, "jim@ihateyoutoo.co.uk")

    def test_recurring_invoice_before_expiry_covers_it(self):
        found = classify(recurring=RECURRING + [recurring("T3", "3", "ihateyoutoo.co.uk", day(21))])
        self.assertEqual(found["ihateyoutoo.co.uk"].status, rules.RECURRING)

    def test_plan_whose_first_invoice_is_after_expiry(self):
        found = classify(recurring=RECURRING + [recurring("T3", "3", "ihateyoutoo.co.uk", "2027-12-31")])
        self.assertEqual(found["ihateyoutoo.co.uk"].status, rules.INVOICE_PLAN)

    def test_invoice_naming_the_domain(self):
        unpaid = classify(invoices=INVOICES + [invoice("2800", "3", day(-5), "ihateyoutoo.co.uk", paid=False)])
        self.assertEqual(unpaid["ihateyoutoo.co.uk"].status, rules.INVOICED)
        self.assertEqual(unpaid["ihateyoutoo.co.uk"].invoice, "2800")
        paid = classify(invoices=INVOICES + [invoice("2800", "3", day(-5), "ihateyoutoo.co.uk")])
        self.assertEqual(paid["ihateyoutoo.co.uk"].status, rules.RENEW_NOW)

    def test_old_invoice_does_not_count_for_this_renewal(self):
        found = classify(invoices=INVOICES + [invoice("1900", "3", day(-400), "ihateyoutoo.co.uk")])
        self.assertEqual(found["ihateyoutoo.co.uk"].status, rules.INVOICE)

    def test_client_by_name_and_correction(self):
        self.assertEqual(classify()["crowmarsh.co.uk"].how, "customer name")
        fixed = classify(corrections={"crowmarsh.co.uk": "2"})["crowmarsh.co.uk"]
        self.assertEqual((fixed.client, fixed.how), ("Gorsecovert scouts", "set in Settings"))

    def test_milestones(self):
        for days, expected in ((31, -1), (30, 30), (20, 30), (14, 14), (8, 14), (7, 7), (1, 7), (0, 0), (-3, 0)):
            self.assertEqual(rules.milestone(days), expected, days)

    def test_invoiced_only_chased_in_the_last_week(self):
        row = rules.Renewal("a.co.uk", day(20), 20, "1", "A", "", rules.INVOICED, "invoice 1")
        self.assertFalse(rules.needs_reminder(row))
        self.assertTrue(rules.needs_reminder(rules.Renewal("a.co.uk", day(5), 5, "1", "A", "", rules.INVOICED, "")))
        self.assertFalse(rules.needs_reminder(rules.Renewal("a.co.uk", day(5), 5, "1", "A", "", rules.RECURRING, "")))

    def test_phone_message_grouped_by_client(self):
        found = classify()
        text = rules.phone_message([found["crowmarsh.co.uk"], found["ihateyoutoo.co.uk"]])
        self.assertEqual(text.count("\n"), 1)
        self.assertIn("Crowmarsh Building Supplies: Renew crowmarsh.co.uk, expires in 30 days", text)
        self.assertIn("Invoice the renewal of ihateyoutoo.co.uk", text)

    def test_spoken(self):
        row = classify()["crowmarsh.co.uk"]
        self.assertEqual(rules.spoken(row, name_domain=False),
                         "Crowmarsh Building Supplies's domain expires in 30 days; renew it, the annual hosting is paid.")
        self.assertIn("crowmarsh dot co dot uk", rules.spoken(row))


class Response(io.BytesIO):
    def __init__(self, body, status=200):
        super().__init__(json.dumps(body).encode())
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class FakeInternet:
    """20i and QuickBooks."""

    def __init__(self, *, domains=DOMAINS, refresh="rotated", fail_20i=False, grant_error=None):
        self.domains, self.refresh, self.fail_20i, self.grant_error = domains, refresh, fail_20i, grant_error
        self.calls = []

    def open(self, request, timeout=None):
        url = request.full_url
        self.calls.append((request.get_method(), url))
        if url.startswith("https://api.20i.com/"):
            if self.fail_20i:
                raise HTTPError(url, 401, "no", Message(), io.BytesIO(b"{}"))
            assert url == "https://api.20i.com/domain"  # nothing else is ever called
            return Response(self.domains)
        if url == sources.TOKEN:
            if self.grant_error:
                raise HTTPError(url, 400, "bad", Message(), io.BytesIO(json.dumps({"error": self.grant_error}).encode()))
            form = parse_qs(request.data.decode())
            self.form = form
            return Response({"access_token": "access", "refresh_token": self.refresh})
        if url.startswith(sources.QBO):
            query = parse_qs(urlparse(url).query)["query"][0]
            entity = query.split(" FROM ")[1].split()[0]
            rows = {"Customer": CUSTOMERS, "Invoice": INVOICES, "RecurringTransaction": RECURRING}[entity]
            return Response({"QueryResponse": {entity: rows}})
        raise AssertionError(url)


class Store(unittest.TestCase):
    def setUp(self):
        self.folder = TemporaryDirectory()
        base = Path(self.folder.name)
        self.patches = [patch.object(renewals, "SETTINGS_PATH", base / "settings.json"),
                        patch.object(renewals, "STATE_PATH", base / "state.json"),
                        patch.object(renewals, "SENT_PATH", base / "sent.sqlite3"),
                        patch.object(sources, "PATH", base / "credentials.json")]
        for item in self.patches:
            item.start()
        self.notified = []

    def tearDown(self):
        for item in self.patches:
            item.stop()
        self.folder.cleanup()

    def configure(self):
        renewals.save({"notify": "notify.mobile_app_jaco", "client_id": "ABCDEFGHIJKLMNOP",
                       "redirect_uri": "https://example.co.uk/declan-quickbooks",
                       "twentyi_key": "key-20i", "client_secret": "secret", "ignore": ["brucenicholson.co.uk"]})
        sources.update_credentials({"refresh_token": "first", "realm_id": "1234"})

    def call(self, connection, path, data=None, *, timeout=8):
        self.notified.append((path, data))
        return {}


class SourcesTest(Store):
    def test_credentials_are_private_and_never_listed(self):
        self.configure()
        if os.name != "nt":
            self.assertEqual(os.stat(sources.PATH).st_mode & 0o777, 0o600)
        listing = json.dumps(renewals.listing())
        for secret in ("key-20i", "secret", "first"):
            self.assertNotIn(f'"{secret}"', listing)
        self.assertEqual(renewals.listing()["configured"], {"twentyi": True, "client_secret": True, "quickbooks": True})

    def test_refresh_token_is_rotated(self):
        self.configure()
        web = FakeInternet()
        token, realm = sources.access_token("ABCDEFGHIJKLMNOP", opener=web)
        self.assertEqual((token, realm), ("access", "1234"))
        self.assertEqual(web.form["refresh_token"], ["first"])
        self.assertEqual(sources.credentials()["refresh_token"], "rotated")

    def test_bad_refresh_token_asks_to_reconnect(self):
        self.configure()
        with self.assertRaises(sources.SourceError) as caught:
            sources.access_token("ABCDEFGHIJKLMNOP", opener=FakeInternet(grant_error="invalid_grant"))
        self.assertTrue(caught.exception.reconnect)

    def test_connect_quickbooks(self):
        self.configure()
        link = renewals.connect()
        query = parse_qs(urlparse(link).query)
        self.assertEqual(query["redirect_uri"], ["https://example.co.uk/declan-quickbooks"])
        self.assertEqual(query["scope"], [sources.SCOPE])
        state = query["state"][0]
        with self.assertRaises(ValueError):
            renewals.finish_connect("https://example.co.uk/declan-quickbooks?code=abc&realmId=99&state=wrong",
                                    opener=FakeInternet())
        web = FakeInternet(refresh="from-code")
        renewals.finish_connect(f"https://example.co.uk/declan-quickbooks?code=abc&realmId=99&state={state}",
                                opener=web)
        self.assertEqual(web.form["grant_type"], ["authorization_code"])
        self.assertEqual(web.form["redirect_uri"], ["https://example.co.uk/declan-quickbooks"])
        saved = sources.credentials()
        self.assertEqual((saved["refresh_token"], saved["realm_id"]), ("from-code", "99"))
        self.assertNotIn("oauth_state", saved)

    def test_callback_needs_code_realm_and_state(self):
        for address in ("https://x.uk/?code=a&state=b", "nonsense", "https://x.uk/?error=access_denied"):
            with self.assertRaises(ValueError):
                sources.parse_callback(address)

    def test_new_client_id_forgets_the_connection(self):
        self.configure()
        renewals.save({"client_id": "ZYXWVUTSRQPONMLK"})
        self.assertFalse(sources.configured()["quickbooks"])
        self.assertTrue(sources.configured()["twentyi"])

    def test_bad_settings(self):
        for bad in ({"notify": "mobile_app"}, {"redirect_uri": "http://x.uk"}, {"ignore": ["not a domain"]},
                    {"twentyi_key": "has space"}, {"surprise": 1}):
            with self.assertRaises(ValueError):
                renewals.save(bad)


class RunTest(Store):
    def run_check(self, web=None, now=datetime(2026, 12, 10, 9, 5, tzinfo=timezone.utc)):
        with patch("declan.ha.ha_reads.call", self.call):
            return renewals.run(("http://ha", {}, None), now=now, opener=web or FakeInternet())

    def test_check_and_remind_once(self):
        self.configure()
        found = {row.domain: row for row in self.run_check()}
        self.assertEqual(found["crowmarsh.co.uk"].status, rules.RENEW)
        self.assertEqual(len(self.notified), 1)
        path, data = self.notified[0]
        self.assertEqual(path, "/api/services/notify/mobile_app_jaco")
        self.assertIn("Crowmarsh Building Supplies: Renew crowmarsh.co.uk", data["message"])
        self.assertNotIn("gorsecovert", data["message"])   # recurring invoice covers it
        self.assertNotIn("brucenicholson", data["message"])  # lapsing
        self.run_check()
        self.assertEqual(len(self.notified), 1)  # same milestone: not again
        self.assertEqual(renewals.listing()["renewals"][0]["label"] != "", True)

    def test_next_milestone_reminds_again(self):
        self.configure()
        self.run_check()
        self.run_check(now=datetime(2026, 12, 27, 9, 5, tzinfo=timezone.utc))
        self.assertEqual(len(self.notified), 2)

    def test_failure_reported_once_never_as_no_invoice(self):
        self.configure()
        self.run_check(FakeInternet(fail_20i=True))
        self.run_check(FakeInternet(fail_20i=True))
        self.assertEqual(len(self.notified), 1)
        self.assertIn("couldn't check the domain renewals", self.notified[0][1]["message"])
        self.assertIn("20i", renewals.listing()["error"])
        self.run_check()
        self.assertEqual(renewals.listing()["error"], "")

    def test_daily_after_nine_and_retry_hourly(self):
        self.configure()
        web = FakeInternet()
        with patch("declan.ha.ha_reads.call", self.call), patch.object(renewals, "announce_today", return_value=""):
            renewals.due(("http://ha", {}, None), now=datetime(2026, 12, 10, 8, 59).astimezone(), opener=web)
            self.assertEqual(web.calls, [])
            renewals.due(("http://ha", {}, None), now=datetime(2026, 12, 10, 9, 1).astimezone(), opener=web)
            count = len(web.calls)
            self.assertGreater(count, 0)
            renewals.due(("http://ha", {}, None), now=datetime(2026, 12, 10, 15, 0).astimezone(), opener=web)
            self.assertEqual(len(web.calls), count)  # once a day

    def test_ignore_by_settings_updates_saved_statuses(self):
        self.configure()
        self.run_check()
        renewals.save({"ignore": ["brucenicholson.co.uk", "ihateyoutoo.co.uk"]})
        rows = {row["domain"]: row for row in renewals.listing()["renewals"]}
        self.assertEqual(rows["ihateyoutoo.co.uk"]["status"], rules.IGNORED)
        renewals.save({"ignore": ["brucenicholson.co.uk"]})
        rows = {row["domain"]: row for row in renewals.listing()["renewals"]}
        self.assertEqual(rows["ihateyoutoo.co.uk"]["status"], rules.INVOICE)

    def test_expiry_day_announced_once_under_calendar_rules(self):
        self.configure()
        row = rules.Renewal("crowmarsh.co.uk", TODAY.isoformat(), 0, "1", "Crowmarsh", "", rules.RENEW, "plan")
        now = datetime(2026, 12, 10, 10, 0, tzinfo=timezone.utc)
        said: list[str] = []
        house = {"guest": "off", "people": 2, "home": 1}

        def announce(connection, text):
            said.append(text)
            return True
        with patch.object(renewals, "_house", lambda connection: house), \
                patch("declan.ha.calendar_announcements.announce", announce), \
                patch("declan.ha.announcement_mute.muted", lambda now: False):
            house["guest"] = "on"
            self.assertEqual(renewals.announce_today(None, [row], now, quiet=False, choose=lambda lines: lines[0]), "")
            house["guest"] = "off"
            self.assertEqual(renewals.announce_today(None, [row], now, quiet=True), "")
            text = renewals.announce_today(None, [row], now, quiet=False, choose=lambda lines: lines[0])
            self.assertIn("Crowmarsh's domain expires today", text)
            self.assertEqual(renewals.announce_today(None, [row], now, quiet=False), "")  # once
            late = rules.Renewal("b.co.uk", TODAY.isoformat(), 0, "2", "B", "", rules.INVOICE, "")
            self.assertEqual(renewals.announce_today(None, [late], datetime(2026, 12, 10, 20, 30, tzinfo=timezone.utc),
                                                     quiet=False), "")
        self.assertEqual(len(said), 1)


class VoiceTest(Store):
    def setUp(self):
        super().setUp()
        self.configure()
        with patch("declan.ha.ha_reads.call", self.call):
            renewals.run(None, now=datetime(2026, 12, 10, 9, 5, tzinfo=timezone.utc), opener=FakeInternet())

    def ask(self, phrase, guest=False):
        return renewals.result(renewals.match(phrase), None, guest=guest)

    def test_matching(self):
        self.assertEqual(renewals.match("Any renewals due?"), ("list", ""))
        self.assertEqual(renewals.match("what domains are expiring"), ("list", ""))
        for phrase in ("What is due for renewal?", "what's due for renewal", "anything due for renewal this month",
                       "what needs renewing"):
            self.assertEqual(renewals.match(phrase), ("list", ""), phrase)
        self.assertEqual(renewals.match("what's due for crowmarsh"), ("client", "crowmarsh"))
        self.assertEqual(renewals.match("ignore bruce nicholson dot co dot uk"),
                         ("ignore", "bruce nicholson dot co dot uk"))
        self.assertEqual(renewals.match("let crowmarsh's domain lapse"), ("ignore", "crowmarsh"))
        self.assertEqual(renewals.match("stop ignoring brucenicholson dot co dot uk"),
                         ("unignore", "brucenicholson dot co dot uk"))
        self.assertIsNone(renewals.match("turn on the kitchen lights"))

    def test_list(self):
        reply = self.ask("any renewals due")
        self.assertEqual(reply.outcome, Outcome.CHAT_ANSWER)
        self.assertIn("domains need you", reply.reply)
        self.assertIn("covered by recurring invoices", reply.reply)

    def test_client(self):
        self.assertIn("renew it, the annual hosting is paid", self.ask("what's due for crowmarsh").reply)
        self.assertIn("you're letting it lapse", self.ask("what's due for bruce nicholson").reply)
        self.assertIsNone(self.ask("what's due for the dentist"))  # not a client: someone else answers

    def test_ignore_and_unignore(self):
        self.assertIsNone(self.ask("ignore that"))
        reply = self.ask("ignore i hate you too dot co dot uk")
        self.assertEqual(reply.outcome, Outcome.CONFIRMED)
        self.assertIn("ihateyoutoo.co.uk", renewals.settings()["ignore"])
        self.ask("stop ignoring ihateyoutoo dot co dot uk")
        self.assertNotIn("ihateyoutoo.co.uk", renewals.settings()["ignore"])

    def test_not_for_guests(self):
        self.assertEqual(self.ask("any renewals due", guest=True).outcome, Outcome.REJECTED)


if __name__ == "__main__":
    unittest.main()


class SettingsRouteTest(Store):
    """The Settings route (NeoWeb section) and the Home Assistant proxy's checks."""

    def test_backend_route(self):
        from declan.voice import settings_voice_post

        class Handler:
            path = "/api/settings/household"

            def __init__(self):
                self.sent = []

            def send_json(self, status, payload):
                self.sent.append((status, payload))

        names = ("spotify_save", "ai_replace_key", "ai_save", "ai_configured", "music", "spotify_playlists",
                 "playlist_handler", "opener_factory", "preview", "apply")
        handler = Handler()
        settings_voice_post.dispatch(handler, {"save_renewals": {"notify": "notify.mobile_app_jaco",
                                                                 "twentyi_key": "key-20i"}}, **dict.fromkeys(names))
        status, payload = handler.sent[-1]
        self.assertEqual(status, 200)
        self.assertEqual(payload["renewals"]["settings"]["notify"], "notify.mobile_app_jaco")
        self.assertNotIn("key-20i", json.dumps(payload))
        settings_voice_post.dispatch(handler, {"save_renewals": {"notify": "nope"}}, **dict.fromkeys(names))
        self.assertEqual(handler.sent[-1][0], 400)
        settings_voice_post.dispatch(handler, {"renewals_connect": True}, **dict.fromkeys(names))
        self.assertEqual(handler.sent[-1][0], 400)  # client ID, secret and redirect needed first
        self.assertIn("Client ID", handler.sent[-1][1]["error"])

    def test_proxy_checks(self):
        from tests.test_household_settings import load_view
        view, _ = load_view()
        good = ({"save_renewals": {"enabled": True, "notify": "notify.x", "ignore": ["a.co.uk"]}},
                {"renewals_connect": True}, {"renewals_check": True},
                {"renewals_callback": "https://x.uk/?code=1&state=2&realmId=3"},
                {"renewals_client": {"domain": "a.co.uk", "customer_id": "12"}},
                {"renewals_client": {"domain": "a.co.uk", "customer_id": ""}})
        for body in good:
            self.assertTrue(view.valid_renewals_change(body), body)
        bad: tuple[dict, ...] = ({"save_renewals": {"refresh_token": "x"}}, {"save_renewals": {"enabled": "yes"}},
               {"renewals_connect": True, "renewals_check": True}, {"renewals_callback": ""},
               {"renewals_client": {"domain": "a.co.uk", "customer_id": "DROP"}}, {"renewals_check": 1})
        for body in bad:
            self.assertFalse(view.valid_renewals_change(body), body)
        self.configure()
        with patch("declan.ha.ha_reads.call", self.call):
            renewals.run(None, now=datetime(2026, 12, 10, 9, 5, tzinfo=timezone.utc), opener=FakeInternet())
        listing = renewals.listing()
        self.assertTrue(view.valid_renewals(listing))
        self.assertTrue(view.valid_renewals(None))
        self.assertFalse(view.valid_renewals({**listing, "renewals": [{"domain": 1}]}))


class ImportTest(Store):
    """scripts/renewals_import.py: the probe's env file into Declan's settings."""

    def test_import(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("renewals_import", Path("scripts/renewals_import.py"))
        assert spec and spec.loader
        tool = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(tool)
        env = Path(self.folder.name) / "probe.env"
        env.write_text("TWENTYI_API_KEY=key-20i\nQBO_CLIENT_ID=ABCDEFGHIJKLMNOP\nQBO_CLIENT_SECRET=secret\n"
                       "QBO_REFRESH_TOKEN=AB11refresh\nQBO_REALM_ID=1234\nQBO_ACCESS_TOKEN=ignored\n"
                       "IGNORE_DOMAINS=brucenicholson.co.uk\n", encoding="utf-8")
        with patch("builtins.print") as said:
            self.assertEqual(tool.main(["x", str(env)]), 0)
        printed = " ".join(str(call.args[0]) for call in said.call_args_list)
        self.assertNotIn("key-20i", printed)
        self.assertIn("QuickBooks connection", printed)
        self.assertIn("set your phone", printed)
        self.assertEqual(sources.configured(), {"twentyi": True, "client_secret": True, "quickbooks": True})
        self.assertEqual(sources.credentials()["refresh_token"], "AB11refresh")
        self.assertEqual(renewals.settings()["client_id"], "ABCDEFGHIJKLMNOP")
        self.assertEqual(renewals.settings()["ignore"], ["brucenicholson.co.uk"])
        env.write_text("QBO_REALM_ID=abc\nQBO_REFRESH_TOKEN=x\n", encoding="utf-8")
        with patch("builtins.print"):
            self.assertEqual(tool.main(["x", str(env)]), 1)
