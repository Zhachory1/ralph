"""Operator commands for the isolated local Temporal proof."""

import argparse
import asyncio
import json
import os
from pathlib import Path
import shlex
import subprocess

from temporalio.client import Client
from temporalio.common import (
    WorkflowIDConflictPolicy,
    WorkflowIDReusePolicy,
)
from temporalio.exceptions import WorkflowAlreadyStartedError

from .contracts import receipt_key_for, workflow_id_for
from .runtime import (
    TASK_QUEUE_CONTROL,
    TEMPORAL_ADDRESS,
    TEMPORAL_NAMESPACE,
)
from .store import Store
from .tuff import TuffClient


def _state(root):
    path = Path(root) / "state.json"
    if not path.is_file():
        raise SystemExit("run bootstrap first; state.json is missing")
    return json.loads(path.read_text(encoding="utf-8"))


def _write_private(path, text):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    path.write_text(text, encoding="utf-8")
    os.chmod(path, 0o600)


def bootstrap(root):
    root = Path(root).resolve()
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    required = [
        "RALPH_TUFF_URL", "RALPH_TUFF_CAFILE", "RALPH_TUFF_SETUP_TOKEN",
        "RALPH_TUFF_OWNER_EMAIL", "RALPH_TUFF_OWNER_PASSWORD",
        "RALPH_CONTROL_DATABASE_URL",
    ]
    missing = [name for name in required if not os.environ.get(name)]
    if missing:
        raise SystemExit("missing bootstrap environment: " + ", ".join(missing))
    base = os.environ["RALPH_TUFF_URL"].rstrip("/")
    cafile = os.environ["RALPH_TUFF_CAFILE"]
    owner_email = os.environ["RALPH_TUFF_OWNER_EMAIL"]
    owner_password = os.environ["RALPH_TUFF_OWNER_PASSWORD"]
    setup_token = os.environ["RALPH_TUFF_SETUP_TOKEN"]
    dsn = os.environ["RALPH_CONTROL_DATABASE_URL"]

    # Claim once; a rerun signs in as the already-created synthetic owner.
    import ssl
    import urllib.error
    import urllib.request

    context = ssl.create_default_context(cafile=cafile)

    def rest(method, path, body=None, token=None, headers=None):
        request_headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Origin": base,
            "X-API-Version": "1",
        }
        if token:
            request_headers["Authorization"] = "Bearer " + token
        request_headers.update(headers or {})
        request = urllib.request.Request(
            base + path,
            data=json.dumps(body).encode("utf-8") if body is not None else None,
            headers=request_headers,
            method=method,
        )
        try:
            with urllib.request.urlopen(request, context=context, timeout=15) as response:
                return response.status, json.loads(response.read() or b"{}")
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read() or b"{}")

    state_path = root / "state.json"
    if state_path.exists():
        state = json.loads(state_path.read_text(encoding="utf-8"))
        status, session = rest("POST", "/auth/login", {"email": owner_email, "password": owner_password})
        if status not in (200, 201):
            raise SystemExit(f"Tuff owner sign-in failed with HTTP {status}")
        state["owner_token"] = session["access_token"]
        state["owner_actor"] = session["actor_id"]
    else:
        status, session = rest(
            "POST", "/auth/setup/owner",
            {"name": "Synthetic Proof Owner", "email": owner_email, "password": owner_password},
            headers={"X-Setup-Token": setup_token},
        )
        if status == 410:
            status, session = rest("POST", "/auth/login", {"email": owner_email, "password": owner_password})
        if status not in (200, 201):
            raise SystemExit(f"Tuff owner session failed with HTTP {status}")
        owner = session["access_token"]
        status, project = rest("POST", "/api/projects", {"name": "Ralph Temporal Proof"}, token=owner)
        if status not in (200, 201):
            raise SystemExit(f"Tuff project creation failed with HTTP {status}")
        project_id = project["id"]
        status, control = rest(
            "POST", "/api/agents",
            {"name": "Ralph Control Proof", "project_ids": [project_id], "reach": "mcp"}, token=owner,
        )
        if status not in (200, 201):
            raise SystemExit("Tuff control agent creation failed")
        status, gate = rest(
            "POST", "/api/agents",
            {"name": "Ralph Gate Proof", "project_ids": [project_id], "reach": "mcp"}, token=owner,
        )
        if status not in (200, 201):
            raise SystemExit("Tuff gate agent creation failed")
        status, task = rest(
            "POST", f"/api/projects/{project_id}/tasks",
            {"title": "Proof request", "assignee_ids": [session["actor_id"]]}, token=owner,
        )
        if status not in (200, 201):
            raise SystemExit("Tuff proof task creation failed")
        state = {
            "tuff_url": base, "tuff_cafile": cafile, "owner_token": owner,
            "owner_actor": session["actor_id"], "project_id": project_id,
            "control_token": control["token"], "control_agent": control.get("agent_id"),
            "gate_token": gate["token"], "gate_agent": gate.get("agent_id"),
            "default_task": task["id"],
        }
    state.update({
        "proof_root": str(root),
        "artifact_dir": str(root / "artifacts"),
        "workspace_dir": str(root / "workspaces"),
        "evidence_dir": str(root / "evidence"),
        "bare_repo": str(root / "bare" / "proof-main.git"),
        "worker_image": os.environ.get("RALPH_WORKER_IMAGE", "alpine/git:2.56.1"),
        "temporal_address": os.environ.get("RALPH_TEMPORAL_ADDRESS", TEMPORAL_ADDRESS),
        "temporal_namespace": os.environ.get("RALPH_TEMPORAL_NAMESPACE", TEMPORAL_NAMESPACE),
        "control_database_url": dsn,
    })
    for directory in (state["artifact_dir"], state["workspace_dir"], state["evidence_dir"],
                      str(Path(state["bare_repo"]).parent)):
        Path(directory).mkdir(parents=True, exist_ok=True, mode=0o700)
    if not Path(state["bare_repo"]).exists():
        subprocess.run(["git", "init", "--bare", "-q", state["bare_repo"]], check=True)
    Store(dsn).migrate()
    _write_private(state_path, json.dumps(state, indent=2) + "\n")

    common = (
        f"RALPH_TEMPORAL_ADDRESS={shlex.quote(state['temporal_address'])}\n"
        f"RALPH_TEMPORAL_NAMESPACE={shlex.quote(state['temporal_namespace'])}\n"
        f"RALPH_ARTIFACT_DIR={shlex.quote(state['artifact_dir'])}\n"
    )
    _write_private(
        root / "env" / "control.env",
        common
        + f"RALPH_CONTROL_DATABASE_URL={shlex.quote(dsn)}\n"
        + f"RALPH_CONTROL_TUFF_URL={shlex.quote(base)}\n"
        + f"RALPH_CONTROL_TUFF_TOKEN={shlex.quote(state['control_token'])}\n"
        + f"RALPH_CONTROL_TUFF_AGENT_ID={shlex.quote(state['control_agent'])}\n"
        + f"RALPH_CONTROL_TUFF_CAFILE={shlex.quote(cafile)}\n",
    )
    _write_private(
        root / "env" / "agent.env",
        common
        + f"RALPH_WORKSPACE_DIR={shlex.quote(state['workspace_dir'])}\n"
        + f"RALPH_EVIDENCE_DIR={shlex.quote(state['evidence_dir'])}\n"
        + f"RALPH_WORKER_IMAGE={shlex.quote(state['worker_image'])}\n",
    )
    targets = json.dumps({
        "proof-main": {"remote": state["bare_repo"], "branches": ["ralph-proof"]},
    })
    _write_private(
        root / "env" / "gate.env",
        common
        + f"RALPH_CONTROL_DATABASE_URL={shlex.quote(dsn)}\n"
        + f"RALPH_GATE_TUFF_URL={shlex.quote(base)}\n"
        + f"RALPH_GATE_TUFF_TOKEN={shlex.quote(state['gate_token'])}\n"
        + f"RALPH_GATE_TUFF_AGENT_ID={shlex.quote(state['gate_agent'])}\n"
        + f"RALPH_GATE_TUFF_CAFILE={shlex.quote(cafile)}\n"
        + f"RALPH_GATE_TARGETS={shlex.quote(targets)}\n",
    )
    print(json.dumps({
        "state": str(state_path), "task_id": state["default_task"],
        "bare_repo": state["bare_repo"], "env_dir": str(root / "env"),
    }, indent=2))


