"""Advance one opt-in Paperclip feature lane without merge or deploy authority."""

import argparse
import hashlib
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

from bootstrap import paperclip_maintain as maintain
from bootstrap import paperclip_review as review
from bootstrap.paperclip_client import DocumentNotFound, PaperclipClient, ProtocolError

ROLES = ("expert", "research", "prd", "design", "council", "plan", "build", "review")
DESIGNS = ("design", "design-correction")
APPROVALS = ("prd", *DESIGNS, "launch-packet")
MAX_PASSES = 2
SHA = re.compile(r"[0-9a-f]{40}")
TEMPLATES = Path(__file__).resolve().parents[1] / "compose" / "feature-delivery"
RESULT_MONITOR_PREFIX = "feature-result-"


class FeatureError(ValueError):
    """The feature stage has not established sufficient authority or evidence."""


def require(condition, reason):
    if not condition:
        raise FeatureError(reason)


def encoded(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def key_for(*parts):
    return "feature-v1-" + hashlib.sha256(encoded(parts).encode()).hexdigest()


def approval_request(target, director):
    require(target["key"] in APPROVALS, "Unknown feature approval")
    return {"kind": "request_confirmation", "idempotencyKey": key_for("approval", target),
            "resolverPolicy": "human_only", "continuationPolicy": "wake_assignee",
            "addresseeUserId": director, "title": "Director approval: " + target["key"],
            "payload": {"version": 1, "target": target, "supersedeOnUserComment": True,
                        "prompt": f"Director: approve {target['key']} revision {target['revisionNumber']}, "
                                  "or return it for revision?"}}


def _target(card):
    return (card.get("payload") or {}).get("target") or {}


def _is_card(card, target, director):
    return (card.get("issueId") == target["issueId"] and card.get("kind") == "request_confirmation"
            and card.get("idempotencyKey") == approval_request(target, director)["idempotencyKey"]
            and card.get("effectiveResolverPolicy") == "human_only"
            and card.get("continuationPolicy") == "wake_assignee"
            and card.get("addresseeUserId") == director and card.get("dismissedAt") is None
            and all(_target(card).get(field) == value for field, value in target.items()))


def approved(cards, target, director):
    for card in cards:
        if not _is_card(card, target, director):
            continue
        # A subsequent confirmation for this gate replaces the earlier decision.
        if any(other.get("kind") == "request_confirmation"
               and _target(other).get("key") == target["key"]
               and (other.get("createdAt", ""), other.get("id", ""))
               > (card.get("createdAt", ""), card.get("id", ""))
               for other in cards if other is not card):
            return False
        return (card.get("status") == "accepted" and card.get("resolvedByUserId") == director
                and card.get("resolvedByAgentId") is None
                and (card.get("result") or {}).get("outcome") == "accepted")
    return False


def dependencies_done(blockers, expected):
    return (len(blockers) == len(expected)
            and all(item.get("status") == "done" for item in blockers)
            and sorted(item["id"] for item in blockers) == sorted(expected))


def review_outcome(verdict, blockers, attempt):
    require(type(attempt) is int and 1 <= attempt <= MAX_PASSES, "Review pass limit")
    require(isinstance(blockers, list) and all(maintain._string(item) for item in blockers),
            "Invalid blocking findings")
    if verdict == "approved" and not blockers:
        return "advance"
    require(verdict == "changes_requested" and blockers, "Invalid review verdict")
    return "correct" if attempt < MAX_PASSES else "hold"


def code_review_outcome(result, current, reviewer, builder, reviewer_account, attempt):
    require(reviewer != builder and reviewer_account != current["authorId"],
            "Feature PR review must be independent")
    require(result.get("pr") == current, "Review is not for the current PR head and base")
    return review_outcome(result.get("verdict"), result.get("blockers"), attempt)


def require_executable(stage):
    if stage == "merge":
        raise FeatureError("Feature merge execution is disabled")
    if stage in ("launch", "verify", "handoff"):
        raise FeatureError("No verified feature merge receipt path in PR1")
    require(stage in ROLES, "Unknown feature stage")


class FeatureGitHub(maintain.GitHubCLI):
    def read_base(self, repo, ref):
        return self._rest("repos/{}/git/ref/heads/{}".format(repo, quote(ref, safe="")))

    def changed_files(self, repo, number):
        return self._pages(f"repos/{repo}/pulls/{number}/files")


class FeatureDelivery:
    def __init__(self, client, github, config, agent, task):
        self.client, self.github, self.config = client, github, config
        self.roles = config["roles"]
        self.company, self.project, self.root = (
            config[name] for name in ("companyId", "projectId", "featureIssueId"))
        self.director = config["directorUserId"]
        self.goal_revision = config["goalRevisionId"]
        self.scope = {name: config[name] for name in ("repository", "baseRef", "headRef", "paths")}
        require(all(map(maintain._string, (self.company, self.project, self.root, self.director, self.goal_revision)))
                and set(self.roles) == set(ROLES) and all(map(maintain._string, self.roles.values()))
                and self.roles["expert"] not in [self.roles[role] for role in ROLES[1:]]
                and self.roles["build"] != self.roles["review"]
                and all(type(config[name]) is int and config[name] > 0
                        for name in ("builderAccountId", "reviewerAccountId"))
                and config["builderAccountId"] != config["reviewerAccountId"]
                and maintain._repo(self.scope["repository"])
                and all(maintain._string(self.scope[field]) for field in ("baseRef", "headRef"))
                and self.scope["baseRef"] != self.scope["headRef"]
                and isinstance(self.scope["paths"], list) and self.scope["paths"]
                and all(isinstance(path, str) and re.fullmatch(r"[\w./-]+", path)
                        and not path.startswith("/") and not set(path.rstrip("/").split("/")) & {".", "..", ""}
                        for path in self.scope["paths"]), "Invalid feature scope or role configuration")
        self.agent, self.task = agent, task

    def _issue(self, task_id, role, parent):
        task = self.client.get_issue(task_id)
        require(task.get("id") == task_id and task.get("companyId") == self.company
                and task.get("projectId") == self.project and task.get("parentId") == parent
                and task.get("workMode") == "standard" and not task.get("assigneeUserId")
                and task.get("assigneeAgentId") == self.roles[role], "Feature task scope or assignee mismatch")
        return task

    def _owns(self, role, parent):
        require(self.agent == self.roles[role], "Feature stage owner required")
        context = self.client.resolve_context(self.company, self.agent, self.task)
        task = self._issue(self.task, role, parent)
        require(task.get("status") == "in_progress" and task.get("checkoutRunId") == context["runId"]
                and all(item.get("status") == "done" for item in task["blockedBy"]),
                "Task not checked out or has unresolved dependencies")
        return task

    def _revision(self, issue, key):
        doc = self.client.get_document(issue, key)
        rev = self.client.get_revision(issue, key, doc["latestRevisionId"])
        require(doc.get("companyId") == self.company and doc.get("issueId") == issue
                and rev.get("companyId") == self.company and rev.get("issueId") == issue
                and rev.get("documentId") == doc.get("id") and rev.get("key") == key
                and rev.get("id") == doc["latestRevisionId"] == rev.get("latestRevisionId")
                and rev.get("isLatest") is True and rev.get("body") == doc["body"],
                "Feature document revision mismatch")
        return doc, rev

    def _pin(self, issue, key):
        doc, _ = self._revision(issue, key)
        return self._doc_pin(doc)

    @staticmethod
    def _doc_pin(doc):
        require(maintain._string(doc.get("id")) and type(doc.get("latestRevisionNumber")) is int
                and doc["latestRevisionNumber"] > 0, "Missing document identity")
        return {"type": "issue_document", "issueId": doc["issueId"], "documentId": doc["id"], "key": doc["key"],
                "revisionId": doc["latestRevisionId"], "revisionNumber": doc["latestRevisionNumber"]}

    def _provenance(self, rev, agent, issue, allowed_status):
        run_id = rev.get("createdByRunId")
        require(maintain._string(run_id) and rev.get("createdByAgentId") == agent
                and rev.get("createdByUserId") is None, "Feature evidence writer mismatch")
        run = self.client.get_run(run_id)
        require(run.get("status") in allowed_status, "Feature evidence run did not finish successfully")
        review.validate_run(run, run_id, self.company, agent, issue, run["status"])
        return run["status"]

    def _current(self, targets):
        require(all(self._pin(pin["issueId"], pin["key"]) == pin for pin in targets),
                "Feature input changed; hold for requalification")

    def _goal(self):
        goal = self._pin(self.root, "goal")
        require(goal["revisionId"] == self.goal_revision, "Enrolled goal revision changed")
        return goal

    def _approved(self, target):
        self._current([target])
        cards = self.client.list_interactions(self.root)
        return (any(_is_card(card, target, self.director)
                    and card.get("createdByAgentId") == self.roles["expert"] for card in cards)
                and approved(cards, target, self.director))

    def _gate(self, target):
        if self._approved(target):
            return None
        request = approval_request(target, self.director)
        cards = self.client.list_interactions(self.root)
        old = [card for card in cards if card.get("idempotencyKey") == request["idempotencyKey"]]
        if old and old[0].get("status") != "pending":
            return {"status": "hold", "reason": "Director approval not accepted; retain decision"}
        self._root_ready()
        card = old[0] if old else self.client.create_interaction(self.root, request)
        return self._bind_gate(card, target)

    def _bind_gate(self, card, target):
        require(_is_card(card, target, self.director) and card.get("status") == "pending"
                and card.get("createdByAgentId") == self.roles["expert"], "Director approval card not verified")
        self._goal()
        self._current([target])
        self._owns("expert", None)
        task = self.client.update_issue(self.root, {"status": "in_review", "reviewInteractionId": card["id"]})
        require(task.get("status") == "in_review", "Director review posture not saved")
        return {"status": "in_review", "interactionId": card["id"]}

    def _root_ready(self):
        require(self.task == self.root, "Only the feature root may admit stages")
        task = self._owns("expert", None)
        require(not any(card.get("status") == "pending" for card in self.client.list_interactions(self.root)),
                "Feature root already has a pending human decision")
        return task

    def _check_inputs(self, stage, inputs):
        self._goal()
        self._current(inputs)
        for pin in inputs:
            if pin["issueId"] == self.root and (pin["key"] == "prd" or
                    pin["key"] in DESIGNS and stage not in ("council", "design")):
                require(self._approved(pin), "Feature approval no longer current")

    def _stage(self, stage, inputs, preceding=(), attempt=1, pr=None):
        require_executable(stage)
        self._root_ready()
        self._check_inputs(stage, inputs)
        plan = {"feature": self.root, "scope": self.scope, "stage": stage, "attempt": attempt,
                "inputs": inputs, "dependencies": list(preceding), "pr": pr}
        instructions = (TEMPLATES / (stage + ".md")).read_text(encoding="utf-8")
        # A slot does not get a second writer just because its input has moved.
        slot = key_for(self.root, stage, attempt)
        response = self.client.create_issue(self.company, {
            "projectId": self.project, "parentId": self.root, "assigneeAgentId": self.roles[stage],
            "status": "backlog", "title": f"Feature {stage} · {attempt} · {self.root}",
            "description": instructions, "initialPlan": encoded(plan), "idempotencyKey": slot,
            "blockedByIssueIds": list(preceding),
        })
        task = self._issue(response["id"], stage, self.root)
        doc, rev = self._revision(task["id"], "plan")
        self._provenance(rev, self.roles["expert"], self.root, ("running", "succeeded"))
        require(doc["latestRevisionNumber"] == 1 and doc["body"] == encoded(plan)
                and task.get("createdByAgentId") == self.roles["expert"]
                and dependencies_done(task["blockedBy"], preceding), "Feature plan or dependency readback mismatch")
        require(task["status"] in ("backlog", "todo", "in_progress", "done"), "Feature stage is held or cancelled")
        if task["status"] == "backlog":
            require(task["statusVersion"] == 0 and not self.client.list_interactions(task["id"]),
                    "Feature stage backlog is no longer an untouched reservation")
            self._check_inputs(stage, inputs)
            if pr:
                self._verify_pr(pr)
            self._root_ready()
            self.client.update_issue(task["id"], {"status": "todo", "expectedStatusVersion": task["statusVersion"]})
            task = self._issue(task["id"], stage, self.root)
            require(task["status"] in ("todo", "in_progress", "done")
                    and dependencies_done(task["blockedBy"], preceding), "Stage activation not verified")
        return task

    def _result(self, stage, inputs, preceding=(), attempt=1, pr=None):
        task = self._stage(stage, inputs, preceding, attempt, pr)
        if task["status"] != "done":
            return None, {"status": "waiting_for_child", "stage": stage, "issueId": task["id"]}
        doc, rev = self._revision(task["id"], "result")
        status = self._provenance(rev, self.roles[stage], task["id"], ("running", "succeeded"))
        wait = self._result_monitor(task["id"], rev["createdByRunId"], status == "running")
        if wait:
            return None, dict(wait, stage=stage, issueId=task["id"])
        result = json.loads(doc["body"], object_pairs_hook=maintain.unique_object)
        require(isinstance(result, dict) and result.get("inputs") == inputs, "Worker result input mismatch")
        return result, self._doc_pin(doc)

    def _result_monitor(self, child, run_id, running):
        task = self._root_ready()
        policy = task.get("executionPolicy")
        existing = (policy or {}).get("monitor")
        prior = (task.get("executionState") or {}).get("monitor")
        service = RESULT_MONITOR_PREFIX + key_for(child, run_id)

        def own(monitor):
            return (monitor.get("kind") == "external_service" and monitor.get("scheduledBy") == "assignee"
                    and re.fullmatch(RESULT_MONITOR_PREFIX + r"feature-v1-[0-9a-f]{64}",
                                     monitor.get("serviceName") or ""))

        if not running:
            if existing and own(existing) and existing["serviceName"] == service:
                updated = self.client.update_issue(self.root, {
                    "executionPolicy": dict(policy, monitor=None), "expectedExecutionPolicy": policy})
                require(not updated.get("monitorNextCheckAt")
                        and not (updated.get("executionPolicy") or {}).get("monitor"),
                        "Feature result monitor removal not acknowledged")
            return None

        require((not existing or (own(existing) and existing["serviceName"] == service))
                and (not prior or own(prior)) and (existing or not task.get("monitorNextCheckAt")),
                "Unrelated native monitor cannot be replaced")
        previous = existing or (prior if prior and prior["serviceName"] == service else None)
        now = datetime.now(timezone.utc)
        timeout = now + maintain.READBACK_TIMEOUT
        if previous:
            require(previous.get("maxAttempts") == maintain.READBACK_ATTEMPTS,
                    "Feature result monitor bounds changed")
            timeout = datetime.fromisoformat(previous["timeoutAt"].replace("Z", "+00:00"))
        next_time = now + maintain.READBACK_INTERVAL
        if (task.get("monitorAttemptCount", 0) >= maintain.READBACK_ATTEMPTS or now >= timeout
                or (not existing and (next_time >= timeout or (previous and prior["status"] != "triggered")))):
            return {"status": "hold", "reason": "Feature result recheck exhausted or cleared; preserve the hold"}

        def stamp(when):
            return when.isoformat(timespec="milliseconds").replace("+00:00", "Z")

        monitor = existing or {"kind": "external_service", "serviceName": service,
                               "scheduledBy": "assignee", "nextCheckAt": stamp(next_time),
                               "timeoutAt": stamp(timeout), "maxAttempts": maintain.READBACK_ATTEMPTS,
                               "notes": "Wait for the feature worker run to finish; rerun advance on wake."}
        if not existing:
            task = self.client.update_issue(self.root, {
                "executionPolicy": dict(policy or {}, monitor=monitor), "expectedExecutionPolicy": policy})
        saved = (task.get("executionPolicy") or {}).get("monitor") or {}
        scheduled = datetime.fromisoformat(monitor["nextCheckAt"].replace("Z", "+00:00"))
        require(task.get("id") == self.root and task.get("status") == "in_progress"
                and task.get("assigneeAgentId") == self.roles["expert"] and not task.get("assigneeUserId")
                and scheduled < timeout
                and task.get("monitorNextCheckAt") == monitor["nextCheckAt"]
                and all(saved.get(key) == value for key, value in monitor.items()),
                "Feature result monitor not acknowledged")
        return {"status": "waiting_for_result", "nextCheckAt": monitor["nextCheckAt"]}

    def _publish(self, key, result):
        body = result.get("body")
        require(maintain._string(body), "Missing feature document")
        try:
            self.client.get_document(self.root, key)
        except DocumentNotFound:
            self._root_ready()
            self.client.create_document(self.root, key, body)
        doc, rev = self._revision(self.root, key)
        self._provenance(rev, self.roles["expert"], self.root, ("running", "succeeded"))
        require(doc["body"] == body and doc["latestRevisionNumber"] == 1,
                "Feature document changed; hold for requalification")
        return self._doc_pin(doc)

    def _pr(self, build):
        number = build.get("number")
        require(type(number) is int and number > 0
                and all(isinstance(build.get(field), str) and SHA.fullmatch(build[field]) for field in ("head", "base"))
                and isinstance(build.get("checks"), list) and build["checks"]
                and all(maintain._string(check) for check in build["checks"]), "Missing build or test evidence")
        return {"repo": self.scope["repository"], "baseRef": self.scope["baseRef"], "number": number,
                "headRef": self.scope["headRef"], "head": build["head"], "base": build["base"],
                "authorId": self.config["builderAccountId"]}

    def _verify_pr(self, pinned):
        repo, ref, number = pinned["repo"], pinned["baseRef"], pinned["number"]
        require((repo, ref, pinned["headRef"]) == (
            self.scope["repository"], self.scope["baseRef"], self.scope["headRef"]),
                "No authorized feature PR reader")
        github = self.github if self.github is not None else FeatureGitHub()

        def matches(code, remote):
            return (code["number"] == number and code["base"]["repo"]["full_name"] == repo
                    and code["base"]["ref"] == ref and remote["ref"] == "refs/heads/" + ref
                    and remote["object"]["type"] == "commit" and code["user"]["id"] == pinned["authorId"]
                    and code["head"]["ref"] == pinned["headRef"] and code["head"]["repo"]["full_name"] == repo
                    and code["state"] == "open" and pinned["head"] == code["head"]["sha"]
                    and pinned["base"] == remote["object"]["sha"])

        code = github.read_pr(repo, number)
        require(matches(code, github.read_base(repo, ref)) and github.contains(repo, pinned["base"], pinned["head"]),
                "Feature PR is outside scope or no longer current")
        files = github.changed_files(repo, number)
        require(0 < len(files) == code["changed_files"] and all(
            any(path == allowed or allowed.endswith("/") and path.startswith(allowed)
                for allowed in self.scope["paths"])
            for item in files for path in [item["filename"], *([item["previous_filename"]]
                                                               if item.get("status") == "renamed" else [])]),
                "Feature PR contains out-of-scope files")
        require(matches(github.read_pr(repo, number), github.read_base(repo, ref)),
                "Feature PR changed during readback")
        return pinned

    def advance(self):
        require(self.task == self.root, "Only the feature root may admit stages")
        self._owns("expert", None)
        pending = [card for card in self.client.list_interactions(self.root) if card.get("status") == "pending"]
        if pending:
            target = _target(pending[0])
            require(len(pending) == 1 and target.get("issueId") == self.root
                    and target.get("key") in APPROVALS[:-1], "Feature root has an unrelated human decision")
            return self._bind_gate(pending[0], self._pin(self.root, target["key"]))
        goal = self._goal()
        research, inputs = self._result("research", [goal])
        if research is None:
            return inputs
        prd, receipt = self._result("prd", [goal, inputs], [inputs["issueId"]])
        if prd is None:
            return receipt
        prd_pin = self._publish("prd", prd)
        wait = self._gate(prd_pin)
        if wait:
            return wait
        return self._design(prd_pin, receipt)

    def _design(self, prd, author):
        inputs, previous = [prd], [author["issueId"]]
        for attempt in range(1, MAX_PASSES + 1):
            design, receipt = self._result("design", inputs, previous, attempt)
            if design is None:
                return receipt
            key = "design" if attempt == 1 else "design-correction"
            target = self._publish(key, design)
            verdict, council = self._result("council", [prd, target, receipt], [receipt["issueId"]], attempt)
            if verdict is None:
                return council
            require(isinstance(verdict.get("dissent"), list)
                    and all(maintain._string(item) for item in verdict["dissent"]), "Missing Council dissent record")
            outcome = review_outcome(verdict.get("verdict"), verdict.get("blockers"), attempt)
            if outcome == "advance":
                return self._after_design(prd, target, council)
            inputs, previous = [prd, target, council], [council["issueId"]]
        return {"status": "hold", "reason": "Council correction limit exhausted"}

    def _after_design(self, prd, target, council):
        wait = self._gate(target)
        if wait:
            return wait
        inputs = [prd, target, council]
        plan, receipt = self._result("plan", inputs, [council["issueId"]])
        if plan is None:
            return receipt
        require(maintain._string(plan.get("body")), "Missing single-PR implementation plan")
        inputs, previous, prior_pr = inputs + [receipt], [receipt["issueId"]], None
        for attempt in range(1, MAX_PASSES + 1):
            build, receipt = self._result("build", inputs, previous, attempt, prior_pr)
            if build is None:
                return receipt
            pr = self._pr(build)
            require(prior_pr is None or pr["number"] == prior_pr["number"], "Correction changed feature PR")
            verdict, reviewed = self._result("review", inputs + [receipt], [receipt["issueId"]], attempt, pr)
            if verdict is None:
                return reviewed
            outcome = code_review_outcome(verdict, pr, self.roles["review"], self.roles["build"],
                                          self.config["reviewerAccountId"], attempt)
            if outcome == "advance":
                self._verify_pr(pr)
                self._check_inputs("review", inputs + [receipt, reviewed])
                return {"status": "hold", "stage": "merge-readiness", "pr": pr,
                        "review": reviewed, "reason": "Feature merge execution is disabled"}
            inputs, previous, prior_pr = inputs + [receipt, reviewed], [reviewed["issueId"]], pr
        return {"status": "hold", "reason": "Code review correction limit exhausted"}

    def worker_plan(self, *, recording=False):
        doc, rev = self._revision(self.task, "plan")
        plan = json.loads(doc["body"], object_pairs_hook=maintain.unique_object)
        stage = plan["stage"]
        require_executable(stage)
        require(stage != "expert" and plan["feature"] == self.root and plan["scope"] == self.scope
                and type(plan["attempt"]) is int and 1 <= plan["attempt"] <= MAX_PASSES
                and doc["latestRevisionNumber"] == 1, "Worker plan outside feature scope")
        task = self._owns(stage, self.root)
        self._provenance(rev, self.roles["expert"], self.root, ("running", "succeeded"))
        require(dependencies_done(task["blockedBy"], plan["dependencies"]), "Worker dependencies changed")
        require(not self.client.list_interactions(self.task), "Worker task has a human interaction")
        self._check_inputs(stage, plan["inputs"])
        if plan["pr"] and (stage == "review" or not recording):
            self._verify_pr(plan["pr"])
        root = self._issue(self.root, "expert", None)
        require(root.get("status") == "in_progress" and all(item.get("status") == "done" for item in root["blockedBy"])
                and not any(card.get("status") == "pending" for card in self.client.list_interactions(self.root)),
                "Feature root is not active or has a human hold")
        return plan

    def record(self, result):
        plan = self.worker_plan(recording=True)
        require(isinstance(result, dict) and "inputs" not in result, "Invalid worker result")
        if plan["stage"] == "build":
            candidate = self._pr(result)
            require(plan["pr"] is None or candidate["number"] == plan["pr"]["number"],
                    "Correction changed feature PR")
            self._verify_pr(candidate)
        body = encoded(dict(result, inputs=plan["inputs"]))
        try:
            doc, rev = self._revision(self.task, "result")
        except DocumentNotFound:
            return self.client.create_document(self.task, "result", body)
        self._provenance(rev, self.agent, self.task, ("running", "succeeded"))
        require(doc["body"] == body, "Recorded worker result changed")
        return doc


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("advance", "begin", "record", "merge", "launch", "verify", "handoff"))
    parser.add_argument("--config", required=True)
    args = parser.parse_args()
    try:
        if args.action not in ("advance", "begin", "record"):
            require_executable(args.action)
        config = json.loads(Path(args.config).read_text(encoding="utf-8"), object_pairs_hook=maintain.unique_object)
        client = PaperclipClient(*(os.environ[name] for name in
                                   ("PAPERCLIP_API_URL", "PAPERCLIP_API_KEY", "PAPERCLIP_RUN_ID")))
        delivery = FeatureDelivery(client, None, config,
                                   os.environ["PAPERCLIP_AGENT_ID"], os.environ["PAPERCLIP_TASK_ID"])
        if args.action == "advance":
            output = delivery.advance()
        elif args.action == "begin":
            output = delivery.worker_plan()
        else:
            output = delivery.record(json.load(sys.stdin, object_pairs_hook=maintain.unique_object))
        print(json.dumps(output))
    except (ValueError, ProtocolError, KeyError, TypeError, OSError) as error:
        print(f"Feature stage held: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
