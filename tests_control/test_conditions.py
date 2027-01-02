"""Conditional plan edges and pure condition evaluation."""

import asyncio
import copy
import unittest
from unittest.mock import AsyncMock, Mock, patch

from ralph_control import workflows
from ralph_control.plans import PlanValidationError, synthesize_plan, validate_plan
from ralph_control.workflows import (
    RalphRunWorkflow,
    _check_failure_route,
    _condition_matches,
    _failed_check_policy_block,
)


def question_plan():
    plan = synthesize_plan({
        "source": "tuff", "source_key": "cond-q", "objective": "Choose a branch",
    })
    plan["steps"] = [
        {"id": "implement", "type": "agent_task", "role": "software_engineer",
         "objective": "Prepare options"},
        {"id": "clarify", "type": "human_question",
         "question": "Which direction should we take?",
         "choices": ["Keep current design", "Switch approach"],
         "needs": ["implement"]},
        {"id": "branch", "type": "agent_task", "role": "software_engineer",
         "objective": "Follow the chosen direction",
         "needs": ["clarify"],
         "when": {"step": "clarify", "equals": "Keep current design"}},
    ]
    return plan


def check_plan():
    plan = synthesize_plan({
        "source": "tuff", "source_key": "cond-c", "objective": "Check a branch",
    })
    plan["steps"] = [
        {"id": "implement", "type": "agent_task", "role": "software_engineer",
         "objective": "Implement the change"},
        {"id": "check", "type": "check", "kind": "artifact.file_nonempty",
         "objective": "Confirm the artifact exists",
         "parameters": {"path": "RESULT.md"}, "needs": ["implement"]},
        {"id": "branch", "type": "agent_task", "role": "software_engineer",
         "objective": "Run only when the check passed",
         "needs": ["check"],
         "when": {"step": "check", "equals": True}},
    ]
    return plan


def empty_plan(steps):
    plan = synthesize_plan({
        "source": "tuff", "source_key": "cond-ordering", "objective": "Order dependencies",
    })
    plan["steps"] = steps
    return plan


def agent_step(step_id="implement", **extra):
    return {"id": step_id, "type": "agent_task", "role": "software_engineer",
            "objective": "Implement the change", **extra}


def question_step(step_id="clarify", **extra):
    return {"id": step_id, "type": "human_question",
            "question": "Which direction should we take?",
            "choices": ["Keep current design", "Switch approach"], **extra}


def check_step(step_id="check", **extra):
    return {"id": step_id, "type": "check", "kind": "artifact.file_nonempty",
            "objective": "Confirm the artifact exists",
            "parameters": {"path": "RESULT.md"}, **extra}


def review_step(step_id="review", **extra):
    return {"id": step_id, "type": "review", "review_roles": ["reviewer", "sre"],
            "objective": "Review the upstream result", **extra}


def publish_step(**extra):
    return {"id": "publish", "type": "policy_action", "kind": "git.publish_branch",
            "target": "proof-main", "branch": "ralph-proof", **extra}


