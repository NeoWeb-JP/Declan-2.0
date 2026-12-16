"""/api/settings/shopping: Declan's own shopping list for the Shopping page and the HA to-do entity.

GET returns the list. POST takes one change and returns the list after it:
{"action": "add", "names": [...], "added_by": "Edd"}, {"action": "done", "id": ..., "done": true},
{"action": "remove", "id": ...}, {"action": "rename", "id": ..., "name": ...},
{"action": "move", "id": ..., "aisle": ...} or {"action": "clear_done"}.
"""
import re
import sqlite3

PATH = "/api/settings/shopping"
_ID = re.compile(r"[0-9a-f]{16}")
_SHAPES = {
    "add": ({"action", "names"}, {"added_by"}),
    "done": ({"action", "id", "done"}, set()),
    "remove": ({"action", "id"}, set()),
    "rename": ({"action", "id", "name"}, set()),
    "move": ({"action", "id", "aisle"}, set()),
    "clear_done": ({"action"}, set()),
}


def handle_get(handler):
    from declan.turn import shopping_list
    try:
        handler.send_json(200, shopping_list.listing())
    except (OSError, sqlite3.Error):
        handler.send_json(503, {"error": "The shopping list is unavailable."})


def _valid(body):
    if not isinstance(body, dict) or body.get("action") not in _SHAPES:
        return False
    required, optional = _SHAPES[body["action"]]
    if not required <= set(body) <= required | optional:
        return False
    if "id" in body and not (isinstance(body["id"], str) and _ID.fullmatch(body["id"])):
        return False
    if "names" in body and not (isinstance(body["names"], list) and 0 < len(body["names"]) <= 20
                                and all(isinstance(name, str) for name in body["names"])):
        return False
    if "done" in body and type(body["done"]) is not bool:
        return False
    return all(key not in body or isinstance(body[key], str) for key in ("name", "aisle", "added_by"))


def handle_post(handler, body):
    from declan.turn import shopping_list
    if not _valid(body):
        handler.send_json(400, {"error": "Send one shopping list change."})
        return
    action = body["action"]
    try:
        if action == "add":
            shopping_list.add(body["names"], added_by=body.get("added_by", ""))
            found = True
        elif action == "done":
            found = shopping_list.set_done(body["id"], body["done"])
        elif action == "remove":
            found = shopping_list.remove(body["id"])
        elif action == "rename":
            found = shopping_list.rename(body["id"], body["name"])
        elif action == "move":
            found = shopping_list.move(body["id"], body["aisle"])
        else:
            shopping_list.clear_done()
            found = True
        if not found:
            handler.send_json(404, {"error": "That item isn't on the list any more.", **shopping_list.listing()})
            return
        handler.send_json(200, shopping_list.listing())
    except ValueError as error:
        handler.send_json(400, {"error": str(error)})
    except (OSError, sqlite3.Error):
        handler.send_json(503, {"error": "The shopping list is unavailable."})
