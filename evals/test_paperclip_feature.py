"""Exercise native feature stage admission without scheduling real workers."""

import json
import unittest
from copy import deepcopy

from bootstrap import paperclip_feature as feature
from bootstrap.paperclip_client import DocumentConflict, DocumentNotFound, ProtocolError


def pin(key="prd", revision="revision-2"):
    return {"type": "issue_document", "issueId": "feature", "documentId": "doc-" + key,
            "key": key, "revisionId": revision, "revisionNumber": 2}


class ApprovalTests(unittest.TestCase):
    def setUp(self):
        self.target = pin()
        self.key = feature.approval_request(self.target, "director")["idempotencyKey"]
        self.card = {
            "id": "card", "issueId": "feature", "kind": "request_confirmation",
            "idempotencyKey": self.key, "effectiveResolverPolicy": "human_only",
            "continuationPolicy": "wake_assignee", "addresseeUserId": "director",
            "status": "accepted", "result": {"outcome": "accepted"},
            "resolvedByAgentId": None, "resolvedByUserId": "director",
            "dismissedAt": None, "payload": {"target": self.target},
        }

    def test_current_director_approval_authorizes_only_exact_target(self):
        self.assertTrue(feature.approved([self.card], self.target, "director"))
        self.assertFalse(feature.approved([self.card], pin(revision="revision-3"), "director"))
        self.assertFalse(feature.approved([self.card], dict(self.target, revisionNumber=3), "director"))

    def test_confirmation_request_matches_native_payload_contract(self):
        target = dict(self.target, issueId="11111111-1111-4111-8111-111111111111",
                      documentId="22222222-2222-4222-8222-222222222222",
                      revisionId="33333333-3333-4333-8333-333333333333")
        request = feature.approval_request(target, "director")
        self.assertEqual(request["kind"], "request_confirmation")
        self.assertEqual(request["resolverPolicy"], "human_only")
        self.assertEqual(request["continuationPolicy"], "wake_assignee")
        self.assertEqual(request["addresseeUserId"], "director")
        payload = request["payload"]
        self.assertEqual(payload["version"], 1)
        self.assertTrue(1 <= len(payload.get("prompt", "").strip()) <= 1000)
        self.assertEqual(payload["target"], target)

    def test_non_acceptance_never_authorizes(self):
        for changes in ({"resolvedByUserId": "another-user"}, {"resolvedByAgentId": "agent"},
                        {"dismissedAt": "now"}, {"status": "pending"}, {"status": "rejected"},
                        {"result": {"outcome": "superseded_by_comment"}},
                        {"effectiveResolverPolicy": "anyone"}):
            with self.subTest(changes=changes):
                self.assertFalse(feature.approved([dict(self.card, **changes)], self.target, "director"))

    def test_superseding_request_for_same_document_disarms_acceptance(self):
        successor = dict(self.card, id="other", idempotencyKey="other", status="pending",
                         payload={"target": pin(revision="revision-3")})
        self.assertFalse(feature.approved([self.card, successor], self.target, "director"))


class GuardTests(unittest.TestCase):
    def test_cancelled_dependency_never_unblocks(self):
        self.assertFalse(feature.dependencies_done([{"id": "prior", "status": "cancelled"}], ["prior"]))
        self.assertFalse(feature.dependencies_done([], ["prior"]))
        self.assertTrue(feature.dependencies_done([{"id": "prior", "status": "done"}], ["prior"]))

    def test_correction_is_bounded_to_two_passes(self):
        self.assertEqual(feature.review_outcome("changes_requested", ["blocker"], 1), "correct")
        self.assertEqual(feature.review_outcome("changes_requested", ["blocker"], 2), "hold")
        with self.assertRaises(feature.FeatureError):
            feature.review_outcome("approved", [], 3)
        with self.assertRaises(feature.FeatureError):
            feature.review_outcome("approved", ["blocker"], 1)

    def test_code_review_must_be_independent_and_on_actual_tuple(self):
        current = {"number": 7, "head": "head", "base": "base", "authorId": 70}
        result = {"pr": deepcopy(current), "verdict": "approved", "blockers": []}
        self.assertEqual(feature.code_review_outcome(result, current, "reviewer", "builder", 71, 1), "advance")
        for changed, reviewer, account in ((dict(current, head="new"), "reviewer", 71),
                                           (dict(current, base="new"), "reviewer", 71),
                                           (current, "builder", 71), (current, "reviewer", 70)):
            with self.subTest(current=changed, reviewer=reviewer, account=account):
                with self.assertRaises(feature.FeatureError):
                    feature.code_review_outcome(result, changed, reviewer, "builder", account, 1)

    def test_merge_and_launch_fail_closed_even_with_caller_claim(self):
        for stage in ("merge", "launch", "verify", "handoff"):
            with self.subTest(stage=stage), self.assertRaises(feature.FeatureError):
                feature.require_executable(stage)


