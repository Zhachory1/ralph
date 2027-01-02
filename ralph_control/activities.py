"""Temporal activities for plan handling, Tuff projection, and sandboxed work."""

import asyncio
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from temporalio import activity
from temporalio.exceptions import ApplicationError

from .agent_runner import WorkerError, run_fixture_assignment, run_fixture_council
from .contracts import CleanupUnverified, ContractError, REVISION_RE, canonical_json, sha256_text
from .plans import (
    ARTIFACT_PATH_RE, CHECK_KINDS, PlanValidationError, choose_plan, human_question_text,
    plan_digest, validate_plan,
)
from .store import Conflict, Store
from .tuff import TuffAdapter, TuffClient


CONTROL_ENV = (
    "RALPH_CONTROL_DATABASE_URL",
    "RALPH_CONTROL_TUFF_URL",
    "RALPH_CONTROL_TUFF_TOKEN",
)


def _required_env(name):
    value = os.environ.get(name)
    if not value:
        raise RuntimeError(f"missing required control environment: {name}")
    return value


def _control_store():
    return Store(_required_env("RALPH_CONTROL_DATABASE_URL"))


def _control_adapter(task_id):
    client = TuffClient(
        _required_env("RALPH_CONTROL_TUFF_URL"),
        _required_env("RALPH_CONTROL_TUFF_TOKEN"),
        os.environ.get("RALPH_CONTROL_TUFF_CAFILE"),
    )
    return TuffAdapter(client, task_id, _required_env("RALPH_CONTROL_TUFF_AGENT_ID"))


def _plan_question(plan):
    details = []
    for step in plan["plan"]["steps"]:
        needs = ",".join(step.get("needs", [])) or "none"
        objective = step.get("objective", "")
        if step["type"] == "agent_task":
            detail = f"{step['id']}: agent_task role={step['role']} needs={needs} objective={objective}"
        elif step["type"] == "policy_action":
            detail = (f"{step['id']}: policy_action {step['kind']} target={step['target']} "
                      f"branch={step['branch']} needs={needs}")
        elif step["type"] == "council_review":
            detail = (f"{step['id']}: council_review roles={','.join(step['review_roles'])} "
                      f"needs={needs} objective={objective}")
        elif step["type"] == "review_cycle":
            detail = (f"{step['id']}: review_cycle rework_role={step['rework_role']} "
                      f"review_roles={','.join(step['review_roles'])} max_rounds={step['max_rounds']} "
                      f"needs={needs} objective={objective}")
        elif step["type"] == "human_question":
            detail = (f"{step['id']}: human_question needs={needs} "
                      f"question={step['question']} choices={','.join(step['choices'])}")
        elif step["type"] == "check":
            detail = (f"{step['id']}: check {step['kind']} needs={needs} objective={objective} "
                      f"parameters={json.dumps(step.get('parameters', {}), sort_keys=True)}")
        elif step["type"] == "wait":
            detail = (f"{step['id']}: wait kind={step['kind']} seconds={step['seconds']} "
                      f"needs={needs} objective={objective}")
        else:
            detail = f"{step['id']}: {step['type']} needs={needs}"
        if step.get("limits"):
            detail += " limits=" + json.dumps(step["limits"], sort_keys=True)
        details.append("- " + detail)
    limits = json.dumps(plan["plan"]["limits"], sort_keys=True)
    return (
        "Ralph composed a new workflow plan for this request.\n\n"
        f"- Plan: `{plan['plan']['plan_id']}` v{plan['plan']['plan_version']}\n"
        f"- Plan digest: `{plan['plan_digest']}`\n"
        f"- Objective: {plan['plan']['objective']}\n"
        f"- Limits: `{limits}`\n"
        "- Steps:\n" + "\n".join(details) + "\n\n"
        "Approve this exact plan version to let non-read-only steps run, or deny it."
    )


def _answer_label(answer, question_id, labels):
    if not isinstance(answer, dict):
        return None
    if answer.get("question_id") != question_id:
        return None
    if answer.get("answered") is not True:
        return None
    if answer.get("closed") or answer.get("closed_why") or answer.get("replaced"):
        return None
    if answer.get("standing") is True or answer.get("approved") is False:
        return None
    if answer.get("text") not in (None, ""):
        return None
    if not (answer.get("answered_by") or answer.get("answered_by_name")):
        return None
    label = answer.get("label")
    return label if label in labels else None


