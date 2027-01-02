"""Checks that the proof worker has only its workspace and no host network."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time as time_module
import unittest

from ralph_control.agent_runner import WorkerError, docker_command, run_fixture_assignment


class RunnerTests(unittest.TestCase):
    def test_container_command_has_no_host_secret_or_target_mount(self):
        command = docker_command(Path("/tmp/workspace"), "make a proof", "alpine/git:2.56.1")
        self.assertIn("--network", command)
        self.assertEqual(command[command.index("--network") + 1], "none")
        self.assertIn("--read-only", command)
        self.assertEqual(command.count("--volume"), 1)
        volume = command[command.index("--volume") + 1]
        self.assertTrue(volume.startswith("/tmp/workspace:/workspace:"))
        env_values = [command[i + 1] for i, value in enumerate(command) if value == "--env"]
        self.assertEqual(env_values, ["OBJECTIVE=make a proof"])
        self.assertNotIn("RALPH_GATE_TARGETS", " ".join(command))
        self.assertNotIn("TOKEN", " ".join(command))

    @unittest.skipUnless(shutil.which("docker"), "Docker is not installed")
    def test_isolated_fixture_worker_returns_a_verified_artifact(self):
        if subprocess.run(["docker", "info"], stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL, check=False).returncode != 0:
            self.skipTest("Docker daemon is unavailable")
        # Docker Desktop shares the home directory on macOS, not every
        # system temp directory used by unittest.
        with tempfile.TemporaryDirectory(dir=str(Path.home())) as tmp:
            root = Path(tmp)
            result = run_fixture_assignment(
                "software_engineer", "runner proof", root / "ws", root / "artifacts",
                "alpine/git:2.56.1",
            )
            self.assertRegex(result["commit"], r"^[0-9a-f]{40}$")
            self.assertRegex(result["artifact_digest"], r"^[0-9a-f]{64}$")
            self.assertTrue((root / "artifacts" / "bundles" / result["artifact_file"]).is_file())

    @unittest.skipUnless(shutil.which("docker"), "Docker is not installed")
    def test_cancel_stops_the_container_and_cleans_workspace(self):
        if subprocess.run(["docker", "info"], stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL, check=False).returncode != 0:
            self.skipTest("Docker daemon is unavailable")
        container_name = "ralph-worker-test-" + str(os.getpid())
        with tempfile.TemporaryDirectory(dir=str(Path.home())) as tmp:
            root = Path(tmp)
            cancel = threading.Event()
            error = []

            def work():
                try:
                    run_fixture_assignment(
                        "software_engineer", "cancelled assignment", root / "ws",
                        root / "artifacts", "alpine/git:2.56.1",
                        cancel_event=cancel, script="sleep 30",
                        container_name=container_name,
                    )
                except Exception as exc:
                    error.append(exc)

            thread = threading.Thread(target=work)
            thread.start()
            observed = False
            deadline = time_module.monotonic() + 10
            while time_module.monotonic() < deadline:
                state = subprocess.run(
                    ["docker", "inspect", container_name], stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL, check=False,
                )
                if state.returncode == 0:
                    observed = True
                    break
                time_module.sleep(0.1)
            self.assertTrue(observed, "worker container was never observed")
            cancel.set()
            thread.join(timeout=15)
            self.assertFalse(thread.is_alive())
            self.assertTrue(any(isinstance(exc, WorkerError) and "cancelled" in str(exc) for exc in error))
            self.assertEqual(list((root / "ws").glob("ralph-agent-*")), [])
            after = subprocess.run(
                ["docker", "inspect", container_name], text=True,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
            )
            self.assertNotEqual(after.returncode, 0)
            self.assertIn("no such", (after.stderr or "").lower())


if __name__ == "__main__":
    unittest.main()
