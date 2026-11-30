"""Exercise direct review admission without native or GitHub writes."""

import json
import unittest
from copy import deepcopy
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from bootstrap import paperclip_direct as direct
from bootstrap.paperclip_client import ProtocolError
from evals.test_paperclip_review import NativeFake
from evals import test_paperclip_maintain_workflow as maintenance_fakes


class ReadOnlyGitHub:
    def __init__(self):
        self.pr = {
            "number": 7, "state": "open", "draft": False,
            "user": {"login": "author", "id": 7},
            "assignees": [{"login": "publisher"}],
            "head": {"sha": "head", "ref": "feature"},
            "base": {"sha": "base", "ref": "main",
                     "repo": {"id": 5, "full_name": "owner/repo"}},
        }
        self.reviews = []
        self.reads = 0

    def identity(self):
        return {"id": 9, "login": "publisher"}

    def read_pr(self, repo, number):
        self.reads += 1
        return deepcopy(self.pr)

    def _pages(self, endpoint):
        return deepcopy(self.reviews)


class DirectReviewAdmissionTest(unittest.TestCase):
    def setUp(self):
        self.config = {
            "companyId": "company", "projectId": "project", "routineAgentId": "controller",
            "expertAgentId": "expert", "reviewerAgentId": "reviewer",
            "gatewayConnectionId": "gateway", "ledgerIssueId": "ledger",
            "assignmentLogin": "publisher", "publisherLogin": "publisher",
            "publisherAccountId": 9, "authors": ["author"], "repoFilter": ["owner/repo"],
        }
        self.github = ReadOnlyGitHub()

    def candidate(self, active=None):
        return direct.review_candidate(self.github, self.config, "owner/repo", 7, active)

    def test_review_routine_is_paused_and_runs_direct_controller(self):
        request = direct.routine_requests("review", self.config, "/private/review.json")
        self.assertEqual(request["checker"]["body"]["adapterConfig"]["args"], [
            direct.os.path.abspath(direct.__file__), "poll", "--flow", "review",
            "--review-config", "/private/review.json"])
        self.assertEqual(request["routine"]["body"]["status"], "paused")
        self.assertFalse(request["trigger"]["body"]["enabled"])

    def test_active_job_is_never_replaced(self):
        self.assertIsNone(self.candidate("task-1"))
        self.assertEqual(self.github.reads, 0)

    def test_new_head_produces_stable_different_job_key(self):
        first = self.candidate()
        self.assertEqual(first, self.candidate())
        self.github.pr["head"]["sha"] = "new-head"
        self.assertNotEqual(first["jobKey"], self.candidate()["jobKey"])

    def test_existing_review_by_publisher_skips_head_before_task(self):
        self.github.reviews = [{"id": 1, "state": "COMMENTED", "body": "human review",
                                "commit_id": "head", "user": {"id": 9, "login": "publisher"}}]
        self.assertIsNone(self.candidate())
        self.github.pr["head"]["sha"] = "new-head"
        self.assertIsNotNone(self.candidate())

    def test_pending_review_blocks_admission(self):
        self.github.reviews = [{"state": "PENDING", "user": {"id": 9, "login": "publisher"}}]
        self.assertIsNone(self.candidate())

    def test_review_identity_mismatch_fails_closed(self):
        self.github.reviews = [{"state": "COMMENTED", "commit_id": "head",
                                "user": {"id": 10, "login": "publisher"}}]
        with self.assertRaises(direct.DirectError):
            self.candidate()

    def test_draft_or_unassigned_pr_is_not_admitted(self):
        self.github.pr["draft"] = True
        self.assertIsNone(self.candidate())
        self.github.pr["draft"] = False
        self.github.pr["assignees"] = []
        self.assertIsNone(self.candidate())

    def test_filtered_repository_is_not_read(self):
        self.config["repoFilter"] = ["another/repo"]
        self.assertIsNone(self.candidate())
        self.assertEqual(self.github.reads, 0)

    def test_changed_pr_during_history_read_fails_closed(self):
        original = self.github._pages

        def move_head(endpoint):
            self.github.pr["head"]["sha"] = "new-head"
            return original(endpoint)

        self.github._pages = move_head
        with self.assertRaises(direct.DirectError):
            self.candidate()

    def test_publisher_identity_mismatch_fails_closed(self):
        self.github.identity = lambda: {"id": 10, "login": "publisher"}
        with self.assertRaises(direct.DirectError):
            self.candidate()


class DirectNativeFake(NativeFake):
    def __init__(self):
        super().__init__()
        self.tasks["tick"]["assigneeUserId"] = None
        self.created = []
        self.interactions = {}

    def list_interactions(self, task):
        return deepcopy(self.interactions.get(task, []))

    def live_runs(self, task):
        return [deepcopy(run) for run in self.runs.values()
                if run["issueId"] == task and run["status"] in ("running", "queued")]

    def get_me(self):
        return dict(super().get_me(), adapterType="process" if self.agent == "routine" else "opencode_local")

    def checkout_issue(self, task_id, agent):
        return self.get_issue(task_id)

    def create_issue(self, company, body):
        self.created.append(deepcopy(body))
        task = super().create_issue(company, body)
        self.tasks[task["id"]]["createdByAgentId"] = self.agent
        self.tasks[task["id"]]["workMode"] = "standard"
        self.tasks[task["id"]]["sourceTrust"] = None
        self.tasks[task["id"]]["assigneeAdapterOverrides"] = body.get("assigneeAdapterOverrides")
        return self.get_issue(task["id"])


class DirectGitHub(ReadOnlyGitHub):
    def __init__(self):
        super().__init__()
        self.posts = []
        self.lose = False

    def open_pr_refs(self, author):
        return [("owner/repo", 7)]

    def _call(self, args, body):
        self.posts.append(deepcopy(body))
        if self.lose:
            raise ProtocolError("unknown")
        self.reviews.append({"id": 11, "state": "APPROVED" if body["event"] == "APPROVE" else "COMMENTED",
                             "user": {"id": 9, "login": "publisher"}, "commit_id": body["commit_id"],
                             "body": body["body"]})
        return {"id": 11}


