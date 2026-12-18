"""Declan's own shopping list, sorted into supermarket aisles.

The list lives with Declan, not in iCloud or a Home Assistant to-do list, so
it can't be logged out of. Voice ("add milk to the shopping list"), the pantry,
the Shopping page in Home Assistant and the Declan shopping list to-do entity
all read and write this one list.

In the shop, ticking an item puts it "in the basket": it stays on the list,
greyed out at the bottom, until the basket is cleared, so a mis-tap is easy to
undo. Adding something that is already in the basket puts it back on the list.

"2 milk" or "500g mince" is kept as the item and its quantity; adding more of
something adds up. Quantities have their own table, so the previous release
still opens this file after a rollback.

The household can add, rename, reorder and remove aisles. A new one takes the items that belong
in it: those its name covers straight away, then the AI's pick of the known
items, once, in the background. Items someone has moved by hand stay put.
"""
import logging
import sqlite3
import threading
from contextlib import closing
from pathlib import Path
from secrets import token_hex
from time import time

from declan.turn import shopping_aisles, shopping_quantity

LOGGER = logging.getLogger(__name__)
PATH = Path(__file__).resolve().parents[2] / ".data" / "shopping-list.sqlite3"
MAX_ITEMS = 300
MAX_NAME = 80
MAX_AISLES = 30
MAX_AISLE_NAME = 40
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
    db.execute("CREATE TABLE IF NOT EXISTS aisles (name TEXT PRIMARY KEY, position INTEGER NOT NULL)")
    db.execute("CREATE TABLE IF NOT EXISTS aisle_terms (term TEXT PRIMARY KEY, aisle TEXT NOT NULL)")
    db.execute("CREATE TABLE IF NOT EXISTS quantities (id TEXT PRIMARY KEY, quantity TEXT NOT NULL)")
    if not db.execute("SELECT 1 FROM aisles LIMIT 1").fetchone():
        with db:
            _save_aisles(db, shopping_aisles.AISLES)
    return db


def _aisles(db):
    return [row[0] for row in db.execute("SELECT name FROM aisles ORDER BY position")]


def _save_aisles(db, names):
    db.execute("DELETE FROM aisles")
    db.executemany("INSERT INTO aisles VALUES (?, ?)", [(name, position) for position, name in enumerate(names)])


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
    aisles = _aisles(db)
    if row and row[0] in aisles:
        return row[0], True
    guessed = shopping_aisles.guess(name, dict(db.execute("SELECT term, aisle FROM aisle_terms")))
    return (guessed, True) if guessed in aisles else (shopping_aisles.OTHER, False)


def _row(row):
    item_id, name, aisle, done, added, done_at, added_by, quantity = row
    return {"id": item_id, "name": name, "aisle": aisle, "done": bool(done), "added": added,
            "done_at": done_at, "added_by": added_by, "quantity": quantity or ""}


def _rows(db):
    return [_row(row) for row in db.execute(
        "SELECT items.id, name, aisle, done, added, done_at, added_by, quantity "
        "FROM items LEFT JOIN quantities ON quantities.id = items.id")]


def _set_quantity(db, item_id, quantity):
    quantity = shopping_quantity.tidy(quantity)
    if quantity:
        db.execute("INSERT OR REPLACE INTO quantities VALUES (?, ?)", (item_id, quantity))
    else:
        db.execute("DELETE FROM quantities WHERE id = ?", (item_id,))
    return quantity


def _sorted(rows, aisles):
    return sorted(rows, key=lambda item: (item["done"], shopping_aisles.order(item["aisle"], aisles),
                                          item["done_at"] or 0, item["added"]))


def listing(path=None):
    """Every item, to buy first in aisle order, then the basket."""
    with _LOCK, closing(_connect(path)) as db:
        rows = _rows(db)
        revision = (db.execute("SELECT value FROM meta WHERE name = 'revision'").fetchone() or (0,))[0]
        aisles = _aisles(db)
    return {"aisles": aisles, "items": _sorted(rows, aisles), "revision": revision}


def to_buy(path=None):
    """What's still to buy, in aisle order, with quantities: "2 Milk"."""
    return [f"{item['quantity']} {item['name']}".strip() for item in listing(path)["items"] if not item["done"]]


def _match(rows, name):
    wanted = name.casefold()
    exact = [row for row in rows if row["name"].casefold() == wanted]
    if exact:
        return exact[0]
    loose = [row for row in rows if wanted in row["name"].casefold() or row["name"].casefold() in wanted]
    if len(loose) == 1:
        return loose[0]
    plain, quantity = shopping_quantity.split(name)
    return _match(rows, plain) if quantity else None


