"""Council fan-out output validation and read-only role checks."""

import asyncio
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from temporalio.exceptions import ApplicationError

from ralph_control.activities import _check_fixture_council, _cleanup_failure
from ralph_control.agent_runner import WorkerError, parse_council_output
from ralph_control.plans import PlanValidationError, synthesize_plan, template_plan, validate_plan
from ralph_control.workflows import (
    CouncilFailure, _council_artifact_refs, _drain_council_handles, _is_cleanup_unverified,
)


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

    def test_failed_reviewer_cancels_and_drains_sibling_before_failure(self):
        events = []

        async def failing():
            await asyncio.sleep(0.01)
            raise RuntimeError("reviewer failed")

        async def slow():
            try:
                await asyncio.sleep(10)
            except asyncio.CancelledError:
                events.append("cancelled")
                await asyncio.sleep(0.02)
                events.append("drained")
                raise

        async def run():
            tasks = [asyncio.create_task(failing()), asyncio.create_task(slow())]
            with self.assertRaises(CouncilFailure) as caught:
                await _drain_council_handles(tasks, wait_fn=asyncio.wait)
            return caught.exception

        error = asyncio.run(run())
        self.assertFalse(error.cleanup_unverified)
        self.assertEqual(events, ["cancelled", "drained"])

    def test_unverified_cleanup_is_reported_distinctly(self):
        async def failing():
            await asyncio.sleep(0.01)
            raise RuntimeError("reviewer failed")

        async def bad_cleanup():
            try:
                await asyncio.sleep(10)
            except asyncio.CancelledError:
                raise RuntimeError("container cleanup unverified: daemon unavailable")

        async def run():
            with self.assertRaises(CouncilFailure) as caught:
                await _drain_council_handles([
                    asyncio.create_task(failing()), asyncio.create_task(bad_cleanup()),
                ], wait_fn=asyncio.wait)
            return caught.exception

        self.assertTrue(asyncio.run(run()).cleanup_unverified)

    def test_timeout_without_cleanup_ack_is_pending_reconciliation(self):
        async def slow():
            await asyncio.sleep(10)

        async def run():
            with self.assertRaises(CouncilFailure) as caught:
                await _drain_council_handles([asyncio.create_task(slow())], wait_fn=asyncio.wait)
            return caught.exception

        # A normal task does not time out here; exercise timeout classification
        # directly and through a timeout-like failed reviewer task.
        async def timeout_failure():
            await asyncio.sleep(0.01)
            raise TimeoutError("activity timed out")

        async def failing_run():
            with self.assertRaises(CouncilFailure) as caught:
                await _drain_council_handles([asyncio.create_task(timeout_failure())], wait_fn=asyncio.wait)
            return caught.exception

        self.assertTrue(asyncio.run(failing_run()).cleanup_unverified)

    def test_cleanup_failure_is_non_retryable_typed_and_nested(self):
        failure = _cleanup_failure(WorkerError("container cleanup could not be verified"))
        self.assertEqual(failure.type, "CleanupUnverified")
        self.assertTrue(failure.non_retryable)
        inner = RuntimeError("worker container could not be stopped")
        outer = RuntimeError("activity failed")
        outer.__cause__ = inner
        self.assertTrue(_is_cleanup_unverified(outer))

    def test_valid_read_only_council_plan_passes(self):
        plan = synthesize_plan({
            "source": "tuff", "source_key": "task-council",
            "objective": "Design a small feature",
        })
        plan["steps"].insert(0, {
            "id": "design_review",
            "type": "review",
            "review_roles": ["reviewer", "sre"],
            "objective": "Review the design for risk and operability",
        })
        order = validate_plan(plan)
        self.assertEqual(set(order), {"design_review", "implement", "review", "publish"})
        self.assertLess(order.index("implement"), order.index("publish"))
        from ralph_control.plans import ROLE_REGISTRY
        self.assertTrue(ROLE_REGISTRY["researcher"]["read_only"])
        self.assertEqual(template_plan("investigation-spike", {"objective": "Investigate"})["steps"][0]["role"], "researcher")

    def test_spike_template_preserves_investigation_instruction(self):
        plan = template_plan("investigation-spike", {"objective": "x" * 2000})
        objective = plan["steps"][0]["objective"]
        self.assertTrue(objective.startswith("Investigate the question"))
        self.assertIn("Request: ", objective)
        self.assertLessEqual(len(objective), 2000)
        validate_plan(plan)

    def test_open_code_template_councils_use_inspectable_artifacts_and_inputs(self):
        from ralph_control.opencode_runner import _assignment_prompt, _resolve_input_root
        ml = template_plan("ml-experiment", {"objective": "Evaluate a model"})
        ml_order = validate_plan(ml)
        self.assertLess(ml_order.index("review"), ml_order.index("publish"))
        ml_steps = {step["id"]: step for step in ml["steps"]}
        self.assertTrue(any(step["type"] == "policy_action" for step in ml["steps"]))
        artifact = {"commit": "a" * 40, "artifact_digest": "b" * 64, "artifact_file": "b" * 64 + ".bundle"}
        refs, missing = _council_artifact_refs(ml_steps["review"], ml_steps, {"implement": artifact})
        self.assertEqual((refs, missing), ({"implement": artifact}, []))
        spike = template_plan("investigation-spike", {"objective": "Investigate a flaky job"})
        validate_plan(spike)
        self.assertEqual(spike["steps"][0]["role"], "researcher")
        self.assertIn("Investigate the question", spike["steps"][0]["objective"])
        self.assertFalse(any(step["type"] == "policy_action" for step in spike["steps"]))
        with tempfile.TemporaryDirectory() as tmp:
            evidence = Path(tmp) / "evidence"
            evidence.mkdir()
            (evidence / "note.md").write_text("authorized evidence\n", encoding="utf-8")
            self.assertEqual(_resolve_input_root(evidence), evidence.resolve())
        prompt = _assignment_prompt("researcher", "Investigate a flaky job", True)
        self.assertIn("/inputs", prompt)
        self.assertIn("RESULT.md", prompt)

    def test_council_review_tree_materializes_exact_commit_and_rejects_tampering(self):
        from ralph_control.opencode_runner import _prepare_review_tree
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = root / "repo"
            repo.mkdir()
            env = {**os.environ, "GIT_AUTHOR_NAME": "Test", "GIT_AUTHOR_EMAIL": "test@example.invalid",
                   "GIT_COMMITTER_NAME": "Test", "GIT_COMMITTER_EMAIL": "test@example.invalid"}
            for args in (["init", "-q", "-b", "main"], ["config", "user.name", "Test"],
                         ["config", "user.email", "test@example.invalid"]):
                subprocess.run(["git", "-C", str(repo), *args], check=True, env=env)
            (repo / "RESULT.md").write_text("# Exact reviewed content\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(repo), "add", "RESULT.md"], check=True, env=env)
            subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "artifact"], check=True, env=env)
            commit = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"],
                                    capture_output=True, text=True, check=True).stdout.strip()
            bundle = subprocess.run(["git", "-C", str(repo), "bundle", "create", "-", "HEAD"],
                                    capture_output=True, check=True).stdout
            digest = hashlib.sha256(bundle).hexdigest()
            artifact_root = root / "artifacts"
            (artifact_root / "bundles").mkdir(parents=True)
            bundle_path = artifact_root / "bundles" / (digest + ".bundle")
            bundle_path.write_bytes(bundle)
            ref = {"commit": commit, "artifact_digest": digest, "artifact_file": digest + ".bundle"}
            review = _prepare_review_tree(artifact_root, {"implement": ref}, root)
            self.assertEqual((review / "implement" / "RESULT.md").read_text(encoding="utf-8"),
                             "# Exact reviewed content\n")
            self.assertFalse((review / "implement" / ".git").exists())
            bundle_path.write_bytes(b"tampered")
            with self.assertRaisesRegex(WorkerError, "digest mismatch"):
                _prepare_review_tree(artifact_root, {"implement": ref}, root)
            bundle_path.unlink()
            with self.assertRaisesRegex(WorkerError, "missing or is a symlink"):
                _prepare_review_tree(artifact_root, {"implement": ref}, root)

    def test_fixture_council_is_rejected_for_artifact_or_publish_bound_runs(self):
        _check_fixture_council({"artifact_refs": {}, "publish_bound": False})
        with self.assertRaises(ApplicationError):
            _check_fixture_council({"artifact_refs": {"implement": {"commit": "x"}}})
        with self.assertRaises(ApplicationError):
            _check_fixture_council({"artifact_refs": {}, "publish_bound": True})

    def test_review_ordering_dependency_is_not_an_artifact_input(self):
        plan = synthesize_plan({
            "source": "tuff", "source_key": "task-council-order",
            "objective": "Review a small feature",
        })
        plan["steps"].insert(0, {
            "id": "design_review", "type": "review", "review_roles": ["reviewer", "sre"],
            "objective": "Review the design",
        })
        plan["steps"].insert(1, {
            "id": "audit", "type": "review", "review_roles": ["reviewer", "cfo"],
            "objective": "Audit the prior review", "needs": ["review", "design_review"],
            "rework_role": "software_engineer", "max_rounds": 1,
        })
        plan["steps"][-1]["needs"] = ["audit"]
        plan["limits"]["max_steps"] = 5
        validate_plan(plan)
        steps = {step["id"]: step for step in plan["steps"]}
        refs, missing = _council_artifact_refs(
            steps["audit"], steps, {"design_review": {"council": {}}},
        )
        self.assertEqual((refs, missing), ({}, ["review"]))
        artifact = {"commit": "a" * 40, "artifact_digest": "b" * 64, "artifact_file": "b" * 64 + ".bundle"}
        refs, missing = _council_artifact_refs(
            steps["audit"], steps, {"review": artifact, "design_review": {"council": {}}},
        )
        self.assertEqual((refs, missing), ({"review": artifact}, []))
        refs, missing = _council_artifact_refs(steps["design_review"], steps, {})
        self.assertEqual((refs, missing), ({}, []))
        refs, missing = _council_artifact_refs(steps["review"], steps, {})
        self.assertEqual((refs, missing), ({}, ["implement"]))

    def test_council_cannot_depend_on_policy_action(self):
        plan = synthesize_plan({
            "source": "tuff", "source_key": "task-council-policy",
            "objective": "Review a small feature",
        })
        plan["steps"].insert(0, {
            "id": "publish_review", "type": "review", "review_roles": ["reviewer", "sre"],
            "objective": "Review the publish", "needs": ["publish"],
        })
        with self.assertRaisesRegex(PlanValidationError, "review dependency"):
            validate_plan(plan)


if __name__ == "__main__":
    unittest.main()