class DirectWorkflowTest(unittest.TestCase):
    def setUp(self):
        self.config = {
            "companyId": "company", "projectId": "project", "routineAgentId": "routine",
            "expertAgentId": "expert", "reviewerAgentId": "reviewer",
            "gatewayConnectionId": "gateway", "ledgerIssueId": "ledger",
            "assignmentLogin": "publisher", "publisherLogin": "publisher",
            "publisherAccountId": 9, "authors": ["author"], "repoFilter": ["owner/repo"],
        }
        self.client = DirectNativeFake()
        self.github = DirectGitHub()

    def workflow(self, task, agent, run, config_path="/private/review.json"):
        self.client.actor(task, agent, run)
        return direct.DirectReview(self.client, self.github, self.config, config_path)

    def dispatch(self, config_path="/private/review.json"):
        output = self.workflow("tick", "routine", "tick-run", config_path).poll()
        self.assertEqual(output["status"], "complete")
        return output["tasks"][0]

    def result(self):
        return {"verdict": "APPROVE", "coverage": "diff", "findings": [],
                "reviewedHead": "head", "reviewedBase": "base"}

    def test_poll_creates_one_direct_reviewer_and_skips_active(self):
        task = self.dispatch()
        body = self.client.created[0]
        self.assertIsNone(body["parentId"])
        self.assertEqual(body["assigneeAgentId"], "reviewer")
        self.client.tasks["next-tick"] = dict(self.client.tasks["tick"], id="next-tick", status="in_progress")
        self.assertEqual(self.workflow("next-tick", "routine", "next-run").poll()["tasks"], [])
        self.assertEqual(len(self.client.tasks), 4)
        self.assertEqual(self.client.tasks[task]["status"], "todo")

    def test_direct_task_selects_restricted_profile_without_auto(self):
        task = self.dispatch()
        self.assertEqual(self.client.created[0]["assigneeAdapterOverrides"], {
            "adapterConfig": {"extraArgs": ["--agent", "ralph-direct-reviewer"],
                              "dangerouslySkipPermissions": False}})
        self.assertEqual(self.client.tasks[task]["assigneeAdapterOverrides"],
                         self.client.created[0]["assigneeAdapterOverrides"])
        self.assertNotIn("executionWorkspaceSettings", self.client.created[0])

    def test_begin_and_cli_submission_need_no_workspace_or_result_file(self):
        result = dict(self.result(), coverage="Diff includes literal $HOME, `text`, and quotes.")
        with TemporaryDirectory() as folder:
            config_path = Path(folder) / "review.json"
            config_path.write_text(json.dumps(self.config), encoding="utf-8")
            task = self.dispatch(str(config_path))
            self.client.tasks[task]["status"] = "in_progress"
            worker = self.workflow(task, "reviewer", "worker-run", str(config_path))
            self.client.issue_workspace = lambda _: self.fail("review must not consult workspace state")
            ready = worker.begin()
            self.assertEqual(ready["status"], "ready")
            self.assertNotIn("resultPath", ready)
            self.assertIn("<<'RALPH_REVIEW_JSON'", ready["recordCommand"])
            self.assertIn(ready["recordCommand"], self.client.created[0]["description"])
            args = ["record-result", "--review-config", str(config_path)]
            with patch.object(direct, "PaperclipClient", return_value=self.client), \
                    patch.object(direct.maintain, "GitHubCLI", return_value=self.github), \
                    patch.dict(direct.os.environ, {"PAPERCLIP_API_URL": "local", "PAPERCLIP_API_KEY": "fixture",
                                                   "PAPERCLIP_RUN_ID": "worker-run"}):
                for invalid in ("", "[]", '{"verdict":"APPROVE","verdict":"COMMENT"}',
                                '{"x":NaN}', '{"x":1e999}', "{}{}", " " * 65537):
                    with self.subTest(invalid=invalid[:80]), redirect_stderr(StringIO()), \
                            patch.object(direct.sys, "stdin", StringIO(invalid)):
                        self.assertEqual(direct.main(args), 2)
                        self.assertNotIn((task, "direct-result"), self.client.documents)
                        self.assertEqual(self.github.posts, [])
                with patch.object(direct.sys, "stdin", StringIO(json.dumps(result))), redirect_stdout(StringIO()):
                    self.assertEqual(direct.main(args), 0)
        self.assertEqual(json.loads(self.client.documents[task, "direct-result"]["body"]), result)
        self.assertEqual(len(self.github.posts), 1)

    def test_tampered_profile_override_prevents_worker_execution(self):
        task = self.dispatch()
        self.client.tasks[task]["assigneeAdapterOverrides"] = None
        self.client.tasks[task]["status"] = "in_progress"
        with self.assertRaises(direct.DirectError):
            self.workflow(task, "reviewer", "worker-run").record_result(self.result())
        self.assertEqual(self.github.posts, [])

    def test_existing_review_creates_no_task(self):
        self.github.reviews = [{"id": 1, "state": "COMMENTED", "body": "already reviewed",
                                "commit_id": "head", "user": {"id": 9, "login": "publisher"}}]
        self.assertEqual(self.workflow("tick", "routine", "tick-run").poll()["tasks"], [])
        self.assertEqual(self.client.created, [])

    def test_reviewer_posts_exact_result_then_finishes_once(self):
        task = self.dispatch()
        self.client.tasks[task]["status"] = "in_progress"
        worker = self.workflow(task, "reviewer", "worker-run")
        self.assertEqual(worker.record_result(self.result())["status"], "submitted")
        self.assertEqual(len(self.github.posts), 1)
        self.assertEqual(self.client.tasks[task]["status"], "done")

    def test_unknown_intent_never_resends_or_accepts_manual_review(self):
        task = self.dispatch()
        self.client.tasks[task]["status"] = "in_progress"
        worker = self.workflow(task, "reviewer", "worker-run")
        self.github.lose = True
        self.assertEqual(worker.record_result(self.result())["status"], "submission_unknown")
        self.github.reviews.append({"id": 12, "state": "APPROVED", "body": "manual",
                                    "commit_id": "head", "user": {"id": 9, "login": "publisher"}})
        self.github.lose = False
        self.assertEqual(worker.record_result(self.result())["status"], "submission_unknown")
        self.assertEqual(len(self.github.posts), 1)
        self.assertNotEqual(self.client.tasks[task]["status"], "done")

    def test_unknown_intent_finishes_only_after_exact_readback(self):
        task = self.dispatch()
        self.client.tasks[task]["status"] = "in_progress"
        worker = self.workflow(task, "reviewer", "worker-run")
        self.github.lose = True
        self.assertEqual(worker.record_result(self.result())["status"], "submission_unknown")
        posted = self.github.posts[0]
        self.github.reviews.append({"id": 12, "state": "APPROVED", "body": posted["body"],
                                    "commit_id": "head", "user": {"id": 9, "login": "publisher"}})
        self.assertEqual(worker.record_result(self.result())["status"], "submitted")
        self.assertEqual(len(self.github.posts), 1)
        self.assertEqual(self.client.tasks[task]["status"], "done")

    def test_saved_file_based_plan_and_unknown_intent_keep_original_revisions(self):
        controller = self.workflow("tick", "routine", "tick-run")
        make_plan = controller._plan
        with patch.object(controller, "_plan", side_effect=lambda candidate, **_: make_plan(candidate, legacy=True)):
            task = controller.poll()["tasks"][0]
        self.client.tasks[task]["status"] = "in_progress"
        worker = self.workflow(task, "reviewer", "worker-run")
        self.assertNotIn("resultPath", worker.begin())
        self.github.lose = True
        self.assertEqual(worker.record_result(self.result())["status"], "submission_unknown")
        saved = {key: deepcopy(self.client.documents[task, key])
                 for key in ("plan", "direct-result", "direct-intent")}
        self.assertIn("Write JSON to the returned result path", saved["plan"]["body"])
        self.assertEqual(worker.begin()["status"], "submission_unknown")
        posted = self.github.posts[0]
        self.github.reviews.append({"id": 12, "state": "APPROVED", "body": posted["body"],
                                    "commit_id": "head", "user": {"id": 9, "login": "publisher"}})
        self.assertEqual(worker.begin(), {"status": "submitted", "reviewId": 12})
        self.assertEqual(len(self.github.posts), 1)
        self.assertEqual({key: self.client.documents[task, key] for key in saved}, saved)

    def test_unknown_create_replays_stable_native_key_without_duplicate(self):
        original = self.client.create_issue
        def lose_ack(company, body):
            original(company, body)
            raise ProtocolError("unknown")
        self.client.create_issue = lose_ack
        self.assertEqual(self.workflow("tick", "routine", "tick-run").poll()["status"], "partial")
        self.client.create_issue = original
        self.client.tasks["next-tick"] = dict(self.client.tasks["tick"], id="next-tick", status="in_progress")
        output = self.workflow("next-tick", "routine", "next-run").poll()
        self.assertEqual(output["status"], "complete")
        self.assertEqual(len(output["tasks"]), 1)
        self.assertEqual(self.client.created[0], self.client.created[1])
        self.assertEqual(len(self.client.issue_keys), 1)

    def test_stale_backlog_is_cancelled_and_new_head_dispatched(self):
        task = self.dispatch()
        self.client.tasks[task]["status"] = "backlog"
        self.github.pr["head"]["sha"] = "new-head"
        self.client.tasks["next-tick"] = dict(self.client.tasks["tick"], id="next-tick", status="in_progress")
        output = self.workflow("next-tick", "routine", "next-run").poll()
        self.assertEqual(output["status"], "complete")
        self.assertEqual(self.client.tasks[task]["status"], "cancelled")
        self.assertEqual(len(output["tasks"]), 1)
        self.assertNotEqual(output["tasks"][0], task)

    def test_unknown_create_recovery_cancels_stale_backlog_before_new_head(self):
        original = self.client.create_issue
        def lose_ack(company, body):
            original(company, body)
            raise ProtocolError("unknown")
        self.client.create_issue = lose_ack
        self.assertEqual(self.workflow("tick", "routine", "tick-run").poll()["status"], "partial")
        old_task = self.client.issue_keys[self.client.created[0]["idempotencyKey"]]
        self.client.create_issue = original
        self.github.pr["head"]["sha"] = "new-head"
        self.client.tasks["next-tick"] = dict(self.client.tasks["tick"], id="next-tick", status="in_progress")
        output = self.workflow("next-tick", "routine", "next-run").poll()
        self.assertEqual(output["status"], "complete")
        self.assertEqual(self.client.tasks[old_task]["status"], "cancelled")
        self.assertEqual(len(output["tasks"]), 1)
        self.assertNotEqual(output["tasks"][0], old_task)

    def test_unassigned_backlog_is_not_activated(self):
        task = self.dispatch()
        self.client.tasks[task]["status"] = "backlog"
        self.github.pr["assignees"] = []
        self.client.tasks["next-tick"] = dict(self.client.tasks["tick"], id="next-tick", status="in_progress")
        output = self.workflow("next-tick", "routine", "next-run").poll()
        self.assertEqual(output["tasks"], [])
        self.assertEqual(self.client.tasks[task]["status"], "cancelled")

    def test_terminal_native_replay_is_not_reactivated(self):
        original = self.client.create_issue
        def lose_ack(company, body):
            task = original(company, body)
            self.client.tasks[task["id"]]["status"] = "done"
            raise ProtocolError("unknown")
        self.client.create_issue = lose_ack
        self.workflow("tick", "routine", "tick-run").poll()
        self.client.create_issue = original
        self.client.tasks["next-tick"] = dict(self.client.tasks["tick"], id="next-tick", status="in_progress")
        output = self.workflow("next-tick", "routine", "next-run").poll()
        self.assertEqual(output["tasks"], [])
        self.assertEqual(next(task["status"] for key, task in self.client.tasks.items()
                              if key.startswith("task-")), "done")

    def test_repository_id_changes_between_slot_and_admission_refuses_dispatch(self):
        original = self.github.read_pr
        def changed_repo(repo, number):
            result = original(repo, number)
            if self.github.reads > 1:
                result["base"]["repo"]["id"] = 6
            return result
        self.github.read_pr = changed_repo
        output = self.workflow("tick", "routine", "tick-run").poll()
        self.assertEqual(output["status"], "partial")
        self.assertEqual(self.client.created, [])

    def test_exact_receipt_reconciles_after_head_and_assignment_move(self):
        task = self.dispatch()
        self.client.tasks[task]["status"] = "in_progress"
        worker = self.workflow(task, "reviewer", "worker-run")
        self.github.lose = True
        self.assertEqual(worker.record_result(self.result())["status"], "submission_unknown")
        posted = self.github.posts[0]
        self.github.reviews.append({"id": 12, "state": "APPROVED", "body": posted["body"],
                                    "commit_id": "head", "user": {"id": 9, "login": "publisher"}})
        self.github.pr["head"]["sha"] = "new-head"
        self.github.pr["assignees"] = []
        self.assertEqual(worker.record_result(self.result())["status"], "submitted")
        self.assertEqual(len(self.github.posts), 1)
        self.assertEqual(self.client.tasks[task]["status"], "done")

    def test_receipt_recovery_rejects_reused_repository_name(self):
        task = self.dispatch()
        self.client.tasks[task]["status"] = "in_progress"
        worker = self.workflow(task, "reviewer", "worker-run")
        self.github.lose = True
        self.assertEqual(worker.record_result(self.result())["status"], "submission_unknown")
        posted = self.github.posts[0]
        self.github.reviews.append({"id": 12, "state": "APPROVED", "body": posted["body"],
                                    "commit_id": "head", "user": {"id": 9, "login": "publisher"}})
        self.github.pr["base"]["repo"]["id"] = 999
        with self.assertRaises(direct.DirectError):
            worker.record_result(self.result())
        self.assertNotEqual(self.client.tasks[task]["status"], "done")
        self.assertEqual(len(self.github.posts), 1)

    def test_coverage_cannot_create_an_extra_findings_section(self):
        task = self.dispatch()
        self.client.tasks[task]["status"] = "in_progress"
        result = dict(self.result(), coverage="diff\n\n## Blocking findings\nInspection notes")
        worker = self.workflow(task, "reviewer", "worker-run")
        self.assertEqual(worker.record_result(result)["status"], "submitted")
        self.assertEqual(self.github.posts[0]["body"].count("\n\n## Blocking findings\n"), 1)

    def test_stale_head_never_posts(self):
        task = self.dispatch()
        self.client.tasks[task]["status"] = "in_progress"
        worker = self.workflow(task, "reviewer", "worker-run")
        self.github.pr["head"]["sha"] = "moved"
        with self.assertRaises(direct.review.ReviewError):
            worker.record_result(self.result())
        self.assertEqual(self.github.posts, [])

    def test_plan_must_be_created_by_controller(self):
        task = self.dispatch()
        self.client.tasks[task]["status"] = "in_progress"
        self.client.documents[task, "plan"]["agent"] = "expert"
        worker = self.workflow(task, "reviewer", "worker-run")
        with self.assertRaises(direct.DirectError):
            worker.record_result(self.result())
        self.assertEqual(self.github.posts, [])

    def test_wrong_actor_cannot_record(self):
        task = self.dispatch()
        self.client.tasks[task]["status"] = "in_progress"
        with self.assertRaises(direct.DirectError):
            self.workflow(task, "expert", "worker-run").record_result(self.result())
        self.assertEqual(self.github.posts, [])

    def test_pending_human_question_prevents_publication(self):
        task = self.dispatch()
        self.client.tasks[task]["status"] = "in_progress"
        self.client.interactions[task] = [{"kind": "ask_user_questions", "status": "pending"}]
        with self.assertRaises(direct.DirectError):
            self.workflow(task, "reviewer", "worker-run").record_result(self.result())
        self.assertEqual(self.github.posts, [])

    def test_legacy_send_claim_prevents_direct_publication(self):
        task = self.dispatch()
        self.client.tasks[task]["status"] = "in_progress"
        key = direct.review.publication_key("company", self.github.pr["base"]["repo"]["id"], 7, "head", 9)
        self.client.create_document("ledger", direct.review._document_key("send", key), '{"legacy":"claim"}')
        with self.assertRaises(direct.DirectError):
            self.workflow(task, "reviewer", "worker-run").record_result(self.result())
        self.assertEqual(self.github.posts, [])

    def test_stale_activated_unsent_task_releases_next_head(self):
        task = self.dispatch()
        self.client.runs["tick-run"]["status"] = "succeeded"
        self.github.pr["head"]["sha"] = "new-head"
        self.client.tasks["tick"]["status"] = "in_progress"
        self.client.actor("tick", "routine", "scan-again")
        result = direct.DirectReview(self.client, self.github, self.config, "/private/review.json").poll()
        self.assertEqual(self.client.tasks[task]["status"], "cancelled")
        self.assertEqual(len(result["tasks"]), 1)
        self.assertNotEqual(result["tasks"][0], task)

    def test_base_change_does_not_start_another_worker_while_old_run_is_live(self):
        task = self.dispatch()
        self.client.tasks[task]["status"] = "in_progress"
        self.workflow(task, "reviewer", "old-worker")
        self.github.pr["base"]["sha"] = "new-base"
        self.client.tasks["next-tick"] = dict(self.client.tasks["tick"], id="next-tick", status="in_progress")
        result = self.workflow("next-tick", "routine", "next-run").poll()
        self.assertEqual(result["tasks"], [])
        self.assertEqual(self.client.tasks[task]["status"], "in_progress")
        self.assertEqual(len(self.client.created), 1)

    def test_base_change_retires_unsent_attempt_before_one_fresh_publication(self):
        old = self.dispatch()
        self.github.pr["base"]["sha"] = "new-base"
        self.client.tasks["next-tick"] = dict(self.client.tasks["tick"], id="next-tick", status="in_progress")
        result = self.workflow("next-tick", "routine", "next-run").poll()
        self.assertEqual(self.client.tasks[old]["status"], "cancelled")
        self.assertEqual(len(result["tasks"]), 1)
        current = result["tasks"][0]
        self.assertEqual(self.client.tasks[current]["status"], "todo")
        with self.assertRaises(direct.DirectError):
            self.workflow(old, "reviewer", "stale-worker").record_result(self.result())
        worker = self.workflow(current, "reviewer", "fresh-worker")
        self.assertEqual(worker.record_result(dict(self.result(), reviewedBase="new-base"))["status"], "submitted")
        self.assertEqual(len(self.github.posts), 1)
        self.github.pr["base"]["sha"] = "newer-base"
        self.client.tasks["last-tick"] = dict(self.client.tasks["tick"], id="last-tick", status="in_progress")
        self.assertEqual(self.workflow("last-tick", "routine", "last-run").poll()["tasks"], [])
        self.assertEqual(len(self.github.posts), 1)
        self.assertEqual(len(self.client.created), 2)

    def test_claim_without_task_intent_does_not_strand_stale_task(self):
        task = self.dispatch()
        self.client.tasks[task]["status"] = "in_progress"
        worker = self.workflow(task, "reviewer", "claim-run")
        worker._claim_send(worker._worker_plan())
        self.client.runs["claim-run"]["status"] = "failed"
        self.client.runs["tick-run"]["status"] = "succeeded"
        self.github.pr["base"]["sha"] = "new-base"
        self.client.tasks["tick"]["status"] = "in_progress"
        result = self.workflow("tick", "routine", "next-scan").poll()
        self.assertEqual(self.client.tasks[task]["status"], "cancelled")
        self.assertEqual(len(result["tasks"]), 1)
        new_worker = self.workflow(result["tasks"][0], "reviewer", "fresh-review")
        self.assertEqual(new_worker.record_result(dict(self.result(), reviewedBase="new-base"))["status"],
                         "submitted")
        self.assertEqual(len(self.github.posts), 1)

    def test_base_change_after_intent_releases_verified_unused_claim(self):
        for at_final_check in (False, True):
            with self.subTest(at_final_check=at_final_check):
                self.setUp()
                task = self.dispatch()
                self.client.tasks[task]["status"] = "in_progress"
                worker = self.workflow(task, "reviewer", "worker-run")
                create = self.client.create_document
                pages = self.github._pages

                def move_after_intent(issue, key, body):
                    doc = create(issue, key, body)
                    if key == "direct-intent" and not at_final_check:
                        self.github.pr["base"]["sha"] = "new-base"
                    return doc

                def move_during_history(endpoint):
                    if at_final_check and (task, "direct-intent") in self.client.documents:
                        self.github.pr["base"]["sha"] = "new-base"
                    return pages(endpoint)

                with patch.object(self.client, "create_document", side_effect=move_after_intent), \
                        patch.object(self.github, "_pages", side_effect=move_during_history):
                    self.assertEqual(worker.record_result(self.result())["status"], "not_sent")
                intent = deepcopy(self.client.documents[task, "direct-intent"])
                proof = deepcopy(self.client.documents[task, "direct-not-sent"])
                self.assertEqual(worker.begin()["status"], "not_sent")
                self.assertEqual(self.github.posts, [])
                self.client.runs["worker-run"]["status"] = "failed"
                self.client.tasks["tick"]["status"] = "in_progress"
                output = self.workflow("tick", "routine", "recover").poll()
                self.assertEqual(self.client.tasks[task]["status"], "cancelled")
                successor, = output["tasks"]
                fresh = self.workflow(successor, "reviewer", "fresh-worker")
                self.assertEqual(fresh.record_result(dict(self.result(), reviewedBase="new-base"))["status"],
                                 "submitted")
                self.assertEqual(len(self.github.posts), 1)
                self.assertEqual(self.client.documents[task, "direct-intent"], intent)
                self.assertEqual(self.client.documents[task, "direct-not-sent"], proof)

    def test_proof_from_another_run_cannot_release_an_unknown_intent(self):
        task = self.dispatch()
        self.client.tasks[task]["status"] = "in_progress"
        worker = self.workflow(task, "reviewer", "sender")
        self.github.lose = True
        self.assertEqual(worker.record_result(self.result())["status"], "submission_unknown")
        self.client.runs["sender"]["status"] = "failed"
        self.workflow(task, "reviewer", "different-run")
        intent = self.client.documents[task, "direct-intent"]
        self.client.create_document(task, "direct-not-sent", direct._encoded(
            {"intentRevisionId": intent["latestRevisionId"], "reason": "pin_rejected_before_post"}))
        self.client.runs["different-run"]["status"] = "failed"
        self.github.pr["base"]["sha"] = "new-base"
        self.client.tasks["tick"]["status"] = "in_progress"
        result = self.workflow("tick", "routine", "recover").poll()
        self.assertEqual(result["status"], "complete")
        self.assertEqual(result["tasks"], [])
        self.assertEqual(self.client.tasks[task]["status"], "in_progress")
        self.assertEqual(len(self.github.posts), 1)

    def test_inactive_review_without_intent_resumes_same_task_with_bounded_wakes(self):
        task = self.dispatch()
        self.client.tasks[task]["status"] = "in_progress"
        self.workflow(task, "reviewer", "worker-run")
        self.client.runs["worker-run"]["status"] = "failed"
        for attempt in range(direct.RECOVERY_ATTEMPTS):
            self.client.tasks["tick"]["status"] = "in_progress"
            output = self.workflow("tick", "routine", "retry-" + str(attempt)).poll()
            self.assertEqual(output["tasks"], [task])
            self.assertEqual(self.client.tasks[task]["status"], "todo")
            self.client.tasks[task]["status"] = "in_progress"
        self.client.tasks["tick"]["status"] = "in_progress"
        output = self.workflow("tick", "routine", "exhausted").poll()
        self.assertEqual(output["status"], "partial")
        self.assertIn("operator recovery", output["errors"][0]["reason"])
        self.assertEqual(len(self.client.created), 1)

    def test_controller_settles_inactive_intent_only_with_exact_receipt(self):
        task = self.dispatch()
        self.client.tasks[task]["status"] = "in_progress"
        worker = self.workflow(task, "reviewer", "worker-run")
        self.github.lose = True
        self.assertEqual(worker.record_result(self.result())["status"], "submission_unknown")
        self.client.runs["worker-run"]["status"] = "failed"
        self.github.pr["head"]["sha"] = "next-head"
        self.github.reviews.append({"id": 12, "state": "APPROVED", "body": "unrelated review",
                                    "commit_id": "head", "user": {"id": 9, "login": "publisher"}})
        self.client.tasks["tick"]["status"] = "in_progress"
        self.assertEqual(self.workflow("tick", "routine", "readback-one").poll()["tasks"], [])
        self.assertNotEqual(self.client.tasks[task]["status"], "done")
        self.github.reviews.append({"id": 13, "state": "APPROVED", "body": self.github.posts[0]["body"],
                                    "commit_id": "head", "user": {"id": 9, "login": "publisher"}})
        self.client.tasks["tick"]["status"] = "in_progress"
        self.assertEqual(len(self.workflow("tick", "routine", "readback-two").poll()["tasks"]), 1)
        self.assertEqual(self.client.tasks[task]["status"], "done")
        self.assertEqual(len(self.github.posts), 1)

    def test_targeted_poll_reads_back_saved_intent_on_closed_pr(self):
        task = self.dispatch()
        self.client.tasks[task]["status"] = "in_progress"
        self.github.lose = True
        worker = self.workflow(task, "reviewer", "worker-run")
        self.assertEqual(worker.record_result(self.result())["status"], "submission_unknown")
        self.client.runs["worker-run"]["status"] = "failed"
        self.github.pr["state"] = "closed"
        self.github.reviews.append({"id": 13, "state": "APPROVED", "body": self.github.posts[0]["body"],
                                    "commit_id": "head", "user": {"id": 9, "login": "publisher"}})
        self.client.tasks["tick"]["status"] = "in_progress"
        output = self.workflow("tick", "routine", "readback").poll(target="owner/repo#7")
        self.assertEqual(output, {"status": "complete", "tasks": [], "errors": []})
        self.assertEqual(self.client.tasks[task]["status"], "done")
        self.assertEqual(len(self.client.created), 1)
        self.assertEqual(len(self.github.posts), 1)

    def test_unconfirmed_intent_exhausts_readback_without_a_new_worker_or_send(self):
        task = self.dispatch()
        self.client.tasks[task]["status"] = "in_progress"
        worker = self.workflow(task, "reviewer", "worker-run")
        self.github.lose = True
        self.assertEqual(worker.record_result(self.result())["status"], "submission_unknown")
        self.client.runs["worker-run"]["status"] = "failed"
        for attempt in range(direct.RECOVERY_ATTEMPTS):
            self.client.tasks["tick"]["status"] = "in_progress"
            output = self.workflow("tick", "routine", "readback-" + str(attempt)).poll()
            self.assertEqual(output["tasks"], [])
        self.assertIn("operator recovery", output["errors"][0]["reason"])
        self.assertEqual(self.client.tasks[task]["status"], "in_progress")
        self.assertEqual(len(self.client.created), 1)
        self.assertEqual(len(self.github.posts), 1)


