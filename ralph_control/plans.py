"""Workflow templates, role limits, and plan validation.

Plans are data. The planner may choose registered roles and steps, but cannot
raise ceilings, add tools, or waive approval for a privileged action.
"""

import copy
import re

from .contracts import ContractError, SCHEMA_VERSION, STEP_RE, canonical_json, sha256_text


MAX_OBJECTIVE = 2000
MAX_REVIEW_ROUNDS = 3
ARTIFACT_STEP_TYPES = ("agent_task",)


def produces_artifact(step):
    """True when the step's committed result may be published or inspected."""
    if not isinstance(step, dict):
        return False
    if step.get("type") in ARTIFACT_STEP_TYPES:
        return True
    return step.get("type") in ("review", "review_cycle") and bool(step.get("needs"))


PLAN_KEYS = {
    "schema_version",
    "plan_id",
    "plan_version",
    "origin",
    "template",
    "objective",
    "acceptance_required",
    "steps",
    "limits",
}
LIMIT_KEYS = {"max_steps", "max_attempts", "max_workers", "max_spend_cents"}
ORG_LIMITS = {
    "max_steps": 32,
    "max_attempts": 3,
    "max_workers": 8,
    "max_spend_cents": 2000,
}
ROLE_REGISTRY = {
    "software_engineer": {
        "version": "1",
        "capabilities": {"sandbox.write", "artifact.write", "propose_action"},
        "read_only": False,
    },
    "project_manager": {
        "version": "1",
        "capabilities": {"artifact.write", "propose_action"},
        "read_only": True,
    },
    "sre": {
        "version": "1",
        "capabilities": {"artifact.write", "propose_action"},
        "read_only": True,
    },
    "cfo": {
        "version": "1",
        "capabilities": {"artifact.write", "propose_action"},
        "read_only": True,
    },
    "coo": {
        "version": "1",
        "capabilities": {"artifact.write", "propose_action"},
        "read_only": True,
    },
    "writer": {
        "version": "1",
        "capabilities": {"artifact.write"},
        "read_only": True,
    },
    "researcher": {
        "version": "1",
        "capabilities": {"artifact.write", "propose_action"},
        "read_only": True,
    },
    "reviewer": {
        "version": "1",
        "capabilities": {"artifact.read", "findings.write"},
        "read_only": True,
    },
}
REGISTERED_ACTIONS = {"git.publish_branch"}
CHECK_KINDS = {
    "artifact.file_nonempty": {"version": "1", "parameters": ("path",)},
    "artifact.text_contains": {"version": "1", "parameters": ("path", "text")},
}
MAX_CHECK_TEXT = 500
MAX_WAIT_SECONDS = 3600
MAX_ARTIFACT_PATH = 240
ARTIFACT_PATH_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,239}")