async def _start_or_existing(client, request, workflow_id):
    try:
        handle = await client.start_workflow(
            "RalphRunWorkflow", request, id=workflow_id, task_queue=TASK_QUEUE_CONTROL,
            id_reuse_policy=WorkflowIDReusePolicy.REJECT_DUPLICATE,
            id_conflict_policy=WorkflowIDConflictPolicy.FAIL,
        )
        return handle.id
    except WorkflowAlreadyStartedError:
        return workflow_id


async def _submit(state, request, workflow_id):
    client = await Client.connect(state["temporal_address"], namespace=state["temporal_namespace"])
    return await _start_or_existing(client, request, workflow_id)


def _request_from_row(row):
    return {
        "receipt_key": row["receipt_key"], "workflow_id": row["workflow_id"],
        "source": row["source"], "source_key": row["source_key"],
        "requester": row["requester"], "objective": row["objective"],
        "category": row["category"], "work_item_ref": row["work_item_ref"],
        "plan_draft": row["plan_draft"],
    }


def submit(root, category, objective, plan_draft_file=None, task_id=None):
    root = Path(root).resolve()
    state = _state(root)
    if task_id is None:
        owner = TuffClient(state["tuff_url"], state["owner_token"], state["tuff_cafile"])
        try:
            task = owner.request_json("POST", f"/api/projects/{state['project_id']}/tasks", {
                "title": "Ralph proof: " + objective[:80],
                "description": objective,
                "assignee_ids": [state["owner_actor"]],
            })
        except Exception as error:
            raise SystemExit("could not create synthetic Tuff task: " + type(error).__name__)
        if not isinstance(task, dict) or not isinstance(task.get("id"), str):
            raise SystemExit("Tuff returned an unexpected task response")
        task_id = task["id"]
    else:
        if not isinstance(task_id, str) or not task_id:
            raise SystemExit("task id is invalid")
    plan_draft = None
    if plan_draft_file:
        plan_draft = json.loads(Path(plan_draft_file).read_text(encoding="utf-8"))
    source, source_key = "tuff", task_id
    workflow_id = workflow_id_for(source, source_key)
    request = {
        "receipt_key": receipt_key_for(source, source_key),
        "workflow_id": workflow_id,
        "source": source, "source_key": source_key,
        "requester": state["owner_actor"], "objective": objective,
        "category": category, "work_item_ref": task_id, "plan_draft": plan_draft,
    }
    store = Store(state["control_database_url"])
    created, row = store.claim_request(request)
    pinned = _request_from_row(store.get_request(workflow_id))
    asyncio.run(_submit(state, pinned, workflow_id))
    print(json.dumps({
        "workflow_id": workflow_id, "task_id": task_id,
        "created": created, "status": store.get_request(workflow_id)["status"],
    }, indent=2))


