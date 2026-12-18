"""The Home Assistant side of Declan's shopping list: the page's proxy, the to-do entity and the panel."""
import ast
import asyncio
import enum
import importlib.util
import json
import sys
import unittest
from pathlib import Path
from types import ModuleType, SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
INTEGRATION = ROOT / "custom_components" / "declan_two"
ITEM = "0123456789abcdef"
LISTING = {"aisles": ["Fruit & Veg", "Other"], "revision": 3, "items": [
    {"id": ITEM, "name": "Bananas", "aisle": "Fruit & Veg", "done": False, "added_by": "Edd", "added": 1.0},
    {"id": "fedcba9876543210", "name": "Milk", "aisle": "Dairy & Eggs", "done": True, "added_by": "", "added": 2.0}]}


class Response:
    def __init__(self, status, payload):
        self.status, self.payload = status, payload

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def json(self, content_type=None):
        return self.payload


class Session:
    def __init__(self, status=200, payload=LISTING, error=None):
        self.status, self.payload, self.error, self.calls = status, payload, error, []

    def _go(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs.get("json"), kwargs.get("headers")))
        if self.error:
            raise self.error
        return Response(self.status, self.payload)

    def get(self, url, **kwargs):
        return self._go("GET", url, **kwargs)

    def post(self, url, **kwargs):
        return self._go("POST", url, **kwargs)


def load(name, session_box):
    """Import an integration module against small stand-ins for aiohttp and Home Assistant."""
    stubs = {}

    def module(name, **attrs):
        stubs[name] = ModuleType(name)
        for key, value in attrs.items():
            setattr(stubs[name], key, value)
        return stubs[name]

    class ClientError(Exception):
        pass
    web = SimpleNamespace(json_response=lambda payload, status=200, headers=None: {"payload": payload, "status": status})
    module("aiohttp", web=web, ClientError=ClientError, ClientTimeout=lambda total: total)
    module("aiohttp.web", json_response=web.json_response)
    module("homeassistant")
    module("homeassistant.components")
    module("homeassistant.components.http", HomeAssistantView=object)
    module("homeassistant.helpers")
    module("homeassistant.helpers.aiohttp_client", async_get_clientsession=lambda hass: session_box["session"])

    class Status(enum.Enum):
        NEEDS_ACTION = "needs_action"
        COMPLETED = "completed"

    class Feature(enum.IntFlag):
        CREATE_TODO_ITEM = 1
        DELETE_TODO_ITEM = 2
        UPDATE_TODO_ITEM = 4

    class Entity:
        def async_write_ha_state(self):
            self.written = getattr(self, "written", 0) + 1

        def async_on_remove(self, callback):
            self.removers = getattr(self, "removers", []) + [callback]

        def async_schedule_update_ha_state(self, force_refresh=False):
            self.scheduled = getattr(self, "scheduled", 0) + 1

    class HomeAssistantError(Exception):
        pass
    module("homeassistant.components.todo", TodoItem=lambda **kwargs: SimpleNamespace(**kwargs),
           TodoItemStatus=Status, TodoListEntity=Entity, TodoListEntityFeature=Feature)
    module("homeassistant.exceptions", HomeAssistantError=HomeAssistantError)
    package = module("custom_components.declan_two")
    package.__path__ = [str(INTEGRATION)]
    module("custom_components").__path__ = [str(INTEGRATION.parent)]
    saved = {key: sys.modules.get(key) for key in stubs}
    sys.modules.update(stubs)
    try:
        for part in ("shopping_view", name):
            spec = importlib.util.spec_from_file_location(f"custom_components.declan_two.{part}", INTEGRATION / f"{part}.py")
            assert spec is not None and spec.loader is not None
            loaded = importlib.util.module_from_spec(spec)
            sys.modules[spec.name] = loaded
            spec.loader.exec_module(loaded)
        return loaded, SimpleNamespace(Status=Status, HomeAssistantError=HomeAssistantError, ClientError=ClientError)
    finally:
        for key, value in saved.items():
            if value is None:
                sys.modules.pop(key, None)
            else:
                sys.modules[key] = value
        for part in ("shopping_view", name):
            sys.modules.pop(f"custom_components.declan_two.{part}", None)


ENTRY = SimpleNamespace(entry_id="abc", data={"url": "http://declan:8765/", "token": "t" * 40})