@activity.defn
async def plan_request_activity(request):
    def work():
        store = _control_store()
        run_id = request["workflow_id"]
        try:
            plan = choose_plan(request)
            digest = plan_digest(plan)
            order = validate_plan(plan)
            row = store.record_plan(
                run_id, plan, digest, plan["origin"], plan["acceptance_required"]
            )
            store.set_request_status(run_id, "planning")
            return {
                "ok": True,
                "plan": row["plan"],
                "plan_digest": row["plan_digest"],
                "origin": row["origin"],
                "acceptance_required": row["acceptance_required"],
                "order": order,
                "plan_version": row["plan_version"],
            }
        except (PlanValidationError, ContractError) as error:
            store.set_request_status(run_id, "blocked_plan")
            return {"ok": False, "error": str(error)}
    return await asyncio.to_thread(work)


@activity.defn
async def prepare_plan_question_activity(run_id):
    def work():
        store = _control_store()
        request = store.get_request(run_id)
        plan = store.get_plan(run_id)
        marker = f"plan:{run_id}:v{plan['plan_version']}:{plan['plan_digest']}"
        existing = store.find_question(marker)
        if existing:
            return {"question_id": existing["question_id"], "marker": marker}
        adapter = _control_adapter(request["work_item_ref"])
        question = _plan_question(plan)
        found = adapter.find_question(marker, ("Approve current plan", "Deny"), question)
        if found is None:
            found = adapter.ask(question, marker, choices=("Approve current plan", "Deny"))
        store.record_plan_question(
            found, marker, request["work_item_ref"], run_id, "plan_acceptance",
            {"question": question, "choices": ["Approve current plan", "Deny"]},
        )
        return {"question_id": found, "marker": marker}
    return await asyncio.to_thread(work)


@activity.defn
async def poll_plan_question_activity(run_id, question_id):
    def work():
        store = _control_store()
        plan = store.get_plan(run_id)
        if not plan:
            return {"state": "blocked", "error": "plan is missing"}
        marker = f"plan:{run_id}:v{plan['plan_version']}:{plan['plan_digest']}"
        question = store.get_question(question_id)
        if (not question or question["run_id"] != run_id
                or question["purpose"] != "plan_acceptance"
                or question["question_marker"] != marker):
            return {"state": "blocked", "error": "plan question is not bound to this plan"}
        if plan["accepted_at"]:
            if plan["acceptance_question_id"] == question_id:
                return {"state": "approved"}
            return {"state": "blocked", "error": "plan was accepted by another question"}
        request = store.get_request(run_id)
        adapter = _control_adapter(request["work_item_ref"])
        answer = adapter.get_answer(question_id)
        label = _answer_label(answer, question_id, ("Approve current plan", "Deny"))
        if label == "Approve current plan":
            actor = answer.get("answered_by") or answer.get("answered_by_name") or "unknown"
            try:
                store.accept_plan(run_id, plan["plan_version"], plan["plan_digest"], question_id, actor)
            except Conflict:
                store.set_request_status(run_id, "blocked_plan")
                return {"state": "blocked", "error": "plan changed before acceptance"}
            store.set_request_status(run_id, "plan_accepted")
            return {"state": "approved", "answered_by": actor}
        if label == "Deny":
            store.set_request_status(run_id, "plan_denied")
            return {"state": "denied"}
        if answer.get("answered") is True or answer.get("closed") or answer.get("closed_why"):
            store.set_request_status(run_id, "blocked_plan")
            return {"state": "blocked", "error": "invalid answer to plan question"}
        return {"state": "asking"}
    return await asyncio.to_thread(work)


def _plan_step(plan_row, step_id):
    plan = plan_row.get("plan") if isinstance(plan_row, dict) else None
    steps = plan.get("steps") if isinstance(plan, dict) else None
    if not isinstance(steps, list):
        return None
    return next((step for step in steps if isinstance(step, dict) and step.get("id") == step_id), None)


def _human_question_marker(run_id, plan_row, step_id):
    return f"human:{run_id}:v{plan_row['plan_version']}:{plan_row['plan_digest']}:{step_id}"


def _human_question_text(step):
    return human_question_text(step)


def _human_question_intent_key(run_id, plan_row, step_id):
    return f"human-intent:{run_id}:v{plan_row['plan_version']}:{plan_row['plan_digest']}:{step_id}"


