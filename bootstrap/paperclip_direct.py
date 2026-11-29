"""Read-only admission primitives for direct Paperclip PR workers."""

import hashlib
import json
import argparse
import os
from pathlib import Path
import shlex
import sys

try:
    from bootstrap import paperclip_maintain as maintain
    from bootstrap import paperclip_review as review
    from bootstrap.paperclip_client import DocumentNotFound, PaperclipClient, ProtocolError
except ModuleNotFoundError:
    import paperclip_maintain as maintain
    import paperclip_review as review
    from paperclip_client import DocumentNotFound, PaperclipClient, ProtocolError


class DirectError(ValueError):
    """Direct PR admission could not establish trustworthy evidence."""


def validate_configs(review_config, maintenance_config):
    try:
        review.validate_config(review_config)
        maintain.validate_config(maintenance_config)
    except (review.ReviewError, maintain.MaintenanceError) as error:
        raise DirectError(str(error)) from None
    if (any(review_config[field] != maintenance_config[field]
            for field in ("companyId", "projectId", "routineAgentId", "publisherAccountId"))
            or review_config["publisherLogin"].casefold() != maintenance_config["publisherLogin"].casefold()):
        raise DirectError("Direct workflow configurations do not share an authority")


def _review_pr(raw, repo, number):
    try:
        base, head, author = raw["base"], raw["head"], raw["user"]
        repository = base["repo"]
        assignees = [item["login"] for item in raw["assignees"]]
        pr = {"repo": repository["full_name"], "repoId": repository["id"], "number": raw["number"],
              "author": author["login"], "authorId": author["id"], "assignees": assignees,
              "draft": raw["draft"], "state": raw["state"], "head": head["sha"], "base": base["sha"],
              "headRef": head["ref"], "baseRef": base["ref"]}
        if (pr["repo"].casefold() != repo.casefold() or pr["number"] != number
                or type(pr["number"]) is not int or type(pr["repoId"]) is not int or pr["repoId"] < 1
                or type(pr["authorId"]) is not int or pr["authorId"] < 1
                or not all(isinstance(pr[field], str) and pr[field].strip()
                           for field in ("head", "base", "headRef", "baseRef"))):
            raise ValueError
        return pr
    except (KeyError, TypeError, AttributeError, ValueError):
        raise DirectError("Incomplete pull request metadata") from None


def review_candidate(github, config, repo, number, active_task=None):
    """Check new intake only; review history is not proof of an unknown send."""
    if active_task is not None:
        if not isinstance(active_task, str) or not active_task.strip():
            raise DirectError("Invalid active task identity")
        return None
    if not maintain._repo(repo) or type(number) is not int or number < 1:
        raise DirectError("Invalid pull request locator")
    try:
        review.validate_config(config)
        if config["repoFilter"] and repo.casefold() not in {name.casefold() for name in config["repoFilter"]}:
            return None
        review.validate_publisher_identity(github.identity(), config["publisherAccountId"], config["publisherLogin"])
        pr = _review_pr(github.read_pr(repo, number), repo, number)
        if not review.allowed_pr(config, pr):
            return None
        material = [config["companyId"], pr["repoId"], number, pr["head"], pr["base"],
                    pr["headRef"], pr["baseRef"], config["publisherAccountId"]]
        digest = hashlib.sha256(json.dumps(material, separators=(",", ":"), ensure_ascii=True).encode()).hexdigest()
        key = "direct1-" + digest[:56]
        history = github._pages("repos/{}/pulls/{}/reviews".format(repo, number))
        marker = "<!-- ralph-direct:" + key + " -->"
        if review.classify_reviews(history, config["publisherAccountId"], config["publisherLogin"],
                                   pr["head"], marker) is not None:
            return None
        current = _review_pr(github.read_pr(repo, number), repo, number)
        review.validate_pinned_pr(config, pr, current)
        return {"jobKey": key, "pr": current}
    except review.ReviewError as error:
        raise DirectError(str(error)) from None


