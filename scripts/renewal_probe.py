#!/usr/bin/env python3
"""FUT-89 probe: 20i domain renewals vs QuickBooks Online invoices. Does matching work?

Read-only. It only sends GET requests to 20i and SELECT queries to QuickBooks
(plus a token refresh, if you give it a refresh token). It never renews,
invoices, charges or changes anything.

Usage (in CT 108):
    python3 renewal_probe.py                 # reads /root/renewal-probe.env
    python3 renewal_probe.py /path/to/file.env

The env file holds KEY=VALUE lines:
    TWENTYI_API_KEY=...        20i General API key (my.20i.com > Manage Reseller > API)
    QBO_REALM_ID=...           QuickBooks company ID
    QBO_ACCESS_TOKEN=...       from the Intuit OAuth Playground (lasts 1 hour), or:
    QBO_CLIENT_ID=...          with QBO_CLIENT_SECRET and QBO_REFRESH_TOKEN, the
    QBO_CLIENT_SECRET=...      probe gets its own access token and saves the new
    QBO_REFRESH_TOKEN=...      refresh token back into the env file
    QBO_SANDBOX=0              1 to use a sandbox company
    WINDOW_DAYS=60             how far ahead to look for renewals
    IGNORE_DOMAINS=a.co.uk,b.org   domains being left to lapse

Output goes to /root/renewal-probe/:
    shapes.txt   field names and types only, no values: safe to paste into chat
    report.txt   renewals and what matched: has client names, keep it private
    raw/         the raw JSON responses, for debugging; private
"""

from __future__ import annotations

import base64
import datetime as dt
import json
import os
import re
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

TWENTYI = "https://api.20i.com"
QBO_PROD = "https://quickbooks.api.intuit.com"
QBO_SANDBOX = "https://sandbox-quickbooks.api.intuit.com"
QBO_TOKEN_URL = "https://oauth.platform.intuit.com/oauth2/v1/tokens/bearer"
QBO_MINOR = "75"
OUT = "/root/renewal-probe"
TODAY = dt.datetime.now().astimezone().date()

# Only GETs believed to be read-only. Never call authCode (rotates the transfer secret)
# or anything VPS-related (some GET samples there start or stop machines).
# Domains only (owner, 10 Dec): the /domain list already carries expiryDate, so no per-item calls.
# Hosting and SSL support is kept below but switched off; set INCLUDE_HOSTING=1 to try it.
TWENTYI_LISTS = {"domain": "/domain"}
DOMAIN_DETAIL: list[str] = []
PACKAGE_DETAIL = ["/package/{id}", "/package/{id}/web/certificates"]
DETAIL_LIMIT = 300

shapes: list[str] = []
notes: list[str] = []


# ---------- helpers ----------

def load_env(path: str) -> dict[str, str]:
    env: dict[str, str] = {}
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def save_env_value(path: str, key: str, value: str) -> None:
    with open(path, encoding="utf-8") as fh:
        lines = fh.read().splitlines()
    done = False
    for i, line in enumerate(lines):
        if line.strip().startswith(key + "="):
            lines[i] = f"{key}={value}"
            done = True
    if not done:
        lines.append(f"{key}={value}")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    os.chmod(path, 0o600)


def http(method: str, url: str, headers: dict[str, str], body: bytes | None = None) -> tuple[int, Any]:
    if not url.startswith("https://"):
        raise ValueError("https only")
    req = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:  # nosec B310 - fixed https hosts
            raw = resp.read().decode("utf-8", "replace")
            status = resp.status
    except urllib.error.HTTPError as err:
        raw = err.read().decode("utf-8", "replace")
        status = err.code
    except urllib.error.URLError as err:
        return 0, {"error": str(err.reason)}
    try:
        return status, json.loads(raw) if raw.strip() else None
    except json.JSONDecodeError:
        # 20i domain search is NDJSON; nothing here should be, but keep the text.
        return status, {"_text": raw[:2000]}


SECRET_KEY_RE = re.compile(r"pass|secret|pem|authcode|token|private", re.IGNORECASE)


