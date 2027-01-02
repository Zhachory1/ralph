"""Temporal workflows: generic plan interpreter, approval wait, and gate."""

import asyncio
from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError, ApplicationError

from .contracts import make_action, public_gate_error
from .plans import MAX_OBJECTIVE, effective_step_limits, produces_artifact
from .runtime import (
    GATE_POLL_SECONDS,
    TASK_QUEUE_AGENT,
    TASK_QUEUE_CONTROL,
    TASK_QUEUE_GATE,
)


def _is_cleanup_unverified(error):
    seen = set()
    current = error
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        text = (str(current) + " " + type(current).__name__).lower()
        if ("cleanupunverified" in text or "cleanup unverified" in text
                or "container cleanup could not be verified" in text
                or "could not be stopped" in text):
            return True
        current = getattr(current, "cause", None) or getattr(current, "__cause__", None)
    return False


def _is_timeout_error(error):
    seen = set()
    current = error
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        type_name = type(current).__name__.lower()
        text = (str(current) + " " + type_name).lower()
        if isinstance(current, TimeoutError) or "timeout" in type_name or "timedout" in type_name or "timed out" in text:
            return True
        current = getattr(current, "cause", None) or getattr(current, "__cause__", None)
    return False


def _is_unconfirmed_failure(error):
    return _is_timeout_error(error) or _is_cleanup_unverified(error)


class CouncilFailure(Exception):
    def __init__(self, message, cleanup_unverified=False):
        super().__init__(message)
        self.cleanup_unverified = cleanup_unverified


async def _drain_council_handles(handles, wait_fn=None):
    try:
        done, pending = await (wait_fn or workflow.wait)(handles, return_when="FIRST_EXCEPTION")
    except BaseException:
        for handle in handles:
            if not handle.done():
                handle.cancel()
        await asyncio.gather(*handles, return_exceptions=True)
        raise
    failed = [handle for handle in done if not handle.cancelled() and handle.exception() is not None]
    if not failed:
        return [await handle for handle in handles]
    primary = failed[0].exception()
    for handle in handles:
        if not handle.done():
            handle.cancel()
    joined = await asyncio.gather(*handles, return_exceptions=True)
    cleanup_unverified = _is_unconfirmed_failure(primary) or any(
        isinstance(result, BaseException) and _is_unconfirmed_failure(result)
        for result in joined
    )
    raise CouncilFailure(
        "council reviewer failed: " + type(primary).__name__, cleanup_unverified,
    )


def _council_artifact_refs(step, steps, results):
    """Return exact upstream artifacts; council dependencies are ordering only."""
    refs = {}
    missing = []
    for needed in step.get("needs", []):
        if not produces_artifact(steps.get(needed)):
            continue
        producer = results.get(needed)
        if (not isinstance(producer, dict) or not producer.get("commit")
                or not producer.get("artifact_digest") or not producer.get("artifact_file")):
            missing.append(needed)
            continue
        refs[needed] = {
            "commit": producer["commit"],
            "artifact_digest": producer["artifact_digest"],
            "artifact_file": producer["artifact_file"],
        }
    return refs, missing


def _policy_artifact_producer(step, steps, results):
    producers = []
    for needed in step.get("needs", []):
        if produces_artifact(steps.get(needed)):
            producers.append(results.get(needed))
    if len(producers) != 1:
        return None
    producer = producers[0]
    if (not isinstance(producer, dict) or not producer.get("commit")
            or not producer.get("artifact_digest") or not producer.get("artifact_file")):
        return None
    return producer


def _check_failure_route(step_id, order, steps):
    """True when a later step in plan order selects this check's failure branch."""
    if step_id not in order:
        return False
    for later_id in order[order.index(step_id) + 1:]:
        when = steps.get(later_id, {}).get("when")
        if (isinstance(when, dict) and when.get("step") == step_id
                and when.get("equals") is False):
            return True
    return False