# A template is a known shape. New plans are validated using the same strict
# fields, but their origin and required acceptance make them explicit drafts.
TEMPLATES = {
    ("feature-delivery", 1): {
        "schema_version": SCHEMA_VERSION,
        "plan_id": "feature-delivery",
        "plan_version": 1,
        "origin": "template",
        "template": {"id": "feature-delivery", "version": 1},
        "acceptance_required": False,
        "steps": [
            {
                "id": "implement",
                "type": "agent_task",
                "role": "software_engineer",
                "objective": "Implement the requested change in the isolated workspace and return a commit artifact.",
            },
            {
                "id": "review",
                "type": "review_cycle",
                "review_roles": ["reviewer", "sre"],
                "rework_role": "software_engineer",
                "max_rounds": 2,
                "objective": "Review the change and revise blocking findings.",
                "needs": ["implement"],
            },
            {
                "id": "publish",
                "type": "policy_action",
                "kind": "git.publish_branch",
                "target": "proof-main",
                "branch": "ralph-proof",
                "needs": ["review"],
            },
        ],
        "limits": {
            "max_steps": 4,
            "max_attempts": 2,
            "max_workers": 2,
            "max_spend_cents": 100,
        },
    },
    ("ml-experiment", 1): {
        "schema_version": SCHEMA_VERSION,
        "plan_id": "ml-experiment",
        "plan_version": 1,
        "origin": "template",
        "template": {"id": "ml-experiment", "version": 1},
        "acceptance_required": False,
        "steps": [
            {"id": "implement", "type": "agent_task", "role": "software_engineer",
             "objective": "Implement the requested ML experiment change in the isolated workspace."},
            {"id": "review", "type": "review_cycle", "review_roles": ["reviewer", "sre"],
             "rework_role": "software_engineer", "max_rounds": 2,
             "objective": "Review experiment reproducibility, risk, and evaluation evidence and revise blocking findings.",
             "needs": ["implement"]},
            {"id": "publish", "type": "policy_action", "kind": "git.publish_branch",
             "target": "proof-main", "branch": "ralph-proof", "needs": ["review"]},
        ],
        "limits": {"max_steps": 4, "max_attempts": 2, "max_workers": 2, "max_spend_cents": 150},
    },
    ("incident-management", 1): {
        "schema_version": SCHEMA_VERSION,
        "plan_id": "incident-management",
        "plan_version": 1,
        "origin": "template",
        "template": {"id": "incident-management", "version": 1},
        "acceptance_required": False,
        "steps": [
            {"id": "implement", "type": "agent_task", "role": "sre",
             "objective": "Mitigate the incident and document evidence in the isolated workspace."},
            {"id": "review", "type": "review_cycle", "review_roles": ["reviewer", "sre"],
             "rework_role": "software_engineer", "max_rounds": 2,
             "objective": "Review incident mitigation evidence and revise blocking findings.",
             "needs": ["implement"]},
            {"id": "publish", "type": "policy_action", "kind": "git.publish_branch",
             "target": "proof-main", "branch": "ralph-proof", "needs": ["review"]},
        ],
        "limits": {"max_steps": 4, "max_attempts": 2, "max_workers": 2, "max_spend_cents": 150},
    },
    ("investigation-spike", 1): {
        "schema_version": SCHEMA_VERSION,
        "plan_id": "investigation-spike",
        "plan_version": 1,
        "origin": "template",
        "template": {"id": "investigation-spike", "version": 1},
        "acceptance_required": False,
        "steps": [
            {"id": "implement", "type": "agent_task", "role": "researcher",
             "objective": "Investigate the question and document findings in the isolated workspace."},
            {"id": "review", "type": "council_review", "review_roles": ["reviewer", "project_manager"],
             "objective": "Review the investigation evidence and recommendation.", "needs": ["implement"]},
        ],
        "limits": {"max_steps": 4, "max_attempts": 2, "max_workers": 2, "max_spend_cents": 100},
    },
    ("feature-delivery", 2): {
        "schema_version": SCHEMA_VERSION,
        "plan_id": "feature-delivery",
        "plan_version": 2,
        "origin": "template",
        "template": {"id": "feature-delivery", "version": 2},
        "acceptance_required": False,
        "steps": [
            {
                "id": "implement",
                "type": "agent_task",
                "role": "software_engineer",
                "objective": "Implement the requested change in the isolated workspace and return a commit artifact.",
            },
            {
                "id": "review",
                "type": "review",
                "review_roles": ["reviewer", "sre"],
                "rework_role": "software_engineer",
                "max_rounds": 2,
                "objective": "Review the change and revise blocking findings.",
                "needs": ["implement"],
            },
            {
                "id": "publish",
                "type": "policy_action",
                "kind": "git.publish_branch",
                "target": "proof-main",
                "branch": "ralph-proof",
                "needs": ["review"],
            },
        ],
        "limits": {
            "max_steps": 4,
            "max_attempts": 2,
            "max_workers": 2,
            "max_spend_cents": 100,
        },
    },
    ("ml-experiment", 2): {
        "schema_version": SCHEMA_VERSION,
        "plan_id": "ml-experiment",
        "plan_version": 2,
        "origin": "template",
        "template": {"id": "ml-experiment", "version": 2},
        "acceptance_required": False,
        "steps": [
            {"id": "implement", "type": "agent_task", "role": "software_engineer",
             "objective": "Implement the requested ML experiment change in the isolated workspace."},
            {"id": "review", "type": "review", "review_roles": ["reviewer", "sre"],
             "rework_role": "software_engineer", "max_rounds": 2,
             "objective": "Review experiment reproducibility, risk, and evaluation evidence and revise blocking findings.",
             "needs": ["implement"]},
            {"id": "publish", "type": "policy_action", "kind": "git.publish_branch",
             "target": "proof-main", "branch": "ralph-proof", "needs": ["review"]},
        ],
        "limits": {"max_steps": 4, "max_attempts": 2, "max_workers": 2, "max_spend_cents": 150},
    },
    ("incident-management", 2): {
        "schema_version": SCHEMA_VERSION,
        "plan_id": "incident-management",
        "plan_version": 2,
        "origin": "template",
        "template": {"id": "incident-management", "version": 2},
        "acceptance_required": False,
        "steps": [
            {"id": "implement", "type": "agent_task", "role": "sre",
             "objective": "Mitigate the incident and document evidence in the isolated workspace."},
            {"id": "review", "type": "review", "review_roles": ["reviewer", "sre"],
             "rework_role": "software_engineer", "max_rounds": 2,
             "objective": "Review incident mitigation evidence and revise blocking findings.",
             "needs": ["implement"]},
            {"id": "publish", "type": "policy_action", "kind": "git.publish_branch",
             "target": "proof-main", "branch": "ralph-proof", "needs": ["review"]},
        ],
        "limits": {"max_steps": 4, "max_attempts": 2, "max_workers": 2, "max_spend_cents": 150},
    },
    ("investigation-spike", 2): {
        "schema_version": SCHEMA_VERSION,
        "plan_id": "investigation-spike",
        "plan_version": 2,
        "origin": "template",
        "template": {"id": "investigation-spike", "version": 2},
        "acceptance_required": False,
        "steps": [
            {"id": "implement", "type": "agent_task", "role": "researcher",
             "objective": "Investigate the question and document findings in the isolated workspace."},
            {"id": "review", "type": "review", "review_roles": ["reviewer", "project_manager"],
             "objective": "Review the investigation evidence and recommendation.", "needs": ["implement"]},
        ],
        "limits": {"max_steps": 4, "max_attempts": 2, "max_workers": 2, "max_spend_cents": 100},
    },
}


