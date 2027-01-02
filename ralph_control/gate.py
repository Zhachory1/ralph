"""Deterministic policy gate: asks Tuff per action and publishes once."""

import asyncio
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import uuid

from temporalio import activity

from .contracts import (
    action_digest, canonical_json, public_gate_error, sha256_text, validate_action, validate_decision,
)
from .plans import PlanValidationError, validate_plan
from .store import Store
from .tuff import TuffAdapter, TuffClient


class GateError(RuntimeError):
    pass


def _question_for(action, destination):
    return (
        "Ralph needs your approval for a privileged action.\n\n"
        f"- Action: `{action['action_id']}`\n"
        f"- Kind: `{action['kind']}`\n"
        f"- Target: `{action['target']}`\n"
        f"- Destination: `{destination['remote']}`\n"
        f"- Branch: `{destination['branch']}`\n"
        f"- Full ref: `{destination['ref']}`\n"
        f"- Revision: `{action['revision']}`\n"
        f"- Artifact digest: `{action['artifact_digest']}`\n"
        f"- Run / step: `{action['run_id']}` / `{action['step_id']}`\n\n"
        "Approve this exact action, or deny it. Any later change requires a new request."
    )


def _run_git(args, timeout=20):
    return subprocess.run(
        ["git", *args], timeout=timeout, text=True,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
    )


