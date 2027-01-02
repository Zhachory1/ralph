"""Deterministic check steps read exact commit blobs without checkout conversion."""

import hashlib
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from ralph_control.activities import _plan_question, _run_registered_check
from ralph_control.agent_runner import WorkerError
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


def make_artifact(root, files):
    repo = root / "repo"
    repo.mkdir()
    env = {**os.environ, "GIT_AUTHOR_NAME": "Test", "GIT_AUTHOR_EMAIL": "test@example.invalid",
           "GIT_COMMITTER_NAME": "Test", "GIT_COMMITTER_EMAIL": "test@example.invalid"}
    for args in (["init", "-q", "-b", "main"], ["config", "user.name", "Test"],
                 ["config", "user.email", "test@example.invalid"]):
        subprocess.run(["git", "-C", str(repo), *args], check=True, env=env)
    for name, data in files.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(data, str):
            path.write_text(data, encoding="utf-8")
        else:
            path.write_bytes(data)
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True, env=env)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "artifact"], check=True, env=env)
    commit = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"],
                            capture_output=True, text=True, check=True).stdout.strip()
    bundle = subprocess.run(["git", "-C", str(repo), "bundle", "create", "-", "HEAD"],
                            capture_output=True, check=True).stdout
    digest = hashlib.sha256(bundle).hexdigest()
    bundles = root / "artifacts" / "bundles"
    bundles.mkdir(parents=True)
    (bundles / (digest + ".bundle")).write_bytes(bundle)
    return root / "artifacts", {
        "commit": commit, "artifact_digest": digest, "artifact_file": digest + ".bundle",
    }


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
    def test_checks_read_exact_blob_not_checkout_conversion(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            artifacts, ref = make_artifact(root, {
                ".gitattributes": "RESULT.md text eol=crlf\n",
                "RESULT.md": "line1\nline2\n",
                "empty.txt": "",
                "bad.txt": b"\xff\xfe",
            })
            workspace = root / "workspace"
            workspace.mkdir()
            passed, details, reason = _run_registered_check(
                "artifact.file_nonempty", {"path": "RESULT.md"}, artifacts, ref, workspace,
            )
            self.assertTrue(passed, reason)
            self.assertEqual(details["bytes"], len(b"line1\nline2\n"))
            passed, details, reason = _run_registered_check(
                "artifact.text_contains", {"path": "RESULT.md", "text": "line1\nline2"},
                artifacts, ref, workspace,
            )
            self.assertTrue(passed, reason)
            passed, _, reason = _run_registered_check(
                "artifact.text_contains", {"path": "RESULT.md", "text": "line1\r\nline2"},
                artifacts, ref, workspace,
            )
            self.assertFalse(passed)
            self.assertIn("not found", reason)
            passed, _, reason = _run_registered_check(
                "artifact.file_nonempty", {"path": "empty.txt"}, artifacts, ref, workspace,
            )
            self.assertFalse(passed)
            self.assertIn("empty", reason)
            passed, _, reason = _run_registered_check(
                "artifact.file_nonempty", {"path": "missing.txt"}, artifacts, ref, workspace,
            )
            self.assertFalse(passed)
            self.assertIn("missing", reason)
            passed, _, reason = _run_registered_check(
                "artifact.text_contains", {"path": "bad.txt", "text": "x"},
                artifacts, ref, workspace,
            )
            self.assertFalse(passed)
            self.assertIn("UTF-8", reason)
            passed, _, reason = _run_registered_check(
                "artifact.file_nonempty", {"path": "../outside.txt"}, artifacts, ref, workspace,
            )
            self.assertFalse(passed)
            self.assertIn("path is invalid", reason)

    def test_declared_commit_must_be_bundle_tip(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = root / "repo"
            repo.mkdir()
            env = {**os.environ, "GIT_AUTHOR_NAME": "Test", "GIT_AUTHOR_EMAIL": "test@example.invalid",
                   "GIT_COMMITTER_NAME": "Test", "GIT_COMMITTER_EMAIL": "test@example.invalid"}
            for args in (["init", "-q", "-b", "main"], ["config", "user.name", "Test"],
                         ["config", "user.email", "test@example.invalid"]):
                subprocess.run(["git", "-C", str(repo), *args], check=True, env=env)
            (repo / "RESULT.md").write_text("first\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(repo), "add", "RESULT.md"], check=True, env=env)
            subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "first"], check=True, env=env)
            first = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"],
                                   capture_output=True, text=True, check=True).stdout.strip()
            (repo / "RESULT.md").write_text("second\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(repo), "commit", "-q", "-am", "second"], check=True, env=env)
            bundle = subprocess.run(["git", "-C", str(repo), "bundle", "create", "-", "HEAD"],
                                    capture_output=True, check=True).stdout
            digest = hashlib.sha256(bundle).hexdigest()
            artifacts = root / "artifacts"
            (artifacts / "bundles").mkdir(parents=True)
            (artifacts / "bundles" / (digest + ".bundle")).write_bytes(bundle)
            ref = {"commit": first, "artifact_digest": digest,
                   "artifact_file": digest + ".bundle"}
            workspace = root / "workspace"
            workspace.mkdir()
            with self.assertRaisesRegex(WorkerError, "revision mismatch"):
                _run_registered_check(
                    "artifact.text_contains", {"path": "RESULT.md", "text": "second"},
                    artifacts, ref, workspace,
                )

    def test_symlink_blob_is_not_a_regular_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = root / "repo"
            repo.mkdir()
            env = {**os.environ, "GIT_AUTHOR_NAME": "Test", "GIT_AUTHOR_EMAIL": "test@example.invalid",
                   "GIT_COMMITTER_NAME": "Test", "GIT_COMMITTER_EMAIL": "test@example.invalid"}
            for args in (["init", "-q", "-b", "main"], ["config", "user.name", "Test"],
                         ["config", "user.email", "test@example.invalid"]):
                subprocess.run(["git", "-C", str(repo), *args], check=True, env=env)
            link = repo / "RESULT.md"
            link.symlink_to("inside.txt")
            (repo / "inside.txt").write_text("data", encoding="utf-8")
            subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True, env=env)
            subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "symlink"], check=True, env=env)
            commit = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"],
                                    capture_output=True, text=True, check=True).stdout.strip()
            bundle = subprocess.run(["git", "-C", str(repo), "bundle", "create", "-", "HEAD"],
                                    capture_output=True, check=True).stdout
            digest = hashlib.sha256(bundle).hexdigest()
            artifacts = root / "artifacts"
            (artifacts / "bundles").mkdir(parents=True)
            (artifacts / "bundles" / (digest + ".bundle")).write_bytes(bundle)
            ref = {"commit": commit, "artifact_digest": digest, "artifact_file": digest + ".bundle"}
            workspace = root / "workspace"
            workspace.mkdir()
            passed, _, reason = _run_registered_check(
                "artifact.file_nonempty", {"path": "RESULT.md"}, artifacts, ref, workspace,
            )
            self.assertFalse(passed)
            self.assertIn("regular file", reason)


if __name__ == "__main__":
    unittest.main()
