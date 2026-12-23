"""Settings kept in their own files, for the settings export, import and undo.

Each page has three functions:

- ``backup()``: what's saved on it as plain JSON, or {} when nothing is. Reading
  it never creates a file.
- ``valid(values)``: whether an import's section can be restored whole.
- ``restore(values)``: replace what's saved with it; {} puts the page back to
  "nothing saved". Only called with values that passed ``valid``.

Credentials (the Wi-Fi password, iCloud, 20i, QuickBooks, Spotify and AI keys)
are never included.
"""
import json
import os
import re
import sqlite3
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from typing import Any

PLAYLIST_LISTS = ("manual", "favourites", "excluded")
_CATEGORY = re.compile(r"[a-z][a-z0-9_]{0,39}")
_ROOM_LIMIT = 100


def _write(path, values):
    """Save atomically; nothing to save removes the file."""
    path = Path(path)
    if not values:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(values, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def _read(path):
    try:
        values = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return values if isinstance(values, dict) else {}


# ---------- Settings -> Household ----------

def _household():
    from declan.turn import household_settings
    return SimpleNamespace(backup=household_settings.backup, valid=household_settings.valid_backup,
                           restore=household_settings.restore)


def _entrance_themes():
    from declan.ha import entrance_themes
    return SimpleNamespace(backup=entrance_themes.backup, valid=entrance_themes.valid_backup,
                           restore=entrance_themes.restore)


def _personality():
    from declan.turn import personality_dials as page

    def valid(values):
        return values == {} or (isinstance(values, dict) and set(values) == set(page.AUDIENCES)
                                and all(page._valid_set(values[audience]) for audience in page.AUDIENCES))

    def backup():
        values = {key: value for key, value in _read(page.PATH).items() if key in page.AUDIENCES}
        return values if valid(values) else {}

    def restore(values):
        # save() also forgets the lines written for other sliders, as it does from the page itself.
        page.save(values or page.DEFAULTS)
        if not values:
            _write(page.PATH, {})
    return SimpleNamespace(backup=backup, valid=valid, restore=restore)


def _house_info():
    from declan.ha import house_info as page

    def valid(values):
        return isinstance(values, dict) and all(key in page.DEFAULTS and page._valid(key, value)
                                                for key, value in values.items())

    def backup():
        return {key: value for key, value in _read(page.PATH).items() if valid({key: value})}
    return SimpleNamespace(backup=backup, valid=valid, restore=lambda values: _write(page.PATH, values))


def _heating():
    from declan.ha import heating as page

    def valid(values):
        return isinstance(values, dict) and all(key in page.DEFAULTS and page._valid(key, value)
                                                for key, value in values.items())

    def backup():
        return {key: value for key, value in _read(page.SETTINGS_PATH).items() if valid({key: value})}

    def restore(values):
        with page._FILE_LOCK:
            _write(page.SETTINGS_PATH, values)
    return SimpleNamespace(backup=backup, valid=valid, restore=restore)


def _usuals():
    from declan.turn import usual as page

    def row_ok(row):
        if not isinstance(row, dict) or set(row) != {"person", "room", "window", "steps"} or row["window"] not in page.WINDOWS:
            return False
        steps = row["steps"]
        try:
            return (isinstance(steps, list) and all(isinstance(step, str) for step in steps)
                    and page.person_key(row["person"]) == row["person"] and page.room_key(row["room"]) == row["room"]
                    and 0 < len(steps) <= page.MAX_STEPS and all(page.steps_from(step) for step in steps))
        except ValueError:
            return False

    def valid(values):
        if values == {}:
            return True
        rows = values.get("rows") if isinstance(values, dict) and set(values) == {"rows"} else None
        return (isinstance(rows, list) and len(rows) <= page.MAX_USUALS and all(row_ok(row) for row in rows)
                and len({(row["person"], row["room"], row["window"]) for row in rows}) == len(rows))

    def backup():
        if not Path(page.PATH).exists():
            return {}
        rows = [{"person": row.get("person", ""), "room": row["room"], "window": row["window"], "steps": row["steps"]}
                for row in page.listing()]
        rows = [row for row in rows if row_ok(row)]
        return {"rows": rows} if rows else {}

    def restore(values):
        from time import time
        with closing(page._connect()) as db, db:
            db.execute("DELETE FROM usuals")
            db.executemany("INSERT INTO usuals VALUES (?, ?, ?, ?, ?)",
                           [(row["person"], row["room"], row["window"], json.dumps(row["steps"]), time())
                            for row in values.get("rows", [])])
    return SimpleNamespace(backup=backup, valid=valid, restore=restore)


# ---------- Music ----------

def _media_players():
    from declan.music import approved_media_players as page

    def valid(values):
        return (isinstance(values, dict) and len(values) <= _ROOM_LIMIT
                and all(isinstance(room, str) and 0 < len(room.strip()) and len(room) <= 80
                        and isinstance(entity, str) and page.ENTITY.fullmatch(entity) for room, entity in values.items()))

    def backup():
        try:
            values = page.load() or {}
        except (OSError, ValueError):
            return {}
        return values if valid(values) else {}

    def restore(values):
        if values:
            page.save(values)
        else:
            page.config_path().unlink(missing_ok=True)
    return SimpleNamespace(backup=backup, valid=valid, restore=restore)


def _playlists():
    """The playlists people chose, liked or blocked per category, and blocked artists. What Declan found himself
    isn't included: the next refresh finds it again."""
    from declan.music import music, spotify_playlists as page

    def artists():
        if not Path(music.PREFERENCES).exists():
            return {}
        from declan.music import music_extras
        return music_extras.blocked_artists()

    def valid(values):
        if values == {}:
            return True
        if not isinstance(values, dict) or set(values) != {"categories", "blocked_artists"}:
            return False
        categories, blocked = values["categories"], values["blocked_artists"]
        return (isinstance(categories, dict) and len(categories) <= 50 and isinstance(blocked, dict) and len(blocked) <= 1000
                and all(isinstance(text, str) and 0 < len(text) <= 200 for pair in blocked.items() for text in pair)
                and all(isinstance(name, str) and _CATEGORY.fullmatch(name) and isinstance(item, dict)
                        and set(item) == {*PLAYLIST_LISTS, "titles"}
                        and all(isinstance(item[key], list) and len(item[key]) <= 200
                                and all(isinstance(uri, str) and page.canonical(uri) == uri for uri in item[key])
                                for key in PLAYLIST_LISTS)
                        and isinstance(item["titles"], dict)
                        and all(isinstance(title, str) and len(title) <= 160 and page.canonical(uri) == uri
                                for uri, title in item["titles"].items())
                        for name, item in categories.items()))

    def backup():
        categories: dict[str, Any] = {}
        if page.catalogue_path().exists():
            try:
                catalogue = page.load()
            except (OSError, ValueError):
                catalogue = {}
            for name, item in catalogue.items():
                chosen = {key: item[key] for key in PLAYLIST_LISTS}
                uris = {uri for values in chosen.values() for uri in values}
                if uris or name not in page.CATEGORIES:
                    categories[name] = {**chosen, "titles": {uri: title for uri, title in item["titles"].items() if uri in uris}}
        blocked = artists()
        return {"categories": categories, "blocked_artists": blocked} if categories or blocked else {}

    def restore(values):
        from declan.music import music_extras
        categories = values.get("categories", {})
        with page.RUNTIME.lock:
            catalogue = page.load() if page.catalogue_path().exists() else {}
            merged = {}
            for name in dict.fromkeys((*page.CATEGORIES, *categories)):
                found = catalogue.get(name, {})
                chosen = categories.get(name, {"titles": {}, **{key: [] for key in PLAYLIST_LISTS}})
                merged[name] = {**{key: chosen[key] for key in PLAYLIST_LISTS}, "discovered": found.get("discovered", []),
                                "titles": {**found.get("titles", {}), **chosen["titles"]}}
            if categories or page.catalogue_path().exists():
                page.save(page.normalize(merged))
        wanted = values.get("blocked_artists", {})
        if wanted or artists():
            music_extras.blocked_artists()  # makes sure the table is there
            with music.preference_db() as db:
                db.execute("DELETE FROM blocked_artists")
                db.executemany("INSERT INTO blocked_artists VALUES (?, ?)", list(wanted.items()))
    return SimpleNamespace(backup=backup, valid=valid, restore=restore)


# Export key -> page, in the order an import restores them.
PAGES = {"household": _household, "entrance_themes": _entrance_themes, "personality": _personality,
         "house_info": _house_info, "heating": _heating, "usuals": _usuals, "media_players": _media_players,
         "playlists": _playlists}


def saved():
    """{key: what's saved}, without the pages that have nothing saved."""
    found = {name: page().backup() for name, page in PAGES.items()}
    return {name: values for name, values in found.items() if values}


def validate(document):
    for name, page in PAGES.items():
        if name in document and not page().valid(document[name]):
            raise ValueError(f"The {name.replace('_', ' ')} settings in this file aren't valid.")


def before(document, current):
    """What to keep for the undo file: the pages in use, and {} for ones this import adds."""
    return {**{name: {} for name in PAGES if name in document}, **current}


def restore(document, current):
    """Restore every page in the document. If one fails, the others go back and the error is raised."""
    done = []
    try:
        for name, page in PAGES.items():
            if name in document:
                done.append(name)  # before restoring: a page that failed half way is put back too
                page().restore(document[name])
    except (OSError, ValueError, sqlite3.Error):
        for name in done:
            try:
                PAGES[name]().restore(current.get(name, {}))
            except (OSError, ValueError, sqlite3.Error):
                continue  # put back as much as possible
        raise
