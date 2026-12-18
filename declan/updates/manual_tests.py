"""Manual tests to run in the house after a release (the panel's Updates page).

The tests themselves are in ``manual_tests.json``, so each release carries its
own list: add a test there with a new ``id`` when a feature is added. A result
(pass, fail or skipped, with an optional note) is kept per release version and
test, so a new release starts with a clean list, and each test says if it failed
the last time it was run on another release.

Results live in the shared data folder, survive updates and are in the backups.
Nothing here runs a test or controls the house.
"""
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from time import time

PATH = Path(__file__).resolve().parents[2] / ".data" / "manual-tests.sqlite3"
TESTS = Path(__file__).with_name("manual_tests.json")
RESULTS = ("pass", "fail", "skipped")
MAX_NOTE = 500
KEEP_RELEASES = 20
UNRELEASED = "development"


def groups():
    return json.loads(TESTS.read_text(encoding="utf-8"))


def _ids():
    return {test["id"] for group in groups() for test in group["tests"]}


def release():
    """The running release, or "development" for a checkout with no version."""
    from declan.updates import updates
    return updates.configured_release_version() or UNRELEASED


def _connect(path=None):
    path = Path(PATH if path is None else path)
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=5)
    db.row_factory = sqlite3.Row
    db.execute("CREATE TABLE IF NOT EXISTS results (version TEXT NOT NULL, test TEXT NOT NULL, result TEXT NOT NULL, "
               "note TEXT NOT NULL DEFAULT '', at REAL NOT NULL, PRIMARY KEY (version, test))")
    return db


def save(test, result, note="", *, version=None, now=None, path=None):
    """Record one result for the running release; ``None`` puts the test back to not done."""
    if not isinstance(test, str) or test not in _ids():
        raise ValueError("That test isn't in this release.")
    if result is not None and (not isinstance(result, str) or result not in RESULTS):
        raise ValueError("Choose pass, fail or skipped.")
    if not isinstance(note, str) or len(note.strip()) > MAX_NOTE:
        raise ValueError(f"Keep the note under {MAX_NOTE} characters.")
    version = release() if version is None else version
    with closing(_connect(path)) as db, db:
        if result is None:
            db.execute("DELETE FROM results WHERE version = ? AND test = ?", (version, test))
            return
        db.execute("INSERT INTO results VALUES (?, ?, ?, ?, ?) ON CONFLICT(version, test) DO UPDATE SET "
                   "result = excluded.result, note = excluded.note, at = excluded.at",
                   (version, test, result, note.strip(), time() if now is None else now))
        db.execute("DELETE FROM results WHERE version NOT IN (SELECT version FROM results GROUP BY version "
                   "ORDER BY max(at) DESC LIMIT ?)", (KEEP_RELEASES,))


def clear(*, version=None, path=None):
    """Start this release's list again. Other releases' results are kept."""
    with closing(_connect(path)) as db, db:
        db.execute("DELETE FROM results WHERE version = ?", (release() if version is None else version,))


def listing(*, version=None, path=None):
    version = release() if version is None else version
    results, earlier = {}, {}
    if Path(PATH if path is None else path).exists():
        with closing(_connect(path)) as db:
            for row in db.execute("SELECT * FROM results ORDER BY at"):
                entry = {"result": row["result"], "note": row["note"], "at": row["at"]}
                if row["version"] == version:
                    results[row["test"]] = entry
                elif row["result"] != "skipped":  # a skip says nothing about whether it worked
                    earlier[row["test"]] = {**entry, "version": row["version"]}
    return {"version": version, "groups": groups(), "results": results, "earlier": earlier}