def redact(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: ("<redacted>" if SECRET_KEY_RE.search(k) else redact(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v) for v in value]
    return value


def save_raw(name: str, data: Any) -> None:
    data = redact(data)
    os.makedirs(os.path.join(OUT, "raw"), exist_ok=True)
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", name)
    with open(os.path.join(OUT, "raw", safe + ".json"), "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, default=str)


DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}")
DOMAIN_KEY_RE = re.compile(r"^[a-z0-9-]+(\.[a-z0-9-]+)+$", re.IGNORECASE)
CERT_TIME_RE = re.compile(rb"\x17\x0d(\d{12})Z|\x18\x0f(\d{14})Z")


def cert_not_after(pem: str) -> dt.date | None:
    """notAfter from a PEM certificate, stdlib only: the 2nd time field in the DER."""
    try:
        der = ssl.PEM_cert_to_DER_cert(pem)
    except (ValueError, TypeError):
        return None
    times = CERT_TIME_RE.findall(der[:600])
    if len(times) < 2:
        return None
    utc, gen = times[1]
    text = gen.decode() if gen else ("20" if int(utc[:2]) < 50 else "19") + utc.decode()
    try:
        return dt.date(int(text[:4]), int(text[4:6]), int(text[6:8]))
    except ValueError:
        return None


def describe(value: Any, depth: int = 0, max_depth: int = 5) -> Any:
    """Structure only: keys and types, never values (dates shown as their format)."""
    if depth > max_depth:
        return "..."
    if isinstance(value, dict):
        return {("<domain>" if DOMAIN_KEY_RE.match(k) else k): describe(v, depth + 1)
                for k, v in list(value.items())[:60]}
    if isinstance(value, list):
        if not value:
            return []
        return [f"{len(value)} items, first:", describe(value[0], depth + 1)]
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, (int, float)):
        return type(value).__name__
    if isinstance(value, str):
        if DATE_RE.match(value):
            return "date-string " + re.sub(r"\d", "9", value)
        return "str"
    return "null" if value is None else type(value).__name__


def add_shape(title: str, status: int, data: Any) -> None:
    shapes.append(f"=== {title} (HTTP {status}) ===")
    shapes.append(json.dumps(describe(data), indent=1))


def parse_date(value: Any) -> dt.date | None:
    if isinstance(value, str) and DATE_RE.match(value):
        try:
            return dt.date.fromisoformat(value[:10])
        except ValueError:
            return None
    if isinstance(value, (int, float)) and value > 10**9:  # unix seconds / ms
        secs = value / 1000 if value > 10**11 else value
        return dt.datetime.fromtimestamp(secs, dt.timezone.utc).date()
    return None


def find_expiry(obj: Any, prefix: str = "") -> tuple[str, dt.date] | None:
    """First date in a field whose name suggests expiry or renewal."""
    if isinstance(obj, dict):
        for key, val in obj.items():
            lk = key.lower()
            if any(w in lk for w in ("expir", "renew", "enddate", "end_date", "validto", "valid_to", "notafter")):
                d = parse_date(val)
                if d:
                    return prefix + key, d
        for key, val in obj.items():
            if isinstance(val, (dict, list)):
                hit = find_expiry(val, prefix + key + ".")
                if hit:
                    return hit
    elif isinstance(obj, list):
        for item in obj[:5]:
            hit = find_expiry(item, prefix)
            if hit:
                return hit
    return None


def norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def domain_of(text: str) -> str:
    text = text.lower().strip()
    text = re.sub(r"^https?://", "", text).split("/")[0]
    return text.removeprefix("www.")


def as_list(data: Any) -> list[Any]:
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for v in data.values():
            if isinstance(v, list):
                return v
    return []


# ---------- 20i ----------