def _encoded(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _slot(company, pr):
    digest = hashlib.sha256(_encoded([company, pr["repoId"], pr["number"]]).encode()).hexdigest()
    return "direct-slot-" + digest[:52]


class DirectReview:
    """Dispatch and publish one direct review using native task documents."""

    def __init__(self, client, github, config, config_path):
        review.validate_config(config)
        self.client, self.github, self.config = client, github, config
        self.config_path = os.path.abspath(config_path)
        agent = client.get_me()
        self.context = client.resolve_context(config["companyId"], agent["id"], os.environ.get("PAPERCLIP_TASK_ID"))
        review.validate_ledger_issue(client.get_issue(config["ledgerIssueId"]), config["companyId"],
                                     config["projectId"])
        self._authority()

    def _authority(self):
        context, config = self.context, self.config
        agent = self.client.get_me()
        task = self.client.get_issue(context["taskId"])
        if (agent.get("id") != context["agentId"] or agent.get("companyId") != config["companyId"]
                or task.get("id") != context["taskId"] or task.get("companyId") != config["companyId"]
                or task.get("projectId") != config["projectId"]
                or task.get("assigneeAgentId") != context["agentId"] or task.get("assigneeUserId") is not None
                or task.get("status") not in ("todo", "in_progress")):
            raise DirectError("Native task authority mismatch")
        try:
            review.validate_run(self.client.get_run(context["runId"]), context["runId"], config["companyId"],
                                context["agentId"], context["taskId"], "running")
        except review.ReviewError as error:
            raise DirectError(str(error)) from None
        if context["agentId"] == config["routineAgentId"] and (
                agent.get("adapterType") != "process" or (agent.get("runtimeConfig") or {}).get("aiConnection")):
            raise DirectError("Controller must be a code-only process")
        self.client.checkout_issue(context["taskId"], context["agentId"])
        return task

    def _document(self, issue, key, agent):
        doc = self.client.get_document(issue, key)
        rev = self.client.get_revision(issue, key, doc["latestRevisionId"])
        run = self.client.get_run(rev.get("createdByRunId"))
        binding = maintain._binding(run)
        source = self.client.get_issue(binding)
        if (rev.get("id") != doc["latestRevisionId"] or rev.get("issueId") != issue
                or rev.get("companyId") != self.config["companyId"] or rev.get("key") != key
                or rev.get("body") != doc["body"] or rev.get("isLatest") is not True
                or rev.get("latestRevisionId") != doc["latestRevisionId"]
                or rev.get("createdByAgentId") != agent or rev.get("createdByUserId") is not None
                or source.get("companyId") != self.config["companyId"]
                or source.get("projectId") != self.config["projectId"]
                or source.get("assigneeAgentId") != agent):
            raise DirectError("Native document provenance mismatch")
        try:
            review.validate_run(run, rev["createdByRunId"], self.config["companyId"], agent,
                                binding, run["status"])
            value = json.loads(doc["body"], object_pairs_hook=maintain.unique_object)
        except (review.ReviewError, ValueError, KeyError, TypeError):
            raise DirectError("Invalid native evidence") from None
        if not isinstance(value, dict):
            raise DirectError("Invalid native document")
        return doc, value, binding

    def _route(self, repo):
        override = next((value for name, value in self.config.get("repoOverrides", {}).items()
                         if name.casefold() == repo.casefold()), {})
        agent = override.get("reviewerAgentId", self.config["reviewerAgentId"])
        if agent == self.config["routineAgentId"]:
            raise DirectError("Reviewer cannot be controller")
        return agent

    def _plan(self, candidate):
        command = shlex.join([sys.executable, os.path.abspath(__file__), "begin", "--review-config", self.config_path])
        record = shlex.join([sys.executable, os.path.abspath(__file__), "record-result",
                             "--review-config", self.config_path])
        return {"kind": "direct-review", **candidate, "reviewerAgentId": self._route(candidate["pr"]["repo"]),
                "controllerId": self.config["routineAgentId"],
                "instructions": "Run `{}`. Review pinned code without running PR tests. "
                                "Write JSON to the returned result path with verdict APPROVE or COMMENT, "
                                "coverage, reviewedHead, reviewedBase, and findings (each has classification "
                                "blocking or non-blocking, path, line, evidence, correction), then run `{}`.".format(
                                    command, record)}

    def _task_plan(self, task, plan):
        if (not isinstance(task, dict) or not isinstance(task.get("id"), str) or not task["id"]
                or task.get("companyId") != self.config["companyId"]
                or task.get("projectId") != self.config["projectId"] or task.get("parentId") is not None
                or task.get("createdByAgentId") != self.config["routineAgentId"]
                or task.get("workMode") != "standard" or task.get("sourceTrust") is not None
                or task.get("assigneeAgentId") != plan["reviewerAgentId"]
                or task.get("assigneeUserId") is not None):
            raise DirectError("Reviewer task identity mismatch")
        _, saved, _ = self._document(task["id"], "plan", self.config["routineAgentId"])
        if saved != plan or plan != self._plan({"jobKey": plan["jobKey"], "pr": plan["pr"]}):
            raise DirectError("Reviewer plan mismatch")

    def _dispatch(self, repo, number):
        if self.config["repoFilter"] and repo.casefold() not in {
                name.casefold() for name in self.config["repoFilter"]}:
            return None
        initial = _review_pr(self.github.read_pr(repo, number), repo, number)
        slot = _slot(self.config["companyId"], initial)
        try:
            document, index, _ = self._document(self.config["ledgerIssueId"], slot, self.config["routineAgentId"])
        except DocumentNotFound:
            document, index = None, None
        if index is not None:
            if (set(index) != {"schema", "repoId", "number", "plan", "taskId"}
                    or index["schema"] != "direct-review-v1" or index["repoId"] != initial["repoId"]
                    or index["number"] != number or not isinstance(index["plan"], dict)):
                raise DirectError("Invalid direct index")
            if index["taskId"]:
                task = self.client.get_issue(index["taskId"])
                self._task_plan(task, index["plan"])
                if task.get("status") == "backlog":
                    task = self.client.update_issue(task["id"], {"status": "todo"})
                    if task.get("status") != "todo":
                        raise DirectError("Task activation unknown")
                    return task["id"]
                if task.get("status") != "done":
                    return None
            else:
                return self._create(slot, document, index)
        candidate = review_candidate(self.github, self.config, repo, number)
        if candidate is None:
            return None
        plan = self._plan(candidate)
        index = {"schema": "direct-review-v1", "repoId": initial["repoId"], "number": number,
                 "plan": plan, "taskId": None}
        self._authority()
        if document is None:
            document = self.client.create_document(self.config["ledgerIssueId"], slot, _encoded(index))
        else:
            document = self.client.update_document(self.config["ledgerIssueId"], slot, _encoded(index),
                                                   document["latestRevisionId"])
        return self._create(slot, document, index)

    def _create(self, slot, document, index):
        plan = index["plan"]
        pr = plan["pr"]
        self._authority()
        task = self.client.create_issue(self.config["companyId"], {
            "projectId": self.config["projectId"], "parentId": None, "assigneeAgentId": plan["reviewerAgentId"],
            "status": "backlog", "title": "Review {}#{}".format(pr["repo"], pr["number"]),
            "description": plan["instructions"], "initialPlan": _encoded(plan), "idempotencyKey": plan["jobKey"],
        })
        self._task_plan(task, plan)
        index["taskId"] = task["id"]
        self.client.update_document(self.config["ledgerIssueId"], slot, _encoded(index),
                                    document["latestRevisionId"])
        task = self.client.update_issue(task["id"], {"status": "todo"})
        if task.get("status") != "todo":
            raise DirectError("Task activation unknown")
        return task["id"]

    def poll(self, target=None):
        if self.context["agentId"] != self.config["routineAgentId"]:
            raise DirectError("Only controller may poll")
        tasks, errors = [], []
        try:
            try:
                if target is None:
                    refs = set()
                    for author in self.config["authors"]:
                        refs.update(self.github.open_pr_refs(author))
                else:
                    repo, separator, number = target.rpartition("#")
                    if not separator or not maintain._repo(repo) or not number.isascii() or not number.isdecimal():
                        raise DirectError("Invalid target")
                    refs = {(repo, int(number))}
            except (DirectError, maintain.MaintenanceError, ProtocolError, review.ReviewError):
                refs = set()
                errors.append({"error": "discovery unavailable"})
            for repo, number in sorted(refs):
                try:
                    task = self._dispatch(repo, number)
                    if task:
                        tasks.append(task)
                except (DirectError, maintain.MaintenanceError, ProtocolError, review.ReviewError, KeyError, TypeError):
                    errors.append({"repo": repo, "number": number})
        finally:
            self._authority()
            completed = self.client.update_issue(self.context["taskId"], {"status": "done"})
            if completed.get("id") != self.context["taskId"] or completed.get("status") != "done":
                raise DirectError("Scan completion outcome unknown")
        return {"status": "partial" if errors else "complete", "tasks": tasks, "errors": errors}

    def _worker_plan(self):
        task = self._authority()
        _, plan, _ = self._document(task["id"], "plan", self.config["routineAgentId"])
        self._task_plan(task, plan)
        if self.context["agentId"] != plan["reviewerAgentId"]:
            raise DirectError("Wrong reviewer")
        return plan

    def _fresh(self, plan):
        review.validate_publisher_identity(self.github.identity(), self.config["publisherAccountId"],
                                           self.config["publisherLogin"])
        pr = plan["pr"]
        current = _review_pr(self.github.read_pr(pr["repo"], pr["number"]), pr["repo"], pr["number"])
        review.validate_pinned_pr(self.config, pr, current)
        return current

    def begin(self):
        plan = self._worker_plan()
        self._fresh(plan)
        folder = Path.cwd() / ".ralph" / plan["jobKey"]
        if not folder.resolve().is_relative_to(Path.cwd().resolve()):
            raise DirectError("Result path leaves assigned workspace")
        folder.mkdir(parents=True, exist_ok=True)
        if not folder.resolve().is_relative_to(Path.cwd().resolve()):
            raise DirectError("Result path leaves assigned workspace")
        return {"status": "ready", "pr": plan["pr"], "resultPath": str(folder / "result.json")}

    def _receipt(self, plan, payload):
        pr = plan["pr"]
        expected = "APPROVED" if payload["event"] == "APPROVE" else "COMMENTED"
        matches = []
        for item in self.github._pages("repos/{}/pulls/{}/reviews".format(pr["repo"], pr["number"])):
            if (not isinstance(item, dict) or not isinstance(item.get("user"), dict)
                    or not isinstance(item.get("state"), str)):
                raise DirectError("Incomplete review history")
            user = item["user"]
            if (item["state"].upper() == expected and item.get("commit_id") == pr["head"]
                    and item.get("body") == payload["body"] and user.get("id") == self.config["publisherAccountId"]
                    and isinstance(user.get("login"), str)
                    and user["login"].casefold() == self.config["publisherLogin"].casefold()
                    and type(item.get("id")) is int and item["id"] > 0):
                matches.append(item["id"])
        if len(matches) > 1:
            raise DirectError("Ambiguous review receipt")
        return matches[0] if matches else None

    def record_result(self, result):
        plan = self._worker_plan()
        current = self._fresh(plan)
        event, summary = review.render_summary(result, current, self.config["publisherLogin"],
                                               self.config["publisherAccountId"])
        payload = {"commit_id": current["head"], "event": event,
                   "body": summary + "\n\n<!-- ralph-direct:" + plan["jobKey"] + " -->"}
        intent = {"jobKey": plan["jobKey"], "payload": payload}
        task = self.context["taskId"]
        try:
            _, saved_result, binding = self._document(task, "direct-result", self.context["agentId"])
            if binding != task or saved_result != result:
                raise DirectError("Result mismatch")
        except DocumentNotFound:
            self.client.create_document(task, "direct-result", _encoded(result))
            _, saved_result, binding = self._document(task, "direct-result", self.context["agentId"])
            if binding != task or saved_result != result:
                raise DirectError("Result provenance mismatch")
        try:
            _, saved, binding = self._document(task, "direct-intent", self.context["agentId"])
            if binding != task or saved != intent:
                raise DirectError("Intent mismatch")
            existing = True
        except DocumentNotFound:
            existing = False
        if not existing:
            history = self.github._pages("repos/{}/pulls/{}/reviews".format(current["repo"], current["number"]))
            if review.classify_reviews(history, self.config["publisherAccountId"], self.config["publisherLogin"],
                                       current["head"], "<!-- ralph-direct:" + plan["jobKey"] + " -->") is not None:
                return {"status": "conflict"}
            self.client.create_document(task, "direct-intent", _encoded(intent))
            self._worker_plan()
            self._fresh(plan)
            history = self.github._pages("repos/{}/pulls/{}/reviews".format(current["repo"], current["number"]))
            if review.classify_reviews(history, self.config["publisherAccountId"], self.config["publisherLogin"],
                                       current["head"], "<!-- ralph-direct:" + plan["jobKey"] + " -->") is not None:
                return {"status": "submission_unknown"}
            self._worker_plan()
            self._fresh(plan)
            try:
                self.github._call(["repos/{}/pulls/{}/reviews".format(current["repo"], current["number"]),
                                   "--method", "POST", "--input", "-"], payload)
            except (maintain.MaintenanceError, ProtocolError):
                pass
        receipt = self._receipt(plan, payload)
        if receipt is None:
            return {"status": "submission_unknown"}
        self._worker_plan()
        self._fresh(plan)
        completed = self.client.update_issue(task, {"status": "done"})
        if completed.get("id") != task or completed.get("status") != "done":
            raise DirectError("Task completion outcome unknown")
        return {"status": "submitted", "reviewId": receipt}


def main(argv=None):
    parser = argparse.ArgumentParser(description="Direct assigned PR review.")
    parser.add_argument("command", choices=("poll", "begin", "record-result"))
    parser.add_argument("--review-config", required=True)
    parser.add_argument("--flow", choices=("review",))
    parser.add_argument("--target")
    args = parser.parse_args(argv)
    try:
        if (args.command == "poll" and args.flow != "review") or (args.command != "poll" and (args.flow or args.target)):
            raise DirectError("Arguments do not match command")
        with open(args.review_config, encoding="utf-8") as source:
            config = json.load(source, object_pairs_hook=maintain.unique_object)
        client = PaperclipClient(os.environ["PAPERCLIP_API_URL"], os.environ["PAPERCLIP_API_KEY"],
                                 os.environ["PAPERCLIP_RUN_ID"])
        workflow = DirectReview(client, maintain.GitHubCLI(), config, args.review_config)
        if args.command == "poll":
            output = workflow.poll(args.target)
        elif args.command == "begin":
            output = workflow.begin()
        else:
            path = Path(workflow.begin()["resultPath"])
            if not path.resolve().is_relative_to(Path.cwd().resolve()):
                raise DirectError("Result path leaves assigned workspace")
            with path.open(encoding="utf-8") as source:
                result = json.load(source, object_pairs_hook=maintain.unique_object)
            output = workflow.record_result(result)
        print(json.dumps(output, indent=2))
        return 0 if output["status"] in ("complete", "ready", "submitted") else 2
    except (OSError, ValueError, KeyError, TypeError, ProtocolError, review.ReviewError, maintain.MaintenanceError):
        print("Direct review refused; preserve native evidence", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
