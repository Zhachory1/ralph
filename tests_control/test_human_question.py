"""Durable human-question step validation and Tuff card recovery."""

import asyncio
import unittest
from unittest.mock import patch

from ralph_control import activities
from ralph_control.activities import (
    _answer_label, _human_question_marker, _human_question_text, _plan_question,
)
from ralph_control.plans import PlanValidationError, plan_digest, synthesize_plan, validate_plan
from ralph_control.store import Conflict
from ralph_control.tuff import TuffAdapter, TuffError


def question_plan():
    plan = synthesize_plan({
        "source": "tuff", "source_key": "human-q-1", "objective": "Choose a direction",
    })
    plan["steps"] = [
        {"id": "implement", "type": "agent_task", "role": "software_engineer",
         "objective": "Prepare options"},
        {"id": "clarify", "type": "human_question",
         "question": "Which direction should we take?",
         "choices": ["Keep current design", "Switch approach"],
         "needs": ["implement"]},
    ]
    return plan


class HumanQuestionPlanTests(unittest.TestCase):
    def test_valid_question_step_validates_and_renders_on_plan_card(self):
        plan = question_plan()
        self.assertEqual(validate_plan(plan), ["implement", "clarify"])
        card = _plan_question({"plan": plan, "plan_digest": plan_digest(plan)})
        self.assertIn("clarify: human_question", card)
        self.assertIn("Which direction should we take?", card)
        self.assertIn("Keep current design,Switch approach", card)

    def test_question_rejects_bad_choices_and_fields(self):
        bad = question_plan()
        bad["steps"][1]["choices"] = ["Only one"]
        with self.assertRaisesRegex(PlanValidationError, "2 to 8 explicit choices"):
            validate_plan(bad)

        bad = question_plan()
        bad["steps"][1]["choices"] = ["Same", "Same"]
        with self.assertRaisesRegex(PlanValidationError, "choices must be unique"):
            validate_plan(bad)

        for choice in ("bad`label", "bad\nlabel", " x", "x " * 80):
            bad = question_plan()
            bad["steps"][1]["choices"] = ["Good", choice]
            with self.assertRaisesRegex(PlanValidationError, "single-line labels"):
                validate_plan(bad)

        bad = question_plan()
        bad["steps"][1]["objective"] = "not allowed"
        with self.assertRaisesRegex(PlanValidationError, "unsupported fields"):
            validate_plan(bad)

        bad = question_plan()
        bad["steps"][1]["question"] = " "
        with self.assertRaisesRegex(PlanValidationError, "question must be non-empty"):
            validate_plan(bad)

        bad = question_plan()
        del bad["steps"][1]["question"]
        with self.assertRaisesRegex(PlanValidationError, "question must be non-empty"):
            validate_plan(bad)

        bad = question_plan()
        bad["steps"][1]["question"] = "x" * 2000
        with self.assertRaisesRegex(PlanValidationError, "rendered prompt exceeds"):
            validate_plan(bad)

    def test_question_prompt_marker_and_answer_binding_are_exact(self):
        plan = question_plan()
        row = {"plan": plan, "plan_version": 1, "plan_digest": plan_digest(plan)}
        marker = _human_question_marker("run-1", row, "clarify")
        self.assertEqual(marker, f"human:run-1:v1:{row['plan_digest']}:clarify")
        text = _human_question_text(plan["steps"][1])
        self.assertIn("Which direction should we take?", text)
        self.assertIn("- Keep current design", text)
        answer = {
            "question_id": "q-1", "answered": True, "label": "Keep current design",
            "text": None, "answered_by": "owner",
        }
        self.assertEqual(
            _answer_label(answer, "q-1", ("Keep current design", "Switch approach")),
            "Keep current design",
        )
        self.assertIsNone(_answer_label({**answer, "text": "free text"}, "q-1",
                                       ("Keep current design", "Switch approach")))
        self.assertIsNone(_answer_label({**answer, "standing": True}, "q-1",
                                       ("Keep current design", "Switch approach")))


