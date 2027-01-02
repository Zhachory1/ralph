"""Deterministic check steps validate artifacts without a model."""

from pathlib import Path
import tempfile
import unittest

from ralph_control.activities import _plan_question, _run_registered_check
from ralph_control.plans import (
    PlanValidationError, plan_digest, synthesize_plan, validate_plan,
)


def check_plan():
    plan = synthesize_plan({
        "source": "tuff", "source_key": "check-1", "objective": "Verify result",
    })
    plan["steps"] = [
        {"id": "implement", "type": "agent_task", "role": "software_engineer",
         "objective": "Implement the change"},
        {"id": "verify", "type": "check", "kind": "artifact.file_nonempty",
         "objective": "Verify RESULT.md exists", "parameters": {"path": "RESULT.md"},
         "needs": ["implement"]},
    ]
    return plan


class CheckPlanTests(unittest.TestCase):
    def test_check_step_validates_and_appears_on_plan_card(self):
        plan = check_plan()
        self.assertEqual(validate_plan(plan), ["implement", "verify"])
        card = _plan_question({"plan": plan, "plan_digest": plan_digest(plan)})
        self.assertIn("verify: check artifact.file_nonempty", card)
        self.assertIn('parameters={"path": "RESULT.md"}', card)
        self.assertIn("objective=Verify RESULT.md exists", card)

    def test_check_rejects_unknown_kinds_parameters_and_producers(self):
        bad = check_plan()
        bad["steps"][1]["kind"] = "shell.command"
        with self.assertRaisesRegex(PlanValidationError, "unregistered check kind"):
            validate_plan(bad)

        for path in ("../secret", "/etc/passwd", "a/./b", "", "a\\b"):
            bad = check_plan()
            bad["steps"][1]["parameters"] = {"path": path}
            with self.assertRaisesRegex(PlanValidationError, "parameters.path is invalid"):
                validate_plan(bad)

        bad = check_plan()
        bad["steps"][1]["parameters"] = {"path": "RESULT.md", "extra": 1}
        with self.assertRaisesRegex(PlanValidationError, "must use exactly"):
            validate_plan(bad)

        bad = check_plan()
        bad["steps"][1]["parameters"] = {"path": "RESULT.md"}
        bad["steps"][1]["kind"] = "artifact.text_contains"
        with self.assertRaisesRegex(PlanValidationError, "must use exactly"):
            validate_plan(bad)

        bad = check_plan()
        bad["steps"][1]["kind"] = "artifact.text_contains"
        bad["steps"][1]["parameters"] = {"path": "RESULT.md", "text": "x" * 501}
        with self.assertRaisesRegex(PlanValidationError, "parameters.text is invalid"):
            validate_plan(bad)

        bad = check_plan()
        bad["steps"][1]["needs"] = []
        with self.assertRaisesRegex(PlanValidationError, "upstream artifact producer"):
            validate_plan(bad)

        bad = check_plan()
        bad["steps"].insert(1, {
            "id": "implement_two", "type": "agent_task", "role": "software_engineer",
            "objective": "Second producer",
        })
        bad["steps"][2]["needs"] = ["implement", "implement_two"]
        with self.assertRaisesRegex(PlanValidationError, "exactly one upstream artifact producer"):
            validate_plan(bad)

        bad = check_plan()
        bad["steps"].append({
            "id": "publish", "type": "policy_action", "kind": "git.publish_branch",
            "target": "proof-main", "branch": "ralph-proof", "needs": ["implement"],
        })
        bad["steps"][1]["needs"] = ["publish"]
        with self.assertRaisesRegex(PlanValidationError, "check dependency"):
            validate_plan(bad)


class RegisteredCheckTests(unittest.TestCase):
    def test_file_nonempty_and_text_contains(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            artifact = root / "implement"
            artifact.mkdir()
            target = artifact / "RESULT.md"
            target.write_text("# Result\nneeds-marker\n", encoding="utf-8")
            passed, details, reason = _run_registered_check(
                "artifact.file_nonempty", {"path": "RESULT.md"}, root, "implement",
            )
            self.assertTrue(passed)
            self.assertGreater(details["bytes"], 0)
            self.assertIsNone(reason)
            passed, _, reason = _run_registered_check(
                "artifact.text_contains", {"path": "RESULT.md", "text": "needs-marker"},
                root, "implement",
            )
            self.assertTrue(passed)
            self.assertIsNone(reason)
            passed, _, reason = _run_registered_check(
                "artifact.text_contains", {"path": "RESULT.md", "text": "missing-marker"},
                root, "implement",
            )
            self.assertFalse(passed)
            self.assertIn("not found", reason)

            target.write_text("", encoding="utf-8")
            passed, _, reason = _run_registered_check(
                "artifact.file_nonempty", {"path": "RESULT.md"}, root, "implement",
            )
            self.assertFalse(passed)
            self.assertIn("empty", reason)

            target.unlink()
            passed, _, reason = _run_registered_check(
                "artifact.file_nonempty", {"path": "RESULT.md"}, root, "implement",
            )
            self.assertFalse(passed)
            self.assertIn("missing", reason)

            outside = root / "outside.txt"
            outside.write_text("secret", encoding="utf-8")
            passed, _, reason = _run_registered_check(
                "artifact.file_nonempty", {"path": "../outside.txt"}, root, "implement",
            )
            self.assertFalse(passed)
            self.assertIn("escapes", reason)

            target.symlink_to(outside)
            passed, _, reason = _run_registered_check(
                "artifact.file_nonempty", {"path": "RESULT.md"}, root, "implement",
            )
            self.assertFalse(passed)
            self.assertIn("missing or is a symlink", reason)
            target.unlink()
            sibling = artifact / "sibling.txt"
            sibling.write_text("inside", encoding="utf-8")
            target.symlink_to(sibling)
            passed, _, reason = _run_registered_check(
                "artifact.file_nonempty", {"path": "RESULT.md"}, root, "implement",
            )
            self.assertFalse(passed)
            self.assertIn("missing or is a symlink", reason)

            target.unlink()
            target.write_bytes(b"\xff\xfe")
            passed, _, reason = _run_registered_check(
                "artifact.text_contains", {"path": "RESULT.md", "text": "x"},
                root, "implement",
            )
            self.assertFalse(passed)
            self.assertIn("UTF-8", reason)


if __name__ == "__main__":
    unittest.main()
