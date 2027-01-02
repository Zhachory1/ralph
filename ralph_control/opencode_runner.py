"""Run one real OpenCode assignment in an isolated container via the host gateway."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import uuid

from .agent_runner import WorkerError, _check_cancel, _stop_container
from .contracts import REVISION_RE


OPENCODE_SCRIPT = r"""
set -eu
mkdir -p "$HOME/.config/opencode"
cp /ralph-config/opencode.jsonc "$HOME/.config/opencode/opencode.jsonc"
cd /workspace
opencode run --format json --model ralph/worker --auto "$PROMPT"
"""


def opencode_config(base_url, model_id):
    if not base_url.startswith(("http://", "https://")) or not model_id:
        raise ValueError("gateway URL and model are required")
    return json.dumps({
        "$schema": "https://opencode.ai/config.json",
        "model": "ralph/worker",
        "providers": {
            "ralph": {
                "name": "Ralph model gateway",
                "env": ["RALPH_GATEWAY_TOKEN"],
                "package": "@opencode/ai/providers/openai-compatible",
                "settings": {
                    "baseURL": base_url,
                    "apiKey": "{env:RALPH_GATEWAY_TOKEN}",
                },
                "models": {
                    "worker": {
                        "modelID": model_id,
                        "capabilities": {"tools": True, "input": ["text"], "output": ["text"]},
                        "limit": {"context": 32768, "output": 4096},
                    }
                },
            }
        },
    }, indent=2)


def _docker_command(workspace, config_dir, objective, image, name, model_id, gateway_url):
    prompt = (
        "Edit RESULT.md in the current workspace so it clearly states this assignment objective: "
        + objective + "\nKeep the file short and finish."
    )
    return [
        "docker", "run", "--rm", "--read-only", "--network", "bridge",
        "--add-host", "host.docker.internal:host-gateway",
        "--name", name, "--tmpfs", "/tmp",
        "--user", f"{os.getuid()}:{os.getgid()}",
        "--volume", f"{workspace}:/workspace:rw",
        "--volume", f"{config_dir}:/ralph-config:ro",
        "--workdir", "/workspace",
        "--env", "HOME=/tmp/home",
        "--env", "RALPH_GATEWAY_TOKEN",
        "--env", f"PROMPT={prompt}",
        "--entrypoint", "/bin/sh", image, "-c", OPENCODE_SCRIPT,
    ]


def _git(args, cwd=None, timeout=15):
    return subprocess.run(
        ["git", *args], cwd=cwd, text=True, timeout=timeout,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
    )


def run_opencode_assignment(objective, workspace_root, artifact_root, image, model_id,
                            gateway_url, gateway_token, cancel_event=None, container_name=None):
    if not isinstance(objective, str) or not objective.strip() or len(objective) > 2000:
        raise WorkerError("assignment objective is invalid")
    if not gateway_token or not gateway_url or not model_id:
        raise WorkerError("gateway URL, token, and model are required")
    _check_cancel(cancel_event)
    workspace_root = Path(workspace_root)
    artifact_root = Path(artifact_root)
    workspace_root.mkdir(parents=True, exist_ok=True, mode=0o700)
    artifact_root.mkdir(parents=True, exist_ok=True, mode=0o700)
    workspace = Path(tempfile.mkdtemp(prefix="ralph-opencode-", dir=workspace_root))
    config_dir = Path(tempfile.mkdtemp(prefix="ralph-config-", dir=workspace_root))
    name = container_name or ("ralph-worker-" + uuid.uuid4().hex[:16])
    process = None
    result = None
    result_error = None
    cleanup_error = None
    try:
        _git(["init", "-q", "-b", "main"], cwd=workspace)
        _git(["config", "user.name", "Ralph OpenCode worker"], cwd=workspace)
        _git(["config", "user.email", "opencode-worker@example.invalid"], cwd=workspace)
        (workspace / "RESULT.md").write_text("# Proof artifact\n\nInitial content.\n", encoding="utf-8")
        _git(["add", "RESULT.md"], cwd=workspace)
        _git(["commit", "-q", "-m", "initial workspace"], cwd=workspace)
        (config_dir / "opencode.jsonc").write_text(
            opencode_config(gateway_url, model_id), encoding="utf-8"
        )
        os.chmod(config_dir / "opencode.jsonc", 0o600)
        env = {key: value for key, value in os.environ.items()
               if key in ("PATH", "DOCKER_HOST", "DOCKER_CONFIG")}
        command = _docker_command(workspace, config_dir, objective, image, name, model_id, gateway_url)
        # Put the gateway token in the child env, never in argv.
        env["RALPH_GATEWAY_TOKEN"] = gateway_token
        process = subprocess.Popen(command, text=True, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, env=env)
        deadline = time.monotonic() + 180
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
            raise WorkerError("OpenCode worker failed")
        status = _git(["status", "--porcelain"], cwd=workspace)
        if status.returncode != 0 or not status.stdout.strip():
            raise WorkerError("OpenCode worker made no workspace change")
        _check_cancel(cancel_event)
        add = _git(["add", "-A"], cwd=workspace)
        commit = _git(["commit", "-q", "-m", "opencode worker: update result"], cwd=workspace)
        if add.returncode != 0 or commit.returncode != 0:
            raise WorkerError("could not commit OpenCode workspace change")
        revision = _git(["rev-parse", "HEAD"], cwd=workspace).stdout.strip()
        if not REVISION_RE.fullmatch(revision):
            raise WorkerError("OpenCode worker did not produce a commit")
        bundle = subprocess.run(
            ["git", "-C", str(workspace), "bundle", "create", "-", "HEAD"],
            timeout=20, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
        )
        if bundle.returncode != 0 or not bundle.stdout:
            raise WorkerError("could not create OpenCode artifact bundle")
        _check_cancel(cancel_event)
        digest = hashlib.sha256(bundle.stdout).hexdigest()
        bundle_dir = artifact_root / "bundles"
        bundle_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        bundle_path = bundle_dir / (digest + ".bundle")
        if not bundle_path.exists():
            bundle_path.write_bytes(bundle.stdout)
            os.chmod(bundle_path, 0o600)
        result = {
            "commit": revision, "artifact_digest": digest,
            "artifact_file": digest + ".bundle", "worker": "opencode",
            "output_bytes": len(stdout),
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
            shutil.rmtree(config_dir, ignore_errors=True)
    if cleanup_error is not None:
        if result_error is not None:
            raise WorkerError(f"{result_error}; container cleanup unverified: {cleanup_error}") from result_error
        raise cleanup_error
    if result_error is not None:
        raise result_error
    return result