class DirectMaintenanceTest(unittest.TestCase):
    def setUp(self):
        self.native, self.github, self.git = (maintenance_fakes.Native(), maintenance_fakes.GitHub(),
                                              maintenance_fakes.Git())
        self.git.github = self.github
        self.github.evidence.update(feedback=["comment-v1"], pending=False, items={"comment-v1": {
            "kind": "thread", "threadId": "thread", "rootCommentId": 41,
            "comment": {"id": "comment", "databaseId": 41, "body": "Fix", "updatedAt": "before"}}})

    def workflow(self):
        return direct.DirectMaintenance(self.native, self.github, self.native.config,
                                        "/private/maintenance.json", git=self.git)

    def test_actionable_poll_starts_one_maintainer_not_an_expert(self):
        result = self.workflow().poll()
        self.assertEqual(result["status"], "complete")
        self.assertEqual(len(self.native.created), 1)
        task = self.native.created[0]
        self.assertEqual(task["assigneeAgentId"], "builder")
        self.assertIsNone(task["parentId"])
        self.assertEqual(task["assigneeAdapterOverrides"], {
            "adapterConfig": {"extraArgs": ["--agent", "ralph-direct-maintainer"],
                               "dangerouslySkipPermissions": False}})

    def test_targeted_maintenance_does_not_discover_other_pull_requests(self):
        self.github.open_pr_refs = lambda author: self.fail("Broad discovery must not run")
        result = self.workflow().poll(target=("owner/repo", 1))
        self.assertEqual(result["status"], "complete")
        self.assertEqual(len(self.native.created), 1)

    def test_targeted_poll_leaves_another_active_job_unchanged(self):
        first = deepcopy(self.github.pr)
        self.workflow().poll(target=("owner/repo", 1))
        self.native.finish()
        self.native.actor("second-intake", "routine", "run-second-intake")
        self.github.pr = deepcopy(first)
        self.github.pr["number"] = 2
        self.github.evidence["pr"] = self.github.pr
        self.assertEqual(self.workflow().poll(target=("owner/repo", 2))["status"], "complete")
        other_key = direct.maintain.slot_key("company", 13, 2)
        before = self.native.get_document("ledger", other_key)
        self.native.finish()
        self.native.actor("targeted-drain", "routine", "run-targeted-drain")
        self.github.pr = first
        self.github.evidence["pr"] = first
        read = self.github.read_pr
        self.github.read_pr = lambda repo, number: read(repo, number) if number == 1 else self.fail("Read another PR")
        self.assertEqual(self.workflow().poll(active_only=True, target=("owner/repo", 1))["status"], "complete")
        self.assertEqual(self.native.get_document("ledger", other_key), before)
        self.assertEqual(len(self.native.created), 2)

    def test_invalid_target_does_not_admit_work(self):
        result = self.workflow().poll(target=("owner/repo", True))
        self.assertEqual(result["status"], "partial")
        self.assertEqual(self.native.created, [])

    def test_maintenance_routine_uses_direct_poll_and_is_disabled(self):
        request = direct.routine_requests("maintenance", self.native.config, "/private/maintenance.json")
        self.assertEqual(request["checker"]["body"]["adapterConfig"]["args"], [
            direct.os.path.abspath(direct.__file__), "poll", "--flow", "maintenance",
            "--maintenance-config", "/private/maintenance.json"])
        self.assertEqual(request["routine"]["body"]["status"], "paused")
        self.assertFalse(request["trigger"]["body"]["enabled"])

    def test_offline_routine_cli_renders_maintenance_without_native_client(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "maintenance.json"
            path.write_text(direct.json.dumps(self.native.config))
            with patch.object(direct, "PaperclipClient", side_effect=AssertionError("unexpected native access")):
                with redirect_stdout(StringIO()) as output:
                    result = direct.main(["routine", "--flow", "maintenance", "--maintenance-config", str(path)])
            self.assertEqual(result, 0)
            self.assertEqual(direct.json.loads(output.getvalue())["routine"]["body"]["status"], "paused")

    def test_writer_preflight_includes_direct_command_and_result_schema(self):
        self.start_maintainer()
        instructions = self.workflow().preflight()["directInstructions"]
        self.assertIn("record-result", instructions)
        self.assertIn("--maintenance-config", instructions)
        self.assertIn("checks", instructions)
        self.assertIn("finish", instructions)

    def test_material_fix_uses_only_the_original_maintainer_without_review_bundle(self):
        self.start_maintainer()
        result = self.prepare(True)
        self.assertEqual(result["status"], "ready")
        self.assertEqual(len(self.native.created), 1)
        self.assertEqual(self.native.tasks["step-1"]["blockedByIssueIds"], [])
        self.assertEqual(self.native.attachments, {})
        self.resume_maintainer()
        self.assertEqual(self.workflow().finish()["status"], "closing")
        self.assertEqual(len(self.native.created), 1)
        self.assertEqual(self.git.calls.count("push"), 1)

    def test_pushed_maintenance_head_is_admitted_to_standalone_review(self):
        self.start_maintainer()
        self.prepare(True)
        self.resume_maintainer()
        self.assertEqual(self.workflow().finish()["status"], "closing")

        review_github = DirectGitHub()
        review_github.pr = deepcopy(self.github.pr)
        review_github.pr.update(draft=False, assignees=[{"login": "publisher"}])
        review_native = DirectNativeFake()
        review_native.actor("tick", "routine", "review-tick-run")
        review_config = {
            "companyId": "company", "projectId": "project", "routineAgentId": "routine",
            "expertAgentId": "expert", "reviewerAgentId": "reviewer",
            "gatewayConnectionId": "gateway", "ledgerIssueId": "ledger",
            "assignmentLogin": "publisher", "publisherLogin": "publisher", "publisherAccountId": 9,
            "authors": ["author"], "repoFilter": ["owner/repo"],
        }
        result = direct.DirectReview(
            review_native, review_github, review_config, "/private/review.json").poll("owner/repo#1")

        self.assertEqual(result["status"], "complete")
        self.assertEqual(len(review_native.created), 1)
        task = review_native.created[0]
        self.assertIsNone(task["parentId"])
        self.assertEqual(task["assigneeAgentId"], "reviewer")
        plan = direct.json.loads(task["initialPlan"])
        self.assertEqual(plan["pr"]["head"], "candidate")
        self.assertEqual(len(self.native.created), 1)
        review_task = result["tasks"][0]
        review_native.tasks[review_task]["status"] = "in_progress"
        review_native.actor(review_task, "reviewer", "review-new-head")
        worker = direct.DirectReview(review_native, review_github, review_config, "/private/review.json")
        submitted = worker.record_result({
            "verdict": "APPROVE", "coverage": "diff\n\n## Blocking findings\nInspection notes", "findings": [],
            "reviewedHead": "candidate", "reviewedBase": "b"})
        self.assertEqual(submitted["status"], "submitted")
        self.assertEqual(len(review_github.posts), 1)
        self.assertEqual(len(review_native.created), 1)
        self.checker()
        review_items = direct.maintain._feedback_items(review_github.reviews, [], ())
        self.github.evidence["items"].update(review_items)
        self.github.evidence["feedback"].extend(review_items)
        self.native.actor("after-review", "routine", "run-after-review")
        self.assertEqual(self.workflow().poll()["status"], "complete")
        self.assertIsNone(self.native.slot()["active"])
        self.assertEqual(len(self.native.created), 1)

    def test_maintenance_preparation_does_not_require_material_classification(self):
        self.start_maintainer()
        result = self.workflow().record_result({
            "outcome": "prepared", "workspace": "/virtual/writer", "commit": "candidate",
            "fixed": ["comment-v1"], "checks": [{"command": "test", "outcome": "passed"}]})
        self.assertEqual(result["status"], "ready")
        self.assertEqual(len(self.native.created), 1)

    def start_maintainer(self):
        self.workflow().poll()
        self.native.finish()
        self.native.actor("step-1", "builder", "run-builder")
        self.native.tasks["step-1"]["blockedByIssueIds"] = []

    def checker(self):
        self.native.runs[self.native.run]["status"] = "succeeded"
        tick = "direct-check-" + str(len(self.native.runs))
        self.native.actor(tick, "routine", "run-" + tick)
        self.assertEqual(self.workflow().poll(active_only=True)["status"], "complete")
        self.native.finish()

    def resume_maintainer(self, run="run-resumed"):
        self.checker()
        self.native.actor("step-1", "builder", run)

    def prepare(self, material):
        return self.workflow().record_result({
            "outcome": "prepared", "workspace": "/virtual/writer", "commit": "candidate",
            "material": material, "fixed": ["comment-v1"],
            "checks": [{"command": "test", "outcome": "passed"}],
        })

    def automated_feedback(self, findings, user=None, state="COMMENTED", coverage="diff"):
        pr = self.github.pr
        pinned = {"repo": "owner/repo", "number": 1, "head": pr["head"]["sha"], "base": pr["base"]["sha"],
                  "author": "author", "authorId": 7}
        _, body = direct.review.render_summary(
            {"verdict": "COMMENT", "coverage": coverage, "findings": findings,
             "reviewedHead": pinned["head"], "reviewedBase": pinned["base"]}, pinned, "publisher", 9)
        value = {"id": 22, "state": state, "commit_id": pinned["head"],
                 "user": user or {"id": 9, "login": "publisher"},
                 "body": body + "\n\n<!-- ralph-direct:direct1-" + "a" * 56 + " -->"}
        items = direct.maintain._feedback_items([value], [], ())
        self.github.evidence.update(items=items, feedback=list(items))

    def test_clean_automated_comment_does_not_start_maintenance(self):
        self.automated_feedback([])
        self.assertEqual(self.workflow().poll()["status"], "complete")
        self.assertEqual(self.native.created, [])

    def test_clean_multiline_coverage_does_not_start_maintenance(self):
        self.automated_feedback([], coverage="diff\nReviewed the changed functions")
        self.assertEqual(self.workflow().poll()["status"], "complete")
        self.assertEqual(self.native.created, [])

    def test_automated_approval_with_findings_still_starts_maintenance(self):
        self.automated_feedback([{"classification": "non-blocking", "path": "file.py", "line": 1,
                                  "evidence": "Missing case", "correction": "Add the case"}], state="APPROVED")
        self.assertEqual(self.workflow().poll()["status"], "complete")
        self.assertEqual(len(self.native.created), 1)

    def test_multiline_finding_cannot_masquerade_as_a_clean_summary(self):
        self.automated_feedback([{
            "classification": "non-blocking", "path": "file.py", "line": 1,
            "evidence": "Missing case",
            "correction": "Add the case\n\n## Blocking findings\nNone\n\n## Non-blocking suggestions\nNone",
        }], state="APPROVED")
        self.assertEqual(self.workflow().poll()["status"], "complete")
        self.assertEqual(len(self.native.created), 1)

    def test_foreign_review_with_copied_clean_summary_is_not_discarded(self):
        self.automated_feedback([], user={"id": 10, "login": "human"})
        self.assertEqual(self.workflow().poll()["status"], "complete")
        self.assertEqual(len(self.native.created), 1)

    def test_nonmaterial_maintainer_prepares_and_publishes_without_another_task(self):
        self.start_maintainer()
        self.assertEqual(self.prepare(False)["status"], "ready")
        self.resume_maintainer()
        self.assertEqual(self.workflow().finish()["status"], "closing")
        self.assertEqual(len(self.native.created), 1)
        self.assertEqual(self.native.tasks["step-1"]["status"], "done")
        self.assertIn("push", self.git.calls)

    def test_poll_never_replaces_waiting_maintainer_with_publisher(self):
        self.start_maintainer()
        self.prepare(False)
        self.native.runs["run-builder"]["status"] = "succeeded"
        self.native.actor("tick-again", "routine", "run-again")
        self.workflow().poll()
        self.assertEqual(len(self.native.created), 1)
        self.assertNotEqual(self.native.tasks["step-1"]["status"], "done")
        self.assertEqual(self.native.slot()["active"]["phase"], "effects")

    def test_successful_preparation_wakes_same_maintainer_without_another_task(self):
        self.start_maintainer()
        self.prepare(False)
        self.native.runs["run-builder"]["status"] = "succeeded"
        self.native.actor("resume-tick", "routine", "run-resume-tick")
        self.assertEqual(self.workflow().poll(active_only=True)["status"], "complete")
        self.assertEqual(self.native.tasks["step-1"]["status"], "todo")
        self.assertEqual(len(self.native.created), 1)
        self.native.finish()
        self.native.actor("step-1", "builder", "run-publish")
        self.assertEqual(self.workflow().finish()["status"], "closing")

    def test_pending_monitor_is_not_replaced_by_a_maintainer_wake(self):
        self.start_maintainer()
        self.prepare(False)
        self.native.tasks["step-1"]["monitorNextCheckAt"] = "2030-01-01T00:00:00Z"
        self.native.runs["run-builder"]["status"] = "succeeded"
        self.native.actor("monitor-tick", "routine", "run-monitor-tick")
        self.assertEqual(self.workflow().poll(active_only=True)["status"], "complete")
        self.assertEqual(self.native.tasks["step-1"]["status"], "in_progress")
        self.assertEqual(len(self.native.created), 1)

    def test_legacy_active_job_is_quarantined_without_mutation(self):
        maintain = direct.maintain.MaintenanceWorkflow(self.native, self.github, self.native.config, git=self.git)
        maintain.poll()
        self.native.finish()
        before = self.native.slot()
        self.native.actor("tick-direct", "routine", "run-direct")
        self.workflow().poll()
        self.assertEqual(self.native.slot(), before)
        self.assertEqual(len(self.native.created), 1)

    def test_legacy_answered_hold_is_not_settled_by_direct_poll(self):
        maintain = direct.maintain.MaintenanceWorkflow(self.native, self.github, self.native.config, git=self.git)
        maintain.poll()
        self.native.finish()
        self.native.actor("step-1", "expert", "run-expert")
        direct.maintain.MaintenanceWorkflow(self.native, self.github, self.native.config, git=self.git).record_result(
            {"outcome": "block", "reason": "Need a decision", "unblock": "Choose an option"})
        question = next(iter(self.native.interactions.values()))
        question.update(status="answered", resolvedByUserId="human", resolvedByAgentId=None,
                        result={"version": 1, "answers": [{"questionId": "unblock", "otherText": "Proceed"}]})
        self.native.runs["run-expert"]["status"] = "succeeded"
        before = self.native.slot()
        self.native.actor("tick-direct", "routine", "run-direct")
        self.workflow().poll()
        self.assertEqual(self.native.slot(), before)
        self.assertNotEqual(self.native.tasks["step-1"]["status"], "done")

    def test_human_answer_settles_old_job_before_new_admission(self):
        self.start_maintainer()
        result = self.workflow().record_result(
            {"outcome": "block", "reason": "Need a decision", "unblock": "Choose an option"})
        self.assertEqual(result["status"], "held")
        interaction = next(iter(self.native.interactions.values()))
        self.native.runs["run-builder"]["status"] = "succeeded"
        interaction.update(status="answered", resolvedByUserId="human", resolvedByAgentId=None,
                           result={"version": 1, "answers": [{"questionId": "unblock", "otherText": "Proceed"}]})
        self.native.actor("step-1", "builder", "run-wake")
        self.assertEqual(self.workflow().preflight()["status"], "held")
        self.assertFalse(self.native.slot()["active"]["writesOpen"])
        self.native.runs["run-wake"]["status"] = "succeeded"
        self.native.actor("tick-next", "routine", "run-next")
        self.workflow().poll()
        self.assertIsNone(self.native.slot()["active"])
        self.assertEqual(self.native.tasks["step-1"]["status"], "done")
        self.assertEqual(len(self.native.created), 1)
        self.native.finish()
        self.native.actor("tick-fresh", "routine", "run-fresh")
        self.workflow().poll()
        self.assertEqual(len(self.native.created), 2)
        self.assertEqual(self.native.slot()["active"]["decisionRef"]["interactionId"], interaction["id"])

    def test_legacy_poll_does_not_advance_direct_held_job(self):
        self.start_maintainer()
        self.workflow().record_result(
            {"outcome": "block", "reason": "Need a decision", "unblock": "Choose an option"})
        question = next(iter(self.native.interactions.values()))
        question.update(status="answered", resolvedByUserId="human", resolvedByAgentId=None,
                        result={"version": 1, "answers": [{"questionId": "unblock", "otherText": "Proceed"}]})
        self.native.runs["run-builder"]["status"] = "succeeded"
        before = self.native.slot()
        self.native.actor("tick-legacy", "routine", "run-legacy")
        direct.maintain.MaintenanceWorkflow(self.native, self.github, self.native.config, git=self.git).poll()
        self.assertEqual(self.native.slot(), before)
        self.assertNotEqual(self.native.tasks["step-1"]["status"], "done")

    def test_lost_creation_ack_recovers_same_maintainer(self):
        self.native.lose_create = True
        self.assertEqual(self.workflow().poll()["status"], "partial")
        self.native.finish()
        self.native.actor("tick-recover", "routine", "run-recover")
        self.assertEqual(self.workflow().poll()["status"], "complete")
        self.assertEqual(len(self.native.created), 1)
        self.assertEqual(self.native.tasks["step-1"]["status"], "todo")

    def test_interrupted_capture_retires_only_after_creator_is_terminal(self):
        create = self.native.create_document

        def interrupt(task, key, body):
            if key.startswith("input-"):
                raise direct.ProtocolError("Interrupted before creating captured input")
            return create(task, key, body)

        with patch.object(self.native, "create_document", side_effect=interrupt):
            self.assertEqual(self.workflow().poll()["status"], "partial")
        reserved = self.native.slot()["active"]
        self.assertEqual(reserved["phase"], "capturing")
        self.assertEqual(self.native.created, [])
        self.native.runs["run-tick"]["status"] = "running"
        self.native.actor("tick-live", "routine", "run-live")
        self.assertEqual(self.workflow().poll(active_only=True)["status"], "partial")
        self.assertEqual(self.native.slot()["active"], reserved)
        self.native.runs["run-tick"]["status"] = "failed"
        self.native.actor("tick-recover", "routine", "run-recover")
        save = self.native.update_document

        def interrupt_close(task, key, body, revision):
            if key.startswith("maint1-") and direct.json.loads(body)["active"] is None:
                raise direct.ProtocolError("Interrupted after saving closing phase")
            return save(task, key, body, revision)

        with patch.object(self.native, "update_document", side_effect=interrupt_close):
            self.assertEqual(self.workflow().poll(active_only=True)["status"], "partial")
        self.assertEqual(self.native.slot()["active"]["phase"], "closing")
        self.native.finish()
        self.native.actor("tick-close", "routine", "run-close")
        self.assertEqual(self.workflow().poll()["jobs"], [{"status": "settled"}])
        self.assertIsNone(self.native.slot()["active"])
        self.assertEqual(self.native.created, [])
        self.native.actor("tick-fresh", "routine", "run-fresh")
        self.assertEqual(self.workflow().poll()["status"], "complete")
        self.assertEqual(len(self.native.created), 1)
        self.assertNotEqual(self.native.slot()["active"]["id"], reserved["id"])

    def test_interrupted_activation_rechecks_pins_and_activates_backlog(self):
        update = self.native.update_issue

        def interrupt(task, body):
            if body == {"status": "todo"}:
                raise direct.ProtocolError("Interrupted before activation")
            return update(task, body)

        with patch.object(self.native, "update_issue", side_effect=interrupt):
            self.assertEqual(self.workflow().poll()["status"], "partial")
        self.native.finish()
        self.native.actor("tick-recover", "routine", "run-recover")
        self.assertEqual(self.workflow().poll()["status"], "complete")
        self.assertEqual(len(self.native.created), 1)
        self.assertEqual(self.native.tasks["step-1"]["status"], "todo")

    def test_unknown_push_is_read_back_without_resending(self):
        self.start_maintainer()
        self.prepare(False)
        self.resume_maintainer()
        self.git.push = lambda *args: self.git.calls.append("push")
        with self.assertRaises(direct.maintain.PublicationPending):
            self.workflow().finish()
        with self.assertRaises(direct.maintain.PublicationPending):
            self.workflow().finish()
        self.assertEqual(self.git.calls.count("push"), 1)
        self.native.runs["run-resumed"]["status"] = "succeeded"
        self.github.pr["head"]["sha"] = "candidate"
        self.native.actor("step-1", "builder", "run-readback")
        self.assertEqual(self.workflow().finish()["status"], "closing")
        self.assertEqual(self.git.calls.count("push"), 1)
        self.assertEqual(len(self.github.replies), 1)

    def test_existing_pre_push_hook_records_not_sent_without_transport(self):
        self.start_maintainer()
        self.prepare(False)
        self.resume_maintainer()
        with TemporaryDirectory() as folder:
            hook = Path(folder) / "pre-push"
            hook.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
            hook.chmod(0o700)
            git = direct.maintain.GitWorkspace(env={
                "PAPERCLIP_GITHUB_BROKER_URL": "https://broker.example.invalid",
                "PAPERCLIP_GITHUB_BROKER_TOKEN": "placeholder",
                "PAPERCLIP_GITHUB_LAUNCHER_DIR": folder,
            })
            git.inspect = self.git.inspect

            def local_git(workspace, *args, **kwargs):
                if args[:2] == ("remote", "get-url"):
                    return Mock(stdout="https://github.com/owner/repo.git\n")
                if args[0] == "config":
                    return Mock(returncode=1)
                if args == ("rev-parse", "--git-path", "hooks/pre-push"):
                    return Mock(stdout=str(hook) + "\n")
                self.fail("Git push must not start with an existing hook")

            git._git = local_git
            self.git = git
            with self.assertRaisesRegex(direct.maintain.MaintenanceError, "Publication not confirmed"):
                self.workflow().apply_effect("push")
        effects = self.native.slot()["active"]["effects"]
        self.assertEqual([entry["status"] for entry in effects.values()], ["not_sent"])
        self.assertEqual(self.github.replies, [])

    def test_locally_rejected_push_is_not_sent_and_changed_head_can_be_admitted(self):
        self.start_maintainer()
        self.prepare(False)
        self.resume_maintainer()
        old_job = self.native.slot()["active"]["id"]

        def reject(workspace, prepared):
            self.git.calls.append("push")
            self.github.pr["head"]["sha"] = "another-ancestor"
            raise direct.maintain.DispatchNotStarted("Local pre-push pin mismatch")

        self.git.push = reject
        with self.assertRaisesRegex(direct.maintain.MaintenanceError, "Publication not confirmed"):
            self.workflow().finish()
        effects = self.native.slot()["active"]["effects"]
        self.assertEqual([entry["status"] for entry in effects.values()], ["not_sent"])
        self.assertEqual(self.github.replies, [])
        self.native.runs["run-resumed"]["status"] = "failed"
        self.native.actor("tick-close", "routine", "run-close")
        self.assertEqual(self.workflow().poll()["jobs"], [{"status": "settled"}])
        self.assertEqual(self.native.tasks["step-1"]["status"], "cancelled")
        self.assertIsNone(self.native.slot()["active"])
        self.native.actor("tick-fresh", "routine", "run-fresh")
        self.assertEqual(self.workflow().poll()["status"], "complete")
        self.assertEqual(len(self.native.created), 2)
        self.assertNotEqual(self.native.slot()["active"]["id"], old_job)
        self.assertEqual(self.git.calls.count("push"), 1)

    def test_finish_in_preparation_run_schedules_bounded_native_wait_without_pushing(self):
        self.start_maintainer()
        self.prepare(False)
        update = self.native.update_issue

        def schedule(task, body):
            result = update(task, body)
            if "executionPolicy" in body:
                self.native.tasks[task]["monitorNextCheckAt"] = body["executionPolicy"]["monitor"]["nextCheckAt"]
                result = self.native.get_issue(task)
            return result

        with patch.object(self.native, "update_issue", side_effect=schedule):
            result = self.workflow().finish()
        self.assertEqual(result["status"], "waiting")
        self.assertEqual(result["nextCheckAt"], self.native.tasks["step-1"]["monitorNextCheckAt"])
        self.assertEqual(self.native.tasks["step-1"]["executionPolicy"]["monitor"]["maxAttempts"], 3)
        self.assertNotIn("push", self.git.calls)

    def test_persisted_completion_recovers_after_publication_run_fails(self):
        self.start_maintainer()
        self.prepare(False)
        self.resume_maintainer()
        save = direct.DirectMaintenance._save

        def interrupt(workflow, key, doc, data):
            if data["active"].get("completionRef"):
                raise direct.ProtocolError("Interrupted after completion document")
            return save(workflow, key, doc, data)

        with patch.object(direct.DirectMaintenance, "_save", new=interrupt):
            with self.assertRaises(direct.ProtocolError):
                self.workflow().finish()
        self.native.runs["run-resumed"]["status"] = "failed"
        self.native.actor("recover-completion", "routine", "run-recover-completion")
        self.assertEqual(self.workflow().poll(active_only=True)["status"], "complete")
        self.assertIsNone(self.native.slot()["active"])
        self.assertEqual(self.native.tasks["step-1"]["status"], "done")
        self.assertEqual(self.git.calls.count("push"), 1)
        self.assertEqual(len(self.github.replies), 1)

    def test_orphaned_preparation_retries_same_task_without_accepting_failed_producer(self):
        self.start_maintainer()
        save = direct.DirectMaintenance._save

        def interrupt(workflow, key, doc, data):
            if data["active"].get("preparedRef"):
                raise direct.ProtocolError("Result committed before slot update")
            return save(workflow, key, doc, data)

        with patch.object(direct.DirectMaintenance, "_save", new=interrupt):
            with self.assertRaises(direct.ProtocolError):
                self.prepare(False)
        self.native.runs["run-builder"]["status"] = "failed"
        self.native.actor("recover-result", "routine", "run-recover-result")
        self.assertEqual(self.workflow().poll(active_only=True)["status"], "complete")
        self.assertEqual(self.native.tasks["step-1"]["status"], "todo")
        self.assertNotIn("preparedRef", self.native.slot()["active"])
        self.assertEqual(len(self.native.created), 1)
        self.native.finish()
        self.native.actor("step-1", "builder", "run-retry")
        self.assertEqual(self.prepare(False)["status"], "ready")
        self.resume_maintainer()
        self.assertEqual(self.workflow().finish()["status"], "closing")

    def test_interrupted_hold_resumes_owner_only_to_create_question(self):
        self.start_maintainer()
        with patch.object(self.native, "create_interaction", side_effect=direct.ProtocolError("No question saved")):
            with self.assertRaises(direct.ProtocolError):
                self.workflow().record_result(
                    {"outcome": "block", "reason": "Need direction", "unblock": "Choose scope"})
        self.native.runs["run-builder"]["status"] = "failed"
        self.native.actor("recover-hold", "routine", "run-recover-hold")
        self.assertEqual(self.workflow().poll(active_only=True)["status"], "complete")
        self.assertEqual(self.native.tasks["step-1"]["status"], "todo")
        self.native.finish()
        self.native.actor("step-1", "builder", "run-hold-only")
        self.assertEqual(self.workflow().preflight()["status"], "held")
        self.assertEqual(len(self.native.interactions), 1)
        self.assertFalse(self.native.slot()["active"]["writesOpen"])
        self.assertNotIn("push", self.git.calls)

    def test_answered_hold_does_not_settle_a_task_taken_over_by_a_human(self):
        self.start_maintainer()
        self.workflow().record_result(
            {"outcome": "block", "reason": "Need direction", "unblock": "Choose scope"})
        question = next(iter(self.native.interactions.values()))
        question.update(status="answered", resolvedByUserId="human", resolvedByAgentId=None,
                        result={"version": 1, "answers": [{"questionId": "unblock", "otherText": "Proceed"}]})
        self.native.runs["run-builder"]["status"] = "succeeded"
        self.native.tasks["step-1"]["assigneeAgentId"] = None
        self.native.tasks["step-1"]["assigneeUserId"] = "human"
        self.native.actor("hold-tick", "routine", "run-hold-tick")
        self.assertEqual(self.workflow().poll(active_only=True)["status"], "partial")
        self.assertNotEqual(self.native.tasks["step-1"]["status"], "done")
        self.assertEqual(self.native.slot()["active"]["phase"], "held")

    def test_failed_preparation_producer_retries_same_maintainer(self):
        self.start_maintainer()
        self.prepare(True)
        self.native.runs["run-builder"]["status"] = "failed"
        self.native.actor("producer-tick", "routine", "run-producer-tick")
        self.assertEqual(self.workflow().poll(active_only=True)["status"], "complete")
        self.assertEqual(self.native.tasks["step-1"]["status"], "todo")
        self.assertEqual(self.native.tasks["step-1"]["blockedByIssueIds"], [])
        self.assertEqual(self.native.slot()["active"]["phase"], "writer")
        self.assertEqual(len(self.native.created), 1)
        self.native.finish()
        self.native.actor("step-1", "builder", "run-preparation-retry")
        self.prepare(True)
        self.resume_maintainer()
        self.assertEqual(self.workflow().finish()["status"], "closing")
        self.assertEqual(len(self.native.created), 1)
        self.assertEqual(self.native.attachments, {})

    def test_inactive_writer_without_result_wakes_same_task(self):
        self.start_maintainer()
        self.native.tasks["step-1"]["status"] = "in_progress"
        self.native.runs["run-builder"]["status"] = "failed"
        self.native.actor("recovery-tick", "routine", "run-recovery-tick")
        self.assertEqual(self.workflow().poll(active_only=True)["status"], "complete")
        self.assertEqual(self.native.tasks["step-1"]["status"], "todo")
        self.assertEqual(self.native.slot()["active"]["steps"][0]["recoveryAttempts"], 1)
        self.assertEqual(len(self.native.created), 1)

    def test_inactive_writer_exhaustion_is_visible_without_replacement(self):
        self.start_maintainer()
        self.native.tasks["step-1"]["status"] = "in_progress"
        self.native.runs["run-builder"]["status"] = "failed"
        for attempt in range(direct.RECOVERY_ATTEMPTS):
            self.checker()
            self.assertEqual(self.native.tasks["step-1"]["status"], "todo")
            self.native.tasks["step-1"]["status"] = "in_progress"
        self.native.actor("exhausted-tick", "routine", "run-exhausted-tick")
        output = self.workflow().poll(active_only=True)
        self.assertEqual(output["status"], "partial")
        self.assertIn("operator recovery", output["errors"][0]["reason"])
        self.assertEqual(len(self.native.created), 1)

    def test_recovered_successful_nonmaterial_result_wakes_original_maintainer(self):
        self.start_maintainer()
        with patch.object(direct.DirectMaintenance, "_save", side_effect=direct.ProtocolError("Slot not updated")):
            with self.assertRaises(direct.ProtocolError):
                self.prepare(False)
        self.native.runs["run-builder"]["status"] = "succeeded"
        self.native.actor("recover-success", "routine", "run-recover-success")
        self.assertEqual(self.workflow().poll(active_only=True)["status"], "complete")
        self.assertEqual(self.native.tasks["step-1"]["status"], "todo")
        self.assertEqual(self.native.slot()["active"]["phase"], "effects")
        self.assertEqual(len(self.native.created), 1)
        self.native.finish()
        self.native.actor("step-1", "builder", "run-publish-recovered")
        self.assertEqual(self.workflow().finish()["status"], "closing")

    def test_publication_admission_freezes_preparation_until_reconciled(self):
        self.start_maintainer()
        self.prepare(False)
        self.resume_maintainer()
        self.git.push = lambda *args: self.git.calls.append("push")
        with self.assertRaises(direct.maintain.PublicationPending):
            self.workflow().finish()
        admitted = self.native.slot()["active"]["preparedRef"]
        inspect = self.git.inspect
        self.git.inspect = lambda workspace, pinned, commit=None: dict(
            inspect(workspace, pinned), commit=commit or "candidate")
        with self.assertRaises(direct.maintain.MaintenanceError):
            self.workflow().record_result({
                "outcome": "prepared", "workspace": "/virtual/writer", "commit": "different-candidate",
                "material": False, "fixed": ["comment-v1"], "checks": [{"command": "test", "outcome": "passed"}]})
        self.assertEqual(self.native.slot()["active"]["preparedRef"], admitted)
        self.assertEqual(self.git.calls.count("push"), 1)

    def test_failed_preparation_recovery_preserves_human_blockers_without_native_writes(self):
        self.start_maintainer()
        self.native.tasks["step-1"]["blockedByIssueIds"] = ["human-blocker"]
        blockers = list(self.native.tasks["step-1"]["blockedByIssueIds"])
        self.prepare(True)
        self.native.runs["run-builder"]["status"] = "failed"
        self.native.actor("recover-dependencies", "routine", "run-recover-dependencies")
        self.assertEqual(self.workflow().poll(active_only=True)["status"], "complete")
        self.assertEqual(self.native.tasks["step-1"]["blockedByIssueIds"], blockers)
        self.assertFalse(any("blockedByIssueIds" in body for _, body in self.native.updates))

    def test_committed_explicit_block_closes_writes_even_when_ledger_update_fails(self):
        self.start_maintainer()
        with patch.object(direct.DirectMaintenance, "_save", side_effect=direct.ProtocolError("Slot not updated")):
            with self.assertRaises(direct.ProtocolError):
                self.workflow().record_result(
                    {"outcome": "block", "reason": "Stop this repair", "unblock": "Choose a new scope"})
        self.native.runs["run-builder"]["status"] = "failed"
        self.native.actor("recover-block", "routine", "run-recover-block")
        self.assertEqual(self.workflow().poll(active_only=True)["status"], "complete")
        self.assertEqual(self.native.slot()["active"]["phase"], "held")
        self.assertFalse(self.native.slot()["active"]["writesOpen"])
        self.assertEqual(self.native.slot()["active"]["blockerRef"]["taskId"], "step-1")
        self.native.finish()
        self.native.actor("step-1", "builder", "run-create-question")
        self.assertEqual(self.workflow().preflight()["status"], "held")
        self.assertEqual(len(self.native.interactions), 1)

if __name__ == "__main__":
    unittest.main()