class PlanValidationError(ContractError):
    def __init__(self, errors):
        self.errors = list(errors)
        super().__init__("; ".join(self.errors))


def _text(value, limit, label, errors):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        errors.append(f"{label} must be non-empty text of at most {limit} characters")
        return False
    return True


def _validate_limits(limits, defaults, label, errors, allow_less=True):
    if not isinstance(limits, dict) or set(limits) != LIMIT_KEYS:
        errors.append(f"{label} must use exactly {sorted(LIMIT_KEYS)}")
        return False
    ok = True
    for key, value in limits.items():
        ceiling = defaults[key]
        if type(value) is not int or value < 1:
            errors.append(f"{label}.{key} must be a positive integer")
            ok = False
        elif value > ceiling:
            errors.append(f"{label}.{key} exceeds the organization ceiling")
            ok = False
    return ok


def human_question_text(step):
    return (
        f"Ralph needs a decision for step `{step['id']}`.\n\n{step['question']}\n\n"
        "Choose one:\n" + "\n".join("- " + choice for choice in step["choices"])
    )


def _validate_review_roles(step_id, roles, limits, errors):
    if (not isinstance(roles, list) or len(roles) < 2
            or len(roles) > limits["max_workers"]):
        errors.append(f"{step_id}.review_roles must list unique roles within max_workers")
        return
    if any(not isinstance(role, str) for role in roles):
        errors.append(f"{step_id}.review_roles must contain role names")
        return
    if len(set(roles)) != len(roles):
        errors.append(f"{step_id}.review_roles must list unique roles within max_workers")
        return
    for role in roles:
        if role not in ROLE_REGISTRY or not ROLE_REGISTRY[role]["read_only"]:
            errors.append(f"{step_id} uses a non-review role: {role}")


