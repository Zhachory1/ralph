"""Exercise fail-closed review policy and native provenance."""

import json
import io
import hashlib
import shlex
from contextlib import redirect_stdout
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from bootstrap.paperclip_client import DocumentNotFound, PaperclipClient, PermissionDenied, ProtocolError
from bootstrap.paperclip_review import (
    ReviewError, allowed_pr, publication_key, validate_config, validate_ledger_issue,
    validate_publisher_identity, validate_result_revision, validate_run,
)

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "compose" / "pr-review.example.json"


class NativeFake:
    def __init__(self):
        self.tasks = {"tick": {"id": "tick", "companyId": "company", "projectId": "project",
                               "parentId": None, "assigneeAgentId": "routine", "status": "in_progress",
                               "responsibleUserId": "operator"},
                      "ledger": {"id": "ledger", "companyId": "company", "projectId": "project",
                                 "assigneeAgentId": None, "assigneeUserId": None}}
        self.documents = {}
        self.issue_keys = {}
        self.runs = {}
        self.reviews = []
        self.calls = []
        self.invocations = []
        self.head = "h"
        self.base = "b"
        self.assignees = ["publisher"]
        self.lose_post = False
        self.lose_reservation = False
        self.adapter_type = "process"
        self.runtime_config = {}
        self.gateway_opens = 0

    def actor(self, task, agent, run):
        self.task, self.agent, self.run = task, agent, run
        self._headers = {"X-Paperclip-Run-Id": run}
        self.runs[run] = {"id": run, "companyId": "company", "agentId": agent,
                          "issueId": task, "status": "running"}

    def get_me(self):
        return {"id": self.agent, "companyId": "company", "adapterType": self.adapter_type,
                "runtimeConfig": self.runtime_config}

    def get_issue(self, task):
        return self.tasks[task].copy()

    def get_run(self, run):
        return self.runs[run].copy()

    resolve_context = PaperclipClient.resolve_context

    def open_gateway(self, task, project):
        self.gateway_opens += 1

    def tool_name(self, connection, name):
        return name

    def call_tool(self, connection, name, parameters, idempotency_key, *, decode_result=True):
        self.calls.append((name, parameters, idempotency_key))
        if name == "get_me":
            return "read", {"id": 9, "login": "publisher"}
        if name == "search_pull_requests":
            return "read", {"total_count": 1, "incomplete_results": False,
                            "items": [{"number": 7, "html_url": "https://github.com/o/r/pull/7"}]}
        if name == "search_repositories":
            return "read", {"total_count": 1, "incomplete_results": False,
                            "items": [{"id": 5, "full_name": "o/r"}]}
        if name == "pull_request_read" and parameters["method"] == "get":
            return "read", {"number": 7, "state": "open", "draft": False,
                            "user": {"login": "author"}, "assignees": self.assignees,
                            "head": {"sha": self.head, "ref": "feature"},
                            "base": {"sha": self.base, "ref": "main"}}
        if name == "pull_request_read" and parameters["method"] == "get_reviews":
            return "read", list(self.reviews)
        if name == "pull_request_review_write":
            if decode_result:
                raise AssertionError("Publisher must request only the native receipt")
            previous = next((inv for inv in self.invocations
                             if inv["idempotencyKey"] == idempotency_key), None)
            if previous:
                return previous["id"], None
            self.invocations.append({"id": "inv", "companyId": "company",
                                     "idempotencyKey": idempotency_key, "agentId": self.agent,
                                     "issueId": self.task, "runId": self.run,
                                     "connectionId": connection, "toolName": name,
                                     "status": "succeeded", "startedAt": "now"})
            self.reviews.append({"id": 31, "state": "APPROVED" if parameters["event"] == "APPROVE"
                                 else "COMMENTED", "user": {"id": 9, "login": "publisher"},
                                 "commit_id": parameters["commitID"], "body": parameters["body"]})
            if self.lose_post:
                raise ProtocolError("outcome unknown")
            return "inv", None
        raise AssertionError(name)

    def get_decisions(self, company, run):
        return {"runId": run, "decisions": [{"invocation": inv} for inv in self.invocations]}

    def get_document(self, task, key):
        if (task, key) not in self.documents:
            raise DocumentNotFound("missing")
        return self.documents[task, key].copy()

    def get_revision(self, task, key, revision):
        doc = self.documents[task, key]
        return {"id": revision, "issueId": task, "key": key, "companyId": "company",
                "isLatest": revision == doc["latestRevisionId"], "latestRevisionId": doc["latestRevisionId"],
                "createdByAgentId": doc["agent"], "createdByUserId": None,
                "createdByRunId": doc["run"], "body": doc["body"]}

    def create_document(self, task, key, body):
        if (task, key) in self.documents:
            raise ProtocolError("conflict")
        doc = {"key": key, "body": body, "latestRevisionId": "rev-" + str(len(self.documents)),
               "agent": self.agent, "run": self.run}
        self.documents[task, key] = doc
        if self.lose_reservation and key.startswith("send-"):
            raise ProtocolError("lost acknowledgement")
        return doc.copy()

    def update_document(self, task, key, body, revision):
        doc = self.documents[task, key]
        if doc["latestRevisionId"] != revision:
            raise ProtocolError("conflict")
        doc.update(body=body, latestRevisionId=revision + "-next", agent=self.agent, run=self.run)
        return doc.copy()

    def create_issue(self, company, body):
        key = body.get("idempotencyKey")
        if key in self.issue_keys:
            return self.tasks[self.issue_keys[key]].copy()
        task = "task-" + str(len(self.tasks))
        self.tasks[task] = {"id": task, "companyId": company, "projectId": body["projectId"],
                            "parentId": body["parentId"], "assigneeAgentId": body["assigneeAgentId"],
                            "status": body.get("status", "todo"), "assigneeUserId": body.get("assigneeUserId"),
                            "blockedByIssueIds": []}
        self.create_document(task, "plan", body["initialPlan"])
        if key:
            self.issue_keys[key] = task
        return self.tasks[task].copy()

    def update_issue(self, task, body):
        self.tasks[task].update(body)
        return self.tasks[task].copy()


def enable_two_prs(client):
    call = client.call_tool
    def two_prs(connection, name, params, key):
        if name == "search_pull_requests":
            return "read", {"total_count": 2, "incomplete_results": False, "items": [
                {"number": 7, "html_url": "https://github.com/o/r/pull/7"},
                {"number": 8, "html_url": "https://github.com/o/r/pull/8"}]}
        invocation, value = call(connection, name, params, key)
        if name == "pull_request_read" and params["method"] == "get" and params["pullNumber"] == 8:
            value = dict(value, number=8)
        return invocation, value
    client.call_tool = two_prs


