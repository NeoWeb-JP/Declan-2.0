"""Declan Shopping List: Declan's own shopping list as a Home Assistant to-do list.

It shows in Home Assistant's To-do lists on everyone's phones and works with
the todo.* actions in automations and scripts (todo.add_item, todo.get_items,
todo.remove_completed_items). Each item's description is its aisle. The
Shopping page in the sidebar is the better view in the shop: it groups by
aisle. Ticking an item here puts it in the basket there, and the other way round.
"""
from datetime import timedelta

from homeassistant.components.todo import (
    TodoItem,
    TodoItemStatus,
    TodoListEntity,
    TodoListEntityFeature,
)
from homeassistant.exceptions import HomeAssistantError

from .shopping_view import call_backend

SCAN_INTERVAL = timedelta(seconds=30)
PARALLEL_UPDATES = 1


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([DeclanShoppingList(hass, entry)], update_before_add=True)


def summary(item):
    """The item as one line, the way it can be typed back in: "2 x Milk", "500g Mince"."""
    quantity = item.get("quantity") or ""
    return f"{quantity}{' x' if quantity.isdigit() else ''} {item['name']}".strip()


def to_items(listing):
    return [TodoItem(summary=summary(item), uid=item["id"], description=item["aisle"],
                     status=TodoItemStatus.COMPLETED if item["done"] else TodoItemStatus.NEEDS_ACTION)
            for item in listing["items"]]


class DeclanShoppingList(TodoListEntity):
    _attr_name = "Declan Shopping List"
    _attr_icon = "mdi:cart-outline"
    _attr_should_poll = True
    _attr_supported_features = (TodoListEntityFeature.CREATE_TODO_ITEM | TodoListEntityFeature.UPDATE_TODO_ITEM
                                | TodoListEntityFeature.DELETE_TODO_ITEM)

    def __init__(self, hass, entry):
        self.hass = hass
        self._entry = entry
        self._attr_unique_id = f"{entry.entry_id}_shopping_list"
        self._attr_todo_items = None
        self._known = {}

    async def async_added_to_hass(self):
        # A change on the Shopping page refreshes this list straight away, not at the next poll.
        changed = self.hass.data.setdefault("declan_two", {}).setdefault("shopping_changed", [])

        def refresh():
            self.async_schedule_update_ha_state(force_refresh=True)
        changed.append(refresh)
        self.async_on_remove(lambda: refresh in changed and changed.remove(refresh))

    def _take(self, status, listing):
        if status == 200 and listing and "items" in listing:
            self._known = {item["id"]: item for item in listing["items"]}
            self._attr_todo_items = to_items(listing)
            self._attr_available = True
        elif status == 502:
            self._attr_available = False

    async def async_update(self):
        self._take(*await call_backend(self.hass, self._entry))

    async def _change(self, change):
        status, listing = await call_backend(self.hass, self._entry, change)
        if status == 400 and listing and "error" in listing:
            raise HomeAssistantError(listing["error"])
        self._take(status, listing)
        self.async_write_ha_state()

    async def async_create_todo_item(self, item):
        await self._change({"action": "add", "names": [item.summary], "added_by": "Home Assistant"})

    async def async_update_todo_item(self, item):
        known = self._known.get(item.uid)
        if known is None:
            raise HomeAssistantError("That item isn't on the shopping list any more.")
        if item.summary and item.summary != summary(known):
            await self._change({"action": "rename", "id": item.uid, "name": item.summary})
        done = item.status == TodoItemStatus.COMPLETED
        if done != known["done"]:
            await self._change({"action": "done", "id": item.uid, "done": done})

    async def async_delete_todo_items(self, uids):
        for uid in uids:
            await self._change({"action": "remove", "id": uid})
