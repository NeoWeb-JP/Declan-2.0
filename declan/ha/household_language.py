"""Safely substitute configured household display names in built-in spoken lines.

People: {resident_one} (the cook) and {resident_two}.
Pets: each setting may list several names separated by commas ("Scout, Rex").
{pet_dog} and {pet_cat} say one of them, picked afresh for each line, so a
second dog or cat gets a turn. {chicken} says one chicken; {chickens} says the
whole flock ("Henrietta, Mabel and Doris"). Lines that use {chickens} are
written so they read right for one name or several.
"""

import re
import secrets
import sqlite3

from declan.core import configuration

# token: (setting, generic wording, "one" picks a single name, "all" lists them)
SETTINGS = {
    "{resident_one}": ("DECLAN_RESIDENT_ONE_NAME", "the cook", "one"),
    "{resident_two}": ("DECLAN_RESIDENT_TWO_NAME", "your partner", "one"),
    "{pet_dog}": ("DECLAN_DOG_NAME", "the dog", "one"),
    "{pet_cat}": ("DECLAN_CAT_NAME", "the cat", "one"),
    "{chicken}": ("DECLAN_CHICKEN_NAMES", "one of the chickens", "one"),
    "{chickens}": ("DECLAN_CHICKEN_NAMES", "the chickens", "all"),
}
NAME = re.compile(r"[A-Za-z][A-Za-z '-]{0,47}\Z")
MAX_NAMES = 8
_TOKEN = re.compile("|".join(re.escape(token) for token in SETTINGS))
_SENTENCE_START = re.compile(r"(?:\A|[.!?]\s+)\Z")


def names(value):
    """The valid names in a setting ("Scout, Rex"), or [] if any part is unsafe."""
    if not isinstance(value, str):
        return []
    parts = [part.strip() for part in value.split(",")]
    if not 0 < len(parts) <= MAX_NAMES or not all(NAME.fullmatch(part) for part in parts):
        return []
    return parts


def spoken_list(items):
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def _configured(key):
    try:
        supplied = configuration.get(key, "")
    except (OSError, sqlite3.Error):
        supplied = ""
    return names(supplied.strip() if isinstance(supplied, str) else "")


def render(line):
    """Read names only for the current line, falling back to impersonal text."""
    if not isinstance(line, str) or not _TOKEN.search(line):
        return line
    chosen = {}
    for token, (key, fallback, how) in SETTINGS.items():
        if token not in line:
            continue
        found = _configured(key)
        if not found:
            chosen[token] = fallback
        elif how == "all":
            chosen[token] = spoken_list(found)
        else:
            chosen[token] = secrets.choice(found)  # the same token says the same name throughout one line

    def replace(match):
        text = chosen[match.group(0)]
        # "the dog wants breakfast" at the start of a sentence becomes "The dog wants breakfast".
        return text[:1].upper() + text[1:] if _SENTENCE_START.search(line[:match.start()]) else text
    return _TOKEN.sub(replace, line)
