"""The human plan card shows the effects that actually control execution."""

import unittest

from ralph_control.activities import _plan_question
from ralph_control.plans import plan_digest, synthesize_plan


class PlanCardTests(unittest.TestCase):
    def test_card_includes_each_objective_dependency_and_limit(self):
        plan = synthesize_plan({
            "source": "tuff", "source_key": "task-1", "objective": "Investigate a flaky job",
        })
        plan["steps"][0]["objective"] = "Reproduce the failure and identify its cause"
        plan["steps"][1]["needs"] = ["implement"]
        row = {"plan": plan, "plan_digest": plan_digest(plan)}
        card = _plan_question(row)
        self.assertIn("Plan digest: `" + row["plan_digest"] + "`", card)
        self.assertIn("objective=Reproduce the failure and identify its cause", card)
        self.assertIn("needs=implement", card)
        self.assertIn('"max_spend_cents": 100', card)
        self.assertIn("role=software_engineer", card)
        self.assertIn("policy_action git.publish_branch target=proof-main branch=ralph-proof", card)


if __name__ == "__main__":
    unittest.main()
