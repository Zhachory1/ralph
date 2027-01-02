"""Durable human-question step validation and Tuff card recovery."""

import unittest

from ralph_control.activities import (
    _answer_label, _human_question_marker, _human_question_text, _plan_question,
)
from ralph_control.plans import PlanValidationError, plan_digest, synthesize_plan, validate_plan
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


if __name__ == "__main__":
    unittest.main()
