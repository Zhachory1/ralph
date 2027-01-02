"""Canonical IDs and action descriptors shared by the control plane and gate."""

import hashlib
import json
import re


SCHEMA_VERSION = 1
ACTION_ID_RE = re.compile(r"^act_[0-9a-f]{20}$")
DIGEST_RE = re.compile(r"^[0-9a-f]{64}$")
REVISION_RE = re.compile(r"^[0-9a-f]{40}$")
TARGET_RE = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")
BRANCH_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,119}$")
RUN_RE = re.compile(r"^[a-z0-9][a-z0-9_.:-]{0,79}$")
STEP_RE = re.compile(r"^[a-z][a-z0-9_]{0,39}$")


PUBLIC_GATE_ERRORS = (
    "action plan requires replanning before publication",
    "action plan is missing; replanning required before publication",
    "target ref changed after approval",
    "publish is already in progress or outcome is unknown",
    "prior publish outcome is unknown; manual reconciliation required",
    "approval is no longer valid",
    "destination mapping changed after approval",
    "approved artifact bundle is missing",
    "approved artifact bundle digest mismatch",
    "target rejected the publish",
    "publish outcome is unknown; reconciliation required",
    "publish outcome could not be verified",
    "artifact does not contain the approved revision",
    "could not inspect target ref",
    "target remote is unavailable or not bare",
    "branch is not allowed for target",
    "target is not configured for the gate",
    "target lacks an allowed branch policy",
    "invalid decision for action",
)
PUBLIC_GATE_FALLBACK = "gate action failed; inspect gate logs before retry."


def public_gate_error(message):
    """Return only an allowlisted, host-path-free reason for external comments."""
    if not isinstance(message, str):
        return PUBLIC_GATE_FALLBACK
    text = message.strip()
    for reason in PUBLIC_GATE_ERRORS:
        if text == reason or text.startswith(reason + ":") or text.startswith(reason + " "):
            return reason
    return PUBLIC_GATE_FALLBACK


class ContractError(ValueError):
    """A caller supplied a malformed workflow, action, or decision contract."""


class CleanupUnverified(RuntimeError):
    """Container cleanup could not be confirmed; retrying would be unsafe."""


