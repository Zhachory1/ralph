"""A recovery snapshot must not report a possibly running publish as blocked."""

import unittest

from ralph_control.workflows import _finalize_failure_result, _gate_failure, _recover_gate_result


class WorkflowRecoveryTests(unittest.TestCase):
    def test_approved_after_timeout_is_pending_unknown_not_blocked(self):
        result = _recover_gate_result({"action_id": "a", "state": "approved"}, "TimeoutError")
        self.assertEqual(result["state"], "outcome_unknown")
        self.assertEqual(result["error"], "TimeoutError")

    def test_existing_gate_error_detail_is_preserved(self):
        result = _recover_gate_result({
            "action_id": "a", "state": "blocked", "error": "action plan requires replanning",
        }, "GateError")
        self.assertEqual(result["state"], "blocked")
        self.assertEqual(result["error"], "action plan requires replanning")

    def test_terminal_states_are_preserved(self):
        for state in ("succeeded", "denied", "blocked", "executing", "outcome_unknown"):
            result = _recover_gate_result({"action_id": "a", "state": state}, "TimeoutError")
            self.assertEqual(result["state"], state)

    def test_unpersisted_finalize_never_claims_blocked_state_was_stored(self):
        class Cause(TimeoutError):
            pass

        result = _finalize_failure_result("blocked", TimeoutError())
        self.assertEqual(result["status"], "blocked")
        self.assertFalse(result["persisted"])
        self.assertEqual(result["error"], "TimeoutError")
        result = _finalize_failure_result("blocked", RuntimeError("outer", Cause()))
        self.assertFalse(result["persisted"])

    def test_gate_failure_summary_carries_replanning_reason(self):
        status, summary = _gate_failure(
            {"action_id": "act_test"}, {
                "state": "blocked",
                "error": "action plan requires replanning before publication",
            },
        )
        self.assertEqual(status, "blocked")
        self.assertIn("replanning", summary)
        status, summary = _gate_failure(
            {"action_id": "act_test"}, {"state": "outcome_unknown", "error": "GateError"},
        )
        self.assertEqual(status, "pending_reconciliation")
        self.assertIn("reconciled", summary)
        status, summary = _gate_failure(
            {"action_id": "act_test"}, {
                "state": "blocked",
                "error": "fatal: '/private/host/secret/path' token=secret",
            },
        )
        self.assertEqual(status, "blocked")
        self.assertNotIn("/private/host/secret", summary)
        self.assertNotIn("secret", summary.lower())
        self.assertIn("inspect gate logs", summary)


if __name__ == "__main__":
    unittest.main()
