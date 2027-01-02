"""Durable wait (timer) plan steps validate strictly and order deterministically."""

import unittest

from ralph_control.activities import _plan_question
from ralph_control.plans import (
    ARTIFACT_STEP_TYPES, MAX_WAIT_SECONDS, PlanValidationError, plan_digest,
    synthesize_plan, validate_plan,
)


def wait_plan():
    plan = synthesize_plan({
        "source": "tuff", "source_key": "wait-1", "objective": "Pause before review",
    })
    plan["steps"] = [
        {"id": "implement", "type": "agent_task", "role": "software_engineer",
         "objective": "Implement the change"},
        {"id": "z_pause", "type": "wait", "kind": "timer", "seconds": 30,
         "objective": "Wait before review", "needs": ["implement"]},
        {"id": "a_review", "type": "review_cycle",
         "review_roles": ["reviewer", "sre"], "rework_role": "software_engineer",
         "max_rounds": 2, "objective": "Review the change",
         "needs": ["implement", "z_pause"]},
    ]
    return plan


class WaitStepTests(unittest.TestCase):
    def test_wait_step_validates_and_orders_by_explicit_dependency(self):
        plan = wait_plan()
        self.assertEqual(validate_plan(plan), ["implement", "z_pause", "a_review"])
        card = _plan_question({"plan": plan, "plan_digest": plan_digest(plan)})
        self.assertIn("z_pause: wait kind=timer seconds=30", card)
        self.assertIn("objective=Wait before review", card)
        check = {
            "id": "verify", "type": "check", "kind": "artifact.file_nonempty",
            "objective": "Verify after pause", "parameters": {"path": "RESULT.md"},
            "needs": ["implement", "z_pause"],
        }
        plan["steps"].append(check)
        plan["limits"]["max_steps"] = 4
        self.assertEqual(validate_plan(plan), ["implement", "z_pause", "a_review", "verify"])

    def test_wait_rejects_invalid_kind_seconds_and_objective(self):
        for kind in ("sleep", "TIMER", None, 1):
            bad = wait_plan()
            bad["steps"][1]["kind"] = kind
            with self.assertRaisesRegex(PlanValidationError, r"\.kind must be timer"):
                validate_plan(bad)

        for seconds in (0, -1, MAX_WAIT_SECONDS + 1, True, False, 1.5, "30", None):
            bad = wait_plan()
            bad["steps"][1]["seconds"] = seconds
            with self.assertRaisesRegex(PlanValidationError, r"\.seconds must be an integer"):
                validate_plan(bad)

        bad = wait_plan()
        bad["steps"][1]["seconds"] = MAX_WAIT_SECONDS
        self.assertEqual(validate_plan(bad), ["implement", "z_pause", "a_review"])

        for objective in ("", "   ", "x" * 2001, None):
            bad = wait_plan()
            bad["steps"][1]["objective"] = objective
            with self.assertRaisesRegex(PlanValidationError, r"pause\.objective"):
                validate_plan(bad)

        bad = wait_plan()
        bad["steps"][1]["parameters"] = {"path": "RESULT.md"}
        with self.assertRaisesRegex(PlanValidationError, "unsupported fields for wait"):
            validate_plan(bad)

    def test_wait_is_not_an_artifact_producer(self):
        self.assertNotIn("wait", ARTIFACT_STEP_TYPES)
        bad = wait_plan()
        bad["steps"][2] = {
            "id": "verify", "type": "check", "kind": "artifact.file_nonempty",
            "objective": "Verify wait is not an artifact", "parameters": {"path": "RESULT.md"},
            "needs": ["z_pause"],
        }
        with self.assertRaisesRegex(PlanValidationError, "upstream artifact producer"):
            validate_plan(bad)

    def test_wait_rejects_unknown_dependency_and_cycles(self):
        bad = wait_plan()
        bad["steps"][1]["needs"] = ["missing"]
        with self.assertRaisesRegex(PlanValidationError, "depends on unknown step missing"):
            validate_plan(bad)

        bad = wait_plan()
        bad["steps"][0]["needs"] = ["z_pause"]
        with self.assertRaisesRegex(PlanValidationError, "dependency cycle"):
            validate_plan(bad)


if __name__ == "__main__":
    unittest.main()