def probe_20i(key: str) -> list[dict[str, Any]]:
    token = base64.b64encode(key.encode()).decode()
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    services: list[dict[str, Any]] = []

    def get(path: str) -> tuple[int, Any]:
        status, data = http("GET", TWENTYI + path, headers)
        save_raw("20i" + path, data)
        return status, data

    for kind, path in TWENTYI_LISTS.items():
        status, data = get(path)
        add_shape(f"20i GET {path}", status, data)
        if status != 200:
            notes.append(f"20i {path}: HTTP {status}")
            continue
        items = as_list(data)
        notes.append(f"20i {path}: {len(items)} {kind} item(s)")
        detail_paths = DOMAIN_DETAIL if kind == "domain" else PACKAGE_DETAIL
        shaped: set[str] = set()
        for n, item in enumerate(items):
            if not isinstance(item, dict):
                continue
            sid = str(item.get("id", ""))
            name = str(item.get("name") or (item.get("names") or [""])[0] or sid)
            exp = find_expiry(item)
            ssl_exp: tuple[str, dt.date] | None = None
            if sid and n < DETAIL_LIMIT:
                for tmpl in detail_paths:
                    p = tmpl.format(id=urllib.parse.quote(sid, safe=""))
                    st, det = get(p)
                    if tmpl not in shaped:
                        add_shape(f"20i GET {tmpl} (first item)", st, det)
                        shaped.add(tmpl)
                    if st != 200:
                        continue
                    if "certificates" in tmpl:
                        for cert in as_list(det):
                            if not isinstance(cert, dict):
                                continue
                            provider = str(cert.get("provider") or "")
                            if "letsencrypt" in provider.lower().replace("'", "").replace(" ", ""):
                                continue  # free, renews itself: nothing to bill
                            end = cert_not_after(str(cert.get("certificatePem") or ""))
                            if end and (not ssl_exp or end < ssl_exp[1]):
                                ssl_exp = (f"certificate notAfter ({provider or 'unknown provider'}, "
                                           f"{cert.get('commonName')})", end)
                        continue
                    hit = find_expiry(det)
                    if "ssl" in tmpl.lower():
                        ssl_exp = ssl_exp or hit
                    elif hit and not exp:
                        exp = hit
                    if isinstance(det, (int, float, str)) and not exp:
                        d = parse_date(det)
                        exp = (tmpl, d) if d else None
            if kind == "package" and not exp:
                created = parse_date(item.get("created"))
                if created:
                    nxt = created.replace(year=TODAY.year) if not (created.month == 2 and created.day == 29) \
                        else dt.date(TODAY.year, 2, 28)
                    if (nxt - TODAY).days < -45:
                        nxt = nxt.replace(year=TODAY.year + 1)
                    exp = ("created anniversary (assumed)", nxt)
            raw_names = item.get("names")
            names: list[Any] = raw_names if isinstance(raw_names, list) else [name]
            services.append({
                "kind": "domain" if kind == "domain" else "hosting",
                "id": sid, "name": domain_of(name),
                "domains": [domain_of(str(x)) for x in names if x],
                "expiry": exp[1] if exp else None,
                "expiry_field": exp[0] if exp else None,
            })
            if ssl_exp:
                services.append({
                    "kind": "ssl", "id": sid, "name": domain_of(name),
                    "domains": [domain_of(str(x)) for x in names if x],
                    "expiry": ssl_exp[1], "expiry_field": ssl_exp[0],
                })
    return services


# ---------- QuickBooks ----------

def qbo_token(env: dict[str, str], env_path: str) -> str | None:
    if all(env.get(k) for k in ("QBO_CLIENT_ID", "QBO_CLIENT_SECRET", "QBO_REFRESH_TOKEN")):
        basic = base64.b64encode(f"{env['QBO_CLIENT_ID']}:{env['QBO_CLIENT_SECRET']}".encode()).decode()
        body = urllib.parse.urlencode({"grant_type": "refresh_token", "refresh_token": env["QBO_REFRESH_TOKEN"]}).encode()
        status, data = http("POST", QBO_TOKEN_URL, {
            "Authorization": f"Basic {basic}", "Accept": "application/json",
            "Content-Type": "application/x-www-form-urlencoded"}, body)
        if status == 200 and isinstance(data, dict) and data.get("access_token"):
            if data.get("refresh_token") and data["refresh_token"] != env["QBO_REFRESH_TOKEN"]:
                save_env_value(env_path, "QBO_REFRESH_TOKEN", data["refresh_token"])
                notes.append("QuickBooks: refresh token rotated and saved to the env file")
            return str(data["access_token"])
        notes.append(f"QuickBooks token refresh failed: HTTP {status} {str(data)[:200]}")
    return env.get("QBO_ACCESS_TOKEN") or None


