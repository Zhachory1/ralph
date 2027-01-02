"""OpenCode worker config uses only the gateway token, never a provider key."""

import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from ralph_control.agent_runner import WorkerError
from unittest.mock import patch
from ralph_control.opencode_runner import (
    INITIAL_RESULT, _assignment_prompt, _docker_command, _resolve_input_root,
    _verify_worker_network, commit_trusted_result, opencode_config,
)


class OpenCodeRunnerTests(unittest.TestCase):
    def test_custom_provider_uses_gateway_token_environment_reference(self):
        config = json.loads(opencode_config("http://host.docker.internal:8788/api/v1", "provider/model"))
        provider = config["providers"]["ralph"]
        self.assertEqual(provider["settings"]["baseURL"], "http://host.docker.internal:8788/api/v1")
        self.assertEqual(provider["settings"]["apiKey"], "{env:RALPH_GATEWAY_TOKEN}")
        self.assertEqual(provider["env"], ["RALPH_GATEWAY_TOKEN"])
        self.assertEqual(provider["models"]["worker"]["modelID"], "provider/model")
        self.assertEqual(config["model"], "ralph/worker")
        self.assertNotIn("OPENROUTER", json.dumps(config).upper())

    def test_worker_git_metadata_is_never_consulted_by_host(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workspace, trusted = root / "workspace", root / "trusted"
            workspace.mkdir()
            trusted.mkdir()
            (workspace / "RESULT.md").write_text("# Updated result\n", encoding="utf-8")
            marker = root / "hook-ran"
            hook = workspace / ".git" / "hooks" / "post-commit"
            hook.parent.mkdir(parents=True)
            hook.write_text("#!/bin/sh\ntouch " + str(marker) + "\n", encoding="utf-8")
            hook.chmod(0o755)
            for args in (["init", "-q", "-b", "main"], ["config", "user.name", "Trusted"],
                         ["config", "user.email", "trusted@example.invalid"]):
                subprocess.run(["git", *args], cwd=trusted, check=True)
            (trusted / "RESULT.md").write_text(INITIAL_RESULT, encoding="utf-8")
            subprocess.run(["git", "add", "RESULT.md"], cwd=trusted, check=True)
            subprocess.run(["git", "commit", "-q", "-m", "initial"], cwd=trusted, check=True)
            revision, bundle = commit_trusted_result(trusted, workspace)
            self.assertRegex(revision, r"^[0-9a-f]{40}$")
            self.assertTrue(bundle)
            self.assertFalse(marker.exists())
            oversized = workspace / "RESULT.md"
            oversized.write_bytes(b"x" * 65537)
            with self.assertRaisesRegex(WorkerError, "too large"):
                commit_trusted_result(trusted, workspace)
            oversized.unlink()
            oversized.symlink_to(trusted / "RESULT.md")
            with self.assertRaisesRegex(WorkerError, "symlink"):
                commit_trusted_result(trusted, workspace)

    def test_network_must_be_internal_and_only_expected_gateway(self):
        def inspected(internal, names):
            payload = [{"Internal": internal, "Containers": {
                str(i): {"Name": "/" + name} for i, name in enumerate(names)
            }}]
            return subprocess.CompletedProcess([], 0, json.dumps(payload), "")
        with patch("ralph_control.opencode_runner.subprocess.run", return_value=inspected(True, ["ralph-gateway"])):
            _verify_worker_network("ralph-net", "ralph-gateway")
        with patch("ralph_control.opencode_runner.subprocess.run", return_value=inspected(False, ["ralph-gateway"])):
            with self.assertRaisesRegex(WorkerError, "must be internal"):
                _verify_worker_network("ralph-net", "ralph-gateway")
        with patch("ralph_control.opencode_runner.subprocess.run", return_value=inspected(True, ["ralph-gateway", "other"])):
            with self.assertRaisesRegex(WorkerError, "only the expected gateway"):
                _verify_worker_network("ralph-net", "ralph-gateway")
        with patch("ralph_control.opencode_runner.subprocess.run", return_value=inspected(True, ["other"])):
            with self.assertRaisesRegex(WorkerError, "only the expected gateway"):
                _verify_worker_network("ralph-net", "ralph-gateway")

    def test_bridge_network_is_refused(self):
        command = " ".join(_docker_command(
            Path("/tmp/w"), Path("/tmp/c"), "obj", "img", "ralph-worker-x", "none", "true",
        ))
        self.assertIn("/tmp/w:/workspace:rw", command)
        self.assertIn("--network none", command)
        self.assertNotIn("/tmp/trusted", command)
        with self.assertRaisesRegex(WorkerError, "confined worker network"):
            # network is validated before any container starts
            from ralph_control.opencode_runner import run_opencode_assignment
            run_opencode_assignment("o", "/tmp/ws", "/tmp/a", "img", "model",
                                    "http://g", "token", network="bridge", gateway_container="gw")

    def test_read_only_role_mounts_inputs_ro_and_only_findings_writable(self):
        command = " ".join(_docker_command(
            Path("/tmp/w"), Path("/tmp/c"), "obj", "img", "ralph-worker-x", "none", "true",
            prompt=_assignment_prompt("researcher", "Investigate", True),
            workspace_read_only=True, writable_file="RESULT.md",
            extra_mounts=[(Path("/tmp/review"), "/review")],
        ))
        self.assertIn("/tmp/w:/workspace:ro", command)
        self.assertIn("/tmp/w/RESULT.md:/workspace/RESULT.md:rw", command)
        self.assertIn("/tmp/review:/review:ro", command)
        self.assertIn("read-only role: researcher", command)
        self.assertIn("mounted read-only at /inputs", command)
        self.assertIn("write only your findings/evidence to RESULT.md", command)

    def test_read_only_role_requires_authorized_evidence_inputs(self):
        with tempfile.TemporaryDirectory() as empty:
            with self.assertRaisesRegex(WorkerError, "empty"):
                _resolve_input_root(empty)
        with tempfile.TemporaryDirectory() as tmp:
            file_path = Path(tmp) / "file.txt"
            file_path.write_text("x", encoding="utf-8")
            self.assertEqual(_resolve_input_root(tmp), Path(tmp).resolve())
            with self.assertRaisesRegex(WorkerError, "unavailable"):
                _resolve_input_root(Path(tmp) / "missing")
            with self.assertRaisesRegex(WorkerError, "must be a directory"):
                _resolve_input_root(file_path)
        with self.assertRaisesRegex(WorkerError, "requires authorized evidence inputs"):
            _resolve_input_root(None)
        with self.assertRaisesRegex(WorkerError, "cannot be the host root"):
            _resolve_input_root("/")
        from ralph_control.opencode_runner import run_opencode_assignment
        with self.assertRaisesRegex(WorkerError, "requires authorized evidence inputs"):
            run_opencode_assignment("o", "/tmp/ws", "/tmp/a", "img", "model",
                                    "http://g", "token", network="bridge", gateway_container="gw",
                                    role="researcher")

    def test_unknown_role_is_rejected_before_runner_network_checks(self):
        from ralph_control.opencode_runner import run_opencode_assignment
        with self.assertRaisesRegex(WorkerError, "assignment role is invalid"):
            run_opencode_assignment("o", "/tmp/ws", "/tmp/a", "img", "model",
                                    "http://g", "token", network="bridge", gateway_container="gw",
                                    role="unregistered")


if __name__ == "__main__":
    unittest.main()
