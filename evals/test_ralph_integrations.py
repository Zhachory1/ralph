import json
import unittest
import uuid

from bootstrap.ralph_integrations import IntegrationRecovery, prepare_integrations


WORKSPACE = "00000000-0000-0000-0000-000000000001"
RUNTIME = "00000000-0000-0000-0000-000000000002"
GOOGLE = {"email": "owner@example.test", "chat_user": "users/123",
          "gmail_dir": "/private/gmail", "chat_dir": "/private/chat",
          "chat_spaces": []}


class Provider:
    def __init__(self):
        self.bad = False
        self.calls = []

    def __call__(self, directory, *args):
        self.calls.append(args)
        if args == ("auth", "status"):
            return {"token_valid": True, "user": GOOGLE["email"] if not self.bad else "other@example.test",
                    "scopes": ["https://www.googleapis.com/auth/gmail.modify",
                               "https://www.googleapis.com/auth/chat.messages",
                               "https://www.googleapis.com/auth/chat.spaces.readonly",
                               "https://www.googleapis.com/auth/chat.memberships.readonly"]}
        if args[:3] == ("gmail", "users", "getProfile"):
            return {"emailAddress": GOOGLE["email"], "historyId": "ignored"}
        if args[:4] == ("gmail", "users", "labels", "list"):
            return {"labels": [{"name": "reply soon", "id": "Label_1"}]}
        if args[:3] == ("chat", "spaces", "list"):
            return {"spaces": [{"name": "spaces/abc", "spaceType": "DIRECT_MESSAGE"}]}
        if args[:4] == ("chat", "spaces", "members", "get"):
            path = json.loads(args[args.index("--params") + 1])["name"]
            space, alias = path.split("/members/")
            if alias != GOOGLE["email"]:
                raise AssertionError("membership lookup must use account email")
            return {"name": space + "/members/123", "state": "JOINED",
                    "member": {"name": GOOGLE["chat_user"], "type": "HUMAN"}}
        raise AssertionError(args)


class Native:
    def __init__(self):
        self.agents = {}
        self.env = {}
        self.pilots = {}
        self.issue = None
        self.metadata = {}
        self.writes = []

    def __call__(self, *args, stdin=None):
        def arg(flag):
            return args[args.index(flag) + 1]
        if args == ("workspace", "list"):
            return [{"id": WORKSPACE}]
        if args == ("runtime", "list"):
            return [{"id": RUNTIME, "workspace_id": WORKSPACE, "provider": "opencode"}]
        if args == ("agent", "list", "--include-archived"):
            return list(self.agents.values())
        if args == ("autopilot", "list"):
            return {"autopilots": list(self.pilots.values()), "total": len(self.pilots)}
        if args[:2] == ("issue", "list"):
            return {"issues": [self.issue] if self.issue else [], "has_more": False}
        if args[:2] == ("issue", "get"):
            return self.issue
        if args[:3] == ("issue", "metadata", "get"):
            return self.metadata.get(arg("--key"))
        if args[:3] == ("agent", "env", "get"):
            return {"custom_env": self.env[args[3]]}
        if args[:2] == ("agent", "get"):
            return self.agents[args[2]]
        if args[:2] == ("autopilot", "get"):
            return {"autopilot": self.pilots[args[2]], "triggers": [], "collaborators": []}
        self.writes.append(args)
        if args[:2] == ("issue", "create"):
            self.issue = {"id": str(uuid.uuid4()), "workspace_id": WORKSPACE,
                          "title": arg("--title"), "status": "backlog", "assignee_id": None,
                          "project_id": None, "parent_issue_id": None}
            return self.issue
        if args[:3] == ("issue", "metadata", "set"):
            self.metadata[arg("--key")] = arg("--value")
            return {}
        if args[:2] == ("agent", "create"):
            identity = str(uuid.uuid4())
            env = json.loads(stdin) if stdin else {}
            self.env[identity] = env
            self.agents[identity] = {"id": identity, "workspace_id": WORKSPACE,
                                     "name": arg("--name"), "runtime_id": RUNTIME,
                                     "model": arg("--model"), "thinking_level": "",
                                     "instructions": arg("--instructions"),
                                     "permission_mode": "private", "max_concurrent_tasks": 1,
                                     "has_custom_env": bool(env)}
            return self.agents[identity]
        if args[:2] == ("autopilot", "create"):
            identity = str(uuid.uuid4())
            self.pilots[identity] = {"id": identity, "workspace_id": WORKSPACE,
                                     "title": arg("--title"), "description": arg("--description"),
                                     "assignee_type": "agent", "assignee_id": arg("--agent"),
                                     "execution_mode": "run_only", "status": "active"}
            return self.pilots[identity]
        if args[:2] == ("autopilot", "update"):
            self.pilots[args[2]]["status"] = arg("--status")
            return self.pilots[args[2]]
        raise AssertionError(args)