def _validate_when(step_id, when, by_id, dependencies, errors):
    """A conditional edge may select only a recorded direct-dependency outcome."""
    if not isinstance(when, dict) or set(when) != {"step", "equals"}:
        errors.append(f"{step_id}.when must use exactly ['equals', 'step']")
        return
    reference = when["step"]
    if not isinstance(reference, str):
        errors.append(f"{step_id}.when.step must be a step id")
        return
    if reference not in by_id:
        errors.append(f"{step_id}.when references unknown step {reference}")
        return
    if reference not in dependencies.get(step_id, []):
        errors.append(f"{step_id}.when.step must be a direct dependency")
        return
    target = by_id[reference]
    kind = target.get("type")
    if kind == "human_question":
        choices = target.get("choices")
        if not isinstance(choices, list) or when["equals"] not in choices:
            errors.append(f"{step_id}.when.equals must be one of {reference} choices")
    elif kind == "check":
        if type(when["equals"]) is not bool:
            errors.append(f"{step_id}.when.equals must be a boolean")
    else:
        errors.append(f"{step_id}.when references unsupported step type for {reference}")


def _validate_steps(steps, limits, errors, allow_legacy=False):
    if not isinstance(steps, list) or not steps or len(steps) > limits["max_steps"]:
        errors.append("steps must be a non-empty list within max_steps")
        return []
    seen = set()
    dependencies = {}
    by_id = {}
    for index, step in enumerate(steps):
        if not isinstance(step, dict):
            errors.append(f"step {index} must be an object")
            continue
        step_id = step.get("id")
        if not isinstance(step_id, str) or not STEP_RE.fullmatch(step_id):
            errors.append(f"step {index} has an invalid id")
            continue
        if step_id in seen:
            errors.append(f"duplicate step id: {step_id}")
            continue
        seen.add(step_id)
        by_id[step_id] = step
        kind = step.get("type")
        needs = step.get("needs", [])
        if not isinstance(needs, list) or any(not isinstance(x, str) for x in needs):
            errors.append(f"{step_id}.needs must be a list of step ids")
            needs = []
        if len(set(needs)) != len(needs):
            errors.append(f"{step_id}.needs has duplicates")
        dependencies[step_id] = list(needs)

        if kind == "agent_task":
            if set(step) - {"id", "type", "role", "objective", "needs", "limits", "when"}:
                errors.append(f"{step_id} has unsupported fields for agent_task")
            role = step.get("role")
            if not isinstance(role, str) or role not in ROLE_REGISTRY:
                errors.append(f"{step_id} uses an unregistered role")
            _text(step.get("objective"), MAX_OBJECTIVE, f"{step_id}.objective", errors)
            if "limits" in step:
                _validate_limits(step["limits"], limits, f"{step_id}.limits", errors)
        elif kind == "review":
            if set(step) - {"id", "type", "review_roles", "rework_role", "objective",
                            "needs", "max_rounds", "limits", "when"}:
                errors.append(f"{step_id} has unsupported fields for review")
            step_limits = limits
            if "limits" in step and _validate_limits(step["limits"], limits, f"{step_id}.limits", errors):
                step_limits = step["limits"]
            _validate_review_roles(step_id, step.get("review_roles"), step_limits, errors)
            _text(step.get("objective"), MAX_OBJECTIVE, f"{step_id}.objective", errors)
            if needs:
                if "rework_role" in step:
                    rework_role = step.get("rework_role")
                    if (not isinstance(rework_role, str) or rework_role not in ROLE_REGISTRY
                            or ROLE_REGISTRY[rework_role]["read_only"]
                            or "sandbox.write" not in ROLE_REGISTRY[rework_role]["capabilities"]):
                        errors.append(f"{step_id} uses a non-write rework role: {rework_role}")
                if "max_rounds" in step:
                    rounds = step.get("max_rounds")
                    if type(rounds) is not int or not 1 <= rounds <= MAX_REVIEW_ROUNDS:
                        errors.append(f"{step_id}.max_rounds must be between 1 and {MAX_REVIEW_ROUNDS}")
                    elif rounds > 1 and "rework_role" not in step:
                        errors.append(f"{step_id}.max_rounds above 1 requires rework_role")
            else:
                if "rework_role" in step:
                    errors.append(f"{step_id} design review cannot set rework_role")
                if "max_rounds" in step:
                    errors.append(f"{step_id} design review cannot set max_rounds")
        elif kind == "review_cycle" and allow_legacy:
            if set(step) - {"id", "type", "review_roles", "rework_role", "objective",
                            "needs", "max_rounds", "limits", "when"}:
                errors.append(f"{step_id} has unsupported fields for review_cycle")
            step_limits = limits
            if "limits" in step and _validate_limits(step["limits"], limits, f"{step_id}.limits", errors):
                step_limits = step["limits"]
            _validate_review_roles(step_id, step.get("review_roles"), step_limits, errors)
            rework_role = step.get("rework_role")
            if (not isinstance(rework_role, str) or rework_role not in ROLE_REGISTRY
                    or ROLE_REGISTRY[rework_role]["read_only"]
                    or "sandbox.write" not in ROLE_REGISTRY[rework_role]["capabilities"]):
                errors.append(f"{step_id} uses a non-write rework role: {rework_role}")
            rounds = step.get("max_rounds")
            if type(rounds) is not int or not 1 <= rounds <= MAX_REVIEW_ROUNDS:
                errors.append(f"{step_id}.max_rounds must be between 1 and {MAX_REVIEW_ROUNDS}")
            _text(step.get("objective"), MAX_OBJECTIVE, f"{step_id}.objective", errors)
            if not needs:
                errors.append(f"{step_id} must depend on an upstream artifact producer")
        elif kind == "council_review" and allow_legacy:
            if set(step) - {"id", "type", "review_roles", "objective", "needs", "when"}:
                errors.append(f"{step_id} has unsupported fields for council_review")
            _validate_review_roles(step_id, step.get("review_roles"), limits, errors)
            _text(step.get("objective"), MAX_OBJECTIVE, f"{step_id}.objective", errors)
        elif kind == "check":
            if set(step) - {"id", "type", "kind", "objective", "parameters", "needs", "when"}:
                errors.append(f"{step_id} has unsupported fields for check")
            check_kind = step.get("kind")
            if not isinstance(check_kind, str) or check_kind not in CHECK_KINDS:
                errors.append(f"{step_id} uses an unregistered check kind")
            else:
                parameters = step.get("parameters")
                required = set(CHECK_KINDS[check_kind]["parameters"])
                if not isinstance(parameters, dict) or set(parameters) != required:
                    errors.append(f"{step_id}.parameters must use exactly {sorted(required)}")
                else:
                    path = parameters.get("path")
                    if (not isinstance(path, str) or not ARTIFACT_PATH_RE.fullmatch(path)
                            or any(part in (".", "..") for part in path.split("/"))):
                        errors.append(f"{step_id}.parameters.path is invalid")
                    if "text" in required:
                        text = parameters.get("text")
                        if (not isinstance(text, str) or not text.strip()
                                or len(text) > MAX_CHECK_TEXT or "\0" in text):
                            errors.append(f"{step_id}.parameters.text is invalid")
            _text(step.get("objective"), MAX_OBJECTIVE, f"{step_id}.objective", errors)
            if not needs:
                errors.append(f"{step_id} must depend on an upstream artifact producer")
        elif kind == "wait":
            if set(step) - {"id", "type", "kind", "objective", "seconds", "needs", "when"}:
                errors.append(f"{step_id} has unsupported fields for wait")
            if step.get("kind") != "timer":
                errors.append(f"{step_id}.kind must be timer")
            seconds = step.get("seconds")
            if type(seconds) is not int or not 1 <= seconds <= MAX_WAIT_SECONDS:
                errors.append(f"{step_id}.seconds must be an integer between 1 and {MAX_WAIT_SECONDS}")
            _text(step.get("objective"), MAX_OBJECTIVE, f"{step_id}.objective", errors)
        elif kind == "human_question":
            if set(step) - {"id", "type", "question", "choices", "needs", "when"}:
                errors.append(f"{step_id} has unsupported fields for human_question")
            question_ok = _text(step.get("question"), MAX_OBJECTIVE, f"{step_id}.question", errors)
            choices = step.get("choices")
            if not isinstance(choices, list) or not 2 <= len(choices) <= 8:
                errors.append(f"{step_id}.choices must list 2 to 8 explicit choices")
            elif any(
                not isinstance(choice, str) or not choice.strip() or choice != choice.strip()
                or len(choice) > 120 or "\n" in choice or "\r" in choice or "`" in choice
                for choice in choices
            ):
                errors.append(f"{step_id}.choices must be single-line labels up to 120 characters without backticks")
            elif len(set(choices)) != len(choices):
                errors.append(f"{step_id}.choices must be unique")
            elif question_ok and len(human_question_text(step)) > MAX_OBJECTIVE:
                errors.append(f"{step_id}.question rendered prompt exceeds {MAX_OBJECTIVE} characters")
        elif kind == "policy_action":
            if set(step) - {"id", "type", "kind", "target", "branch", "needs", "when"}:
                errors.append(f"{step_id} has unsupported fields for policy_action")
            kind_value = step.get("kind")
            if not isinstance(kind_value, str) or kind_value not in REGISTERED_ACTIONS:
                errors.append(f"{step_id} uses an unregistered action kind")
            if not isinstance(step.get("target"), str) or not re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", step["target"]):
                errors.append(f"{step_id}.target is invalid")
            if not isinstance(step.get("branch"), str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,119}", step["branch"]):
                errors.append(f"{step_id}.branch is invalid")
            if not needs:
                errors.append(f"{step_id} must depend on an upstream step")
        else:
            errors.append(f"{step_id} uses an unregistered step type")

    for step_id, step in by_id.items():
        if "when" in step:
            _validate_when(step_id, step["when"], by_id, dependencies, errors)

    for step_id, needed in dependencies.items():
        for dependency in needed:
            if dependency not in seen:
                errors.append(f"{step_id} depends on unknown step {dependency}")
            if dependency == step_id:
                errors.append(f"{step_id} depends on itself")

    review_kinds = ("review", "review_cycle", "council_review")
    allowed_review_deps = ("agent_task", "review", "wait", "human_question", "check")
    allowed_check_deps = ("agent_task", "review", "wait", "human_question", "check")
    if allow_legacy:
        allowed_review_deps = ("agent_task", "review", "council_review", "review_cycle",
                               "wait", "human_question", "check")
        allowed_check_deps = ("agent_task", "review", "council_review", "review_cycle",
                              "wait", "human_question", "check")
    for step_id, step in by_id.items():
        if step.get("type") in review_kinds:
            for dependency in dependencies.get(step_id, []):
                target = by_id.get(dependency)
                if target is not None and target.get("type") not in allowed_review_deps:
                    errors.append(
                        f"{step_id} review dependency {dependency} must be an allowed ordering/artifact step"
                    )
            if step.get("type") in ("review", "review_cycle") and step.get("needs"):
                producers = [
                    dependency for dependency in dependencies.get(step_id, [])
                    if produces_artifact(by_id.get(dependency))
                ]
                if len(producers) != 1:
                    errors.append(
                        f"{step_id} review must depend on exactly one upstream artifact producer"
                    )
        if step.get("type") == "check":
            for dependency in dependencies.get(step_id, []):
                target = by_id.get(dependency)
                if target is not None and target.get("type") not in allowed_check_deps:
                    errors.append(
                        f"{step_id} check dependency {dependency} must be an allowed ordering/artifact step"
                    )
            producers = [
                dependency for dependency in dependencies.get(step_id, [])
                if produces_artifact(by_id.get(dependency))
            ]
            if len(producers) != 1:
                errors.append(f"{step_id} check must depend on exactly one upstream artifact producer")

    # Kahn's algorithm both rejects cycles and states a deterministic order.
    order = []
    remaining = {key: set(value) for key, value in dependencies.items()}
    while remaining:
        ready = sorted(key for key, values in remaining.items() if not values)
        if not ready:
            errors.append("steps contain a dependency cycle")
            break
        for key in ready:
            order.append(key)
            remaining.pop(key)
        for values in remaining.values():
            values.difference_update(ready)
    review_cycles = [
        step_id for step_id, step in by_id.items()
        if step.get("type") in ("review", "review_cycle") and produces_artifact(step)
    ]
    review_inputs = {}
    for review_id in review_cycles:
        producers = [
            dependency for dependency in dependencies.get(review_id, [])
            if produces_artifact(by_id.get(dependency))
        ]
        if len(producers) == 1:
            review_inputs[review_id] = producers[0]

    def review_covers(review_id, producer_id):
        current = review_inputs.get(review_id)
        seen = set()
        while isinstance(current, str) and current not in seen:
            if current == producer_id:
                return True
            seen.add(current)
            if current not in review_inputs:
                return False
            current = review_inputs.get(current)
        return False

    for step_id, step in by_id.items():
        if step.get("type") == "policy_action":
            ancestors = set(dependencies.get(step_id, []))
            frontier = list(ancestors)
            while frontier:
                node = frontier.pop()
                for parent in dependencies.get(node, []):
                    if parent not in ancestors:
                        ancestors.add(parent)
                        frontier.append(parent)
            if not any(by_id.get(node, {}).get("type") == "agent_task" for node in ancestors):
                errors.append(f"{step_id} has no upstream agent_task producer")
            producers = [
                dependency for dependency in dependencies.get(step_id, [])
                if produces_artifact(by_id.get(dependency))
            ]
            if len(producers) != 1:
                errors.append(f"{step_id} policy_action must depend on exactly one upstream artifact producer")
            else:
                producer_id = producers[0]
                root_id = producer_id
                seen_chain = set()
                while root_id in review_inputs and root_id not in seen_chain:
                    seen_chain.add(root_id)
                    parent_id = review_inputs.get(root_id)
                    if not isinstance(parent_id, str):
                        break
                    root_id = parent_id
                cycles = [
                    review_id for review_id in review_cycles
                    if review_covers(review_id, root_id)
                ]
                if cycles:
                    terminals = [
                        review_id for review_id in cycles
                        if not any(
                            other != review_id and review_covers(other, review_id)
                            for other in cycles
                        )
                    ]
                    if len(terminals) != 1:
                        errors.append(
                            f"{step_id} policy_action requires one terminal review chain for its artifact"
                        )
                    elif producer_id != terminals[0]:
                        if by_id.get(producer_id, {}).get("type") in ("review", "review_cycle"):
                            errors.append(
                                f"{step_id} policy_action must consume the terminal review result"
                            )
                        else:
                            errors.append(
                                f"{step_id} policy_action must consume the review result covering its artifact"
                            )
                else:
                    errors.append(
                        f"{step_id} policy_action requires one terminal review chain for its artifact"
                    )
    return order


