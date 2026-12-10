from pathlib import Path
import tempfile
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from bootstrap import chat_intake


CONFIG = {
    "workspace_id": "workspace", "owner_user_id": "owner",
    "worker_agent_id": "worker", "owner_email": "owner@example.com",
    "google_config_dir": "/private/config", "owner_chat_user": "users/123",
    "identity_space": "spaces/identity", "selected_spaces": ["spaces/group"],
}
NOW = datetime(2026, 1, 1, 0, 3, tzinfo=timezone.utc)
ACTIVATION = "2026-01-01T00:00:00Z"


def message(space, ident, text="question?", sender="users/456", kind="HUMAN",
            time="2026-01-01T00:01:00Z", **extra):
    return {"name": f"{space}/messages/{ident}", "sender": {"name": sender, "type": kind},
            "createTime": time, "text": text, **extra}


class Google:
    def __init__(self, spaces=None, messages=None):
        self.spaces = spaces if spaces is not None else [
            {"name": "spaces/dm", "spaceType": "DIRECT_MESSAGE"},
            {"name": "spaces/group", "spaceType": "SPACE"},
            {"name": "spaces/other", "spaceType": "GROUP_CHAT"},
        ]
        self.messages = messages or {}
        self.calls = []
        self.membership = {"name": "spaces/identity/members/123", "state": "JOINED",
                           "member": {"name": "users/123", "type": "HUMAN"}}

    def __call__(self, *parts, params=None):
        self.calls.append((parts, params))
        if parts == ("chat", "spaces", "members", "get"):
            return self.membership
        if parts == ("chat", "spaces", "list"):
            return {"spaces": self.spaces}
        if parts == ("chat", "spaces", "messages", "list"):
            return {"messages": self.messages.get(params["parent"], [])}
        raise AssertionError(parts)


class ChatDiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.clock = patch.object(chat_intake, "now", return_value=NOW)
        self.clock.start()
        self.addCleanup(self.clock.stop)

    def scan(self, google, cursor=None, config=CONFIG):
        return chat_intake.discover(google, config, cursor or {"activation_at": ACTIVATION})

    def test_seed_verifies_identity_without_message_backfill(self):
        google = Google()
        cursor, sources = chat_intake.discover(google, CONFIG, None)
        self.assertEqual(cursor, {"activation_at": "2026-01-01T00:03:00Z"})
        self.assertEqual(sources, [])
        self.assertEqual(google.calls, [(("chat", "spaces", "members", "get"),
                                        {"name": "spaces/identity/members/owner@example.com"})])

    def test_config_exact_keys_and_identity(self):
        chat_intake.validate_config(CONFIG)
        for config in ({**CONFIG, "extra": 1}, {**CONFIG, "owner_chat_user": "users/me"},
                       {**CONFIG, "selected_spaces": ["spaces/../bad"]}):
            with self.assertRaises(ValueError):
                chat_intake.validate_config(config)

    def test_eligibility_acknowledgements_and_no_group_text_mention(self):
        mention = {"type": "USER_MENTION", "userMention": {
            "type": "MENTION", "user": {"name": "users/123"}}}
        google = Google(messages={
            "spaces/dm": [message("spaces/dm", "request"),
                          message("spaces/dm", "thanks", "Thanks!"),
                          message("spaces/dm", "attachment", "Thanks!", attachment=[{"name": "file"}]),
                          message("spaces/dm", "ambiguous", "Thanks!", argumentText="please help"),
                          message("spaces/dm", "threaded", "Okay", threadReply=True),
                          message("spaces/dm", "self", sender="users/123"),
                          message("spaces/dm", "bot", sender="users/app", kind="BOT",
                                  annotations=[{"type": "USER_MENTION"}])],
            "spaces/group": [message("spaces/group", "text", "@owner please help"),
                             message("spaces/group", "mention", "please help", annotations=[mention]),
                             message("spaces/group", "all", "hello", annotations=[
                                 {"type": "USER_MENTION", "userMention": {
                                     "type": "MENTION_ALL", "user": {"name": "users/123"}}}])],
        })
        cursor, sources = self.scan(google)
        self.assertEqual({source for source, _ in sources},
                         {"spaces/dm/messages/request", "spaces/dm/messages/attachment",
                          "spaces/dm/messages/ambiguous", "spaces/dm/messages/threaded",
                          "spaces/group/messages/mention"})
        self.assertTrue(all("please help" not in text and "question?" not in text
                            for _, text in sources))
        self.assertEqual(cursor["spaces"]["spaces/dm"], "2026-01-01T00:02:00Z")
        scanned = [p["parent"] for parts, p in google.calls if "messages" in parts]
        self.assertEqual(scanned, ["spaces/dm", "spaces/group"])

    def test_all_group_mentions_scans_every_group_and_skips_idle_spaces(self):
        mention = {"type": "USER_MENTION", "userMention": {
            "type": "MENTION", "user": {"name": "users/123"}}}
        everyone = {"type": "USER_MENTION", "userMention": {
            "type": "MENTION_ALL", "user": {"name": "users/all"}}}
        other = {"type": "USER_MENTION", "userMention": {
            "type": "MENTION", "user": {"name": "users/999"}}}
        spaces = [{"name": "spaces/group", "spaceType": "SPACE", "lastActiveTime": "2026-01-01T00:02:00Z"},
                  {"name": "spaces/other", "spaceType": "GROUP_CHAT", "lastActiveTime": "2026-01-01T00:02:00Z"},
                  {"name": "spaces/idle", "spaceType": "SPACE", "lastActiveTime": "2025-12-01T00:00:00Z"},
                  {"name": "spaces/unknown", "spaceType": "SPACE"}]
        google = Google(spaces=spaces, messages={
            "spaces/group": [message("spaces/group", "mine", annotations=[mention]),
                             message("spaces/group", "all", annotations=[everyone]),
                             message("spaces/group", "other", annotations=[other]),
                             message("spaces/group", "plain", "@owner hi")],
            "spaces/other": [message("spaces/other", "mine", annotations=[other, mention])],
            "spaces/unknown": [message("spaces/unknown", "mine", annotations=[mention])],
            "spaces/idle": [message("spaces/idle", "mine", annotations=[mention])],
        })
        config = {**CONFIG, "selected_spaces": [], "all_group_mentions": True}
        cursor, sources = self.scan(google, config=config)
        self.assertEqual({s for s, _ in sources},
                         {"spaces/group/messages/mine", "spaces/other/messages/mine",
                          "spaces/unknown/messages/mine"})
        scanned = [p["parent"] for parts, p in google.calls if "messages" in parts]
        self.assertEqual(scanned, ["spaces/group", "spaces/other", "spaces/unknown"])
        self.assertEqual(cursor["spaces"]["spaces/idle"], "2026-01-01T00:02:00Z")

        _, none = self.scan(Google(spaces=spaces, messages=google.messages))
        self.assertEqual({s for s, _ in none}, {"spaces/group/messages/mine"})
        with self.assertRaises(ValueError):
            chat_intake.validate_config({**CONFIG, "all_group_mentions": "yes"})

    def test_verdicts_distinguish_owner_work_from_no_action(self):
        verdict = chat_intake.verdict
        self.assertEqual(verdict("Triage result: owner decision.\nDisposition: no reply."), "owner decision")
        self.assertEqual(verdict("Decision: larger work candidate; no reply sent."), "larger work")
        self.assertEqual(verdict("No reply needed."), None)
        self.assertEqual(verdict("Disposition: routine reply, handed off."), None)
        self.assertEqual(verdict("Here is the link."), chat_intake.UNCLEAR)

    def test_notifier_announces_each_reason_once_and_settles_finished_issues(self):
        issues = {
            "a": {"id": "a", "identifier": "R-1", "status": "in_review", "updated_at": "2026-01-01T00:00:00Z",
                  "description": "source spaces/dm/messages/abc.abc"},
            "b": {"id": "b", "identifier": "R-2", "status": "in_review", "updated_at": "2026-01-01T00:00:00Z"},
            "c": {"id": "c", "identifier": "R-3", "status": "todo", "updated_at": "2026-01-01T00:00:00Z"},
            "d": {"id": "d", "identifier": "R-4", "status": "todo", "updated_at": "2026-01-01T00:30:00Z"},
            "e": {"id": "e", "identifier": "R-5", "status": "cancelled", "updated_at": "2026-01-01T00:00:00Z"},
            "f": {"id": "f", "identifier": "R-6", "status": "in_review", "updated_at": "2026-01-01T00:00:00Z"},
        }
        comments = {"a": [{"author_id": "w", "content": "owner decision"}, {"author_id": "o", "content": "ok"}],
                    "b": [{"author_id": "w", "content": "No reply"}, {"author_id": "w", "content": "link"}],
                    "f": []}
        sent, fetched = [], []

        def cli(*parts):
            fetched.append(parts)
            if parts[:2] == ("issue", "get"):
                return issues[parts[2]]
            return comments[parts[3]]

        def google(*parts, params=None, body=None):
            sent.append((parts, params, body))
            return {}

        receipts = {k: {"issue_id": k, "payload_hash": "x"} for k in issues}
        config = {**CONFIG, "notify_space": "spaces/mine", "worker_agent_id": "w"}
        after = chat_intake.notifier(config, google, cli)
        with tempfile.TemporaryDirectory() as home, patch.object(
                chat_intake, "now", return_value=datetime(2026, 1, 1, 0, 45, tzinfo=timezone.utc)):
            after(receipts, Path(home))
            self.assertEqual(len(sent), 1)
            parts, params, body = sent[0]
            self.assertEqual((parts, params), (("chat", "spaces", "messages", "create"), {"parent": "spaces/mine"}))
            self.assertIn("(3)", body["text"])
            self.assertIn("R-1: owner decision — https://chat.google.com/room/dm/abc?authuser=owner%40example.com",
                          body["text"])
            self.assertIn("R-3: triage has not finished", body["text"])
            self.assertIn("R-6: no clear verdict", body["text"])
            self.assertNotIn("R-2", body["text"])
            fetched.clear()
            after(receipts, Path(home))
            self.assertEqual(len(sent), 1)
            self.assertEqual({p[2] for p in fetched if p[:2] == ("issue", "get")}, {"c", "d"})
            issues["c"]["status"] = "in_review"
            comments["c"] = [{"author_id": "w", "content": "larger work"}]
            after(receipts, Path(home))
            self.assertEqual(len(sent), 2)
            self.assertIn("R-3: larger work", sent[1][2]["text"])
            self.assertEqual(oct((Path(home) / "notified.json").stat().st_mode & 0o777), "0o600")

    def test_notifier_failure_keeps_issues_unannounced_and_overflow_is_not_lost(self):
        issues = {str(i): {"id": str(i), "identifier": f"R-{i}", "status": "in_review"} for i in range(25)}
        cli = lambda *parts: (issues[parts[2]] if parts[:2] == ("issue", "get")
                              else [{"author_id": "w", "content": "owner decision"}])  # noqa: E731
        sent = []
        broken = [True]

        def google(*parts, params=None, body=None):
            if broken[0]:
                raise RuntimeError("down")
            sent.append(body["text"])

        receipts = {k: {"issue_id": k, "payload_hash": "x"} for k in issues}
        after = chat_intake.notifier({**CONFIG, "notify_space": "spaces/mine", "worker_agent_id": "w"}, google, cli)
        with tempfile.TemporaryDirectory() as home:
            with self.assertRaises(RuntimeError):
                after(receipts, Path(home))
            self.assertFalse((Path(home) / "notified.json").exists())
            broken[0] = False
            after(receipts, Path(home))
            self.assertIn("and 5 more", sent[0])
            after(receipts, Path(home))
            self.assertEqual(len(sent), 2)
            self.assertNotIn("and", sent[1].split("\n", 1)[1].replace("and 0", ""))
            after(receipts, Path(home))
            self.assertEqual(len(sent), 2)
        self.assertIsNone(chat_intake.notifier(CONFIG, google, cli))

    def test_mentions_that_name_no_single_user_do_not_fail_the_scan(self):
        mention = {"type": "USER_MENTION", "userMention": {
            "type": "MENTION", "user": {"name": "users/123"}}}
        for shape in ({"type": "USER_MENTION", "userMention": {"type": "MENTION"}},
                      {"type": "USER_MENTION", "userMention": {"type": "MENTION", "user": {"displayName": "team"}}},
                      {"type": "USER_MENTION", "userMention": {"type": "MENTION", "user": None}}):
            with self.subTest(shape=shape):
                google = Google(messages={"spaces/group": [
                    message("spaces/group", "team", annotations=[shape]),
                    message("spaces/group", "both", annotations=[shape, mention])]})
                _, sources = self.scan(google)
                self.assertEqual([s for s, _ in sources], ["spaces/group/messages/both"])
        with self.assertRaises(ValueError):
            self.scan(Google(messages={"spaces/group": [
                message("spaces/group", "bad", annotations=[{"type": "USER_MENTION", "userMention": "x"}])]}))

    def test_first_dm_and_nanosecond_boundaries(self):
        google = Google(messages={"spaces/dm": [
            message("spaces/dm", "old", time="2025-12-31T23:59:59.999999999Z"),
            message("spaces/dm", "start", time=ACTIVATION),
            message("spaces/dm", "upper", time="2026-01-01T00:02:00Z"),
            message("spaces/dm", "last", time="2026-01-01T00:01:59.999999999Z"),
        ]})
        _, sources = self.scan(google)
        self.assertEqual({s for s, _ in sources},
                         {"spaces/dm/messages/start", "spaces/dm/messages/last"})
        params = next(p for parts, p in google.calls if "messages" in parts)
        self.assertIn('createTime > "2025-12-31T23:59:59Z"', params["filter"])
        self.assertIn('createTime < "2026-01-01T00:02:00Z"', params["filter"])

    def test_missing_group_and_repeated_page_token_fail(self):
        with self.assertRaises(ValueError):
            self.scan(Google(spaces=[]))
        with self.assertRaises(ValueError):
            self.scan(Google(spaces=[{"name": "spaces/group", "spaceType": "DIRECT_MESSAGE"}]))

        def repeated(*parts, params=None):
            if parts == ("chat", "spaces", "members", "get"):
                return Google().membership
            return {"spaces": [], "nextPageToken": "same"}
        with self.assertRaises(ValueError):
            self.scan(repeated)

        def repeated_messages(*parts, params=None):
            if parts == ("chat", "spaces", "members", "get"):
                return Google().membership
            if parts == ("chat", "spaces", "list"):
                return {"spaces": [{"name": "spaces/group", "spaceType": "SPACE"}]}
            return {"messages": [], "nextPageToken": "same"}
        with self.assertRaises(ValueError):
            self.scan(repeated_messages)

    def test_bad_seed_identity_and_malformed_payload_fail(self):
        def bad_identity(*parts, params=None):
            return {"member": {"name": "users/999", "type": "HUMAN"}, "state": "JOINED"}
        with self.assertRaises(ValueError):
            chat_intake.discover(bad_identity, CONFIG, None)
        with self.assertRaises(ValueError):
            self.scan(Google(messages={"spaces/dm": [{"name": "bad"}]}))

    def test_paginated_scan_and_failure_do_not_mutate_cursor(self):
        cursor = {"activation_at": ACTIVATION, "spaces": {"spaces/gone": ACTIVATION}}
        calls = []

        def google(*parts, params=None):
            calls.append((parts, params))
            if parts == ("chat", "spaces", "members", "get"):
                return Google().membership
            if parts == ("chat", "spaces", "list"):
                if params.get("pageToken"):
                    return {"spaces": [{"name": "spaces/group", "spaceType": "GROUP_CHAT"}]}
                return {"spaces": [{"name": "spaces/dm", "spaceType": "DIRECT_MESSAGE"}],
                        "nextPageToken": "next"}
            if parts == ("chat", "spaces", "messages", "list"):
                if params["parent"] == "spaces/dm" and not params.get("pageToken"):
                    return {"messages": [message("spaces/dm", "first")], "nextPageToken": "next"}
                if params["parent"] == "spaces/dm":
                    return {"messages": [message("spaces/dm", "second")]}
                return {}
            raise AssertionError(parts)

        updated, sources = self.scan(google, cursor)
        self.assertEqual(len(sources), 2)
        self.assertEqual(updated["spaces"]["spaces/gone"], ACTIVATION)
        self.assertEqual(cursor, {"activation_at": ACTIVATION, "spaces": {"spaces/gone": ACTIVATION}})

        def failure(*parts, params=None):
            if parts == ("chat", "spaces", "messages", "list") and params.get("pageToken"):
                raise RuntimeError("provider failure")
            return google(*parts, params=params)
        with self.assertRaises(RuntimeError):
            self.scan(failure, cursor)
        self.assertEqual(cursor, {"activation_at": ACTIVATION, "spaces": {"spaces/gone": ACTIVATION}})

    def test_lower_subsecond_and_future_cursor_are_safe(self):
        cursor = {"activation_at": ACTIVATION,
                  "spaces": {"spaces/dm": "2026-01-01T00:01:00.123456789Z",
                             "spaces/group": "2026-01-01T00:03:00Z"}}
        google = Google(messages={"spaces/dm": [
            message("spaces/dm", "earlier", time="2026-01-01T00:01:00.123456788Z"),
            message("spaces/dm", "equal", time="2026-01-01T00:01:00.123456789Z"),
        ]})
        updated, sources = self.scan(google, cursor)
        self.assertEqual([s for s, _ in sources], ["spaces/dm/messages/equal"])
        self.assertEqual(updated["spaces"]["spaces/group"], cursor["spaces"]["spaces/group"])

    def test_code_only_pipeline_admits_once_and_empty_replay_does_not_dispatch(self):
        from bootstrap.correspondence_intake import run_intake
        from evals.test_correspondence_intake import CONFIG as NATIVE_CONFIG, Native

        config = {**CONFIG, **NATIVE_CONFIG}
        fixture = Google(messages={"spaces/dm": [
            message("spaces/dm", "request"),
            message("spaces/dm", "thanks", "Thanks!"),
        ]})
        native = Native()
        native.agent_name = "Chat Message Triage Agent"

        def google(*parts, params=None):
            if parts == ("auth", "status"):
                return {"user": config["owner_email"], "token_valid": True}
            return fixture(*parts, params=params)

        with tempfile.TemporaryDirectory() as home:
            state = Path(home) / "chat"
            with patch.object(chat_intake, "now", return_value=datetime(2026, 1, 1, tzinfo=timezone.utc)):
                run_intake("chat", config, state, google, native, chat_intake.discover, seed=True)
            self.assertFalse(native.calls)
            hooked = []
            self.assertEqual(
                run_intake("chat", config, state, google, native, chat_intake.discover, apply=True,
                           after=lambda receipts, directory: hooked.append((len(receipts), directory)))["admitted"], 1)
            self.assertEqual(hooked, [(1, state)])
            self.assertIn("spaces/dm/messages/request", native.issues[0]["description"])
            self.assertNotIn("question?", native.issues[0]["description"])
            native.calls.clear()
            self.assertEqual(
                run_intake("chat", config, state, google, native, chat_intake.discover, apply=True)["admitted"], 0)
            self.assertFalse(native.calls)

    def test_page_envelopes_fail_closed_and_accept_documented_empty_pages(self):
        def pages(responses):
            responses = iter(responses)
            return chat_intake.pages(lambda *a, **k: next(responses), ("chat",), "messages", {})

        self.assertEqual(pages([{}]), [])
        self.assertEqual(pages([{"nextPageToken": "next"}, {"messages": [{"name": "m"}]}]),
                         [{"name": "m"}])
        for page in ({"error": {}}, {"messages": [], "unexpected": 1},
                     {"nextPageToken": None}, {"nextPageToken": 1}, {"messages": {}}):
            with self.subTest(page=page), self.assertRaises(ValueError):
                pages([page])

    def test_changed_identity_or_malformed_page_keeps_persisted_state(self):
        from bootstrap.correspondence_intake import run_intake
        from evals.test_correspondence_intake import CONFIG as NATIVE_CONFIG, Native

        config = {**CONFIG, **NATIVE_CONFIG}
        fixture = Google(messages={"spaces/dm": [message("spaces/dm", "request")]})
        native = Native()
        native.agent_name = "Chat Message Triage Agent"
        malformed = False

        def google(*parts, params=None):
            if parts == ("auth", "status"):
                return {"user": config["owner_email"], "token_valid": True}
            if malformed and parts == ("chat", "spaces", "messages", "list") and params["parent"] == "spaces/group":
                fixture.calls.append((parts, params))
                return {"error": {"message": "bad response"}}
            return fixture(*parts, params=params)

        for case in ("identity", "envelope"):
            with self.subTest(case=case), tempfile.TemporaryDirectory() as home:
                state = Path(home) / "chat"
                fixture.membership = Google().membership
                malformed = False
                with patch.object(chat_intake, "now", return_value=datetime(2026, 1, 1, tzinfo=timezone.utc)):
                    run_intake("chat", config, state, google, native, chat_intake.discover, seed=True)
                before = (state / "intent.json").read_bytes()
                native.calls.clear()
                native.issues.clear()
                fixture.calls.clear()
                fixture.membership = ({"name": "spaces/identity/members/999", "state": "JOINED",
                                       "member": {"name": "users/999", "type": "HUMAN"}}
                                      if case == "identity" else Google().membership)
                malformed = case == "envelope"
                with self.assertRaises(ValueError):
                    run_intake("chat", config, state, google, native, chat_intake.discover, apply=True)
                self.assertEqual((state / "intent.json").read_bytes(), before)
                if case == "identity":
                    self.assertEqual([parts for parts, _ in fixture.calls],
                                     [("chat", "spaces", "members", "get")])
                else:
                    self.assertEqual([p["parent"] for parts, p in fixture.calls if "messages" in parts],
                                     ["spaces/dm", "spaces/group"])
                self.assertFalse(native.calls)


if __name__ == "__main__":
    unittest.main()
