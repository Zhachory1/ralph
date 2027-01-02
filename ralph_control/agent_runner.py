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


def docker_command(workspace, objective, image, name="ralph-worker", script=FIXTURE_SCRIPT,
                   extra_env=None):
    """The only host-visible resource is the fresh assignment workspace."""
    env = ["--env", f"OBJECTIVE={objective}"]
    for key, value in (extra_env or {}).items():
        env.extend(["--env", f"{key}={value}"])
    return [
        "docker", "run", "--rm", "--network", "none", "--read-only",
        "--name", name,
        "--tmpfs", "/tmp", "--user", f"{os.getuid()}:{os.getgid()}",
        "--volume", f"{workspace}:/workspace:rw", "--workdir", "/workspace",
        *env,
        "--entrypoint", "/bin/sh", image, "-c", script,
    ]


COUNCIL_SCRIPT = r"""
set -eu
printf 'role=%s\n' "$ROLE"
printf 'finding=No blocking findings in fixture council review.\n'
"""


def parse_council_output(stdout, role, objective):
    values = {}
    for line in stdout.splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            if key in ("role", "finding"):
                values[key] = value.strip()
    if values.get("role") != role or not values.get("finding"):
        raise WorkerError("invalid council output")
    return {"role": role, "objective": objective, "finding": values["finding"], "blocking": False}


def run_fixture_council(role, objective, workspace_root, image, cancel_event=None, container_name=None):
    """Run one read-only council reviewer in the same isolated container shape."""
    if not isinstance(role, str) or not role or not isinstance(objective, str) or not objective.strip():
        raise WorkerError("council assignment is invalid")
    _check_cancel(cancel_event)
    workspace_root = Path(workspace_root)
    workspace_root.mkdir(parents=True, exist_ok=True, mode=0o700)
    workspace = Path(tempfile.mkdtemp(prefix="ralph-council-", dir=workspace_root))
    name = container_name or ("ralph-worker-" + uuid.uuid4().hex[:16])
    if not name.startswith("ralph-worker-"):
        raise WorkerError("invalid container name")
    process = None
    result = None
    result_error = None
    cleanup_error = None
    try:
        process = subprocess.Popen(
            docker_command(workspace, objective, image, name=name, script=COUNCIL_SCRIPT,
                           extra_env={"ROLE": role}),
            text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        deadline = time.monotonic() + 60
        while True:
            if cancel_event is not None and cancel_event.is_set():
                process.kill()
                process.communicate()
                raise WorkerError("worker cancelled")
            if time.monotonic() > deadline:
                process.kill()
                process.communicate()
                raise WorkerError("worker timed out")
            try:
                stdout, _ = process.communicate(timeout=0.25)
                break
            except subprocess.TimeoutExpired:
                continue
        if process.returncode != 0:
            raise WorkerError("isolated council worker failed")
        result = parse_council_output(stdout, role, objective)
    except BaseException as error:
        result_error = error
    finally:
        if process is not None and process.poll() is None:
            process.kill()
            process.communicate()
        try:
            _stop_container(name)
        except (WorkerError, subprocess.SubprocessError) as error:
            cleanup_error = error
        if cleanup_error is None:
            shutil.rmtree(workspace, ignore_errors=True)
    if cleanup_error is not None:
        if result_error is not None:
            raise WorkerError(f"{result_error}; container cleanup unverified: {cleanup_error}") from result_error
        raise cleanup_error
    if result_error is not None:
        raise result_error
    return result


def _container_state(name):
    try:
        result = subprocess.run(
            ["docker", "inspect", name], text=True,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10, check=False,
        )
    except (subprocess.SubprocessError, OSError):
        return "unknown"
    if result.returncode == 0:
        return "present"
    message = (result.stderr or "").lower()
    if "no such object" in message or "no such container" in message or "no such" in message:
        return "absent"
    return "unknown"


def _stop_container(name):
    try:
        subprocess.run(
            ["docker", "rm", "-f", name], text=True, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, timeout=15, check=False,
        )
    except (subprocess.SubprocessError, OSError) as error:
        raise WorkerError("container cleanup could not be verified") from error
    state = _container_state(name)
    if state == "absent":
        return
    if state == "present":
        raise WorkerError("worker container could not be stopped")
    raise WorkerError("container cleanup could not be verified")


def _check_cancel(cancel_event):
    if cancel_event is not None and cancel_event.is_set():
        raise WorkerError("worker cancelled")


def run_fixture_assignment(role, objective, workspace_root, artifact_root, image,
                           cancel_event=None, script=FIXTURE_SCRIPT, container_name=None):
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
    name = container_name or ("ralph-worker-" + uuid.uuid4().hex[:16])
    if not isinstance(name, str) or not name.startswith("ralph-worker-"):
        raise WorkerError("invalid container name")
    process = None
    result = None
    result_error = None
    cleanup_error = None
    try:
        process = subprocess.Popen(
            docker_command(workspace, objective, image, name=name, script=script),
            text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        deadline = time.monotonic() + 60
        while True:
            if cancel_event is not None and cancel_event.is_set():
                process.kill()
                process.communicate()
                raise WorkerError("worker cancelled")
            if time.monotonic() > deadline:
                process.kill()
                process.communicate()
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
        _check_cancel(cancel_event)
        if not bundle_path.exists():
            bundle_path.write_bytes(bundle.stdout)
            os.chmod(bundle_path, 0o600)
        result = {
            "commit": commit,
            "artifact_digest": digest,
            "artifact_file": digest + ".bundle",
            "worker": "fixture-isolated",
        }
    except BaseException as error:
        result_error = error
    finally:
        if process is not None and process.poll() is None:
            process.kill()
            process.communicate()
        try:
            _stop_container(name)
        except (WorkerError, subprocess.SubprocessError) as error:
            cleanup_error = error
        if cleanup_error is None:
            shutil.rmtree(workspace, ignore_errors=True)
    if cleanup_error is not None:
        if result_error is not None:
            raise WorkerError(f"{result_error}; container cleanup unverified: {cleanup_error}") from result_error
        raise cleanup_error
    if result_error is not None:
        raise result_error
    return result