@activity.defn
async def prepare_human_question_activity(run_id, step_id):
    def work():
        store = _control_store()
        request = store.get_request(run_id)
        plan = store.get_plan(run_id)
        if request is None or plan is None:
            return {"state": "blocked", "error": "plan is missing"}
        step = _plan_step(plan, step_id)
        if not isinstance(step, dict) or step.get("type") != "human_question":
            return {"state": "blocked", "error": "human question step is missing from this plan"}
        marker = _human_question_marker(run_id, plan, step_id)
        existing = store.find_question(marker)
        if existing:
            return {"state": "ready", "question_id": existing["question_id"], "marker": marker}
        adapter = _control_adapter(request["work_item_ref"])
        text = _human_question_text(step)
        choices = tuple(step["choices"])
        key = _human_question_intent_key(run_id, plan, step_id)
        try:
            created, intent = store.claim_event_created(
                key, run_id, request["work_item_ref"], text,
            )
        except Conflict:
            return {"state": "blocked", "error": "human question intent conflicts with an earlier attempt"}
        if intent.get("state") == "sent":
            return {"state": "blocked", "error": "human question intent is sent without a question binding"}
        found = adapter.find_choice_question(marker, choices, text)
        if found is not None:
            store.record_plan_question(
                found, marker, request["work_item_ref"], run_id, "human_question",
                {"question": text, "choices": list(choices)},
            )
            try:
                store.mark_event_sent(key, found)
            except Conflict:
                return {"state": "blocked", "error": "human question intent could not be reconciled"}
            return {"state": "ready", "question_id": found, "marker": marker}
        if not created:
            return {"state": "blocked",
                    "error": "human question creation is uncertain; reconcile it in Tuff before retrying"}
        found = adapter.ask_choice(text, marker, choices)
        store.record_plan_question(
            found, marker, request["work_item_ref"], run_id, "human_question",
            {"question": text, "choices": list(choices)},
        )
        try:
            store.mark_event_sent(key, found)
        except Conflict:
            return {"state": "blocked", "error": "human question intent could not be reconciled"}
        return {"state": "ready", "question_id": found, "marker": marker}
    return await asyncio.to_thread(work)


@activity.defn
async def poll_human_question_activity(run_id, step_id, question_id):
    def work():
        store = _control_store()
        plan = store.get_plan(run_id)
        if plan is None:
            return {"state": "blocked", "error": "plan is missing"}
        step = _plan_step(plan, step_id)
        if not isinstance(step, dict) or step.get("type") != "human_question":
            return {"state": "blocked", "error": "human question step is missing from this plan"}
        marker = _human_question_marker(run_id, plan, step_id)
        question = store.get_question(question_id)
        if (not question or question["run_id"] != run_id
                or question["purpose"] != "human_question"
                or question["question_marker"] != marker
                or question["question"] != {"question": _human_question_text(step),
                                            "choices": list(step["choices"])}):
            return {"state": "blocked", "error": "human question is not bound to this plan"}
        request = store.get_request(run_id)
        if request is None:
            return {"state": "blocked", "error": "request is missing"}
        adapter = _control_adapter(request["work_item_ref"])
        answer = adapter.get_answer(question_id)
        label = _answer_label(answer, question_id, tuple(step["choices"]))
        if label is not None:
            actor = answer.get("answered_by") or answer.get("answered_by_name") or "unknown"
            return {"state": "answered", "answer": label, "answered_by": actor}
        if answer.get("answered") is True or answer.get("closed") or answer.get("closed_why") or answer.get("replaced"):
            return {"state": "blocked", "error": "invalid or closed answer to human question"}
        return {"state": "asking"}
    return await asyncio.to_thread(work)


@activity.defn
async def record_human_answer_artifact_activity(run_id, step_id, question_id, answer, answered_by):
    def work():
        digest = sha256_text(canonical_json({
            "question_id": question_id, "answer": answer, "answered_by": answered_by,
        }))
        artifact = _control_store().record_artifact(
            run_id, step_id, "human_answer", digest, "answer:" + digest,
            {"question_id": question_id, "answer": answer, "answered_by": answered_by},
        )
        return {"artifact_id": artifact["artifact_id"], "artifact_digest": digest, "answer": answer}
    return await asyncio.to_thread(work)