class Gate:
    def __init__(self, store, tuff_factory, artifact_dir, targets, command_runner=None):
        self.store = store
        self.tuff_factory = tuff_factory
        self.artifact_dir = Path(artifact_dir)
        self.targets = targets
        self.command_runner = command_runner or _run_git

    def _resolve_destination(self, descriptor):
        target = descriptor["target"]
        config = self.targets.get(target)
        if not isinstance(config, dict) or not isinstance(config.get("remote"), str):
            raise GateError("target is not configured for the gate")
        remote = config["remote"]
        if not Path(remote).is_absolute():
            raise GateError("target remote must be an absolute path in the proof")
        branches = config.get("branches")
        if (not isinstance(branches, list) or not branches
                or any(not isinstance(item, str) or not item for item in branches)):
            raise GateError("target lacks an allowed branch policy")
        if descriptor["branch"] not in branches:
            raise GateError("branch is not allowed for target")
        check = self.command_runner(["--git-dir", remote, "rev-parse", "--is-bare-repository"], 10)
        if check.returncode != 0 or check.stdout.strip() != "true":
            raise GateError("target remote is unavailable or not bare")
        destination = {
            "target": target,
            "remote": remote,
            "branch": descriptor["branch"],
            "ref": "refs/heads/" + descriptor["branch"],
        }
        return destination, sha256_text(canonical_json(destination))

    def _remote_commit(self, remote, ref):
        result = self.command_runner(["--git-dir", remote, "rev-parse", "--verify", ref], 10)
        if result.returncode != 0:
            stderr = (result.stderr or "").lower()
            if "unknown revision" in stderr or "needed a single revision" in stderr or "not a valid object name" in stderr:
                return None
            raise GateError("could not inspect target ref")
        value = result.stdout.strip()
        if not value:
            raise GateError("target returned an empty ref")
        return value

    def _adapter(self, action):
        request = self.store.get_request(action["run_id"])
        if request is None:
            raise GateError("request not found for action")
        return self.tuff_factory(request["work_item_ref"])

    def _plan_block_reason(self, descriptor):
        try:
            plan_row = self.store.get_plan(descriptor["run_id"])
        except AttributeError:
            plan_row = None
        plan = plan_row.get("plan") if isinstance(plan_row, dict) else None
        if not isinstance(plan, dict):
            return "action plan is missing; replanning required before publication"
        try:
            validate_plan(plan, allow_legacy=True)
        except PlanValidationError:
            return "action plan requires replanning before publication"
        return None

    def _block_action(self, descriptor, reason):
        existing = self.store.get_action(descriptor["action_id"])
        if existing is not None:
            row = self.store.block_if_pre_publish(descriptor["action_id"], reason)
            if row is None:
                row = self.store.get_action(descriptor["action_id"])
            summary = self._summary(row)
            if summary.get("state") == "blocked":
                summary["error"] = public_gate_error(reason)
            return summary
        return {
            "action_id": descriptor["action_id"],
            "state": "blocked",
            "question_id": None,
            "descriptor_digest": action_digest(descriptor),
            "destination": None,
            "destination_digest": None,
            "execution_phase": None,
            "decision": None,
            "result": None,
            "attempts": 0,
            "error": public_gate_error(reason),
        }

    def prepare_action(self, descriptor):
        validate_action(descriptor)
        plan_block = self._plan_block_reason(descriptor)
        if plan_block is not None:
            return self._block_action(descriptor, plan_block)
        destination, destination_digest = self._resolve_destination(descriptor)
        existing = self.store.get_action(descriptor["action_id"])
        if existing is not None and existing.get("destination_digest") != destination_digest:
            blocked = self.store.block_if_pre_publish(
                descriptor["action_id"], "destination mapping changed after action was prepared",
            )
            if blocked is None:
                return self._summary(self.store.get_action(descriptor["action_id"]))
            raise GateError("destination mapping changed after action was prepared")
        row = self.store.create_action(descriptor, destination, destination_digest)
        action_id = row["action_id"]
        marker = row["question_marker"]
        if row["state"] not in ("prepared", "asking"):
            return self._summary(row)
        if row["question_id"]:
            return self._summary(row)
        existing = self.store.find_question(marker)
        if existing:
            return self._summary(self.store.set_action_question(action_id, existing["question_id"]))
        adapter = self._adapter(descriptor)
        question = _question_for(descriptor, row["destination"])
        question_id = adapter.find_question(marker, ("Approve", "Deny"), question)
        if question_id is None:
            question_id = adapter.ask(question, marker, choices=("Approve", "Deny"))
        self.store.record_plan_question(
            question_id, marker, self.store.get_request(descriptor["run_id"])["work_item_ref"],
            descriptor["run_id"], "policy_action",
            {"question": question, "choices": ["Approve", "Deny"],
             "destination_digest": destination_digest}, action_id=action_id,
        )
        return self._summary(self.store.set_action_question(action_id, question_id))

    @staticmethod
    def _summary(row):
        return {
            "action_id": row["action_id"],
            "state": row["state"],
            "question_id": row.get("question_id"),
            "descriptor_digest": row.get("descriptor_digest"),
            "destination": row.get("destination"),
            "destination_digest": row.get("destination_digest"),
            "execution_phase": row.get("execution_phase"),
            "decision": row.get("decision"),
            "result": row.get("result"),
            "attempts": row.get("attempts", 0),
            "error": public_gate_error(row.get("last_error")) if row.get("last_error") else None,
        }

    def _decision_binding(self, row):
        return {
            "question_id": row["question_id"],
            "action_id": row["action_id"],
            "action_digest": row["descriptor_digest"],
            "destination_digest": row["destination_digest"],
            "approve_label": "Approve",
            "deny_label": "Deny",
        }

    def poll_action(self, action_id):
        row = self.store.get_action(action_id)
        if row is None:
            raise GateError("action not found")
        if row["state"] != "asking":
            return self._summary(row)
        plan_block = self._plan_block_reason(row["descriptor"])
        if plan_block is not None:
            blocked = self.store.block_if_pre_publish(action_id, plan_block)
            if blocked is None:
                blocked = self.store.get_action(action_id)
            return self._summary(blocked)
        adapter = self._adapter(row["descriptor"])
        answer = adapter.get_answer(row["question_id"])
        if answer.get("answered") is True or answer.get("closed") or answer.get("closed_why"):
            outcome = validate_decision(row["descriptor"], self._decision_binding(row), answer)
            if outcome == "approve":
                row = self.store.set_action_decision(action_id, "approved", answer)
            elif outcome == "deny":
                row = self.store.set_action_decision(action_id, "denied", answer)
            else:
                row = self.store.set_action_decision(action_id, "blocked", answer, "invalid decision for action")
        return self._summary(row)

    def _verify_artifact(self, descriptor):
        digest = descriptor["artifact_digest"]
        bundle = self.artifact_dir / "bundles" / (digest + ".bundle")
        if not bundle.is_file():
            raise GateError("approved artifact bundle is missing")
        data = bundle.read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise GateError("approved artifact bundle digest mismatch")
        return bundle

    def _publish(self, descriptor, bundle, remote):
        ref = "refs/heads/" + descriptor["branch"]
        with tempfile.TemporaryDirectory(prefix="ralph-gate-") as scratch:
            init = self.command_runner(["-C", scratch, "init", "--bare", "-q"], 10)
            if init.returncode != 0:
                raise GateError("could not create gate scratch repository")
            fetch = self.command_runner(["-C", scratch, "fetch", str(bundle), "HEAD"], 20)
            if fetch.returncode != 0:
                raise GateError("could not read approved artifact bundle")
            resolved = self.command_runner(["-C", scratch, "rev-parse", "FETCH_HEAD"], 10)
            if resolved.returncode != 0 or resolved.stdout.strip() != descriptor["revision"]:
                raise GateError("artifact does not contain the approved revision")
            # An empty expected value is a create-only lease: a ref that
            # already exists, including one created after preflight, fails.
            push = self.command_runner(
                ["-C", scratch, "push", "--porcelain",
                 "--force-with-lease=" + ref + ":",
                 remote, "FETCH_HEAD:" + ref], 20
            )
            if push.returncode != 0:
                raise GateError("target rejected the publish")

    def _verify_live_approval(self, action_id, row, descriptor):
        adapter = self._adapter(descriptor)
        answer = adapter.get_answer(row["question_id"])
        outcome = validate_decision(descriptor, self._decision_binding(row), answer)
        if outcome != "approve":
            blocked = self.store.block_if_pre_publish(
                action_id, "approval is no longer valid", decision=answer,
            )
            if blocked is not None:
                raise GateError("approval is no longer valid")
            latest = self.store.get_action(action_id)
            if latest is not None and latest["state"] == "succeeded":
                return
            raise GateError("publish is already in progress or outcome is unknown")

    def execute_action(self, action_id):
        row = self.store.get_action(action_id)
        if row is None:
            raise GateError("action not found")
        if row["state"] == "succeeded":
            return self._summary(row)
        if row["state"] not in ("approved", "executing", "outcome_unknown"):
            raise GateError("action is not approved for execution")
        descriptor = row["descriptor"]
        validate_action(descriptor)

        destination, destination_digest = self._resolve_destination(descriptor)
        if destination_digest != row["destination_digest"] or destination != row["destination"]:
            blocked = self.store.block_if_pre_publish(
                action_id, "destination mapping changed after approval",
            )
            if blocked is not None:
                raise GateError("destination mapping changed after approval")
            latest = self.store.get_action(action_id)
            if latest is not None and latest["state"] == "succeeded":
                return self._summary(latest)
            raise GateError("publish is already in progress or outcome is unknown")
        remote = destination["remote"]
        ref = destination["ref"]
        revision = descriptor["revision"]

        current = self._remote_commit(remote, ref)
        if current == revision:
            return self._succeed(row, destination)
        if current is not None:
            blocked = self.store.block_if_pre_publish(
                action_id, "target ref changed after approval",
            )
            if blocked is not None:
                raise GateError("target ref changed after approval")
            latest = self.store.get_action(action_id)
            if latest is not None and latest["state"] == "succeeded":
                return self._summary(latest)
            raise GateError("publish is already in progress or outcome is unknown")
        if row["state"] == "outcome_unknown":
            raise GateError("prior publish outcome is unknown; manual reconciliation required")
        if row["state"] == "executing" and row.get("execution_phase") != "claimed":
            raise GateError("publish is already in progress or outcome is unknown")

        plan_block = self._plan_block_reason(descriptor)
        if plan_block is not None:
            blocked = self.store.block_if_pre_publish(action_id, plan_block)
            if blocked is None:
                latest = self.store.get_action(action_id)
                if latest is not None and latest["state"] == "succeeded":
                    return self._summary(latest)
                if latest is not None and latest["state"] == "blocked":
                    raise GateError(plan_block)
                raise GateError("publish is already in progress or outcome is unknown")
            raise GateError(plan_block)

        # Both a fresh execution and takeover of an unpublished claim require
        # a fresh server-side answer check.
        self._verify_live_approval(action_id, row, descriptor)
        bundle = self._verify_artifact(descriptor)
        token = uuid.uuid4().hex
        claimed = self.store.claim_execution(action_id, token)
        if claimed is None:
            latest = self.store.get_action(action_id)
            if latest and latest["state"] == "succeeded":
                return self._summary(latest)
            current = self._remote_commit(remote, ref)
            if current == revision:
                return self._succeed(latest or row, destination)
            raise GateError("execution is already claimed or no longer approved")
        if claimed.get("execution_token") != token:
            raise GateError("execution claim was fenced")
        publishing = self.store.mark_publishing(action_id, token)
        if publishing is None:
            raise GateError("execution was fenced before publish")

        try:
            self._publish(descriptor, bundle, remote)
        except Exception as error:
            current = self._remote_commit(remote, ref)
            if current == revision:
                return self._succeed(claimed, destination)
            self.store.finish_action(action_id, "outcome_unknown", token, error=str(error))
            raise GateError("publish outcome is unknown; reconciliation required") from error

        current = self._remote_commit(remote, ref)
        if current != revision:
            self.store.finish_action(action_id, "outcome_unknown", token,
                                     error="publish did not leave the approved revision on target")
            raise GateError("publish outcome could not be verified")
        return self._succeed(claimed, destination)

    def _succeed(self, row, destination):
        receipt_key = "receipt:" + row["action_id"]
        receipt = self.store.record_receipt(
            receipt_key, row["action_id"], "succeeded",
            {"revision": row["descriptor"]["revision"], "target": destination["target"],
             "branch": destination["branch"], "ref": destination["ref"],
             "destination": destination},
        )
        final = self.store.finish_succeeded(row["action_id"], receipt["details"])
        return self._summary(final)