def add(names, *, added_by="", quantities=True, path=None, start=None):
    """Add each name. Returns [(name, "added" | "already" | "more" | "back")]; "back" was in the basket.

    "more" means its quantity went up. ``quantities=False`` keeps any number as part of the name.
    """
    wanted = []
    for text in names:
        name, quantity = shopping_quantity.split(_tidy(text)) if quantities else (text, "")
        wanted.append((_tidy(name), quantity))
    added_by = added_by if isinstance(added_by, str) and len(added_by) <= 40 else ""
    results, unknown = [], []
    now = time()
    with _LOCK, closing(_connect(path)) as db, db:
        rows = _rows(db)
        for name, quantity in wanted:
            existing = next((row for row in rows if row["name"].casefold() == name.casefold()), None)
            if existing and not existing["done"]:
                if quantity:
                    existing["quantity"] = _set_quantity(
                        db, existing["id"], shopping_quantity.combine(existing["quantity"], quantity))
                results.append((existing["name"], "more" if quantity else "already"))
                continue
            if existing:
                db.execute("UPDATE items SET done = 0, done_at = NULL WHERE id = ?", (existing["id"],))
                existing["done"] = False
                existing["quantity"] = _set_quantity(db, existing["id"], quantity)
                results.append((existing["name"], "back"))
                continue
            if len(rows) >= MAX_ITEMS:
                raise ValueError("The shopping list is full. Clear the basket first.")
            aisle, known = _aisle(db, name)
            item = {"id": token_hex(8), "name": name, "aisle": aisle, "done": False, "added": now,
                    "done_at": None, "added_by": added_by}
            db.execute("INSERT INTO items VALUES (?, ?, ?, 0, ?, NULL, ?)",
                       (item["id"], name, aisle, now, added_by))
            item["quantity"] = _set_quantity(db, item["id"], quantity)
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
        db.execute("DELETE FROM quantities WHERE id = ?", (str(item_id),))
        if changed:
            _bump(db)
    return bool(changed)


def rename(item_id, text, *, path=None, start=None):
    """Change an item from one line of text, as Home Assistant's to-do list does: "3 x milk"."""
    name, quantity = shopping_quantity.split(_tidy(text))
    return edit(item_id, name, quantity, path=path, start=start)


def edit(item_id, name, quantity, *, aisle=None, path=None, start=None):
    """Change an item's name and quantity, and its aisle when given (remembered, as ``move``).

    A new name is sorted into its own aisle, unless someone had put the old one where it is by hand.
    """
    name, item_id, unknown = _tidy(name), str(item_id), False
    with _LOCK, closing(_connect(path)) as db, db:
        row = db.execute("SELECT name, aisle FROM items WHERE id = ?", (item_id,)).fetchone()
        if row is None:
            return False
        old_key, new_key = shopping_aisles.key(row[0]), shopping_aisles.key(name)
        place = row[1]
        if aisle is not None:
            _remember(db, name, aisle)
            place = aisle
        elif new_key != old_key and not db.execute(
                "SELECT 1 FROM learned WHERE key = ? AND source = 'user'", (old_key,)).fetchone():
            place, known = _aisle(db, name)
            unknown = not known
        db.execute("UPDATE items SET name = ?, aisle = ? WHERE id = ?", (name, place, item_id))
        _set_quantity(db, item_id, quantity)
        _bump(db)
    if unknown:
        (start or _start_classifying)([name], path)
    return True


def _remember(db, name, aisle):
    if aisle not in _aisles(db):
        raise ValueError("Unknown aisle.")
    db.execute("INSERT INTO learned VALUES (?, ?, 'user') ON CONFLICT(key) DO UPDATE SET aisle = ?, source = 'user'",
               (shopping_aisles.key(name), aisle, aisle))


def move(item_id, aisle, *, path=None):
    """Put an item in another aisle and remember that for next time."""
    with _LOCK, closing(_connect(path)) as db, db:
        if aisle not in _aisles(db):
            raise ValueError("Unknown aisle.")
        row = db.execute("SELECT name FROM items WHERE id = ?", (str(item_id),)).fetchone()
        if row is None:
            return False
        db.execute("UPDATE items SET aisle = ? WHERE id = ?", (aisle, str(item_id)))
        _remember(db, row[0], aisle)
        _bump(db)
    return True


