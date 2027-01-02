"""Offline contract checks for Ralph's Temporal control plane."""

import copy
import unittest

from ralph_control.contracts import (
    ContractError,
    action_digest,
    action_id_for,
    artifact_id_for,
    canonical_json,
    make_action,
    receipt_key_for,
    validate_action,
    validate_decision,
    workflow_id_for,
)
from ralph_control.plans import (
    ORG_LIMITS,
    PlanValidationError,
    choose_plan,
    effective_step_limits,
    plan_digest,
    synthesize_plan,
    validate_plan,
)


def action(**overrides):
    values = dict(
        kind="git.publish_branch",
        target="proof-main",
        branch="ralph-proof",
        revision="a" * 40,
        artifact_digest="b" * 64,
        run_id="run-proof-1",
        step_id="publish",
    )
    values.update(overrides)
    return make_action(**values)


def binding_for(value, question_id="q-1"):
    return {
        "question_id": question_id,
        "action_id": value["action_id"],
        "action_digest": action_digest(value),
        "destination_digest": "d" * 64,
        "approve_label": "Approve",
        "deny_label": "Deny",
    }


def answer(**overrides):
    values = {
        "question_id": "q-1",
        "answered": True,
        "choice": 0,
        "label": "Approve",
        "text": None,
        "answered_by": "owner",
        "answered_by_name": "Owner",
    }
    values.update(overrides)
    return values