def gate_from_env():
    database_url = os.environ.get("RALPH_CONTROL_DATABASE_URL")
    base_url = os.environ.get("RALPH_GATE_TUFF_URL")
    token = os.environ.get("RALPH_GATE_TUFF_TOKEN")
    agent_id = os.environ.get("RALPH_GATE_TUFF_AGENT_ID")
    artifact_dir = os.environ.get("RALPH_ARTIFACT_DIR")
    targets = os.environ.get("RALPH_GATE_TARGETS")
    if not all([database_url, base_url, token, agent_id, artifact_dir, targets]):
        raise GateError("gate configuration environment is incomplete")
    try:
        target_map = json.loads(targets)
    except json.JSONDecodeError:
        raise GateError("gate target configuration is invalid") from None
    client = TuffClient(base_url, token, os.environ.get("RALPH_GATE_TUFF_CAFILE"))
    return Gate(
        Store(database_url),
        lambda task_id: TuffAdapter(client, task_id, agent_id),
        artifact_dir,
        target_map,
    )


@activity.defn
async def prepare_action_activity(descriptor):
    return await asyncio.to_thread(gate_from_env().prepare_action, descriptor)


@activity.defn
async def poll_action_activity(action_id):
    return await asyncio.to_thread(gate_from_env().poll_action, action_id)


@activity.defn
async def execute_action_activity(action_id):
    return await asyncio.to_thread(gate_from_env().execute_action, action_id)