class ConditionValidationTests(unittest.TestCase):
    def test_question_and_check_conditions_validate(self):
        self.assertEqual(validate_plan(question_plan()), ["implement", "clarify", "branch"])
        self.assertEqual(validate_plan(check_plan()), ["implement", "check", "branch"])

    def test_when_fields_are_strict(self):
        for when in ("clarify", None, [], {"step": "clarify"},
                     {"step": "clarify", "equals": "Keep current design", "extra": 1}):
            plan = question_plan()
            plan["steps"][2]["when"] = when
            with self.assertRaisesRegex(PlanValidationError, r"branch\.when must use exactly"):
                validate_plan(plan)
        bad = question_plan()
        bad["steps"][2]["when"] = {"step": 7, "equals": "Keep current design"}
        with self.assertRaisesRegex(PlanValidationError, r"branch\.when\.step must be a step id"):
            validate_plan(bad)

    def test_when_reference_must_be_known_direct_dependency(self):
        bad = question_plan()
        bad["steps"][2]["when"] = {"step": "missing", "equals": "Keep current design"}
        with self.assertRaisesRegex(PlanValidationError, r"branch\.when references unknown step missing"):
            validate_plan(bad)

        bad = question_plan()
        bad["steps"][2]["needs"] = []
        with self.assertRaisesRegex(PlanValidationError, r"branch\.when\.step must be a direct dependency"):
            validate_plan(bad)

    def test_when_reference_type_must_be_human_question_or_check(self):
        bad = question_plan()
        bad["steps"][2]["needs"] = ["implement", "clarify"]
        bad["steps"][2]["when"] = {"step": "implement", "equals": "Keep current design"}
        with self.assertRaisesRegex(PlanValidationError, r"branch\.when references unsupported step type"):
            validate_plan(bad)

    def test_human_question_equals_must_be_a_declared_choice(self):
        bad = question_plan()
        bad["steps"][2]["when"] = {"step": "clarify", "equals": "Something else"}
        with self.assertRaisesRegex(PlanValidationError, r"branch\.when\.equals must be one of clarify choices"):
            validate_plan(bad)

        bad = question_plan()
        bad["steps"][2]["when"] = {"step": "clarify", "equals": True}
        with self.assertRaisesRegex(PlanValidationError, r"branch\.when\.equals must be one of clarify choices"):
            validate_plan(bad)

    def test_check_equals_must_be_a_bool(self):
        for equals in ("true", 1, 0, None, ["passed"]):
            bad = check_plan()
            bad["steps"][2]["when"] = {"step": "check", "equals": equals}
            with self.assertRaisesRegex(PlanValidationError, r"branch\.when\.equals must be a boolean"):
                validate_plan(bad)

    def test_review_accepts_question_and_check_ordering_dependencies(self):
        plan = empty_plan([
            agent_step(),
            question_step(needs=["implement"]),
            review_step(needs=["implement", "clarify"],
                        when={"step": "clarify", "equals": "Keep current design"}),
        ])
        self.assertEqual(validate_plan(plan), ["implement", "clarify", "review"])

        plan = empty_plan([
            agent_step(),
            check_step(needs=["implement"]),
            review_step(needs=["implement", "check"],
                        when={"step": "check", "equals": True}),
        ])
        self.assertEqual(validate_plan(plan), ["implement", "check", "review"])

    def test_check_accepts_question_and_check_ordering_dependencies(self):
        plan = empty_plan([
            agent_step(),
            question_step(needs=["implement"]),
            check_step("verify", needs=["implement", "clarify"],
                       when={"step": "clarify", "equals": "Switch approach"}),
        ])
        self.assertEqual(validate_plan(plan), ["implement", "clarify", "verify"])

        plan = empty_plan([
            agent_step(),
            check_step(needs=["implement"]),
            check_step("verify", needs=["implement", "check"],
                       when={"step": "check", "equals": False}),
        ])
        self.assertEqual(validate_plan(plan), ["implement", "check", "verify"])

    def test_ordering_dependencies_do_not_replace_artifact_producers(self):
        bad = empty_plan([
            question_step(),
            review_step(needs=["clarify"],
                        when={"step": "clarify", "equals": "Keep current design"}),
        ])
        with self.assertRaisesRegex(PlanValidationError, "review must depend on exactly one upstream artifact producer"):
            validate_plan(bad)

        bad = empty_plan([
            question_step(),
            check_step("verify", needs=["clarify"],
                       when={"step": "clarify", "equals": "Keep current design"}),
        ])
        with self.assertRaisesRegex(PlanValidationError, "check must depend on exactly one upstream artifact producer"):
            validate_plan(bad)

        bad = empty_plan([
            agent_step(),
            check_step(needs=["implement"]),
            review_step(needs=["check"],
                        when={"step": "check", "equals": True}),
        ])
        with self.assertRaisesRegex(PlanValidationError, "review must depend on exactly one upstream artifact producer"):
            validate_plan(bad)

        bad = empty_plan([
            agent_step(),
            check_step(needs=["implement"]),
            check_step("verify", needs=["check"],
                       when={"step": "check", "equals": True}),
        ])
        with self.assertRaisesRegex(PlanValidationError, "check must depend on exactly one upstream artifact producer"):
            validate_plan(bad)

    def test_when_does_not_weaken_per_kind_strict_fields(self):
        bad = question_plan()
        bad["steps"][2]["approved"] = True
        with self.assertRaisesRegex(PlanValidationError, "unsupported fields"):
            validate_plan(bad)
        bad = copy.deepcopy(question_plan())
        bad["steps"][2]["when"] = {"step": "clarify", "equals": "Switch approach"}
        validate_plan(bad)


