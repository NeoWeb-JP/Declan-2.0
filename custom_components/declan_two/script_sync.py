"""HA sync (FUT-62, #834): keep the Declan scripts and automations in the repo and in HA in step.

Home Assistant is the master. The integration ships the repo's versions of the
scripts Declan relies on (``declan_scripts/*.script.yaml``, identical to
``home_assistant/`` in the repo) and compares each with the live script that
has the same alias. Formatting does not count: both sides are parsed and
whitespace inside text is collapsed before comparing.

Automations (``*.automation.yaml``) work the same way but are matched by their
``id`` first, then by alias. The id itself is never compared.

The repo is public, so values that identify the household are stored as
placeholders (``CAR_ID``; see PRIVATE). HA's values are looked up locally:
``mask`` hides them before anything is compared or shown, ``fill`` puts them
back before anything is written to HA.

Security, backup, webhook and "nobody's home" automations are left out on purpose.

The last version seen in sync is remembered (HA storage), so the integration
can tell which side changed:

- in_sync: they match.
- ha_changed: HA was edited since the last sync. HA is master, so the repo
  needs updating: the panel offers the live YAML to pass on.
- repo_changed: a Declan release changed the script and HA hasn't been
  edited: "Apply in HA" writes it (after confirmation, with a backup).
- both_changed: both moved. HA wins; the panel shows the differences.
- different: they differ and there's no earlier sync to compare with. HA wins.
- missing: not in HA yet; "Apply in HA" creates it.

This module holds the pure logic; script_sync_view.py does the HA I/O.
"""
import difflib
import hashlib
import json
import re
from collections.abc import Mapping

STATES = ("in_sync", "ha_changed", "repo_changed", "both_changed", "different", "missing")
_SPACE = re.compile(r"\s+")
# placeholder -> pattern finding its value among entity ids and "notify.<service>" names.
PRIVATE = {
    "CAR_ID": re.compile(r"sensor\.([a-hj-npr-z0-9]{17})_battery"),
    "CHARGER_ID": re.compile(r"binary_sensor\.(psl_\d+)_cable_status"),
    "WASTE_CALENDAR_ID": re.compile(r"calendar\.(waste_collection_schedule_\w+)"),
    "EDDS_PHONE_ID": re.compile(r"notify\.mobile_app_(\w*edd\w*)"),
}
CHARGER_ENTRY = "CHARGER_ENTRY_ID"


def private_values(names, charger_entries=()):
    """{placeholder: value} for this household. A placeholder with no single match is left out."""
    names = list(names)
    found = {key: {match[1] for name in names if (match := pattern.fullmatch(name))}
             for key, pattern in PRIVATE.items()}
    found[CHARGER_ENTRY] = set(charger_entries)
    return {key: next(iter(values)) for key, values in found.items() if len(values) == 1}


def _replace(value, pairs):
    if isinstance(value, Mapping):
        return {_replace(key, pairs): _replace(item, pairs) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_replace(item, pairs) for item in value]
    if isinstance(value, str):
        for old, new in pairs:
            value = value.replace(old, new)
    return value


def mask(config, values):
    return _replace(config, [(value, key) for key, value in values.items()])


def fill(config, values):
    """The repo version with this household's values. ValueError if one is unknown."""
    filled = _replace(config, list(values.items()))
    text = json.dumps(filled, default=str)
    if missing := [key for key in (*PRIVATE, CHARGER_ENTRY) if key in text]:
        raise ValueError("No value in Home Assistant for " + ", ".join(missing))
    return filled


