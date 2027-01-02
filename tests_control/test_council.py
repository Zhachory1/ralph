"""Council fan-out output validation and read-only role checks."""

import unittest

from ralph_control.agent_runner import WorkerError, parse_council_output
from ralph_control.plans import PlanValidationError, synthesize_plan, validate_plan


class CouncilTests(unittest.TestCase):
    def test_council_output_must_match_the_assigned_role(self):
        output = "role=reviewer\nfinding=No blocking findings.\n"
        result = parse_council_output(output, "reviewer", "Review the plan")
        self.assertEqual(result["role"], "reviewer")
        self.assertEqual(result["blocking"], False)
        with self.assertRaisesRegex(WorkerError, "invalid council output"):
            parse_council_output(output, "sre", "Review the plan")
        with self.assertRaisesRegex(WorkerError, "invalid council output"):
            parse_council_output("role=reviewer\n", "reviewer", "Review the plan")

    def test_valid_read_only_council_plan_passes(self):
        plan = synthesize_plan({
            "source": "tuff", "source_key": "task-council",
            "objective": "Design a small feature",
        })
        plan["steps"].insert(0, {
            "id": "review",
            "type": "council_review",
            "review_roles": ["reviewer", "sre"],
            "objective": "Review the design for risk and operability",
        })
        order = validate_plan(plan)
        self.assertEqual(set(order), {"review", "implement", "publish"})
        self.assertLess(order.index("implement"), order.index("publish"))


if __name__ == "__main__":
    unittest.main()
