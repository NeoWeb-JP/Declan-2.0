"""A temperature set on a satellite is held; the Hive script's own changes, boosts and late echoes aren't."""
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from jinja2.sandbox import SandboxedEnvironment

TEXT = (Path(__file__).resolve().parents[1] / "home_assistant/hive_manual_changes.automation.yaml").read_text()
NOW = datetime(2027, 1, 2, 18, 0, tzinfo=timezone.utc)
OLD = NOW - timedelta(hours=2)


def templates(start, end):
    """The block templates between two markers (no YAML parser: CI only installs Jinja2)."""
    lines = TEXT[TEXT.index(start):TEXT.index(end)].splitlines()
    found: list[list[str]] = []
    block: tuple[int, list[str]] | None = None
    for line in lines:
        if line.endswith(": |-"):
            block = (len(line) - len(line.lstrip()), [])
            found.append(block[1])
        elif block and len(line) - len(line.lstrip()) > block[0]:
            block[1].append(line.strip())
        else:
            block = None
    return ["\n".join(part) for part in found]


CONDITIONS = templates("conditions:", "actions:")
MINUTES, = templates("actions:", "mode:")


def climate(temperature, *, preset="none", context="other", user=None, state="heat"):
    return SimpleNamespace(state=state, attributes={"temperature": temperature, "preset_mode": preset},
                           context=SimpleNamespace(id=context, user_id=user))


class House:
    def __init__(self):
        self.items: dict[str, Any] = {}
        self.set("sensor.hive_schedule_temperature", "19")
        self.set("input_number.hive_held_temperature", "20.0")
        self.set("timer.hive_manual_hold", "idle")
        self.set("timer.hive_boost_guard", "idle")
        self.set("script.hive_heating_control", "off")
        self.set("schedule.hive_comfort_schedule", "on", next_event=NOW + timedelta(hours=4, minutes=30))
        self.set("schedule.hive_workday_schedule", "off", next_event=NOW + timedelta(days=2))

    def set(self, entity, state, *, changed=OLD, **attributes):
        self.items[entity] = SimpleNamespace(state=state, last_changed=changed, last_updated=changed, attributes=attributes,
                                             context=SimpleNamespace(id="script-run"))

    def render(self, text, **values):
        house = self

        class Domain:
            def __init__(self, name):
                self.name = name

            def __getattr__(self, item):
                return house.items.get(f"{self.name}.{item}")

        class States:
            def __call__(self, entity):
                return house.items[entity].state if entity in house.items else "unknown"

            unsafe_callable = alters_data = False  # the sandbox asks

            def __getattr__(self, name):
                return Domain(name)

        def is_number(value):
            try:
                float(value)
            except (TypeError, ValueError):
                return False
            return True

        environment = SandboxedEnvironment()
        environment.tests["is_number"] = is_number
        environment.globals.update(
            states=States(), now=lambda: NOW, timedelta=timedelta, is_number=is_number,
            is_state=lambda entity, state: States()(entity) == state,
            state_attr=lambda entity, name: house.items[entity].attributes.get(name) if entity in house.items else None,
            as_datetime=lambda value, default=None: value if isinstance(value, datetime) else datetime.fromisoformat(value),
            as_local=lambda value: value if value.tzinfo else value.replace(tzinfo=timezone.utc))
        return environment.from_string(text).render(**values).strip()

    def holds(self, before, after):
        trigger = SimpleNamespace(from_state=before, to_state=after)
        return all(self.render(text, trigger=trigger) == "True" for text in CONDITIONS)


class HiveManualChangeTests(unittest.TestCase):
    def setUp(self):
        self.house = House()
        self.assertEqual(len(CONDITIONS), 4)

    def test_a_change_on_a_satellite_is_held(self):
        self.assertTrue(self.house.holds(climate(19), climate(21, user="kiosk")))
        self.house.set("sensor.hive_schedule_temperature", "19", changed=NOW)  # even just after a schedule change
        self.assertTrue(self.house.holds(climate(19), climate(21, user="kiosk")))

    def test_the_hive_app_or_thermostat_is_held(self):
        self.assertTrue(self.house.holds(climate(19), climate(21)))

    def test_a_second_change_replaces_the_first(self):
        self.house.set("timer.hive_manual_hold", "active", changed=NOW)
        self.assertTrue(self.house.holds(climate(20), climate(19, user="kiosk")))
        self.assertFalse(self.house.holds(climate(19), climate(20, user="kiosk")))  # already held at 20

    def test_the_scripts_own_changes_are_not_held(self):
        self.assertFalse(self.house.holds(climate(21), climate(19)))
        self.assertFalse(self.house.holds(climate(19), climate(22.5, context="script-run", user="declan")))

    def test_an_old_reading_after_a_change_is_not_held(self):
        for entity, state in (("sensor.hive_schedule_temperature", "19"), ("timer.hive_manual_hold", "idle"),
                              ("timer.hive_boost_guard", "idle")):
            self.house = House()
            self.house.set(entity, state, changed=NOW - timedelta(minutes=1))
            self.assertFalse(self.house.holds(climate(19), climate(16)), entity)

    def test_boosts_and_gaps_are_ignored(self):
        self.assertFalse(self.house.holds(climate(19), climate(22, preset="boost", user="kiosk")))
        self.assertFalse(self.house.holds(climate(22, preset="boost"), climate(16, user="kiosk")))
        self.assertFalse(self.house.holds(climate(None, state="unavailable"), climate(16)))
        self.assertFalse(self.house.holds(None, climate(16)))
        self.house.set("timer.hive_boost_guard", "active")
        self.assertFalse(self.house.holds(climate(19), climate(22, user="kiosk")))

    def test_held_until_the_next_schedule_change(self):
        self.assertEqual(self.house.render(MINUTES), "270")
        self.house.set("schedule.hive_comfort_schedule", "on", next_event=NOW + timedelta(minutes=5))
        self.assertEqual(self.house.render(MINUTES), "60")  # an hour at least
        self.house.set("sensor.declan_heating_schedule", "19", changed=NOW, until="2027-01-02T20:00")
        self.assertEqual(self.house.render(MINUTES), "120")


if __name__ == "__main__":
    unittest.main()