def normalise(value):
    """Parsed YAML -> a form where formatting-only differences disappear."""
    if isinstance(value, Mapping):
        return {str(key): normalise(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [normalise(item) for item in value]
    if isinstance(value, str):
        return _SPACE.sub(" ", value).strip()
    return value


def fingerprint(config):
    if config is None:
        return None
    text = json.dumps(normalise(config), sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def slug(text):
    return re.sub(r"[^a-z0-9]+", "_", str(text).casefold()).strip("_")


def object_id(alias, live_aliases):
    """The live script with this alias (case-insensitive), else the alias slug."""
    wanted = str(alias).casefold().strip()
    for entity_object_id, live_alias in sorted(live_aliases.items()):
        if isinstance(live_alias, str) and live_alias.casefold().strip() == wanted:
            return entity_object_id
    return slug(alias)


def state(repo_config, live_config, baseline):
    """One script's sync state. ``baseline`` is {"repo": hash, "ha": hash} or None."""
    repo, live = fingerprint(repo_config), fingerprint(live_config)
    if live is None:
        return "missing"
    if repo == live:
        return "in_sync"
    if not isinstance(baseline, Mapping) or not baseline.get("repo") or not baseline.get("ha"):
        return "different"
    repo_moved, ha_moved = repo != baseline["repo"], live != baseline["ha"]
    if repo_moved and ha_moved:
        return "both_changed"
    if repo_moved:
        return "repo_changed"
    if ha_moved:
        return "ha_changed"
    return "different"


def unified_diff(repo_yaml, live_yaml, name):
    lines = difflib.unified_diff(
        repo_yaml.splitlines(keepends=True), live_yaml.splitlines(keepends=True),
        fromfile=f"repo/{name}", tofile=f"home-assistant/{name}", n=2)
    text = "".join(lines)
    return text[:20000]


def is_automation(name):
    return name.endswith(".automation.yaml")


def comparable(name, config):
    """An automation without its id, which HA may have assigned differently."""
    if config is None or not is_automation(name):
        return config
    return {key: value for key, value in config.items() if key != "id"}


def automation_id(alias, config, live):
    """The live automation with the repo's id, else one with the same alias, else the repo's id."""
    wanted = str(config.get("id") or slug(alias))
    if wanted in live:
        return wanted
    for key, value in sorted(live.items()):
        if isinstance(value[0], str) and value[0].casefold().strip() == str(alias).casefold().strip():
            return key
    return wanted


def automation_report(repo, live, baselines):
    """As ``report``; live: {automation id: (alias, config, entity_id)}."""
    rows = []
    for name, (alias, config) in sorted(repo.items()):
        target = automation_id(alias, config, live)
        live_config, entity_id = live.get(target, (None, None, None))[1:]
        mine, theirs = comparable(name, config), comparable(name, live_config)
        rows.append({
            "file": name, "alias": alias, "target": target,
            "entity_id": entity_id or "automation." + slug(alias),
            "state": state(mine, theirs, baselines.get(name)),
            "repo_hash": fingerprint(mine), "ha_hash": fingerprint(theirs),
        })
    return rows


def report(repo, live, baselines):
    """repo: {file: (alias, config)}; live: {object_id: (alias, config)}; baselines: {file: {...}}.

    Returns rows for the panel, without YAML (the view adds YAML and diffs).
    """
    live_aliases = {key: value[0] for key, value in live.items()}
    rows = []
    for name, (alias, config) in sorted(repo.items()):
        target = object_id(alias, live_aliases)
        live_config = live.get(target, (None, None))[1]
        rows.append({
            "file": name, "alias": alias, "target": target, "entity_id": "script." + target,
            "state": state(config, live_config, baselines.get(name)),
            "repo_hash": fingerprint(config), "ha_hash": fingerprint(live_config),
        })
    return rows


def merge_script(existing, target, config):
    """scripts.yaml content (parsed) with ``target`` replaced by ``config``."""
    if existing is None:
        existing = {}
    if not isinstance(existing, Mapping):
        raise ValueError("scripts.yaml is not a mapping of scripts")  # noqa: TRY004 - reported as a write failure
    merged = dict(existing)
    merged[target] = config
    return merged


def merge_automation(existing, target, config):
    """automations.yaml content (parsed) with the automation ``target`` replaced, or added at the end."""
    if existing is None:
        existing = []
    if not isinstance(existing, list):
        raise ValueError("automations.yaml is not a list of automations")  # noqa: TRY004 - reported as a write failure
    config = {**config, "id": target}
    found = [index for index, item in enumerate(existing)
             if isinstance(item, Mapping) and str(item.get("id")) == target]
    if len(found) > 1:
        raise ValueError("automations.yaml has that id more than once")
    merged = list(existing)
    if found:
        merged[found[0]] = config
    else:
        merged.append(config)
    return merged