def _condition_matches(when, steps, results):
    """Evaluate a conditional edge from recorded outcomes only."""
    if not isinstance(when, dict) or set(when) != {"step", "equals"}:
        return None, "invalid condition"
    reference = when.get("step")
    target = steps.get(reference) if isinstance(steps, dict) else None
    if not isinstance(target, dict):
        return None, "condition step missing"
    kind = target.get("type")
    if kind not in ("human_question", "check"):
        return None, "condition step unsupported"
    result = results.get(reference) if isinstance(results, dict) else None
    field = "answer" if kind == "human_question" else "passed"
    if not isinstance(result, dict) or field not in result:
        return None, "condition result missing"
    expected = when.get("equals")
    observed = result[field]
    if kind == "check":
        if type(observed) is not bool or type(expected) is not bool:
            return None, "condition result invalid"
    elif not isinstance(observed, str) or not isinstance(expected, str):
        return None, "condition result invalid"
    return observed == expected, None


def _failed_check_policy_block(step, step_id, steps, results):
    """Block a policy action when a failed check ancestor lacks matching remediation."""
    producer = _policy_artifact_producer(step, steps, results)
    ancestors = []
    seen = set()
    frontier = list(step.get("needs", []))
    while frontier:
        node = frontier.pop()
        if node in seen:
            continue
        seen.add(node)
        ancestors.append(node)
        parent = steps.get(node)
        if isinstance(parent, dict):
            frontier.extend(parent.get("needs", []))
    failed_checks = sorted(
        node for node in ancestors
        if isinstance(results.get(node), dict)
        and results[node].get("passed") is False
    )
    for check_id in failed_checks:
        remediated = False
        for node in ancestors:
            when = steps.get(node, {}).get("when")
            result = results.get(node)
            if (isinstance(when, dict) and set(when) == {"step", "equals"}
                    and when.get("step") == check_id and when.get("equals") is False
                    and isinstance(result, dict) and result.get("skipped") is not True
                    and produces_artifact(steps.get(node))
                    and producer is not None
                    and result.get("commit") == producer.get("commit")
                    and result.get("artifact_digest") == producer.get("artifact_digest")):
                remediated = True
                break
        if not remediated:
            return (
                f"Policy step `{step_id}` blocked: failed check `{check_id}` requires "
                "an explicit success guard or completed remediation before approval."
            )
        recheck_passes = any(
            isinstance(results.get(node), dict)
            and results[node].get("passed") is True
            and producer is not None
            and results[node].get("checked_commit") == producer.get("commit")
            and results[node].get("checked_artifact_digest") == producer.get("artifact_digest")
            and steps.get(node, {}).get("kind") == steps.get(check_id, {}).get("kind")
            and steps.get(node, {}).get("parameters") == steps.get(check_id, {}).get("parameters")
            for node in ancestors
        )
        if not recheck_passes:
            return (
                f"Policy step `{step_id}` blocked: failed check `{check_id}` requires "
                "a passing recheck bound to the final approved artifact before approval."
            )
    return None


def _blocking_findings(findings):
    return [finding for finding in findings
            if isinstance(finding, dict) and finding.get("blocking") is True]


def _rework_objective(objective, findings):
    header = "\nRevise RESULT.md to address these blocking review findings:\n"
    lines = []
    used = 0
    for finding in _blocking_findings(findings):
        role = str(finding.get("role") or "reviewer")[:32]
        text = " ".join(str(finding.get("finding") or "").split())
        if not text:
            continue
        line = f"- {role}: {text[:320]}\n"
        if used + len(line) > 800:
            break
        lines.append(line)
        used += len(line)
    if not lines:
        return objective[:MAX_OBJECTIVE]
    suffix = header + "".join(lines)
    return objective[:MAX_OBJECTIVE - len(suffix)] + suffix