class QuestionClient:
    def __init__(self, comments=None):
        self.comments = comments or []
        self.calls = []

    def call_tool(self, name, arguments):
        self.calls.append((name, arguments))
        if name == "ask":
            return {"id": "q-human"}
        if name == "read_task":
            return {"comments": self.comments}
        if name == "get_answer":
            return {"question_id": arguments["question_id"], "answered": False}
        raise AssertionError(name)


class HumanQuestionAdapterTests(unittest.TestCase):
    def test_choice_question_uses_explicit_labels_and_recovers_exactly(self):
        client = QuestionClient()
        adapter = TuffAdapter(client, "task-1", "agent-1")
        qid = adapter.ask_choice("Pick one", "m-1", ("Blue", "Green"))
        self.assertEqual(qid, "q-human")
        name, arguments = client.calls[-1]
        self.assertEqual(name, "ask")
        self.assertEqual(arguments["question"], "Pick one\n\nQuestion reference: `m-1`")
        self.assertEqual([choice["label"] for choice in arguments["choices"]], ["Blue", "Green"])
        client.comments = [{
            "id": "q-existing", "author_id": "agent-1",
            "body": "Pick one\n\nQuestion reference: `m-1`",
            "choices": [{"label": "Blue"}, {"label": "Green"}],
        }]
        self.assertEqual(
            adapter.find_choice_question("m-1", ("Blue", "Green"), "Pick one"),
            "q-existing",
        )
        wrong = QuestionClient([{
            "id": "q-wrong", "author_id": "other",
            "body": "Pick one\n\nQuestion reference: `m-1`",
            "choices": [{"label": "Blue"}, {"label": "Green"}],
        }])
        with self.assertRaisesRegex(TuffError, "expected agent question"):
            TuffAdapter(wrong, "task-1", "agent-1").find_choice_question(
                "m-1", ("Blue", "Green"), "Pick one",
            )

    def test_choice_question_refuses_standing_or_malformed_choices(self):
        adapter = TuffAdapter(QuestionClient(), "task-1", "agent-1")
        for choices in (("Approve always", "Deny"), ("Approve all", "Deny"),
                        ("Blue", "Blue"), ("Only",), ("Blue\n", "Green"), ("Blue", "`bad`")):
            with self.assertRaises(TuffError):
                adapter.ask_choice("Pick one", "m-1", choices)
        with self.assertRaisesRegex(TuffError, "question marker"):
            adapter.ask_choice("Pick one", "bad`marker", ("Blue", "Green"))


class QuestionStore:
    def __init__(self, plan):
        self.requests = {"run-1": {"work_item_ref": "task-1"}}
        self.plan = {"plan": plan, "plan_version": 1, "plan_digest": plan_digest(plan)}
        self.questions = {}
        self.events = {}

    def get_request(self, run_id):
        return self.requests.get(run_id)

    def get_plan(self, run_id):
        return self.plan if run_id == "run-1" else None

    def find_question(self, marker):
        return next((row for row in self.questions.values()
                     if row["question_marker"] == marker), None)

    def record_plan_question(self, question_id, marker, task_id, run_id, purpose, question, action_id=None):
        row = {
            "question_id": question_id, "question_marker": marker, "task_id": task_id,
            "run_id": run_id, "purpose": purpose, "question": question, "action_id": action_id,
        }
        if question_id in self.questions and self.questions[question_id]["question_marker"] != marker:
            raise Conflict("question conflict")
        self.questions.setdefault(question_id, row)

    def get_question(self, question_id):
        return self.questions.get(question_id)

    def claim_event_created(self, key, run_id, task_id, body):
        if key in self.events:
            row = self.events[key]
            if row["run_id"] != run_id or row["task_id"] != task_id or row["body"] != body:
                raise Conflict("event conflict")
            return False, row
        row = {"operation_key": key, "run_id": run_id, "task_id": task_id,
               "body": body, "state": "pending", "comment_id": None}
        self.events[key] = row
        return True, row

    def mark_event_sent(self, key, question_id):
        row = self.events[key]
        if row.get("comment_id") not in (None, question_id):
            raise Conflict("event mismatch")
        row["comment_id"] = question_id
        row["state"] = "sent"
        return row


