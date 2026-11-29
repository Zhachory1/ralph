"""Exercise human holds without native services or GitHub traffic."""

import copy
import json
import unittest
from unittest.mock import patch

from bootstrap import paperclip_maintain as maintain
from bootstrap.paperclip_client import ProtocolError
from evals import test_paperclip_maintain_workflow as fakes


class HoldTest(unittest.TestCase):
    workflow = fakes.WorkflowTest.workflow
    actionable = fakes.WorkflowTest.actionable
    start_writer = fakes.WorkflowTest.start_writer
    prepared = fakes.WorkflowTest.prepared

    def setUp(self):
        self.native, self.github, self.git = fakes.Native(), fakes.GitHub(), fakes.Git()
        self.git.github = self.github

    def start_expert(self):
        self.actionable()
        self.workflow().poll()
        self.native.finish()
        self.native.actor("step-1", "expert", "run-expert")

    def start_reviewer(self):
        self.start_writer()
        self.prepared()
        self.native.finish()
        self.native.actor("tick-3", "routine", "run-tick-3")
        self.workflow().poll()
        self.native.finish()
        self.native.actor("step-3", "reviewer", "run-reviewer")

    def block(self):
        return self.workflow().record_result(
            {"outcome": "block", "reason": "Need a decision", "unblock": "Choose the safe option"})

    def checker(self, name="tick-next"):
        self.native.runs[self.native.run]["status"] = "succeeded"
        self.native.actor(name, "routine", "run-" + name)

    def native_questions(self, lose_first=False):
        create = self.native.create_interaction
        lost = [lose_first]

        def idempotent(task, body):
            key = body["idempotencyKey"]
            matches = [item for item in self.native.interactions.values()
                       if item["idempotencyKey"] == key]
            result = matches[0] if matches else create(task, body)
            if lost[0]:
                lost[0] = False
                raise ProtocolError("Lost create response")
            return result

        self.native.create_interaction = idempotent

    def test_block_result_closes_writes_without_finishing_current_step(self):
        for start in ("start_expert", "start_writer", "start_reviewer"):
            with self.subTest(start=start):
                self.setUp()
                getattr(self, start)()
                task = self.native.task
                workflow = self.workflow()
                with patch.object(self.github, "read_pr", side_effect=maintain.MaintenanceError("offline")):
                    workflow.record_result(
                        {"outcome": "block", "reason": "Need a decision", "unblock": "Choose the safe option"})
                job = self.native.slot()["active"]
                self.assertEqual(job["phase"], "held")
                self.assertIs(job["writesOpen"], False)
                self.assertNotEqual(self.native.tasks[task]["status"], "done")
                self.assertFalse(any(issue == task and body.get("status") == "done"
                                     for issue, body in self.native.updates))

    def test_owner_creates_question_and_checker_does_not_cross_task_write(self):
        self.start_expert()
        result = self.block()
        self.assertEqual(result["status"], "held")
        self.assertEqual(len(self.native.interactions), 1)
        question = next(iter(self.native.interactions.values()))
        self.assertEqual((question["createdByAgentId"], question["sourceRunId"]),
                         ("expert", "run-expert"))
        self.assertEqual(result["taskStatus"], "in_progress")
        self.assertIn("owning actor", result["ownerAction"])
        self.checker()
        with patch.object(self.native, "create_interaction", wraps=self.native.create_interaction) as create:
            result = self.workflow().poll()["jobs"][0]
        self.assertEqual(result["taskStatus"], "in_progress")
        self.assertIn("Do not recreate", result["ownerAction"])
        create.assert_not_called()

    def test_pending_card_does_not_require_status_update(self):
        self.start_expert()
        with patch.object(self.native, "update_issue", side_effect=ProtocolError("Unavailable")) as update:
            result = self.block()
        update.assert_not_called()
        self.assertEqual(result["taskStatus"], "in_progress")
        self.assertIn("native", result["ownerAction"])
        self.assertIn("reassignment", result["ownerAction"])

    def test_concurrent_human_hold_cancel_or_reassignment_is_never_overwritten(self):
        for status, assignee in (("blocked", "expert"), ("cancelled", "expert"), ("in_progress", "builder")):
            with self.subTest(status=status, assignee=assignee):
                self.setUp()
                self.start_expert()
                create = self.native.create_interaction
                descriptor = {"reason": "human decision"}

                def human_change(task, body):
                    result = create(task, body)
                    self.native.tasks[task].update(status=status, assigneeAgentId=assignee,
                                                   unblockDescriptor=descriptor)
                    return result

                with patch.object(self.native, "create_interaction", side_effect=human_change), \
                        patch.object(self.native, "update_issue", wraps=self.native.update_issue) as update:
                    result = self.block()
                update.assert_not_called()
                self.assertEqual(result["taskStatus"], status)
                self.assertEqual(self.native.tasks["step-1"]["assigneeAgentId"], assignee)
                self.assertEqual(self.native.tasks["step-1"]["unblockDescriptor"], descriptor)
                self.assertIn("human block", result["ownerAction"])
                self.checker()
                with patch.object(self.native, "update_issue", wraps=self.native.update_issue) as update:
                    checked = self.workflow().poll()["jobs"][0]
                self.assertEqual(checked["taskStatus"], status)
                self.assertFalse(any(call.args[0] == "step-1" for call in update.call_args_list))
                self.assertEqual(self.native.tasks["step-1"]["unblockDescriptor"], descriptor)

    def test_pending_card_in_review_has_no_posture_warning(self):
        self.start_expert()
        self.block()
        self.native.tasks["step-1"]["status"] = "in_review"
        self.checker()
        result = self.workflow().poll()["jobs"][0]
        self.assertNotIn("ownerAction", result)
        self.assertNotIn("taskStatus", result)

    def test_owner_question_remains_held_before_closing_stale_pr(self):
        self.start_expert()
        self.block()
        self.checker()
        self.native_questions()
        self.github.pr["state"] = "closed"
        self.github.open_pr_refs = lambda author: []
        self.workflow().poll()
        self.assertEqual(len(self.native.interactions), 1)
        question = next(iter(self.native.interactions.values()))
        self.assertEqual(question["issueId"], "step-1")
        self.assertEqual(question["kind"], "ask_user_questions")
        self.assertEqual(question["effectiveResolverPolicy"], "human_only")
        requested = {key: value for key, value in question.items() if key != "effectiveResolverPolicy"}
        self.assertIn("human_only", json.dumps(requested))
        self.assertIn("wake_assignee", json.dumps(question))
        payload = json.dumps(question["payload"])
        self.assertIn("Need a decision", payload)
        self.assertIn("Choose the safe option", payload)
        self.assertTrue(question["idempotencyKey"])
        self.assertEqual(self.native.slot()["active"]["phase"], "held")
        self.assertNotEqual(self.native.tasks["step-1"]["status"], "done")

    def test_unknown_question_creation_is_reconciled_without_duplicate(self):
        self.start_expert()
        self.native_questions(lose_first=True)
        with self.assertRaises(ProtocolError):
            self.block()
        self.checker()
        with patch.object(self.native, "create_interaction", wraps=self.native.create_interaction) as create:
            result = self.workflow().poll()["jobs"][0]
            self.checker("tick-again")
            self.workflow().poll()
        create.assert_not_called()
        self.assertEqual(result["taskStatus"], "in_progress")
        self.assertIn("Do not recreate", result["ownerAction"])
        self.assertEqual(len(self.native.interactions), 1)
        self.assertEqual(self.native.slot()["active"]["phase"], "held")
        self.assertFalse(self.native.slot()["active"]["writesOpen"])
        self.assertEqual(self.native.tasks["step-1"]["status"], "in_progress")

    def test_retained_missing_question_returns_native_owner_request_without_cross_write(self):
        self.start_expert()
        with patch.object(self.native, "create_interaction", side_effect=ProtocolError("Unavailable")):
            with self.assertRaises(ProtocolError):
                self.block()
        self.checker()
        with patch.object(self.native, "create_interaction", wraps=self.native.create_interaction) as create:
            result = self.workflow().poll()
        create.assert_not_called()
        request = result["jobs"][0]["request"]
        self.assertEqual(request["resolverPolicy"], "human_only")
        self.assertEqual(request["payload"]["questionSet"]["questions"][0]["id"], "unblock")
        self.native.actor("step-1", "expert", "run-owner-recovery")
        self.native.tasks["step-1"].update(status="blocked", unblockDescriptor={"reason": "old"})
        with self.assertRaises(maintain.MaintenanceError):
            self.workflow()
        self.native_questions()
        self.native.create_interaction("step-1", request)
        self.checker("tick-owner-requested")
        with patch.object(self.native, "create_interaction", wraps=self.native.create_interaction) as create:
            self.workflow().poll()
        create.assert_not_called()
        self.assertEqual(len(self.native.interactions), 1)
        self.assertFalse(self.native.slot()["active"]["writesOpen"])

    def test_checker_rejects_question_from_wrong_run_or_agent(self):
        for field, value in (("sourceRunId", "run-tick"), ("createdByAgentId", "routine")):
            with self.subTest(field=field):
                self.setUp()
                self.start_expert()
                self.block()
                question = next(iter(self.native.interactions.values()))
                question[field] = value
                self.checker()
                result = self.workflow().poll()
                self.assertEqual(result["status"], "partial")
                self.assertEqual(self.native.slot()["active"]["phase"], "held")
                self.assertFalse(self.native.slot()["active"]["writesOpen"])

    def test_pending_question_on_own_task_prevents_checkout_and_external_io(self):
        self.start_expert()
        self.native.create_interaction("step-1", {
            "kind": "ask_user_questions", "idempotencyKey": "human-question",
            "payload": {}, "resolverPolicy": "human_only"})
        with patch.object(self.native, "checkout_issue", wraps=self.native.checkout_issue) as checkout, \
                patch.object(self.github, "identity", wraps=self.github.identity) as identity:
            with self.assertRaises(maintain.MaintenanceError):
                self.workflow()
        checkout.assert_not_called()
        identity.assert_not_called()
        self.assertEqual(self.git.calls, [])

    def test_pending_question_on_done_ancestor_prevents_child_checkout(self):
        self.start_writer()
        self.assertEqual(self.native.tasks["step-1"]["status"], "done")
        self.native.actor("step-1", "expert", "run-ancestor-question")
        self.native.create_interaction("step-1", {
            "kind": "ask_user_questions", "idempotencyKey": "ancestor-question",
            "payload": {}, "resolverPolicy": "human_only"})
        self.native.runs["run-ancestor-question"]["status"] = "succeeded"
        self.native.actor("step-2", "builder", "run-writer")
        with patch.object(self.native, "checkout_issue", wraps=self.native.checkout_issue) as checkout, \
                patch.object(self.github, "identity", wraps=self.github.identity) as identity:
            with self.assertRaises(maintain.MaintenanceError):
                self.workflow()
        checkout.assert_not_called()
        identity.assert_not_called()
        self.assertEqual(self.git.calls, [])

    def test_done_ancestor_without_question_does_not_hold_child(self):
        self.start_writer()
        self.assertEqual(self.native.tasks["step-1"]["status"], "done")
        self.assertEqual(self.workflow().preflight()["step"], "writer")

    def test_agent_answer_cannot_release_a_human_hold(self):
        self.start_expert()
        self.block()
        self.checker()
        self.native_questions()
        self.workflow().poll()
        question = next(iter(self.native.interactions.values()))
        question.update(status="answered", resolvedByUserId=None, resolvedByAgentId="expert",
                        result={"version": 1, "answers": [
                             {"questionId": "unblock", "optionIds": [], "otherText": "Proceed"}]})
        self.checker("tick-answered")
        self.workflow().poll()
        self.assertEqual(self.native.slot()["active"]["phase"], "held")
        self.assertFalse(self.native.slot()["active"]["writesOpen"])
        self.assertEqual(len(self.native.created), 1)

    def answer(self):
        self.start_expert()
        self.block()
        self.checker()
        self.native_questions()
        self.workflow().poll()
        question = next(iter(self.native.interactions.values()))
        question.update(status="answered", resolvedByUserId="human", resolvedByAgentId=None,
                        result={"version": 1, "answers": [
                            {"questionId": "unblock", "optionIds": [], "otherText": "Use the scoped repair"}]})

    def test_native_human_answer_releases_only_for_a_fresh_job(self):
        self.answer()
        self.checker("tick-answered")
        self.workflow().poll()
        self.assertIsNone(self.native.slot()["active"])
        self.assertEqual(self.native.slot()["handled"], [])
        self.checker("tick-fresh")
        self.workflow().poll()
        self.assertEqual(len(self.native.created), 2)
        self.assertEqual(self.native.created[-1]["assigneeAgentId"], "expert")

    def test_not_sent_intent_survives_answer_and_fresh_job(self):
        self.start_writer(material=False)
        self.prepared(material=False)
        with patch.object(self.git, "push", side_effect=maintain.DispatchNotStarted("Not started")):
            with self.assertRaises(maintain.MaintenanceError):
                self.workflow().apply_effect("push")
        effects = copy.deepcopy(self.native.slot()["effects"])
        entry = next(iter(effects.values()))
        self.assertEqual(entry["status"], "not_sent")
        ref = entry["intentRef"]
        intent = self.native.get_document(ref["taskId"], ref["key"])
        self.native.runs[self.native.run]["status"] = "succeeded"
        self.native.actor("step-2", "builder", "run-block-after-push")
        self.block()
        question = next(iter(self.native.interactions.values()))
        question.update(status="answered", resolvedByUserId="human", resolvedByAgentId=None,
                        result={"version": 1, "answers": [
                            {"questionId": "unblock", "optionIds": [], "otherText": "Proceed"}]})
        self.checker("tick-settle")
        self.workflow().poll()
        self.assertIsNone(self.native.slot()["active"])
        self.checker("tick-new-job")
        self.workflow().poll()
        self.assertEqual(self.native.slot()["effects"], effects)
        self.assertEqual(self.native.get_document(ref["taskId"], ref["key"]), intent)
        self.assertEqual(self.native.slot()["active"]["clarifications"], 0)
        self.assertEqual(self.native.slot()["active"]["corrections"], 0)
        self.assertNotIn("push", self.git.calls)

    def test_human_answer_does_not_release_a_live_execution(self):
        self.answer()
        self.native.runs["run-expert"]["status"] = "running"
        self.checker("tick-answered")
        self.workflow().poll()
        self.assertEqual(self.native.slot()["active"]["phase"], "held")

    def test_answer_does_not_release_or_retry_unknown_effect(self):
        self.start_writer(material=False)
        self.prepared(material=False)
        self.github.reject_reply = True
        with self.assertRaises(maintain.MaintenanceError):
            self.workflow().finish()
        self.native.runs[self.native.run]["status"] = "succeeded"
        self.native.actor("step-2", "builder", "run-block-after-unknown")
        self.block()
        effects = copy.deepcopy(self.native.slot()["effects"])
        self.assertTrue(any(item["status"] == "unknown" for item in effects.values()))
        question = next(iter(self.native.interactions.values()))
        question.update(status="answered", resolvedByUserId="human", resolvedByAgentId=None,
                        result={"version": 1, "answers": [
                            {"questionId": "unblock", "optionIds": [], "otherText": "Proceed"}]})
        self.checker("tick-unknown")
        self.workflow().poll()
        self.assertEqual(self.native.slot()["active"]["phase"], "held")
        self.assertEqual(self.native.slot()["effects"], effects)
        self.assertEqual(self.github.replies, [])
        self.assertEqual(len(self.native.created), 2)

    def test_another_pending_question_still_blocks_settlement(self):
        self.answer()
        self.native.actor("step-1", "expert", "run-another-question")
        self.native.create_interaction("step-1", {
            "kind": "request_confirmation", "idempotencyKey": "another-human-gate", "payload": {}})
        self.checker("tick-answered")
        self.workflow().poll()
        self.assertEqual(self.native.slot()["active"]["phase"], "held")

    def test_clarification_is_one_round_with_the_same_writer(self):
        self.start_writer(material=False)
        self.workflow().record_result({"outcome": "clarify", "question": "Which requirement?"})
        self.native.finish()
        self.native.actor("tick-3", "routine", "run-tick-3")
        self.workflow().poll()
        self.native.finish()
        self.native.actor("step-3", "expert", "run-answer")
        self.workflow().record_result({"outcome": "answer", "instructions": "Keep the approved scope"})
        self.native.finish()
        self.native.actor("tick-4", "routine", "run-tick-4")
        self.workflow().poll()
        self.native.finish()
        self.native.actor("step-4", "builder", "run-writer-again")
        with self.assertRaises(maintain.MaintenanceError):
            self.workflow().record_result({"outcome": "clarify", "question": "One more?"})
        self.assertEqual(self.native.slot()["active"]["clarifications"], 1)
        self.assertEqual(self.native.slot()["active"]["writer"], "builder")
        self.assertEqual(self.native.created[-1]["assigneeAgentId"], "builder")

    def reject_review(self):
        return self.workflow().record_result({
            "outcome": "changes", "workspace": "/virtual/reviewer",
            "instructions": "Repair the incorrect branch",
            "checks": [{"command": "inspect", "outcome": "passed"}]})

    def test_second_review_rejection_is_a_human_hold_not_another_repair(self):
        self.start_reviewer()
        self.reject_review()
        self.native.finish()
        self.native.actor("tick-4", "routine", "run-tick-4")
        self.workflow().poll()
        self.native.finish()
        self.native.actor("step-4", "builder", "run-repair")
        self.prepared()
        self.native.finish()
        self.native.actor("tick-5", "routine", "run-tick-5")
        self.workflow().poll()
        self.native.finish()
        self.native.actor("step-5", "reviewer", "run-review-again")
        self.reject_review()
        self.assertNotEqual(self.native.tasks["step-5"]["status"], "done")
        self.checker("tick-6")
        self.workflow().poll()
        self.assertEqual(len(self.native.created), 5)
        self.assertEqual(self.native.slot()["active"]["phase"], "held")
        self.assertEqual(len(self.native.interactions), 1)

    def test_unrelated_clean_pr_does_not_start_model_while_first_is_held(self):
        self.start_expert()
        self.block()
        self.checker()
        self.native_questions()
        second = copy.deepcopy(self.github.pr)
        second["number"] = 2
        self.github.open_pr_refs = lambda author: [("owner/repo", 1), ("owner/repo", 2)]
        read_pr = self.github.read_pr
        self.github.read_pr = lambda repo, number: (
            copy.deepcopy(second) if number == 2 else read_pr(repo, number))
        original_snapshot = self.github.snapshot
        snapshots = []

        def snapshot(repo, number, confirmed_receipt_ids=(), expected_pr=None):
            snapshots.append(number)
            if number == 1:
                return original_snapshot(repo, number, confirmed_receipt_ids, expected_pr=expected_pr)
            return {"pr": copy.deepcopy(second), "feedback": [], "items": {}, "failed": [],
                    "pending": False, "conflict": False}

        self.github.snapshot = snapshot
        self.workflow().poll()
        self.assertIn(2, snapshots)
        self.assertEqual(len(self.native.created), 1)
        self.assertEqual(self.native.slot()["active"]["phase"], "held")


if __name__ == "__main__":
    unittest.main()