def resume(root, workflow_id):
    state = _state(root)
    store = Store(state["control_database_url"])
    row = store.get_request(workflow_id)
    if row is None:
        raise SystemExit("workflow receipt is missing")
    request = _request_from_row(row)
    asyncio.run(_submit(state, request, workflow_id))
    print(json.dumps({
        "workflow_id": workflow_id, "status": store.get_request(workflow_id)["status"],
        "resumed": True,
    }, indent=2))


def questions(root, workflow_id):
    state = _state(root)
    with Store(state["control_database_url"]).connection() as (_, cursor):
        cursor.execute(
            """
            SELECT q.question_id, q.purpose, q.action_id, a.state AS action_state
            FROM tuff_questions q
            LEFT JOIN actions a ON a.action_id = q.action_id
            WHERE q.run_id = %s ORDER BY q.created_at
            """,
            (workflow_id,),
        )
        rows = [dict(row) for row in cursor.fetchall()]
    print(json.dumps(rows, indent=2))


def answer(root, question_id, choice):
    state = _state(root)
    client = TuffClient(state["tuff_url"], state["owner_token"], state["tuff_cafile"])
    value = 0 if choice == "approve" else 1
    result = client.put_json(f"/api/comments/{question_id}/answer", {"choice": value})
    print(json.dumps(result, indent=2))


async def _wait(state, workflow_id, timeout):
    client = await Client.connect(state["temporal_address"], namespace=state["temporal_namespace"])
    handle = client.get_workflow_handle(workflow_id)
    return await asyncio.wait_for(handle.result(), timeout=timeout)