class ConditionEvaluationTests(unittest.TestCase):
    STEPS = {
        "clarify": {"id": "clarify", "type": "human_question"},
        "check": {"id": "check", "type": "check"},
        "implement": {"id": "implement", "type": "agent_task"},
    }

    def test_human_question_matches_exact_choice(self):
        when = {"step": "clarify", "equals": "Keep current design"}
        results = {"clarify": {"answer": "Keep current design"}}
        self.assertEqual(_condition_matches(when, self.STEPS, results), (True, None))
        other = {"clarify": {"answer": "Switch approach"}}
        self.assertEqual(_condition_matches(when, self.STEPS, other), (False, None))
        self.assertEqual(
            _condition_matches({"step": "clarify", "equals": "keep current design"},
                               self.STEPS, results),
            (False, None),
        )

    def test_check_matches_exact_bool(self):
        for passed in (True, False):
            when = {"step": "check", "equals": passed}
            results = {"check": {"passed": passed}}
            self.assertEqual(_condition_matches(when, self.STEPS, results), (True, None))
            opposite = {"check": {"passed": not passed}}
            self.assertEqual(_condition_matches(when, self.STEPS, opposite), (False, None))

    def test_missing_referenced_result_is_an_error(self):
        when = {"step": "check", "equals": True}
        self.assertEqual(_condition_matches(when, self.STEPS, {}),
                         (None, "condition result missing"))
        self.assertEqual(_condition_matches(when, self.STEPS, {"check": {"skipped": True}}),
                         (None, "condition result missing"))
        self.assertEqual(
            _condition_matches({"step": "clarify", "equals": "Keep current design"},
                               self.STEPS, {"clarify": {"skipped": True}}),
            (None, "condition result missing"),
        )

    def test_bad_references_and_malformed_conditions_are_errors(self):
        results = {"implement": {"commit": "a" * 40}}
        for when in (
            {"step": "missing", "equals": True},
            {"step": "implement", "equals": True},
            {"step": "check"},
            "check",
            {"step": "check", "equals": True, "extra": 1},
        ):
            matched, error = _condition_matches(when, self.STEPS, results)
            self.assertIsNone(matched, when)
            self.assertIsInstance(error, str, when)

    def test_no_truthiness_coercion_for_check_results(self):
        when = {"step": "check", "equals": True}
        for passed in (1, "true", None):
            matched, error = _condition_matches(when, self.STEPS, {"check": {"passed": passed}})
            self.assertIsNone(matched)
            self.assertIsNotNone(error)