class Native:
    def __init__(self):
        self.config = {"companyId": "company", "projectId": "project", "featureIssueId": "feature",
                       "goalRevisionId": "feature-goal-revision",
                       "directorUserId": "director", "repository": "example/project", "baseRef": "main",
                       "headRef": "example-feature",
                       "paths": ["src/"], "roles": dict(expert="expert", research="researcher",
                       prd="writer", design="designer", council="council", plan="planner",
                       build="builder", review="reviewer"), "reviewerAccountId": 71, "builderAccountId": 70}
        self.root = {"id": "feature", "companyId": "company", "projectId": "project",
                     "parentId": None, "assigneeAgentId": "expert", "workMode": "standard",
                     "status": "in_progress", "checkoutRunId": "run", "blockedBy": []}
        self.child = None
        self.sent = []
        self.updates = []
        self.lose_response = False
        self.cards = []
        self.issues = {"feature": self.root}
        self.by_key = {}
        self.documents = {}
        self.runs = {"run": {"id": "run", "issueId": "feature", "companyId": "company",
                             "agentId": "expert", "status": "running"}}
        self.create_document("feature", "goal", "feature goal")

    def resolve_context(self, company, agent, task):
        return {"companyId": company, "agentId": agent, "taskId": task, "runId": "run"}

    def get_issue(self, issue):
        return deepcopy(self.issues[issue])

    def list_interactions(self, issue):
        return deepcopy(self.cards) if issue == "feature" else []

    def create_issue(self, company, body):
        self.sent.append(deepcopy(body))
        key = body["idempotencyKey"]
        if key not in self.by_key:
            issue = "child" if not self.child else f"child-{len(self.by_key) + 1}"
            self.by_key[key] = issue
            self.child = self.issues[issue] = dict(
                self.root, id=issue, parentId="feature", status="backlog", statusVersion=0,
                createdByAgentId="expert", assigneeAgentId=body["assigneeAgentId"],
                blockedBy=[{"id": parent, "status": self.issues[parent]["status"]}
                           for parent in body["blockedByIssueIds"]])
            self.create_document(issue, "plan", body["initialPlan"])
        if self.lose_response:
            self.lose_response = False
            raise ProtocolError("lost reply")
        return self.get_issue(self.by_key[key])

    def get_document(self, issue, key):
        if (issue, key) not in self.documents:
            raise DocumentNotFound(key)
        return deepcopy(self.documents[issue, key])

    def create_document(self, issue, key, body, run="run"):
        if (issue, key) in self.documents:
            raise DocumentConflict(key)
        doc = dict(id=f"doc-{issue}-{key}", companyId="company", issueId=issue, key=key,
                   latestRevisionId=f"{issue}-{key}-revision", latestRevisionNumber=1, body=body, run=run)
        self.documents[issue, key] = doc
        return deepcopy(doc)

    def get_revision(self, issue, key, revision):
        doc = self.get_document(issue, key)
        return {"id": revision, "documentId": doc["id"], "issueId": issue, "key": key,
                "companyId": "company", "latestRevisionId": doc["latestRevisionId"],
                "isLatest": revision == doc["latestRevisionId"], "createdByRunId": doc["run"],
                "createdByAgentId": self.runs[doc["run"]]["agentId"], "body": doc["body"]}

    def get_run(self, run):
        return deepcopy(self.runs[run])

    def update_issue(self, issue, body):
        self.updates.append((issue, body))
        task = self.issues[issue]
        if "status" in body:
            task["status"] = body["status"]
        if "executionPolicy" in body:
            if task.get("executionPolicy") != body["expectedExecutionPolicy"]:
                raise ProtocolError("execution policy changed")
            task["executionPolicy"] = deepcopy(body["executionPolicy"])
            monitor = (task["executionPolicy"] or {}).get("monitor")
            task["monitorNextCheckAt"] = monitor["nextCheckAt"] if monitor else None
        return self.get_issue(issue)

    def trigger_monitor(self):
        monitor = self.root["executionPolicy"].pop("monitor")
        self.root["executionPolicy"] = self.root["executionPolicy"] or None
        self.root["monitorNextCheckAt"] = None
        attempts = self.root["monitorAttemptCount"] = self.root.get("monitorAttemptCount", 0) + 1
        self.root["executionState"] = {"monitor": dict(monitor, status="triggered", attemptCount=attempts,
                                                      nextCheckAt=None)}

    def create_interaction(self, issue, body):
        card = dict(body, id=f"card-{len(self.cards) + 1}", issueId=issue, status="pending",
                    effectiveResolverPolicy="human_only", createdByAgentId="expert")
        self.cards.append(card)
        return deepcopy(card)

    def accept(self):
        self.cards[-1].update(status="accepted", resolvedByUserId="director", result={"outcome": "accepted"})
        self.root["status"] = "in_progress"

    def finish(self, issue, result, author=None, status="succeeded"):
        task = self.issues[issue]
        run = "run-" + issue
        self.runs[run] = dict(self.runs["run"], id=run, issueId=issue, status=status,
                              agentId=author or task["assigneeAgentId"])
        plan = json.loads(self.documents[issue, "plan"]["body"])
        self.create_document(issue, "result", json.dumps(dict(result, inputs=plan["inputs"])), run)
        task["status"] = "done"


