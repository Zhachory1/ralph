import tempfile
import unittest
import io
import json
import os
import subprocess
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from bootstrap import correspondence_intake
from bootstrap.correspondence_intake import main, run_intake


CONFIG = {"workspace_id": "w", "owner_user_id": "o", "worker_agent_id": "a",
          "owner_email": "owner@example.com", "google_config_dir": "/private/google"}


class Native:
    profile = "test"

    def __init__(self):
        self.calls = []
        self.issues = []
        self.fail_create = False
        self.agent_name = "Correspondence Agent"
        self.members = [{"user_id": "o", "role": "owner", "workspace_id": "w"}]

    def __call__(self, *args, stdin=None):
        self.calls.append(args)
        if args == ("user", "profile", "get"):
            return {"id": "o"}
        if args == ("workspace", "list"):
            return [{"id": "w"}]
        if args == ("workspace", "member", "list", "w"):
            return self.members
        if args == ("agent", "get", "a"):
            return {"id": "a", "workspace_id": "w", "name": self.agent_name}
        if args[:2] == ("issue", "list"):
            return {"issues": self.issues, "total": len(self.issues),
                    "limit": 100, "offset": 0, "has_more": False}
        if args[:2] == ("issue", "get"):
            return next(i for i in self.issues if i["id"] == args[2])
        if args[:2] == ("issue", "runs"):
            return [{"id": "r", "issue_id": args[2], "agent_id": "a", "kind": "direct",
                     "status": "queued", "attribution": {"precise": True,
                     "evidence": {"kind": "issue_assignment", "ref_id": args[2]}}}]
        if args[:2] == ("issue", "create"):
            issue = {"id": str(len(self.issues) + 1), "identifier": "T-1",
                     "title": args[args.index("--title") + 1], "description": stdin,
                     "workspace_id": "w", "creator_type": "member", "creator_id": "o",
                     "assignee_type": "agent", "assignee_id": "a", "status": "todo"}
            self.issues.append(issue)
            if self.fail_create:
                raise ValueError("uncertain")
            return issue
        raise AssertionError(args)


class IntakeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.state = str(Path(self.temp.name) / "state")
        self.cli = Native()
        self.sources = []
        self.cursors = []
        self.google = lambda *args, **kwargs: {"user": CONFIG["owner_email"], "token_valid": True}
        def discover(google, config, cursor):
            self.cursors.append(cursor)
            return ({"n": 0 if cursor is None else cursor["n"] + 1},
                    [] if cursor is None else self.sources)
        self.discover = discover
        run_intake("gmail", CONFIG, self.state, self.google, self.cli, self.discover, seed=True)

    def test_empty_scan_no_native_calls(self):
        result = run_intake("gmail", CONFIG, self.state, self.google, self.cli, self.discover, apply=True)
        self.assertEqual(result["admitted"], 0)
        self.assertEqual(self.cli.calls, [])

    def test_unapproved_workspace_members_prevent_creation_and_cursor_advance(self):
        self.sources = [("message", "draft message")]
        state_file = Path(self.state) / "intent.json"
        before = state_file.read_bytes()
        for members in (
            [{"user_id": "o", "role": "owner", "workspace_id": "w"},
             {"user_id": "other", "role": "member", "workspace_id": "w"}],
            [], [{"user_id": "other", "role": "owner", "workspace_id": "w"}],
            [{"user_id": "o", "role": "member", "workspace_id": "w"}],
            [{"user_id": "o", "role": "owner", "workspace_id": "other"}],
            {"members": [{"user_id": "o", "role": "owner", "workspace_id": "w"}]},
        ):
            with self.subTest(members=members):
                self.cli.members = members
                with self.assertRaises(ValueError):
                    run_intake("gmail", CONFIG, self.state, self.google, self.cli, self.discover, apply=True)
                self.assertEqual(state_file.read_bytes(), before)
                self.assertFalse(any(c[:2] == ("issue", "create") for c in self.cli.calls))

    def test_unapproved_workspace_members_prevent_pending_reconciliation(self):
        self.sources = [("message", "draft message")]
        self.cli.fail_create = True
        with self.assertRaises(ValueError):
            run_intake("gmail", CONFIG, self.state, self.google, self.cli, self.discover, apply=True)
        state_file = Path(self.state) / "intent.json"
        before = state_file.read_bytes()
        self.cli.calls.clear()
        self.cli.members.append({"user_id": "other", "role": "member", "workspace_id": "w"})
        with self.assertRaises(ValueError):
            run_intake("gmail", CONFIG, self.state, self.google, self.cli, self.discover, apply=True)
        self.assertEqual(state_file.read_bytes(), before)
        self.assertFalse(any(c[:2] in (("issue", "create"), ("issue", "list")) for c in self.cli.calls))

    def test_preview_does_not_advance_or_dispatch(self):
        self.sources = [("message", "draft message")]
        run_intake("gmail", CONFIG, self.state, self.google, self.cli, self.discover)
        self.assertEqual(self.cli.calls, [])
        result = run_intake("gmail", CONFIG, self.state, self.google, self.cli, self.discover, apply=True)
        self.assertEqual(result["admitted"], 1)
        self.assertEqual(self.cursors[-1], {"n": 0})

    def test_uncertain_write_reconciles_without_duplicate(self):
        self.sources = [("message", "draft message")]
        self.cli.fail_create = True
        with self.assertRaises(ValueError):
            run_intake("gmail", CONFIG, self.state, self.google, self.cli, self.discover, apply=True)
        self.cli.fail_create = False
        run_intake("gmail", CONFIG, self.state, self.google, self.cli, self.discover, apply=True)
        self.assertEqual(len(self.cli.issues), 1)

    def test_changed_config_rejected(self):
        with self.assertRaises(ValueError):
            run_intake("gmail", dict(CONFIG, owner_email="other@example.com"), self.state,
                       self.google, self.cli, self.discover, apply=True)

    def test_wrong_google_account_prevents_all_native_calls(self):
        self.sources = [("message", "draft message")]
        with self.assertRaises(ValueError):
            run_intake("gmail", CONFIG, self.state,
                       lambda *a, **k: {"user": "other@example.com", "token_valid": True},
                       self.cli, self.discover, apply=True)
        self.assertEqual(self.cli.calls, [])

    def test_missing_pending_issue_never_retries(self):
        self.sources = [("message", "draft message")]
        self.cli.fail_create = True
        with self.assertRaises(ValueError):
            run_intake("gmail", CONFIG, self.state, self.google, self.cli, self.discover, apply=True)
        self.cli.issues.clear()
        self.cli.fail_create = False
        with self.assertRaises(ValueError):
            run_intake("gmail", CONFIG, self.state, self.google, self.cli, self.discover, apply=True)
        self.assertEqual(sum(c[:2] == ("issue", "create") for c in self.cli.calls), 1)

    def test_pending_must_match_creator_and_assignment(self):
        self.sources = [("message", "draft message")]
        self.cli.fail_create = True
        with self.assertRaises(ValueError):
            run_intake("gmail", CONFIG, self.state, self.google, self.cli, self.discover, apply=True)
        self.cli.issues[0]["creator_id"] = "other"
        with self.assertRaises(ValueError):
            run_intake("gmail", CONFIG, self.state, self.google, self.cli, self.discover, apply=True)
        self.assertEqual(len(self.cli.issues), 1)

    def test_profile_scope_cannot_change(self):
        self.cli.profile = "different"
        with self.assertRaises(ValueError):
            run_intake("gmail", CONFIG, self.state, self.google, self.cli, self.discover, apply=True)

    def test_cap_replays_without_duplicates(self):
        self.sources = [(str(n), "description " + str(n)) for n in range(21)]
        result = run_intake("gmail", CONFIG, self.state, self.google, self.cli, self.discover, apply=True)
        self.assertEqual(result["admitted"], 20)
        result = run_intake("gmail", CONFIG, self.state, self.google, self.cli, self.discover, apply=True)
        self.assertEqual(result["admitted"], 1)
        self.assertEqual(len(self.cli.issues), 21)
        self.assertEqual(self.cursors[-1], {"n": 0})

    def test_chat_only_provider_and_role(self):
        calls = []
        def google(*args, params=None):
            calls.append(args)
            if args == ("auth", "status"):
                return {"user": CONFIG["owner_email"], "token_valid": True}
            if args == ("chat", "spaces", "list"):
                return {"spaces": []}
            raise AssertionError(args)
        def discover(google, config, cursor):
            google("chat", "spaces", "list", params={})
            return {"n": 1}, [] if cursor is None else [("chat-source", "triage")]
        self.cli.agent_name = "Chat Message Triage Agent"
        state = str(Path(self.temp.name) / "chat")
        run_intake("chat", CONFIG, state, google, self.cli, discover, seed=True)
        result = run_intake("chat", CONFIG, state, google, self.cli, discover, apply=True)
        self.assertEqual(result["admitted"], 1)
        self.assertEqual(calls, [("auth", "status"), ("chat", "spaces", "list")] * 2)

    def test_role_is_channel_specific(self):
        self.sources = [("message", "draft message")]
        self.cli.agent_name = "Chat Message Triage Agent"
        with self.assertRaises(ValueError):
            run_intake("gmail", CONFIG, self.state, self.google, self.cli, self.discover, apply=True)
        self.assertFalse(any(c[:2] == ("issue", "create") for c in self.cli.calls))

    def test_invalid_or_unverified_token_refused(self):
        for identity in ({"user": CONFIG["owner_email"], "token_valid": False},
                         {"user": CONFIG["owner_email"], "token_valid": 1},
                         {"user": CONFIG["owner_email"]}, {"user": "other@example.com", "token_valid": True}):
            with self.subTest(identity=identity), self.assertRaises(ValueError):
                run_intake("gmail", CONFIG, self.state, lambda *a, **k: identity,
                           self.cli, self.discover, apply=True)
        self.assertEqual(self.cli.calls, [])

    def test_invalid_channel_rejected(self):
        with self.assertRaises(ValueError):
            run_intake("other", CONFIG, str(Path(self.temp.name) / "other"),
                       self.google, self.cli, self.discover, seed=True)

    def test_chat_pending_recovery_rechecks_chat_role(self):
        state = str(Path(self.temp.name) / "chat")
        self.cli.agent_name = "Chat Message Triage Agent"
        run_intake("chat", CONFIG, state, self.google, self.cli, self.discover, seed=True)
        self.sources = [("message", "triage")]
        self.cli.fail_create = True
        with self.assertRaises(ValueError):
            run_intake("chat", CONFIG, state, self.google, self.cli, self.discover, apply=True)
        self.cli.agent_name = "Correspondence Agent"
        with self.assertRaises(ValueError):
            run_intake("chat", CONFIG, state, self.google, self.cli, self.discover, apply=True)
        self.assertEqual(len(self.cli.issues), 1)

    def test_managed_context_never_falls_back(self):
        argv = ["test", "--config", "/config", "--state-dir", self.state,
                "--cli", "/multica", "--profile", "test", "--seed"]
        for key, value in (("MULTICA_TASK_CONFIG_ROOT", "present"), ("MULTICA_TOKEN", "present"),
                           ("MULTICA_TOKEN", "")):
            with self.subTest(key=key, value=value), patch.dict(os.environ, {key: value}, clear=True), \
                    patch("sys.argv", argv), patch("bootstrap.correspondence_intake.load_scope", return_value=CONFIG), \
                    patch("bootstrap.correspondence_intake.run_intake", return_value={}) as run, \
                    redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                self.assertEqual(main("gmail", lambda c: None, self.discover), 1)
                run.assert_not_called()

    def test_google_wrapper_uses_private_config_and_no_ambient_token(self):
        argv = ["test", "--config", "/config", "--state-dir",
                str(Path(self.temp.name) / "chat"), "--cli", "/multica", "--profile", "test", "--seed"]
        calls = []
        def process(command, **kwargs):
            calls.append((command, kwargs["env"], kwargs.get("cwd")))
            if command == ["gws", "auth", "status"]:
                return SimpleNamespace(stdout=json.dumps({"user": CONFIG["owner_email"], "token_valid": True}))
            if command[:4] == ["gws", "chat", "spaces", "list"]:
                return SimpleNamespace(stdout='{"spaces":[]}')
            raise AssertionError(command)
        def discover(google, config, cursor):
            google("chat", "spaces", "list", params={})
            return {"n": 0}, []
        with patch.dict(os.environ, {"GOOGLE_WORKSPACE_CLI_TOKEN": "placeholder",
                                     "GOOGLE_APPLICATION_CREDENTIALS": "/wrong"}, clear=True), \
                patch("sys.argv", argv), patch("bootstrap.correspondence_intake.load_scope", return_value=CONFIG), \
                patch("subprocess.run", side_effect=process), redirect_stdout(io.StringIO()):
            self.assertEqual(main("chat", lambda c: None, discover), 0)
        self.assertEqual(len(calls), 2)
        for _, env, cwd in calls:
            self.assertEqual(env["GOOGLE_WORKSPACE_CLI_CONFIG_DIR"], CONFIG["google_config_dir"])
            self.assertNotIn("GOOGLE_WORKSPACE_CLI_TOKEN", env)
            self.assertNotIn("GOOGLE_APPLICATION_CREDENTIALS", env)
            self.assertEqual(cwd, "/")

    def test_google_wrapper_refuses_root_dotenv(self):
        argv = ["test", "--config", "/config", "--state-dir",
                str(Path(self.temp.name) / "chat"), "--cli", "/multica", "--profile", "test", "--seed"]
        with patch.dict(os.environ, {}, clear=True), patch("sys.argv", argv), \
                patch("bootstrap.correspondence_intake.load_scope", return_value=CONFIG), \
                patch("os.path.lexists", return_value=True), patch("subprocess.run") as run, \
                redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(main("chat", lambda c: None, self.discover), 1)
            run.assert_not_called()

    def test_google_wrapper_normalizes_only_structured_integer_404(self):
        argv = ["test", "--config", "/config", "--state-dir", self.state,
                "--cli", "/multica", "--profile", "test"]
        cases = [('{"error":{"code":404,"message":"private response"}}', True),
                 ('{"error":{"code":403,"message":"private response"}}', False),
                 ('{"error":{"code":"404"}}', False), ('{"error":{"code":404.0}}', False),
                 ('{"code":404}', False), ('404', False), ('not json', False)]
        for output, not_found in cases:
            error = subprocess.CalledProcessError(1, ["gws"], output=output, stderr="private response")
            seen = []
            def invoke(channel, config, state_dir, google, cli, discover, **kwargs):
                try:
                    google("gmail", "users", "messages", "get", params={"id": "m1"})
                except Exception as exc:
                    seen.append(exc)
                return {}
            stdout, stderr = io.StringIO(), io.StringIO()
            with self.subTest(output=output), patch.dict(os.environ, {}, clear=True), \
                    patch("sys.argv", argv), patch("bootstrap.correspondence_intake.load_scope", return_value=CONFIG), \
                    patch("bootstrap.correspondence_intake.run_intake", side_effect=invoke), \
                    patch("subprocess.run", side_effect=error), \
                    redirect_stdout(stdout), redirect_stderr(stderr):
                self.assertEqual(main("gmail", lambda c: None, self.discover), 0)
                self.assertEqual(len(seen), 1)
                if not_found:
                    self.assertIsInstance(seen[0], correspondence_intake.ProviderNotFound)
                    self.assertNotIn("private response", str(seen[0]))
                else:
                    self.assertIs(seen[0], error)
                self.assertNotIn("private response", stdout.getvalue() + stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
