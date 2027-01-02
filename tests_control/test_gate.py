"""Gate tests against a real local bare Git repository and fake Tuff answers."""

import copy
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from ralph_control.contracts import action_digest, action_question_marker, make_action, validate_action
from ralph_control.gate import Gate, GateError
from ralph_control.plans import TEMPLATES, synthesize_plan
from ralph_control.tuff import TuffError


def git(*args, cwd=None):
    return subprocess.run(
        ["git", *args], cwd=cwd, text=True, timeout=20,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
    )


def make_commit(repo, content="proof"):
    repo.mkdir(parents=True, exist_ok=True)
    git("init", "-q", "-b", "main", cwd=repo)
    git("config", "user.name", "Proof Test", cwd=repo)
    git("config", "user.email", "proof@example.invalid", cwd=repo)
    (repo / "RESULT.md").write_text(content, encoding="utf-8")
    git("add", "RESULT.md", cwd=repo)
    commit = git("commit", "-q", "-m", content, cwd=repo)
    if commit.returncode != 0:
        raise AssertionError("commit failed")
    return git("rev-parse", "HEAD", cwd=repo).stdout.strip()


class FakeStore:
    def __init__(self):
        self.requests = {"run-1": {"work_item_ref": "task-1"}}
        self.plans = {}
        self.actions = {}
        self.question_markers = {}
        self.receipts = {}

    def get_plan(self, run_id):
        return self.plans.get(run_id)

    def create_action(self, descriptor, destination, destination_digest_value):
        validate_action(descriptor)
        action_id = descriptor["action_id"]
        if action_id in self.actions:
            row = self.actions[action_id]
            if (row["descriptor"] != descriptor
                    or row["destination"] != destination
                    or row["destination_digest"] != destination_digest_value):
                raise ValueError("action conflict")
            return row
        digest = action_digest(descriptor)
        row = {
            "action_id": action_id, "run_id": descriptor["run_id"],
            "step_id": descriptor["step_id"], "descriptor": copy.deepcopy(descriptor),
            "descriptor_digest": digest, "state": "prepared",
            "question_marker": action_question_marker(action_id, digest, destination_digest_value),
            "question_id": None, "expected_choice": "Approve",
            "destination": copy.deepcopy(destination),
            "destination_digest": destination_digest_value,
            "execution_token": None, "execution_phase": None,
            "decision": None, "attempts": 0, "result": None, "last_error": None,
        }
        self.actions[action_id] = row
        return row

    def get_action(self, action_id):
        return self.actions.get(action_id)

    def get_request(self, run_id):
        return self.requests.get(run_id)

    def find_question(self, marker):
        qid = self.question_markers.get(marker)
        return {"question_id": qid, "question_marker": marker} if qid else None

    def record_plan_question(self, question_id, question_marker, task_id, run_id, purpose, question, action_id=None):
        self.question_markers[question_marker] = question_id

    def set_action_question(self, action_id, question_id):
        row = self.actions[action_id]
        if row["question_id"] not in (None, question_id):
            raise ValueError("question conflict")
        row["question_id"] = question_id
        if row["state"] in ("prepared", "asking"):
            row["state"] = "asking"
        return row

    def set_action_decision(self, action_id, state, decision=None, error=None):
        row = self.actions[action_id]
        if row["state"] == "asking":
            row["state"] = state
            row["decision"] = decision
            row["last_error"] = error
        return row

    def mark_blocked(self, action_id, error, decision=None):
        row = self.actions[action_id]
        if row["state"] != "succeeded":
            row["state"] = "blocked"
            row["last_error"] = error
            if decision is not None:
                row["decision"] = decision
        return row

    def block_if_pre_publish(self, action_id, error, decision=None):
        row = self.actions[action_id]
        if (row["state"] in ("prepared", "asking", "approved")
                or (row["state"] == "executing" and row.get("execution_phase") == "claimed")):
            row["state"] = "blocked"
            row["last_error"] = error
            if decision is not None:
                row["decision"] = decision
            return row
        return None

    def claim_execution(self, action_id, token):
        row = self.actions[action_id]
        if not (row["state"] == "approved"
                or (row["state"] == "executing" and row["execution_phase"] == "claimed")):
            return None
        row["state"] = "executing"
        row["execution_token"] = token
        row["execution_phase"] = "claimed"
        row["attempts"] += 1
        return row

    def mark_publishing(self, action_id, token):
        row = self.actions[action_id]
        if (row["state"] != "executing" or row["execution_token"] != token
                or row["execution_phase"] != "claimed"):
            return None
        row["execution_phase"] = "publishing"
        return row

    def finish_action(self, action_id, state, token, result=None, error=None):
        row = self.actions[action_id]
        if row["state"] == "succeeded" or row["execution_token"] != token:
            return row
        row["state"] = state
        if result is not None:
            row["result"] = result
        row["last_error"] = error
        return row

    def finish_succeeded(self, action_id, result):
        row = self.actions[action_id]
        if row["state"] != "succeeded":
            row["state"] = "succeeded"
            row["result"] = result
            row["last_error"] = None
        return row

    def record_receipt(self, receipt_key, action_id, remote_state, details=None):
        if action_id in self.receipts:
            row = self.receipts[action_id]
            if row["receipt_key"] != receipt_key:
                raise ValueError("receipt conflict")
            return row
        row = {"receipt_key": receipt_key, "action_id": action_id,
               "remote_state": remote_state, "details": details or {}}
        self.receipts[action_id] = row
        return row


