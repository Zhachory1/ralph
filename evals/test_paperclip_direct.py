"""Exercise direct review admission without native or GitHub writes."""

import unittest
from copy import deepcopy

from bootstrap import paperclip_direct as direct
from bootstrap.paperclip_client import ProtocolError
from evals.test_paperclip_review import NativeFake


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

    def test_configs_require_same_controller_company_project_and_publisher(self):
        maintenance = {
            "companyId": "company", "projectId": "project", "routineAgentId": "controller",
            "expertAgentId": "expert", "builderAgentId": "builder", "sreAgentId": "sre",
            "reviewerAgentId": "reviewer", "ledgerIssueId": "ledger",
            "authorLogin": "author", "authorAccountId": 7, "publisherLogin": "Publisher",
            "publisherAccountId": 9, "repositories": ["owner/repo"],
        }
        direct.validate_configs(self.config, maintenance)
        for field, value in (("companyId", "other"), ("projectId", "other"),
                             ("routineAgentId", "other"), ("publisherLogin", "other"),
                             ("publisherAccountId", 10)):
            with self.subTest(field=field), self.assertRaises(direct.DirectError):
                direct.validate_configs(self.config, dict(maintenance, **{field: value}))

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

    def checkout_issue(self, task_id, agent):
        return self.get_issue(task_id)

    def create_issue(self, company, body):
        self.created.append(deepcopy(body))
        task = super().create_issue(company, body)
        self.tasks[task["id"]]["createdByAgentId"] = self.agent
        self.tasks[task["id"]]["workMode"] = "standard"
        self.tasks[task["id"]]["sourceTrust"] = None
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

    def workflow(self, task, agent, run):
        self.client.actor(task, agent, run)
        return direct.DirectReview(self.client, self.github, self.config, "/private/review.json")

    def dispatch(self):
        output = self.workflow("tick", "routine", "tick-run").poll()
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


if __name__ == "__main__":
    unittest.main()
