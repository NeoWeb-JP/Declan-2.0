"""Declan's own shopping list, sorted into supermarket aisles.

The list lives with Declan, not in iCloud or a Home Assistant to-do list, so
it can't be logged out of. Voice ("add milk to the shopping list"), the pantry,
the Shopping page in Home Assistant and the Declan shopping list to-do entity
all read and write this one list.

In the shop, ticking an item puts it "in the basket": it stays on the list,
greyed out at the bottom, until the basket is cleared, so a mis-tap is easy to
undo. Adding something that is already in the basket puts it back on the list.
"""
import logging
import sqlite3
import threading
from contextlib import closing
from pathlib import Path
from secrets import token_hex
from time import time

from declan.turn import shopping_aisles

LOGGER = logging.getLogger(__name__)
PATH = Path(__file__).resolve().parents[2] / ".data" / "shopping-list.sqlite3"
MAX_ITEMS = 300
MAX_NAME = 80
_LOCK = threading.Lock()
_CLASSIFYING = threading.Lock()


def _connect(path=None):
    path = Path(PATH if path is None else path)
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=5)
    db.execute("CREATE TABLE IF NOT EXISTS items (id TEXT PRIMARY KEY, name TEXT NOT NULL, aisle TEXT NOT NULL, "
               "done INTEGER NOT NULL DEFAULT 0, added REAL NOT NULL, done_at REAL, added_by TEXT NOT NULL DEFAULT '')")
    db.execute("CREATE TABLE IF NOT EXISTS learned (key TEXT PRIMARY KEY, aisle TEXT NOT NULL, source TEXT NOT NULL)")
    db.execute("CREATE TABLE IF NOT EXISTS meta (name TEXT PRIMARY KEY, value INTEGER NOT NULL)")
    return db


def _bump(db):
    db.execute("INSERT INTO meta VALUES ('revision', 1) ON CONFLICT(name) DO UPDATE SET value = value + 1")


def _tidy(name):
    name = " ".join((name if isinstance(name, str) else "").replace("\n", " ").split()).strip(" .,'\"")
    if not name or len(name) > MAX_NAME or any(ord(ch) < 32 for ch in name):
        raise ValueError(f"An item must be 1 to {MAX_NAME} characters.")
    return name[:1].upper() + name[1:]


def _aisle(db, name):
    """(aisle, known): remembered first, then the word list, else Other until the AI answers."""
    row = db.execute("SELECT aisle FROM learned WHERE key = ?", (shopping_aisles.key(name),)).fetchone()
    if row and row[0] in shopping_aisles.AISLES:
        return row[0], True
    guessed = shopping_aisles.guess(name)
    return (guessed, True) if guessed else (shopping_aisles.OTHER, False)


def _row(row):
    item_id, name, aisle, done, added, done_at, added_by = row
    return {"id": item_id, "name": name, "aisle": aisle, "done": bool(done), "added": added,
            "done_at": done_at, "added_by": added_by}


def _sorted(rows):
    return sorted(rows, key=lambda item: (item["done"], shopping_aisles.order(item["aisle"]),
                                          item["done_at"] or 0, item["added"]))


def listing(path=None):
    """Every item, to buy first in aisle order, then the basket."""
    with _LOCK, closing(_connect(path)) as db:
        rows = [_row(row) for row in db.execute(
            "SELECT id, name, aisle, done, added, done_at, added_by FROM items")]
        revision = (db.execute("SELECT value FROM meta WHERE name = 'revision'").fetchone() or (0,))[0]
    return {"aisles": list(shopping_aisles.AISLES), "items": _sorted(rows), "revision": revision}


def to_buy(path=None):
    """Names still to buy, in aisle order."""
    return [item["name"] for item in listing(path)["items"] if not item["done"]]


def _match(rows, name):
    wanted = name.casefold()
    exact = [row for row in rows if row["name"].casefold() == wanted]
    if exact:
        return exact[0]
    loose = [row for row in rows if wanted in row["name"].casefold() or row["name"].casefold() in wanted]
    return loose[0] if len(loose) == 1 else None


def add(names, *, added_by="", path=None, start=None):
    """Add each name. Returns [(name, "added" | "already" | "back")]; "back" was in the basket."""
    names = [_tidy(name) for name in names]
    added_by = added_by if isinstance(added_by, str) and len(added_by) <= 40 else ""
    results, unknown = [], []
    now = time()
    with _LOCK, closing(_connect(path)) as db, db:
        rows = [_row(row) for row in db.execute("SELECT id, name, aisle, done, added, done_at, added_by FROM items")]
        for name in names:
            existing = next((row for row in rows if row["name"].casefold() == name.casefold()), None)
            if existing and not existing["done"]:
                results.append((existing["name"], "already"))
                continue
            if existing:
                db.execute("UPDATE items SET done = 0, done_at = NULL WHERE id = ?", (existing["id"],))
                existing["done"] = False
                results.append((existing["name"], "back"))
                continue
            if len(rows) >= MAX_ITEMS:
                raise ValueError("The shopping list is full. Clear the basket first.")
            aisle, known = _aisle(db, name)
            item = {"id": token_hex(8), "name": name, "aisle": aisle, "done": False, "added": now,
                    "done_at": None, "added_by": added_by}
            db.execute("INSERT INTO items VALUES (?, ?, ?, 0, ?, NULL, ?)",
                       (item["id"], name, aisle, now, added_by))
            rows.append(item)
            results.append((name, "added"))
            if not known:
                unknown.append(name)
        _bump(db)
    if unknown:
        (start or _start_classifying)(unknown, path)
    return results