class CheckFailureRoutingTests(unittest.TestCase):
    async def _run_failed_check(self, with_route):
        steps = [
            agent_step(),
            check_step(needs=["implement"]),
        ]
        if with_route:
            steps.append(agent_step("fallback", needs=["check"],
                                    when={"step": "check", "equals": False}))
        plan = empty_plan(steps)
        order = validate_plan(plan)
        calls = []

        async def execute_activity(name, *positional, **kwargs):
            calls.append(name)
            if name == "plan_request_activity":
                return {"ok": True, "plan": plan, "order": order, "acceptance_required": False}
            if name == "run_agent_activity":
                return {"commit": "a" * 40}
            if name == "record_artifact_activity":
                return {"commit": "b" * 40, "artifact_digest": "c" * 64,
                        "artifact_file": "RESULT.md"}
            if name == "run_check_activity":
                return {"passed": False, "reason": "nope", "details": {}}
            if name == "record_check_artifact_activity":
                return {"passed": False, "artifact_digest": "d" * 64}
            if name == "append_tuff_comment_activity":
                calls.append(("comment", kwargs["args"][1]))
                return None
            if name == "finalize_activity":
                args = kwargs["args"]
                return {"status": args[1], "summary": args[2]}
            raise AssertionError(name)

        with patch.object(workflows.workflow, "execute_activity",
                          new=AsyncMock(side_effect=execute_activity)):
            result = await RalphRunWorkflow().run({"workflow_id": "wf-cond"})
        return result, calls

    def test_failed_check_with_route_continues_to_failure_branch(self):
        result, calls = asyncio.run(self._run_failed_check(True))
        self.assertEqual(result["status"], "completed")
        self.assertEqual(calls.count("run_agent_activity"), 2)
        self.assertIn(("comment", "step-check-check"), calls)
        self.assertIn(("comment", "step-fallback-artifact"), calls)

    def test_failed_check_without_route_still_blocks(self):
        result, calls = asyncio.run(self._run_failed_check(False))
        self.assertEqual(result["status"], "blocked")
        self.assertIn("Check `check` failed", result["summary"])
        self.assertEqual(calls.count("run_agent_activity"), 1)

    def test_route_exists_continues_to_failure_branch(self):
        steps = {
            "check": check_step(),
            "fallback": agent_step("fallback", needs=["check"],
                                   when={"step": "check", "equals": False}),
        }
        order = ["check", "fallback"]
        self.assertTrue(_check_failure_route("check", order, steps))
        matched, error = _condition_matches(
            steps["fallback"]["when"], steps, {"check": {"passed": False}},
        )
        self.assertEqual((matched, error), (True, None))

    def test_no_failure_route_preserves_blocked_finalization(self):
        cases = [
            (["check", "pass_branch"],
             {"check": check_step(),
              "pass_branch": agent_step("pass_branch", needs=["check"],
                                        when={"step": "check", "equals": True})}),
            (["check", "unconditional"], {"check": check_step(),
                                          "unconditional": agent_step("unconditional", needs=["check"])}),
            (["check"], {"check": check_step()}),
            (["early", "check"],
             {"early": agent_step("early", when={"step": "check", "equals": False}),
              "check": check_step()}),
            (["check", "other_condition"],
             {"check": check_step(),
              "other_condition": agent_step("other_condition",
                                            when={"step": "implement", "equals": False})}),
            (["check", "loose_false"],
             {"check": check_step(),
              "loose_false": agent_step("loose_false", needs=["check"],
                                        when={"step": "check", "equals": 0})}),
        ]
        for order, steps in cases:
            self.assertFalse(_check_failure_route("check", order, steps), (order, steps))

    def test_unknown_check_step_has_no_route(self):
        self.assertFalse(_check_failure_route("missing", ["fallback"], {
            "fallback": agent_step("fallback", when={"step": "missing", "equals": False}),
        }))


