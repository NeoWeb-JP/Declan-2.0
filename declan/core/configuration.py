"""Versioned non-secret server settings; imports never execute household actions."""
import hashlib
import json
import os
import re
import sqlite3
import time

from declan.core import history

FIELDS = {
    'DECLAN_GOOD_MORNING_SCRIPT': 'script', 'DECLAN_GOOD_NIGHT_SCRIPT': 'script',
    'DECLAN_MOVIE_SCRIPT': 'script', 'DECLAN_BEDROOM_MOVIE_SCRIPT': 'script',
    'DECLAN_MOVIE_REMOTE': 'remote', 'DECLAN_BEDROOM_MOVIE_REMOTE': 'remote',
    'DECLAN_WEB_TTS_ENTITY': 'tts', 'DECLAN_MEDIA_SEARCH_AGENT': 'conversation',
    'DECLAN_WEB_ASSIST_PIPELINE': 'pipeline',
    'DECLAN_VISITORS_ENTITY': 'input_boolean',
    'DECLAN_GUEST_MODE_ENTITY': 'input_boolean',
    'DECLAN_GUEST_REGISTER_ENTITY': 'input_text',
    'DECLAN_PROJECTOR_POWER_ENTITY': 'switch',
    'DECLAN_RESIDENT_ONE_NAME': 'display_name',
    'DECLAN_RESIDENT_TWO_NAME': 'display_name',
    'DECLAN_DOG_NAME': 'display_names',
    'DECLAN_CAT_NAME': 'display_names',
    'DECLAN_CHICKEN_NAMES': 'display_names',
}
# Up to eight names separated by commas ("Scout, Rex"); see declan.ha.household_language.
_NAMES = r"[A-Za-z][A-Za-z '-]{0,47}(?:, ?[A-Za-z][A-Za-z '-]{0,47}){0,7}"


def _table(db):
    db.execute('CREATE TABLE IF NOT EXISTS server_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)')


def get(key, default=''):
    if key not in FIELDS:
        return os.environ.get(key, default)
    with history.database() as db:
        _table(db)
        row = db.execute('SELECT value FROM server_settings WHERE key = ?', (key,)).fetchone()
    return row[0] if row and row[0] else os.environ.get(key, default)


def _pattern(domain):
    if domain == 'pipeline':
        return r'[A-Za-z0-9_-]{1,64}'
    if domain == 'display_name':
        return r"[A-Za-z][A-Za-z '-]{0,47}"
    if domain == 'display_names':
        return _NAMES
    return re.escape(domain) + r'\.[a-z0-9_]+'


def valid_value(key, value):
    """True for an empty value or one that fits the setting's kind."""
    domain = FIELDS.get(key)
    return (domain is not None and isinstance(value, str) and len(value) <= 128
            and (not value or bool(re.fullmatch(_pattern(domain), value))))


def saved(key):
    """The value saved in Declan (Settings or an import), or '' when none is."""
    if key not in FIELDS:
        return ''
    with history.database() as db:
        _table(db)
        row = db.execute('SELECT value FROM server_settings WHERE key = ?', (key,)).fetchone()
    return row[0] if row and row[0] else ''


def store(values):
    """Save settings from Settings -> Household together; empty removes the saved value."""
    if not all(valid_value(key, value) for key, value in values.items()):
        raise ValueError('Invalid setting.')
    with history.database() as db:
        _table(db)
        for key, value in values.items():
            if value:
                db.execute('INSERT OR REPLACE INTO server_settings VALUES (?, ?)', (key, value))
            else:
                db.execute('DELETE FROM server_settings WHERE key = ?', (key,))


def _state(db):
    _table(db)
    history._intent_table(db)
    return {'settings': dict(db.execute('SELECT key, value FROM server_settings')),
            'learned_intents': dict(db.execute('SELECT phrase, target FROM learned_intents'))}


def _fingerprint(state):
    return hashlib.sha256(json.dumps(state, sort_keys=True).encode()).hexdigest()


def _environment_snapshot():
    """Bind preview tokens to environment defaults used by imports and recovery."""
    return {key: os.environ.get(key, '') for key in FIELDS}


def _pages():
    """Settings pages kept in their own files: {export key: module with backup, valid_backup and restore}."""
    from declan.ha import entrance_themes
    from declan.turn import household_settings
    return {'household': household_settings, 'entrance_themes': entrance_themes}


def _saved_pages():
    """What's saved on those pages (quiet hours, volumes, themes...). Pages with nothing saved are left out."""
    saved = {name: page.backup() for name, page in _pages().items()}
    return {name: values for name, values in saved.items() if values}


