"""Narrow Tuff adapter contract checks with a fake MCP transport."""

import unittest

from ralph_control.tuff import TuffAdapter, TuffError


class FakeClient:
    def __init__(self, comments=None):
        self.calls = []
        self.task = {"comments": comments if comments is not None else [
            {
                "id": "q-existing", "author_id": "agent-1", "author_name": "Control Agent",
                "body": "Approve this action?\n\nAction reference: `marker-1`",
                "choices": [{"label": "Approve"}, {"label": "Deny"}],
            },
            {
                "id": "c-event", "author_id": "agent-1", "author_name": "Control Agent",
                "body": "Progress update\n\nEvent reference: `event-1`",
            },
        ]}

    def call_tool(self, name, arguments):
        self.calls.append((name, arguments))
        if name == "ask":
            return {"id": "q-new", "asked": ["owner"], "url": "https://example.invalid/t/1"}
        if name == "read_task":
            return self.task
        if name == "get_answer":
            return {"question_id": arguments["question_id"], "answered": False}
        if name == "comment":
            return {"id": "c-new"}
        raise AssertionError(name)


class TuffAdapterTests(unittest.TestCase):
    def adapter(self, client=None):
        return TuffAdapter(client or FakeClient(), "task-1", "agent-1")

    def test_questions_use_explicit_choices_and_include_marker(self):
        client = FakeClient()
        adapter = self.adapter(client)
        qid = adapter.ask("Approve this action?", "act_abc", choices=("Approve", "Deny"))
        self.assertEqual(qid, "q-new")
        name, arguments = client.calls[-1]
        self.assertEqual(name, "ask")
        self.assertEqual(arguments["task"], "task-1")
        self.assertIn("Action reference: `act_abc`", arguments["question"])
        self.assertEqual([choice["label"] for choice in arguments["choices"]], ["Approve", "Deny"])

    def test_standing_approval_choices_are_refused_before_calling(self):
        client = FakeClient()
        adapter = self.adapter(client)
        with self.assertRaisesRegex(TuffError, "explicit Approve and Deny"):
            adapter.ask("Approve?", "marker", choices=("Approve", "Approve always", "Deny"))
        self.assertEqual(client.calls, [])

    def test_question_recovery_requires_expected_author_and_choices(self):
        adapter = self.adapter()
        self.assertEqual(
            adapter.find_question("marker-1", ("Approve", "Deny"), "Approve this action?"),
            "q-existing",
        )
        wrong_author = FakeClient([{
            "id": "q-wrong", "author_id": "other-agent",
            "body": "Approve this action?\n\nAction reference: `marker-1`",
            "choices": [{"label": "Approve"}, {"label": "Deny"}],
        }])
        with self.assertRaisesRegex(TuffError, "not the expected agent question"):
            self.adapter(wrong_author).find_question("marker-1", ("Approve", "Deny"), "Approve this action?")
        wrong_choices = FakeClient([{
            "id": "q-wrong", "author_id": "agent-1",
            "body": "Approve this action?\n\nAction reference: `marker-1`",
            "choices": [{"label": "Approve"}, {"label": "Approve always"}, {"label": "Deny"}],
        }])
        with self.assertRaisesRegex(TuffError, "not the expected agent question"):
            self.adapter(wrong_choices).find_question("marker-1", ("Approve", "Deny"), "Approve this action?")

    def test_recovered_body_must_match_the_expected_card(self):
        body_mismatch = FakeClient([{
            "id": "q-wrong", "author_id": "agent-1",
            "body": "A different card with no destination\n\nAction reference: `marker-1`",
            "choices": [{"label": "Approve"}, {"label": "Deny"}],
        }])
        with self.assertRaisesRegex(TuffError, "not the expected agent question"):
            self.adapter(body_mismatch).find_question("marker-1", ("Approve", "Deny"), "Approve this action?")

    def test_plain_comment_and_duplicate_markers_fail_closed(self):
        plain = FakeClient([{
            "id": "plain", "author_id": "agent-1",
            "body": "A note\n\nAction reference: `marker-1`",
        }])
        with self.assertRaisesRegex(TuffError, "not the expected agent question"):
            self.adapter(plain).find_question("marker-1", ("Approve", "Deny"), "Approve this action?")
        duplicate = FakeClient([
            {"id": "q1", "author_id": "agent-1",
             "body": "Approve this action?\n\nAction reference: `marker-1`",
             "choices": [{"label": "Approve"}, {"label": "Deny"}]},
            {"id": "q2", "author_id": "agent-1",
             "body": "Approve this action?\n\nAction reference: `marker-1`",
             "choices": [{"label": "Approve"}, {"label": "Deny"}]},
        ])
        with self.assertRaisesRegex(TuffError, "ambiguous question marker"):
            self.adapter(duplicate).find_question("marker-1", ("Approve", "Deny"), "Approve this action?")

    def test_event_comment_recovery_is_exact_and_author_scoped(self):
        adapter = self.adapter()
        self.assertEqual(adapter.find_comment("event-1"), "c-event")
        self.assertIsNone(adapter.find_comment("missing-marker"))
        with self.assertRaisesRegex(TuffError, "not this agent's plain comment"):
            self.adapter(FakeClient([{
                "id": "wrong", "author_id": "other-agent",
                "body": "Update\n\nEvent reference: `event-1`",
            }])).find_comment("event-1")


if __name__ == "__main__":
    unittest.main()