class PolicyFailureGuardTests(unittest.TestCase):
    STEPS = {
        "implement": agent_step(),
        "check": check_step(needs=["implement"]),
        "remediation": agent_step("remediation", needs=["check"],
                                  when={"step": "check", "equals": False}),
        "review": review_step(needs=["implement", "check"]),
        "publish": publish_step(needs=["review"]),
        "unguarded": publish_step(needs=["review"]),
    }

    def test_pure_helper_blocks_unguarded_failed_check_ancestor(self):
        step = self.STEPS["publish"]
        steps = dict(self.STEPS)
        steps["publish"] = publish_step(needs=["review"])
        results = {
            "implement": {"commit": "a" * 40},
            "check": {"passed": False},
            "review": {"commit": "b" * 40, "artifact_digest": "c" * 64,
                       "artifact_file": "RESULT.md"},
        }
        reason = _failed_check_policy_block(step, "publish", steps, results)
        self.assertIsNotNone(reason)
        self.assertIn("failed check `check`", reason)
        self.assertIn("explicit success guard or completed remediation", reason)
        self.assertEqual(reason, _failed_check_policy_block(step, "publish", steps, results))

    def test_pure_helper_allows_completed_remediation_path(self):
        steps = {
            "implement": agent_step(),
            "check": check_step(needs=["implement"]),
            "remediation": self.STEPS["remediation"],
            "recheck": check_step("recheck", needs=["remediation"]),
            "review": review_step(needs=["remediation", "recheck"]),
            "publish": publish_step(needs=["review"]),
        }
        results = {
            "implement": {"commit": "a" * 40},
            "check": {"passed": False},
            "remediation": {"commit": "b" * 40, "artifact_digest": "c" * 64,
                            "artifact_file": "RESULT.md"},
            "recheck": {"passed": True, "checked_commit": "b" * 40,
                        "checked_artifact_digest": "c" * 64},
            "review": {"commit": "b" * 40, "artifact_digest": "c" * 64,
                       "artifact_file": "RESULT.md"},
        }
        self.assertIsNone(
            _failed_check_policy_block(steps["publish"], "publish", steps, results),
        )

    def test_pure_helper_requires_matching_recheck_kind_and_parameters(self):
        steps = {
            "implement": agent_step(),
            "check": check_step(needs=["implement"]),
            "remediation": self.STEPS["remediation"],
            "recheck": check_step("recheck", needs=["remediation"]),
            "review": review_step(needs=["remediation", "recheck"]),
            "publish": publish_step(needs=["review"]),
        }
        results = {
            "implement": {"commit": "a" * 40},
            "check": {"passed": False},
            "remediation": {"commit": "b" * 40, "artifact_digest": "c" * 64,
                            "artifact_file": "RESULT.md"},
            "recheck": {"passed": True, "checked_commit": "b" * 40,
                        "checked_artifact_digest": "c" * 64},
            "review": {"commit": "b" * 40, "artifact_digest": "c" * 64,
                       "artifact_file": "RESULT.md"},
        }
        self.assertIsNone(
            _failed_check_policy_block(steps["publish"], "publish", steps, results),
        )

        steps["recheck"]["kind"] = "artifact.text_contains"
        steps["recheck"]["parameters"] = {"path": "RESULT.md", "text": "ok"}
        reason = _failed_check_policy_block(steps["publish"], "publish", steps, results)
        self.assertIn("passing recheck bound to the final approved artifact", reason)

        steps["recheck"]["kind"] = steps["check"]["kind"]
        steps["recheck"]["parameters"] = {"path": "OTHER.md"}
        reason = _failed_check_policy_block(steps["publish"], "publish", steps, results)
        self.assertIn("passing recheck bound to the final approved artifact", reason)

    def test_pure_helper_requires_passing_recheck_bound_to_final_artifact(self):
        steps = {
            "implement": agent_step(),
            "check": check_step(needs=["implement"]),
            "review": review_step(
                needs=["implement", "check"],
                when={"step": "check", "equals": False},
            ),
            "publish": publish_step(needs=["review"]),
        }
        results = {
            "implement": {"commit": "a" * 40},
            "check": {"passed": False},
            "review": {"commit": "a" * 40, "artifact_digest": "c" * 64,
                       "artifact_file": "RESULT.md"},
        }
        reason = _failed_check_policy_block(steps["publish"], "publish", steps, results)
        self.assertIn("failed check `check`", reason)
        self.assertIn("passing recheck bound to the final approved artifact", reason)

        steps["recheck"] = check_step("recheck", needs=["review"])
        steps["publish"] = publish_step(needs=["review", "recheck"])
        results["recheck"] = {
            "passed": True, "checked_commit": "d" * 40,
            "checked_artifact_digest": "e" * 64,
        }
        reason = _failed_check_policy_block(steps["publish"], "publish", steps, results)
        self.assertIn("passing recheck bound to the final approved artifact", reason)

        results["recheck"] = {
            "passed": True, "checked_commit": "a" * 40,
            "checked_artifact_digest": "c" * 64,
        }
        self.assertIsNone(
            _failed_check_policy_block(steps["publish"], "publish", steps, results),
        )

    def test_pure_helper_rejects_wait_timer_and_mismatched_artifact_remediation(self):
        steps = {
            "implement": agent_step(),
            "check": check_step(needs=["implement"]),
            "remediation": {
                "id": "remediation", "type": "wait", "kind": "timer", "seconds": 1,
                "objective": "Wait briefly", "needs": ["check"],
                "when": {"step": "check", "equals": False},
            },
            "review": review_step(needs=["implement", "check"]),
            "publish": publish_step(needs=["review", "remediation"]),
        }
        results = {
            "implement": {"commit": "a" * 40},
            "check": {"passed": False},
            "remediation": {"waited_seconds": 1},
            "review": {"commit": "a" * 40, "artifact_digest": "c" * 64,
                       "artifact_file": "RESULT.md"},
        }
        reason = _failed_check_policy_block(steps["publish"], "publish", steps, results)
        self.assertIn("failed check `check`", reason)

        steps["remediation"] = agent_step("remediation", needs=["check"],
                                         when={"step": "check", "equals": False})
        steps["recheck"] = check_step("recheck", needs=["remediation"])
        steps["ack"] = {
            "id": "ack", "type": "wait", "kind": "timer", "seconds": 1,
            "objective": "Acknowledge remediation",
            "needs": ["remediation", "check", "recheck"],
        }
        steps["publish"] = publish_step(needs=["review", "ack"])
        results["remediation"] = {"commit": "d" * 40, "artifact_digest": "e" * 64,
                                  "artifact_file": "OTHER.md"}
        results["recheck"] = {
            "passed": True, "checked_commit": "a" * 40,
            "checked_artifact_digest": "c" * 64,
        }
        reason = _failed_check_policy_block(steps["publish"], "publish", steps, results)
        self.assertIn("failed check `check`", reason)

        results["remediation"] = {"commit": "a" * 40, "artifact_digest": "c" * 64,
                                  "artifact_file": "RESULT.md"}
        self.assertIsNone(
            _failed_check_policy_block(steps["publish"], "publish", steps, results),
        )

    def test_pure_helper_requires_completed_remediation_not_skipped(self):
        steps = {
            "implement": agent_step(),
            "check": check_step(needs=["implement"]),
            "remediation": self.STEPS["remediation"],
            "review": review_step(needs=["remediation"]),
            "publish": publish_step(needs=["review"]),
        }
        results = {
            "implement": {"commit": "a" * 40},
            "check": {"passed": False},
            "remediation": {"skipped": True, "when": {"step": "check", "equals": False}},
            "review": {"commit": "b" * 40, "artifact_digest": "c" * 64,
                       "artifact_file": "RESULT.md"},
        }
        reason = _failed_check_policy_block(steps["publish"], "publish", steps, results)
        self.assertIn("failed check `check`", reason)

        results["remediation"] = {"commit": "b" * 40}
        steps["remediation"] = agent_step("remediation", needs=["check"],
                                         when={"step": "check", "equals": True})
        reason = _failed_check_policy_block(steps["publish"], "publish", steps, results)
        self.assertIn("failed check `check`", reason)

    def test_pure_helper_ignores_passed_or_unrelated_checks(self):
        steps = {
            "implement": agent_step(),
            "check": check_step(needs=["implement"]),
            "review": review_step(needs=["implement"]),
            "publish": publish_step(needs=["review"]),
        }
        results = {
            "implement": {"commit": "a" * 40},
            "check": {"passed": False},
            "review": {"commit": "b" * 40, "artifact_digest": "c" * 64,
                       "artifact_file": "RESULT.md"},
        }
        self.assertIsNone(
            _failed_check_policy_block(steps["publish"], "publish", steps, results),
        )
        failing_steps = dict(steps)
        failing_steps["review"] = review_step(needs=["implement", "check"])
        results["check"] = {"passed": True}
        self.assertIsNone(
            _failed_check_policy_block(failing_steps["publish"], "publish", failing_steps, results),
        )

    async def _run_policy_plan(self, steps, patched=True, captured_results=None):
        plan = empty_plan(steps)
        plan["limits"]["max_steps"] = 8
        order = validate_plan(plan)
        calls = []
        gate_calls = []
        patch_ids = []

        async def execute_activity(name, *positional, **kwargs):
            calls.append(name)
            if name == "plan_request_activity":
                return {"ok": True, "plan": plan, "order": order, "acceptance_required": False}
            if name == "run_agent_activity":
                return {"commit": "a" * 40}
            if name == "record_artifact_activity":
                return {"commit": "b" * 40, "artifact_digest": "c" * 64,
                        "artifact_file": "RESULT.md"}
            if name == "run_check_activity":
                passed = positional[0]["step_id"] == "recheck"
                return {"passed": passed, "reason": None if passed else "nope", "details": {}}
            if name == "record_check_artifact_activity":
                args = kwargs["args"]
                return {"passed": args[4], "artifact_digest": "d" * 64}
            if name == "record_council_artifact_activity":
                return {"artifact_digest": "e" * 64}
            if name == "append_tuff_comment_activity":
                calls.append(("comment", kwargs["args"][1]))
                return None
            if name == "finalize_activity":
                args = kwargs["args"]
                return {"status": args[1], "summary": args[2]}
            raise AssertionError(name)

        async def execute_child_workflow(child, descriptor, **kwargs):
            gate_calls.append(descriptor)
            return {"action_id": descriptor["action_id"], "state": "succeeded"}

        def workflow_patched(patch_id):
            patch_ids.append(patch_id)
            return patched

        original_block = workflows._failed_check_policy_block

        def capture_block(step, step_id, steps_map, results):
            if captured_results is not None:
                captured_results.append(dict(results))
            return original_block(step, step_id, steps_map, results)

        contexts = [
            patch.object(workflows.workflow, "execute_activity",
                         new=AsyncMock(side_effect=execute_activity)),
            patch.object(workflows.workflow, "execute_child_workflow",
                         new=AsyncMock(side_effect=execute_child_workflow)),
            patch.object(workflows.workflow, "patched",
                         new=Mock(side_effect=workflow_patched)),
            patch.object(RalphRunWorkflow, "_council_findings",
                         new=AsyncMock(return_value=[])),
            patch.object(workflows, "_failed_check_policy_block", new=capture_block),
        ]
        for context in contexts:
            context.start()
        try:
            result = await RalphRunWorkflow().run({"workflow_id": "wf-policy"})
        finally:
            for context in reversed(contexts):
                context.stop()
        return result, calls, gate_calls, patch_ids

    def test_unguarded_policy_action_blocked_before_gate(self):
        steps = [
            agent_step(),
            check_step(needs=["implement"]),
            agent_step("fallback", needs=["check"], when={"step": "check", "equals": False}),
            review_step(needs=["implement", "check"]),
            publish_step(needs=["review"]),
        ]
        result, calls, gate_calls, patch_ids = asyncio.run(self._run_policy_plan(steps))
        self.assertEqual(result["status"], "blocked")
        self.assertIn("failed check `check`", result["summary"])
        self.assertIn("explicit success guard or completed remediation", result["summary"])
        self.assertEqual(gate_calls, [])
        self.assertEqual(patch_ids, ["failed-check-policy-guard-v1"])
        self.assertNotIn("prepare_action_activity", calls)

    def test_old_history_without_patch_marker_keeps_gate_path(self):
        steps = [
            agent_step(),
            check_step(needs=["implement"]),
            agent_step("fallback", needs=["check"], when={"step": "check", "equals": False}),
            review_step(needs=["implement", "check"]),
            publish_step(needs=["review"]),
        ]
        result, calls, gate_calls, patch_ids = asyncio.run(
            self._run_policy_plan(steps, patched=False))
        self.assertEqual(result["status"], "completed")
        self.assertEqual(len(gate_calls), 1)
        self.assertEqual(patch_ids, ["failed-check-policy-guard-v1"])

    def test_policy_action_with_success_guard_is_skipped_without_gate(self):
        steps = [
            agent_step(),
            check_step(needs=["implement"]),
            agent_step("fallback", needs=["check"], when={"step": "check", "equals": False}),
            review_step(needs=["implement", "check"], when={"step": "check", "equals": True}),
            publish_step(needs=["review", "check"], when={"step": "check", "equals": True}),
        ]
        result, calls, gate_calls, patch_ids = asyncio.run(self._run_policy_plan(steps))
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["summary"], "Completed without a privileged action.")
        self.assertEqual(gate_calls, [])
        self.assertEqual(patch_ids, [])
        self.assertIn(("comment", "step-publish-skipped"), calls)

    def test_completed_remediation_allows_policy_action_to_proceed(self):
        steps = [
            agent_step(),
            check_step(needs=["implement"]),
            agent_step("remediation", needs=["check"], when={"step": "check", "equals": False}),
            check_step("recheck", needs=["remediation"]),
            review_step(needs=["remediation", "recheck"]),
            publish_step(needs=["review"]),
        ]
        result, calls, gate_calls, patch_ids = asyncio.run(self._run_policy_plan(steps))
        self.assertEqual(result["status"], "completed")
        self.assertEqual(calls.count("run_agent_activity"), 2)
        self.assertEqual(len(gate_calls), 1)
        self.assertEqual(patch_ids, ["failed-check-policy-guard-v1"])
        self.assertIn(("comment", "step-remediation-artifact"), calls)
        self.assertIn(("comment", "step-recheck-check"), calls)

    def test_failure_conditioned_review_without_recheck_blocked_before_gate(self):
        steps = [
            agent_step(),
            check_step(needs=["implement"]),
            review_step(needs=["implement", "check"],
                        when={"step": "check", "equals": False}),
            publish_step(needs=["review"]),
        ]
        result, calls, gate_calls, patch_ids = asyncio.run(self._run_policy_plan(steps))
        self.assertEqual(result["status"], "blocked")
        self.assertIn("passing recheck bound to the final approved artifact", result["summary"])
        self.assertEqual(gate_calls, [])

    def test_workflow_check_result_records_checked_artifact_identity(self):
        steps = [
            agent_step(),
            check_step(needs=["implement"]),
            agent_step("fallback", needs=["check"], when={"step": "check", "equals": False}),
            review_step(needs=["implement", "check"]),
            publish_step(needs=["review"]),
        ]
        captured = []
        asyncio.run(self._run_policy_plan(steps, captured_results=captured))
        check_result = captured[-1]["check"]
        self.assertIs(check_result["passed"], False)
        self.assertEqual(check_result["checked_commit"], "b" * 40)
        self.assertEqual(check_result["checked_artifact_digest"], "c" * 64)

    def test_unrelated_check_failure_does_not_block_policy_action(self):
        steps = [
            agent_step(),
            check_step("side_check", needs=["implement"]),
            agent_step("fallback", needs=["side_check"],
                       when={"step": "side_check", "equals": False}),
            review_step(needs=["implement"]),
            publish_step(needs=["review"]),
        ]
        result, calls, gate_calls, patch_ids = asyncio.run(self._run_policy_plan(steps))
        self.assertEqual(result["status"], "completed")
        self.assertEqual(len(gate_calls), 1)
        self.assertEqual(patch_ids, ["failed-check-policy-guard-v1"])
        self.assertNotIn("blocked", result["summary"].lower())


if __name__ == "__main__":
    unittest.main()