def _wait_failure(error):
    causes = [getattr(error, "cause", None), getattr(error, "__cause__", None)]
    if (any(getattr(cause, "type", None) == "FinalizationUnconfirmed" for cause in causes)
            or "FinalizationUnconfirmed" in str(error)):
        return "workflow finalization unconfirmed: persisted outcome is unknown; reconcile before retry"
    return "workflow did not complete: " + type(error).__name__ + ": " + str(error)


def wait(root, workflow_id, timeout):
    state = _state(root)
    try:
        result = asyncio.run(_wait(state, workflow_id, timeout))
    except Exception as error:
        raise SystemExit(_wait_failure(error))
    print(json.dumps(result, indent=2))


def inspect(root, workflow_id):
    state = _state(root)
    store = Store(state["control_database_url"])
    with store.connection() as (_, cursor):
        cursor.execute("SELECT * FROM requests WHERE workflow_id = %s", (workflow_id,))
        request = cursor.fetchone()
        cursor.execute("SELECT plan_id, plan_version, plan_digest, origin, acceptance_required, accepted_at FROM (SELECT plan->>'plan_id' AS plan_id, plan_version, plan_digest, origin, acceptance_required, accepted_at FROM plans WHERE run_id = %s ORDER BY plan_version DESC LIMIT 1) p", (workflow_id,))
        plan = cursor.fetchone()
        cursor.execute(
            "SELECT action_id, state, question_id, attempts, execution_phase, destination, "
            "destination_digest, descriptor, result, last_error FROM actions WHERE run_id = %s",
            (workflow_id,),
        )
        actions = [dict(row) for row in cursor.fetchall()]
        cursor.execute("SELECT artifact_id, step_id, digest, uri, metadata FROM artifacts WHERE run_id = %s", (workflow_id,))
        artifacts = [dict(row) for row in cursor.fetchall()]
        cursor.execute("SELECT receipt_key, action_id, remote_state, details FROM execution_receipts WHERE action_id IN (SELECT action_id FROM actions WHERE run_id = %s)", (workflow_id,))
        receipts = [dict(row) for row in cursor.fetchall()]
    print(json.dumps({
        "request": {"status": request["status"] if request else None},
        "plan": dict(plan) if plan else None,
        "actions": actions, "artifacts": artifacts, "receipts": receipts,
    }, indent=2, default=str))


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("bootstrap")
    p.add_argument("--root", required=True)
    p = sub.add_parser("submit")
    p.add_argument("--root", required=True)
    p.add_argument("--category", default="feature-delivery")
    p.add_argument("--objective", required=True)
    p.add_argument("--plan-draft-file")
    p.add_argument("--task-id", help="reuse an existing Tuff task to resume its deterministic workflow")
    p = sub.add_parser("resume")
    p.add_argument("--root", required=True)
    p.add_argument("--workflow-id", required=True)
    p = sub.add_parser("questions")
    p.add_argument("--root", required=True)
    p.add_argument("--workflow-id", required=True)
    p = sub.add_parser("answer")
    p.add_argument("--root", required=True)
    p.add_argument("--question-id", required=True)
    p.add_argument("--choice", choices=("approve", "deny"), required=True)
    p = sub.add_parser("wait")
    p.add_argument("--root", required=True)
    p.add_argument("--workflow-id", required=True)
    p.add_argument("--timeout", type=float, default=60)
    p = sub.add_parser("inspect")
    p.add_argument("--root", required=True)
    p.add_argument("--workflow-id", required=True)
    args = parser.parse_args()
    if args.command == "bootstrap":
        bootstrap(args.root)
    elif args.command == "submit":
        submit(args.root, args.category, args.objective, args.plan_draft_file, args.task_id)
    elif args.command == "resume":
        resume(args.root, args.workflow_id)
    elif args.command == "questions":
        questions(args.root, args.workflow_id)
    elif args.command == "answer":
        answer(args.root, args.question_id, args.choice)
    elif args.command == "wait":
        wait(args.root, args.workflow_id, args.timeout)
    elif args.command == "inspect":
        inspect(args.root, args.workflow_id)


if __name__ == "__main__":
    main()
