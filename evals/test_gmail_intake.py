import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from bootstrap import correspondence_intake
from bootstrap.gmail_intake import discover
from evals.test_correspondence_intake import CONFIG, Native


class GmailTests(unittest.TestCase):
    def google(self, *parts, params=None):
        self.calls.append((parts, params))
        if parts == ("gmail", "users", "labels", "list"):
            return {"labels": [{"id": "L1", "name": "reply soon"}]}
        if parts == ("gmail", "users", "getProfile"):
            return {"emailAddress": "owner@example.com", "historyId": "20"}
        if parts == ("gmail", "users", "history", "list"):
            return self.history
        if parts == ("gmail", "users", "messages", "get"):
            if params["format"] == "metadata":
                return {"id": params["id"], "payload": {"headers": [
                    {"name": "From", "value": self.sender}]}}
            return {"id": params["id"], "threadId": "t1", "labelIds": self.labels}
        raise AssertionError(parts)

    def setUp(self):
        self.calls = []
        self.config = {"label_id": "L1", "owner_email": "owner@example.com",
                       "google_config_dir": "/private/google"}
        self.history = {"history": [
            {"id": "11", "labelsAdded": [{"message": {"id": "m1"}, "labelIds": ["L1"]}]},
            {"id": "12", "labelsAdded": [{"message": {"id": "m1"}, "labelIds": ["L1"]}]},
            {"id": "21", "labelsAdded": [{"message": {"id": "m2"}, "labelIds": ["L1"]}]},
        ]}
        self.labels = ["INBOX", "L1"]
        self.sender = "sender@example.com"

    def test_seed_metadata_only(self):
        cursor, sources = discover(self.google, self.config, None)
        self.assertEqual(cursor["history_id"], "20")
        self.assertEqual(sources, [])
        self.assertFalse(any("history" in parts for parts, _ in self.calls))

    def test_deduplicates_and_respects_safe_boundary(self):
        cursor, sources = discover(self.google, self.config,
                                   {"history_id": "10", "observed_at": "2026-12-01T12:00:00+00:00"})
        self.assertEqual(cursor["history_id"], "20")
        self.assertEqual([x[0] for x in sources], ["m1"])
        self.assertIn("lower bound", sources[0][1])
        self.assertNotIn("m2", sources[0][1])

    def test_removed_or_sent_not_admitted(self):
        for labels in (["INBOX"], ["L1", "SENT"], ["L1", "DRAFT"]):
            self.labels = labels
            _, sources = discover(self.google, self.config,
                                  {"history_id": "10", "observed_at": "2026-12-01T12:00:00+00:00"})
            self.assertEqual(sources, [])

    def test_repeated_token_fails(self):
        self.history = {"nextPageToken": "same"}
        with self.assertRaises(ValueError):
            discover(self.google, self.config,
                     {"history_id": "10", "observed_at": "2026-12-01T12:00:00+00:00"})

    def test_history_query_is_label_added_and_body_free(self):
        discover(self.google, self.config,
                 {"history_id": "10", "observed_at": "2026-12-01T12:00:00+00:00"})
        history = next(params for parts, params in self.calls if "history" in parts)
        self.assertEqual(history["historyTypes"], ["labelAdded"])
        message = next(params for parts, params in self.calls if "messages" in parts)
        self.assertEqual(message["format"], "minimal")

    def test_wrong_label_fails_closed(self):
        self.config["label_id"] = "other"
        with self.assertRaises(ValueError):
            discover(self.google, self.config, None)

    def test_self_authored_without_sent_label_is_skipped(self):
        self.sender = "Owner <owner@example.com>"
        _, sources = discover(self.google, self.config,
                              {"history_id": "10", "observed_at": "2026-12-01T12:00:00+00:00"})
        self.assertEqual(sources, [])

    def test_native_description_contains_no_account_or_local_path(self):
        _, sources = discover(self.google, self.config,
                              {"history_id": "10", "observed_at": "2026-12-01T12:00:00+00:00"})
        description = sources[0][1]
        self.assertNotIn(self.config["owner_email"], description)
        self.assertNotIn(self.config["google_config_dir"], description)
        self.assertIn(hashlib.sha256(self.config["owner_email"].encode()).hexdigest(), description)
        self.assertIn("RALPH_GMAIL_CONFIG_DIR", description)
        self.assertIn("m1", description)
        self.assertIn("t1", description)
        self.assertIn("L1", description)

    def test_deleted_message_does_not_block_later_message_or_cursor(self):
        self.history = {"history": [
            {"id": "11", "labelsAdded": [{"message": {"id": "m1"}, "labelIds": ["L1"]}]},
            {"id": "12", "labelsAdded": [{"message": {"id": "m2"}, "labelIds": ["L1"]}]},
        ]}
        config = dict(CONFIG, label_id="L1")
        for deleted_format in ("minimal", "metadata"):
            with self.subTest(deleted_format=deleted_format), tempfile.TemporaryDirectory() as directory:
                native = Native()
                upper = ["10"]
                def google(*parts, params=None):
                    if parts == ("auth", "status"):
                        return {"user": config["owner_email"], "token_valid": True}
                    if parts == ("gmail", "users", "getProfile"):
                        return {"emailAddress": config["owner_email"], "historyId": upper[0]}
                    if (parts == ("gmail", "users", "messages", "get")
                            and params["id"] == "m1" and params["format"] == deleted_format):
                        raise correspondence_intake.ProviderNotFound("not found")
                    return self.google(*parts, params=params)
                state = str(Path(directory) / "state")
                correspondence_intake.run_intake("gmail", config, state, google, native, discover, seed=True)
                upper[0] = "20"
                result = correspondence_intake.run_intake("gmail", config, state, google, native,
                                                          discover, apply=True)
                self.assertEqual(result["admitted"], 1)
                self.assertIn("`m2`", native.issues[0]["description"])
                self.assertEqual(json.loads((Path(state) / "intent.json").read_text())["cursor"]["history_id"], "20")

    def test_non_message_404_stops_discovery(self):
        for failed in (("gmail", "users", "history", "list"), ("gmail", "users", "getProfile"),
                       ("gmail", "users", "labels", "list")):
            def google(*parts, params=None):
                if parts == failed:
                    raise correspondence_intake.ProviderNotFound("not found")
                return self.google(*parts, params=params)
            with self.subTest(failed=failed), self.assertRaises(correspondence_intake.ProviderNotFound):
                discover(google, self.config,
                         {"history_id": "10", "observed_at": "2026-12-01T12:00:00+00:00"})

    def test_non_404_message_error_keeps_cursor(self):
        with tempfile.TemporaryDirectory() as directory:
            native = Native()
            upper = ["10"]
            config = dict(CONFIG, label_id="L1")
            def google(*parts, params=None):
                if parts == ("auth", "status"):
                    return {"user": config["owner_email"], "token_valid": True}
                if parts == ("gmail", "users", "getProfile"):
                    return {"emailAddress": config["owner_email"], "historyId": upper[0]}
                if parts == ("gmail", "users", "messages", "get"):
                    raise RuntimeError("transient")
                return self.google(*parts, params=params)
            state = str(Path(directory) / "state")
            correspondence_intake.run_intake("gmail", config, state, google, native, discover, seed=True)
            upper[0] = "20"
            with self.assertRaises(RuntimeError):
                correspondence_intake.run_intake("gmail", config, state, google, native, discover, apply=True)
            self.assertEqual(json.loads((Path(state) / "intent.json").read_text())["cursor"]["history_id"], "10")
            self.assertEqual(native.calls, [])


if __name__ == "__main__":
    unittest.main()
