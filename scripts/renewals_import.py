#!/usr/bin/env python3
"""Copy the FUT-89 test settings into Declan's domain renewals (run once, as root, in CT 108).

    cd /opt/declan-deploy/current && python3 scripts/renewals_import.py /root/renewal-probe.env

Reads the env file the renewal probe used and saves into Declan's own files:
- TWENTYI_API_KEY   -> 20i key
- QBO_CLIENT_ID     -> QuickBooks Client ID
- QBO_CLIENT_SECRET -> QuickBooks Client secret
- QBO_REFRESH_TOKEN and QBO_REALM_ID -> the QuickBooks connection, if both are there
- IGNORE_DOMAINS    -> domains being left to lapse
- NOTIFY            -> your phone, e.g. notify.mobile_app_your_phone (optional)

Secrets stay in .data/renewals-credentials.json (0600), owned like the rest of
Declan's .data folder so the service can read them. Nothing is printed back.
Then click Check now in Settings -> Household -> Domain renewals.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from declan.ha import renewal_sources as sources  # noqa: E402
from declan.ha import renewals  # noqa: E402


def read_env(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def follow_owner(*paths: Path) -> None:
    """Give the files to whoever owns .data, so a service running as another user can read them."""
    owner = paths[0].parent.stat()
    for path in paths:
        if path.exists() and hasattr(os, "chown"):
            os.chown(path, owner.st_uid, owner.st_gid)


def apply(env: dict[str, str]) -> list[str]:
    """Save what's in the env file; returns what was set (names only, never values)."""
    done: list[str] = []
    change: dict[str, object] = {}
    if env.get("QBO_CLIENT_ID"):
        change["client_id"] = env["QBO_CLIENT_ID"]
    if env.get("TWENTYI_API_KEY"):
        change["twentyi_key"] = env["TWENTYI_API_KEY"]
    if env.get("QBO_CLIENT_SECRET"):
        change["client_secret"] = env["QBO_CLIENT_SECRET"]
    if env.get("NOTIFY"):
        change["notify"] = env["NOTIFY"].lower()
    if env.get("IGNORE_DOMAINS"):
        change["ignore"] = sorted(set(renewals.settings()["ignore"]) | {
            item.strip().lower() for item in env["IGNORE_DOMAINS"].split(",") if item.strip()})
    if change:
        renewals.save(change)  # validates; a new Client ID forgets an old connection
        done.extend({"client_id": "QuickBooks Client ID", "twentyi_key": "20i key",
                     "client_secret": "QuickBooks Client secret", "notify": "phone",
                     "ignore": "lapse list"}[key] for key in change)
    if env.get("QBO_REFRESH_TOKEN") and env.get("QBO_REALM_ID"):
        if not env["QBO_REALM_ID"].isdigit():
            raise ValueError("QBO_REALM_ID should be the number from QuickBooks.")
        sources.update_credentials({"refresh_token": env["QBO_REFRESH_TOKEN"], "realm_id": env["QBO_REALM_ID"]})
        done.append("QuickBooks connection")
    return done


def main(argv: list[str]) -> int:
    path = Path(argv[1] if len(argv) > 1 else "/root/renewal-probe.env")
    if not path.is_file():
        print(f"No file at {path}.")
        return 1
    try:
        done = apply(read_env(path))
    except ValueError as error:
        print(f"Not imported: {error}")
        return 1
    follow_owner(renewals.SETTINGS_PATH, sources.PATH)
    if not done:
        print("Nothing to import in that file.")
        return 1
    print("Imported: " + ", ".join(done) + ".")
    if "phone" not in done and not renewals.settings()["notify"]:
        print("Still to do: set your phone in Settings -> Household -> Domain renewals.")
    print("Then click Check now there. If it says QuickBooks needs connecting again, use Connect QuickBooks.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