class WorkflowTest(unittest.TestCase):
    def setUp(self):
        self.config = {"companyId": "company", "projectId": "project", "routineAgentId": "routine",
                       "expertAgentId": "expert", "reviewerAgentId": "reviewer",
                       "gatewayConnectionId": "connection", "ledgerIssueId": "ledger",
                       "assignmentLogin": "publisher", "publisherLogin": "publisher",
                       "publisherAccountId": 9, "authors": ["author"], "repoFilter": [],
                       "reviewHistoryUnfiltered": True}
        self.client = NativeFake()

    def workflow(self, task, agent, run):
        from bootstrap.paperclip_review import ReviewWorkflow
        self.client.actor(task, agent, run)
        return ReviewWorkflow(self.client, self.config, {
            "companyId": "company", "agentId": agent, "runId": run, "taskId": task,
        }, "/private/config.json")

    def prepared(self):
        expert = self.workflow("tick", "routine", "tick-run").discover()[0]
        self.client.runs["tick-run"]["status"] = "succeeded"
        review = self.workflow(expert, "expert", "delegate-run").delegate()
        self.client.runs["delegate-run"]["status"] = "succeeded"
        reviewer = self.workflow(review, "reviewer", "review-run")
        reviewer.preflight()
        reviewer.record_result({"verdict": "APPROVE", "coverage": "diff", "reviewedHead": "h", "reviewedBase": "b",
                                "findings": [], "checks": [{"command": "test", "outcome": "passed"}]})
        self.client.tasks[review]["status"] = "done"
        self.client.runs["review-run"]["status"] = "succeeded"
        return expert

    def test_discovery_refuses_nonprocess_or_ai_actor_before_gateway(self):
        for adapter, runtime in (("claude_local", {}), ("process", {"aiConnection": "model"})):
            with self.subTest(adapter=adapter, runtime=runtime):
                self.client.adapter_type, self.client.runtime_config = adapter, runtime
                with self.assertRaises(ReviewError):
                    self.workflow("tick", "routine", "tick-run")
                self.assertEqual(self.client.gateway_opens, 0)
                self.assertEqual(len(self.client.tasks), 2)

    def test_discovery_closes_owned_scan_on_complete(self):
        outcome = self.workflow("tick", "routine", "tick-run").discover()
        self.assertEqual(len(outcome), 1)
        self.assertEqual(self.client.tasks["tick"]["status"], "done")

    def test_discovery_closes_owned_scan_on_gateway_identity_and_search_errors(self):
        for failure in ("gateway", "identity", "search"):
            with self.subTest(failure=failure):
                self.setUp()
                worker = self.workflow("tick", "routine", "tick-run")
                call = self.client.call_tool
                if failure == "gateway":
                    self.client.open_gateway = lambda *args: (_ for _ in ()).throw(ProtocolError("unavailable"))
                else:
                    def fail(connection, name, params, key):
                        if name == ("get_me" if failure == "identity" else "search_pull_requests"):
                            raise ProtocolError("unavailable")
                        return call(connection, name, params, key)
                    self.client.call_tool = fail
                outcome = worker.discover()
                self.assertEqual(outcome["status"], "partial")
                self.assertEqual(self.client.tasks["tick"]["status"], "done")
                self.assertEqual(len(self.client.tasks), 2)

    def test_discovery_checks_completion_acknowledgement(self):
        worker = self.workflow("tick", "routine", "tick-run")
        self.client.update_issue = lambda *args: {"id": "tick", "status": "in_progress"}
        with self.assertRaises(ReviewError):
            worker.discover()

    def test_discovery_does_not_complete_a_scan_held_or_reassigned_during_search(self):
        for change in ("blocked", "cancelled", "reassigned"):
            with self.subTest(change=change):
                self.setUp()
                worker = self.workflow("tick", "routine", "tick-run")
                call = self.client.call_tool

                def changed(connection, name, params, key):
                    if name == "search_pull_requests":
                        field = "assigneeAgentId" if change == "reassigned" else "status"
                        self.client.tasks["tick"][field] = "other" if change == "reassigned" else change
                        return "read", {"total_count": 0, "incomplete_results": False, "items": []}
                    return call(connection, name, params, key)

                self.client.call_tool = changed
                with patch.object(self.client, "update_issue", wraps=self.client.update_issue) as update:
                    with self.assertRaises(ReviewError):
                        worker.discover()
                update.assert_not_called()

    def test_discovery_rechecks_process_actor_before_gateway(self):
        worker = self.workflow("tick", "routine", "tick-run")
        self.client.runtime_config = {"aiConnection": "model"}
        with self.assertRaises(ReviewError):
            worker.discover()
        self.assertEqual(self.client.gateway_opens, 0)

    def test_partial_gateway_failure_closes_scan_and_cli_exits_two(self):
        from bootstrap.paperclip_review import main
        self.client.actor("tick", "routine", "tick-run")
        self.client.open_gateway = lambda *args: (_ for _ in ()).throw(ProtocolError("unavailable"))
        env = {"PAPERCLIP_COMPANY_ID": "company", "PAPERCLIP_AGENT_ID": "routine",
               "PAPERCLIP_RUN_ID": "tick-run", "PAPERCLIP_TASK_ID": "tick",
               "PAPERCLIP_API_URL": "https://example.invalid", "PAPERCLIP_API_KEY": "placeholder"}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            path.write_text(json.dumps(self.config))
            out = io.StringIO()
            with patch.dict(os.environ, env, clear=True), patch(
                    "bootstrap.paperclip_review.PaperclipClient", return_value=self.client), redirect_stdout(out):
                code = main(["discover", "--config", str(path)])
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(out.getvalue())["status"], "partial")
        self.assertEqual(json.loads(out.getvalue())["blocked"][0]["error"], "unavailable")
        self.assertEqual(self.client.tasks["tick"]["status"], "done")
        self.assertEqual(len(self.client.tasks), 2)

    def test_quiet_handoff_preserves_history_and_new_head_dispatches(self):
        from bootstrap.paperclip_review import _document_key
        old = self.workflow("tick", "routine", "old-run").discover()[0]
        plan = json.loads(self.client.get_document(old, "plan")["body"])
        self.client.create_document("ledger", _document_key("send", plan["key"]), "{}")
        self.client.tasks[old]["status"] = "done"
        self.client.tasks["tick"]["assigneeAgentId"] = "checker"
        self.config["routineAgentId"] = "checker"
        get_document = self.client.get_document
        def no_old_plan(task, key):
            if task == old and key == "plan":
                raise AssertionError("historical plan must not be read")
            return get_document(task, key)
        self.client.get_document = no_old_plan
        self.assertEqual(self.workflow("tick", "checker", "new-run").discover(), [])
        self.assertEqual(len(self.client.tasks), 3)
        self.client.head = "new-head"
        self.assertEqual(len(self.workflow("tick", "checker", "next-run").discover()), 1)
        self.assertEqual(len(self.client.tasks), 4)

    def test_handoff_without_old_send_or_review_fails_closed(self):
        old = self.workflow("tick", "routine", "old-run").discover()[0]
        self.client.tasks[old]["status"] = "done"
        self.client.tasks["tick"]["assigneeAgentId"] = "checker"
        self.config["routineAgentId"] = "checker"
        outcome = self.workflow("tick", "checker", "new-run").discover()
        self.assertEqual(outcome["status"], "partial")
        self.assertEqual(outcome["dispatched"], [])
        self.assertEqual(len(self.client.tasks), 3)

    def test_routine_renders_process_adapter(self):
        from bootstrap.paperclip_review import routine_requests
        checker = routine_requests(self.config, "/private/config.json")["checker"]
        self.assertEqual(checker["method"], "PATCH")
        self.assertEqual(checker["path"], "/api/agents/routine")
        self.assertEqual(checker["body"], {
            "adapterType": "process", "runner": "legacy", "runtimeConfig": {},
            "adapterConfig": {"command": sys.executable,
                              "args": [str(ROOT / "bootstrap" / "paperclip_review.py"),
                                       "discover", "--config", "/private/config.json"],
                              "cwd": str(ROOT), "timeoutSec": 180}})

    def test_discover_delegate_and_publish_one_submitted_summary(self):
        expert = self.prepared()
        self.client.get_decisions = lambda *args: (_ for _ in ()).throw(PermissionDenied("denied"))
        result = self.workflow(expert, "expert", "publish-run").publish()
        self.assertEqual(result["status"], "submitted")
        writes = [call for call in self.client.calls if call[0] == "pull_request_review_write"]
        self.assertEqual(len(writes), 1)
        self.assertEqual(writes[0][1]["method"], "create")
        self.assertEqual(writes[0][1]["event"], "APPROVE")
        self.assertEqual(writes[0][1]["commitID"], "h")
        self.assertIn("#pullrequestreview-31", result["url"])
        self.assertEqual(self.workflow(expert, "expert", "restart-run").publish()["status"], "submitted")
        self.assertEqual(len([call for call in self.client.calls if call[0] == "pull_request_review_write"]), 1)

    def test_pending_native_dispatch_retries_same_key_across_runs(self):
        expert = self.prepared()
        call = self.client.call_tool
        def pending(connection, name, parameters, key, **kwargs):
            if name == "pull_request_review_write":
                self.client.calls.append((name, parameters, key))
                self.client.invocations.append({"id": "pending", "idempotencyKey": key})
                raise ProtocolError("lost acknowledgement")
            return call(connection, name, parameters, key, **kwargs)
        self.client.call_tool = pending
        self.assertEqual(self.workflow(expert, "expert", "first-run").publish()["status"], "submission_unknown")
        self.client.call_tool = call
        self.assertEqual(self.workflow(expert, "expert", "second-run").publish()["status"], "submission_unknown")
        writes = [c for c in self.client.calls if c[0] == "pull_request_review_write"]
        self.assertEqual(len(writes), 2)
        self.assertEqual(writes[0][1:], writes[1][1:])
        self.assertEqual(len(self.client.invocations), 1)
        self.assertEqual(self.client.reviews, [])

    def test_legacy_lf_intent_reuses_original_without_rewriting(self):
        expert = self.prepared()
        self.client.lose_reservation = True
        self.assertEqual(self.workflow(expert, "expert", "first-run").publish()["status"], "submission_unknown")
        doc = next(doc for (task, key), doc in self.client.documents.items() if key.startswith("send-"))
        doc["body"] = doc["body"].replace("\\n", "\n")
        original = doc.copy()
        self.client.lose_reservation = False
        self.assertEqual(self.workflow(expert, "expert", "second-run").publish()["status"], "submitted")
        self.assertEqual(doc, original)
        self.assertEqual(len(self.client.reviews), 1)
        self.assertEqual(len(self.client.invocations), 1)

    def test_lost_ack_with_delayed_readback_replays_same_key_across_runs(self):
        expert = self.prepared()
        call = self.client.call_tool
        hidden = []
        def delayed(connection, name, parameters, key, **kwargs):
            if name == "pull_request_review_write" and not self.client.invocations:
                self.client.lose_post = True
                try:
                    return call(connection, name, parameters, key, **kwargs)
                finally:
                    hidden.extend(self.client.reviews)
                    self.client.reviews.clear()
                    self.client.lose_post = False
            if name == "pull_request_review_write":
                response = call(connection, name, parameters, key, **kwargs)
                self.client.reviews.extend(hidden)
                return response
            return call(connection, name, parameters, key, **kwargs)
        self.client.call_tool = delayed
        self.assertEqual(self.workflow(expert, "expert", "first-run").publish()["status"], "submission_unknown")
        self.assertEqual(self.workflow(expert, "expert", "second-run").publish()["status"], "submitted")
        writes = [c for c in self.client.calls if c[0] == "pull_request_review_write"]
        self.assertEqual(len(writes), 2)
        self.assertEqual(writes[0][1:], writes[1][1:])
        self.assertEqual(len(self.client.invocations), 1)
        self.assertEqual(len(self.client.reviews), 1)
        receipt = next(doc for (task, key), doc in self.client.documents.items() if key.startswith("receipt-"))
        self.assertEqual(receipt["run"], "second-run")
        send = next(doc for (task, key), doc in self.client.documents.items() if key.startswith("send-"))
        self.assertEqual(json.loads(send["body"])["ownerRunId"], "first-run")

    def test_mismatched_remote_review_never_proves_submission(self):
        for field in ("body", "account", "head", "state", "malformed"):
            with self.subTest(field=field):
                self.setUp()
                expert = self.prepared()
                call = self.client.call_tool
                def change(connection, name, params, key, **kwargs):
                    response = call(connection, name, params, key, **kwargs)
                    if name == "pull_request_review_write":
                        review = self.client.reviews[0]
                        if field == "body":
                            review["body"] += "different"
                        elif field == "account":
                            review["user"]["id"] = 10
                        elif field == "head":
                            review["commit_id"] = "other"
                        elif field == "state":
                            review["state"] = "COMMENTED"
                        else:
                            review["user"] = None
                    return response
                self.client.call_tool = change
                self.assertNotEqual(self.workflow(expert, "expert", "publish-run").publish()["status"], "submitted")
                self.assertFalse([key for task, key in self.client.documents if key.startswith("receipt-")])

    def test_legacy_lf_digest_mismatch_never_dispatches(self):
        expert = self.prepared()
        self.client.lose_reservation = True
        self.workflow(expert, "expert", "first-run").publish()
        doc = next(doc for (task, key), doc in self.client.documents.items() if key.startswith("send-"))
        doc["body"] = doc["body"].replace("\\n", "\n").replace("Coverage: diff", "Coverage: changed")
        original = doc.copy()
        self.assertEqual(self.workflow(expert, "expert", "second-run").publish()["status"], "submission_unknown")
        self.assertEqual(doc, original)
        self.assertEqual(self.client.invocations, [])

    def test_legacy_lf_receipt_after_result_changes_does_not_resend(self):
        expert = self.prepared()
        self.assertEqual(self.workflow(expert, "expert", "first-run").publish()["status"], "submitted")
        send = next(doc for (task, key), doc in self.client.documents.items() if key.startswith("send-"))
        send["body"] = send["body"].replace("\\n", "\n")
        result = next(doc for (task, key), doc in self.client.documents.items() if key == "review-result")
        result["latestRevisionId"] += "-changed"
        self.assertEqual(self.workflow(expert, "expert", "second-run").publish()["status"], "submitted_stale")
        self.assertEqual(len(self.client.invocations), 1)

    def test_saved_intent_retry_checks_result_and_pending_conflict(self):
        for change in ("revision", "payload", "pending"):
            with self.subTest(change=change):
                self.setUp()
                expert = self.prepared()
                self.client.lose_reservation = True
                self.workflow(expert, "expert", "first-run").publish()
                if change == "pending":
                    self.client.reviews.append({"id": 32, "state": "PENDING",
                                                "user": {"id": 9, "login": "publisher"},
                                                "commit_id": "h", "body": "pending"})
                else:
                    doc = next(doc for (task, key), doc in self.client.documents.items()
                               if key == "review-result")
                    if change == "revision":
                        doc["latestRevisionId"] += "-changed"
                    else:
                        result = json.loads(doc["body"])
                        result["result"]["coverage"] = "different"
                        doc["body"] = json.dumps(result)
                outcome = self.workflow(expert, "expert", "second-run").publish()
                self.assertEqual(outcome["status"], "conflict" if change == "pending" else "submission_unknown")
                self.assertEqual(self.client.invocations, [])

    def test_nonexact_marked_review_never_completes_saved_intent(self):
        expert = self.prepared()
        self.client.lose_reservation = True
        self.workflow(expert, "expert", "first-run").publish()
        send = next(doc for (task, key), doc in self.client.documents.items() if key.startswith("send-"))
        intent = json.loads(send["body"])
        self.client.reviews.append({"id": 31, "state": "APPROVED",
                                    "user": {"id": 9, "login": "publisher"}, "commit_id": "h",
                                    "body": "different " + intent["marker"]})
        self.assertEqual(self.workflow(expert, "expert", "second-run").publish()["status"],
                         "submission_unknown")
        self.assertEqual(self.client.invocations, [])

    def test_review_without_checks_records_and_publishes_without_checks_section(self):
        for evidence in ({}, {"checks": []}):
            with self.subTest(evidence=evidence):
                self.setUp()
                expert = self.workflow("tick", "routine", "tick-run").discover()[0]
                self.client.runs["tick-run"]["status"] = "succeeded"
                review = self.workflow(expert, "expert", "delegate-run").delegate()
                self.client.runs["delegate-run"]["status"] = "succeeded"
                reviewer = self.workflow(review, "reviewer", "review-run")
                reviewer.record_result(dict(
                    {"verdict": "APPROVE", "coverage": "diff", "reviewedHead": "h",
                     "reviewedBase": "b", "findings": []}, **evidence))
                self.client.tasks[review]["status"] = "done"
                self.client.runs["review-run"]["status"] = "succeeded"
                self.assertEqual(self.workflow(expert, "expert", "publish-run").publish()["status"], "submitted")
                self.assertNotIn("## Checks", self.client.reviews[0]["body"])

    def test_legacy_checks_are_omitted_from_review_output(self):
        from bootstrap.paperclip_review import render_summary
        pr = {"repo": "o/r", "number": 7, "head": "h", "base": "b", "author": "author"}
        result = {"verdict": "COMMENT", "coverage": "diff", "reviewedHead": "h", "reviewedBase": "b",
                  "findings": [], "checks": [{"command": "test", "outcome": "passed"},
                                             {"command": "lint", "outcome": "not run", "reason": "offline"}]}
        expected = ("Automated review of o/r#7 at head h and base b.\n"
                    "Coverage: diff\n\n## Blocking findings\nNone\n\n"
                    "## Non-blocking suggestions\nNone")
        for checks in (result["checks"], [], None, "ignored", [{}]):
            with self.subTest(checks=checks):
                self.assertEqual(render_summary(dict(result, checks=checks), pr, "publisher")[1], expected)

    def test_reserved_old_format_review_keeps_original_payload_on_resume(self):
        from bootstrap.paperclip_review import render_summary
        expert = self.prepared()
        self.client.lose_reservation = True

        def old_summary(*args, **kwargs):
            event, body = render_summary(*args, **kwargs)
            if "\n\n## Checks\n" not in body:
                body += "\n\n## Checks\n- `test`: passed"
            return event, body

        with patch("bootstrap.paperclip_review.render_summary", side_effect=old_summary):
            self.assertEqual(self.workflow(expert, "expert", "first-run").publish()["status"],
                             "submission_unknown")
        saved = next(doc for (task, key), doc in self.client.documents.items() if key.startswith("send-"))
        original = saved.copy()
        self.assertEqual(self.workflow(expert, "expert", "second-run").publish()["status"], "submitted")
        self.assertEqual(saved, original)
        self.assertEqual(len(self.client.invocations), 1)
        self.assertEqual(self.client.reviews[0]["body"], json.loads(original["body"])["payload"]["body"])

    def test_reserved_review_with_nullable_check_metadata_reports_unknown_on_changed_result(self):
        for new_revision in (False, True):
            with self.subTest(new_revision=new_revision):
                self.setUp()
                expert = self.prepared()
                self.client.lose_reservation = True
                self.workflow(expert, "expert", "first-run").publish()
                doc = next(doc for (task, key), doc in self.client.documents.items() if key == "review-result")
                result = json.loads(doc["body"])
                result["result"].update(coverage="changed", checks=None)
                doc["body"] = json.dumps(result)
                if new_revision:
                    doc["latestRevisionId"] += "-changed"
                self.assertEqual(self.workflow(expert, "expert", "second-run").publish()["status"],
                                 "submission_unknown")
                self.assertEqual(self.client.invocations, [])

    def test_lost_post_reports_existing_remote_without_inventing_receipt(self):
        expert = self.prepared()
        self.client.lose_post = True
        outcome = self.workflow(expert, "expert", "publish-run").publish()
        self.assertEqual(outcome["status"], "existing_review")
        self.assertIn("#pullrequestreview-31", outcome["url"])
        self.assertFalse([key for task, key in self.client.documents if key.startswith("receipt-")])
        self.config["reviewHistoryUnfiltered"] = False
        self.assertEqual(self.workflow(expert, "expert", "restart-run").publish(), outcome)
        self.assertEqual(len([call for call in self.client.calls if call[0] == "pull_request_review_write"]), 1)

    def test_lost_post_does_not_complete_stale_readback(self):
        for drift in ("base", "result_revision"):
            with self.subTest(drift=drift):
                self.setUp()
                expert = self.prepared()
                self.client.lose_post = True
                call = self.client.call_tool

                def lose_ack_with_drift(connection, name, params, key, **kwargs):
                    try:
                        return call(connection, name, params, key, **kwargs)
                    except ProtocolError:
                        if drift == "base":
                            self.client.base = "advanced"
                        else:
                            result = next(doc for (_, name), doc in self.client.documents.items()
                                          if name == "review-result")
                            result["latestRevisionId"] += "-advanced"
                        raise

                self.client.call_tool = lose_ack_with_drift
                outcome = self.workflow(expert, "expert", "publish-run").publish()
                self.assertEqual(outcome, {
                    "status": "submitted_stale", "url": "https://github.com/o/r/pull/7#pullrequestreview-31",
                })
                self.assertEqual(self.workflow(expert, "expert", "restart-run").publish(), outcome)
                self.assertFalse([key for _, key in self.client.documents if key.startswith("receipt-")])
                self.assertEqual(len(self.client.reviews), 1)
                self.assertEqual(sum(c[0] == "pull_request_review_write" for c in self.client.calls), 1)

    def test_lost_reservation_ack_can_resume_with_original_key(self):
        expert = self.prepared()
        self.client.lose_reservation = True
        self.assertEqual(self.workflow(expert, "expert", "publish-run").publish()["status"],
                         "submission_unknown")
        self.assertEqual(self.workflow(expert, "expert", "restart-run").publish()["status"], "submitted")
        self.assertEqual(len(self.client.invocations), 1)

    def test_missing_remote_replay_never_causes_duplicate_provider_dispatch(self):
        expert = self.prepared()
        self.client.lose_post = True
        self.assertEqual(self.workflow(expert, "expert", "publish-run").publish()["status"],
                         "existing_review")
        self.client.reviews.clear()
        self.assertEqual(self.workflow(expert, "expert", "restart-run").publish()["status"],
                         "submission_unknown")
        writes = [call for call in self.client.calls if call[0] == "pull_request_review_write"]
        self.assertEqual(len(writes), 2)
        self.assertEqual(writes[0][1:], writes[1][1:])
        self.assertEqual(len(self.client.invocations), 1)

    def test_unfinished_reviewer_never_writes(self):
        expert = self.prepared()
        self.client.runs["review-run"]["status"] = "running"
        self.assertEqual(self.workflow(expert, "expert", "publish-run-2").publish()["status"], "pending")
        self.assertFalse([call for call in self.client.calls if call[0] == "pull_request_review_write"])

    def test_restricted_history_cannot_reserve_or_replay(self):
        for replay in (False, True):
            with self.subTest(replay=replay):
                self.setUp()
                expert = self.prepared()
                if replay:
                    self.client.lose_reservation = True
                    self.assertEqual(self.workflow(expert, "expert", "first-run").publish()["status"],
                                     "submission_unknown")
                    self.config["reviewHistoryUnfiltered"] = False
                else:
                    del self.config["reviewHistoryUnfiltered"]
                self.client.reviews.append({"id": 1, "state": "PENDING", "user": {"id": 9, "login": "publisher"},
                                            "commit_id": "h", "body": "pending"})
                call = self.client.call_tool

                def restricted_history(connection, name, params, key, **kwargs):
                    invocation, value = call(connection, name, params, key, **kwargs)
                    if name == "pull_request_read" and params["method"] == "get_reviews":
                        value = [review for review in value if review["state"] != "PENDING"]
                    return invocation, value

                self.client.call_tool = restricted_history
                original = {key: doc.copy() for (_, key), doc in self.client.documents.items()
                            if key.startswith("send-")}
                self.assertEqual(len(original), int(replay))
                with self.assertRaisesRegex(ReviewError, "Unfiltered review history is not qualified"):
                    self.workflow(expert, "expert", "publish-run").publish()
                self.assertFalse(any(c[0] == "pull_request_review_write" for c in self.client.calls))
                self.assertEqual({key: doc for (_, key), doc in self.client.documents.items()
                                  if key.startswith("send-")}, original)

    def test_manual_review_and_publisher_pending_stop_before_reservation(self):
        expert = self.prepared()
        self.client.reviews.append({"id": 1, "state": "APPROVED",
                                    "user": {"id": 9, "login": "publisher"},
                                    "commit_id": "h", "body": "manual"})
        self.assertEqual(self.workflow(expert, "expert", "publish-run").publish()["status"], "existing_review")
        self.client.reviews[0]["state"] = "PENDING"
        self.assertEqual(self.workflow(expert, "expert", "publish-run-2").publish()["status"], "conflict")
        self.assertFalse([key for task, key in self.client.documents if key.startswith("send-")])

    def test_head_drift_stops_before_reservation(self):
        expert = self.prepared()
        self.client.head = "new"
        with self.assertRaises(ReviewError):
            self.workflow(expert, "expert", "publish-run").publish()
        self.assertFalse([key for task, key in self.client.documents if key.startswith("send-")])

    def test_base_drift_after_reservation_never_posts(self):
        expert = self.prepared()
        create = self.client.create_document
        def reserve(task, key, body):
            result = create(task, key, body)
            if key.startswith("send-"):
                self.client.base = "new"
            return result
        self.client.create_document = reserve
        self.assertEqual(self.workflow(expert, "expert", "publish-run").publish()["status"],
                         "submission_unknown")
        self.assertFalse([call for call in self.client.calls if call[0] == "pull_request_review_write"])

    def test_result_revision_change_after_reservation_never_posts(self):
        expert = self.prepared()
        create = self.client.create_document
        def reserve(task, key, body):
            result = create(task, key, body)
            if key.startswith("send-"):
                review_task = next(task for task, name in self.client.documents if name == "review-result")
                self.client.documents[review_task, "review-result"]["latestRevisionId"] += "-changed"
            return result
        self.client.create_document = reserve
        self.assertEqual(self.workflow(expert, "expert", "publish-run").publish()["status"],
                         "submission_unknown")
        self.assertFalse([call for call in self.client.calls if call[0] == "pull_request_review_write"])

    def test_repeated_discovery_does_not_create_duplicate_task(self):
        first = self.workflow("tick", "routine", "tick-run").discover()
        second = self.workflow("tick", "routine", "tick-run-2").discover()
        self.assertEqual(first, second)
        self.assertEqual(len(self.client.tasks), 3)

    def test_message_only_response_is_not_a_receipt(self):
        expert = self.prepared()
        call = self.client.call_tool
        def without_remote(connection, name, parameters, key, **kwargs):
            response = call(connection, name, parameters, key, **kwargs)
            if name == "pull_request_review_write":
                self.client.reviews.clear()
            return response
        self.client.call_tool = without_remote
        self.assertEqual(self.workflow(expert, "expert", "publish-run").publish()["status"],
                         "submission_unknown")

    def test_cli_discover_runs_using_native_environment_and_plan(self):
        from bootstrap.paperclip_review import main
        for task_env in (True, False):
            with self.subTest(task_env=task_env):
                self.setUp()
                self.client.actor("tick", "routine", "tick-run")
                env = {"PAPERCLIP_COMPANY_ID": "company", "PAPERCLIP_AGENT_ID": "routine",
                       "PAPERCLIP_RUN_ID": "tick-run", "PAPERCLIP_API_URL": "https://example.invalid",
                       "PAPERCLIP_API_KEY": "placeholder"}
                if task_env:
                    env["PAPERCLIP_TASK_ID"] = "tick"
                with tempfile.TemporaryDirectory() as directory:
                    path = Path(directory) / "config.json"
                    path.write_text(json.dumps(self.config))
                    stdout = io.StringIO()
                    with patch.dict(os.environ, env, clear=True), patch(
                            "bootstrap.paperclip_review.PaperclipClient", return_value=self.client), redirect_stdout(stdout):
                        self.assertEqual(main(["discover", "--config", str(path)]), 0)
                    expert = json.loads(stdout.getvalue())[0]
                    plan = json.loads(self.client.get_document(expert, "plan")["body"])
                    self.assertEqual(plan["kind"], "expert")
                    self.assertIn("delegate --config", plan["instructions"])

    def test_self_approval_uses_numeric_author_identity(self):
        from bootstrap.paperclip_review import render_summary
        result = {"verdict": "APPROVE", "coverage": "diff", "findings": [], "reviewedHead": "h", "reviewedBase": "b",
                  "checks": [{"command": "test", "outcome": "passed"}]}
        pr = {"repo": "o/r", "number": 7, "head": "h", "base": "b",
              "author": "old-login", "authorId": 9}
        self.assertEqual(render_summary(result, pr, "publisher", 9)[0], "COMMENT")

    def test_final_metadata_is_checked_after_history_before_send(self):
        for change in ("base", "assignment"):
            with self.subTest(change=change):
                self.setUp()
                expert = self.prepared()
                original = self.client.call_tool
                scans = []
                def history_race(connection, name, params, key, **kwargs):
                    value = original(connection, name, params, key, **kwargs)
                    if name == "pull_request_read" and params["method"] == "get_reviews":
                        scans.append(1)
                        if len(scans) == 2:
                            if change == "base":
                                self.client.base = "new"
                            else:
                                self.client.assignees = []
                    return value
                self.client.call_tool = history_race
                self.assertEqual(self.workflow(expert, "expert", "publish-run").publish()["status"],
                                 "submission_unknown")
                self.assertFalse([c for c in self.client.calls if c[0] == "pull_request_review_write"])

    def test_current_run_is_rechecked_after_final_history_scan(self):
        expert = self.prepared()
        original = self.client.call_tool
        scans = []
        def stop_run(connection, name, params, key, **kwargs):
            value = original(connection, name, params, key, **kwargs)
            if name == "pull_request_read" and params["method"] == "get_reviews":
                scans.append(1)
                if len(scans) == 2:
                    self.client.runs["publish-run"]["status"] = "failed"
            return value
        self.client.call_tool = stop_run
        self.assertEqual(self.workflow(expert, "expert", "publish-run").publish()["status"],
                         "submission_unknown")
        self.assertFalse([c for c in self.client.calls if c[0] == "pull_request_review_write"])

    def test_reviewer_reports_exact_reviewed_commits_before_result_save(self):
        expert = self.workflow("tick", "routine", "tick-run").discover()[0]
        reviewer_id = self.workflow(expert, "expert", "delegate-run").delegate()
        reviewer = self.workflow(reviewer_id, "reviewer", "review-run")
        plan = json.loads(self.client.get_document(reviewer_id, "plan")["body"])
        self.assertIn("reviewedHead", plan["instructions"])
        self.assertIn("reviewedBase", plan["instructions"])
        self.assertIn("GitHub", plan["instructions"])
        self.assertIn("not moving branches", plan["instructions"])
        self.assertIn("read-only tools", plan["instructions"])
        self.assertNotIn("checkout", plan["instructions"])
        self.assertIn("Do not execute PR tests or repository scripts", plan["instructions"])
        self.assertIn("CI", plan["instructions"])
        self.assertIn("unavailable", plan["instructions"])
        result = {"verdict": "COMMENT", "coverage": "diff", "findings": [],
                  "checks": [{"command": "test", "outcome": "passed"}]}
        for pins in ({}, {"reviewedHead": "wrong", "reviewedBase": "b"},
                     {"reviewedHead": "h", "reviewedBase": "wrong"}):
            with self.subTest(pins=pins), self.assertRaises(ReviewError):
                reviewer.record_result(dict(result, **pins))
        self.assertNotIn((reviewer_id, "review-result"), self.client.documents)

    def test_exact_receipt_ignores_later_manual_or_pending(self):
        for state in ("COMMENTED", "PENDING"):
            with self.subTest(state=state):
                self.setUp()
                expert = self.prepared()
                self.assertEqual(self.workflow(expert, "expert", "publish-run").publish()["status"],
                                 "submitted")
                self.client.reviews.append({"id": 32, "state": state,
                                            "user": {"id": 9, "login": "publisher"},
                                            "commit_id": "h", "body": "manual"})
                self.assertEqual(self.workflow(expert, "expert", "restart-run").publish()["status"], "submitted")
                self.assertEqual(len(self.client.reviews), 2)
                self.assertEqual(len([c for c in self.client.calls if c[0] == "pull_request_review_write"]), 1)

    def test_duplicate_exact_receipts_are_unknown(self):
        expert = self.prepared()
        self.workflow(expert, "expert", "publish-run").publish()
        self.client.reviews.append(dict(self.client.reviews[0], id=32))
        self.assertEqual(self.workflow(expert, "expert", "restart-run").publish()["status"],
                         "submission_unknown")

    def test_unknown_first_dispatch_does_not_starve_second(self):
        from bootstrap.paperclip_review import _document_key, fetch_pr
        self.client.tasks["tick"]["responsibleUserId"] = None
        enable_two_prs(self.client)
        tick = self.workflow("tick", "routine", "tick-run")
        pr = fetch_pr(self.client, "connection", "o/r", 7)
        brief = tick._brief("expert", pr, tick._route(pr["repo"]))
        self.client.create_document("ledger", _document_key("expert", brief["analysisKey"]), json.dumps({
            "key": brief["analysisKey"], "kind": "expert", "ownerTaskId": "tick", "nonce": "unknown"}))
        outcome = tick.discover()
        self.assertEqual(outcome["status"], "partial")
        self.assertEqual(outcome["blocked"][0]["number"], 7)
        self.assertEqual(outcome["blocked"][0]["head"], "h")
        self.assertEqual(outcome["blocked"][0]["key"], brief["key"])
        self.assertEqual(len(outcome["dispatched"]), 1)
        followup = outcome["blocked"][0]["followupTaskId"]
        self.assertIsNone(self.client.tasks[followup]["assigneeUserId"])
        self.client.tasks[followup].update(assigneeUserId="operator", status="todo")
        repeat = self.workflow("tick", "routine", "tick-run-2").discover()
        self.assertEqual(repeat["dispatched"], outcome["dispatched"])
        self.assertEqual(repeat["blocked"][0]["followupTaskId"], followup)
        self.assertEqual(self.client.tasks[followup]["assigneeUserId"], "operator")
        self.assertIsNone(self.client.tasks[followup]["assigneeAgentId"])
        self.assertIsNone(self.client.tasks[followup]["parentId"])
        self.assertEqual(len(self.client.tasks), 4)

    def test_transient_dispatch_read_failure_does_not_create_an_operator_followup(self):
        get_document = self.client.get_document

        def unavailable(task, key):
            if key.startswith("expert-"):
                raise ProtocolError("Temporary read failure")
            return get_document(task, key)

        self.client.get_document = unavailable
        outcome = self.workflow("tick", "routine", "tick-run").discover()
        self.assertEqual(outcome["status"], "partial")
        self.assertNotIn("followupTaskId", outcome["blocked"][0])
        self.assertEqual(len(self.client.tasks), 2)
        self.assertEqual(self.client.tasks["tick"]["status"], "done")

    def test_failed_operator_followup_remains_partial_and_closes_scan(self):
        from bootstrap.paperclip_review import _document_key, fetch_pr
        worker = self.workflow("tick", "routine", "tick-run")
        pr = fetch_pr(self.client, "connection", "o/r", 7)
        plan = worker._brief("expert", pr, worker._route(pr["repo"]))
        self.client.create_document("ledger", _document_key("expert", plan["analysisKey"]), json.dumps({
            "key": plan["analysisKey"], "kind": "expert", "ownerTaskId": "tick", "nonce": "unknown"}))
        self.client.create_issue = lambda *args: (_ for _ in ()).throw(ProtocolError("Unavailable"))
        outcome = worker.discover()
        self.assertEqual(outcome["status"], "partial")
        self.assertTrue(outcome["blocked"][0]["followupUnavailable"])
        self.assertNotIn("followupTaskId", outcome["blocked"][0])
        self.assertEqual(self.client.tasks["tick"]["status"], "done")

    def test_lost_task_creation_ack_blocks_only_that_pr_and_is_not_retried(self):
        enable_two_prs(self.client)
        create = self.client.create_issue
        attempts = []
        def lose_first(company, body):
            attempts.append(body["title"])
            issue = create(company, body)
            if body["title"].endswith("#7"):
                raise ProtocolError("lost acknowledgement")
            return issue
        self.client.create_issue = lose_first
        outcome = self.workflow("tick", "routine", "tick-run").discover()
        self.assertEqual(outcome["status"], "partial")
        self.assertEqual([row["number"] for row in outcome["blocked"]], [7])
        self.assertEqual(len(outcome["dispatched"]), 1)
        self.workflow("tick", "routine", "tick-run-2").discover()
        self.assertEqual(attempts.count("Review o/r#7"), 1)

    def test_assignment_race_does_not_starve_other_pr(self):
        enable_two_prs(self.client)
        call = self.client.call_tool
        reads = []
        def race(connection, name, params, key):
            invocation, value = call(connection, name, params, key)
            if name == "pull_request_read" and params["method"] == "get" and params["pullNumber"] == 7:
                reads.append(1)
                if len(reads) > 1:
                    value = dict(value, assignees=[])
            return invocation, value
        self.client.call_tool = race
        outcome = self.workflow("tick", "routine", "tick-run").discover()
        self.assertEqual(outcome["status"], "partial")
        self.assertEqual(outcome["blocked"][0]["error"], "metadata changed")
        self.assertEqual(len(outcome["dispatched"]), 1)

    def test_explicit_permission_denial_stops_discovery(self):
        from bootstrap.paperclip_client import PermissionDenied
        enable_two_prs(self.client)
        create = self.client.create_document
        def deny(task, key, body):
            if key.startswith("expert-"):
                raise PermissionDenied("denied")
            return create(task, key, body)
        self.client.create_document = deny
        outcome = self.workflow("tick", "routine", "tick-run").discover()
        self.assertEqual(outcome["status"], "partial")
        self.assertEqual(self.client.tasks["tick"]["status"], "done")
        self.assertEqual(len(self.client.tasks), 2)

    def test_history_page_cap_blocks_only_that_pr(self):
        enable_two_prs(self.client)
        call = self.client.call_tool
        def overfull(connection, name, params, key):
            if name == "pull_request_read" and params["method"] == "get_reviews" and params["pullNumber"] == 7:
                return "read", [{}] * 100
            return call(connection, name, params, key)
        self.client.call_tool = overfull
        outcome = self.workflow("tick", "routine", "tick-run").discover()
        self.assertEqual(outcome["status"], "partial")
        self.assertEqual([item["number"] for item in outcome["blocked"]], [7])
        self.assertEqual(len(outcome["dispatched"]), 1)

    def test_unrelated_assignee_addition_reuses_existing_task(self):
        first = self.workflow("tick", "routine", "tick-run").discover()
        self.client.assignees = ["publisher", "other"]
        second = self.workflow("tick", "routine", "tick-run-2").discover()
        self.assertEqual(second, first)
        self.assertEqual(len(self.client.tasks), 3)

    def test_changed_saved_plan_blocks_only_that_pr(self):
        expert = self.workflow("tick", "routine", "tick-run").discover()[0]
        document = self.client.documents[expert, "plan"]
        plan = json.loads(document["body"])
        plan["pr"]["head"] = "wrong"
        document["body"] = json.dumps(plan)
        enable_two_prs(self.client)
        outcome = self.workflow("tick", "routine", "tick-run-2").discover()
        self.assertEqual(outcome["status"], "partial")
        self.assertEqual([item["number"] for item in outcome["blocked"]], [7])
        self.assertEqual(len(outcome["dispatched"]), 1)
        self.assertEqual(json.loads(document["body"])["pr"]["head"], "wrong")

    def test_own_pending_review_blocks_only_that_pr(self):
        enable_two_prs(self.client)
        call = self.client.call_tool
        def pending(connection, name, params, key):
            if name == "pull_request_read" and params["method"] == "get_reviews" and params["pullNumber"] == 7:
                return "read", [{"id": 1, "state": "PENDING",
                                 "user": {"id": 9, "login": "publisher"}, "body": ""}]
            return call(connection, name, params, key)
        self.client.call_tool = pending
        outcome = self.workflow("tick", "routine", "tick-run").discover()
        self.assertEqual(outcome["status"], "partial")
        self.assertEqual(outcome["blocked"][0]["number"], 7)
        self.assertEqual(outcome["blocked"][0]["error"], "review conflict")
        self.assertEqual(len(outcome["dispatched"]), 1)
        followup = self.client.tasks[outcome["blocked"][0]["followupTaskId"]]
        self.assertEqual(followup["assigneeUserId"], "operator")
        self.assertIsNone(followup["assigneeAgentId"])
        self.assertIsNone(followup["parentId"])
        self.assertEqual(self.client.tasks["tick"]["status"], "done")

    def test_incomplete_repository_search_remains_global_failure(self):
        enable_two_prs(self.client)
        call = self.client.call_tool
        searches = []
        def incomplete(connection, name, params, key):
            if name == "search_repositories":
                searches.append(1)
                if len(searches) == 2:
                    return "read", {"total_count": 1, "incomplete_results": True, "items": []}
            return call(connection, name, params, key)
        self.client.call_tool = incomplete
        outcome = self.workflow("tick", "routine", "tick-run").discover()
        self.assertEqual(outcome["status"], "partial")
        self.assertEqual(self.client.tasks["tick"]["status"], "done")
        self.assertEqual(len(self.client.tasks), 2)

    def test_explicit_history_permission_denial_remains_global_failure(self):
        from bootstrap.paperclip_client import PermissionDenied
        enable_two_prs(self.client)
        call = self.client.call_tool
        def denied(connection, name, params, key):
            if name == "pull_request_read" and params["method"] == "get_reviews":
                raise PermissionDenied("denied")
            return call(connection, name, params, key)
        self.client.call_tool = denied
        outcome = self.workflow("tick", "routine", "tick-run").discover()
        self.assertEqual(outcome["status"], "partial")
        self.assertEqual(self.client.tasks["tick"]["status"], "done")
        self.assertEqual(len(self.client.tasks), 2)

    def test_one_pull_request_metadata_failure_does_not_starve_another(self):
        enable_two_prs(self.client)
        call = self.client.call_tool
        def missing(connection, name, params, key):
            if name == "pull_request_read" and params["method"] == "get" and params["pullNumber"] == 7:
                raise ProtocolError("read failed")
            return call(connection, name, params, key)
        self.client.call_tool = missing
        outcome = self.workflow("tick", "routine", "tick-run").discover()
        self.assertEqual(outcome["status"], "partial")
        self.assertEqual(outcome["blocked"][0]["number"], 7)
        self.assertEqual(len(outcome["dispatched"]), 1)

    def test_routine_description_is_code_only(self):
        from bootstrap.paperclip_review import routine_requests
        description = routine_requests(self.config, "/private/config.json")["routine"]["body"]["description"]
        self.assertIn("Code-only discovery:", description)
        self.assertIn("completes its native execution", description)

    def test_wrong_reported_commit_is_rejected_at_publication(self):
        expert = self.prepared()
        result = next(doc for (task, key), doc in self.client.documents.items() if key == "review-result")
        body = json.loads(result["body"])
        body["result"]["reviewedHead"] = "other"
        result["body"] = json.dumps(body)
        with self.assertRaises(ReviewError):
            self.workflow(expert, "expert", "publish-run").publish()
        self.assertFalse([c for c in self.client.calls if c[0] == "pull_request_review_write"])

    def test_failed_creator_keeps_authenticated_plan_and_bad_binding_refuses(self):
        expert = self.workflow("tick", "routine", "tick-run").discover()[0]
        self.client.runs["tick-run"]["status"] = "failed"
        worker = self.workflow(expert, "expert", "delegate-run")
        self.client.runs["tick-run"]["issueId"] = "wrong"
        with self.assertRaises(ReviewError):
            worker.delegate()
        self.client.runs["tick-run"]["issueId"] = "tick"
        review = worker.delegate()
        self.client.runs["delegate-run"]["status"] = "failed"
        self.assertEqual(self.workflow(review, "reviewer", "review-run").preflight()["head"], "h")

    def test_plan_writer_mismatch_is_rejected(self):
        expert = self.workflow("tick", "routine", "tick-run").discover()[0]
        self.client.documents[expert, "plan"]["agent"] = "other"
        with self.assertRaises(ReviewError):
            self.workflow(expert, "expert", "delegate-run").delegate()

    def test_delegate_preserves_other_blockers(self):
        expert = self.workflow("tick", "routine", "tick-run").discover()[0]
        self.client.tasks[expert]["blockedByIssueIds"] = ["other"]
        review = self.workflow(expert, "expert", "delegate-run").delegate()
        self.assertEqual(self.client.tasks[expert]["blockedByIssueIds"], ["other", review])

    def test_reserved_legacy_reviewer_is_reused_with_current_preflight_instructions(self):
        from bootstrap.paperclip_review import _command
        expert = self.workflow("tick", "routine", "tick-run").discover()[0]
        worker = self.workflow(expert, "expert", "delegate-run")
        command, config = _command(), shlex.quote(worker.config_path)
        legacy = ("Run `{} preflight --config {}` before reading PR content or checks. "
                  "In a separate local checkout, verify and review the exact pinned head and base commits, "
                  "not moving branches; run appropriate checks and record actual outcomes. "
                  "Save JSON with your verified reviewedHead and reviewedBase, verdict APPROVE or COMMENT, "
                  "coverage, findings "
                  "(classification blocking or non-blocking, path, line, evidence, correction), and checks "
                  "(command, outcome, reason when omitted). Run `{} record-result --config {} "
                  "--result <json-file>` then complete your own task through the native lifecycle. "
                  "Do not post a review or comment on GitHub.").format(command, config, command, config)
        with patch.object(worker, "_instructions", return_value=legacy), patch.object(
                self.client, "update_issue", side_effect=ProtocolError("dependency write failed")):
            with self.assertRaises(ProtocolError):
                worker.delegate()
        review = next(task for task in self.client.tasks if self.client.tasks[task].get("parentId") == expert)
        original = self.client.documents[review, "plan"]["body"]
        saved = json.loads(original)
        self.assertEqual(saved["instructions"], legacy)
        expected = worker._brief("reviewer", saved["pr"], saved["route"])
        with self.assertRaises(ReviewError):
            worker._verify_task_plan(review, expected, expert, exact=True)
        saved["instructions"] = legacy + " modified"
        self.client.documents[review, "plan"]["body"] = json.dumps(saved)
        with self.assertRaises(ReviewError):
            worker.delegate()
        self.client.documents[review, "plan"]["body"] = original
        count = len(self.client.tasks)
        self.assertEqual(worker.delegate(), review)
        self.assertEqual(len(self.client.tasks), count)
        self.assertEqual(self.client.tasks[expert]["blockedByIssueIds"], [review])
        preflight = self.workflow(review, "reviewer", "review-run").preflight()
        self.assertEqual((preflight["head"], preflight["base"]), ("h", "b"))
        self.assertIn("read-only tools", preflight["reviewInstructions"])
        self.assertIn("Do not execute PR tests or repository scripts", preflight["reviewInstructions"])
        self.assertIn("CI", preflight["reviewInstructions"])
        self.assertIn("unavailable", preflight["reviewInstructions"])
        self.assertEqual(self.client.documents[review, "plan"]["body"], original)

    def test_delegate_preserves_expanded_blocker_relations(self):
        expert = self.workflow("tick", "routine", "tick-run").discover()[0]
        self.client.tasks[expert]["blockedBy"] = [{"id": "other"}]
        review = self.workflow(expert, "expert", "delegate-run").delegate()
        self.assertEqual(self.client.tasks[expert]["blockedByIssueIds"], ["other", review])

    def test_delegate_rejects_malformed_blockers_before_creating_child(self):
        expert = self.workflow("tick", "routine", "tick-run").discover()[0]
        self.client.tasks[expert]["blockedByIssueIds"] = None
        with self.assertRaises(ReviewError):
            self.workflow(expert, "expert", "delegate-run").delegate()
        self.assertEqual(len(self.client.tasks), 3)

    def test_review_saved_plan_is_verified_before_dispatch_ack(self):
        create = self.client.create_issue
        def corrupt(company, body):
            task = create(company, body)
            self.client.documents[task["id"], "plan"]["body"] = "{}"
            return task
        self.client.create_issue = corrupt
        outcome = self.workflow("tick", "routine", "tick-run").discover()
        self.assertEqual(outcome["status"], "partial")
        self.assertEqual(outcome["dispatched"], [])
        self.assertEqual(outcome["blocked"][0]["number"], 7)

    def test_repeated_discovery_refuses_modified_saved_plan(self):
        expert = self.workflow("tick", "routine", "tick-run").discover()[0]
        self.client.documents[expert, "plan"]["body"] = "{}"
        outcome = self.workflow("tick", "routine", "tick-run-2").discover()
        self.assertEqual(outcome["status"], "partial")
        self.assertEqual(outcome["dispatched"], [])
        self.assertEqual(self.client.documents[expert, "plan"]["body"], "{}")

    def test_reconcile_after_result_missing_or_changed_without_post(self):
        expert = self.prepared()
        self.assertEqual(self.workflow(expert, "expert", "publish-run").publish()["status"],
                         "submitted")
        result_key = next(key for key in self.client.documents if key[1] == "review-result")
        del self.client.documents[result_key]
        self.assertEqual(self.workflow(expert, "expert", "restart-run").publish()["status"],
                         "submitted_stale")
        self.assertEqual(len([c for c in self.client.calls if c[0] == "pull_request_review_write"]), 1)

    def test_reconcile_after_result_changed_without_extra_post(self):
        expert = self.prepared()
        self.assertEqual(self.workflow(expert, "expert", "publish-run").publish()["status"],
                         "submitted")
        result_key = next(key for key in self.client.documents if key[1] == "review-result")
        self.client.documents[result_key]["latestRevisionId"] += "-changed"
        self.assertEqual(self.workflow(expert, "expert", "restart-run").publish()["status"],
                         "submitted_stale")
        self.assertEqual(len([c for c in self.client.calls if c[0] == "pull_request_review_write"]), 1)

    def test_malformed_saved_intent_is_never_reconciled_or_resent(self):
        expert = self.prepared()
        self.client.lose_reservation = True
        self.workflow(expert, "expert", "publish-run").publish()
        doc = next(doc for (task, key), doc in self.client.documents.items() if key.startswith("send-"))
        intent = json.loads(doc["body"])
        intent["payload"]["event"] = "REQUEST_CHANGES"
        doc["body"] = json.dumps(intent)
        self.assertEqual(self.workflow(expert, "expert", "restart-run").publish()["status"],
                         "submission_unknown")
        self.assertFalse([c for c in self.client.calls if c[0] == "pull_request_review_write"])

    def test_full_payload_hash_and_receipt_record_revision(self):
        expert = self.prepared()
        self.workflow(expert, "expert", "publish-run").publish()
        send = next(doc for (task, key), doc in self.client.documents.items() if key.startswith("send-"))
        receipt = next(doc for (task, key), doc in self.client.documents.items() if key.startswith("receipt-"))
        intent, saved = json.loads(send["body"]), json.loads(receipt["body"])
        encoded = json.dumps(intent["payload"], sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        self.assertEqual(intent["payloadHash"], hashlib.sha256(encoded.encode()).hexdigest())
        self.assertEqual(saved["resultRevisionId"], intent["resultRevisionId"])

    def test_replay_ack_requires_exact_remote_review(self):
        expert = self.prepared()
        call = self.client.call_tool
        def replay_without_review(connection, name, parameters, key, **kwargs):
            if name == "pull_request_review_write":
                return "inv", None
            return call(connection, name, parameters, key, **kwargs)
        self.client.call_tool = replay_without_review
        self.assertEqual(self.workflow(expert, "expert", "publish-run").publish()["status"],
                         "submission_unknown")
        self.assertFalse([key for task, key in self.client.documents if key.startswith("receipt-")])

    def test_remote_confirmation_records_receipt_when_base_drifts_after_post(self):
        expert = self.prepared()
        call = self.client.call_tool
        def change_after_post(connection, name, parameters, key, **kwargs):
            result = call(connection, name, parameters, key, **kwargs)
            if name == "pull_request_review_write":
                self.client.base = "new"
            return result
        self.client.call_tool = change_after_post
        self.assertEqual(self.workflow(expert, "expert", "publish-run").publish()["status"], "submitted_stale")
        self.assertTrue([key for task, key in self.client.documents if key.startswith("receipt-")])

    def test_reviewed_head_prevents_new_analysis_without_intent(self):
        self.client.reviews.append({"id": 1, "state": "COMMENTED",
                                    "user": {"id": 9, "login": "publisher"},
                                    "commit_id": "h", "body": "manual"})
        self.assertEqual(self.workflow("tick", "routine", "tick-run").discover(), [])

    def test_new_base_creates_fresh_analysis_but_existing_send_blocks_it(self):
        first = self.workflow("tick", "routine", "tick-run").discover()[0]
        self.client.base = "new"
        tick = self.workflow("tick", "routine", "tick-run-2")
        second = tick.discover()[0]
        self.assertNotEqual(first, second)
        self.assertEqual(tick.discover(), [second])
        with self.assertRaises(ReviewError):
            self.workflow(first, "expert", "old-expert-run").delegate()
        self.client.actor("tick", "routine", "tick-run-3")
        from bootstrap.paperclip_review import _document_key
        plan = json.loads(self.client.get_document(second, "plan")["body"])
        self.client.create_document("ledger", _document_key("send", plan["key"]), "{}")
        self.client.base = "newer"
        self.assertEqual(self.workflow("tick", "routine", "tick-run-4").discover(), [])

    def test_publish_noncompletion_cli_exits_nonzero_and_prints_status(self):
        from bootstrap.paperclip_review import main
        expert = self.workflow("tick", "routine", "tick-run").discover()[0]
        self.workflow(expert, "expert", "delegate-run").delegate()
        self.client.actor(expert, "expert", "publish-run")
        env = {"PAPERCLIP_COMPANY_ID": "company", "PAPERCLIP_AGENT_ID": "expert",
               "PAPERCLIP_RUN_ID": "publish-run", "PAPERCLIP_TASK_ID": expert,
               "PAPERCLIP_API_URL": "https://example.invalid", "PAPERCLIP_API_KEY": "placeholder"}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            path.write_text(json.dumps(self.config))
            out = io.StringIO()
            with patch.dict(os.environ, env, clear=True), patch(
                    "bootstrap.paperclip_review.PaperclipClient", return_value=self.client), redirect_stdout(out):
                code = main(["publish", "--config", str(path)])
            self.assertNotEqual(code, 0)
            self.assertEqual(json.loads(out.getvalue())["status"], "pending")

    def test_publish_cli_distinguishes_completion_from_other_states(self):
        from bootstrap.paperclip_review import main
        env = {"PAPERCLIP_COMPANY_ID": "company", "PAPERCLIP_AGENT_ID": "expert",
               "PAPERCLIP_RUN_ID": "run", "PAPERCLIP_TASK_ID": "task",
               "PAPERCLIP_API_URL": "https://example.invalid", "PAPERCLIP_API_KEY": "placeholder"}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            path.write_text(json.dumps(self.config))
            for status in ("submitted", "existing_review", "pending", "submission_unknown",
                           "conflict", "submitted_stale"):
                with self.subTest(status=status):
                    out = io.StringIO()
                    worker = unittest.mock.Mock()
                    worker.publish.return_value = {"status": status}
                    with patch.dict(os.environ, env, clear=True), patch(
                            "bootstrap.paperclip_review.PaperclipClient"), patch(
                            "bootstrap.paperclip_review.ReviewWorkflow", return_value=worker), redirect_stdout(out):
                        code = main(["publish", "--config", str(path)])
                    self.assertEqual(code == 0, status in ("submitted", "existing_review"))
                    self.assertEqual(json.loads(out.getvalue())["status"], status)

    def test_partial_discovery_cli_prints_partial_and_exits_nonzero(self):
        from bootstrap.paperclip_review import main
        env = {"PAPERCLIP_COMPANY_ID": "company", "PAPERCLIP_AGENT_ID": "routine",
               "PAPERCLIP_RUN_ID": "run", "PAPERCLIP_TASK_ID": "task",
               "PAPERCLIP_API_URL": "https://example.invalid", "PAPERCLIP_API_KEY": "placeholder"}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            path.write_text(json.dumps(self.config))
            out = io.StringIO()
            worker = unittest.mock.Mock()
            worker.discover.return_value = {"status": "partial", "dispatched": [], "blocked": []}
            with patch.dict(os.environ, env, clear=True), patch(
                    "bootstrap.paperclip_review.PaperclipClient"), patch(
                    "bootstrap.paperclip_review.ReviewWorkflow", return_value=worker), redirect_stdout(out):
                code = main(["discover", "--config", str(path)])
            self.assertNotEqual(code, 0)
            self.assertEqual(json.loads(out.getvalue())["status"], "partial")

    def test_direct_entrypoint_and_generated_commands_work_outside_repo(self):
        script = ROOT / "bootstrap" / "paperclip_review.py"
        with tempfile.TemporaryDirectory() as directory:
            help_result = subprocess.run([sys.executable, str(script), "--help"], cwd=directory,
                                         capture_output=True, text=True)
            self.assertEqual(help_result.returncode, 0, help_result.stderr)
            result = subprocess.run([sys.executable, str(script), "routine", "--config", str(EXAMPLE)],
                                    cwd=directory, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            checker = json.loads(result.stdout)["checker"]["body"]["adapterConfig"]
            command = [checker["command"]] + checker["args"]
            self.assertEqual(command[:2], [sys.executable, str(script)])
            self.assertEqual(command[-1], str(EXAMPLE))
        expert = self.workflow("tick", "routine", "tick-run").discover()[0]
        plan = json.loads(self.client.get_document(expert, "plan")["body"])
        command = shlex.split(plan["instructions"].split("`")[1])
        self.assertEqual(command[:2], [sys.executable, str(script)])
        self.assertIn("submission_unknown", plan["instructions"])

class ReviewTest(unittest.TestCase):
    def test_malformed_bracketed_host_is_rejected_as_review_error(self):
        from bootstrap.paperclip_review import repository_from_search_item
        with self.assertRaises(ReviewError):
            repository_from_search_item({"number": 12, "html_url": "https://[bad/owner/repo/pull/12"})

    def test_provider_locator_uses_only_known_provider_paths(self):
        from bootstrap.paperclip_review import repository_from_search_item
        self.assertEqual(repository_from_search_item({
            "html_url": "https://github.com/Owner/Repo/pull/12", "number": 12,
        }), "Owner/Repo")
        with self.assertRaises(ReviewError):
            repository_from_search_item({
                "html_url": "https://evil.invalid/Owner/Repo/pull/12", "number": 12,
            })
        with self.assertRaises(ReviewError):
            repository_from_search_item({
                "html_url": "https://github.com/owner/repo%20in%3Apublic/pull/12", "number": 12,
            })

    def test_review_summary_requires_evidence_and_blocks_approve(self):
        from bootstrap.paperclip_review import render_summary
        pr = {"repo": "owner/repo", "number": 12, "head": "head", "base": "base",
              "author": "author"}
        result = {"verdict": "APPROVE", "coverage": "reviewed diff",
                  "reviewedHead": "head", "reviewedBase": "base",
                  "findings": [{"classification": "blocking", "path": "src/a.py", "line": 4,
                                "evidence": "broken", "correction": "repair"}],
                  "checks": [{"command": "python -m unittest", "outcome": "passed"}]}
        with self.assertRaises(ReviewError):
            render_summary(result, pr, "publisher")
        result["verdict"] = "COMMENT"
        event, body = render_summary(result, pr, "publisher")
        self.assertEqual(event, "COMMENT")
        self.assertIn("Blocking findings", body)
        self.assertIn("Non-blocking suggestions", body)
        self.assertNotIn("## Checks", body)
        self.assertIn("src/a.py:4", body)
        self.assertNotIn("python -m unittest", body)

    def test_review_history_qualification_must_be_boolean(self):
        example = json.loads(EXAMPLE.read_text())
        validate_config(example)
        for value in (True, False):
            validate_config(dict(example, reviewHistoryUnfiltered=value))
        for value in ("true", 1, None):
            with self.subTest(value=value), self.assertRaises(ReviewError):
                validate_config(dict(example, reviewHistoryUnfiltered=value))

    def test_search_pagination_refuses_incomplete_results(self):
        from bootstrap.paperclip_review import search_pages
        class Client:
            def call_tool(self, connection, name, params, key):
                return "inv", {"total_count": 1, "incomplete_results": True, "items": []}
        with self.assertRaises(ReviewError):
            search_pages(Client(), "connection", "search_pull_requests", "query")

    def test_review_pagination_uses_fresh_keys_and_refuses_cap(self):
        from bootstrap.paperclip_review import review_pages
        class Client:
            def __init__(self):
                self.keys = []
            def call_tool(self, connection, name, params, key):
                self.keys.append(key)
                return "inv", [{}] * 100
        client = Client()
        with self.assertRaises(ReviewError):
            review_pages(client, "connection", "owner", "repo", 1, max_pages=2)
        self.assertEqual(len(set(client.keys)), 2)

    def test_self_approval_becomes_comment_and_request_changes_is_invalid(self):
        from bootstrap.paperclip_review import render_summary
        pr = {"repo": "owner/repo", "number": 1, "head": "h", "base": "b",
              "author": "Publisher"}
        result = {"verdict": "APPROVE", "coverage": "diff", "findings": [], "reviewedHead": "h", "reviewedBase": "b",
                  "checks": [{"command": "test", "outcome": "not run: unavailable"}]}
        self.assertEqual(render_summary(result, pr, "publisher")[0], "COMMENT")
        result["verdict"] = "REQUEST_CHANGES"
        with self.assertRaises(ReviewError):
            render_summary(result, pr, "publisher")

    def test_normalize_pr_requires_assignment_and_exact_repository_id(self):
        from bootstrap.paperclip_review import fetch_pr
        class Client:
            def call_tool(self, connection, name, params, key):
                if name == "search_repositories":
                    return "i", {"total_count": 2, "incomplete_results": False, "items": [
                        {"id": 5, "full_name": "OWNER/repo"},
                        {"id": 6, "full_name": "owner/other"},
                    ]}
                return "i", {"number": 7, "state": "open", "draft": False,
                             "user": {"login": "author"}, "assignees": ["assignee"],
                             "head": {"sha": "h", "ref": "feature"},
                             "base": {"sha": "b", "ref": "main"}}
        pr = fetch_pr(Client(), "connection", "owner/repo", 7)
        self.assertEqual((pr["repoId"], pr["head"], pr["base"]), (5, "h", "b"))

    def test_manual_review_and_foreign_pending_are_not_receipts(self):
        from bootstrap.paperclip_review import classify_reviews
        manual = {"id": 2, "state": "APPROVED", "user": {"id": 9, "login": "bot"},
                  "commit_id": "h", "body": "manual"}
        self.assertEqual(classify_reviews([manual], 9, "bot", "h", "marker"), "manual")
        pending = {"id": 3, "state": "PENDING", "user": {"id": 9, "login": "bot"},
                   "commit_id": "h", "body": ""}
        self.assertEqual(classify_reviews([pending], 9, "bot", "h", "marker"), "conflict")

    def test_other_account_pending_does_not_conflict(self):
        from bootstrap.paperclip_review import classify_reviews
        review = {"id": 3, "state": "PENDING", "user": {"id": 7, "login": "other"},
                  "commit_id": "h", "body": ""}
        self.assertIsNone(classify_reviews([review], 9, "bot", "h", "marker"))

    def test_unknown_publisher_review_state_fails_closed(self):
        from bootstrap.paperclip_review import classify_reviews
        review = {"id": 3, "state": "NEWSTATE", "user": {"id": 9, "login": "bot"},
                  "commit_id": "h", "body": ""}
        with self.assertRaises(ReviewError):
            classify_reviews([review], 9, "bot", "h", "marker")

    def test_preflight_rejects_head_or_base_drift_and_policy_change(self):
        from bootstrap.paperclip_review import validate_pinned_pr
        policy = {"authors": ["author"], "repoFilter": [], "assignmentLogin": "assignee"}
        pr = {"repo": "owner/repo", "repoId": 1, "number": 1, "head": "h", "base": "b",
              "headRef": "feature", "baseRef": "main", "author": "author",
              "state": "open", "draft": False, "assignees": ["assignee"]}
        validate_pinned_pr(policy, pr, dict(pr))
        with self.assertRaises(ReviewError):
            validate_pinned_pr(policy, pr, dict(pr, base="new"))
        with self.assertRaises(ReviewError):
            validate_pinned_pr(policy, pr, dict(pr, author="other"))
        with self.assertRaises(ReviewError):
            validate_pinned_pr(policy, dict(pr, authorId=8), dict(pr, authorId=9))

    def test_review_history_refuses_missing_publisher_commit_or_wrong_id(self):
        from bootstrap.paperclip_review import classify_reviews
        review = {"id": 1, "state": "COMMENTED", "user": {"id": 9, "login": "bot"},
                  "body": "review"}
        with self.assertRaises(ReviewError):
            classify_reviews([review], 9, "bot", "h", "marker")
        review["commit_id"] = "h"
        review["user"]["login"] = "different"
        with self.assertRaises(ReviewError):
            classify_reviews([review], 9, "bot", "h", "marker")

    def test_unused_check_metadata_does_not_gate_review_output(self):
        from bootstrap.paperclip_review import render_summary
        result = {"verdict": "COMMENT", "coverage": "diff", "findings": [], "reviewedHead": "h", "reviewedBase": "b",
                  "checks": [{"command": "test", "outcome": "not run"}]}
        pr = {"repo": "owner/repo", "number": 1, "head": "h", "base": "b", "author": "author"}
        body = render_summary(result, pr, "publisher")[1]
        self.assertNotIn("## Checks", body)
        result["checks"][0]["reason"] = "dependencies unavailable"
        self.assertEqual(render_summary(result, pr, "publisher")[1], body)

    def test_finding_reference_must_be_repository_relative(self):
        from bootstrap.paperclip_review import render_summary
        result = {"verdict": "COMMENT", "coverage": "diff", "reviewedHead": "h", "reviewedBase": "b",
                  "checks": [{"command": "test", "outcome": "passed"}],
                  "findings": [{"classification": "blocking", "path": "../secret", "line": 1,
                                "evidence": "broken", "correction": "fix"}]}
        pr = {"repo": "owner/repo", "number": 1, "head": "h", "base": "b", "author": "author"}
        with self.assertRaises(ReviewError):
            render_summary(result, pr, "publisher")

    def test_same_agent_route_is_rejected_including_overrides(self):
        config = json.loads(EXAMPLE.read_text())
        config["repoOverrides"] = {"owner/repo": {"reviewerAgentId": config["expertAgentId"]}}
        with self.assertRaises(ReviewError):
            validate_config(config)

    def test_repository_search_fails_when_exact_name_is_not_unique(self):
        from bootstrap.paperclip_review import fetch_pr
        class Client:
            def call_tool(self, connection, name, params, key):
                return "i", {"total_count": 2, "incomplete_results": False, "items": [
                    {"id": 1, "full_name": "owner/repo"},
                    {"id": 2, "full_name": "OWNER/REPO"}]}
        with self.assertRaises(ReviewError):
            fetch_pr(Client(), "connection", "owner/repo", 1)

    def test_empty_repo_filter_allows_repos_but_empty_author_list_denies(self):
        pr = {"repo": "owner/repo", "author": "author", "state": "open",
              "draft": False, "assignees": ["assignee"]}
        self.assertTrue(allowed_pr({"authors": ["author"], "repoFilter": [],
                                    "assignmentLogin": "assignee"}, pr))
        self.assertFalse(allowed_pr({"authors": [], "repoFilter": [],
                                     "assignmentLogin": "assignee"}, pr))

    def test_invalid_filter_is_not_treated_as_allow_all(self):
        with self.assertRaises(ReviewError):
            allowed_pr({"authors": ["author"], "repoFilter": None,
                        "assignmentLogin": "assignee"}, {})

    def test_filter_and_assignment_use_metadata_not_ci_or_review_request(self):
        policy = {"authors": ["author"], "repoFilter": ["owner/repo"],
                  "assignmentLogin": "assignee"}
        pr = {"repo": "owner/repo", "author": "author", "state": "open",
              "draft": False, "assignees": ["assignee"]}
        self.assertTrue(allowed_pr(policy, pr))
        pr["repo"] = "owner/other"
        self.assertFalse(allowed_pr(policy, pr))

    def test_run_binding_prefers_native_issue_and_checks_status(self):
        run = {"id": "run", "companyId": "company", "agentId": "agent",
               "status": "succeeded", "nativeIssueId": "wrong",
               "issueId": "task"}
        with self.assertRaises(ReviewError):
            validate_run(run, "run", "company", "agent", "task", "succeeded")

    def test_result_requires_latest_revision_and_server_writer_run(self):
        task = {"id": "review", "companyId": "company", "parentId": "expert",
                "assigneeAgentId": "reviewer", "status": "done"}
        revision = {"id": "rev", "issueId": "review", "key": "result",
                    "companyId": "company", "isLatest": True, "latestRevisionId": "rev",
                    "createdByAgentId": "reviewer", "createdByUserId": None,
                    "createdByRunId": "run"}
        run = {"id": "run", "companyId": "company", "agentId": "reviewer",
               "issueId": "review", "status": "succeeded"}
        validate_result_revision(task, revision, run, "company", "expert", "reviewer",
                                 "result", "rev")
        revision["createdByAgentId"] = "other"
        with self.assertRaises(ReviewError):
            validate_result_revision(task, revision, run, "company", "expert", "reviewer",
                                     "result", "rev")

    def test_publication_key_ignores_base_and_changes_with_head(self):
        first = publication_key("company", "repo", 7, "head-1", 42)
        self.assertEqual(first, publication_key("company", "repo", 7, "head-1", 42))
        self.assertNotEqual(first, publication_key("company", "repo", 7, "head-2", 42))
        self.assertLessEqual(len(first), 64)

    def test_publication_key_accepts_numeric_repository_id(self):
        self.assertEqual(publication_key("company", 99, 7, "head", 42),
                         publication_key("company", "99", 7, "head", 42))

    def test_publisher_identity_requires_numeric_id_and_login(self):
        validate_publisher_identity({"id": 42, "login": "publisher"}, 42, "publisher")
        with self.assertRaises(ReviewError):
            validate_publisher_identity({"id": 43, "login": "publisher"}, 42, "publisher")

    def test_ledger_requires_company_project_and_no_assignee(self):
        issue = {"companyId": "company", "projectId": "project",
                 "assigneeAgentId": None, "assigneeUserId": None}
        validate_ledger_issue(issue, "company", "project")
        issue["assigneeUserId"] = "someone"
        with self.assertRaises(ReviewError):
            validate_ledger_issue(issue, "company", "project")

    def test_config_example_denies_all_and_validates(self):
        config = json.loads(EXAMPLE.read_text())
        validate_config(config)
        self.assertEqual(config["authors"], [])
        self.assertEqual(config["repoFilter"], [])
        self.assertTrue(config["expertAgentId"])
        self.assertTrue(config["reviewerAgentId"])

    def test_malformed_config_and_secret_field_fail_closed(self):
        config = json.loads(EXAMPLE.read_text())
        config["repoFilter"] = None
        with self.assertRaises(ReviewError):
            validate_config(config)
        config["repoFilter"] = []
        config["apiKey"] = "not-a-real-secret"
        with self.assertRaises(ReviewError):
            validate_config(config)

    def test_malformed_repo_override_is_rejected(self):
        config = json.loads(EXAMPLE.read_text())
        config["repoOverrides"] = {"owner/repo": {"reviewerAgentId": None}}
        with self.assertRaises(ReviewError):
            validate_config(config)

    def test_cli_rejects_duplicate_config_keys_without_echoing_contents(self):
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / "config.json"
            config.write_text('{"authors": [], "authors": ["placeholder"]}')
            result = subprocess.run(
                [sys.executable, "-B", "-m", "bootstrap.paperclip_review", "routine",
                 "--config", str(config)],
                capture_output=True, text=True, cwd=ROOT, check=False,
            )
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("placeholder", result.stdout + result.stderr)

    def test_routine_cli_prints_paused_requests_without_running_them(self):
        result = subprocess.run(
            [sys.executable, "-B", "-m", "bootstrap.paperclip_review", "routine", "--config", str(EXAMPLE)],
            capture_output=True, text=True, cwd=ROOT, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        requests = json.loads(result.stdout)
        routine = requests["routine"]
        self.assertEqual(routine["method"], "POST")
        self.assertEqual(routine["body"]["status"], "paused")
        self.assertEqual(routine["body"]["concurrencyPolicy"], "coalesce_if_active")
        self.assertEqual(routine["body"]["catchUpPolicy"], "skip_missed")
        self.assertEqual(routine["body"]["activityGatePolicy"], "always")
        self.assertEqual(routine["body"]["activityGateScope"], "company")
        trigger = requests["trigger"]
        self.assertEqual(trigger["method"], "POST")
        self.assertEqual(trigger["body"],
                         {"kind": "schedule", "cronExpression": "*/3 * * * *",
                          "timezone": "UTC", "enabled": False})


if __name__ == "__main__":
    unittest.main()