class ViewTests(unittest.TestCase):
    def setUp(self):
        self.box = {"session": Session()}
        self.view, self.kinds = load("shopping_view", self.box)

    def test_changes_are_checked(self):
        good = [{"action": "add", "names": ["Milk"]}, {"action": "done", "id": ITEM, "done": False},
                {"action": "remove", "id": ITEM}, {"action": "rename", "id": ITEM, "name": "Oat milk"},
                {"action": "move", "id": ITEM, "aisle": "Chilled"}, {"action": "clear_done"},
                {"action": "add_aisle", "aisle": "Pasta & Sauces", "after": ""},
                {"action": "remove_aisle", "aisle": "Baby"},
                {"action": "edit_aisle", "aisle": "Baby", "name": "Kids", "after": ""},
                {"action": "edit", "id": ITEM, "name": "Oat milk", "quantity": ""},
                {"action": "edit", "id": ITEM, "name": "Oat milk", "quantity": "2", "aisle": "Chilled"}]
        for body in good:
            with self.subTest(body=body):
                self.assertTrue(self.view.valid_change(body))
        bad = [None, {}, {"action": "add", "names": ["Milk"], "added_by": "Spoofed"}, {"action": "add", "names": []},
               {"action": "done", "id": "../../x", "done": True}, {"action": "done", "id": ITEM, "done": "yes"},
               {"action": "clear_done", "id": ITEM}, {"action": "move", "id": ITEM, "aisle": ""},
               {"action": "add", "names": ["x" * 81]}, {"action": "add", "names": ["a"] * 21},
               {"action": "add_aisle", "aisle": "", "after": ""}, {"action": "add_aisle", "aisle": "X", "after": 1},
               {"action": "remove_aisle"}, {"action": "edit_aisle", "aisle": "Baby", "name": "", "after": ""},
               {"action": "edit", "id": ITEM, "name": "Oat milk"},
               {"action": "edit", "id": ITEM, "name": "Oat milk", "quantity": "x" * 21}]
        for body in bad:
            with self.subTest(body=body):
                self.assertFalse(self.view.valid_change(body))

    def test_backend_call_sends_the_token_and_tidies_the_listing(self):
        status, listing = asyncio.run(self.view.call_backend(None, ENTRY, {"action": "clear_done"}))
        self.assertEqual(status, 200)
        self.assertEqual(listing["items"][0], {"id": ITEM, "name": "Bananas", "aisle": "Fruit & Veg",
                                               "done": False, "added_by": "Edd", "quantity": None})
        method, url, body, headers = self.box["session"].calls[-1]
        self.assertEqual((method, url, body), ("POST", "http://declan:8765/api/settings/shopping", {"action": "clear_done"}))
        self.assertEqual(headers, {"Authorization": "Bearer " + "t" * 40})
        self.box["session"] = Session(400, {"error": "Unknown aisle."})
        self.assertEqual(asyncio.run(self.view.call_backend(None, ENTRY, {})), (400, {"error": "Unknown aisle."}))
        self.box["session"] = Session(200, {"items": "nonsense"})
        self.assertEqual(asyncio.run(self.view.call_backend(None, ENTRY)), (502, None))
        self.box["session"] = Session(error=self.kinds.ClientError())
        self.assertEqual(asyncio.run(self.view.call_backend(None, ENTRY)), (502, None))

    def test_view_is_for_any_signed_in_user_and_tags_who_added(self):
        source = (INTEGRATION / "shopping_view.py").read_text()
        tree = ast.parse(source)
        view = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "DeclanShoppingView")
        values = {target.id: node.value for node in view.body if isinstance(node, ast.Assign)
                  for target in node.targets if isinstance(target, ast.Name)}
        self.assertIs(ast.literal_eval(values["requires_auth"]), True)
        self.assertNotIn("is_admin", source)
        hass = SimpleNamespace(config_entries=SimpleNamespace(async_entries=lambda domain: [ENTRY]), data={})
        refreshed = []
        hass.data["declan_two"] = {"shopping_changed": [lambda: refreshed.append(1)]}

        class Request(dict):
            app: dict | None = None

            async def json(self):
                return {"action": "add", "names": ["Bread"]}
        request = Request(hass_user=SimpleNamespace(name="Edd"))
        request.app = {"hass": hass}
        reply = asyncio.run(self.view.DeclanShoppingView().post(request))
        self.assertEqual(reply["status"], 200)
        self.assertEqual(self.box["session"].calls[-1][2], {"action": "add", "names": ["Bread"], "added_by": "Edd"})
        self.assertEqual(refreshed, [1])