def _recover_gate_result(latest, error_name):
    """A timed-out execute may still be alive in its thread; never call it blocked."""
    existing = latest.get("error") if isinstance(latest, dict) else None
    detail = existing if isinstance(existing, str) and existing.strip() else error_name
    if latest.get("state") == "approved":
        return {**latest, "state": "outcome_unknown", "error": detail}
    return {**latest, "error": detail}


def _finalize_failure_error(error):
    cause = getattr(error, "cause", None) or getattr(error, "__cause__", None) or error
    return ApplicationError(
        "workflow finalization unconfirmed; persisted outcome is unknown: " + type(cause).__name__,
        type="FinalizationUnconfirmed",
        non_retryable=True,
    )


def _gate_failure(descriptor, gate_result):
    state = gate_result["state"]
    if state == "denied":
        status = "denied"
    elif state in ("executing", "outcome_unknown", "error"):
        status = "pending_reconciliation"
    else:
        status = "blocked"
    summary = f"Privileged action `{descriptor['action_id']}` ended in `{state}`. "
    detail = gate_result.get("error")
    if isinstance(detail, str) and detail.strip():
        summary += public_gate_error(detail) + " "
    summary += (
        "The target must be reconciled before any retry."
        if status == "pending_reconciliation"
        else "No further side effects were attempted."
    )
    return status, summary


@workflow.defn
class GateWorkflow:
    @workflow.run
    async def run(self, descriptor: dict) -> dict:
        action_id = descriptor["action_id"]
        prepared = await workflow.execute_activity(
            "prepare_action_activity", descriptor,
            task_queue=TASK_QUEUE_GATE, start_to_close_timeout=timedelta(seconds=30),
        )
        if prepared["state"] in ("denied", "blocked", "failed", "succeeded"):
            return prepared
        while True:
            if prepared["state"] == "approved":
                break
            if prepared["state"] != "asking":
                return prepared
            await workflow.sleep(timedelta(seconds=GATE_POLL_SECONDS))
            prepared = await workflow.execute_activity(
                "poll_action_activity", prepared["action_id"],
                task_queue=TASK_QUEUE_GATE, start_to_close_timeout=timedelta(seconds=15),
            )
        try:
            return await workflow.execute_activity(
                "execute_action_activity", prepared["action_id"],
                task_queue=TASK_QUEUE_GATE, start_to_close_timeout=timedelta(minutes=5),
                retry_policy=RetryPolicy(maximum_attempts=1),
            )
        except ActivityError as error:
            # Never guess from a failed activity. Read the durable action row;
            # a timed-out publisher remains explicitly pending/unknown.
            try:
                latest = await workflow.execute_activity(
                    "poll_action_activity", action_id,
                    task_queue=TASK_QUEUE_GATE, start_to_close_timeout=timedelta(seconds=15),
                    retry_policy=RetryPolicy(maximum_attempts=1),
                )
                return _recover_gate_result(latest, type(error.__cause__).__name__)
            except ActivityError:
                return {"action_id": action_id, "state": "outcome_unknown",
                        "error": type(error.__cause__).__name__}


