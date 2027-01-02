"""Bounded review/rework cycles and artifact-backed rework prompts."""

import copy
from pathlib import Path
import unittest

from ralph_control.activities import _plan_question
from ralph_control.opencode_runner import _assignment_prompt, _docker_command
from ralph_control.plans import (
    PlanValidationError, TEMPLATES, plan_digest, synthesize_plan, template_plan, validate_plan,
)
from ralph_control.workflows import (
    _blocking_findings, _council_artifact_refs, _policy_artifact_producer, _rework_objective,
)


def cycle_plan():
    plan = synthesize_plan({
        "source": "tuff", "source_key": "cycle-1", "objective": "Ship a reviewed feature",
    })
    plan["steps"] = [
        {
            "id": "implement", "type": "agent_task", "role": "software_engineer",
            "objective": "Implement the feature",
        },
        {
            "id": "review", "type": "review",
            "review_roles": ["reviewer", "sre"],
            "rework_role": "software_engineer",
            "max_rounds": 2,
            "objective": "Review and revise the feature",
            "needs": ["implement"],
        },
        {
            "id": "publish", "type": "policy_action", "kind": "git.publish_branch",
            "target": "proof-main", "branch": "ralph-proof", "needs": ["review"],
        },
    ]
    plan["limits"] = {
        "max_steps": 4, "max_attempts": 2, "max_workers": 2, "max_spend_cents": 100,
    }
    return plan