class PlanContractTests(unittest.TestCase):
    def request(self, **overrides):
        base = {
            "source": "tuff",
            "source_key": "task-1",
            "requester": "owner",
            "objective": "Ship a small proof feature",
            "category": "feature-delivery",
            "plan_draft": None,
        }
        base.update(overrides)
        return base

    def test_template_plan_is_valid_and_deterministic(self):
        plan = choose_plan(self.request())
        self.assertEqual(plan["origin"], "template")
        self.assertFalse(plan["acceptance_required"])
        self.assertIn("Ship a small proof feature", plan["steps"][0]["objective"])
        self.assertEqual(validate_plan(plan), ["implement", "review", "publish"])
        self.assertEqual(plan_digest(plan), plan_digest(copy.deepcopy(plan)))
        custom = copy.deepcopy(plan)
        custom["steps"][0]["role"] = "admin"
        with self.assertRaises(PlanValidationError):
            validate_plan(custom)

    def test_synthesized_plan_requires_acceptance(self):
        plan = choose_plan(self.request(category="unknown", objective="Investigate a flaky job"))
        self.assertEqual(plan["origin"], "synthesized")
        self.assertTrue(plan["acceptance_required"])
        self.assertEqual(validate_plan(plan), ["implement", "review", "publish"])
        plan["acceptance_required"] = False
        with self.assertRaisesRegex(PlanValidationError, "requires owner acceptance"):
            validate_plan(plan)

    def test_unknown_role_step_or_template_is_rejected(self):
        plan = choose_plan(self.request())
        bad = copy.deepcopy(plan)
        bad["steps"][0]["role"] = "admin"
        with self.assertRaisesRegex(PlanValidationError, "unregistered role"):
            validate_plan(bad)
        bad = copy.deepcopy(plan)
        bad["steps"][0]["type"] = "shell"
        with self.assertRaisesRegex(PlanValidationError, "unregistered step type"):
            validate_plan(bad)
        for old_kind in ("council_review", "review_cycle"):
            bad = copy.deepcopy(plan)
            bad["steps"][1]["type"] = old_kind
            with self.assertRaisesRegex(PlanValidationError, "unregistered step type"):
                validate_plan(bad)
        bad = copy.deepcopy(plan)
        bad["template"] = {"id": "other", "version": 1}
        with self.assertRaisesRegex(PlanValidationError, "registered template"):
            validate_plan(bad)

    def test_plan_cannot_grant_tools_or_override_a_gate(self):
        plan = synthesize_plan(self.request(objective="Do the thing"))
        for key, value in (("tools", ["git"]), ("requires_approval", False), ("gate", "none")):
            bad = copy.deepcopy(plan)
            bad["steps"][0][key] = value
            with self.assertRaisesRegex(PlanValidationError, "unsupported fields"):
                validate_plan(bad)
        bad = copy.deepcopy(plan)
        bad["approved"] = True
        with self.assertRaisesRegex(PlanValidationError, "unsupported or missing fields"):
            validate_plan(bad)

    def test_cycles_missing_dependencies_and_limits_are_rejected(self):
        plan = synthesize_plan(self.request(objective="Do the thing"))
        bad = copy.deepcopy(plan)
        bad["steps"][1]["needs"] = ["publish"]
        with self.assertRaisesRegex(PlanValidationError, "cycle"):
            validate_plan(bad)
        bad = copy.deepcopy(plan)
        bad["steps"][1]["needs"] = ["missing"]
        with self.assertRaisesRegex(PlanValidationError, "unknown step"):
            validate_plan(bad)
        bad = copy.deepcopy(plan)
        bad["limits"]["max_workers"] = ORG_LIMITS["max_workers"] + 1
        with self.assertRaisesRegex(PlanValidationError, "ceiling"):
            validate_plan(bad)
        bad = copy.deepcopy(plan)
        bad["steps"][0]["limits"] = {"max_attempts": 10, "max_steps": 1,
                                      "max_workers": 1, "max_spend_cents": 1}
        with self.assertRaisesRegex(PlanValidationError, r"implement\.limits\.max_attempts"):
            validate_plan(bad)

    def test_step_limits_override_only_within_plan_limits(self):
        plan = synthesize_plan(self.request(objective="Do the thing"))
        plan["steps"][0]["limits"] = {
            "max_steps": 1, "max_attempts": 1, "max_workers": 1, "max_spend_cents": 1,
        }
        validate_plan(plan)
        self.assertEqual(effective_step_limits(plan, plan["steps"][0])["max_attempts"], 1)
        self.assertEqual(effective_step_limits(plan, plan["steps"][1])["max_attempts"], 2)

    def test_policy_action_needs_an_agent_producer(self):
        plan = synthesize_plan(self.request(objective="Do the thing"))
        plan["steps"] = [
            {"id": "review", "type": "review", "review_roles": ["reviewer", "sre"],
             "objective": "Review the plan"},
            {"id": "publish", "type": "policy_action", "kind": "git.publish_branch",
             "target": "proof-main", "branch": "ralph-proof", "needs": ["review"]},
        ]
        with self.assertRaisesRegex(PlanValidationError, "upstream agent_task"):
            validate_plan(plan)

    def test_council_is_limited_to_read_only_roles(self):
        plan = synthesize_plan(self.request(objective="Do the thing"))
        plan["steps"].insert(0, {
            "id": "design_review",
            "type": "review",
            "review_roles": ["reviewer", "software_engineer"],
            "objective": "Review the proposed change",
        })
        with self.assertRaisesRegex(PlanValidationError, "non-review role"):
            validate_plan(plan)

    def test_design_only_review_cannot_satisfy_publication_review(self):
        plan = synthesize_plan(self.request(objective="Do the thing"))
        plan["steps"] = [
            {"id": "implement", "type": "agent_task", "role": "software_engineer",
             "objective": "Implement the change"},
            {"id": "design_review", "type": "review", "review_roles": ["reviewer", "sre"],
             "objective": "Review the design"},
            {"id": "publish", "type": "policy_action", "kind": "git.publish_branch",
             "target": "proof-main", "branch": "ralph-proof",
             "needs": ["implement", "design_review"]},
        ]
        with self.assertRaisesRegex(PlanValidationError, "one terminal review chain"):
            validate_plan(plan)

    def test_malicious_draft_is_rejected_before_execution(self):
        request = self.request(category="unknown", objective="Do the thing")
        request["plan_draft"] = {"approved": True, "steps": []}
        with self.assertRaises(PlanValidationError):
            choose_plan(request)

    def test_supplied_draft_cannot_impersonate_template_without_acceptance(self):
        template = choose_plan(self.request())
        request = self.request(category="unknown", objective="Do the thing")
        request["plan_draft"] = template
        with self.assertRaisesRegex(PlanValidationError, "synthesized plans requiring owner acceptance"):
            choose_plan(request)

    def test_template_accepts_maximum_length_objective(self):
        plan = choose_plan(self.request(objective="x" * 2000))
        self.assertEqual(plan["steps"][0]["objective"], "x" * 2000)
        validate_plan(plan)

    def test_remaining_registered_templates_select_and_validate(self):
        for category, template_id in (
            ("ml-experiment", "ml-experiment"),
            ("incident-management", "incident-management"),
            ("investigation-spike", "investigation-spike"),
        ):
            plan = choose_plan(self.request(category=category, objective="Do " + category))
            self.assertEqual(plan["template"]["id"], template_id)
            self.assertEqual(plan["origin"], "template")
            self.assertFalse(plan["acceptance_required"])
            self.assertIn("Do " + category, plan["steps"][0]["objective"])
            validate_plan(plan)