class FakeAdapter:
    def __init__(self):
        self.questions = {}
        self.answers = {}
        self.asked = []
        self.comments = {}
        self.fail_next_ask = False
        self._next = 0

    def find_question(self, marker, choices=("Approve", "Deny"), expected_question=None):
        for qid, question_marker in self.questions.items():
            if question_marker == marker:
                return qid
        return None

    def ask(self, question, marker, choices=("Approve", "Deny")):
        self._next += 1
        qid = "q-%d" % self._next
        self.questions[qid] = marker
        self.asked.append((question, marker, choices))
        if self.fail_next_ask:
            self.fail_next_ask = False
            raise TuffError("response lost after create")
        return qid

    def get_answer(self, question_id):
        return self.answers.get(question_id, {"question_id": question_id, "answered": False})


class GateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.bare = root / "proof-main.git"
        git("init", "--bare", "-q", str(self.bare))
        self.artifact_root = root / "artifacts"
        bundle_dir = self.artifact_root / "bundles"
        bundle_dir.mkdir(parents=True)
        repo = root / "source"
        self.commit = make_commit(repo)
        result = subprocess.run(
            ["git", "-C", str(repo), "bundle", "create", "-", "HEAD"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
        )
        if result.returncode != 0:
            self.fail("bundle creation failed")
        self.digest = hashlib.sha256(result.stdout).hexdigest()
        self.bundle = bundle_dir / (self.digest + ".bundle")
        self.bundle.write_bytes(result.stdout)
        self.store = FakeStore()
        self.store.plans["run-1"] = {"plan": synthesize_plan({
            "source": "tuff", "source_key": "gate-run", "objective": "Publish the proof artifact",
        })}
        self.adapter = FakeAdapter()
        self.gate = Gate(self.store, lambda task_id: self.adapter,
                         self.artifact_root,
                         {"proof-main": {"remote": str(self.bare), "branches": ["ralph-proof"]}})

    def tearDown(self):
        self.tmp.cleanup()

    def descriptor(self, step="publish", branch="ralph-proof"):
        return make_action(
            kind="git.publish_branch", target="proof-main", branch=branch,
            revision=self.commit, artifact_digest=self.digest,
            run_id="run-1", step_id=step,
        )

    def approve(self, action_id):
        qid = self.store.actions[action_id]["question_id"]
        self.adapter.answers[qid] = {
            "question_id": qid, "answered": True, "label": "Approve", "text": None,
            "answered_by": "owner", "answered_by_name": "Owner",
        }
        return qid

    def test_approved_action_publishes_once_and_replay_is_idempotent(self):
        descriptor = self.descriptor()
        asked = self.gate.prepare_action(descriptor)
        self.assertEqual(asked["state"], "asking")
        self.approve(descriptor["action_id"])
        self.assertEqual(self.gate.poll_action(descriptor["action_id"])["state"], "approved")
        result = self.gate.execute_action(descriptor["action_id"])
        self.assertEqual(result["state"], "succeeded")
        self.assertEqual(result["attempts"], 1)
        ref = git("--git-dir", str(self.bare), "rev-parse", "refs/heads/ralph-proof")
        self.assertEqual(ref.stdout.strip(), self.commit)
        replay = self.gate.execute_action(descriptor["action_id"])
        self.assertEqual(replay["state"], "succeeded")
        self.assertEqual(replay["attempts"], 1)

    def test_stored_legacy_feature_v1_plan_with_review_still_asks(self):
        legacy = copy.deepcopy(TEMPLATES[("feature-delivery", 1)])
        legacy["objective"] = "Legacy feature request"
        legacy["steps"][0]["objective"] = "Legacy feature request"
        self.store.plans["run-1"] = {"plan": legacy}
        prepared = self.gate.prepare_action(self.descriptor())
        self.assertEqual(prepared["state"], "asking")

    def test_legacy_unreviewed_plan_cannot_prepare_or_publish(self):
        legacy = copy.deepcopy(self.store.plans["run-1"]["plan"])
        legacy["steps"] = [
            {"id": "implement", "type": "agent_task", "role": "software_engineer",
             "objective": "Implement"},
            {"id": "publish", "type": "policy_action", "kind": "git.publish_branch",
             "target": "proof-main", "branch": "ralph-proof", "needs": ["implement"]},
        ]
        self.store.plans["run-1"] = {"plan": legacy}
        descriptor = self.descriptor()
        prepared = self.gate.prepare_action(descriptor)
        self.assertEqual(prepared["state"], "blocked")
        self.assertIn("replanning", prepared["error"])
        self.assertEqual(self.adapter.asked, [])
        ref = git("--git-dir", str(self.bare), "rev-parse", "--verify", "refs/heads/ralph-proof")
        self.assertNotEqual(ref.returncode, 0)

    def test_legacy_unreviewed_plan_blocks_already_approved_action(self):
        descriptor = self.descriptor()
        self.gate.prepare_action(descriptor)
        self.approve(descriptor["action_id"])
        self.assertEqual(self.gate.poll_action(descriptor["action_id"])["state"], "approved")
        legacy = copy.deepcopy(self.store.plans["run-1"]["plan"])
        legacy["steps"] = [
            {"id": "implement", "type": "agent_task", "role": "software_engineer",
             "objective": "Implement"},
            {"id": "publish", "type": "policy_action", "kind": "git.publish_branch",
             "target": "proof-main", "branch": "ralph-proof", "needs": ["implement"]},
        ]
        self.store.plans["run-1"] = {"plan": legacy}
        with self.assertRaisesRegex(GateError, "replanning"):
            self.gate.execute_action(descriptor["action_id"])
        ref = git("--git-dir", str(self.bare), "rev-parse", "--verify", "refs/heads/ralph-proof")
        self.assertNotEqual(ref.returncode, 0)
        self.assertEqual(self.store.actions[descriptor["action_id"]]["state"], "blocked")

    def test_missing_plan_blocks_preparation_and_asking(self):
        self.store.plans.clear()
        descriptor = self.descriptor()
        prepared = self.gate.prepare_action(descriptor)
        self.assertEqual(prepared["state"], "blocked")
        self.assertIn("plan is missing", prepared["error"])
        self.assertEqual(self.adapter.asked, [])

    def test_legacy_plan_blocks_asking_with_replanning_reason(self):
        descriptor = self.descriptor()
        self.gate.prepare_action(descriptor)
        legacy = copy.deepcopy(self.store.plans["run-1"]["plan"])
        legacy["steps"] = [
            {"id": "implement", "type": "agent_task", "role": "software_engineer",
             "objective": "Implement"},
            {"id": "publish", "type": "policy_action", "kind": "git.publish_branch",
             "target": "proof-main", "branch": "ralph-proof", "needs": ["implement"]},
        ]
        self.store.plans["run-1"] = {"plan": legacy}
        polled = self.gate.poll_action(descriptor["action_id"])
        self.assertEqual(polled["state"], "blocked")
        self.assertIn("replanning", polled["error"])

    def test_legacy_plan_preserves_in_progress_reconciliation_state(self):
        descriptor = self.descriptor()
        action_id = descriptor["action_id"]
        self.gate.prepare_action(descriptor)
        self.approve(action_id)
        self.gate.poll_action(action_id)
        legacy = copy.deepcopy(self.store.plans["run-1"]["plan"])
        legacy["steps"] = [
            {"id": "implement", "type": "agent_task", "role": "software_engineer",
             "objective": "Implement"},
            {"id": "publish", "type": "policy_action", "kind": "git.publish_branch",
             "target": "proof-main", "branch": "ralph-proof", "needs": ["implement"]},
        ]
        self.store.plans["run-1"] = {"plan": legacy}
        self.assertIsNotNone(self.store.claim_execution(action_id, "live-token"))
        self.assertIsNotNone(self.store.mark_publishing(action_id, "live-token"))
        with self.assertRaisesRegex(GateError, "already in progress or outcome is unknown"):
            self.gate.execute_action(action_id)
        row = self.store.actions[action_id]
        self.assertEqual(row["state"], "executing")
        self.assertEqual(row["execution_phase"], "publishing")
        self.assertEqual(row["execution_token"], "live-token")
        ref = git("--git-dir", str(self.bare), "rev-parse", "--verify", "refs/heads/ralph-proof")
        self.assertNotEqual(ref.returncode, 0)

    def test_legacy_plan_prepare_reentry_preserves_publishing(self):
        descriptor = self.descriptor()
        action_id = descriptor["action_id"]
        self.gate.prepare_action(descriptor)
        self.approve(action_id)
        self.gate.poll_action(action_id)
        legacy = copy.deepcopy(self.store.plans["run-1"]["plan"])
        legacy["steps"] = [
            {"id": "implement", "type": "agent_task", "role": "software_engineer",
             "objective": "Implement"},
            {"id": "publish", "type": "policy_action", "kind": "git.publish_branch",
             "target": "proof-main", "branch": "ralph-proof", "needs": ["implement"]},
        ]
        self.store.plans["run-1"] = {"plan": legacy}
        self.assertIsNotNone(self.store.claim_execution(action_id, "live-token"))
        self.assertIsNotNone(self.store.mark_publishing(action_id, "live-token"))
        reentered = self.gate.prepare_action(descriptor)
        self.assertEqual(reentered["state"], "executing")
        self.assertEqual(reentered["execution_phase"], "publishing")
        row = self.store.actions[action_id]
        self.assertEqual(row["state"], "executing")
        self.assertEqual(row["execution_token"], "live-token")

    def test_legacy_plan_block_race_to_publishing_is_not_overwritten(self):
        descriptor = self.descriptor()
        action_id = descriptor["action_id"]
        self.gate.prepare_action(descriptor)
        self.approve(action_id)
        self.gate.poll_action(action_id)
        legacy = copy.deepcopy(self.store.plans["run-1"]["plan"])
        legacy["steps"] = [
            {"id": "implement", "type": "agent_task", "role": "software_engineer",
             "objective": "Implement"},
            {"id": "publish", "type": "policy_action", "kind": "git.publish_branch",
             "target": "proof-main", "branch": "ralph-proof", "needs": ["implement"]},
        ]
        self.store.plans["run-1"] = {"plan": legacy}

        def race_to_publishing(target_id, reason):
            row = self.store.actions[target_id]
            row["state"] = "executing"
            row["execution_phase"] = "publishing"
            row["execution_token"] = "race-token"
            return None

        self.store.block_if_pre_publish = race_to_publishing
        with self.assertRaisesRegex(GateError, "already in progress"):
            self.gate.execute_action(action_id)
        row = self.store.actions[action_id]
        self.assertEqual(row["state"], "executing")
        self.assertEqual(row["execution_phase"], "publishing")
        self.assertEqual(row["execution_token"], "race-token")
        ref = git("--git-dir", str(self.bare), "rev-parse", "--verify", "refs/heads/ralph-proof")
        self.assertNotEqual(ref.returncode, 0)

    def test_gate_summary_hides_raw_internal_errors(self):
        descriptor = self.descriptor()
        self.gate.prepare_action(descriptor)
        row = self.store.actions[descriptor["action_id"]]
        row["last_error"] = "fatal: '/private/host/secret/path' git timeout args --token=secret"
        summary = self.gate._summary(row)
        self.assertNotIn("/private/host/secret", str(summary))
        self.assertNotIn("secret", str(summary).lower())
        self.assertIn("inspect gate logs", summary["error"])

    def _race_to_publishing(self, target_id, reason, decision=None):
        row = self.store.actions[target_id]
        row["state"] = "executing"
        row["execution_phase"] = "publishing"
        row["execution_token"] = "race-token"
        return None

    def test_destination_drift_block_race_preserves_publishing(self):
        descriptor = self.descriptor()
        action_id = descriptor["action_id"]
        self.gate.prepare_action(descriptor)
        self.approve(action_id)
        self.gate.poll_action(action_id)
        other = Path(self.tmp.name) / "other.git"
        git("init", "--bare", "-q", str(other))
        self.gate.targets["proof-main"]["remote"] = str(other)
        self.store.block_if_pre_publish = self._race_to_publishing
        with self.assertRaisesRegex(GateError, "already in progress"):
            self.gate.execute_action(action_id)
        row = self.store.actions[action_id]
        self.assertEqual(row["state"], "executing")
        self.assertEqual(row["execution_phase"], "publishing")
        self.assertEqual(row["execution_token"], "race-token")

    def test_ref_drift_block_race_preserves_publishing(self):
        descriptor = self.descriptor()
        action_id = descriptor["action_id"]
        self.gate.prepare_action(descriptor)
        self.approve(action_id)
        self.gate.poll_action(action_id)
        scratch = Path(self.tmp.name) / "drift"
        git("init", "-q", "-b", "main", str(scratch))
        git("config", "user.name", "Other", cwd=scratch)
        git("config", "user.email", "other@example.invalid", cwd=scratch)
        (scratch / "OTHER.md").write_text("other", encoding="utf-8")
        git("add", "OTHER.md", cwd=scratch)
        git("commit", "-q", "-m", "other", cwd=scratch)
        git("push", "-q", str(self.bare), "HEAD:refs/heads/ralph-proof", cwd=scratch)
        self.store.block_if_pre_publish = self._race_to_publishing
        with self.assertRaisesRegex(GateError, "already in progress"):
            self.gate.execute_action(action_id)
        row = self.store.actions[action_id]
        self.assertEqual(row["state"], "executing")
        self.assertEqual(row["execution_phase"], "publishing")
        self.assertEqual(row["execution_token"], "race-token")

    def test_live_approval_recheck_block_race_preserves_publishing(self):
        descriptor = self.descriptor()
        action_id = descriptor["action_id"]
        self.gate.prepare_action(descriptor)
        self.approve(action_id)
        self.gate.poll_action(action_id)
        qid = self.store.actions[action_id]["question_id"]
        self.adapter.answers[qid] = {
            "question_id": qid, "answered": True, "label": "Deny", "text": None,
            "answered_by": "owner", "answered_by_name": "Owner",
        }
        self.store.block_if_pre_publish = self._race_to_publishing
        with self.assertRaisesRegex(GateError, "already in progress"):
            self.gate.execute_action(action_id)
        row = self.store.actions[action_id]
        self.assertEqual(row["state"], "executing")
        self.assertEqual(row["execution_phase"], "publishing")
        self.assertEqual(row["execution_token"], "race-token")
        ref = git("--git-dir", str(self.bare), "rev-parse", "--verify", "refs/heads/ralph-proof")
        self.assertNotEqual(ref.returncode, 0)

    def test_legacy_plan_still_reconciles_remote_commit_without_second_push(self):
        descriptor = self.descriptor()
        action_id = descriptor["action_id"]
        self.gate.prepare_action(descriptor)
        self.approve(action_id)
        self.gate.poll_action(action_id)
        git("-C", str(Path(self.tmp.name) / "source"), "push", "-q", str(self.bare),
            "HEAD:refs/heads/ralph-proof")
        legacy = copy.deepcopy(self.store.plans["run-1"]["plan"])
        legacy["steps"] = [
            {"id": "implement", "type": "agent_task", "role": "software_engineer",
             "objective": "Implement"},
            {"id": "publish", "type": "policy_action", "kind": "git.publish_branch",
             "target": "proof-main", "branch": "ralph-proof", "needs": ["implement"]},
        ]
        self.store.plans["run-1"] = {"plan": legacy}
        result = self.gate.execute_action(action_id)
        self.assertEqual(result["state"], "succeeded")
        ref = git("--git-dir", str(self.bare), "rev-parse", "refs/heads/ralph-proof")
        self.assertEqual(ref.stdout.strip(), self.commit)

    def test_denial_does_not_publish(self):
        descriptor = self.descriptor()
        self.gate.prepare_action(descriptor)
        qid = self.store.actions[descriptor["action_id"]]["question_id"]
        self.adapter.answers[qid] = {
            "question_id": qid, "answered": True, "label": "Deny", "text": None,
            "answered_by": "owner", "answered_by_name": "Owner",
        }
        self.assertEqual(self.gate.poll_action(descriptor["action_id"])["state"], "denied")
        with self.assertRaisesRegex(GateError, "not approved"):
            self.gate.execute_action(descriptor["action_id"])
        ref = git("--git-dir", str(self.bare), "rev-parse", "--verify", "refs/heads/ralph-proof")
        self.assertNotEqual(ref.returncode, 0)

    def test_standing_approval_and_free_text_do_not_authorize(self):
        for bad in (
            {"answered": True, "label": "Approve", "standing": True},
            {"answered": True, "label": "Approve", "text": "go ahead"},
            {"answered": True, "label": "Approve always"},
        ):
            descriptor = self.descriptor(step="publish_" + str(len(self.store.actions)))
            self.gate.prepare_action(descriptor)
            qid = self.store.actions[descriptor["action_id"]]["question_id"]
            answer = {"question_id": qid, "answered_by": "owner"}
            answer.update(bad)
            self.adapter.answers[qid] = answer
            self.assertEqual(self.gate.poll_action(descriptor["action_id"])["state"], "blocked")
            with self.assertRaisesRegex(GateError, "not approved"):
                self.gate.execute_action(descriptor["action_id"])
            ref = git("--git-dir", str(self.bare), "rev-parse", "--verify", "refs/heads/ralph-proof")
            self.assertNotEqual(ref.returncode, 0)

    def test_changed_branch_after_approval_is_stale(self):
        descriptor = self.descriptor()
        self.gate.prepare_action(descriptor)
        self.approve(descriptor["action_id"])
        self.assertEqual(self.gate.poll_action(descriptor["action_id"])["state"], "approved")
        scratch = Path(self.tmp.name) / "push-competing"
        git("init", "-q", "-b", "main", str(scratch))
        git("config", "user.name", "Other", cwd=scratch)
        git("config", "user.email", "other@example.invalid", cwd=scratch)
        (scratch / "OTHER.md").write_text("other", encoding="utf-8")
        git("add", "OTHER.md", cwd=scratch)
        git("commit", "-q", "-m", "other", cwd=scratch)
        other_commit = git("rev-parse", "HEAD", cwd=scratch).stdout.strip()
        self.assertNotEqual(other_commit, self.commit)
        git("push", "-q", str(self.bare), "HEAD:refs/heads/ralph-proof", cwd=scratch)
        with self.assertRaisesRegex(GateError, "changed after approval"):
            self.gate.execute_action(descriptor["action_id"])
        ref = git("--git-dir", str(self.bare), "rev-parse", "refs/heads/ralph-proof")
        self.assertEqual(ref.stdout.strip(), other_commit)
        self.assertEqual(self.store.actions[descriptor["action_id"]]["state"], "blocked")

    def test_tampered_bundle_never_publishes(self):
        descriptor = self.descriptor()
        self.gate.prepare_action(descriptor)
        self.approve(descriptor["action_id"])
        self.gate.poll_action(descriptor["action_id"])
        self.bundle.write_bytes(b"tampered")
        with self.assertRaisesRegex(GateError, "digest mismatch"):
            self.gate.execute_action(descriptor["action_id"])
        ref = git("--git-dir", str(self.bare), "rev-parse", "--verify", "refs/heads/ralph-proof")
        self.assertNotEqual(ref.returncode, 0)

    def test_lost_response_after_publish_reconciles_instead_of_repeating(self):
        descriptor = self.descriptor()
        self.gate.prepare_action(descriptor)
        self.approve(descriptor["action_id"])
        self.gate.poll_action(descriptor["action_id"])
        original = self.gate._publish
        calls = []

        def publish_then_lose(desc, bundle, remote):
            calls.append(1)
            original(desc, bundle, remote)
            raise GateError("simulated lost response")

        self.gate._publish = publish_then_lose
        result = self.gate.execute_action(descriptor["action_id"])
        self.assertEqual(result["state"], "succeeded")
        self.assertEqual(len(calls), 1)
        self.assertEqual(result["attempts"], 1)
        ref = git("--git-dir", str(self.bare), "rev-parse", "refs/heads/ralph-proof")
        self.assertEqual(ref.stdout.strip(), self.commit)

    def test_uncertain_question_creation_is_reconciled_without_second_question(self):
        descriptor = self.descriptor()
        self.adapter.fail_next_ask = True
        with self.assertRaises(TuffError):
            self.gate.prepare_action(descriptor)
        self.assertEqual(len(self.adapter.asked), 1)
        result = self.gate.prepare_action(descriptor)
        self.assertEqual(result["state"], "asking")
        self.assertEqual(len(self.adapter.asked), 1)
        self.assertEqual(result["question_id"], "q-1")

    def test_approval_card_names_concrete_destination_and_full_ref(self):
        self.gate.prepare_action(self.descriptor())
        question = self.adapter.asked[0][0]
        self.assertIn("Destination: `" + str(self.bare) + "`", question)
        self.assertIn("Branch: `ralph-proof`", question)
        self.assertIn("Full ref: `refs/heads/ralph-proof`", question)

    def test_branch_policy_is_enforced_before_asking(self):
        with self.assertRaisesRegex(GateError, "branch is not allowed"):
            self.gate.prepare_action(self.descriptor(branch="unapproved"))
        self.assertEqual(self.adapter.asked, [])

    def test_destination_mapping_change_after_approval_is_stale(self):
        descriptor = self.descriptor()
        self.gate.prepare_action(descriptor)
        self.approve(descriptor["action_id"])
        self.gate.poll_action(descriptor["action_id"])
        other = Path(self.tmp.name) / "other.git"
        git("init", "--bare", "-q", str(other))
        self.gate.targets["proof-main"]["remote"] = str(other)
        with self.assertRaisesRegex(GateError, "destination mapping changed"):
            self.gate.execute_action(descriptor["action_id"])
        for bare in (self.bare, other):
            ref = git("--git-dir", str(bare), "rev-parse", "--verify", "refs/heads/ralph-proof")
            self.assertNotEqual(ref.returncode, 0)
        self.assertEqual(self.store.actions[descriptor["action_id"]]["state"], "blocked")

    def test_unknown_outcome_is_reconcile_only_and_never_republishes(self):
        descriptor = self.descriptor()
        self.gate.prepare_action(descriptor)
        self.approve(descriptor["action_id"])
        self.gate.poll_action(descriptor["action_id"])
        original = self.gate._publish
        calls = []

        def fail_before_publish(desc, bundle, remote):
            calls.append(1)
            raise GateError("transport lost before response")

        self.gate._publish = fail_before_publish
        with self.assertRaisesRegex(GateError, "outcome is unknown"):
            self.gate.execute_action(descriptor["action_id"])
        self.assertEqual(self.store.actions[descriptor["action_id"]]["state"], "outcome_unknown")
        self.assertEqual(self.store.actions[descriptor["action_id"]]["attempts"], 1)
        self.gate._publish = original
        with self.assertRaisesRegex(GateError, "prior publish outcome is unknown"):
            self.gate.execute_action(descriptor["action_id"])
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.store.actions[descriptor["action_id"]]["attempts"], 1)
        ref = git("--git-dir", str(self.bare), "rev-parse", "--verify", "refs/heads/ralph-proof")
        self.assertNotEqual(ref.returncode, 0)

    def test_competing_ref_at_write_boundary_is_not_overwritten(self):
        descriptor = self.descriptor()
        self.gate.prepare_action(descriptor)
        self.approve(descriptor["action_id"])
        self.gate.poll_action(descriptor["action_id"])
        scratch = Path(self.tmp.name) / "race"
        git("init", "-q", "-b", "main", str(scratch))
        git("config", "user.name", "Racer", cwd=scratch)
        git("config", "user.email", "racer@example.invalid", cwd=scratch)
        (scratch / "RACE.md").write_text("race", encoding="utf-8")
        git("add", "RACE.md", cwd=scratch)
        git("commit", "-q", "-m", "race", cwd=scratch)
        other_commit = git("rev-parse", "HEAD", cwd=scratch).stdout.strip()
        original = self.gate._publish

        def race_then_publish(desc, bundle, remote):
            git("push", "-q", str(remote), "HEAD:refs/heads/ralph-proof", cwd=scratch)
            return original(desc, bundle, remote)

        self.gate._publish = race_then_publish
        with self.assertRaisesRegex(GateError, "outcome is unknown"):
            self.gate.execute_action(descriptor["action_id"])
        ref = git("--git-dir", str(self.bare), "rev-parse", "refs/heads/ralph-proof")
        self.assertEqual(ref.stdout.strip(), other_commit)
        self.assertEqual(self.store.actions[descriptor["action_id"]]["state"], "outcome_unknown")

    def test_in_progress_publisher_is_fenced_and_never_republished(self):
        descriptor = self.descriptor()
        self.gate.prepare_action(descriptor)
        self.approve(descriptor["action_id"])
        self.gate.poll_action(descriptor["action_id"])
        action_id = descriptor["action_id"]
        self.assertIsNotNone(self.store.claim_execution(action_id, "owner-token"))
        self.assertIsNotNone(self.store.mark_publishing(action_id, "owner-token"))
        with self.assertRaisesRegex(GateError, "already in progress or outcome is unknown"):
            self.gate.execute_action(action_id)
        ref = git("--git-dir", str(self.bare), "rev-parse", "--verify", "refs/heads/ralph-proof")
        self.assertNotEqual(ref.returncode, 0)
        self.assertEqual(self.store.actions[action_id]["execution_token"], "owner-token")

    def test_late_prepare_cannot_undo_execution_fence(self):
        descriptor = self.descriptor()
        action_id = descriptor["action_id"]
        self.gate.prepare_action(descriptor)
        self.approve(action_id)
        self.gate.poll_action(action_id)
        self.assertIsNotNone(self.store.claim_execution(action_id, "live-token"))
        self.assertIsNotNone(self.store.mark_publishing(action_id, "live-token"))
        result = self.gate.prepare_action(descriptor)
        self.assertEqual(result["state"], "executing")
        self.assertEqual(result["execution_phase"], "publishing")
        self.assertEqual(self.store.actions[action_id]["execution_token"], "live-token")
        self.assertEqual(self.store.actions[action_id]["state"], "executing")

    def test_late_failure_cannot_overwrite_success(self):
        descriptor = self.descriptor()
        self.gate.prepare_action(descriptor)
        self.approve(descriptor["action_id"])
        self.gate.poll_action(descriptor["action_id"])
        result = self.gate.execute_action(descriptor["action_id"])
        self.assertEqual(result["state"], "succeeded")
        token = self.store.actions[descriptor["action_id"]]["execution_token"]
        late = self.store.finish_action(descriptor["action_id"], "failed", "stale-token", error="late")
        self.assertEqual(late["state"], "succeeded")
        self.assertEqual(self.store.finish_action(descriptor["action_id"], "failed", token, error="late")["state"],
                         "succeeded")


if __name__ == "__main__":
    unittest.main()
