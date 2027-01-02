"""Run one real OpenCode assignment in an isolated container via the host gateway."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile
import time
import uuid

from .agent_runner import WorkerError, _check_cancel, _stop_container
from .contracts import REVISION_RE, STEP_RE
from .plans import ROLE_REGISTRY


OPENCODE_SCRIPT = r"""
set -eu
mkdir -p "$HOME/.config/opencode"
cp /ralph-config/opencode.jsonc "$HOME/.config/opencode/opencode.jsonc"
cd /workspace
opencode run --format json --model ralph/worker --auto "$PROMPT"
"""
INITIAL_RESULT = "# Proof artifact\n\nInitial content.\n"
MAX_RESULT_BYTES = 65536


def opencode_config(base_url, model_id):
    if not base_url.startswith(("http://", "https://")) or not model_id:
        raise ValueError("gateway URL and model are required")
    return json.dumps({
        "$schema": "https://opencode.ai/config.json",
        "model": "ralph/worker",
        "providers": {"ralph": {
            "name": "Ralph model gateway", "env": ["RALPH_GATEWAY_TOKEN"],
            "package": "@opencode/ai/providers/openai-compatible",
            "settings": {"baseURL": base_url, "apiKey": "{env:RALPH_GATEWAY_TOKEN}"},
            "models": {"worker": {
                "modelID": model_id,
                "capabilities": {"tools": True, "input": ["text"], "output": ["text"]},
                "limit": {"context": 32768, "output": 4096},
            }},
        }},
    }, indent=2)


def _assignment_prompt(role, objective, read_only, prior_artifacts=False):
    prior_line = (
        "Read-only prior artifact revisions are mounted at /prior/<step-id>/. "
        "Inspect them before writing the revised RESULT.md.\n"
        if prior_artifacts else ""
    )
    if read_only:
        return ("You are acting in the read-only role: " + role + ".\n"
                "Authorized project/evidence inputs are mounted read-only at /inputs. "
                "Do not modify project or input files. Inspect the mounted inputs and write only "
                "your findings/evidence to RESULT.md in the current workspace.\n"
                + prior_line
                + "Assignment objective: " + objective + "\nKeep the file short and finish.")
    return ("You are acting as role: " + role + ".\n" + prior_line
            + "Edit RESULT.md in the current workspace so it clearly states this assignment objective: "
            + objective + "\nKeep the file short and finish.")


def _resolve_input_root(input_root):
    if not input_root:
        raise WorkerError("read-only assignment requires authorized evidence inputs")
    try:
        path = Path(input_root).resolve(strict=True)
    except OSError:
        raise WorkerError("authorized evidence inputs are unavailable") from None
    if not path.is_dir():
        raise WorkerError("authorized evidence inputs must be a directory")
    if path == Path("/"):
        raise WorkerError("authorized evidence inputs cannot be the host root")
    try:
        if not any(path.iterdir()):
            raise WorkerError("authorized evidence inputs are empty")
    except OSError:
        raise WorkerError("authorized evidence inputs are unreadable") from None
    return path


def _docker_command(workspace, config_dir, objective, image, name, network, script, prompt=None,
                    workspace_read_only=False, writable_file=None, extra_mounts=()):
    if prompt is None:
        prompt = ("Edit RESULT.md in the current workspace so it clearly states this assignment objective: "
                  + objective + "\nKeep the file short and finish.")
    volumes = [
        f"{workspace}:/workspace:{'ro' if workspace_read_only else 'rw'}",
        f"{config_dir}:/ralph-config:ro",
    ]
    if writable_file is not None:
        volumes.append(f"{Path(workspace) / writable_file}:/workspace/{writable_file}:rw")
    for host, container in extra_mounts:
        volumes.append(f"{host}:{container}:ro")
    command = [
        "docker", "run", "--rm", "--read-only", "--log-driver", "none", "--network", network,
        "--name", name, "--tmpfs", "/tmp", "--user", f"{os.getuid()}:{os.getgid()}",
    ]
    for volume in volumes:
        command.extend(["--volume", volume])
    command.extend([
        "--workdir", "/workspace", "--env", "HOME=/tmp/home", "--env", "RALPH_GATEWAY_TOKEN",
        "--env", f"PROMPT={prompt}", "--entrypoint", "/bin/sh", image, "-c", script,
    ])
    return command


def _git(args, cwd=None, timeout=15):
    return subprocess.run(["git", *args], cwd=cwd, text=True, timeout=timeout,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)


def _verify_worker_network(network, gateway_container=None):
    if not isinstance(network, str) or not network or network in ("bridge", "host", "none"):
        raise WorkerError("a confined worker network is required (not bridge)")
    if not isinstance(gateway_container, str) or not gateway_container:
        raise WorkerError("an expected gateway container name is required")
    try:
        result = subprocess.run(
            ["docker", "network", "inspect", network], text=True,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15, check=False,
        )
        details = json.loads(result.stdout) if result.returncode == 0 else None
    except (subprocess.SubprocessError, OSError, json.JSONDecodeError):
        raise WorkerError("worker network could not be verified") from None
    if (not isinstance(details, list) or len(details) != 1 or not isinstance(details[0], dict)
            or details[0].get("Internal") is not True
            or not isinstance(details[0].get("Containers"), dict)):
        raise WorkerError("worker network must be internal with one gateway endpoint")
    names = []
    for endpoint in details[0]["Containers"].values():
        name = endpoint.get("Name") if isinstance(endpoint, dict) else None
        if isinstance(name, str):
            names.append(name.lstrip("/"))
    if names != [gateway_container]:
        raise WorkerError("worker network must contain only the expected gateway container")


def import_worker_result(workspace, trusted, initial=INITIAL_RESULT):
    """Copy only a bounded regular RESULT.md into a host-owned repository."""
    result = Path(workspace) / "RESULT.md"
    try:
        fd = os.open(str(result), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        raise WorkerError("OpenCode RESULT.md is missing or is a symlink") from None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise WorkerError("OpenCode RESULT.md is not a regular file")
        with os.fdopen(fd, "rb", closefd=False) as file:
            data = file.read(MAX_RESULT_BYTES + 1)
        if len(data) > MAX_RESULT_BYTES:
            raise WorkerError("OpenCode RESULT.md is too large")
    finally:
        os.close(fd)
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise WorkerError("OpenCode RESULT.md is not UTF-8") from None
    if not text.strip() or text == initial:
        raise WorkerError("OpenCode worker made no result change")
    (Path(trusted) / "RESULT.md").write_text(text, encoding="utf-8")
    return text


def commit_trusted_result(trusted, workspace, initial=INITIAL_RESULT):
    import_worker_result(workspace, trusted, initial)
    for args in (["add", "RESULT.md"], ["commit", "-q", "-m", "opencode worker: update result"]):
        result = _git(args, cwd=trusted)
        if result.returncode != 0:
            raise WorkerError("could not commit trusted OpenCode result")
    revision = _git(["rev-parse", "HEAD"], cwd=trusted).stdout.strip()
    if not REVISION_RE.fullmatch(revision):
        raise WorkerError("trusted commit revision is invalid")
    bundle = subprocess.run(["git", "-C", str(trusted), "bundle", "create", "-", "HEAD"],
                            timeout=20, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
    if bundle.returncode != 0 or not bundle.stdout:
        raise WorkerError("could not create OpenCode artifact bundle")
    return revision, bundle.stdout


COUNCIL_SCRIPT = r"""
set -eu
mkdir -p "$HOME/.config/opencode"
cp /ralph-config/opencode.jsonc "$HOME/.config/opencode/opencode.jsonc"
cd /workspace
opencode run --format json --model ralph/worker --auto "$PROMPT"
"""


def _read_council_result(workspace, role):
    path = Path(workspace) / "COUNCIL.json"
    try:
        fd = os.open(str(path), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        raise WorkerError("OpenCode COUNCIL.json is missing or is a symlink") from None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise WorkerError("OpenCode COUNCIL.json is not a regular file")
        with os.fdopen(fd, "rb", closefd=False) as file:
            data = file.read(65537)
        if len(data) > 65536:
            raise WorkerError("OpenCode COUNCIL.json is too large")
    finally:
        os.close(fd)
    try:
        value = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise WorkerError("OpenCode COUNCIL.json is invalid") from None
    if (not isinstance(value, dict) or value.get("role") != role
            or not isinstance(value.get("finding"), str) or not value["finding"].strip()
            or len(value["finding"]) > 4000 or type(value.get("blocking")) is not bool):
        raise WorkerError("OpenCode council result is invalid")
    return {"role": role, "finding": value["finding"].strip(), "blocking": value["blocking"]}


def _read_verified_bundle(artifact_root, ref):
    if not isinstance(ref, dict) or set(ref) != {"commit", "artifact_digest", "artifact_file"}:
        raise WorkerError("council artifact reference is invalid")
    commit = ref.get("commit")
    digest = ref.get("artifact_digest")
    artifact_file = ref.get("artifact_file")
    if not isinstance(commit, str) or not REVISION_RE.fullmatch(commit):
        raise WorkerError("council artifact revision is invalid")
    if (not isinstance(digest, str) or len(digest) != 64
            or any(char not in "0123456789abcdef" for char in digest)):
        raise WorkerError("council artifact digest is invalid")
    if artifact_file != digest + ".bundle":
        raise WorkerError("council artifact file is invalid")
    bundle = Path(artifact_root) / "bundles" / artifact_file
    try:
        fd = os.open(str(bundle), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        raise WorkerError("council artifact bundle is missing or is a symlink") from None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise WorkerError("council artifact bundle is not a regular file")
        chunks = []
        hasher = hashlib.sha256()
        while True:
            data = os.read(fd, 1024 * 1024)
            if not data:
                break
            chunks.append(data)
            hasher.update(data)
    finally:
        os.close(fd)
    if hasher.hexdigest() != digest:
        raise WorkerError("council artifact bundle digest mismatch")
    return b"".join(chunks)


def _prepare_review_tree(artifact_root, artifact_refs, workspace_root):
    """Extract each exact upstream commit into a read-only review tree."""
    if not artifact_refs:
        return None
    if not isinstance(artifact_refs, dict):
        raise WorkerError("council artifact references are invalid")
    if not artifact_root:
        raise WorkerError("council artifact store is unavailable")
    review_root = Path(tempfile.mkdtemp(prefix="ralph-council-review-", dir=workspace_root))
    try:
        for needed, ref in sorted(artifact_refs.items()):
            if not isinstance(needed, str) or not STEP_RE.fullmatch(needed):
                raise WorkerError("council artifact step id is invalid")
            bundle = _read_verified_bundle(artifact_root, ref)
            scratch = Path(tempfile.mkdtemp(prefix="ralph-council-bundle-", dir=workspace_root))
            try:
                bundle_path = scratch / "artifact.bundle"
                bundle_path.write_bytes(bundle)
                os.chmod(bundle_path, 0o600)
                destination = review_root / needed
                destination.mkdir()
                for args in (
                    ["init", "-q"],
                    ["fetch", "-q", str(bundle_path), "HEAD"],
                    ["checkout", "-q", "FETCH_HEAD"],
                ):
                    fetched = _git(args, cwd=destination)
                    if fetched.returncode != 0:
                        raise WorkerError("council artifact could not be loaded")
                revision = _git(["rev-parse", "HEAD"], cwd=destination).stdout.strip()
                if revision != ref["commit"]:
                    raise WorkerError("council artifact revision mismatch")
                shutil.rmtree(destination / ".git")
            finally:
                shutil.rmtree(scratch, ignore_errors=True)
        return review_root
    except BaseException:
        shutil.rmtree(review_root, ignore_errors=True)
        raise


def _create_council_network(gateway_container):
    if not isinstance(gateway_container, str) or not gateway_container:
        raise WorkerError("an expected gateway container name is required")
    name = "ralph-council-" + uuid.uuid4().hex[:12]
    created = subprocess.run(
        ["docker", "network", "create", "--internal", name], text=True,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15, check=False,
    )
    if created.returncode != 0:
        raise WorkerError("could not create isolated council network")
    connected = subprocess.run(
        ["docker", "network", "connect", name, gateway_container], text=True,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15, check=False,
    )
    if connected.returncode != 0:
        subprocess.run(["docker", "network", "rm", "-f", name], stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, timeout=15, check=False)
        raise WorkerError("could not attach gateway to council network")
    try:
        _verify_worker_network(name, gateway_container)
    except Exception:
        subprocess.run(["docker", "network", "rm", "-f", name], stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, timeout=15, check=False)
        raise
    return name


def run_opencode_council(role, objective, workspace_root, image, model_id, gateway_url,
                         gateway_token, cancel_event=None, container_name=None,
                         gateway_container=None, artifact_refs=None, artifact_root=None,
                         deadline_seconds=150, script=COUNCIL_SCRIPT):
    if not isinstance(role, str) or not role or not isinstance(objective, str) or not objective.strip():
        raise WorkerError("council assignment is invalid")
    if not gateway_token or not gateway_url or not model_id:
        raise WorkerError("gateway URL, token, and model are required")
    _check_cancel(cancel_event)
    workspace_root = Path(workspace_root)
    workspace_root.mkdir(parents=True, exist_ok=True, mode=0o700)
    workspace = Path(tempfile.mkdtemp(prefix="ralph-opencode-council-", dir=workspace_root))
    config_dir = Path(tempfile.mkdtemp(prefix="ralph-council-config-", dir=workspace_root))
    name = container_name or ("ralph-worker-" + uuid.uuid4().hex[:16])
    council_network = None
    review_root = None
    process = None
    result = None
    result_error = None
    cleanup_error = None
    try:
        review_root = _prepare_review_tree(artifact_root, artifact_refs, workspace_root)
        council_network = _create_council_network(gateway_container)
        (config_dir / "opencode.jsonc").write_text(opencode_config(gateway_url, model_id), encoding="utf-8")
        os.chmod(config_dir / "opencode.jsonc", 0o600)
        (workspace / "COUNCIL.json").write_text(
            '{"role":"","finding":"","blocking":false}\n', encoding="utf-8"
        )
        artifact_text = ""
        if artifact_refs:
            artifact_text = (
                "\nThe exact artifacts/revisions under review are mounted read-only at "
                "/review/<step-id>/: " + json.dumps(artifact_refs, sort_keys=True)
                + "\nInspect those mounted files before writing COUNCIL.json.\n"
            )
        prompt = ("You are a read-only council reviewer serving as role: " + role + ".\n"
                  "Review this objective: " + objective + artifact_text + "\n"
                  "Edit the existing COUNCIL.json file in the current workspace so it contains valid JSON "
                  "with role set exactly to this role, a concise finding with no secrets, and a boolean blocking. "
                  "Do not modify any other file. Finish after editing COUNCIL.json.")
        env = {key: value for key, value in os.environ.items() if key in ("PATH", "DOCKER_HOST", "DOCKER_CONFIG")}
        env["RALPH_GATEWAY_TOKEN"] = gateway_token
        extra_mounts = [(review_root, "/review")] if review_root is not None else ()
        command = _docker_command(
            workspace, config_dir, objective, image, name, council_network, script,
            prompt=prompt, workspace_read_only=True, writable_file="COUNCIL.json",
            extra_mounts=extra_mounts,
        )
        process = subprocess.Popen(command, text=True, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, env=env)
        deadline = time.monotonic() + deadline_seconds
        while True:
            if cancel_event is not None and cancel_event.is_set():
                process.kill(); process.wait(); raise WorkerError("worker cancelled")
            if time.monotonic() > deadline:
                process.kill(); process.wait(); raise WorkerError("worker timed out")
            try:
                process.wait(timeout=0.25)
                break
            except subprocess.TimeoutExpired:
                continue
        if process.returncode != 0:
            raise WorkerError("OpenCode council worker failed")
        _check_cancel(cancel_event)
        result = _read_council_result(workspace, role)
        result["objective"] = objective
    except BaseException as error:
        result_error = error
    finally:
        if process is not None and process.poll() is None:
            process.kill(); process.wait()
        try:
            _stop_container(name)
        except (WorkerError, subprocess.SubprocessError) as error:
            cleanup_error = error
        if council_network is not None:
            subprocess.run(
                ["docker", "network", "disconnect", "-f", council_network, gateway_container],
                text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15, check=False,
            )
            removed = subprocess.run(
                ["docker", "network", "rm", "-f", council_network], text=True,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15, check=False,
            )
            if removed.returncode != 0 and cleanup_error is None:
                cleanup_error = WorkerError("council network cleanup unverified")
        if cleanup_error is None:
            directories = [workspace, config_dir]
            if review_root is not None:
                directories.append(review_root)
            for directory in directories:
                shutil.rmtree(directory, ignore_errors=True)
    if cleanup_error is not None:
        if result_error is not None:
            raise WorkerError(f"{result_error}; container cleanup unverified: {cleanup_error}") from result_error
        raise cleanup_error
    if result_error is not None:
        raise result_error
    return result


def run_opencode_assignment(objective, workspace_root, artifact_root, image, model_id,
                            gateway_url, gateway_token, cancel_event=None, container_name=None,
                            network="none", gateway_container=None, deadline_seconds=150,
                            role="software_engineer", input_root=None, artifact_refs=None,
                            script=OPENCODE_SCRIPT):
    if not isinstance(objective, str) or not objective.strip() or len(objective) > 2000:
        raise WorkerError("assignment objective is invalid")
    if not isinstance(role, str) or role not in ROLE_REGISTRY:
        raise WorkerError("assignment role is invalid")
    read_only = ROLE_REGISTRY[role]["read_only"]
    resolved_input_root = _resolve_input_root(input_root) if read_only else None
    if not gateway_token or not gateway_url or not model_id:
        raise WorkerError("gateway URL, token, and model are required")
    _verify_worker_network(network, gateway_container)
    _check_cancel(cancel_event)
    roots = [Path(workspace_root), Path(artifact_root)]
    for root in roots:
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
    workspace = Path(tempfile.mkdtemp(prefix="ralph-opencode-", dir=roots[0]))
    trusted = Path(tempfile.mkdtemp(prefix="ralph-trusted-", dir=roots[0]))
    config_dir = Path(tempfile.mkdtemp(prefix="ralph-config-", dir=roots[0]))
    name = container_name or ("ralph-worker-" + uuid.uuid4().hex[:16])
    prior_root = None
    process = None
    result = None
    result_error = None
    cleanup_error = None
    try:
        prior_root = _prepare_review_tree(roots[1], artifact_refs, roots[0])
        _git(["init", "-q", "-b", "main"], cwd=trusted)
        _git(["config", "user.name", "Ralph OpenCode worker"], cwd=trusted)
        _git(["config", "user.email", "opencode-worker@example.invalid"], cwd=trusted)
        (trusted / "RESULT.md").write_text(INITIAL_RESULT, encoding="utf-8")
        _git(["add", "RESULT.md"], cwd=trusted)
        _git(["commit", "-q", "-m", "initial trusted workspace"], cwd=trusted)
        (workspace / "RESULT.md").write_text(INITIAL_RESULT, encoding="utf-8")
        (config_dir / "opencode.jsonc").write_text(opencode_config(gateway_url, model_id), encoding="utf-8")
        os.chmod(config_dir / "opencode.jsonc", 0o600)
        env = {key: value for key, value in os.environ.items() if key in ("PATH", "DOCKER_HOST", "DOCKER_CONFIG")}
        env["RALPH_GATEWAY_TOKEN"] = gateway_token
        extra_mounts = []
        if resolved_input_root is not None:
            extra_mounts.append((resolved_input_root, "/inputs"))
        if prior_root is not None:
            extra_mounts.append((prior_root, "/prior"))
        command = _docker_command(
            workspace, config_dir, objective, image, name, network, script,
            prompt=_assignment_prompt(role, objective, read_only, prior_root is not None),
            workspace_read_only=read_only,
            writable_file="RESULT.md" if read_only else None,
            extra_mounts=extra_mounts,
        )
        process = subprocess.Popen(command, text=True, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, env=env)
        deadline = time.monotonic() + deadline_seconds
        while True:
            if cancel_event is not None and cancel_event.is_set():
                process.kill(); process.wait(); raise WorkerError("worker cancelled")
            if time.monotonic() > deadline:
                process.kill(); process.wait(); raise WorkerError("worker timed out")
            try:
                process.wait(timeout=0.25)
                break
            except subprocess.TimeoutExpired:
                continue
        if process.returncode != 0:
            raise WorkerError("OpenCode worker failed")
        _check_cancel(cancel_event)
        revision, bundle = commit_trusted_result(trusted, workspace)
        _check_cancel(cancel_event)
        digest = hashlib.sha256(bundle).hexdigest()
        bundle_dir = roots[1] / "bundles"
        bundle_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        bundle_path = bundle_dir / (digest + ".bundle")
        if not bundle_path.exists():
            bundle_path.write_bytes(bundle); os.chmod(bundle_path, 0o600)
        result = {"commit": revision, "artifact_digest": digest, "artifact_file": digest + ".bundle",
                  "worker": "opencode", "output_bytes": 0}
    except BaseException as error:
        result_error = error
    finally:
        if process is not None and process.poll() is None:
            process.kill(); process.wait()
        try:
            _stop_container(name)
        except (WorkerError, subprocess.SubprocessError) as error:
            cleanup_error = error
        if cleanup_error is None:
            directories = [workspace, trusted, config_dir]
            if prior_root is not None:
                directories.append(prior_root)
            for directory in directories:
                shutil.rmtree(directory, ignore_errors=True)
    if cleanup_error is not None:
        if result_error is not None:
            raise WorkerError(f"{result_error}; container cleanup unverified: {cleanup_error}") from result_error
        raise cleanup_error
    if result_error is not None:
        raise result_error
    return result