class TodoEntityTests(unittest.TestCase):
    def setUp(self):
        self.box = {"session": Session()}
        self.todo, self.kinds = load("todo", self.box)
        self.entity = self.todo.DeclanShoppingList(SimpleNamespace(data={}), ENTRY)
        asyncio.run(self.entity.async_update())

    def test_items_carry_their_aisle_and_basket_state(self):
        items = self.entity._attr_todo_items
        self.assertEqual([(item.summary, item.description, item.status) for item in items],
                         [("Bananas", "Fruit & Veg", self.kinds.Status.NEEDS_ACTION),
                          ("Milk", "Dairy & Eggs", self.kinds.Status.COMPLETED)])
        self.assertTrue(self.entity._attr_available)

    def test_changes_go_to_declan(self):
        session = self.box["session"]
        Item = SimpleNamespace
        asyncio.run(self.entity.async_create_todo_item(Item(summary="Eggs")))
        self.assertEqual(session.calls[-1][2], {"action": "add", "names": ["Eggs"], "added_by": "Home Assistant"})
        asyncio.run(self.entity.async_update_todo_item(Item(uid=ITEM, summary="Bananas", status=self.kinds.Status.COMPLETED)))
        self.assertEqual(session.calls[-1][2], {"action": "done", "id": ITEM, "done": True})
        before = len(session.calls)
        asyncio.run(self.entity.async_update_todo_item(Item(uid=ITEM, summary="Plantains", status=self.kinds.Status.NEEDS_ACTION)))
        self.assertEqual(session.calls[before][2], {"action": "rename", "id": ITEM, "name": "Plantains"})
        asyncio.run(self.entity.async_delete_todo_items([ITEM]))
        self.assertEqual(session.calls[-1][2], {"action": "remove", "id": ITEM})
        with self.assertRaises(self.kinds.HomeAssistantError):
            asyncio.run(self.entity.async_update_todo_item(Item(uid="0" * 16, summary="x", status=None)))
        self.box["session"] = Session(400, {"error": "The shopping list is full."})
        with self.assertRaises(self.kinds.HomeAssistantError):
            asyncio.run(self.entity.async_create_todo_item(Item(summary="More")))

    def test_the_quantity_is_part_of_the_line(self):
        item = {"id": ITEM, "name": "Milk", "aisle": "Chilled", "done": False}
        self.assertEqual([self.todo.summary({**item, "quantity": quantity}) for quantity in ("2", "500g", "", None)],
                         ["2 x Milk", "500g Milk", "Milk", "Milk"])
        session = self.box["session"] = Session(payload={**LISTING, "items": [{**item, "quantity": "2"}]})
        asyncio.run(self.entity.async_update())
        # Ticking it sends the same line back, which isn't a rename.
        asyncio.run(self.entity.async_update_todo_item(
            SimpleNamespace(uid=ITEM, summary="2 x Milk", status=self.kinds.Status.COMPLETED)))
        self.assertEqual([call[2]["action"] for call in session.calls if call[2]], ["done"])

    def test_unreachable_declan_marks_the_list_unavailable(self):
        self.box["session"] = Session(error=self.kinds.ClientError())
        asyncio.run(self.entity.async_update())
        self.assertFalse(self.entity._attr_available)

    def test_page_changes_refresh_the_entity(self):
        hass = SimpleNamespace(data={})
        entity = self.todo.DeclanShoppingList(hass, ENTRY)
        asyncio.run(entity.async_added_to_hass())
        hass.data["declan_two"]["shopping_changed"][0]()
        self.assertEqual(entity.scheduled, 1)
        entity.removers[0]()
        self.assertEqual(hass.data["declan_two"]["shopping_changed"], [])


class PanelContractTests(unittest.TestCase):
    def test_panel_is_for_everyone_and_registered_at_setup(self):
        source = (INTEGRATION / "shopping_panel.py").read_text()
        self.assertIn("require_admin=False", source)
        self.assertIn('webcomponent_name="declan-shopping-panel"', source)
        self.assertIn('module_url=f"{ASSET_PATH}/shopping.js?v={version}"', source)
        setup = (INTEGRATION / "__init__.py").read_text()
        self.assertIn("register_view(DeclanShoppingView())", setup)
        self.assertIn("await async_register_shopping_panel(hass)", setup)
        self.assertIn('"todo"', setup)
        script = (INTEGRATION / "frontend" / "shopping.js").read_text()
        self.assertIn("customElements.define('declan-shopping-panel'", script)
        self.assertIn("callApi('GET', 'declan_two/shopping')", script)
        self.assertIn("escapeHtml(item.name)", script)
        self.assertNotIn("token", script.casefold())
        json.loads((INTEGRATION / "manifest.json").read_text())


if __name__ == "__main__":
    unittest.main()
