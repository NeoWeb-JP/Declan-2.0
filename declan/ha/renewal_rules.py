"""Which client domains need something doing before they expire (FUT-89, #834).

Pure rules, no network: 20i domains plus QuickBooks customers, invoices and
recurring invoices in, one ``Renewal`` per domain due out. ``declan.ha.renewals``
fetches the data, keeps the settings and does the reminding.

A domain is matched to a client, in order:

1. a correction saved in Settings;
2. an invoice line that names the domain;
3. the customer's email address or website on the domain;
4. a customer name that looks like the domain ("Crowmarsh Building Supplies"
   for crowmarshbuildingsupplies.co.uk).

Then, first rule that fits:

- on the lapse list: ignored;
- an invoice from the last 90 days before expiry names the domain: paid means
  "renew it now", unpaid means "invoiced, awaiting payment";
- a recurring invoice for it goes out before the expiry date: nothing to do;
- the client has a yearly recurring hosting invoice (the hosting includes the
  domain, whatever date it's invoiced on): this year's invoice paid means
  "renew the domain", unpaid means "chase it", none yet and the first one only
  after the expiry means "invoice this renewal";
- a hosting invoice for the same client from the last 90 days that names none
  of the client's other domains: treated like an invoice naming the domain;
- otherwise: no invoice.

An invoice that names another of the client's domains never covers this one.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from datetime import date, timedelta
from typing import Any

AHEAD = 30            # days before expiry when reminders start
OVERDUE = 45          # days after expiry still reported
INVOICE_WINDOW = 90   # an invoice this long before expiry counts for this renewal
PLAN_LOOKBACK = 400   # "this year's" annual invoice
MILESTONES = (30, 14, 7, 0)
HOSTING_WORDS = ("hosting", "domain", "renewal", "ssl", "email", "website")

# Statuses
RENEW = "renew"                # covered by a paid annual plan
CHASE_PLAN = "chase_plan"      # annual plan invoice unpaid
INVOICE_PLAN = "invoice_plan"  # annual plan's first invoice is after the expiry
RECURRING = "recurring"        # a recurring invoice goes out before the expiry
INVOICED = "invoiced"          # invoiced, awaiting payment
RENEW_NOW = "renew_now"        # invoice paid, domain not renewed yet
INVOICE = "invoice"            # nothing found
IGNORED = "ignored"            # being left to lapse

LABELS = {RENEW: "Renew (annual plan paid)", CHASE_PLAN: "Chase annual invoice",
          INVOICE_PLAN: "Invoice this renewal", RECURRING: "Recurring invoice due",
          INVOICED: "Invoiced, awaiting payment", RENEW_NOW: "Paid: renew now",
          INVOICE: "No invoice", IGNORED: "Ignored"}


@dataclass(frozen=True)
class Renewal:
    domain: str
    expiry: str          # YYYY-MM-DD
    days: int            # days until expiry; negative once expired
    customer_id: str
    client: str
    how: str             # how the client was matched
    status: str
    detail: str          # invoice number, plan name, dates
    invoice: str = ""    # invoice number, when there is one

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def domain_of(text: str) -> str:
    text = str(text or "").strip().lower()
    text = re.sub(r"^[a-z]+://", "", text).split("/")[0].split("?")[0]
    return text.removeprefix("www.")


def norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(text or "").lower())


def parse_date(value: Any) -> date | None:
    if isinstance(value, str) and re.match(r"\d{4}-\d{2}-\d{2}", value):
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            return None
    return None


def invoice_text(inv: dict[str, Any]) -> str:
    parts = [str(inv.get("PrivateNote") or ""), str((inv.get("CustomerMemo") or {}).get("value") or "")]
    for line in inv.get("Line") or []:
        if not isinstance(line, dict):
            continue
        parts.append(str(line.get("Description") or ""))
        parts.append(str(((line.get("SalesItemLineDetail") or {}).get("ItemRef") or {}).get("name") or ""))
    return " ".join(parts).lower()


def recurring_templates(rows: list[Any]) -> list[dict[str, Any]]:
    """The invoice templates inside QuickBooks RecurringTransaction rows."""
    found: list[dict[str, Any]] = []
    for row in rows or []:
        if isinstance(row, dict):
            found.extend(value for value in row.values() if isinstance(value, dict) and "RecurringInfo" in value)
    return found


def _customer_ref(obj: dict[str, Any]) -> str:
    return str((obj.get("CustomerRef") or {}).get("value") or "")


def _paid(inv: dict[str, Any]) -> bool:
    try:
        return float(inv.get("Balance") or 0) == 0
    except (TypeError, ValueError):
        return False


def _yearly(info: dict[str, Any]) -> bool:
    schedule = info.get("ScheduleInfo") or {}
    kind = str(schedule.get("IntervalType") or "").lower()
    try:
        every = int(schedule.get("NumInterval") or 1)
    except (TypeError, ValueError):
        every = 1
    return kind == "yearly" or (kind == "monthly" and every == 12)


def _long_date(day: date) -> str:
    return f"{day.day} {day:%b %Y}"


def classify(domains: list[dict[str, Any]], customers: list[dict[str, Any]], invoices: list[dict[str, Any]],
             recurring: list[Any], *, today: date, ignore: set[str] | frozenset[str] = frozenset(),
             corrections: dict[str, str] | None = None) -> list[Renewal]:
    """One Renewal for each domain expiring in the next AHEAD days or expired up to OVERDUE days ago."""
    corrections = corrections or {}
    people = {str(c.get("Id")): c for c in customers if isinstance(c, dict) and c.get("Id") is not None}
    texts = [(inv, invoice_text(inv)) for inv in invoices if isinstance(inv, dict)]
    templates = [(tpl, invoice_text(tpl)) for tpl in recurring_templates(recurring)]
    all_domains = {domain_of(str(d.get("name"))) for d in domains if isinstance(d, dict) and d.get("name")}

    def name_of(cid: str) -> str:
        person = people.get(cid) or {}
        return str(person.get("DisplayName") or person.get("CompanyName") or "")

    def client_for(domain: str) -> tuple[str, str]:
        fixed = corrections.get(domain)
        if fixed and fixed in people:
            return fixed, "set in Settings"
        for inv, text in sorted(texts, key=lambda pair: str(pair[0].get("TxnDate")), reverse=True):
            if domain in text and _customer_ref(inv):
                return _customer_ref(inv), "invoice names the domain"
        for cid, person in people.items():
            web = domain_of((person.get("WebAddr") or {}).get("URI") or "")
            mail = str((person.get("PrimaryEmailAddr") or {}).get("Address") or "").lower()
            if domain == web or mail.endswith("@" + domain):
                return cid, "customer email or website"
        label = norm(domain.split(".")[0])
        if len(label) >= 4:
            for cid, person in people.items():
                for field in ("CompanyName", "DisplayName"):
                    name = norm(person.get(field) or "")
                    if len(name) >= 4 and (label in name or name in label):
                        return cid, "customer name"
        return "", "no client found"

    found: list[Renewal] = []
    for row in domains:
        if not isinstance(row, dict):
            continue
        domain = domain_of(str(row.get("name") or ""))
        expiry = parse_date(row.get("expiryDate") or row.get("expiry"))
        if not domain or expiry is None:
            continue
        days = (expiry - today).days
        if not -OVERDUE <= days <= AHEAD:
            continue
        others = all_domains - {domain}
        cid, how = client_for(domain)

        def names_other(text: str, _others: set[str] = others) -> bool:
            return any(other in text for other in _others)

        def mine(obj: dict[str, Any], _cid: str = cid) -> bool:
            return bool(_cid) and _customer_ref(obj) == _cid

        recent = [(inv, text) for inv, text in texts
                  if (parse_date(inv.get("TxnDate")) or today) >= expiry - timedelta(days=INVOICE_WINDOW)]
        named = sorted((inv for inv, text in recent if domain in text),
                       key=lambda inv: str(inv.get("TxnDate")), reverse=True)
        same_client = sorted((inv for inv, text in recent if mine(inv) and not names_other(text)
                              and any(word in text for word in HOSTING_WORDS)),
                             key=lambda inv: str(inv.get("TxnDate")), reverse=True)
        before, yearly = [], []
        for tpl, text in templates:
            info = tpl.get("RecurringInfo") or {}
            if info.get("Active") is False or not (domain in text or (mine(tpl) and not names_other(text))):
                continue
            upcoming = parse_date((info.get("ScheduleInfo") or {}).get("NextDate"))
            if upcoming and upcoming <= expiry:
                before.append((tpl, upcoming))
            elif _yearly(info):
                yearly.append((tpl, upcoming))

        invoice = ""
        if domain in ignore:
            status, detail = IGNORED, "on the lapse list"
        elif named:
            inv = named[0]
            invoice = str(inv.get("DocNumber") or "")
            status = RENEW_NOW if _paid(inv) else INVOICED
            detail = f"invoice {invoice} of {inv.get('TxnDate')}"
        elif before:
            tpl, upcoming = before[0]
            status = RECURRING
            detail = f"recurring invoice '{(tpl.get('RecurringInfo') or {}).get('Name')}' goes out {_long_date(upcoming)}"
        elif yearly:
            tpl, upcoming = yearly[0]
            plan = str((tpl.get("RecurringInfo") or {}).get("Name") or "annual hosting")
            keys = {str(tpl.get("Id")), str((tpl.get("RecurDataRef") or {}).get("value"))} - {"None", ""}
            made = sorted((inv for inv, _ in texts if str((inv.get("RecurDataRef") or {}).get("value")) in keys),
                          key=lambda inv: str(inv.get("TxnDate")), reverse=True)
            if not made:
                made = sorted((inv for inv, text in texts if mine(inv) and not names_other(text)
                               and any(word in text for word in HOSTING_WORDS)
                               and (parse_date(inv.get("TxnDate")) or today) >= today - timedelta(days=PLAN_LOOKBACK)),
                              key=lambda inv: str(inv.get("TxnDate")), reverse=True)
            if made:
                invoice = str(made[0].get("DocNumber") or "")
                status = RENEW if _paid(made[0]) else CHASE_PLAN
                detail = f"annual plan '{plan}', invoice {invoice} of {made[0].get('TxnDate')}"
            else:
                status = INVOICE_PLAN
                when = _long_date(upcoming) if upcoming else "later"
                detail = f"annual plan '{plan}' first invoices {when}"
        elif same_client:
            inv = same_client[0]
            invoice = str(inv.get("DocNumber") or "")
            status = RENEW_NOW if _paid(inv) else INVOICED
            detail = f"hosting invoice {invoice} of {inv.get('TxnDate')}"
        else:
            status, detail = INVOICE, ""
        found.append(Renewal(domain, expiry.isoformat(), days, cid, name_of(cid) if cid else "", how,
                             status, detail, invoice))
    return sorted(found, key=lambda r: (r.days, r.domain))


def milestone(days: int) -> int:
    """The reminder this many days out belongs to: 30, 14, 7 or 0 (expiry day and after)."""
    return min(step for step in MILESTONES if days <= step) if days <= MILESTONES[0] else -1


def needs_reminder(renewal: Renewal) -> bool:
    """Whether this renewal gets a reminder at its current milestone."""
    if renewal.status in {RECURRING, IGNORED}:
        return False
    step = milestone(renewal.days)
    if step < 0:
        return False
    if renewal.status == INVOICED:
        return step in {7, 0}  # invoiced: only chase in the last week
    return True


def _when(renewal: Renewal) -> str:
    day = date.fromisoformat(renewal.expiry)
    if renewal.days == 0:
        return "expires today"
    if renewal.days < 0:
        late = -renewal.days
        return f"expired {late} day{'s' if late != 1 else ''} ago ({day.day} {day:%b})"
    return f"expires in {renewal.days} day{'s' if renewal.days != 1 else ''} ({day.day} {day:%b})"


def action(renewal: Renewal) -> str:
    """What to do, for the phone: "Renew crowmarsh.co.uk, expires in 30 days (9 Jan). Annual plan ... paid."."""
    d, when = renewal.domain, _when(renewal)
    if renewal.status == RENEW:
        return f"Renew {d}, {when}. Covered by the paid {renewal.detail}."
    if renewal.status == CHASE_PLAN:
        return f"Chase {renewal.detail}, unpaid. {d} {when}."
    if renewal.status == INVOICE_PLAN:
        return f"Invoice the renewal of {d}, {when}. The {renewal.detail}."
    if renewal.status == INVOICED:
        return f"Chase {renewal.detail}, unpaid. {d} {when}."
    if renewal.status == RENEW_NOW:
        return f"Renew {d} now: {renewal.detail} is paid. It {when}."
    if renewal.status == INVOICE:
        return f"Invoice the renewal of {d}, {when}."
    if renewal.status == RECURRING:
        return f"{d} {when}; the {renewal.detail}."
    return f"{d} {when} (ignored)."


def spoken_domain(domain: str) -> str:
    return domain.replace(".", " dot ")


def spoken(renewal: Renewal, *, name_domain: bool = True) -> str:
    """For satellites and voice answers: client first, the domain spelled out."""
    who = renewal.client or "a client"
    thing = f"{who}'s domain {spoken_domain(renewal.domain)}" if name_domain else f"{who}'s domain"
    when = _when(renewal).split(" (")[0]
    verb = {RENEW: "renew it, the annual hosting is paid", CHASE_PLAN: "their annual hosting invoice is unpaid",
            INVOICE_PLAN: "it needs invoicing", INVOICED: "the invoice is still unpaid",
            RENEW_NOW: "they've paid, so renew it", INVOICE: "there's no invoice yet",
            RECURRING: "the recurring invoice has it covered", IGNORED: "you're letting it lapse"}[renewal.status]
    return f"{thing} {when}; {verb}."


def group_by_client(renewals: list[Renewal]) -> dict[str, list[Renewal]]:
    groups: dict[str, list[Renewal]] = {}
    for renewal in renewals:
        groups.setdefault(renewal.client or "Unknown client", []).append(renewal)
    return groups


def phone_message(renewals: list[Renewal]) -> str:
    """One notification for everything due, grouped by client."""
    lines = []
    for client, items in group_by_client(renewals).items():
        lines.append(f"{client}: " + " ".join(action(item) for item in items))
    return "\n".join(lines)