class ReviewCycleTests(unittest.TestCase):
    def test_valid_bounded_review_cycle_orders_before_publish(self):
        plan = cycle_plan()
        order = validate_plan(plan)
        self.assertEqual(order, ["implement", "review", "publish"])
        row = {"plan": plan, "plan_digest": plan_digest(plan)}
        card = _plan_question(row)
        self.assertIn("review: review review_roles=reviewer,sre", card)
        self.assertIn("rework_role=software_engineer", card)
        self.assertIn("max_rounds=2", card)
        self.assertIn("objective=Review and revise the feature", card)

    def test_review_cycle_rejects_bad_roles_rounds_and_inputs(self):
        bad = cycle_plan()
        bad["steps"][1]["rework_role"] = "sre"
        with self.assertRaisesRegex(PlanValidationError, "non-write rework role"):
            validate_plan(bad)

        bad = cycle_plan()
        bad["steps"][1]["max_rounds"] = 4
        with self.assertRaisesRegex(PlanValidationError, "max_rounds"):
            validate_plan(bad)

        bad = cycle_plan()
        bad["steps"][1]["review_roles"] = ["reviewer", "software_engineer"]
        with self.assertRaisesRegex(PlanValidationError, "non-review role"):
            validate_plan(bad)

        bad = cycle_plan()
        bad["steps"][1]["needs"] = []
        with self.assertRaisesRegex(PlanValidationError, "design review cannot set rework_role"):
            validate_plan(bad)

        bad = cycle_plan()
        bad["steps"][1]["needs"] = []
        del bad["steps"][1]["rework_role"]
        with self.assertRaisesRegex(PlanValidationError, "design review cannot set max_rounds"):
            validate_plan(bad)

        bad = cycle_plan()
        bad["steps"].insert(1, {
            "id": "design_review", "type": "review", "review_roles": ["reviewer", "sre"],
            "objective": "Review the design",
        })
        bad["steps"][2]["needs"] = ["design_review"]
        with self.assertRaisesRegex(PlanValidationError, "exactly one upstream artifact producer"):
            validate_plan(bad)

        bad = cycle_plan()
        del bad["steps"][1]["rework_role"]
        with self.assertRaisesRegex(PlanValidationError, "max_rounds above 1 requires rework_role"):
            validate_plan(bad)

        okay = cycle_plan()
        del okay["steps"][1]["rework_role"]
        del okay["steps"][1]["max_rounds"]
        validate_plan(okay)

        bad = cycle_plan()
        bad["steps"].insert(1, {
            "id": "implement_two", "type": "agent_task", "role": "software_engineer",
            "objective": "Duplicate producer",
        })
        bad["steps"][2]["needs"] = ["implement", "implement_two"]
        with self.assertRaisesRegex(PlanValidationError, "exactly one upstream artifact producer"):
            validate_plan(bad)

        bad = cycle_plan()
        bad["steps"][2]["needs"] = ["implement"]
        bad["steps"][1]["needs"] = ["publish"]
        with self.assertRaisesRegex(PlanValidationError, "review dependency"):
            validate_plan(bad)

        bad = cycle_plan()
        bad["steps"][1]["limits"] = {
            "max_steps": 4, "max_attempts": 2, "max_workers": 1, "max_spend_cents": 100,
        }
        with self.assertRaisesRegex(PlanValidationError, "within max_workers"):
            validate_plan(bad)

        bad = cycle_plan()
        bad["steps"][2]["needs"] = ["implement", "review"]
        with self.assertRaisesRegex(PlanValidationError, "exactly one upstream artifact producer"):
            validate_plan(bad)

        bad = cycle_plan()
        bad["steps"][2]["needs"] = ["implement"]
        with self.assertRaisesRegex(PlanValidationError, "must consume the review result"):
            validate_plan(bad)

        bad = cycle_plan()
        bad["steps"].insert(2, {
            "id": "audit", "type": "review", "review_roles": ["reviewer", "sre"],
            "rework_role": "software_engineer", "max_rounds": 1,
            "objective": "Audit the first review", "needs": ["review"],
        })
        with self.assertRaisesRegex(PlanValidationError, "must consume the terminal review result"):
            validate_plan(bad)

        bad = cycle_plan()
        bad["steps"].insert(2, {
            "id": "parallel_review", "type": "review",
            "review_roles": ["reviewer", "cfo"], "rework_role": "software_engineer",
            "max_rounds": 1, "objective": "Parallel review", "needs": ["implement"],
        })
        with self.assertRaisesRegex(PlanValidationError, "one terminal review chain"):
            validate_plan(bad)

        bad = cycle_plan()
        bad["steps"] = [
            {"id": "implement", "type": "agent_task", "role": "software_engineer",
             "objective": "Implement without review"},
            {"id": "publish", "type": "policy_action", "kind": "git.publish_branch",
             "target": "proof-main", "branch": "ralph-proof", "needs": ["implement"]},
        ]
        with self.assertRaisesRegex(PlanValidationError, "one terminal review chain"):
            validate_plan(bad)

        bad = cycle_plan()
        bad["steps"][0]["role"] = {"unexpected": "object"}
        with self.assertRaisesRegex(PlanValidationError, "unregistered role"):
            validate_plan(bad)

        bad = cycle_plan()
        bad["steps"][1]["review_roles"] = ["reviewer", {"unexpected": "object"}]
        with self.assertRaisesRegex(PlanValidationError, "review_roles must contain role names"):
            validate_plan(bad)

        bad = cycle_plan()
        bad["steps"][1]["rework_role"] = []
        with self.assertRaisesRegex(PlanValidationError, "non-write rework role"):
            validate_plan(bad)

        bad = cycle_plan()
        bad["steps"][2]["kind"] = {}
        with self.assertRaisesRegex(PlanValidationError, "unregistered action kind"):
            validate_plan(bad)

        bad = cycle_plan()
        bad["origin"] = "template"
        bad["acceptance_required"] = False
        bad["template"] = {"id": {"unexpected": "object"}, "version": 1}
        with self.assertRaisesRegex(PlanValidationError, "registered template"):
            validate_plan(bad)

    def test_old_council_review_and_review_cycle_kinds_are_rejected(self):
        for old_kind in ("council_review", "review_cycle"):
            bad = cycle_plan()
            bad["steps"][1]["type"] = old_kind
            with self.assertRaisesRegex(PlanValidationError, "unregistered step type"):
                validate_plan(bad)

    def test_persisted_legacy_review_plans_validate_only_for_existing_runs(self):
        old_cycle = cycle_plan()
        old_cycle["steps"][1]["type"] = "review_cycle"
        with self.assertRaisesRegex(PlanValidationError, "unregistered step type"):
            validate_plan(old_cycle)
        self.assertEqual(validate_plan(old_cycle, allow_legacy=True),
                         ["implement", "review", "publish"])

        old_council = cycle_plan()
        old_council["steps"] = [
            old_council["steps"][0],
            {"id": "review", "type": "council_review",
             "review_roles": ["reviewer", "sre"], "objective": "Review the change",
             "needs": ["implement"]},
        ]
        with self.assertRaisesRegex(PlanValidationError, "unregistered step type"):
            validate_plan(old_council)
        self.assertEqual(validate_plan(old_council, allow_legacy=True),
                         ["implement", "review"])

        multi = cycle_plan()
        multi["steps"] = [
            multi["steps"][0],
            {"id": "implement_two", "type": "agent_task", "role": "software_engineer",
             "objective": "Second artifact"},
            {"id": "review", "type": "council_review",
             "review_roles": ["reviewer", "sre"], "objective": "Review both",
             "needs": ["implement", "implement_two"]},
        ]
        self.assertEqual(validate_plan(multi, allow_legacy=True),
                         ["implement", "implement_two", "review"])
        artifact = {"commit": "a" * 40, "artifact_digest": "b" * 64,
                    "artifact_file": "b" * 64 + ".bundle"}
        steps = {step["id"]: step for step in multi["steps"]}
        refs, missing = _council_artifact_refs(
            steps["review"], steps, {"implement": artifact, "implement_two": artifact},
        )
        self.assertEqual(len(refs), 2)
        self.assertEqual(missing, [])

        ordering_only = cycle_plan()
        ordering_only["steps"] = [
            {"id": "z_pause", "type": "wait", "kind": "timer", "seconds": 1,
             "objective": "Wait first"},
            {"id": "review", "type": "council_review",
             "review_roles": ["reviewer", "sre"], "objective": "Review after wait",
             "needs": ["z_pause"]},
        ]
        self.assertEqual(validate_plan(ordering_only, allow_legacy=True),
                         ["z_pause", "review"])
        steps = {step["id"]: step for step in ordering_only["steps"]}
        refs, missing = _council_artifact_refs(steps["review"], steps, {})
        self.assertEqual((refs, missing), ({}, []))

    def test_persisted_legacy_templates_validate_only_for_existing_runs(self):
        for template_id in ("feature-delivery", "ml-experiment",
                            "incident-management", "investigation-spike"):
            legacy = copy.deepcopy(TEMPLATES[(template_id, 1)])
            legacy["objective"] = "Legacy request"
            with self.assertRaisesRegex(PlanValidationError, "unregistered step type"):
                validate_plan(legacy)
            validate_plan(legacy, allow_legacy=True)
            current = template_plan(template_id, {"objective": "New request"})
            self.assertEqual(current["plan_version"], 2)
            self.assertEqual(current["template"]["version"], 2)
            validate_plan(current)

    def test_design_only_review_validates_but_cannot_satisfy_publication(self):
        plan = cycle_plan()
        plan["steps"].insert(0, {
            "id": "design_review", "type": "review", "review_roles": ["reviewer", "sre"],
            "objective": "Review the design",
        })
        plan["limits"]["max_steps"] = 5
        validate_plan(plan)
        bad = cycle_plan()
        bad["steps"] = [
            bad["steps"][0],
            {
                "id": "design_review", "type": "review", "review_roles": ["reviewer", "sre"],
                "objective": "Review the design",
            },
            {
                "id": "publish", "type": "policy_action", "kind": "git.publish_branch",
                "target": "proof-main", "branch": "ralph-proof",
                "needs": ["implement", "design_review"],
            },
        ]
        with self.assertRaisesRegex(PlanValidationError, "one terminal review chain"):
            validate_plan(bad)

    def test_policy_action_uses_only_the_single_reviewed_artifact(self):
        artifact = {"commit": "a" * 40, "artifact_digest": "b" * 64, "artifact_file": "b" * 64 + ".bundle"}
        reworked = {"commit": "c" * 40, "artifact_digest": "d" * 64, "artifact_file": "d" * 64 + ".bundle"}
        steps = {
            "implement": {"type": "agent_task"},
            "review": {"type": "review", "needs": ["implement"]},
            "design": {"type": "review"},
            "publish": {"type": "policy_action"},
        }
        ambiguous = {"needs": ["implement", "review"]}
        self.assertIsNone(_policy_artifact_producer(
            ambiguous, steps, {"implement": artifact, "review": reworked},
        ))
        self.assertEqual(_policy_artifact_producer(
            {"needs": ["review"]}, steps, {"implement": artifact, "review": reworked},
        ), reworked)
        self.assertIsNone(_policy_artifact_producer({"needs": ["review"]}, steps, {}))
        self.assertIsNone(_policy_artifact_producer({"needs": ["design"]}, steps, {}))

    def test_rework_objective_is_bounded_and_uses_blocking_findings_only(self):
        findings = [
            {"role": "reviewer", "finding": "Missing regression test", "blocking": True},
            {"role": "sre", "finding": "Nice to have note", "blocking": False},
            {"role": "sre", "finding": "Unsafe deploy path\nwith newline", "blocking": True},
        ]
        self.assertEqual(len(_blocking_findings(findings)), 2)
        objective = _rework_objective("Ship it", findings)
        self.assertIn("Missing regression test", objective)
        self.assertIn("Unsafe deploy path with newline", objective)
        self.assertNotIn("Nice to have note", objective)
        self.assertLessEqual(len(objective), 2000)
        bounded = _rework_objective("x" * 2000, [
            {"role": "reviewer", "finding": "y" * 4000, "blocking": True},
        ])
        self.assertLessEqual(len(bounded), 2000)
        self.assertIn("y" * 320, bounded)

    def test_review_artifact_refs_accept_agent_and_review_producers(self):
        artifact = {"commit": "a" * 40, "artifact_digest": "b" * 64, "artifact_file": "b" * 64 + ".bundle"}
        steps = {
            "implement": {"type": "agent_task"},
            "review": {"type": "review", "needs": ["implement"]},
            "audit": {"type": "review", "needs": ["review"]},
            "design": {"type": "review"},
        }
        refs, missing = _council_artifact_refs(
            {"needs": ["review"]}, steps, {"review": artifact},
        )
        self.assertEqual((refs, missing), ({"review": artifact}, []))
        refs, missing = _council_artifact_refs(
            {"needs": ["implement", "review"]}, steps, {"implement": artifact},
        )
        self.assertEqual((refs, missing), ({"implement": artifact}, ["review"]))
        refs, missing = _council_artifact_refs(
            {"needs": ["design"]}, steps, {"design": {"council": {}}},
        )
        self.assertEqual((refs, missing), ({}, []))

    def test_rework_prompt_and_mount_expose_prior_artifact_read_only(self):
        prompt = _assignment_prompt("software_engineer", "Revise it", False, prior_artifacts=True)
        self.assertIn("/prior/<step-id>/", prompt)
        command = " ".join(_docker_command(
            Path("/tmp/w"), Path("/tmp/c"), "obj", "img", "ralph-worker-x", "none", "true",
            prompt=prompt, extra_mounts=[(Path("/tmp/prior"), "/prior")],
        ))
        self.assertIn("/tmp/prior:/prior:ro", command)
        self.assertIn("/prior/<step-id>/", command)


if __name__ == "__main__":
    unittest.main()