def qbo_query(base: str, realm: str, token: str, sql: str, entity: str) -> tuple[int, list[Any]]:
    rows: list[Any] = []
    start, status = 1, 0
    while True:
        q = f"{sql} STARTPOSITION {start} MAXRESULTS 1000"
        url = f"{base}/v3/company/{realm}/query?" + urllib.parse.urlencode({"query": q, "minorversion": QBO_MINOR})
        status, data = http("GET", url, {"Authorization": f"Bearer {token}", "Accept": "application/json"})
        if start == 1:
            save_raw(f"qbo_{entity}", data)
            add_shape(f"QuickBooks query {entity}", status, data)
        if status != 200 or not isinstance(data, dict):
            notes.append(f"QuickBooks {entity}: HTTP {status} {json.dumps(data)[:300]}")
            return status, rows
        page = (data.get("QueryResponse") or {}).get(entity) or []
        rows.extend(page)
        if len(page) < 1000:
            return status, rows
        start += 1000


def probe_qbo(env: dict[str, str], env_path: str) -> dict[str, list[Any]] | None:
    realm = env.get("QBO_REALM_ID")
    token = qbo_token(env, env_path)
    if not realm or not token:
        notes.append("QuickBooks skipped: QBO_REALM_ID and a token are needed")
        return None
    base = QBO_SANDBOX if env.get("QBO_SANDBOX") == "1" else QBO_PROD
    since = (TODAY - dt.timedelta(days=450)).isoformat()
    out: dict[str, list[Any]] = {}
    for entity, sql in (
        ("Customer", "SELECT * FROM Customer"),
        ("Invoice", f"SELECT * FROM Invoice WHERE TxnDate >= '{since}'"),
        ("RecurringTransaction", "SELECT * FROM RecurringTransaction"),
    ):
        _, rows = qbo_query(base, realm, token, sql, entity)
        out[entity] = rows
        notes.append(f"QuickBooks {entity}: {len(rows)} row(s)")
    return out


def invoice_text(inv: dict[str, Any]) -> str:
    parts = [str(inv.get("PrivateNote") or ""), str((inv.get("CustomerMemo") or {}).get("value") or "")]
    for line in inv.get("Line") or []:
        parts.append(str(line.get("Description") or ""))
        item = ((line.get("SalesItemLineDetail") or {}).get("ItemRef") or {}).get("name")
        parts.append(str(item or ""))
    return " ".join(parts).lower()


def recurring_invoices(rows: list[Any]) -> list[dict[str, Any]]:
    out = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        for val in row.values():
            if isinstance(val, dict) and "RecurringInfo" in val:
                out.append(val)
    return out


# ---------- matching ----------

HOSTING_WORDS = ("hosting", "domain", "ssl", "renewal", "certificate", "email")