def validate_plan(plan, organization_limits=None, allow_legacy=False):
    """Validate a plan and return the deterministic step order by ID."""
    ceilings = organization_limits or ORG_LIMITS
    errors = []
    if not isinstance(plan, dict):
        raise PlanValidationError(["plan must be an object"])
    if set(plan) != PLAN_KEYS:
        errors.append("plan has unsupported or missing fields")
    if plan.get("schema_version") != SCHEMA_VERSION:
        errors.append("unsupported plan schema version")
    _text(plan.get("plan_id"), 100, "plan_id", errors)
    if type(plan.get("plan_version")) is not int or plan["plan_version"] < 1:
        errors.append("plan_version must be a positive integer")
    origin = plan.get("origin")
    if origin not in ("template", "synthesized"):
        errors.append("origin must be template or synthesized")
    if origin == "template":
        template = plan.get("template")
        if (not isinstance(template, dict) or not isinstance(template.get("id"), str)
                or type(template.get("version")) is not int):
            template_key = None
        else:
            template_key = (template["id"], template["version"])
        if template_key is None or template_key not in TEMPLATES:
            errors.append("template must identify a registered template and version")
            definition = None
        elif plan.get("acceptance_required") is not False:
            errors.append("template plan must not require synthesized-plan acceptance")
            definition = TEMPLATES[template_key]
        else:
            definition = TEMPLATES[template_key]
        if definition is not None:
            if plan.get("plan_id") != definition["plan_id"] or plan.get("plan_version") != definition["plan_version"]:
                errors.append("template plan id/version does not match its template")
            # A template cannot change steps, roles, dependencies, or gates; its
            # agent objectives carry the request's content and may vary.
            plan_shape = [
                {k: v for k, v in step.items() if not (step.get("type") in ("agent_task", "review") and k == "objective")}
                for step in (plan.get("steps") if isinstance(plan.get("steps"), list) else [])
                if isinstance(step, dict)
            ]
            definition_shape = [
                {k: v for k, v in step.items() if not (step.get("type") in ("agent_task", "review") and k == "objective")}
                for step in definition["steps"]
            ]
            if plan_shape != definition_shape:
                errors.append("template steps do not match the registered template")
    elif origin == "synthesized":
        if plan.get("template") is not None:
            errors.append("synthesized plan cannot claim a template")
        if plan.get("acceptance_required") is not True:
            errors.append("synthesized plan requires owner acceptance")
    _text(plan.get("objective"), MAX_OBJECTIVE, "objective", errors)
    limits = plan.get("limits")
    if not _validate_limits(limits, ceilings, "plan.limits", errors):
        limits = ceilings
    order = _validate_steps(plan.get("steps"), limits, errors, allow_legacy=allow_legacy)
    if errors:
        raise PlanValidationError(errors)
    return order


