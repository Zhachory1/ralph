"""Exercise active-only maintenance without discovering or admitting new jobs."""

import os
import unittest
from unittest.mock import patch

from bootstrap import paperclip_maintain as maintain
from evals import test_paperclip_maintain_cli as cli
from evals import test_paperclip_maintain_workflow as fixtures


class ActiveOnlyTest(unittest.TestCase):
    setUp = fixtures.WorkflowTest.setUp
    workflow = fixtures.WorkflowTest.workflow
    actionable = fixtures.WorkflowTest.actionable
    start_writer = fixtures.WorkflowTest.start_writer
    prepared = fixtures.WorkflowTest.prepared

    def forbid_discovery(self):
        self.github.open_pr_refs = lambda author: self.fail("Discovery called")

    def test_inactive_actionable_pr_is_not_discovered_or_admitted(self):
        self.actionable()
        self.forbid_discovery()
        result = self.workflow().poll(active_only=True)
        self.assertEqual(result["status"], "complete")
        self.assertEqual(self.native.created, [])
        self.assertEqual(self.native.list_documents("ledger"), [])
        self.assertEqual(self.native.tasks["tick"]["status"], "done")

    def test_saved_inactive_slot_is_ignored_when_actionable(self):
        self.workflow().poll()
        self.native.finish()
        self.native.actor("tick-2", "routine", "run-tick-2")
        self.actionable()
        self.forbid_discovery()
        self.github.read_pr = lambda *args: self.fail("Inactive slot read")
        self.assertEqual(self.workflow().poll(active_only=True)["status"], "complete")
        self.assertIsNone(self.native.slot()["active"])
        self.assertEqual(self.native.created, [])

    def test_saved_expert_result_advances_to_writer(self):
        self.actionable()
        self.workflow().poll()
        self.native.finish()
        self.native.actor("step-1", "expert", "run-expert")
        self.workflow().record_result(
            {"outcome": "plan", "writer": "builder", "instructions": "Fix", "material": False})
        self.native.finish()
        self.native.actor("tick-2", "routine", "run-tick-2")
        self.forbid_discovery()
        self.assertEqual(self.workflow().poll(active_only=True)["status"], "complete")
        self.assertEqual(len(self.native.created), 2)
        self.assertEqual(self.native.created[-1]["assigneeAgentId"], "builder")

    def test_published_job_settles_without_replacement(self):
        self.start_writer(material=False)
        self.prepared(material=False)
        self.workflow().finish()
        self.native.finish()
        self.native.actor("tick-3", "routine", "run-tick-3")
        self.forbid_discovery()
        self.assertEqual(self.workflow().poll(active_only=True)["status"], "complete")
        self.assertIsNone(self.native.slot()["active"])
        self.assertIn("comment-v1", self.native.slot()["handled"])
        self.assertEqual(len(self.native.created), 2)

    def test_job_becoming_inactive_during_poll_is_not_replaced(self):
        self.actionable()
        self.workflow().poll()
        self.native.finish()
        self.native.actor("tick-2", "routine", "run-tick-2")
        self.forbid_discovery()
        workflow = self.workflow()

        def reconcile(key, doc, data):
            data["active"] = None
            return doc

        workflow._reconcile = reconcile
        self.assertEqual(workflow.poll(active_only=True)["status"], "complete")
        self.assertEqual(len(self.native.created), 1)


class ActiveOnlyCLITest(unittest.TestCase):
    setUp = cli.MaintenanceCLITest.setUp
    call = cli.MaintenanceCLITest.call

    def test_flag_routes_to_poll(self):
        env = {"PAPERCLIP_API_URL": "http://127.0.0.1:3100",
               "PAPERCLIP_API_KEY": "placeholder", "PAPERCLIP_RUN_ID": "run"}
        with patch.dict(os.environ, env, clear=True), patch.object(maintain, "PaperclipClient"), \
                patch.object(maintain, "GitHubCLI"), patch.object(maintain, "MaintenanceWorkflow") as workflow:
            workflow.return_value.poll.return_value = {"status": "complete"}
            self.assertEqual(self.call("poll", "--active-only"), 0)
            workflow.return_value.poll.assert_called_once_with(active_only=True)

    def test_flag_rejected_for_non_poll(self):
        env = {"PAPERCLIP_API_URL": "http://127.0.0.1:3100",
               "PAPERCLIP_API_KEY": "placeholder", "PAPERCLIP_RUN_ID": "run"}
        commands = (("routine",), ("preflight",), ("record-result", "--result", "result"),
                    ("prepare-review", "--workspace", "/work"), ("push",),
                    ("reply", "--source", "source", "--body", "body"),
                    ("resolve", "--source", "source"), ("finish",))
        with patch.dict(os.environ, env, clear=True), \
                patch.object(maintain, "routine_requests") as routine, \
                patch.object(maintain, "PaperclipClient") as client:
            for command in commands:
                with self.subTest(command=command):
                    self.assertNotEqual(self.call(*command, "--active-only"), 0)
            routine.assert_not_called()
            client.assert_not_called()
