"""Domain renewals and invoice check (FUT-89, #834).

Every client domain in the owner's 20i reseller account is checked against
QuickBooks once a day, so none expires without being invoiced, paid and
renewed. The rules are in ``declan.ha.renewal_rules``; 20i and QuickBooks are
in ``declan.ha.renewal_sources``. Read-only: Declan never renews, invoices or
charges anything.

- Daily, after 09:00: fetch, match each domain due in the next 30 days (or
  expired up to 45 days ago) to its client and invoice, and save the result.
- Reminders at 30, 14 and 7 days before expiry and on expiry day, to the
  owner's phone only (one notification, grouped by client). "Invoiced,
  awaiting payment" only from 7 days. Recurring invoices that go out before the
  expiry, and domains on the lapse list, need nothing. A reminder missed while
  Declan was down is sent at the next check, once.
- On expiry day also said on the satellites, following the calendar
  announcement rules: not in Guest mode, not while nobody's home, not in quiet
  hours, not while announcements are muted. Retried until 20:00, then dropped.
- 20i or QuickBooks not answering: one phone message saying so, never "no
  invoice"; tried again every hour.
- By voice: "any renewals due?", "what's due for Crowmarsh?", "ignore
  brucenicholson dot co dot uk", "stop ignoring …". Not for guests.
- Settings -> NeoWeb -> Domain renewals: switch, phone, 20i key, Connect
  QuickBooks, lapse list, client corrections, check now.
"""
from __future__ import annotations

import json
import logging
import os
import re
import secrets
import sqlite3
import threading
from contextlib import closing
from datetime import date, datetime, time as day_time
from pathlib import Path
from typing import Any

from declan.core.execution_results import ExecutionResult, Outcome
from declan.ha import renewal_rules as rules
from declan.ha import renewal_sources as sources

LOGGER = logging.getLogger(__name__)

DATA = Path(__file__).resolve().parents[2] / ".data"
SETTINGS_PATH = DATA / "renewals-settings.json"
STATE_PATH = DATA / "renewals-state.json"
SENT_PATH = DATA / "renewals.sqlite3"
CHECK_AT = day_time(9)
ANNOUNCE_UNTIL = day_time(20)
RETRY_SECONDS = 3600
ANNOUNCE_RETRY = 15 * 60
KEEP_DAYS = 120
MAX_SPOKEN = 4
DEFAULTS: dict[str, Any] = {"enabled": True, "notify": "", "client_id": "", "redirect_uri": "",
                            "ignore": [], "corrections": {}}
_NOTIFY = re.compile(r"notify\.[a-z0-9_]{1,80}")
_CLIENT_ID = re.compile(r"[A-Za-z0-9]{10,100}")
_DOMAIN = re.compile(r"(?=.{4,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")
_CUSTOMER = re.compile(r"\d{1,20}")
_FILE_LOCK = threading.Lock()
_CHECK_LOCK = threading.Lock()

LINES = ("Domain alert.", "Business first, boet.", "Don't shoot the messenger.", "Money matters.")
TOPIC = "a short heads-up that a client's web domain expires today (the details are said straight after)"


# ---------- settings ----------

def _load(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError, OSError):
        return {}
    return data if isinstance(data, dict) else {}


