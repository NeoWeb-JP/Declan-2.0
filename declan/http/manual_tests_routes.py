"""/api/settings/manual-tests: the manual test list on the panel's Updates page.

GET returns the tests and this release's results. POST takes one change and
returns the same: {"test": "wake-word", "result": "fail", "note": "..."}
(result null puts it back to not done) or {"clear": true}.
"""
import sqlite3


def _reply(handler):
    from declan.updates import manual_tests
    handler.send_json(200, manual_tests.listing())


def handle_get(handler):
    try:
        _reply(handler)
    except (OSError, ValueError, sqlite3.Error):
        handler.send_json(503, {"error": "The manual tests are unavailable."})


def handle_post(handler, body):
    from declan.updates import manual_tests
    clearing = isinstance(body, dict) and set(body) == {"clear"} and body["clear"] is True
    if not clearing and (not isinstance(body, dict) or set(body) != {"test", "result", "note"}):
        handler.send_json(400, {"error": "Send one test result."})
        return
    try:
        if clearing:
            manual_tests.clear()
        else:
            manual_tests.save(body["test"], body["result"], body["note"])
        _reply(handler)
    except ValueError as error:
        handler.send_json(400, {"error": str(error)})
    except (OSError, sqlite3.Error):
        handler.send_json(503, {"error": "Could not save that result."})
