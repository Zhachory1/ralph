"""Isolated fixture worker used by the local control-plane proof."""

import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import uuid

from .contracts import REVISION_RE


class WorkerError(RuntimeError):
    pass


FIXTURE_SCRIPT = r"""
set -eu
cd /workspace
git init -q -b main
git config user.name "Ralph fixture worker"
git config user.email "fixture@example.invalid"
printf '# Proof artifact\n\n%s\n' "$OBJECTIVE" > RESULT.md
git add RESULT.md
git commit -q -m "fixture worker: create result"
git rev-parse HEAD
"""


def _run(command, *, cwd=None, timeout=60):
    return subprocess.run(
        command, cwd=cwd, timeout=timeout, text=True,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
    )


def docker_command(workspace, objective, image, name="ralph-worker", script=FIXTURE_SCRIPT):
    """The only host-visible resource is the fresh assignment workspace."""
    return [
        "docker", "run", "--rm", "--network", "none", "--read-only",
        "--name", name,
        "--tmpfs", "/tmp", "--user", f"{os.getuid()}:{os.getgid()}",
        "--volume", f"{workspace}:/workspace:rw", "--workdir", "/workspace",
        "--env", f"OBJECTIVE={objective}",
        "--entrypoint", "/bin/sh", image, "-c", script,
    ]


def _stop_container(name):
    subprocess.run(
        ["docker", "rm", "-f", name], stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL, timeout=15, check=False,
    )
    present = subprocess.run(
        ["docker", "inspect", name], stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL, timeout=10, check=False,
    )
    if present.returncode == 0:
        raise WorkerError("worker container could not be stopped")


def _check_cancel(cancel_event):
    if cancel_event is not None and cancel_event.is_set():
        raise WorkerError("worker cancelled")


def run_fixture_assignment(role, objective, workspace_root, artifact_root, image,
                           cancel_event=None, script=FIXTURE_SCRIPT):
    """Run one assignment in Docker with no host network or shared secret.

    The only host directory visible to the container is a fresh workspace.
    The artifact bundle is produced by the trusted host activity after the
    container exits. This is a proof fixture, not a live model call.
    """
    if role != "software_engineer":
        raise WorkerError("fixture worker supports only software_engineer")
    if not isinstance(objective, str) or not objective.strip() or len(objective) > 2000:
        raise WorkerError("assignment objective is invalid")
    _check_cancel(cancel_event)
    workspace_root = Path(workspace_root)
    artifact_root = Path(artifact_root)
    workspace_root.mkdir(parents=True, exist_ok=True, mode=0o700)
    artifact_root.mkdir(parents=True, exist_ok=True, mode=0o700)
    workspace = Path(tempfile.mkdtemp(prefix="ralph-agent-", dir=workspace_root))
    container_name = "ralph-worker-" + uuid.uuid4().hex[:16]
    process = None
    try:
        process = subprocess.Popen(
            docker_command(workspace, objective, image, name=container_name, script=script),
            text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        deadline = time.monotonic() + 60
        while True:
            if cancel_event is not None and cancel_event.is_set():
                process.kill()
                process.communicate()
                _stop_container(container_name)
                raise WorkerError("worker cancelled")
            if time.monotonic() > deadline:
                process.kill()
                process.communicate()
                _stop_container(container_name)
                raise WorkerError("worker timed out")
            try:
                stdout, _ = process.communicate(timeout=0.25)
                break
            except subprocess.TimeoutExpired:
                continue
        if process.returncode != 0:
            raise WorkerError("isolated worker failed")
        lines = [line.strip() for line in stdout.splitlines() if line.strip()]
        if not lines or not REVISION_RE.fullmatch(lines[-1]):
            raise WorkerError("worker did not return a commit")
        commit = lines[-1]
        _check_cancel(cancel_event)
        check = _run(["git", "-C", str(workspace), "cat-file", "-e", commit + "^{commit}"], timeout=10)
        if check.returncode != 0:
            raise WorkerError("worker commit is missing from its workspace")
        _check_cancel(cancel_event)
        bundle = subprocess.run(
            ["git", "-C", str(workspace), "bundle", "create", "-", "HEAD"],
            timeout=20, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
        )
        if bundle.returncode != 0 or not bundle.stdout:
            raise WorkerError("could not create worker artifact bundle")
        _check_cancel(cancel_event)
        digest = hashlib.sha256(bundle.stdout).hexdigest()
        bundle_dir = artifact_root / "bundles"
        bundle_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        bundle_path = bundle_dir / (digest + ".bundle")
        if not bundle_path.exists():
            bundle_path.write_bytes(bundle.stdout)
            os.chmod(bundle_path, 0o600)
        return {
            "commit": commit,
            "artifact_digest": digest,
            "artifact_file": digest + ".bundle",
            "worker": "fixture-isolated",
        }
    finally:
        if process is not None and process.poll() is None:
            process.kill()
            process.communicate()
        try:
            _stop_container(container_name)
        except (WorkerError, subprocess.SubprocessError):
            pass
        shutil.rmtree(workspace, ignore_errors=True)