@workflow.defn
class RalphRunWorkflow:
    @workflow.run
    async def run(self, request: dict) -> dict:
        run_id = request["workflow_id"]

        plan_result = await workflow.execute_activity(
            "plan_request_activity", request,
            task_queue=TASK_QUEUE_CONTROL, start_to_close_timeout=timedelta(seconds=30),
            retry_policy=RetryPolicy(maximum_attempts=1),
        )
        if not plan_result.get("ok"):
            return await self._finalize(
                run_id, "blocked_plan", "Plan rejected: " + str(plan_result.get("error", "invalid plan"))
            )
        plan = plan_result["plan"]
        order = plan_result["order"]

        await self._comment(
            run_id, f"plan-v{plan['plan_version']}",
            f"Selected {plan['plan_id']} v{plan['plan_version']} ({plan['origin']}). "
            f"Steps: {', '.join(order)}. Objective: {plan['objective']}",
        )

        if plan_result["acceptance_required"]:
            question = await workflow.execute_activity(
                "prepare_plan_question_activity", run_id,
                task_queue=TASK_QUEUE_CONTROL, start_to_close_timeout=timedelta(seconds=30),
            )
            while True:
                decision = await workflow.execute_activity(
                    "poll_plan_question_activity", args=[run_id, question["question_id"]],
                    task_queue=TASK_QUEUE_CONTROL, start_to_close_timeout=timedelta(seconds=15),
                )
                if decision["state"] == "approved":
                    await self._comment(
                        run_id, f"plan-accepted-v{plan['plan_version']}",
                        f"Owner accepted synthesized plan `{plan['plan_id']}` v{plan['plan_version']}.",
                    )
                    break
                if decision["state"] in ("denied", "blocked"):
                    status = "plan_denied" if decision["state"] == "denied" else "blocked_plan"
                    return await self._finalize(run_id, status, "Workflow plan was not accepted.")
                await workflow.sleep(timedelta(seconds=GATE_POLL_SECONDS))

        steps = {step["id"]: step for step in plan["steps"]}
        results = {}
        final_action = None
        for step_id in order:
            step = steps[step_id]
            if "when" in step:
                matched, condition_error = _condition_matches(step["when"], steps, results)
                if condition_error is not None:
                    return await self._finalize(
                        run_id, "blocked",
                        f"Step `{step_id}` condition could not be evaluated: {condition_error}.",
                    )
                if not matched:
                    results[step_id] = {"skipped": True, "when": step["when"]}
                    await self._comment(
                        run_id, f"step-{step_id}-skipped",
                        f"Step `{step_id}` was skipped by its condition "
                        f"(`{step['when']['step']}` = `{step['when']['equals']}`).",
                    )
                    continue
            if step["type"] == "agent_task":
                try:
                    worker_result = await workflow.execute_activity(
                        "run_agent_activity", {
                            "run_id": run_id, "step_id": step_id,
                            "role": step["role"], "objective": step["objective"],
                        },
                        task_queue=TASK_QUEUE_AGENT,
                        start_to_close_timeout=timedelta(minutes=5),
                        heartbeat_timeout=timedelta(seconds=30),
                        retry_policy=RetryPolicy(
                            maximum_attempts=1
                        ),
                    )
                except ActivityError as error:
                    cause = error.__cause__ or error
                    status = "pending_reconciliation" if _is_unconfirmed_failure(cause) else "failed_worker"
                    return await self._finalize(
                        run_id, status,
                        f"Step `{step_id}` failed in the isolated worker: {type(cause).__name__}."
                        + (" Worker cleanup or timeout outcome is unconfirmed; reconcile before retry."
                           if status == "pending_reconciliation" else ""),
                    )
                artifact = await workflow.execute_activity(
                    "record_artifact_activity", args=[run_id, step_id, step["role"], worker_result],
                    task_queue=TASK_QUEUE_CONTROL, start_to_close_timeout=timedelta(seconds=30),
                )
                results[step_id] = artifact
                await self._comment(
                    run_id, f"step-{step_id}-artifact",
                    f"Step `{step_id}` produced commit `{artifact['commit']}` "
                    f"(artifact `{artifact['artifact_digest']}`).",
                )
            elif step["type"] == "human_question":
                try:
                    prepared = await workflow.execute_activity(
                        "prepare_human_question_activity", args=[run_id, step_id],
                        task_queue=TASK_QUEUE_CONTROL, start_to_close_timeout=timedelta(seconds=30),
                        schedule_to_close_timeout=timedelta(minutes=2),
                        retry_policy=RetryPolicy(maximum_attempts=3),
                    )
                except ActivityError as error:
                    cause = error.__cause__ or error
                    return await self._finalize(
                        run_id, "blocked",
                        f"Human question `{step_id}` could not be prepared: {type(cause).__name__}.",
                    )
                if prepared.get("state") != "ready":
                    return await self._finalize(
                        run_id, "blocked",
                        f"Human question `{step_id}` could not be prepared: "
                        f"{prepared.get('error', 'unavailable')}.",
                    )
                while True:
                    try:
                        answer = await workflow.execute_activity(
                            "poll_human_question_activity",
                            args=[run_id, step_id, prepared["question_id"]],
                            task_queue=TASK_QUEUE_CONTROL, start_to_close_timeout=timedelta(seconds=15),
                            schedule_to_close_timeout=timedelta(seconds=60),
                            retry_policy=RetryPolicy(maximum_attempts=3),
                        )
                    except ActivityError as error:
                        cause = error.__cause__ or error
                        return await self._finalize(
                            run_id, "blocked",
                            f"Human question `{step_id}` could not be answered: {type(cause).__name__}.",
                        )
                    if answer.get("state") == "answered":
                        try:
                            artifact = await workflow.execute_activity(
                                "record_human_answer_artifact_activity",
                                args=[run_id, step_id, prepared["question_id"], answer["answer"],
                                      answer.get("answered_by", "unknown")],
                                task_queue=TASK_QUEUE_CONTROL, start_to_close_timeout=timedelta(seconds=30),
                                schedule_to_close_timeout=timedelta(minutes=2),
                                retry_policy=RetryPolicy(maximum_attempts=3),
                            )
                        except ActivityError as error:
                            cause = error.__cause__ or error
                            return await self._finalize(
                                run_id, "blocked",
                                f"Human question `{step_id}` answer could not be recorded: "
                                f"{type(cause).__name__}.",
                            )
                        results[step_id] = {
                            "answer": answer["answer"],
                            "question_id": prepared["question_id"],
                            "artifact_digest": artifact["artifact_digest"],
                        }
                        await self._comment(
                            run_id, f"step-{step_id}-answer",
                            f"Human question `{step_id}` answered with `{answer['answer']}` "
                            f"(artifact `{artifact['artifact_digest']}`).",
                        )
                        break
                    if answer.get("state") == "blocked":
                        return await self._finalize(
                            run_id, "blocked",
                            f"Human question `{step_id}` could not be answered: "
                            f"{answer.get('error', 'invalid answer')}.",
                        )
                    await workflow.sleep(timedelta(seconds=GATE_POLL_SECONDS))
            elif step["type"] == "check":
                artifact_refs, missing_artifacts = _council_artifact_refs(step, steps, results)
                if missing_artifacts or len(artifact_refs) != 1:
                    return await self._finalize(
                        run_id, "blocked",
                        f"Check `{step_id}` lacks exactly one inspectable upstream artifact.",
                    )
                try:
                    check_result = await workflow.execute_activity(
                        "run_check_activity",
                        {"run_id": run_id, "step_id": step_id, "kind": step["kind"],
                         "parameters": step.get("parameters", {}), "artifact_refs": artifact_refs},
                        task_queue=TASK_QUEUE_AGENT,
                        start_to_close_timeout=timedelta(minutes=2),
                        schedule_to_close_timeout=timedelta(minutes=5),
                        heartbeat_timeout=timedelta(seconds=30),
                        retry_policy=RetryPolicy(maximum_attempts=1),
                    )
                except ActivityError as error:
                    cause = error.__cause__ or error
                    status = "pending_reconciliation" if _is_unconfirmed_failure(cause) else "failed_worker"
                    return await self._finalize(
                        run_id, status,
                        f"Check `{step_id}` failed to run: {type(cause).__name__}."
                        + (" Cleanup or timeout outcome is unconfirmed; reconcile before retry."
                           if status == "pending_reconciliation" else ""),
                    )
                try:
                    recorded = await workflow.execute_activity(
                        "record_check_artifact_activity",
                        args=[run_id, step_id, step["kind"], step["objective"],
                              check_result["passed"], check_result.get("details", {}),
                              check_result.get("reason")],
                        task_queue=TASK_QUEUE_CONTROL, start_to_close_timeout=timedelta(seconds=30),
                        schedule_to_close_timeout=timedelta(seconds=60),
                        retry_policy=RetryPolicy(maximum_attempts=2),
                    )
                except ActivityError as error:
                    cause = error.__cause__ or error
                    status = "pending_reconciliation" if _is_unconfirmed_failure(cause) else "failed_worker"
                    return await self._finalize(
                        run_id, status,
                        f"Check `{step_id}` result could not be recorded: {type(cause).__name__}."
                        + (" Prior write outcome is unconfirmed; reconcile before retry."
                           if status == "pending_reconciliation" else ""),
                    )
                checked_ref = next(iter(artifact_refs.values()))
                results[step_id] = {
                    "check": recorded, "passed": recorded["passed"],
                    "checked_commit": checked_ref["commit"],
                    "checked_artifact_digest": checked_ref["artifact_digest"],
                }
                await self._comment(
                    run_id, f"step-{step_id}-check",
                    f"Check `{step_id}` ({step['kind']}) "
                    + ("passed" if recorded["passed"] else "failed")
                    + f"; artifact `{recorded['artifact_digest']}`.",
                )
                if not recorded["passed"]:
                    if _check_failure_route(step_id, order, steps):
                        continue
                    return await self._finalize(
                        run_id, "blocked",
                        f"Check `{step_id}` failed: {check_result.get('reason') or 'verification failed'}.",
                    )
            elif step["type"] == "wait":
                await workflow.sleep(timedelta(seconds=step["seconds"]))
                results[step_id] = {"waited_seconds": step["seconds"]}
                await self._comment(
                    run_id, f"step-{step_id}-wait",
                    f"Waited {step['seconds']}s in step `{step_id}`.",
                )
            elif step["type"] == "policy_action":
                if workflow.patched("failed-check-policy-guard-v1"):
                    policy_block = _failed_check_policy_block(step, step_id, steps, results)
                    if policy_block is not None:
                        return await self._finalize(run_id, "blocked", policy_block)
                producer = _policy_artifact_producer(step, steps, results)
                if producer is None:
                    return await self._finalize(
                        run_id, "blocked",
                        f"Policy step `{step_id}` requires exactly one inspectable upstream artifact.",
                    )
                descriptor = make_action(
                    kind=step["kind"], target=step["target"], branch=step["branch"],
                    revision=producer["commit"], artifact_digest=producer["artifact_digest"],
                    run_id=run_id, step_id=step_id,
                )
                gate_result = await workflow.execute_child_workflow(
                    GateWorkflow.run, descriptor, task_queue=TASK_QUEUE_CONTROL,
                )
                final_action = gate_result
                if gate_result["state"] != "succeeded":
                    status, summary = _gate_failure(descriptor, gate_result)
                    return await self._finalize(run_id, status, summary)
            elif step["type"] == "council_review":
                artifact_refs, missing_artifacts = _council_artifact_refs(step, steps, results)
                if missing_artifacts:
                    return await self._finalize(
                        run_id, "blocked",
                        f"Council step `{step_id}` lacks inspectable upstream artifacts: "
                        + ", ".join(missing_artifacts) + ".",
                    )
                publish_bound = any(item.get("type") == "policy_action" for item in steps.values())
                try:
                    findings = await self._council_findings(
                        run_id, step_id, step["review_roles"], step["objective"],
                        artifact_refs, publish_bound,
                    )
                except CouncilFailure as error:
                    status = "pending_reconciliation" if error.cleanup_unverified else "failed_worker"
                    return await self._finalize(
                        run_id, status,
                        f"Council step `{step_id}` failed: {error}."
                        + (" Reviewer cleanup could not be verified; reconcile before any retry."
                           if error.cleanup_unverified else ""),
                    )
                council = await workflow.execute_activity(
                    "record_council_artifact_activity",
                    args=[run_id, step_id, step["objective"], list(findings)],
                    task_queue=TASK_QUEUE_CONTROL, start_to_close_timeout=timedelta(seconds=30),
                )
                results[step_id] = {"council": council}
                await self._comment(
                    run_id, f"step-{step_id}-council",
                    f"Council `{step_id}` returned {len(findings)} findings; "
                    f"artifact `{council['artifact_digest']}`.",
                )
                if _blocking_findings(findings):
                    return await self._finalize(
                        run_id, "blocked",
                        f"Council step `{step_id}` found blocking issues; publication halted.",
                    )
            elif step["type"] in ("review", "review_cycle"):
                legacy_cycle = step["type"] == "review_cycle"
                publish_bound = any(item.get("type") == "policy_action" for item in steps.values())
                if not step.get("needs"):
                    try:
                        findings = await self._council_findings(
                            run_id, step_id, step["review_roles"], step["objective"],
                            {}, publish_bound,
                        )
                    except CouncilFailure as error:
                        status = "pending_reconciliation" if error.cleanup_unverified else "failed_worker"
                        return await self._finalize(
                            run_id, status,
                            f"Review step `{step_id}` failed: {error}."
                            + (" Reviewer cleanup could not be verified; reconcile before any retry."
                               if error.cleanup_unverified else ""),
                        )
                    council = await workflow.execute_activity(
                        "record_council_artifact_activity",
                        args=[run_id, step_id, step["objective"], list(findings)],
                        task_queue=TASK_QUEUE_CONTROL, start_to_close_timeout=timedelta(seconds=30),
                    )
                    results[step_id] = {"council": council}
                    await self._comment(
                        run_id, f"step-{step_id}-council",
                        f"Review `{step_id}` returned {len(findings)} findings; "
                        f"artifact `{council['artifact_digest']}`.",
                    )
                    if _blocking_findings(findings):
                        return await self._finalize(
                            run_id, "blocked",
                            f"Review step `{step_id}` found blocking issues; publication halted.",
                        )
                else:
                    artifact_refs, missing_artifacts = _council_artifact_refs(step, steps, results)
                    if missing_artifacts:
                        return await self._finalize(
                            run_id, "blocked",
                            f"Review step `{step_id}` lacks inspectable upstream artifacts: "
                            + ", ".join(missing_artifacts) + ".",
                        )
                    if len(artifact_refs) != 1:
                        return await self._finalize(
                            run_id, "blocked",
                            f"Review step `{step_id}` requires exactly one inspectable artifact.",
                        )
                    producer_id, current_ref = next(iter(artifact_refs.items()))
                    current_ref = dict(current_ref)
                    max_rounds = step.get("max_rounds", 1)
                    rework_role = step.get("rework_role")
                    label = "Review cycle" if legacy_cycle else "Review"
                    for round_no in range(1, max_rounds + 1):
                        try:
                            findings = await self._council_findings(
                                run_id, step_id, step["review_roles"], step["objective"],
                                {producer_id: current_ref}, publish_bound,
                            )
                        except CouncilFailure as error:
                            status = "pending_reconciliation" if error.cleanup_unverified else "failed_worker"
                            return await self._finalize(
                                run_id, status,
                                f"Review step `{step_id}` round {round_no} failed: {error}."
                                + (" Reviewer cleanup could not be verified; reconcile before any retry."
                                   if error.cleanup_unverified else ""),
                            )
                        council = await workflow.execute_activity(
                            "record_council_artifact_activity",
                            args=[run_id, step_id, step["objective"], list(findings)],
                            task_queue=TASK_QUEUE_CONTROL, start_to_close_timeout=timedelta(seconds=30),
                        )
                        blocking = _blocking_findings(findings)
                        await self._comment(
                            run_id, f"step-{step_id}-round-{round_no}-council",
                            f"{label} `{step_id}` round {round_no}/{max_rounds} returned "
                            f"{len(findings)} findings ({len(blocking)} blocking); "
                            f"artifact `{council['artifact_digest']}`.",
                        )
                        if not blocking:
                            results[step_id] = {**current_ref, "council": council}
                            break
                        if round_no == max_rounds or not rework_role:
                            return await self._finalize(
                                run_id, "blocked",
                                f"{label} `{step_id}` still has blocking issues after "
                                f"{round_no} rounds; publication halted.",
                            )
                        rework_objective = _rework_objective(step["objective"], findings)
                        try:
                            worker_result = await workflow.execute_activity(
                                "run_agent_activity", {
                                    "run_id": run_id, "step_id": step_id,
                                    "role": rework_role, "objective": rework_objective,
                                    "artifact_refs": {producer_id: current_ref},
                                },
                                task_queue=TASK_QUEUE_AGENT,
                                start_to_close_timeout=timedelta(minutes=5),
                                heartbeat_timeout=timedelta(seconds=30),
                                retry_policy=RetryPolicy(maximum_attempts=1),
                            )
                        except ActivityError as error:
                            cause = error.__cause__ or error
                            status = "pending_reconciliation" if _is_unconfirmed_failure(cause) else "failed_worker"
                            return await self._finalize(
                                run_id, status,
                                f"Review step `{step_id}` rework round {round_no} failed in the isolated worker: "
                                f"{type(cause).__name__}."
                                + (" Worker cleanup or timeout outcome is unconfirmed; reconcile before retry."
                                   if status == "pending_reconciliation" else ""),
                            )
                        reworked = await workflow.execute_activity(
                            "record_artifact_activity",
                            args=[run_id, step_id, rework_role, worker_result],
                            task_queue=TASK_QUEUE_CONTROL, start_to_close_timeout=timedelta(seconds=30),
                        )
                        current_ref = {
                            "commit": reworked["commit"],
                            "artifact_digest": reworked["artifact_digest"],
                            "artifact_file": reworked["artifact_file"],
                        }
                        await self._comment(
                            run_id, f"step-{step_id}-round-{round_no}-rework",
                            f"{label} `{step_id}` rework round {round_no} produced commit "
                            f"`{current_ref['commit']}` (artifact `{current_ref['artifact_digest']}`).",
                        )
            else:
                return await self._finalize(
                    run_id, "blocked", f"Unsupported step type for `{step_id}`."
                )

        summary = (
            f"Completed action `{final_action['action_id']}` on target "
            f"`{steps[[s for s in order if steps[s]['type'] == 'policy_action'][0]]['target']}`"
            if final_action else "Completed without a privileged action."
        )
        return await self._finalize(run_id, "completed", summary)

    async def _council_findings(self, run_id, step_id, review_roles, objective,
                                artifact_refs, publish_bound):
        handles = [
            workflow.start_activity(
                "run_council_activity",
                {"run_id": run_id, "step_id": step_id, "role": role,
                 "objective": objective, "artifact_refs": artifact_refs,
                 "publish_bound": publish_bound},
                task_queue=TASK_QUEUE_AGENT,
                start_to_close_timeout=timedelta(minutes=3),
                heartbeat_timeout=timedelta(seconds=30),
                retry_policy=RetryPolicy(maximum_attempts=1),
                cancellation_type=workflow.ActivityCancellationType.WAIT_CANCELLATION_COMPLETED,
            )
            for role in review_roles
        ]
        return await _drain_council_handles(handles)

    async def _comment(self, run_id, event_key, body):
        await workflow.execute_activity(
            "append_tuff_comment_activity", args=[run_id, event_key, body],
            task_queue=TASK_QUEUE_CONTROL, start_to_close_timeout=timedelta(seconds=20),
        )

    async def _finalize(self, run_id, status, summary):
        try:
            return await workflow.execute_activity(
                "finalize_activity", args=[run_id, status, summary],
                task_queue=TASK_QUEUE_CONTROL, start_to_close_timeout=timedelta(seconds=20),
                schedule_to_close_timeout=timedelta(seconds=60),
                retry_policy=RetryPolicy(maximum_attempts=2),
            )
        except (ActivityError, TimeoutError) as error:
            raise _finalize_failure_error(error) from error