def match(services: list[dict[str, Any]], qbo: dict[str, list[Any]], window: int,
          ignore: set[str] | None = None) -> list[str]:
    ignore = ignore or set()
    customers = {str(c.get("Id")): c for c in qbo.get("Customer", [])}
    invoices = qbo.get("Invoice", [])
    recurring = recurring_invoices(qbo.get("RecurringTransaction", []))
    texts = [(inv, invoice_text(inv)) for inv in invoices]
    rtexts = [(r, invoice_text(r)) for r in recurring]

    def cust_name(cid: str) -> str:
        c = customers.get(cid) or {}
        return str(c.get("DisplayName") or c.get("CompanyName") or f"customer {cid}")

    def customer_for(svc: dict[str, Any]) -> tuple[str | None, str]:
        doms = [d for d in svc["domains"] if d] or [svc["name"]]
        # 1. a past invoice names the domain
        for inv, text in sorted(texts, key=lambda t: str(t[0].get("TxnDate")), reverse=True):
            if any(d and d in text for d in doms):
                return str((inv.get("CustomerRef") or {}).get("value")), "invoice names the domain"
        # 2. customer website or email on the domain
        for cid, c in customers.items():
            web = domain_of(str((c.get("WebAddr") or {}).get("URI") or ""))
            mail = str((c.get("PrimaryEmailAddr") or {}).get("Address") or "").lower()
            if any(d and (d == web or mail.endswith("@" + d)) for d in doms):
                return cid, "customer website/email"
        # 3. customer name looks like the domain
        label = norm(doms[0].split(".")[0])
        for cid, c in customers.items():
            for field in ("CompanyName", "DisplayName"):
                n = norm(str(c.get(field) or ""))
                if len(label) >= 4 and n and (label in n or n in label):
                    return cid, f"name looks like the domain ({field})"
        return None, "no customer found"

    lines: list[str] = []
    due = [s for s in services if s["expiry"] and -45 <= (s["expiry"] - TODAY).days <= window]
    no_expiry = [s for s in services if not s["expiry"]]
    by_client: dict[str, list[str]] = {}
    counts: dict[str, int] = {}

    all_domains = {d for s in services for d in s["domains"] if d}

    def is_yearly(info: dict[str, Any]) -> bool:
        sched = info.get("ScheduleInfo") or {}
        kind = str(sched.get("IntervalType") or "").lower()
        n = int(sched.get("NumInterval") or 1)
        return kind == "yearly" or (kind == "monthly" and n == 12)

    for svc in sorted(due, key=lambda s: s["expiry"]):
        doms = [d for d in svc["domains"] if d] or [svc["name"]]
        others = all_domains - set(doms)
        exp = svc["expiry"]
        days = (exp - TODAY).days
        cid, how = customer_for(svc)

        def names_other(text: str, _others: set[str] = others) -> bool:
            return any(o in text for o in _others)

        def same_cust(obj: dict[str, Any], _cid: str | None = cid) -> bool:
            return bool(_cid) and str((obj.get("CustomerRef") or {}).get("value")) == _cid

        recent = [(inv, t) for inv, t in texts
                  if (parse_date(inv.get("TxnDate")) or TODAY) >= exp - dt.timedelta(days=90)]
        by_dom = [inv for inv, t in recent if any(d in t for d in doms)]
        # Same customer counts only if the line names none of the owner's other domains
        # (invoice 2728 named arbroath-walking.football, not ihateyoutoo.co.uk).
        by_cust = [inv for inv, t in recent if same_cust(inv) and not names_other(t)
                   and any(w in t for w in HOSTING_WORDS)]
        rec = []
        annual = []
        for r, t in rtexts:
            info = r.get("RecurringInfo") or {}
            if info.get("Active") is False:
                continue
            nxt = parse_date((info.get("ScheduleInfo") or {}).get("NextDate"))
            mine = any(d in t for d in doms) or (same_cust(r) and not names_other(t))
            if not mine:
                continue
            if nxt and nxt <= exp:
                rec.append((r, nxt))
            elif is_yearly(info):
                annual.append((r, nxt))

        if svc["name"] in ignore or any(d in ignore for d in doms):
            state, detail = "ignored (letting it lapse)", ""
        elif by_dom:
            inv = by_dom[0]
            paid = float(inv.get("Balance") or 0) == 0
            state = "PAID, NOT RENEWED - renew now" if paid else "invoiced, awaiting payment"
            detail = f"invoice {inv.get('DocNumber')} {inv.get('TxnDate')} (domain on line)"
        elif rec:
            state, detail = "recurring invoice due", f"recurring '{(rec[0][0].get('RecurringInfo') or {}).get('Name')}' next {rec[0][1]}"
        elif annual:
            # Annual hosting that includes the domain: covered if this year's invoice is paid.
            r, nxt = annual[0]
            keys = {str(r.get("Id")), str((r.get("RecurDataRef") or {}).get("value"))} - {"None", ""}
            made = sorted((inv for inv in invoices
                           if str((inv.get("RecurDataRef") or {}).get("value")) in keys),
                          key=lambda i: str(i.get("TxnDate")), reverse=True)
            link = "linked"
            if not made:  # fall back to this client's latest hosting invoice in the last 13 months
                made = sorted((inv for inv, t in texts if same_cust(inv) and not names_other(t)
                               and any(w in t for w in HOSTING_WORDS)
                               and (parse_date(inv.get("TxnDate")) or TODAY) >= TODAY - dt.timedelta(days=400)),
                              key=lambda i: str(i.get("TxnDate")), reverse=True)
                link = "by customer"
            name = (r.get("RecurringInfo") or {}).get("Name")
            if made and float(made[0].get("Balance") or 0) == 0:
                state = "COVERED BY ANNUAL PLAN - renew domain"
                detail = f"'{name}' invoice {made[0].get('DocNumber')} {made[0].get('TxnDate')} paid ({link}); next {nxt}"
            elif made:
                state = "annual plan invoice UNPAID - chase"
                detail = f"'{name}' invoice {made[0].get('DocNumber')} {made[0].get('TxnDate')} ({link}); next {nxt}"
            else:
                state = "ANNUAL PLAN STARTS AFTER EXPIRY - invoice this renewal"
                detail = f"'{name}' first invoice {nxt}, domain expires {exp}"
        elif by_cust:
            inv = by_cust[0]
            paid = float(inv.get("Balance") or 0) == 0
            state = ("PAID, NOT RENEWED - renew now" if paid else "invoiced, awaiting payment") + " (weak match)"
            detail = f"invoice {inv.get('DocNumber')} {inv.get('TxnDate')} (same customer, hosting words, no other domain named)"
        else:
            state, detail = "NO INVOICE - remind", ""
        counts[state] = counts.get(state, 0) + 1
        client = cust_name(cid) if cid else "?? unmatched"
        by_client.setdefault(client, []).append(
            f"  {svc['kind']:<8} {doms[0]:<35} expires {exp} ({days:+d} days)  -> {state}"
            + (f"  [{detail}]" if detail else "") + f"  (client match: {how}; expiry from {svc['expiry_field']})")

    lines.append(f"Renewals from {TODAY - dt.timedelta(days=45)} to {TODAY + dt.timedelta(days=window)}: {len(due)}")
    for k, v in sorted(counts.items()):
        lines.append(f"  {k}: {v}")
    lines.append(f"Services with no expiry date found: {len(no_expiry)} ({', '.join(sorted({s['kind'] for s in no_expiry})) or '-'})")
    lines.append("")
    for client in sorted(by_client):
        lines.append(client)
        lines.extend(by_client[client])
        lines.append("")
    if no_expiry:
        lines.append("No expiry found for:")
        lines.extend(f"  {s['kind']:<8} {s['name']}" for s in no_expiry[:50])
    return lines