@activity.defn
async def append_tuff_comment_activity(run_id, event_key, body):
    def work():
        store = _control_store()
        request = store.get_request(run_id)
        key = run_id + ":" + event_key
        row = store.claim_event(key, run_id, request["work_item_ref"], body)
        if row["state"] == "sent":
            return {"comment_id": row["comment_id"]}
        adapter = _control_adapter(request["work_item_ref"])
        found = adapter.find_comment(key)
        if found is None:
            found = adapter.comment(body + "\n\nEvent reference: `" + key + "`")
        store.mark_event_sent(key, found)
        return {"comment_id": found}
    return await asyncio.to_thread(work)


@activity.defn
async def record_artifact_activity(run_id, step_id, role, result):
    def work():
        store = _control_store()
        artifact = store.record_artifact(
            run_id, step_id, "git_bundle", result["artifact_digest"],
            result["artifact_file"],
            {"commit": result["commit"], "role": role, "worker": result["worker"]},
        )
        return {
            "artifact_id": artifact["artifact_id"],
            "artifact_digest": artifact["digest"],
            "artifact_file": artifact["uri"],
            "commit": artifact["metadata"]["commit"],
        }
    return await asyncio.to_thread(work)


@activity.defn
async def finalize_activity(run_id, status, summary):
    def work():
        store = _control_store()
        request = store.get_request(run_id)
        key = run_id + ":outcome"
        body = "Ralph run finished with status `" + status + "`.\n\n" + summary
        row = store.claim_event(key, run_id, request["work_item_ref"], body)
        comment_id = row["comment_id"]
        if row["state"] != "sent":
            adapter = _control_adapter(request["work_item_ref"])
            comment_id = adapter.find_comment(key)
            if comment_id is None:
                comment_id = adapter.comment(body + "\n\nEvent reference: `" + key + "`")
            store.mark_event_sent(key, comment_id)
        store.set_request_status(run_id, status)
        return {"status": status, "comment_id": comment_id}
    return await asyncio.to_thread(work)


def _cleanup_failure(error):
    message = str(error)
    if "cleanup" in message.lower() or "could not be stopped" in message.lower():
        return ApplicationError(message, type="CleanupUnverified", non_retryable=True)
    return None


async def _await_with_heartbeats(task, payload, heartbeat, interval=2.0):
    while not task.done():
        done, _ = await asyncio.wait({task}, timeout=interval)
        if task in done:
            break
        heartbeat(payload)
    return await task


@activity.defn
async def run_agent_activity(payload):
    import threading
    activity.heartbeat({"step_id": payload["step_id"]})
    workspace_root = _required_env("RALPH_WORKSPACE_DIR")
    artifact_root = _required_env("RALPH_ARTIFACT_DIR")
    cancel_event = threading.Event()
    if os.environ.get("RALPH_WORKER_MODE") == "opencode":
        from .opencode_runner import run_opencode_assignment
        image = os.environ.get("RALPH_OPENCODE_IMAGE", "ghcr.io/anomalyco/opencode:2.4.5")
        worker = asyncio.create_task(asyncio.to_thread(
            run_opencode_assignment,
            payload["objective"], workspace_root, artifact_root, image,
            _required_env("RALPH_OPENCODE_MODEL"),
            os.environ.get("RALPH_GATEWAY_URL", "http://host.docker.internal:8788/api/v1"),
            _required_env("RALPH_GATEWAY_TOKEN"), cancel_event,
            network=os.environ.get("RALPH_WORKER_NETWORK", "none"),
            gateway_container=os.environ.get("RALPH_GATEWAY_CONTAINER", ""),
            role=payload["role"],
            input_root=os.environ.get("RALPH_EVIDENCE_DIR"),
            artifact_refs=payload.get("artifact_refs"),
        ))
    else:
        image = os.environ.get("RALPH_WORKER_IMAGE", "alpine/git:2.56.1")
        worker = asyncio.create_task(asyncio.to_thread(
            run_fixture_assignment,
            payload["role"], payload["objective"], workspace_root, artifact_root, image, cancel_event,
        ))
    try:
        result = await _await_with_heartbeats(worker, payload, activity.heartbeat)
    except asyncio.CancelledError:
        cancel_event.set()
        try:
            await worker
        except WorkerError as cleanup_error:
            failure = _cleanup_failure(cleanup_error)
            if failure is not None:
                raise failure from cleanup_error
        except Exception:
            pass
        raise
    except WorkerError as error:
        failure = _cleanup_failure(error)
        if failure is not None:
            raise failure from error
        raise ApplicationError(str(error), non_retryable=False) from error
    activity.heartbeat({"step_id": payload["step_id"], "commit": result["commit"]})
    return result