def _aisle_name(name):
    """(tidied name, whether it's spelt like a built-in one)."""
    name = " ".join(name.split()).strip(" .,'\"") if isinstance(name, str) else ""
    if not name or len(name) > MAX_AISLE_NAME or any(ord(ch) < 32 for ch in name):
        raise ValueError(f"A category name must be 1 to {MAX_AISLE_NAME} characters.")
    built_in = next((aisle for aisle in shopping_aisles.AISLES if aisle.casefold() == name.casefold()), None)
    return built_in or name[:1].upper() + name[1:], built_in is not None


def _place(aisles, name, after):
    """``aisles`` with ``name`` after the named one: "" for first, just before Other when it isn't there."""
    position = 0 if after == "" else aisles.index(after) + 1 if after in aisles else len(aisles)
    position = min(position, aisles.index(shopping_aisles.OTHER))  # Other stays last
    return [*aisles[:position], name, *aisles[position:]]


def _built_in_terms(db, aisle):
    """The word list's items for a built-in aisle that no other aisle has taken over."""
    taken = {row[0] for row in db.execute("SELECT term FROM aisle_terms")}
    return {term for term, current in shopping_aisles.known_terms().items() if current == aisle and term not in taken}


def add_aisle(name, *, after=None, path=None, start=None):
    """Add an aisle after the named one ("" for first; just before Other when not given) and fill it."""
    name, built_in = _aisle_name(name)
    with _LOCK, closing(_connect(path)) as db, db:
        aisles = _aisles(db)
        taken = next((aisle for aisle in aisles if aisle.casefold() == name.casefold()), None)
        if taken:
            raise ValueError(f"{taken} is already a category.")
        if len(aisles) >= MAX_AISLES:
            raise ValueError(f"You can have up to {MAX_AISLES} categories. Remove one first.")
        _save_aisles(db, _place(aisles, name, after))
        # Its items may have gone with it when it was renamed; then it's filled like any new one.
        built_in = built_in and bool(_built_in_terms(db, name))
        if built_in:
            # Back again: its own word list applies, over anything the AI chose while it was gone.
            for (key,) in db.execute("SELECT key FROM learned WHERE source = 'ai'").fetchall():
                if shopping_aisles.guess(key) == name:
                    db.execute("DELETE FROM learned WHERE key = ?", (key,))
        else:
            _give_terms(db, name, shopping_aisles.terms_for_name(name, _terms(db)))
        _fill(db, name)
        _bump(db)
    if not built_in:
        (start or _start_learning)(name, path)
    return name


def edit_aisle(aisle, name, *, after=None, path=None, start=None):
    """Rename an aisle and, with ``after``, move it in the shop order. False if it isn't there.

    Everything in it, and everything remembered for it, goes with it. One the household added also
    takes the items its new name covers, as when it was added.
    """
    if aisle == shopping_aisles.OTHER:
        raise ValueError("Other can't be changed: it holds items Declan can't place.")
    name, _ = _aisle_name(name)
    renamed = name != aisle
    refill = name.casefold() != aisle.casefold() and aisle not in shopping_aisles.AISLES
    with _LOCK, closing(_connect(path)) as db, db:
        aisles = _aisles(db)
        if aisle not in aisles:
            return False
        others = [value for value in aisles if value != aisle]
        taken = next((value for value in others if value.casefold() == name.casefold()), None)
        if taken:
            raise ValueError(f"{taken} is already a category.")
        if after is None or after in (aisle, name):  # stays where it is
            aisles[aisles.index(aisle)] = name
        else:
            aisles = _place(others, name, after)
        _save_aisles(db, aisles)
        if renamed:
            terms = _built_in_terms(db, aisle)
            db.execute("UPDATE aisle_terms SET aisle = ? WHERE aisle = ?", (name, aisle))
            db.executemany("INSERT INTO aisle_terms VALUES (?, ?)", [(term, name) for term in terms])
            db.execute("UPDATE learned SET aisle = ? WHERE aisle = ?", (name, aisle))
            db.execute("UPDATE items SET aisle = ? WHERE aisle = ?", (name, aisle))
        if refill:
            _give_terms(db, name, shopping_aisles.terms_for_name(name, _terms(db)))
            _fill(db, name)
        _bump(db)
    if refill:
        (start or _start_learning)(name, path)
    return True