# ---------- main ----------

def main() -> int:
    env_path = sys.argv[1] if len(sys.argv) > 1 else "/root/renewal-probe.env"
    if not os.path.exists(env_path):
        print(f"No env file at {env_path}. See the top of this script for what goes in it.")
        return 1
    env = load_env(env_path)
    window = int(env.get("WINDOW_DAYS", "60"))
    os.makedirs(OUT, exist_ok=True)
    os.chmod(OUT, 0o700)

    services: list[dict[str, Any]] = []
    if env.get("INCLUDE_HOSTING") == "1":
        TWENTYI_LISTS["package"] = "/package"
    if env.get("TWENTYI_API_KEY"):
        print("Checking 20i...")
        services = probe_20i(env["TWENTYI_API_KEY"])
    else:
        notes.append("20i skipped: TWENTYI_API_KEY missing")

    print("Checking QuickBooks...")
    qbo = probe_qbo(env, env_path)

    report = [f"FUT-89 renewal probe, {TODAY}", ""] + notes + [""]
    if services and qbo is not None:
        ignore = {domain_of(x) for x in env.get("IGNORE_DOMAINS", "").split(",") if x.strip()}
        report += match(services, qbo, window, ignore)
    elif services:
        report.append("QuickBooks not checked, so renewals only:")
        for s in sorted((s for s in services if s["expiry"]), key=lambda s: s["expiry"]):
            if (s["expiry"] - TODAY).days <= window:
                report.append(f"  {s['kind']:<8} {s['name']:<35} expires {s['expiry']}")

    with open(os.path.join(OUT, "shapes.txt"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(notes + [""] + shapes) + "\n")
    with open(os.path.join(OUT, "report.txt"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(report) + "\n")

    print()
    print("\n".join(notes))
    print()
    print(f"Done. Safe to paste: {OUT}/shapes.txt   Private: {OUT}/report.txt")
    return 0


if __name__ == "__main__":
    sys.exit(main())