class QuestionAdapter:
    def __init__(self):
        self.cards = {}
        self.answers = {}
        self.asks = 0
        self.fail_after_create = False
        self.fail_without_card = False

    def find_choice_question(self, marker, choices, expected_question):
        return self.cards.get(marker)

    def ask_choice(self, question, marker, choices):
        self.asks += 1
        qid = f"q-{self.asks}"
        if self.fail_after_create:
            self.fail_after_create = False
            self.cards[marker] = qid
            raise TuffError("response lost after create")
        if self.fail_without_card:
            self.fail_without_card = False
            raise TuffError("unavailable before create")
        self.cards[marker] = qid
        return qid

    def get_answer(self, question_id):
        return self.answers.get(question_id, {"question_id": question_id, "answered": False})


class HumanQuestionActivityTests(unittest.TestCase):
    def setUp(self):
        self.plan = question_plan()
        self.store = QuestionStore(self.plan)
        self.adapter = QuestionAdapter()

    def prepare(self):
        with patch.object(activities, "_control_store", return_value=self.store), \
                patch.object(activities, "_control_adapter", return_value=self.adapter):
            return asyncio.run(activities.prepare_human_question_activity("run-1", "clarify"))

    def test_prepare_is_idempotent_and_retry_recovers_lost_response(self):
        first = self.prepare()
        self.assertEqual(first["state"], "ready")
        self.assertEqual(self.adapter.asks, 1)
        self.assertEqual(self.prepare()["question_id"], first["question_id"])
        self.assertEqual(self.adapter.asks, 1)

        self.store = QuestionStore(self.plan)
        self.adapter = QuestionAdapter()
        self.adapter.fail_after_create = True
        with self.assertRaises(TuffError):
            self.prepare()
        self.assertEqual(self.adapter.asks, 1)
        recovered = self.prepare()
        self.assertEqual(recovered["state"], "ready")
        self.assertEqual(self.adapter.asks, 1)
        self.assertEqual(len(self.store.questions), 1)

    def test_uncertain_send_never_reposts_without_reconciliation(self):
        self.adapter.fail_without_card = True
        with self.assertRaises(TuffError):
            self.prepare()
        self.assertEqual(self.adapter.asks, 1)
        blocked = self.prepare()
        self.assertEqual(blocked["state"], "blocked")
        self.assertIn("uncertain", blocked["error"])
        self.assertEqual(self.adapter.asks, 1)

    def test_poll_requires_exact_bound_choice_answer(self):
        prepared = self.prepare()
        qid = prepared["question_id"]
        self.adapter.answers[qid] = {
            "question_id": qid, "answered": True, "label": "Switch approach",
            "text": None, "answered_by": "owner",
        }
        with patch.object(activities, "_control_store", return_value=self.store), \
                patch.object(activities, "_control_adapter", return_value=self.adapter):
            result = asyncio.run(activities.poll_human_question_activity("run-1", "clarify", qid))
            self.assertEqual(result["state"], "answered")
            self.assertEqual(result["answer"], "Switch approach")
            self.adapter.answers[qid] = {
                "question_id": qid, "answered": True, "label": "Switch approach",
                "text": "free form", "answered_by": "owner",
            }
            blocked = asyncio.run(activities.poll_human_question_activity("run-1", "clarify", qid))
            self.assertEqual(blocked["state"], "blocked")
            self.store.plan = {**self.store.plan, "plan_digest": "0" * 64}
            stale = asyncio.run(activities.poll_human_question_activity("run-1", "clarify", qid))
            self.assertEqual(stale["state"], "blocked")
            self.assertIn("not bound", stale["error"])


if __name__ == "__main__":
    unittest.main()