class DispatchTests(unittest.TestCase):
    def setUp(self):
        self.native = Native()
        self.github = None

    def advance(self):
        return feature.FeatureDelivery(self.native, self.github, self.native.config, "expert", "feature").advance()

    def test_lost_create_replays_key_and_checks_initial_plan_before_activation(self):
        self.native.lose_response = True
        with self.assertRaises(ProtocolError):
            self.advance()
        self.assertFalse(self.native.updates)
        self.assertEqual(self.advance()["stage"], "research")
        self.assertEqual(self.native.sent[0], self.native.sent[1])
        self.assertEqual(self.native.sent[0]["blockedByIssueIds"], [])
        self.assertEqual(self.native.updates, [("child", {"status": "todo", "expectedStatusVersion": 0})])

    def test_mismatched_plan_or_dependency_does_not_promote(self):
        self.native.lose_response = True
        with self.assertRaises(ProtocolError):
            self.advance()
        self.native.child["blockedBy"] = [{"id": "human-hold", "status": "cancelled"}]
        with self.assertRaises(feature.FeatureError):
            self.advance()
        self.assertFalse(self.native.updates)

    def test_human_returned_backlog_is_not_reactivated(self):
        self.native.lose_response = True
        with self.assertRaises(ProtocolError):
            self.advance()
        self.native.child["statusVersion"] = 2
        with self.assertRaisesRegex(feature.FeatureError, "untouched reservation"):
            self.advance()
        self.assertFalse(self.native.updates)

    def test_out_of_scope_or_human_held_root_has_no_writes(self):
        self.native.root["projectId"] = "other"
        with self.assertRaises(feature.FeatureError):
            self.advance()
        self.assertFalse(self.native.sent)

    def finish(self, stage, result, **kwargs):
        child = self.advance()
        self.assertEqual(child["stage"], stage)
        self.native.finish(child["issueId"], result, **kwargs)

    def through_prd(self):
        self.finish("research", {"body": "findings"})
        self.finish("prd", {"body": "requirements"})
        self.assertEqual(self.advance()["status"], "in_review")
        self.native.accept()

    def test_edited_approved_prd_disarms_next_stage_without_rewriting_document(self):
        self.through_prd()
        self.native.documents["feature", "prd"]["latestRevisionNumber"] = 2
        with self.assertRaisesRegex(feature.FeatureError, "hold for requalification"):
            self.advance()
        self.assertEqual(len(self.native.by_key), 2)

    def test_wrong_run_author_cannot_supply_stage_result(self):
        self.finish("research", {"body": "untrusted"}, author="another-agent")
        with self.assertRaisesRegex(feature.FeatureError, "writer mismatch"):
            self.advance()
        self.assertEqual(len(self.native.by_key), 1)

    def test_done_before_run_success_schedules_bounded_recheck_and_recovers(self):
        self.finish("research", {"body": "findings"}, status="running")
        wait = self.advance()
        self.assertEqual(wait["status"], "waiting_for_result")
        root = self.native.root
        first_monitor = deepcopy(root["executionPolicy"]["monitor"])
        self.assertEqual(wait["nextCheckAt"], root["monitorNextCheckAt"])
        self.assertEqual(len(self.native.by_key), 1)
        self.assertEqual(self.advance(), wait)
        self.native.trigger_monitor()
        self.assertEqual(self.advance()["status"], "waiting_for_result")
        monitor = root["executionPolicy"]["monitor"]
        for field in ("serviceName", "timeoutAt", "maxAttempts"):
            self.assertEqual(monitor[field], first_monitor[field])
        self.native.runs["run-child"]["status"] = "succeeded"
        self.assertEqual(self.advance()["stage"], "prd")
        self.assertIsNone(root["monitorNextCheckAt"])

    def test_rechecks_stop_at_native_bound_and_failed_producer_is_not_consumed(self):
        self.finish("research", {"body": "findings"}, status="running")
        self.assertEqual(self.advance()["status"], "waiting_for_result")
        self.assertEqual(self.native.root["executionPolicy"]["monitor"]["maxAttempts"], 3)
        for _ in range(2):
            self.native.trigger_monitor()
            self.assertEqual(self.advance()["status"], "waiting_for_result")
        self.native.trigger_monitor()
        self.assertEqual(self.advance()["status"], "hold")
        self.assertIsNone(self.native.root["monitorNextCheckAt"])
        self.native.runs["run-child"]["status"] = "failed"
        with self.assertRaisesRegex(feature.FeatureError, "did not finish successfully"):
            self.advance()
        self.assertEqual(len(self.native.by_key), 1)

    def test_unrelated_monitor_is_not_replaced(self):
        self.finish("research", {"body": "findings"}, status="running")
        self.native.root["executionPolicy"] = {"monitor": {"serviceName": "other", "scheduledBy": "board"}}
        before = deepcopy(self.native.updates)
        with self.assertRaisesRegex(feature.FeatureError, "Unrelated native monitor"):
            self.advance()
        self.assertEqual(self.native.updates, before)

    def test_monitor_policy_cas_preserves_concurrent_board_schedule(self):
        self.finish("research", {"body": "findings"}, status="running")
        update = self.native.update_issue
        board_policy = {"monitor": {"serviceName": "other", "scheduledBy": "board"}}

        def concurrent_schedule(issue, body):
            if issue == "feature":
                self.native.root["executionPolicy"] = board_policy
            return update(issue, body)

        self.native.update_issue = concurrent_schedule
        with self.assertRaisesRegex(ProtocolError, "execution policy changed"):
            self.advance()
        self.assertEqual(self.native.root["executionPolicy"], board_policy)
        self.assertEqual(len(self.native.by_key), 1)

    def test_running_evidence_with_wrong_issue_does_not_schedule_a_wait(self):
        self.finish("research", {"body": "findings"}, status="running")
        self.native.runs["run-child"]["issueId"] = "another-issue"
        before = deepcopy(self.native.updates)
        with self.assertRaisesRegex(ValueError, "Run provenance mismatch"):
            self.advance()
        self.assertEqual(self.native.updates, before)

    def test_worker_rechecks_root_before_begin_and_record_without_root_checkout(self):
        child = self.advance()["issueId"]
        self.native.child["status"] = "in_progress"
        self.native.root["checkoutRunId"] = None  # Expert has yielded to the child.
        worker = feature.FeatureDelivery(self.native, None, self.native.config, "researcher", child)
        self.assertEqual(worker.worker_plan()["stage"], "research")
        for change in ({"status": "cancelled"}, {"status": "in_review"}, {"assigneeAgentId": "other"},
                       {"assigneeUserId": "human"}, {"blockedBy": [{"status": "blocked"}]}):
            with self.subTest(change=change):
                original = deepcopy(self.native.root)
                self.native.root.update(change)
                with self.assertRaises(feature.FeatureError):
                    worker.worker_plan()
                with self.assertRaises(feature.FeatureError):
                    worker.record({"body": "findings"})
                self.assertNotIn((child, "result"), self.native.documents)
                self.native.root.clear()
                self.native.root.update(original)
        self.assertEqual(worker.record({"body": "findings"})["key"], "result")

    def test_document_create_conflict_is_not_overwritten(self):
        self.finish("research", {"body": "findings"})
        self.finish("prd", {"body": "requirements"})
        create = self.native.create_document

        def concurrent_create(issue, key, body):
            create(issue, key, "concurrent edit")
            return create(issue, key, body)

        self.native.create_document = concurrent_create
        with self.assertRaises(DocumentConflict):
            self.advance()
        self.assertEqual(self.native.get_document("feature", "prd")["body"], "concurrent edit")
        self.assertFalse(self.native.cards)

    def test_second_council_approval_binds_corrected_design_and_allows_planner(self):
        self.through_prd()
        self.finish("design", {"body": "design one"})
        self.finish("council", {"verdict": "changes_requested", "blockers": ["blocker"], "dissent": ["dissent"]})
        self.finish("design", {"body": "design two"})
        self.finish("council", {"verdict": "approved", "blockers": [], "dissent": ["dissent retained"]})
        self.assertEqual(self.advance()["status"], "in_review")
        self.assertEqual(self.native.cards[-1]["payload"]["target"]["key"], "design-correction")
        self.native.accept()
        self.assertEqual(self.advance()["stage"], "plan")

    def test_foreign_human_hold_is_not_modified(self):
        self.native.cards.append({"id": "foreign", "status": "pending"})
        with self.assertRaisesRegex(feature.FeatureError, "unrelated human decision"):
            self.advance()
        self.assertFalse(self.native.updates)

    def test_code_correction_replays_first_verdict_after_head_moves(self):
        self.github = GitHub()
        self.through_prd()
        self.finish("design", {"body": "design"})
        self.finish("council", {"verdict": "approved", "blockers": [], "dissent": []})
        self.assertEqual(self.advance()["status"], "in_review")
        self.native.accept()
        self.finish("plan", {"body": "one PR"})
        self.finish("build", self.github.build())
        first_review = self.advance()
        self.native.finish(first_review["issueId"], {"pr": self.github.tuple(), "verdict": "changes_requested",
                                                    "blockers": ["fix"]})
        correction = self.advance()
        self.assertEqual(correction["stage"], "build")
        self.github.head = "c" * 40
        self.native.finish(correction["issueId"], self.github.build())
        self.finish("review", {"pr": self.github.tuple(), "verdict": "approved", "blockers": []})
        hold = self.advance()
        self.assertEqual(hold["stage"], "merge-readiness")
        self.assertEqual(hold["pr"]["head"], "c" * 40)

        self.github.base = "d" * 40
        with self.assertRaisesRegex(feature.FeatureError, "no longer current"):
            self.advance()
        self.assertEqual(len(self.native.cards), 2)


class GitHub:
    def __init__(self):
        self.head, self.base = "a" * 40, "b" * 40

    def read_pr(self, repo, number):
        return {"number": 7, "state": "open", "user": {"id": 70}, "changed_files": 1,
                "base": {"repo": {"full_name": "example/project"}, "ref": "main"},
                "head": {"repo": {"full_name": "example/project"}, "ref": "example-feature", "sha": self.head}}

    def read_base(self, repo, ref):
        return {"ref": "refs/heads/main", "object": {"type": "commit", "sha": self.base}}

    def contains(self, repo, base, head):
        return (base, head) == (self.base, self.head)

    def changed_files(self, repo, number):
        return [{"filename": "src/feature.py", "status": "added"}]

    def build(self):
        return {"number": 7, "head": self.head, "base": self.base, "checks": ["unit tests passed"]}

    def tuple(self):
        return {"repo": "example/project", "number": 7, "baseRef": "main", "headRef": "example-feature",
                "head": self.head, "base": self.base, "authorId": 70}


if __name__ == "__main__":
    unittest.main()