class ActionAndDecisionTests(unittest.TestCase):
    def test_action_identity_changes_with_any_authorized_field(self):
        first = action()
        second = action(revision="c" * 40)
        self.assertNotEqual(first["action_id"], second["action_id"])
        self.assertNotEqual(action_digest(first), action_digest(second))
        self.assertEqual(validate_action(first), first)
        wrong = dict(first, action_id=second["action_id"])
        with self.assertRaisesRegex(ContractError, "action_id"):
            validate_action(wrong)

    def test_action_rejects_unknown_fields_and_bad_kind(self):
        with self.assertRaisesRegex(ContractError, "unsupported action fields"):
            action(approved=True)
        with self.assertRaisesRegex(ContractError, "unsupported action kind"):
            action(kind="shell.exec")

    def test_valid_approval_is_bound_to_question_action_and_actor(self):
        value = action()
        binding = binding_for(value)
        self.assertEqual(validate_decision(value, binding, answer()), "approve")
        self.assertEqual(validate_decision(value, binding, answer(label="Deny")), "deny")
        self.assertEqual(validate_decision(value, binding, answer(label="Approve always")), "invalid")
        self.assertNotEqual(action_id_for(value), action_id_for(action(revision="c" * 40)))

    def test_stale_replaced_denied_standing_text_or_wrong_question_is_invalid(self):
        value = action()
        binding = binding_for(value)
        cases = [
            binding_for(action(revision="c" * 40)),
            dict(binding, approve_label="Approve always"),
            answer(question_id="q-other"),
            answer(answered=False),
            answer(label=None, text="sounds good"),
            answer(label="Approve", text="do it"),
            answer(standing=True),
            answer(approved=False),
            answer(closed="replaced"),
            answer(answered_by=None, answered_by_name=None),
        ]
        for case in cases:
            self.assertEqual(validate_decision(value, binding, case), "invalid", case)
        self.assertEqual(validate_decision(value, binding_for(value, "q-2"), answer(question_id="q-2")), "approve")

    def test_artifact_ids_scope_identical_content_to_run_and_step(self):
        digest = "e" * 64
        first = artifact_id_for("run-a", "council", digest)
        self.assertEqual(first, artifact_id_for("run-a", "council", digest))
        self.assertNotEqual(first, artifact_id_for("run-b", "council", digest))
        self.assertNotEqual(first, artifact_id_for("run-a", "other", digest))
        with self.assertRaises(ContractError):
            artifact_id_for("bad run", "council", digest)

    def test_ids_are_deterministic_and_canonical_json_is_stable(self):
        self.assertEqual(workflow_id_for("tuff", "task-1"), workflow_id_for("tuff", "task-1"))
        self.assertNotEqual(workflow_id_for("tuff", "task-1"), workflow_id_for("tuff", "task-2"))
        self.assertEqual(receipt_key_for("tuff", "task-1"), receipt_key_for("tuff", "task-1"))
        self.assertEqual(canonical_json({"b": 1, "a": 2}), '{"a":2,"b":1}')


if __name__ == "__main__":
    unittest.main()
