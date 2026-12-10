"""20i and QuickBooks Online for domain renewals (FUT-89, #834). Read-only.

- 20i: one ``GET /domain`` (every domain with its ``expiryDate``). Nothing
  else is called: package detail returns FTP passwords and ``authCode``
  rotates a transfer secret.
- QuickBooks Online: SELECT queries on Customer, Invoice (last ~15 months)
  and RecurringTransaction.
- "Connect QuickBooks": Declan builds Intuit's sign-in link; Intuit sends the
  browser to the redirect address set in the Intuit app (any HTTPS page, it
  doesn't need to exist); you paste that address back into Settings and Declan
  swaps the code for tokens. The refresh token is kept here and rotated.

Secrets live in ``.data/renewals-credentials.json`` (0600) and are never
returned by a settings endpoint.
"""
from __future__ import annotations

import base64
import json
import os
import re
import secrets
import threading
from datetime import date, timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlparse
from urllib.request import Request, build_opener

PATH = Path(__file__).resolve().parents[2] / ".data" / "renewals-credentials.json"
TWENTYI = "https://api.20i.com"
QBO = "https://quickbooks.api.intuit.com"
AUTHORIZE = "https://appcenter.intuit.com/connect/oauth2"
TOKEN = "https://oauth.platform.intuit.com/oauth2/v1/tokens/bearer"  # nosec B105 - a URL, not a password
SCOPE = "com.intuit.quickbooks.accounting"
MINOR = "75"
SECRET_KEYS = ("twentyi_key", "client_secret", "refresh_token", "realm_id", "oauth_state")
_LOCK = threading.Lock()


class SourceError(Exception):
    """20i or QuickBooks didn't answer, or answered no. ``reconnect`` means sign in to QuickBooks again."""

    def __init__(self, message: str, *, reconnect: bool = False):
        super().__init__(message)
        self.reconnect = reconnect


# ---------- credentials ----------

def _read(path: Path | None = None) -> dict[str, str]:
    path = Path(PATH if path is None else path)
    if path.is_symlink():
        raise ValueError("Unsafe renewals credential path")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (ValueError, OSError):
        return {}
    return {key: value for key, value in data.items() if key in SECRET_KEYS and isinstance(value, str)} \
        if isinstance(data, dict) else {}


def credentials(path: Path | None = None) -> dict[str, str]:
    with _LOCK:
        return _read(path)


def update_credentials(changes: dict[str, str | None], path: Path | None = None) -> dict[str, str]:
    """Set (or with None, remove) secrets; the others are kept. Written 0600."""
    path = Path(PATH if path is None else path)
    with _LOCK:
        data = _read(path)
        for key, value in changes.items():
            if key not in SECRET_KEYS:
                raise ValueError(f"Unknown credential {key}")
            if value is None:
                data.pop(key, None)
            else:
                data[key] = value
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as handle:
            temporary = Path(handle.name)
            os.chmod(temporary, 0o600)
            handle.write(json.dumps(data, sort_keys=True) + "\n")
        try:
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
        return data


def configured(path: Path | None = None) -> dict[str, bool]:
    data = credentials(path)
    return {"twentyi": bool(data.get("twentyi_key")), "client_secret": bool(data.get("client_secret")),
            "quickbooks": bool(data.get("refresh_token") and data.get("realm_id"))}


# ---------- HTTP ----------

def _opener():
    return build_opener()


def _request(method: str, url: str, headers: dict[str, str], body: bytes | None = None, *, opener=None,
             timeout: float = 30) -> tuple[int, Any]:
    if not url.startswith("https://"):
        raise ValueError("https only")
    request = Request(url, data=body, method=method, headers=headers)
    try:
        with (opener or _opener()).open(request, timeout=timeout) as response:  # nosec B310 - fixed https hosts
            raw = response.read(8_000_000).decode("utf-8", "replace")
            status = response.status
    except HTTPError as error:
        raw = error.read(20_000).decode("utf-8", "replace")
        status = error.code
        error.close()
    except (URLError, TimeoutError, OSError) as error:
        raise SourceError(f"couldn't reach {urlparse(url).hostname}: {error}") from None
    try:
        return status, json.loads(raw) if raw.strip() else None
    except ValueError:
        return status, None


# ---------- 20i ----------

def twentyi_domains(key: str, *, opener=None) -> list[dict[str, Any]]:
    """Every domain in the 20i reseller account: [{"name", "expiryDate", ...}]."""
    token = base64.b64encode(key.encode()).decode()
    status, data = _request("GET", TWENTYI + "/domain", {"Authorization": f"Bearer {token}",
                                                          "Accept": "application/json"}, opener=opener)
    if status in (401, 403):
        raise SourceError("20i didn't accept the API key")
    if status != 200 or not isinstance(data, list):
        raise SourceError(f"20i answered {status}")
    return [row for row in data if isinstance(row, dict)]