def export(include_learning=False):
    with history.database() as db:
        state = _state(db)
    environment = _environment_snapshot()
    settings = {key: (state['settings'].get(key) or environment[key]) for key in FIELDS}
    document = {'format': 'declan-settings', 'schema_version': 1, 'settings': settings, **_saved_pages()}
    if include_learning:
        document['learned_intents'] = state['learned_intents']
    return document


def validate(document):
    if (not isinstance(document, dict) or set(document) - {'format', 'schema_version', 'settings', 'learned_intents',
                                                                   'household', 'entrance_themes'}
            or document.get('format') != 'declan-settings' or type(document.get('schema_version')) is not int
            or document['schema_version'] != 1 or not isinstance(document.get('settings'), dict)):
        raise ValueError('Choose a supported Declan settings export (version 1).')
    for key, value in document['settings'].items():
        domain = FIELDS.get(key)
        if domain is None or not isinstance(value, str) or len(value) > 128:
            raise ValueError('Unknown or invalid setting. Credentials cannot be imported here.')
        if value and not re.fullmatch(_pattern(domain), value):
            raise ValueError('Invalid entity or pipeline identifier.')
    for name, page in _pages().items():
        if name in document and not page.valid_backup(document[name]):
            raise ValueError('Invalid household settings or entrance themes.')
    aliases = document.get('learned_intents', {})
    if not isinstance(aliases, dict) or len(aliases) > 500:
        raise ValueError('Import up to 500 learned intentions.')
    for phrase, target in aliases.items():
        if (not all(isinstance(item, str) and 0 < len(item) <= 120
                    and not any(ord(char) < 32 for char in item) for item in (phrase, target))
                or history.normalize_phrase(phrase) != phrase or history.normalize_phrase(target) != target
                or phrase == target):
            raise ValueError('Invalid learned intention.')
    return document


def preview(document):
    document = validate(document)
    with history.database() as db:
        state = _state(db)
    return {'expected': _fingerprint({'state': state, 'document': document, 'environment': _environment_snapshot(),
                                      'pages': _saved_pages()}),
            'settings': {**document['settings'], **{name: document[name] for name in _pages() if name in document}},
            'learning_count': len(document.get('learned_intents', {})),
            'replaces_learning': 'learned_intents' in document,
            'notice': 'Check entity IDs for this home. Non-empty imported settings override server environment defaults; empty values use those defaults. '
                      'HA credentials, the Wi-Fi password, speech caches and voice samples are not included.'}


def _apply_pages(document, before):
    """Restore the pages in the document, last. If one fails, the ones already done go back and nothing is imported."""
    done = []
    try:
        for name, page in _pages().items():
            if name in document:
                page.restore(document[name])
                done.append(name)
    except (OSError, sqlite3.Error):
        for name in done:
            _pages()[name].restore(before.get(name, {}))
        raise


def apply(document, expected):
    document = validate(document)
    with history.database() as db:
        state = _state(db)
        environment = _environment_snapshot()
        pages = _saved_pages()
        if not isinstance(expected, str) or expected != _fingerprint({'state': state, 'document': document, 'environment': environment,
                                                                          'pages': pages}):
            raise ValueError('Settings changed since preview. Preview the file again.')
        # Recovery data and all imported changes commit together, or none do.
        db.execute('CREATE TABLE IF NOT EXISTS settings_recovery (id INTEGER PRIMARY KEY, document TEXT)')
        previous = {'format': 'declan-settings', 'schema_version': 1,
                    'settings': {key: (state['settings'].get(key) or environment[key]) for key in FIELDS},
                    'learned_intents': state['learned_intents'], **pages}
        db.execute('INSERT OR REPLACE INTO settings_recovery VALUES (1, ?)', (json.dumps(previous),))
        db.executemany('INSERT OR REPLACE INTO server_settings VALUES (?, ?)', document['settings'].items())
        if 'learned_intents' in document:
            db.execute('DELETE FROM learned_intents')
            db.executemany('INSERT INTO learned_intents VALUES (?, ?)', document['learned_intents'].items())
            db.execute('CREATE TABLE IF NOT EXISTS learned_intent_provenance '
                       '(phrase TEXT PRIMARY KEY, trained_at REAL NOT NULL, source TEXT NOT NULL)')
            db.execute('DELETE FROM learned_intent_provenance')
            db.executemany("INSERT INTO learned_intent_provenance VALUES (?, ?, 'imported')",
                           [(phrase, time.time()) for phrase in document['learned_intents']])
        _apply_pages(document, pages)


def recovery(include_learning=False):
    with history.database() as db:
        exists = db.execute("SELECT 1 FROM sqlite_master WHERE name = 'settings_recovery'").fetchone()
        row = db.execute('SELECT document FROM settings_recovery WHERE id = 1').fetchone() if exists else None
    if not row:
        raise ValueError('No previous settings import is available.')
    document = json.loads(row[0])
    if not include_learning:
        document.pop('learned_intents', None)
    return document