def remove_aisle(name, *, path=None, start=None):
    """Remove an aisle and what was remembered for it; its items are sorted again. False if it isn't there."""
    if name == shopping_aisles.OTHER:
        raise ValueError("Other can't be removed: it holds items Declan can't place.")
    unknown = []
    with _LOCK, closing(_connect(path)) as db, db:
        aisles = _aisles(db)
        if name not in aisles:
            return False
        _save_aisles(db, [aisle for aisle in aisles if aisle != name])
        db.execute("DELETE FROM learned WHERE aisle = ?", (name,))
        db.execute("DELETE FROM aisle_terms WHERE aisle = ?", (name,))
        for item_id, item_name in db.execute("SELECT id, name FROM items WHERE aisle = ?", (name,)).fetchall():
            aisle, known = _aisle(db, item_name)
            db.execute("UPDATE items SET aisle = ? WHERE id = ?", (aisle, item_id))
            if not known:
                unknown.append(item_name)
        _bump(db)
    if unknown:
        (start or _start_classifying)(unknown, path)
    return True


def _terms(db):
    """{known item: the aisle it's in now}, from the word list and the AI's past answers."""
    terms = shopping_aisles.known_terms()
    terms.update(db.execute("SELECT term, aisle FROM aisle_terms"))
    terms.update(db.execute("SELECT key, aisle FROM learned WHERE source = 'ai'"))
    return terms


def _give_terms(db, aisle, terms):
    """Add ``terms`` to the known items that belong in ``aisle``."""
    for term in terms:
        db.execute("INSERT OR REPLACE INTO aisle_terms VALUES (?, ?)", (term, aisle))
        db.execute("UPDATE learned SET aisle = ? WHERE key = ? AND source = 'ai'", (aisle, term))


def _fill(db, aisle):
    """Move the listed items that now belong in ``aisle`` into it. Returns how many moved."""
    moved = 0
    for item_id, name, current in db.execute("SELECT id, name, aisle FROM items").fetchall():
        if current != aisle and _aisle(db, name)[0] == aisle:
            db.execute("UPDATE items SET aisle = ? WHERE id = ?", (aisle, item_id))
            moved += 1
    return moved


def clear_done(*, path=None):
    """Empty the basket. Returns how many items went."""
    with _LOCK, closing(_connect(path)) as db, db:
        gone = db.execute("DELETE FROM items WHERE done = 1").rowcount
        db.execute("DELETE FROM quantities WHERE id NOT IN (SELECT id FROM items)")
        if gone:
            _bump(db)
    return gone


def tick_names(names, *, path=None):
    """Voice: tick each name off. Returns (ticked names, names not on the list)."""
    ticked, missing = [], []
    with _LOCK, closing(_connect(path)) as db, db:
        rows = [row for row in _rows(db) if not row["done"]]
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


def _start_learning(aisle, path):
    threading.Thread(target=learn_aisle, args=(aisle,), kwargs={"path": path},
                     name="shopping-aisles", daemon=True).start()


def learn_aisle(aisle, *, path=None, learn=None):
    """Ask the AI, once, which known items belong in a new aisle, and move them. Returns how many moved."""
    with _CLASSIFYING:
        try:
            with _LOCK, closing(_connect(path)) as db:
                terms = _terms(db)
            # Offer everything, including what its name already took; those show the aisle they came from.
            before = shopping_aisles.known_terms()
            terms = {term: before.get(term, shopping_aisles.OTHER) if current == aisle else current
                     for term, current in terms.items()}
            chosen = (learn or shopping_aisles.learn_with_ai)(aisle, terms)
            if not chosen:
                return 0
            with _LOCK, closing(_connect(path)) as db, db:
                if aisle not in _aisles(db):
                    return 0  # removed while the AI was thinking
                _give_terms(db, aisle, chosen | shopping_aisles.terms_for_name(aisle, terms))
                moved = _fill(db, aisle)
                if moved:
                    _bump(db)
            return moved
        except (OSError, sqlite3.Error) as error:
            LOGGER.warning("Filling a new shopping aisle failed (%s)", type(error).__name__)
            return 0


def classify_pending(names, *, path=None, classify=None):
    """Ask the AI for the aisles of ``names``, remember them and move matching items out of Other."""
    _CLASSIFYING.acquire()  # one AI request at a time; a second batch waits its turn
    try:
        with _LOCK, closing(_connect(path)) as db:
            names = [name for name in dict.fromkeys(names) if not db.execute(
                "SELECT 1 FROM learned WHERE key = ?", (shopping_aisles.key(name),)).fetchone()]
            aisles = _aisles(db)
        if not names:
            return 0
        answers = classify(names) if classify else shopping_aisles.classify_with_ai(names, aisles=aisles)
        if not answers:
            return 0
        moved = 0
        with _LOCK, closing(_connect(path)) as db, db:
            aisles = _aisles(db)
            for name, aisle in answers.items():
                if aisle not in aisles:
                    continue  # removed while the AI was thinking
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