# ---------- QuickBooks ----------

def authorize_url(client_id: str, redirect_uri: str, state: str) -> str:
    return AUTHORIZE + "?" + urlencode({"client_id": client_id, "response_type": "code", "scope": SCOPE,
                                        "redirect_uri": redirect_uri, "state": state})


def new_state() -> str:
    return secrets.token_urlsafe(24)


def parse_callback(address: str) -> tuple[str, str, str]:
    """(code, realm id, state) from the address Intuit sent the browser to."""
    if not isinstance(address, str) or len(address) > 3000:
        raise ValueError("Paste the whole address from the browser.")
    query = parse_qs(urlparse(address.strip()).query)
    if "error" in query:
        raise ValueError(f"QuickBooks said: {query['error'][0]}")
    code, realm, state = (query.get(name, [""])[0] for name in ("code", "realmId", "state"))
    if not code or not realm or not state:
        raise ValueError("That address has no code, realmId and state in it. Paste the whole address you landed on.")
    if not re.fullmatch(r"\d{1,30}", realm):
        raise ValueError("That address has an odd realmId.")
    return code, realm, state


def _token(client_id: str, client_secret: str, form: dict[str, str], *, opener=None) -> dict[str, Any]:
    basic = base64.b64encode(f"{client_id}:{client_secret}".encode()).decode()
    status, data = _request("POST", TOKEN, {"Authorization": f"Basic {basic}", "Accept": "application/json",
                                            "Content-Type": "application/x-www-form-urlencoded"},
                            urlencode(form).encode(), opener=opener)
    if status == 200 and isinstance(data, dict) and data.get("access_token"):
        return data
    error = data.get("error") if isinstance(data, dict) else None
    if error in {"invalid_grant", "invalid_client"}:
        raise SourceError(f"QuickBooks needs connecting again ({error})", reconnect=True)
    raise SourceError(f"QuickBooks sign-in answered {status}")


def exchange_code(client_id: str, client_secret: str, code: str, redirect_uri: str, *, opener=None) -> dict[str, Any]:
    return _token(client_id, client_secret, {"grant_type": "authorization_code", "code": code,
                                             "redirect_uri": redirect_uri}, opener=opener)


def access_token(client_id: str, *, path: Path | None = None, opener=None) -> tuple[str, str]:
    """(access token, realm id), refreshing and saving the rotated refresh token."""
    secret = credentials(path)
    if not (client_id and secret.get("client_secret") and secret.get("refresh_token") and secret.get("realm_id")):
        raise SourceError("QuickBooks isn't connected", reconnect=True)
    data = _token(client_id, secret["client_secret"], {"grant_type": "refresh_token",
                                                       "refresh_token": secret["refresh_token"]}, opener=opener)
    if isinstance(data.get("refresh_token"), str) and data["refresh_token"] != secret["refresh_token"]:
        update_credentials({"refresh_token": data["refresh_token"]}, path)
    return str(data["access_token"]), secret["realm_id"]


def _query(token: str, realm: str, sql: str, entity: str, *, opener=None) -> list[Any]:
    rows: list[Any] = []
    start = 1
    while True:
        url = f"{QBO}/v3/company/{realm}/query?" + urlencode(
            {"query": f"{sql} STARTPOSITION {start} MAXRESULTS 1000", "minorversion": MINOR})
        status, data = _request("GET", url, {"Authorization": f"Bearer {token}", "Accept": "application/json"},
                                opener=opener)
        if status == 401:
            raise SourceError("QuickBooks needs connecting again", reconnect=True)
        if status != 200 or not isinstance(data, dict):
            raise SourceError(f"QuickBooks answered {status} for {entity}")
        page = (data.get("QueryResponse") or {}).get(entity) or []
        rows.extend(page)
        if len(page) < 1000 or start > 20000:
            return rows
        start += 1000


def quickbooks(client_id: str, *, today: date, path: Path | None = None, opener=None) -> dict[str, list[Any]]:
    token, realm = access_token(client_id, path=path, opener=opener)
    since = (today - timedelta(days=450)).isoformat()
    invoices = "SELECT * FROM Invoice WHERE TxnDate >= '" + since + "'"  # nosec B608 - a date Declan made, no input
    return {
        "customers": _query(token, realm, "SELECT * FROM Customer", "Customer", opener=opener),
        "invoices": _query(token, realm, invoices, "Invoice", opener=opener),
        "recurring": _query(token, realm, "SELECT * FROM RecurringTransaction", "RecurringTransaction", opener=opener),
    }