def _check_fixture_council(payload):
    if payload.get("artifact_refs") or payload.get("publish_bound"):
        raise ApplicationError(
            "fixture council cannot review artifacts or satisfy a publish-bound run",
            type="FixtureCouncilRejected", non_retryable=True,
        )


@activity.defn
async def run_council_activity(payload):
    import threading
    activity.heartbeat({"step_id": payload["step_id"], "role": payload["role"]})
    workspace_root = _required_env("RALPH_WORKSPACE_DIR")
    cancel_event = threading.Event()
    if os.environ.get("RALPH_WORKER_MODE") == "opencode":
        from .opencode_runner import run_opencode_council
        image = os.environ.get("RALPH_OPENCODE_IMAGE", "ghcr.io/anomalyco/opencode:2.4.5")
        worker = asyncio.create_task(asyncio.to_thread(
            run_opencode_council, payload["role"], payload["objective"], workspace_root, image,
            _required_env("RALPH_OPENCODE_MODEL"),
            os.environ.get("RALPH_GATEWAY_URL", "http://ralph-gateway-proof:8788/api/v1"),
            _required_env("RALPH_GATEWAY_TOKEN"), cancel_event,
            gateway_container=os.environ.get("RALPH_GATEWAY_CONTAINER", ""),
            artifact_refs=payload.get("artifact_refs"),
            artifact_root=_required_env("RALPH_ARTIFACT_DIR"),
        ))
    else:
        _check_fixture_council(payload)
        image = os.environ.get("RALPH_WORKER_IMAGE", "alpine/git:2.56.1")
        worker = asyncio.create_task(asyncio.to_thread(
            run_fixture_council, payload["role"], payload["objective"], workspace_root, image, cancel_event,
        ))
    try:
        return await _await_with_heartbeats(worker, payload, activity.heartbeat)
    except asyncio.CancelledError:
        cancel_event.set()
        try:
            await worker
        except WorkerError as cleanup_error:
            failure = _cleanup_failure(cleanup_error)
            if failure is not None:
                raise failure from cleanup_error
        except Exception:
            pass
        raise
    except WorkerError as error:
        failure = _cleanup_failure(error)
        if failure is not None:
            raise failure from error
        raise ApplicationError(str(error), non_retryable=False) from error


MAX_CHECK_BYTES = 1024 * 1024


def _git_bytes(repo, args, timeout=15):
    return subprocess.run(
        ["git", "-C", str(repo), *args], timeout=timeout,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
    )


def _read_exact_commit_file(artifact_root, ref, path, workspace_root):
    if not isinstance(ref, dict) or not isinstance(ref.get("commit"), str) \
            or not REVISION_RE.fullmatch(ref["commit"]):
        raise WorkerError("check artifact reference is invalid")
    if (not isinstance(path, str) or not ARTIFACT_PATH_RE.fullmatch(path)
            or any(part in (".", "..") for part in path.split("/"))):
        return None, "path is invalid"
    from .opencode_runner import _read_verified_bundle
    bundle = _read_verified_bundle(artifact_root, ref)
    commit = ref["commit"]
    workspace = Path(tempfile.mkdtemp(prefix="ralph-check-", dir=workspace_root))
    try:
        bundle_path = workspace / "artifact.bundle"
        bundle_path.write_bytes(bundle)
        os.chmod(bundle_path, 0o600)
        repo = workspace / "repo"
        repo.mkdir()
        if _git_bytes(repo, ["init", "--bare", "-q"]).returncode != 0:
            raise WorkerError("could not prepare check repository")
        if _git_bytes(repo, ["fetch", "-q", str(bundle_path), "HEAD"]).returncode != 0:
            raise WorkerError("could not load check artifact")
        tip = _git_bytes(repo, ["rev-parse", "FETCH_HEAD"])
        if tip.returncode != 0 or tip.stdout.decode("utf-8", "replace").strip() != commit:
            raise WorkerError("check artifact revision mismatch")
        exists = _git_bytes(repo, ["cat-file", "-e", commit + "^{commit}"])
        if exists.returncode != 0:
            raise WorkerError("check artifact commit is missing")
        tree = _git_bytes(repo, ["ls-tree", "-z", commit, "--", path])
        entries = tree.stdout.rstrip(b"\0").split(b"\0") if tree.returncode == 0 and tree.stdout else []
        if len(entries) != 1 or b"\t" not in entries[0]:
            return None, "file is missing or is not a regular file"
        meta, _, returned = entries[0].partition(b"\t")
        parts = meta.split(b" ")
        if (len(parts) != 3 or returned.decode("utf-8", "replace") != path
                or parts[0] not in (b"100644", b"100755") or parts[1] != b"blob"
                or not all(ch in b"0123456789abcdef" for ch in parts[2])):
            return None, "file is missing or is not a regular file"
        blob_id = parts[2].decode("ascii")
        size = _git_bytes(repo, ["cat-file", "-s", blob_id])
        if size.returncode != 0:
            raise WorkerError("could not inspect check artifact file")
        try:
            length = int(size.stdout.strip())
        except ValueError:
            raise WorkerError("could not inspect check artifact file") from None
        if length > MAX_CHECK_BYTES:
            return None, "file is too large"
        blob = _git_bytes(repo, ["cat-file", "blob", blob_id])
        if blob.returncode != 0 or len(blob.stdout) != length:
            raise WorkerError("could not read check artifact file")
        return blob.stdout, None
    finally:
        shutil.rmtree(workspace, ignore_errors=True)