def canonical_json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_text(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def workflow_id_for(source, source_key):
    if not isinstance(source, str) or not source or not isinstance(source_key, str) or not source_key:
        raise ContractError("source and source_key are required")
    return "ralph-run-" + sha256_text(canonical_json([source, source_key]))[:24]


def receipt_key_for(source, source_key):
    return sha256_text(canonical_json(["request", source, source_key]))


def _require_text(name, value, maximum, pattern=None):
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise ContractError(f"{name} is invalid")
    if value != value.strip():
        raise ContractError(f"{name} has surrounding whitespace")
    if pattern is not None and not pattern.fullmatch(value):
        raise ContractError(f"{name} is invalid")
    return value


def make_action(kind, target, branch, revision, artifact_digest, run_id, step_id, **extra):
    """Build the complete identity of one privileged action.

    Extra fields are rejected rather than silently ignored. A changed field
    produces a different action ID and digest, so an earlier decision cannot
    authorize it.
    """
    if extra:
        raise ContractError("unsupported action fields: " + ", ".join(sorted(extra)))
    fields = {
        "schema_version": SCHEMA_VERSION,
        "kind": kind,
        "target": target,
        "branch": branch,
        "revision": revision,
        "artifact_digest": artifact_digest,
        "run_id": run_id,
        "step_id": step_id,
    }
    action = dict(fields)
    action["action_id"] = action_id_for(action)
    return action


def _action_fields(action):
    if not isinstance(action, dict):
        raise ContractError("action must be an object")
    expected = {
        "schema_version",
        "kind",
        "target",
        "branch",
        "revision",
        "artifact_digest",
        "run_id",
        "step_id",
        "action_id",
    }
    fields = {key: value for key, value in action.items() if key != "action_id"}
    if set(action) - {"action_id"} != expected - {"action_id"}:
        raise ContractError("action fields are invalid")
    if fields["schema_version"] != SCHEMA_VERSION:
        raise ContractError("unsupported action schema")
    if fields["kind"] != "git.publish_branch":
        raise ContractError("unsupported action kind")
    _require_text("target", fields["target"], 64, TARGET_RE)
    _require_text("branch", fields["branch"], 120, BRANCH_RE)
    _require_text("revision", fields["revision"], 40, REVISION_RE)
    _require_text("artifact_digest", fields["artifact_digest"], 64, DIGEST_RE)
    _require_text("run_id", fields["run_id"], 80, RUN_RE)
    _require_text("step_id", fields["step_id"], 40, STEP_RE)
    return fields


def action_digest(action):
    """Hash the authorized fields; action_id is derived and excluded."""
    if not isinstance(action, dict):
        raise ContractError("action must be an object")
    fields = {key: value for key, value in action.items() if key != "action_id"}
    _action_fields({"action_id": "act_" + "0" * 20, **fields})
    return sha256_text(canonical_json(fields))


def action_id_for(action):
    return "act_" + action_digest(action)[:20]


def artifact_id_for(run_id, step_id, digest):
    if (not RUN_RE.fullmatch(run_id or "") or not STEP_RE.fullmatch(step_id or "")
            or not DIGEST_RE.fullmatch(digest or "")):
        raise ContractError("artifact identity inputs are invalid")
    return "art_" + sha256_text(canonical_json(["artifact", run_id, step_id, digest]))[:24]


def action_question_marker(action_id, digest, destination_digest):
    if (not ACTION_ID_RE.fullmatch(action_id or "") or not DIGEST_RE.fullmatch(digest or "")
            or not DIGEST_RE.fullmatch(destination_digest or "")):
        raise ContractError("action question marker inputs are invalid")
    return f"act:{action_id}:{digest}:{destination_digest}"


def validate_action(action):
    """Validate a complete action and its derived identity."""
    _action_fields(action)
    expected_id = action_id_for(action)
    if action.get("action_id") != expected_id:
        raise ContractError("action_id does not match the canonical action")
    return action


def validate_decision(action, binding, answer):
    """Return 'approve', 'deny', or 'invalid' for a Tuff question answer.

    Tuff enforces who may answer. This function binds the answer to the same
    question, action ID, and canonical action digest; free text and standing
    approvals are never sufficient authority. The binding records the exact
    two labels offered by the question.
    """
    try:
        validate_action(action)
        if not isinstance(binding, dict):
            return "invalid"
        approve_label = binding.get("approve_label")
        deny_label = binding.get("deny_label")
        if (approve_label != "Approve"
                and not (isinstance(approve_label, str) and approve_label.startswith("Approve "))):
            return "invalid"
        if deny_label != "Deny" or approve_label == deny_label:
            return "invalid"
        if binding.get("action_id") != action["action_id"]:
            return "invalid"
        if binding.get("action_digest") != action_digest(action):
            return "invalid"
        if (not isinstance(binding.get("destination_digest"), str)
                or not DIGEST_RE.fullmatch(binding["destination_digest"])):
            return "invalid"
        if not isinstance(answer, dict):
            return "invalid"
        if binding.get("question_id") != answer.get("question_id"):
            return "invalid"
    except (ContractError, AttributeError):
        return "invalid"

    if answer.get("answered") is not True:
        return "invalid"
    if answer.get("closed") or answer.get("closed_why") or answer.get("replaced"):
        return "invalid"
    if answer.get("standing") is True or answer.get("approved") is False:
        return "invalid"
    if answer.get("text") not in (None, ""):
        return "invalid"
    label = answer.get("label")
    if label not in (approve_label, deny_label):
        return "invalid"
    if not (answer.get("answered_by") or answer.get("answered_by_name")):
        return "invalid"
    return "approve" if label == approve_label else "deny"