def plan_digest(plan):
    return sha256_text(canonical_json(plan))


def effective_step_limits(plan, step):
    return dict(step.get("limits", plan["limits"]))


def template_plan(template_id, request):
    version = max(version for (name, version) in TEMPLATES if name == template_id)
    definition = copy.deepcopy(TEMPLATES[(template_id, version)])
    definition["objective"] = request["objective"]
    for step in definition["steps"]:
        if step.get("type") == "agent_task":
            if ROLE_REGISTRY[step["role"]]["read_only"]:
                prefix = step["objective"].rstrip() + "\nRequest: "
                step["objective"] = prefix + request["objective"][:MAX_OBJECTIVE - len(prefix)]
            else:
                step["objective"] = request["objective"]
    return definition


def feature_delivery_plan(request):
    return template_plan("feature-delivery", request)


def synthesize_plan(request):
    """Fixture planner for the local proof; production planner is an activity."""
    objective = request.get("objective")
    if not isinstance(objective, str) or not objective.strip():
        raise PlanValidationError(["objective is required"])
    body = objective.lower()
    role = "software_engineer"
    if any(word in body for word in ("incident", "outage", "deploy", "rollback")):
        role = "sre"
    elif any(word in body for word in ("budget", "finance", "pricing")):
        role = "cfo"
    elif any(word in body for word in ("announce", "write", "brief")):
        role = "writer"
    elif any(word in body for word in ("plan", "schedule", "coordinate")):
        role = "project_manager"
    plan_id = "synthesized-" + sha256_text(canonical_json([objective, request.get("source_key", "")]))[:16]
    return {
        "schema_version": SCHEMA_VERSION,
        "plan_id": plan_id,
        "plan_version": 1,
        "origin": "synthesized",
        "template": None,
        "objective": objective,
        "acceptance_required": True,
        "steps": [
            {
                "id": "implement",
                "type": "agent_task",
                "role": role,
                "objective": objective,
            },
            {
                "id": "review",
                "type": "review",
                "review_roles": ["reviewer", "sre"],
                "rework_role": "software_engineer",
                "max_rounds": 2,
                "objective": "Review the proposed change and revise blocking findings.",
                "needs": ["implement"],
            },
            {
                "id": "publish",
                "type": "policy_action",
                "kind": "git.publish_branch",
                "target": "proof-main",
                "branch": "ralph-proof",
                "needs": ["review"],
            },
        ],
        "limits": {
            "max_steps": 4,
            "max_attempts": 2,
            "max_workers": 2,
            "max_spend_cents": 100,
        },
    }


def choose_plan(request):
    """Choose the known template or ask the fixture planner for a new plan."""
    category = request.get("category")
    if category in ("feature-delivery", "ml-experiment", "incident-management", "investigation-spike"):
        plan = template_plan(category, request)
    elif isinstance(request.get("plan_draft"), dict):
        plan = copy.deepcopy(request["plan_draft"])
        if plan.get("origin") != "synthesized" or plan.get("acceptance_required") is not True:
            raise PlanValidationError(["supplied plan drafts must be synthesized plans requiring owner acceptance"])
    else:
        plan = synthesize_plan(request)
    validate_plan(plan)
    return plan