class IntegrationsTest(unittest.TestCase):
    def test_wrong_account_stops_before_native_writes(self):
        provider = Provider()
        provider.bad = True
        writes = []
        def cli(*args, stdin=None):
            writes.append(args)
            raise AssertionError("native call before provider verification")
        with self.assertRaises(ValueError):
            prepare_integrations(cli, provider, WORKSPACE, RUNTIME, GOOGLE)
        self.assertFalse(writes)

    def test_never_scans_messages_during_setup(self):
        provider = Provider()
        provider.bad = True
        with self.assertRaises(ValueError):
            prepare_integrations(lambda *args, **kw: None, provider, WORKSPACE, RUNTIME, GOOGLE)
        self.assertFalse(any("messages" in args or "history" in args for args in provider.calls))

    def test_prepare_and_reuse_without_triggering(self):
        provider, native = Provider(), Native()
        result = prepare_integrations(native, provider, WORKSPACE, RUNTIME, GOOGLE)
        self.assertEqual(result["status"], "prepared")
        self.assertEqual(len(result["roles"]), 5)
        self.assertEqual(len(result["autopilots"]), 2)
        self.assertEqual(native.env[result["roles"]["chat_triage"]]["RALPH_CORRESPONDENCE_EMAIL"],
                         GOOGLE["email"])
        self.assertTrue(all(p["status"] == "paused" for p in native.pilots.values()))
        self.assertEqual(len(native.metadata), 2)
        self.assertFalse(any("messages" in args or "history" in args for args in provider.calls))
        native.writes.clear()
        self.assertEqual(prepare_integrations(native, provider, WORKSPACE, RUNTIME, GOOGLE), result)
        self.assertEqual(native.writes, [])

    def test_changed_environment_stops_before_writes(self):
        provider, native = Provider(), Native()
        result = prepare_integrations(native, provider, WORKSPACE, RUNTIME, GOOGLE)
        native.env[result["roles"]["chat_triage"]]["RALPH_CHAT_CONFIG_DIR"] = "/elsewhere"
        native.writes.clear()
        with self.assertRaises(ValueError):
            prepare_integrations(native, provider, WORKSPACE, RUNTIME, GOOGLE)
        self.assertEqual(native.writes, [])

    def test_live_autopilot_is_not_repaused(self):
        provider, native = Provider(), Native()
        result = prepare_integrations(native, provider, WORKSPACE, RUNTIME, GOOGLE)
        native.pilots[result["autopilots"]["gmail_intake"]]["status"] = "active"
        native.writes.clear()
        with self.assertRaises(ValueError):
            prepare_integrations(native, provider, WORKSPACE, RUNTIME, GOOGLE)
        self.assertEqual(native.writes, [])

    def test_failed_pause_and_rerun_report_recovery_without_repause(self):
        provider, native = Provider(), Native()
        def fail_pause(*args, stdin=None):
            if args[:2] == ("autopilot", "update"):
                native.writes.append(args)
                raise ValueError("private provider diagnostic")
            return native(*args, stdin=stdin)
        with self.assertRaises(IntegrationRecovery) as first:
            prepare_integrations(fail_pause, provider, WORKSPACE, RUNTIME, GOOGLE)
        identity = next(iter(native.pilots))
        self.assertEqual(native.pilots[identity]["status"], "active")
        self.assertIn(identity, str(first.exception))
        self.assertIn("chat_triage", str(first.exception))
        self.assertNotIn("private provider diagnostic", str(first.exception))
        native.writes.clear()
        with self.assertRaises(IntegrationRecovery) as again:
            prepare_integrations(native, provider, WORKSPACE, RUNTIME, GOOGLE)
        self.assertIn(identity, str(again.exception))
        self.assertIn("chat_triage", str(again.exception))
        self.assertEqual(native.writes, [])

    def test_partial_checkpoint_reports_key_and_rerun_does_not_write(self):
        provider, native = Provider(), Native()
        def fail_second_key(*args, stdin=None):
            if args[:3] == ("issue", "metadata", "set") and "gmail_intake_state" in args:
                native.writes.append(args)
                raise ValueError("private provider diagnostic")
            return native(*args, stdin=stdin)
        with self.assertRaises(IntegrationRecovery) as first:
            prepare_integrations(fail_second_key, provider, WORKSPACE, RUNTIME, GOOGLE)
        identity = native.issue["id"]
        self.assertEqual(set(native.metadata), {"chat_triage_state"})
        self.assertIn(identity, str(first.exception))
        self.assertIn("gmail_intake_state", str(first.exception))
        self.assertNotIn("private provider diagnostic", str(first.exception))
        native.writes.clear()
        with self.assertRaises(IntegrationRecovery) as again:
            prepare_integrations(native, provider, WORKSPACE, RUNTIME, GOOGLE)
        self.assertIn(identity, str(again.exception))
        self.assertIn("gmail_intake_state", str(again.exception))
        self.assertEqual(native.writes, [])

    def test_new_pilot_pauses_before_any_readback(self):
        provider, native = Provider(), Native()
        def require_pause_first(*args, stdin=None):
            if args[:2] == ("autopilot", "get"):
                self.assertEqual(native.pilots[args[2]]["status"], "paused")
            return native(*args, stdin=stdin)
        result = prepare_integrations(require_pause_first, provider, WORKSPACE, RUNTIME, GOOGLE)
        self.assertEqual(result["status"], "prepared")

    def test_new_pilot_unverified_pause_is_recovery(self):
        provider, native = Provider(), Native()
        def fail_readback(*args, stdin=None):
            if args[:2] == ("autopilot", "get"):
                raise ValueError("private provider diagnostic")
            return native(*args, stdin=stdin)
        with self.assertRaises(IntegrationRecovery) as error:
            prepare_integrations(fail_readback, provider, WORKSPACE, RUNTIME, GOOGLE)
        identity = next(iter(native.pilots))
        self.assertEqual(native.pilots[identity]["status"], "paused")
        self.assertIn(identity, str(error.exception))
        self.assertNotIn("private provider diagnostic", str(error.exception))

    def test_pause_acknowledgement_without_paused_state_is_recovery(self):
        provider, native = Provider(), Native()
        def no_pause(*args, stdin=None):
            if args[:2] == ("autopilot", "update"):
                native.writes.append(args)
                return {}
            return native(*args, stdin=stdin)
        with self.assertRaises(IntegrationRecovery) as error:
            prepare_integrations(no_pause, provider, WORKSPACE, RUNTIME, GOOGLE)
        identity = next(iter(native.pilots))
        self.assertEqual(native.pilots[identity]["status"], "active")
        self.assertEqual(error.exception.record_id, identity)
        self.assertEqual(error.exception.item, "chat_triage")

    def test_checkpoint_readback_failure_is_sanitized(self):
        provider, native = Provider(), Native()
        def unreadable(*args, stdin=None):
            if args[:3] == ("issue", "metadata", "get"):
                raise ValueError("private provider diagnostic")
            return native(*args, stdin=stdin)
        with self.assertRaises(IntegrationRecovery) as error:
            prepare_integrations(unreadable, provider, WORKSPACE, RUNTIME, GOOGLE)
        self.assertEqual(error.exception.record_id, native.issue["id"])
        self.assertEqual(error.exception.item, "chat_triage_state")
        self.assertNotIn("private provider diagnostic", str(error.exception))
        native.writes.clear()
        with self.assertRaises(IntegrationRecovery) as again:
            prepare_integrations(unreadable, provider, WORKSPACE, RUNTIME, GOOGLE)
        self.assertEqual(again.exception.record_id, native.issue["id"])
        self.assertEqual(again.exception.item, "chat_triage_state")
        self.assertEqual(native.writes, [])

    def test_unknown_checkpoint_stops(self):
        provider, native = Provider(), Native()
        prepare_integrations(native, provider, WORKSPACE, RUNTIME, GOOGLE)
        native.metadata["gmail_intake_state"] = "{}"
        native.writes.clear()
        with self.assertRaises(ValueError):
            prepare_integrations(native, provider, WORKSPACE, RUNTIME, GOOGLE)
        self.assertEqual(native.writes, [])

    def test_missing_required_scopes_stops_before_writes(self):
        provider, native = Provider(), Native()
        def missing_scope(directory, *args):
            response = provider(directory, *args)
            if args == ("auth", "status"):
                response["scopes"] = []
            return response
        with self.assertRaises(ValueError):
            prepare_integrations(native, missing_scope, WORKSPACE, RUNTIME, GOOGLE)
        self.assertEqual(native.writes, [])

    def test_missing_membership_scope_stops_before_writes(self):
        provider, native = Provider(), Native()
        def missing_membership(directory, *args):
            response = provider(directory, *args)
            if args == ("auth", "status"):
                response["scopes"] = [s for s in response["scopes"] if "chat.memberships" not in s]
            return response
        with self.assertRaises(ValueError):
            prepare_integrations(native, missing_membership, WORKSPACE, RUNTIME, GOOGLE)
        self.assertEqual(native.writes, [])

    def test_mismatched_member_stops_before_writes(self):
        provider, native = Provider(), Native()
        def mismatch(directory, *args):
            response = provider(directory, *args)
            if args[:4] == ("chat", "spaces", "members", "get"):
                response["member"]["name"] = "users/456"
            return response
        with self.assertRaises(ValueError):
            prepare_integrations(native, mismatch, WORKSPACE, RUNTIME, GOOGLE)
        self.assertEqual(native.writes, [])

    def test_membership_path_state_and_type_fail_closed(self):
        for field, value in (("name", "spaces/other/members/123"), ("state", "INVITED"),
                             ("type", "BOT")):
            with self.subTest(field=field):
                provider, native = Provider(), Native()
                def mismatch(directory, *args):
                    response = provider(directory, *args)
                    if args[:4] == ("chat", "spaces", "members", "get"):
                        (response["member"] if field == "type" else response)[field] = value
                    return response
                with self.assertRaises(ValueError):
                    prepare_integrations(native, mismatch, WORKSPACE, RUNTIME, GOOGLE)
                self.assertEqual(native.writes, [])

    def test_dm_only_verifies_membership_without_people_or_messages(self):
        provider, native = Provider(), Native()
        prepare_integrations(native, provider, WORKSPACE, RUNTIME, GOOGLE)
        self.assertTrue(any(a[:3] == ("chat", "spaces", "list") for a in provider.calls))
        self.assertTrue(any(a[:4] == ("chat", "spaces", "members", "get") for a in provider.calls))
        self.assertFalse(any("people" in a or "messages" in a for a in provider.calls))

    def test_dm_only_without_space_requires_joined_space(self):
        provider, native = Provider(), Native()
        def no_spaces(directory, *args):
            if args[:3] == ("chat", "spaces", "list"):
                return {}
            return provider(directory, *args)
        with self.assertRaisesRegex(ValueError, "join"):
            prepare_integrations(native, no_spaces, WORKSPACE, RUNTIME, GOOGLE)
        self.assertEqual(native.writes, [])

    def test_duplicate_label_stops_before_writes(self):
        provider, native = Provider(), Native()
        def duplicate_label(directory, *args):
            response = provider(directory, *args)
            if args[:4] == ("gmail", "users", "labels", "list"):
                response["labels"].append({"name": "reply soon", "id": "Label_2"})
            return response
        with self.assertRaises(ValueError):
            prepare_integrations(native, duplicate_label, WORKSPACE, RUNTIME, GOOGLE)
        self.assertEqual(native.writes, [])

    def test_selected_space_is_verified_without_reading_messages(self):
        provider, native = Provider(), Native()
        selected = dict(GOOGLE, chat_spaces=["spaces/abc"])
        def with_space(directory, *args):
            if args[:3] == ("chat", "spaces", "get"):
                provider.calls.append(args)
                return {"name": "spaces/abc", "spaceType": "SPACE"}
            return provider(directory, *args)
        prepare_integrations(native, with_space, WORKSPACE, RUNTIME, selected)
        self.assertTrue(any(args[:3] == ("chat", "spaces", "get") for args in provider.calls))
        self.assertTrue(any(args[:4] == ("chat", "spaces", "members", "get") for args in provider.calls))
        self.assertFalse(any("messages" in args or "history" in args for args in provider.calls))


if __name__ == "__main__":
    unittest.main()
