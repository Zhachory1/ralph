"""Exercise bounded native waits for uncertain maintenance publication."""

import copy
import io
import json
import subprocess
import unittest
from contextlib import redirect_stdout, redirect_stderr
from datetime import datetime, timedelta, timezone
from unittest.mock import mock_open, patch

from bootstrap import paperclip_maintain as maintain
from bootstrap.paperclip_client import ProtocolError
from evals import test_paperclip_maintain_workflow as fakes


class ReadbackTest(unittest.TestCase):
    workflow = fakes.WorkflowTest.workflow
    actionable = fakes.WorkflowTest.actionable
    start_writer = fakes.WorkflowTest.start_writer
    prepared = fakes.WorkflowTest.prepared

    def setUp(self):
        self.native, self.github, self.git = fakes.Native(), fakes.GitHub(), fakes.Git()
        self.git.github = self.github
        self.start_writer(material=False)
        self.prepared(material=False)
        self.task = self.native.task
        self.native.tasks[self.task]["executionPolicy"] = {
            "mode": "normal", "commentRequired": False, "stages": [], "maxReviewRounds": 2}
        update = self.native.update_issue

        def monitor_update(task, body):
            if "expectedExecutionPolicy" not in body:
                return update(task, body)
            issue = self.native.tasks[task]
            if issue.get("executionPolicy") != body["expectedExecutionPolicy"]:
                raise ProtocolError("Stale policy")
            self.native.updates.append((task, copy.deepcopy(body)))
            issue["executionPolicy"] = copy.deepcopy(body["executionPolicy"])
            issue["monitorNextCheckAt"] = body["executionPolicy"]["monitor"]["nextCheckAt"]
            return self.native.get_issue(task)

        self.native.update_issue = monitor_update

    def pending_reply(self):
        self.github.reject_reply = True
        with self.assertRaises(maintain.PublicationPending):
            self.workflow().finish()

    def wake(self):
        task = self.native.tasks[self.task]
        monitor = task["executionPolicy"].pop("monitor")
        monitor.update(status="triggered", attemptCount=task.get("monitorAttemptCount", 0) + 1,
                       externalRef="[redacted]")
        task["monitorAttemptCount"] = monitor["attemptCount"]
        task["executionState"] = {"monitor": monitor}
        task["monitorNextCheckAt"] = None
        self.native.runs[self.native.run]["status"] = "succeeded"
        self.native.actor(self.task, "builder", "wake-" + str(monitor["attemptCount"]))

    def test_delayed_push_waits_then_confirms_without_resend(self):
        def delayed_push(workspace, prepared):
            self.git.calls.append("push")

        self.git.push = delayed_push
        with self.assertRaises(maintain.PublicationPending):
            self.workflow().finish()
        result = self.workflow().wait_for_readback()
        self.assertEqual(result["status"], "waiting")
        self.assertEqual(result["nextCheckAt"], self.native.tasks[self.task]["monitorNextCheckAt"])
        self.assertEqual(self.native.tasks[self.task]["status"], "in_progress")
        self.wake()
        self.github.pr["head"]["sha"] = "candidate"
        self.workflow().finish()
        self.assertEqual(self.git.calls.count("push"), 1)
        self.assertEqual(len(self.github.replies), 1)
        self.assertTrue(self.github.resolved)

    def test_delayed_reply_confirms_and_continues_without_second_post(self):
        payloads = []

        def delayed_reply(payload):
            payloads.append(copy.deepcopy(payload))
            raise maintain.MaintenanceError("Response lost")

        self.github.post_reply = delayed_reply
        with self.assertRaises(maintain.PublicationPending):
            self.workflow().finish()
        self.workflow().wait_for_readback()
        self.wake()
        payload = payloads[0]
        self.github.replies.append({
            "id": 100, "body": payload["body"], "user": {"id": 9, "login": "publisher"},
            "in_reply_to_id": 41, "pull_request_url": "https://api.github.com/repos/owner/repo/pulls/1"})
        self.workflow().finish()
        self.assertEqual(len(payloads), 1)
        self.assertTrue(self.github.resolved)

    def test_unpublished_push_remains_pending_through_first_wake(self):
        self.git.push = lambda *args: self.git.calls.append("push")
        with patch.object(self.github, "contains", side_effect=maintain.MaintenanceError("Unknown commit")):
            with self.assertRaises(maintain.PublicationPending):
                self.workflow().finish()
            self.workflow().wait_for_readback()
            self.wake()
            with self.assertRaises(maintain.PublicationPending):
                self.workflow().finish()
            self.assertEqual(self.workflow().wait_for_readback()["status"], "waiting")
        self.assertEqual(self.git.calls.count("push"), 1)

    def test_checker_keeps_unpublished_push_pending_without_comparing_candidate(self):
        self.git.push = lambda *args: self.git.calls.append("push")
        with self.assertRaises(maintain.PublicationPending):
            self.workflow().finish()
        self.native.runs[self.native.run]["status"] = "succeeded"
        self.native.actor("readback-tick", "routine", "run-readback-tick")
        with patch.object(self.github, "contains", side_effect=maintain.MaintenanceError("Unknown commit")):
            result = self.workflow().poll()
        self.assertEqual(result["status"], "complete")
        self.assertEqual(result["jobs"], [{"status": "unknown"}])
        self.assertEqual(self.git.calls.count("push"), 1)

    def test_conflicting_receipt_is_not_classified_as_pending(self):
        post = self.github.post_reply

        def wrong_association(payload):
            result = post(payload)
            self.github.replies[-1]["pull_request_url"] = "https://api.github.com/repos/owner/repo/pulls/99"
            return result

        self.github.post_reply = wrong_association
        with self.assertRaises(maintain.MaintenanceError) as error:
            self.workflow().finish()
        self.assertNotIsInstance(error.exception, maintain.PublicationPending)
        self.assertTrue(any(effect["status"] == "unknown" for effect in self.native.slot()["effects"].values()))
        self.assertFalse(any("executionPolicy" in body for _, body in self.native.updates))

    def test_checker_confirmation_before_wait_setup_returns_confirmed_continuation(self):
        self.git.push = lambda *args: self.git.calls.append("push")
        with self.assertRaises(maintain.PublicationPending):
            self.workflow().finish()
        writer_run = self.native.run
        self.github.pr["head"]["sha"] = "candidate"
        self.native.actor("readback-tick", "routine", "run-readback-tick")
        self.workflow().poll()
        self.native.actor(self.task, "builder", writer_run)
        self.assertEqual(self.workflow().wait_for_readback()["status"], "confirmed")
        self.workflow().finish()
        self.assertEqual(self.git.calls.count("push"), 1)
        self.assertEqual(len(self.github.replies), 1)
        self.assertEqual(self.native.tasks[self.task]["status"], "done")

    def test_acknowledged_reply_not_yet_readable_waits_without_second_post(self):
        visible = []

        def runner(args, **kwargs):
            if args[-1].endswith("/comments/100"):
                if visible:
                    return subprocess.CompletedProcess(args, 0, json.dumps(self.github.replies[0]), "")
                return subprocess.CompletedProcess(args, 1, '{"message":"Not Found","status":"404"}', "")
            self.assertIn("/pulls/1/comments?", args[-1])
            return subprocess.CompletedProcess(args, 0, "[]", "")

        gh = maintain.GitHubCLI(runner=runner, env={
            "PAPERCLIP_GITHUB_BROKER_URL": "https://broker.example",
            "PAPERCLIP_GITHUB_BROKER_TOKEN": "placeholder",
            "PAPERCLIP_GITHUB_LAUNCHER_DIR": "/launcher"})
        self.github.find_reply = gh.find_reply
        with self.assertRaises(maintain.PublicationPending):
            self.workflow().finish()
        self.workflow().wait_for_readback()
        self.wake()
        visible.append(True)
        self.workflow().finish()
        self.assertEqual(len(self.github.replies), 1)
        self.assertTrue(self.github.resolved)

    def test_reply_permission_failure_does_not_fall_back_to_listing(self):
        calls = []

        def runner(args, **kwargs):
            calls.append(args[-1])
            return subprocess.CompletedProcess(args, 1, '{"message":"Forbidden","status":"403"}', "")

        gh = maintain.GitHubCLI(runner=runner, env={
            "PAPERCLIP_GITHUB_BROKER_URL": "https://broker.example",
            "PAPERCLIP_GITHUB_BROKER_TOKEN": "placeholder",
            "PAPERCLIP_GITHUB_LAUNCHER_DIR": "/launcher"})
        with self.assertRaises(maintain.MaintenanceError):
            gh.find_reply({"kind": "thread", "repo": "owner/repo"}, 100)
        self.assertEqual(calls, ["repos/owner/repo/pulls/comments/100"])

    def test_checker_confirmation_cas_race_keeps_following_effect_waitable(self):
        self.git.push = lambda *args: self.git.calls.append("push")
        with self.assertRaises(maintain.PublicationPending):
            self.workflow().finish()
        self.github.pr["head"]["sha"] = "candidate"
        self.github.reject_reply = True
        update, raced = self.native.update_document, []

        def checker_wins(task, key, body, revision):
            if key.startswith("maint1-") and not raced:
                raced.append(True)
                owner = self.native.task, self.native.agent, self.native.run
                self.native.actor("checker-race", "routine", "run-checker-race")
                self.workflow().poll()
                self.native.actor(*owner)
            return update(task, key, body, revision)

        with patch.object(self.native, "update_document", side_effect=checker_wins):
            with self.assertRaises(maintain.PublicationPending):
                self.workflow().finish()
        self.assertTrue(raced)
        self.assertEqual(self.workflow().wait_for_readback()["status"], "waiting")
        self.assertEqual(self.git.calls.count("push"), 1)

    def test_known_id_fallback_preserves_body_and_publisher_conflicts(self):
        for conflict in ("body", "publisher"):
            with self.subTest(conflict=conflict):
                self.setUp()
                gh = object.__new__(maintain.GitHubCLI)

                def not_found(path):
                    raise maintain.GitHubNotFound("Not yet readable")

                gh._rest = not_found
                gh._pages = lambda endpoint: copy.deepcopy(self.github.replies)
                self.github.find_reply = gh.find_reply
                post = self.github.post_reply

                def conflicting_reply(payload):
                    result = post(payload)
                    if conflict == "body":
                        self.github.replies[-1]["body"] = "Conflicting receipt"
                    else:
                        self.github.replies[-1]["user"] = {"id": 10, "login": "other"}
                    return result

                self.github.post_reply = conflicting_reply
                with self.assertRaises(maintain.MaintenanceError) as error:
                    self.workflow().finish()
                self.assertNotIsInstance(error.exception, maintain.PublicationPending)
                self.assertFalse(any("executionPolicy" in body for _, body in self.native.updates))

    def test_policy_cas_and_monitor_bounds_survive_wakes(self):
        self.pending_reply()
        original = copy.deepcopy(self.native.tasks[self.task]["executionPolicy"])
        first = self.workflow().wait_for_readback()
        body = self.native.updates[-1][1]
        monitor = body["executionPolicy"]["monitor"]
        self.assertEqual(body["expectedExecutionPolicy"], original)
        self.assertEqual({k: v for k, v in body["executionPolicy"].items() if k != "monitor"}, original)
        self.assertEqual(monitor["maxAttempts"], 3)
        self.assertEqual(monitor["externalRef"], self.native.slot()["active"]["current"])
        self.assertIn("yield", first["ownerAction"].lower())
        self.assertIn("in_progress", first["ownerAction"])
        self.assertIn("Do not record", first["ownerAction"])
        self.assertIn("mark it done", first["ownerAction"])
        self.assertIn("in_progress", monitor["notes"])
        self.assertNotIn("status", body)
        timeout = monitor["timeoutAt"]
        before = len(self.native.updates)
        self.assertEqual(self.workflow().wait_for_readback()["nextCheckAt"], first["nextCheckAt"])
        self.assertEqual(len(self.native.updates), before)
        for _ in range(2):
            self.wake()
            with self.assertRaises(maintain.PublicationPending):
                self.workflow().finish()
            self.workflow().wait_for_readback()
            self.assertEqual(self.native.tasks[self.task]["executionPolicy"]["monitor"]["timeoutAt"], timeout)
        self.wake()
        with self.assertRaises(maintain.MaintenanceError):
            self.workflow().wait_for_readback()

    def test_expired_and_unrelated_monitors_fail_closed(self):
        self.pending_reply()
        self.workflow().wait_for_readback()
        self.wake()
        state = self.native.tasks[self.task]["executionState"]["monitor"]
        state["timeoutAt"] = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
        with self.assertRaises(maintain.MaintenanceError):
            self.workflow().wait_for_readback()
        state["serviceName"] = "other-service"
        with self.assertRaises(maintain.MaintenanceError):
            self.workflow().wait_for_readback()

    def test_existing_unrelated_policy_monitor_is_not_overwritten(self):
        self.pending_reply()
        self.native.tasks[self.task]["executionPolicy"]["monitor"] = {
            "kind": "external_service", "serviceName": "other", "externalRef": "other"}
        before = len(self.native.updates)
        with self.assertRaises(maintain.MaintenanceError):
            self.workflow().wait_for_readback()
        self.assertEqual(len(self.native.updates), before)

    def test_cas_conflict_or_invalid_acknowledgement_does_not_claim_waiting(self):
        self.pending_reply()
        with patch.object(self.native, "update_issue", side_effect=ProtocolError("Stale policy")):
            with self.assertRaises(ProtocolError):
                self.workflow().wait_for_readback()
        update = self.native.update_issue

        def bad_ack(task, body):
            result = update(task, body)
            result["assigneeUserId"] = "human"
            return result

        with patch.object(self.native, "update_issue", side_effect=bad_ack):
            with self.assertRaises(maintain.MaintenanceError):
                self.workflow().wait_for_readback()

    def test_failed_readback_does_not_resend_or_schedule(self):
        self.pending_reply()
        with patch.object(self.github, "find_reply", side_effect=ProtocolError("Read denied")):
            with self.assertRaises(ProtocolError):
                self.workflow().finish()
        self.assertEqual(len(self.github.replies), 0)
        self.assertFalse(any("executionPolicy" in body for _, body in self.native.updates))

    def test_human_change_after_patch_snapshot_prevents_waiting_claim(self):
        for change in ("blocked", "reassigned", "question"):
            with self.subTest(change=change):
                self.setUp()
                self.pending_reply()
                update = self.native.update_issue

                def intervene(task, body):
                    result = update(task, body)
                    if change == "blocked":
                        self.native.tasks[task]["status"] = "blocked"
                    elif change == "reassigned":
                        self.native.tasks[task]["assigneeAgentId"] = "expert"
                    else:
                        self.native.interactions["human"] = {
                            "id": "human", "issueId": task, "status": "pending", "kind": "question"}
                    return result

                with patch.object(self.native, "update_issue", side_effect=intervene):
                    with self.assertRaises(maintain.MaintenanceError):
                        self.workflow().wait_for_readback()
                self.assertFalse(any("status" in body for _, body in self.native.updates[-1:]))

    def test_monitor_removed_or_replaced_after_patch_prevents_waiting_claim(self):
        for change in ("removed", "replaced"):
            with self.subTest(change=change):
                self.setUp()
                self.pending_reply()
                update = self.native.update_issue

                def intervene(task, body):
                    result = update(task, body)
                    if change == "removed":
                        self.native.tasks[task]["executionPolicy"].pop("monitor")
                        self.native.tasks[task]["monitorNextCheckAt"] = None
                    else:
                        self.native.tasks[task]["executionPolicy"]["monitor"]["serviceName"] = "other-service"
                    return result

                with patch.object(self.native, "update_issue", side_effect=intervene):
                    with self.assertRaises(maintain.MaintenanceError):
                        self.workflow().wait_for_readback()

    def test_changed_pr_pins_prevent_monitor(self):
        self.pending_reply()
        self.github.pr["base"]["sha"] = "changed"
        before = len(self.native.updates)
        with self.assertRaises(maintain.MaintenanceError):
            self.workflow().wait_for_readback()
        self.assertEqual(len(self.native.updates), before)

    def test_human_intervention_prevents_monitor_update(self):
        self.pending_reply()
        for change in ("blocked", "reassigned", "question"):
            with self.subTest(change=change):
                task = self.native.tasks[self.task]
                if change == "blocked":
                    task["status"] = "blocked"
                elif change == "reassigned":
                    task["assigneeAgentId"] = "expert"
                else:
                    self.native.interactions["human"] = {
                        "id": "human", "issueId": self.task, "status": "pending", "kind": "question"}
                before = len(self.native.updates)
                with self.assertRaises(maintain.MaintenanceError):
                    self.workflow().wait_for_readback()
                self.assertEqual(len(self.native.updates), before)
                task.update(status="in_progress", assigneeAgentId="builder")
                self.native.interactions.clear()

    def test_not_sent_is_not_pending(self):
        self.git.push = lambda *args: (_ for _ in ()).throw(maintain.DispatchNotStarted("not sent"))
        with self.assertRaises(maintain.MaintenanceError) as error:
            self.workflow().finish()
        self.assertNotIsInstance(error.exception, maintain.PublicationPending)
        self.assertFalse(any("executionPolicy" in body for _, body in self.native.updates))

    def test_cli_returns_structured_waiting(self):
        self.github.reject_reply = True
        workflow = self.workflow()
        output, errors = io.StringIO(), io.StringIO()
        with patch("builtins.open", mock_open(read_data=json.dumps(self.native.config))), \
                patch.dict("os.environ", {"PAPERCLIP_API_URL": "http://example", "PAPERCLIP_API_KEY": "test",
                                          "PAPERCLIP_RUN_ID": "run-builder"}), \
                patch.object(maintain, "PaperclipClient"), \
                patch.object(maintain, "GitHubCLI"), \
                patch.object(maintain, "MaintenanceWorkflow", return_value=workflow), \
                redirect_stdout(output), redirect_stderr(errors):
            result = maintain.main(["finish", "--config", "config.json"])
        self.assertEqual(result, 0)
        self.assertEqual(json.loads(output.getvalue())["status"], "waiting")
        self.assertEqual(errors.getvalue(), "")

    def test_cli_continues_original_command_after_checker_confirmation(self):
        workflow = self.workflow()
        output, errors = io.StringIO(), io.StringIO()
        with patch("builtins.open", mock_open(read_data=json.dumps(self.native.config))), \
                patch.dict("os.environ", {"PAPERCLIP_API_URL": "http://example", "PAPERCLIP_API_KEY": "test",
                                          "PAPERCLIP_RUN_ID": "run-builder"}), \
                patch.object(maintain, "PaperclipClient"), patch.object(maintain, "GitHubCLI"), \
                patch.object(maintain, "MaintenanceWorkflow", return_value=workflow), \
                patch.object(workflow, "finish", side_effect=[
                    maintain.PublicationPending("Pending"), {"status": "settled"}]) as finish, \
                patch.object(workflow, "wait_for_readback", return_value={"status": "confirmed"}), \
                redirect_stdout(output), redirect_stderr(errors):
            result = maintain.main(["finish", "--config", "config.json"])
        self.assertEqual(result, 0)
        self.assertEqual(finish.call_count, 2)
        self.assertEqual(json.loads(output.getvalue())["status"], "settled")
        self.assertEqual(errors.getvalue(), "")