def set_done(item_id, done, *, path=None):
    """Tick an item into the basket, or take it back out. False when there's no such item."""
    with _LOCK, closing(_connect(path)) as db, db:
        changed = db.execute("UPDATE items SET done = ?, done_at = ? WHERE id = ?",
                             (1 if done else 0, time() if done else None, str(item_id))).rowcount
        if changed:
            _bump(db)
    return bool(changed)


def remove(item_id, *, path=None):
    with _LOCK, closing(_connect(path)) as db, db:
        changed = db.execute("DELETE FROM items WHERE id = ?", (str(item_id),)).rowcount
        if changed:
            _bump(db)
    return bool(changed)


def rename(item_id, name, *, path=None):
    name = _tidy(name)
    with _LOCK, closing(_connect(path)) as db, db:
        changed = db.execute("UPDATE items SET name = ? WHERE id = ?", (name, str(item_id))).rowcount
        if changed:
            _bump(db)
    return bool(changed)


def move(item_id, aisle, *, path=None):
    """Put an item in another aisle and remember that for next time."""
    if aisle not in shopping_aisles.AISLES:
        raise ValueError("Unknown aisle.")
    with _LOCK, closing(_connect(path)) as db, db:
        row = db.execute("SELECT name FROM items WHERE id = ?", (str(item_id),)).fetchone()
        if row is None:
            return False
        db.execute("UPDATE items SET aisle = ? WHERE id = ?", (aisle, str(item_id)))
        db.execute("INSERT INTO learned VALUES (?, ?, 'user') ON CONFLICT(key) DO UPDATE SET aisle = ?, source = 'user'",
                   (shopping_aisles.key(row[0]), aisle, aisle))
        _bump(db)
    return True


def clear_done(*, path=None):
    """Empty the basket. Returns how many items went."""
    with _LOCK, closing(_connect(path)) as db, db:
        gone = db.execute("DELETE FROM items WHERE done = 1").rowcount
        if gone:
            _bump(db)
    return gone


def tick_names(names, *, path=None):
    """Voice: tick each name off. Returns (ticked names, names not on the list)."""
    ticked, missing = [], []
    with _LOCK, closing(_connect(path)) as db, db:
        rows = [_row(row) for row in db.execute(
            "SELECT id, name, aisle, done, added, done_at, added_by FROM items WHERE done = 0")]
        for name in names:
            found = _match(rows, name)
            if found is None:
                missing.append(name)
                continue
            db.execute("UPDATE items SET done = 1, done_at = ? WHERE id = ?", (time(), found["id"]))
            rows.remove(found)
            ticked.append(found["name"])
        if ticked:
            _bump(db)
    return ticked, missing


def on_list(name, *, path=None):
    """The listed name matching ``name`` (still to buy), or None."""
    return _match([item for item in listing(path)["items"] if not item["done"]], name)


# ---- background aisle sorting --------------------------------------------------

def _start_classifying(names, path):
    threading.Thread(target=classify_pending, args=(names,), kwargs={"path": path},
                     name="shopping-aisles", daemon=True).start()


def classify_pending(names, *, path=None, classify=None):
    """Ask the AI for the aisles of ``names``, remember them and move matching items out of Other."""
    _CLASSIFYING.acquire()  # one AI request at a time; a second batch waits its turn
    try:
        with _LOCK, closing(_connect(path)) as db:
            names = [name for name in dict.fromkeys(names) if not db.execute(
                "SELECT 1 FROM learned WHERE key = ?", (shopping_aisles.key(name),)).fetchone()]
        if not names:
            return 0
        answers = (classify or shopping_aisles.classify_with_ai)(names)
        if not answers:
            return 0
        moved = 0
        with _LOCK, closing(_connect(path)) as db, db:
            for name, aisle in answers.items():
                key = shopping_aisles.key(name)
                db.execute("INSERT OR IGNORE INTO learned VALUES (?, ?, 'ai')", (key, aisle))
                learned = db.execute("SELECT aisle FROM learned WHERE key = ?", (key,)).fetchone()[0]
                for item_id, item_name in db.execute("SELECT id, name FROM items WHERE aisle = ?",
                                                     (shopping_aisles.OTHER,)).fetchall():
                    if shopping_aisles.key(item_name) == key and learned != shopping_aisles.OTHER:
                        db.execute("UPDATE items SET aisle = ? WHERE id = ?", (learned, item_id))
                        moved += 1
            if moved:
                _bump(db)
        return moved
    except (OSError, sqlite3.Error) as error:
        LOGGER.warning("Shopping aisle sorting failed (%s)", type(error).__name__)
        return 0
    finally:
        _CLASSIFYING.release()
