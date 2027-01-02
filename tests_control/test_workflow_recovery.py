"""A recovery snapshot must not report a possibly running publish as blocked."""

import unittest

from ralph_control.workflows import _recover_gate_result


class WorkflowRecoveryTests(unittest.TestCase):
    def test_approved_after_timeout_is_pending_unknown_not_blocked(self):
        result = _recover_gate_result({"action_id": "a", "state": "approved"}, "TimeoutError")
        self.assertEqual(result["state"], "outcome_unknown")
        self.assertEqual(result["error"], "TimeoutError")

    def test_terminal_states_are_preserved(self):
        for state in ("succeeded", "denied", "blocked", "executing", "outcome_unknown"):
            result = _recover_gate_result({"action_id": "a", "state": state}, "TimeoutError")
            self.assertEqual(result["state"], state)


if __name__ == "__main__":
    unittest.main()