def _write(path: Path, data: dict[str, Any]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(data, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def _valid(key: str, value: Any) -> bool:
    if key == "enabled":
        return type(value) is bool
    if key == "notify":
        return isinstance(value, str) and (value == "" or bool(_NOTIFY.fullmatch(value)))
    if key == "client_id":
        return isinstance(value, str) and (value == "" or bool(_CLIENT_ID.fullmatch(value)))
    if key == "redirect_uri":
        return isinstance(value, str) and (value == "" or (value.startswith("https://") and len(value) <= 300
                                                           and not re.search(r"[\s\"'<>?#]", value)))
    if key == "ignore":
        return isinstance(value, list) and len(value) <= 200 and all(
            isinstance(item, str) and _DOMAIN.fullmatch(item) for item in value)
    if key == "corrections":
        return isinstance(value, dict) and len(value) <= 500 and all(
            isinstance(k, str) and _DOMAIN.fullmatch(k) and isinstance(v, str) and _CUSTOMER.fullmatch(v)
            for k, v in value.items())
    return False


def settings(path: Path | None = None) -> dict[str, Any]:
    saved = _load(SETTINGS_PATH if path is None else path)
    return {key: saved[key] if key in saved and _valid(key, saved[key]) else default
            for key, default in DEFAULTS.items()}


def _save_settings(changes: dict[str, Any], path: Path | None = None) -> dict[str, Any]:
    path = Path(SETTINGS_PATH if path is None else path)
    with _FILE_LOCK:
        current = settings(path)
        current.update(changes)
        _write(path, current)
    return current


def state(path: Path | None = None) -> dict[str, Any]:
    return _load(STATE_PATH if path is None else path)


def _save_state(data: dict[str, Any], path: Path | None = None) -> None:
    with _FILE_LOCK:
        _write(Path(STATE_PATH if path is None else path), data)


def listing() -> dict[str, Any]:
    """What Settings shows. Never any secret."""
    current, saved = settings(), state()
    rows = [row for row in saved.get("renewals") or [] if isinstance(row, dict)]
    return {
        "settings": current,
        "configured": sources.configured(),
        "checked_at": saved.get("checked_at") if isinstance(saved.get("checked_at"), (int, float)) else None,
        "error": saved.get("error") if isinstance(saved.get("error"), str) else "",
        "reconnect": saved.get("reconnect") is True,
        "renewals": [{**row, "label": rules.LABELS.get(str(row.get("status")), "")} for row in rows],
        "customers": [row for row in saved.get("customers") or [] if isinstance(row, dict)][:500],
    }


def save(payload: Any) -> dict[str, Any]:
    """Settings -> NeoWeb -> Domain renewals. Secrets are write-only; empty keeps the saved one."""
    if not isinstance(payload, dict) or not payload:
        raise ValueError("Send domain renewal settings.")
    payload = dict(payload)
    secret_changes: dict[str, str | None] = {}
    for key, name in (("twentyi_key", "twentyi_key"), ("client_secret", "client_secret")):
        if key in payload:
            value = payload.pop(key)
            if not isinstance(value, str) or len(value) > 300 or re.search(r"\s", value.strip()):
                raise ValueError("Keys are a single line with no spaces.")
            if value.strip():
                secret_changes[name] = value.strip()
    if "ignore" in payload and isinstance(payload["ignore"], list):
        payload["ignore"] = sorted({rules.domain_of(item) for item in payload["ignore"] if isinstance(item, str)
                                    and item.strip()})
    if "client_id" in payload and isinstance(payload["client_id"], str):
        payload["client_id"] = payload["client_id"].strip()
    if not set(payload) <= set(DEFAULTS) - {"corrections"} or not all(_valid(k, v) for k, v in payload.items()):
        raise ValueError("Use notify.something for the phone, the QuickBooks Client ID from your Intuit app, an "
                         "https:// address for the redirect, and domain names like example.co.uk for the lapse list.")
    if "client_id" in payload and payload["client_id"] != settings()["client_id"]:
        secret_changes.update({"refresh_token": None, "realm_id": None})  # a different app needs connecting again
    if secret_changes:
        sources.update_credentials(secret_changes)
    if payload:
        _save_settings(payload)
    _refresh_statuses()
    return listing()


def set_client(domain: Any, customer_id: Any) -> dict[str, Any]:
    """Correct which QuickBooks customer a domain belongs to; an empty customer clears the correction."""
    domain = rules.domain_of(domain) if isinstance(domain, str) else ""
    if not _DOMAIN.fullmatch(domain) or not isinstance(customer_id, str) or (
            customer_id and not _CUSTOMER.fullmatch(customer_id)):
        raise ValueError("Pick a domain and a client.")
    corrections = dict(settings()["corrections"])
    if customer_id:
        corrections[domain] = customer_id
    else:
        corrections.pop(domain, None)
    _save_settings({"corrections": corrections})
    return listing()


def connect() -> str:
    """Intuit's sign-in link for "Connect QuickBooks"."""
    current, secret = settings(), sources.credentials()
    if not current["client_id"] or not secret.get("client_secret") or not current["redirect_uri"]:
        raise ValueError("Save the QuickBooks Client ID, Client secret and redirect address first.")
    state_token = sources.new_state()
    sources.update_credentials({"oauth_state": state_token})
    return sources.authorize_url(current["client_id"], current["redirect_uri"], state_token)


def finish_connect(address: Any, *, opener=None) -> dict[str, Any]:
    """The address Intuit sent the browser to, pasted back: swap its code for tokens."""
    code, realm, state_token = sources.parse_callback(address)
    current, secret = settings(), sources.credentials()
    expected = secret.get("oauth_state") or ""
    if not expected or not secrets.compare_digest(expected, state_token):
        raise ValueError("That sign-in is out of date. Click Connect QuickBooks again.")
    try:
        tokens = sources.exchange_code(current["client_id"], secret.get("client_secret", ""), code,
                                       current["redirect_uri"], opener=opener)
    except sources.SourceError as error:
        raise ValueError(f"QuickBooks didn't accept that: {error}") from None
    if not isinstance(tokens.get("refresh_token"), str):
        raise ValueError("QuickBooks didn't send a refresh token.")
    sources.update_credentials({"refresh_token": tokens["refresh_token"], "realm_id": realm, "oauth_state": None})
    saved = state()
    if saved.get("reconnect"):
        saved.update({"reconnect": False, "error": "", "failing_since": None})
        _save_state(saved)
    return listing()


# ---------- checking ----------

def _ignore() -> set[str]:
    return set(settings()["ignore"])


def check(*, today: date | None = None, opener=None) -> list[rules.Renewal]:
    """Fetch from 20i and QuickBooks, classify, save. Raises SourceError."""
    today = today or datetime.now().astimezone().date()
    current, secret = settings(), sources.credentials()
    if not secret.get("twentyi_key"):
        raise sources.SourceError("the 20i API key isn't set")
    domains = sources.twentyi_domains(secret["twentyi_key"], opener=opener)
    books = sources.quickbooks(current["client_id"], today=today, opener=opener)
    found = rules.classify(domains, books["customers"], books["invoices"], books["recurring"], today=today,
                           ignore=set(current["ignore"]), corrections=current["corrections"])
    customers = sorted(({"id": str(c.get("Id")), "name": str(c.get("DisplayName") or c.get("CompanyName") or "")}
                        for c in books["customers"] if isinstance(c, dict) and c.get("Id") is not None
                        and c.get("Active") is not False), key=lambda row: row["name"].lower())
    saved = state()
    saved.update({"checked_at": datetime.now().timestamp(), "day": today.isoformat(),
                  "renewals": [item.to_dict() for item in found], "customers": customers,
                  "error": "", "reconnect": False, "failing_since": None})
    _save_state(saved)
    return found


def _refresh_statuses() -> None:
    """After the lapse list changes, mark the saved renewals to match (no network)."""
    saved = state()
    rows = saved.get("renewals")
    if not isinstance(rows, list):
        return
    ignore = _ignore()
    changed = False
    for row in rows:
        if not isinstance(row, dict):
            continue
        if row.get("domain") in ignore and row.get("status") != rules.IGNORED:
            row.update({"was": row.get("status"), "was_detail": row.get("detail"),
                        "status": rules.IGNORED, "detail": "on the lapse list"})
            changed = True
        elif row.get("domain") not in ignore and row.get("status") == rules.IGNORED and row.get("was"):
            row.update({"status": row.pop("was"), "detail": row.pop("was_detail", "")})
            changed = True
    if changed:
        _save_state(saved)


def _renewals(saved: dict[str, Any]) -> list[rules.Renewal]:
    found = []
    for row in saved.get("renewals") or []:
        if not isinstance(row, dict):
            continue
        try:
            found.append(rules.Renewal(**{key: row[key] for key in rules.Renewal.__dataclass_fields__}))
        except (KeyError, TypeError):
            continue
    return found


def _connect_db(path: Path | None = None) -> sqlite3.Connection:
    path = Path(SENT_PATH if path is None else path)
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=5)
    db.execute("CREATE TABLE IF NOT EXISTS sent (key TEXT PRIMARY KEY, at REAL NOT NULL)")
    return db


def _key(kind: str, renewal: rules.Renewal) -> str:
    return f"{kind}|{renewal.domain}|{renewal.expiry}|{rules.milestone(renewal.days)}|{renewal.status}"


def notify(connection, message: str, *, title: str = "Domain renewals") -> bool:
    service = settings()["notify"]
    if not service or connection is None:
        return False
    from declan.ha import ha_reads
    try:
        ha_reads.call(connection, f"/api/services/notify/{service.removeprefix('notify.')}",
                      {"title": title, "message": message[:3500]}, timeout=15)
    except (OSError, ValueError, TypeError, TimeoutError):
        LOGGER.warning("Domain renewal reminder could not be sent to %s", service)
        return False
    return True


def remind(connection, renewals: list[rules.Renewal], *, path: Path | None = None) -> list[rules.Renewal]:
    """Send the phone reminder for every renewal at a new milestone. Returns those sent."""
    due = [item for item in renewals if rules.needs_reminder(item)]
    with closing(_connect_db(path)) as db, db:
        db.execute("DELETE FROM sent WHERE at < ?", (datetime.now().timestamp() - KEEP_DAYS * 86400,))
        fresh = [item for item in due if db.execute("SELECT 1 FROM sent WHERE key = ?",
                                                    (_key("phone", item),)).fetchone() is None]
    if not fresh or not notify(connection, rules.phone_message(fresh)):
        return []
    with closing(_connect_db(path)) as db, db:
        db.executemany("INSERT OR IGNORE INTO sent VALUES (?, ?)",
                       [(_key("phone", item), datetime.now().timestamp()) for item in fresh])
    LOGGER.info("Domain renewal reminder sent for %d domain(s)", len(fresh))
    return fresh


def _pick() -> str:
    try:
        from declan.turn import line_freshness
        return line_freshness.pick("renewals:today", LINES, topic=TOPIC)
    except Exception:  # noqa: BLE001 - a line store problem must never stop the reminder
        return secrets.choice(LINES)


def _house(connection) -> Any:
    from declan.ha import calendar_announcements, ha_reads, household_entities
    try:
        guest_entity = household_entities.guest_mode()
    except ValueError:
        guest_entity = "input_boolean.guest_mode"
    return ha_reads.template(connection, calendar_announcements._HOUSE.replace("GUEST", json.dumps(guest_entity)),
                             timeout=5)


def announce_today(connection, renewals: list[rules.Renewal], now: datetime, *, quiet: bool | None = None,
                   path: Path | None = None, choose=None) -> str:
    """Expiry day: say it on the satellites, once, between 07:00 and 20:00, under the calendar rules."""
    from declan.ha import calendar_announcements
    today = [item for item in renewals if item.days == 0 and rules.needs_reminder(item)]
    if not today or now.time() >= ANNOUNCE_UNTIL:
        return ""
    with closing(_connect_db(path)) as db:
        fresh = [item for item in today if db.execute("SELECT 1 FROM sent WHERE key = ?",
                                                      (_key("say", item),)).fetchone() is None]
    if not fresh:
        return ""
    if quiet is None:
        from declan.turn import personality_policy
        quiet = personality_policy.quiet_hours(now)
    try:
        house = _house(connection)
    except (OSError, ValueError, TypeError, TimeoutError):
        return ""
    from declan.ha import announcement_mute
    if quiet or calendar_announcements.suspended(house) or announcement_mute.muted(now):
        return ""  # tried again later today
    several = len({item.client for item in fresh}) < len(fresh)
    line = choose(LINES) if choose is not None else _pick()
    text = line + " " + " ".join(rules.spoken(item, name_domain=several or not item.client) for item in fresh)
    from declan.ha import household_language
    text = household_language.render(text)
    if not calendar_announcements.announce(connection, text):
        return ""
    with closing(_connect_db(path)) as db, db:
        db.executemany("INSERT OR IGNORE INTO sent VALUES (?, ?)",
                       [(_key("say", item), now.timestamp()) for item in fresh])
    return text


def run(connection, *, now: datetime | None = None, opener=None) -> list[rules.Renewal]:
    """One check plus phone reminders. A failure is reported once, then quiet until it works again."""
    now = now or datetime.now().astimezone()
    with _CHECK_LOCK:
        saved = state()
        try:
            found = check(today=now.date(), opener=opener)
        except sources.SourceError as error:
            first = not saved.get("failing_since")
            saved.update({"error": str(error), "reconnect": error.reconnect, "attempted_at": now.timestamp(),
                          "failing_since": saved.get("failing_since") or now.timestamp()})
            _save_state(saved)
            LOGGER.warning("Domain renewals could not be checked: %s", error)
            if first:
                fix = " Reconnect QuickBooks in Declan's Settings." if error.reconnect else ""
                notify(connection, f"I couldn't check the domain renewals: {error}.{fix}")
            return []
        except (OSError, ValueError) as error:
            saved.update({"error": f"couldn't save the check: {error}", "attempted_at": now.timestamp()})
            _save_state(saved)
            return []
        remind(connection, found)
        return found


def enabled() -> bool:
    current, have = settings(), sources.configured()
    return current["enabled"] is True and have["twentyi"] and have["quickbooks"]


def due(connection, *, now: datetime | None = None, opener=None) -> None:
    """Called about once a minute: the daily check after 09:00, and expiry-day announcements."""
    if connection is None or not enabled():
        return
    now = now or datetime.now().astimezone()
    if now.time() < CHECK_AT:
        return
    saved = state()
    if saved.get("day") != now.date().isoformat():
        last = saved.get("attempted_at")
        if isinstance(last, (int, float)) and now.timestamp() - last < RETRY_SECONDS:
            return
        saved["attempted_at"] = now.timestamp()
        _save_state(saved)
        run(connection, now=now, opener=opener)
        saved = state()
    last_try = saved.get("announce_tried")
    if isinstance(last_try, (int, float)) and now.timestamp() - last_try < ANNOUNCE_RETRY:
        return
    renewals = _renewals(saved)
    if any(item.days == 0 for item in renewals):
        saved["announce_tried"] = now.timestamp()
        _save_state(saved)
        announce_today(connection, renewals, now)


def check_soon(connection) -> None:
    """Settings -> Check now: run in the background (QuickBooks can take a few seconds)."""
    threading.Thread(target=run, args=(connection,), name="renewals-check", daemon=True).start()


# ---------- voice ----------

_LIST = re.compile(
    r"(?:are there |have i got |do i have )?(?:any|what|which)(?: domain)? renewals(?: are)?(?: due| coming up| this month)?"
    r"|(?:any|what|which) domains? (?:are |is )?(?:due|expiring|up for renewal)(?: soon| this month)?"
    r"|(?:domain|client) renewals|what renewals do i have"
    r"|(?:what(?:'s| is| are)|is (?:there )?anything|anything|what's) (?:due|coming up) for renewal(?: soon| this month)?"
    r"|what needs renewing(?: soon| this month)?")
_CLIENT = re.compile(r"(?:what(?:'s| is) due|what needs renewing|any renewals?) for (?P<who>.+)"
                     r"|when (?:does|is) (?P<who2>.+?)(?:'s)? domain (?:due|expiring|up for renewal|expire)")
_IGNORE = re.compile(r"(?:ignore|stop reminding me about) (?P<what>.+?)(?:'s)?(?: domain)?(?: renewal)?"
                     r"|let (?P<what2>.+?)(?:'s)?(?: domain)? lapse")
_UNIGNORE = re.compile(r"(?:stop ignoring|don't ignore|do not ignore|unignore) (?P<what>.+?)(?:'s)?(?: domain)?(?: renewal)?")


def match(phrase: str):
    text = " ".join(str(phrase or "").lower().replace("?", "").replace("!", "").split()).rstrip(".")
    if _LIST.fullmatch(text):
        return ("list", "")
    for kind, pattern in (("unignore", _UNIGNORE), ("ignore", _IGNORE), ("client", _CLIENT)):
        found = pattern.fullmatch(text)
        if found:
            target = next(value for value in found.groupdict().values() if value)
            return (kind, target.strip())
    return None


def _spoken_target(text: str) -> tuple[str, str]:
    """("brucenicholson.co.uk", "brucenicholson") from "bruce nicholson dot co dot uk"."""
    text = text.lower().strip().removeprefix("the ")
    domain = re.sub(r"\s+", "", re.sub(r"\s+dot\s+", ".", text))
    return domain, rules.norm(text)


def _find(target: str, rows: list[rules.Renewal], customers: list[dict[str, Any]]) -> tuple[list[rules.Renewal], str]:
    """Renewals for a spoken client name or domain, and the client's name if one matched."""
    domain, flat = _spoken_target(target)
    if len(flat) < 3:
        return [], ""
    hits = [row for row in rows if row.domain == domain or rules.norm(row.domain) == flat
            or rules.norm(row.domain.split(".")[0]) == flat]
    if hits:
        return hits, hits[0].client
    hits = [row for row in rows if row.client and (flat in rules.norm(row.client) or rules.norm(row.client) in flat)]
    if hits:
        return hits, hits[0].client
    for customer in customers:
        name = str(customer.get("name") or "")
        if len(rules.norm(name)) >= 3 and (flat in rules.norm(name) or rules.norm(name) in flat):
            return [], name
    return [], ""


def _summary(rows: list[rules.Renewal]) -> str:
    action = [row for row in rows if row.status not in {rules.RECURRING, rules.IGNORED}]
    covered = [row for row in rows if row.status == rules.RECURRING]
    if not action and not covered:
        return "No client domains are due in the next 30 days."
    parts = []
    if action:
        count = len(action)
        parts.append(f"{count} domain{'s need' if count != 1 else ' needs'} you.")
        several = {row.client for row in action}
        parts.extend(rules.spoken(row, name_domain=len(several) < len(action) or not row.client)
                     for row in action[:MAX_SPOKEN])
        if count > MAX_SPOKEN:
            parts.append(f"And {count - MAX_SPOKEN} more in Settings.")
    else:
        parts.append("Nothing needs you.")
    if covered:
        parts.append(f"{len(covered)} more {'are' if len(covered) != 1 else 'is'} covered by recurring invoices.")
    return " ".join(parts)


def result(request, connection, *, guest: bool):
    if request is None:
        return None
    kind, target = request
    saved = state()
    rows = _renewals(saved)
    customers = [row for row in saved.get("customers") or [] if isinstance(row, dict)]
    if kind in {"client", "ignore", "unignore"}:
        hits, client = _find(target, rows, customers)
        domain, _ = _spoken_target(target)
        direct = domain if _DOMAIN.fullmatch(domain) else ""
        if not hits and not client and not direct:
            return None  # not a client or domain: let the rest of Declan answer
    if guest:
        return ExecutionResult("That's business, not guest business.", Outcome.REJECTED)
    if not saved.get("checked_at"):
        return ExecutionResult("I haven't checked the domain renewals yet. Set them up in Settings, under NeoWeb.",
                               Outcome.NOT_CONFIGURED)
    stale = saved.get("error") and saved.get("day") != datetime.now().astimezone().date().isoformat()
    note = " That's from the last check; today's didn't work." if stale else ""
    if kind == "list":
        return ExecutionResult(_summary(rows) + note, Outcome.CHAT_ANSWER)
    if kind == "client":
        if not hits:
            return ExecutionResult(f"Nothing's due for {client or rules.spoken_domain(direct)} in the next 30 days.",
                                   Outcome.CHAT_ANSWER)
        return ExecutionResult(" ".join(rules.spoken(row) for row in hits) + note, Outcome.CHAT_ANSWER)
    domains = [row.domain for row in hits] or ([direct] if direct else [])
    if not domains:
        return ExecutionResult(f"Which of {client}'s domains? Say it like example dot co dot uk.", Outcome.UNRESOLVED)
    ignore = set(settings()["ignore"])
    ignore = ignore | set(domains) if kind == "ignore" else ignore - set(domains)
    try:
        save({"ignore": sorted(ignore)})
    except (ValueError, OSError):
        return ExecutionResult("I couldn't save that.", Outcome.FAILED)
    names = " and ".join(rules.spoken_domain(domain) for domain in domains)
    if kind == "ignore":
        return ExecutionResult(f"Done. I'll leave {names} to lapse and stop nagging.", Outcome.CONFIRMED)
    return ExecutionResult(f"Done. I'll remind you about {names} again.", Outcome.CONFIRMED)
