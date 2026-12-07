import unittest
from declan.ai.action_plan import validate_plan
from declan.ai.action_executor import execute_verified, summarise_result
from declan.core.execution_results import Outcome


class ExecutorTests(unittest.TestCase):
    def setUp(self):
        self.plan = validate_plan({"actions": [
            {"entity_id": "light.a", "service": "turn_on"},
            {"entity_id": "light.b", "service": "turn_on"},
            {"entity_id": "light.c", "service": "turn_off", "depends_on": [0]},
        ]}, {"light.a", "light.b", "light.c"})

    def test_failed_action_skips_dependent_but_runs_independent(self):
        calls = []
        def dispatch(action):
            calls.append(action.entity_id)
            return ("failed", "unavailable") if action.entity_id == "light.a" else ("confirmed", "state verified")
        result = execute_verified(self.plan, dispatch)
        self.assertEqual(calls, ["light.a", "light.b"])
        self.assertEqual([x.status for x in result], ["failed", "confirmed", "skipped_dependency"])
        self.assertIs(summarise_result(result).outcome, Outcome.PARTIAL)

    def test_unverified_is_not_success(self):
        result = execute_verified(self.plan[:1], lambda _: ("unverified", "HTTP 200 only"))
        self.assertIs(summarise_result(result).outcome, Outcome.UNVERIFIED)

    def test_dispatch_exception_does_not_abort_independent(self):
        def dispatch(action):
            if action.entity_id == "light.a":
                raise RuntimeError("secret token")
            return "confirmed", "verified"
        with self.assertLogs("declan.ai.action_executor", level="WARNING") as logs:
            result = execute_verified(self.plan, dispatch)
        self.assertEqual(result[0].detail, "Dispatch or verification failed")
        self.assertEqual(result[1].status, "confirmed")
        # Logged by type so a programming error is not silent, but never with its message.
        self.assertIn("light.a.turn_on (RuntimeError)", logs.output[0])
        self.assertNotIn("secret token", logs.output[0])

    def test_invalid_dispatch_status_fails_closed(self):
        result = execute_verified(self.plan[:1], lambda _: ("success", "sent"))
        self.assertEqual(result[0].status, "failed")


if __name__ == "__main__":
    unittest.main()


class SpokenPartialTests(unittest.TestCase):
    """The tally ("1 confirmed, 0 failed, 6 unverified and 0 skipped.") is never spoken."""

    def test_unverified_extras_say_done(self):
        from declan.core.execution_results import ActionResult, ActionStatus
        from declan.ai.action_executor import summarise_result
        from declan.turn.conversation_turn import spoken_partial
        results = [ActionResult(0, "media_player.everywhere", "media_pause", ActionStatus.CONFIRMED)] + [
            ActionResult(i, f"media_player.room_{i}", "media_pause", ActionStatus.UNVERIFIED) for i in range(1, 7)]
        line = spoken_partial(summarise_result(results), "Paused.")
        self.assertEqual(line, "Paused. I couldn't check 6 of them, though.")
        self.assertNotIn("unverified", line)