def _run_registered_check(kind, parameters, artifact_root, ref, workspace_root):
    if kind not in CHECK_KINDS:
        raise WorkerError("unregistered check kind")
    path = parameters.get("path")
    data, reason = _read_exact_commit_file(artifact_root, ref, path, workspace_root)
    if data is None:
        return False, {"path": path}, reason
    if kind == "artifact.file_nonempty":
        if not data:
            return False, {"path": path, "bytes": 0}, "file is empty"
        return True, {"path": path, "bytes": len(data)}, None
    if kind == "artifact.text_contains":
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            return False, {"path": path}, "file is not UTF-8"
        matched = parameters["text"] in text
        return matched, {"path": path, "matched": matched}, None if matched else "required text not found"
    raise WorkerError("unregistered check kind")


@activity.defn
async def run_check_activity(payload):
    def work():
        workspace_root = _required_env("RALPH_WORKSPACE_DIR")
        artifact_root = _required_env("RALPH_ARTIFACT_DIR")
        refs = payload.get("artifact_refs")
        if (not isinstance(refs, dict) or len(refs) != 1
                or not isinstance(next(iter(refs)), str)):
            raise WorkerError("check requires exactly one artifact")
        producer_id = next(iter(refs))
        passed, details, reason = _run_registered_check(
            payload["kind"], payload.get("parameters", {}),
            artifact_root, refs[producer_id], workspace_root,
        )
        return {"passed": passed, "details": details, "reason": reason}
    worker = asyncio.create_task(asyncio.to_thread(work))
    try:
        return await _await_with_heartbeats(worker, payload, activity.heartbeat)
    except WorkerError as error:
        raise ApplicationError(str(error), type="CheckError", non_retryable=True) from error


@activity.defn
async def record_check_artifact_activity(run_id, step_id, kind, objective, passed, details, reason):
    def work():
        data = {
            "kind": kind, "objective": objective, "passed": passed,
            "details": details, "reason": reason,
        }
        digest = sha256_text(canonical_json(data))
        artifact = _control_store().record_artifact(
            run_id, step_id, "check_result", digest, "check:" + digest, data,
        )
        return {"artifact_id": artifact["artifact_id"], "artifact_digest": digest,
                "passed": passed, "details": details, "reason": reason}
    return await asyncio.to_thread(work)


@activity.defn
async def record_council_artifact_activity(run_id, step_id, objective, findings):
    def work():
        digest = sha256_text(canonical_json({"objective": objective, "findings": findings}))
        artifact = _control_store().record_artifact(
            run_id, step_id, "council_findings", digest, "council:" + digest,
            {"objective": objective, "findings": findings},
        )
        return {"artifact_id": artifact["artifact_id"], "artifact_digest": digest,
                "findings": findings}
    return await asyncio.to_thread(work)


@activity.defn
async def prepare_action_activity(descriptor):
    from .gate import gate_from_env
    return await asyncio.to_thread(gate_from_env().prepare_action, descriptor)


@activity.defn
async def poll_action_activity(action_id):
    from .gate import gate_from_env
    return await asyncio.to_thread(gate_from_env().poll_action, action_id)


@activity.defn
async def execute_action_activity(action_id):
    from .gate import gate_from_env
    return await asyncio.to_thread(gate_from_env().execute_action, action_id)
