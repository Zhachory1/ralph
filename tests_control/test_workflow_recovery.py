"""A recovery snapshot must not report a possibly running publish as blocked."""

import unittest

from temporalio.exceptions import ApplicationError

from ralph_control.workflows import _finalize_failure_error, _gate_failure, _recover_gate_result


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

    def test_unpersisted_finalize_is_distinct_nonretryable_failure(self):
        error = _finalize_failure_error(TimeoutError())
        self.assertIsInstance(error, ApplicationError)
        self.assertEqual(error.type, "FinalizationUnconfirmed")
        self.assertTrue(error.non_retryable)
        self.assertIn("persisted outcome is unknown", str(error))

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

    def test_proof_wait_exits_nonzero_on_unconfirmed_finalization(self):
        from unittest.mock import patch
        from ralph_control import proof

        class Failure(Exception):
            cause = ApplicationError(
                "workflow finalization unconfirmed", type="FinalizationUnconfirmed",
                non_retryable=True,
            )

        with patch.object(proof, "_state", return_value={}), \
                patch.object(proof, "_wait", side_effect=Failure("workflow failed")):
            with self.assertRaises(SystemExit) as caught:
                proof.wait("unused", "workflow-id", 5)
        self.assertIn("finalization unconfirmed", str(caught.exception))
        self.assertIn("reconcile", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
