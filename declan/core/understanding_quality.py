"""VOI-12: how often Declan did not understand, and how often Voice Match knew who spoke.

Read-only summary of retained History. "Not understood" means the saved reply
is the unmatched rephrase prompt, so it counts both local-parser misses and
turns the AI fallback declined. Only spoken or typed requests count; duplicate
Assist captures and internal sources are ignored.
"""
import json
import sqlite3
from collections import Counter
from time import time

from declan.core import history

REQUEST_SOURCES = frozenset({"assist", "browser_voice", "browser_keyboard", "ha_sentence"})
WEEK = 7 * 24 * 60 * 60
TOP_PHRASES = 10


def _named(encoded):
    """True when History saved who spoke (Ground Control Voice Match)."""
    try:
        match = json.loads(encoded) if encoded else None
    except (TypeError, ValueError):
        return False
    return isinstance(match, dict) and isinstance(match.get("name"), str) and match["name"] != "Unknown"


def summary(*, unmatched_reply, now=None, weeks=4):
    """Weekly not-understood rate, top missed phrases and how many satellite requests had a name."""
    if type(weeks) is not int or not 1 <= weeks <= 5:
        raise ValueError("Weeks must be between 1 and 5.")
    now = time() if now is None else now
    start = max(now - weeks * WEEK, now - history.retention_seconds())
    counts = [[0, 0] for _ in range(weeks)]  # [turns, not understood] per week
    missed: Counter[str] = Counter()
    satellite_requests = recognised = 0
    with history.database() as connection:
        rows = connection.execute(
            "SELECT created_at, source, message, reply, outcome, speaker_match FROM turns "
            "WHERE typeof(created_at) IN ('integer', 'real') AND created_at BETWEEN ? AND ?",
            (start, now),
        ).fetchall()
        learned = dict(connection.execute("SELECT phrase, target FROM learned_intents"))
        from declan.ai import general_chat
        conversation = general_chat.week_summary(connection, now=now)
    for created_at, source, message, reply, outcome, speaker_match in rows:
        if source not in REQUEST_SOURCES or outcome in {"duplicate", "ignored"} or not isinstance(message, str):
            continue
        index = int((now - created_at) // WEEK)
        if not 0 <= index < weeks:
            continue
        counts[index][0] += 1
        if isinstance(reply, str) and reply.startswith(unmatched_reply):  # Guest Mode adds a hint
            counts[index][1] += 1
            phrase = history.normalize_phrase(message)
            if 0 < len(phrase) <= 120:
                missed[phrase] += 1
        if source == "assist" and index == 0:
            satellite_requests += 1
            recognised += _named(speaker_match)
    buckets = [{"turns": turns, "not_understood": misses,
                "rate": round(misses / turns, 4) if turns else None}
               for turns, misses in counts]
    return {
        "weeks": buckets,  # index 0 is the last seven days
        "top_not_understood": [
            {"phrase": phrase, "count": count, "learned": phrase in learned}
            for phrase, count in missed.most_common(TOP_PHRASES)
        ],
        "conversation": conversation,
        "trivia": _trivia_spend(now),
        "voice_match": {"satellite_requests": satellite_requests, "recognised": recognised},
    }


def _trivia_spend(now):
    """FUT-73: this month's facts-and-jokes AI spend and its slice."""
    from declan.turn import trivia
    try:
        return trivia.spend_summary(now=now)
    except (OSError, sqlite3.Error):
        return None
