"""Conditional plan edges and pure condition evaluation."""

import copy
import unittest

from ralph_control.plans import PlanValidationError, synthesize_plan, validate_plan
from ralph_control.workflows import _condition_matches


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


if __name__ == "__main__":
    unittest.main()
