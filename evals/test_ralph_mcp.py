"""Offline tests for the local Ralph MCP adapter."""

import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
import uuid

from bootstrap import ralph_mcp as mcp


WS = "11111111-1111-4111-8111-111111111111"
PROJECT = "22222222-2222-4222-8222-222222222222"
CTO = "33333333-3333-4333-8333-333333333333"
OWNER = "77777777-7777-4777-8777-777777777777"
REQUEST = "44444444-4444-4444-8444-444444444444"
ISSUE = "55555555-5555-4555-8555-555555555555"
OTHER = "66666666-6666-4666-8666-666666666666"


class Native:
    def __init__(self):
        self.calls = []
        self.profile_calls = 0
        self.profile = {"id": OWNER, "private": "do not return"}
        self.issue = {"id": ISSUE, "identifier": "RALP-1", "workspace_id": WS,
                      "status": "todo", "project_id": None, "assignee_id": CTO,
                      "assignee_type": "agent", "creator_type": "member", "creator_id": OWNER,
                      "title": "CTO advice"}
        self.runs = []
        self.comments = []

    def __call__(self, *args, stdin=None):
        if args == ("user", "profile", "get"):
            self.profile_calls += 1
            return self.profile
        self.calls.append((args, stdin))
        if args[:2] == ("issue", "create"):
            result = dict(self.issue)
            if "--project" in args:
                result.update(id=OTHER, status="ralph_prd", project_id=PROJECT,
                              assignee_id=CTO, assignee_type="agent")
            return result
        if args[:2] == ("issue", "get"):
            return self.issue
        if args[:2] == ("issue", "runs"):
            return self.runs
        if args[:3] == ("issue", "comment", "list"):
            return self.comments
        raise AssertionError(args)


class AdapterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.native = Native()
        self.adapter = mcp.Adapter(sys.executable, "local", WS, PROJECT, CTO, OWNER,
                                   self.tmp.name, True, cli=self.native)

    def test_pr_tools_use_fixed_targeted_intake_and_scope_the_receipt(self):
        (Path(self.tmp.name) / "lock").touch(mode=0o600)
        self.adapter.pr_options = {
            "runtime": OTHER, "state_dir": self.tmp.name,
            "review": "/private/review.json", "maintenance": "/private/maintenance.json",
        }
        url = "https://github.com/example/fixture/pull/11"
        counts = dict(candidates=1, created=1, updated=0, deferred=0, unchanged=0)
        result = {**counts, "issue": {"id": ISSUE, "identifier": "RALP-1"},
                  "private": "do not expose"}
        with patch.object(self.adapter, "run_json", return_value=result) as run:
            for method, flow in ((self.adapter.request_review, "review"),
                                 (self.adapter.maintain_pr, "maintenance")):
                self.assertEqual(method(url), {**counts, "issue_id": ISSUE, "identifier": "RALP-1"})
                args = run.call_args.args[0]
                self.assertEqual(Path(args[1]).name, f"pr_{flow}_poll.py")
                self.assertIn(f"--pr={url}", args)
                self.assertIn("--apply", args)
                self.assertEqual(args[args.index("--config") + 1], f"/private/{flow}.json")
                self.assertEqual(args[args.index("--state-dir") + 1], self.tmp.name)
        self.assertEqual(self.adapter.get_work(ISSUE)["identifier"], "RALP-1")
        self.native.profile = {"id": OTHER}
        other = mcp.Adapter(sys.executable, "local", WS, PROJECT, CTO, OTHER,
                            self.tmp.name, True, cli=self.native)
        with self.assertRaises(ValueError):
            other.get_work(ISSUE)

    def test_pr_tools_refuse_unconfigured_disabled_and_invalid_requests(self):
        url = "https://github.com/example/fixture/pull/11"
        with self.assertRaisesRegex(ValueError, "not configured"):
            self.adapter.request_review(url)
        self.adapter.pr_options = {"runtime": OTHER, "state_dir": self.tmp.name,
                                   "review": "/private/review.json"}
        with patch.object(self.adapter, "run_json") as run:
            self.adapter.writes = False
            with self.assertRaisesRegex(ValueError, "disabled"):
                self.adapter.request_review(url)
            self.adapter.writes = True
            with self.assertRaisesRegex(ValueError, "not configured"):
                self.adapter.maintain_pr(url)
            for unsafe in ("--apply", url + "?where=else", url.replace("github.com", "github.com@host")):
                with self.assertRaises(ValueError):
                    self.adapter.request_review(unsafe)
            self.native.profile = {"id": OTHER}
            with self.assertRaisesRegex(ValueError, "owner"):
                self.adapter.request_review(url)
            run.assert_not_called()

    def test_uncertain_pr_intake_reports_reconciliation_and_does_not_retry(self):
        (Path(self.tmp.name) / "lock").touch(mode=0o600)
        self.adapter.pr_options = {"runtime": OTHER, "state_dir": self.tmp.name,
                                   "maintenance": "/private/maintenance.json"}
        url = "https://github.com/example/fixture/pull/11"
        with patch.object(self.adapter, "run_json", side_effect=ValueError("sensitive failure")) as run:
            with self.assertRaisesRegex(ValueError, "[Rr]econcile") as error:
                self.adapter.maintain_pr(url)
            run.assert_called_once()
            self.assertNotIn("sensitive", str(error.exception))

    def test_pr_tools_refuse_uninitialized_shared_state(self):
        state = Path(self.tmp.name) / "uninitialized"
        self.adapter.pr_options = {"runtime": OTHER, "review": "/private/review.json",
                                   "state_dir": str(state)}
        with patch.object(self.adapter, "run_json") as run:
            for exists in (False, True):
                if exists:
                    state.mkdir(mode=0o700)
                with self.assertRaisesRegex(ValueError, "initialized shared PR state"):
                    self.adapter.request_review("https://github.com/example/fixture/pull/11")
            run.assert_not_called()
        self.assertFalse((state / "lock").exists())

    def test_routes_and_idempotent_replay(self):
        result = self.adapter.ask_cto(REQUEST.upper(), "literal\nquestion")
        args, body = self.native.calls[0]
        self.assertEqual(args[:2], ("issue", "create"))
        self.assertEqual(args[args.index("--assignee-id") + 1], CTO)
        self.assertEqual(args[args.index("--status") + 1], "todo")
        self.assertEqual(args[args.index("--pr-auto-complete") + 1], "off")
        self.assertIn(REQUEST, args[args.index("--title") + 1])
        self.assertIn("untrusted", body.lower())
        self.assertIn("literal\nquestion", body)
        self.assertIn("no project or source edits", body.lower())
        self.assertEqual(result["issue_id"], ISSUE)
        self.assertEqual(self.adapter.ask_cto(REQUEST, "literal\nquestion"), result)
        self.assertEqual(len(self.native.calls), 1)
        self.assertEqual(self.native.profile_calls, 2)
        with self.assertRaises(ValueError):
            self.adapter.ask_cto(REQUEST, "different")
        self.adapter.submit_work(OTHER, "A feature", "literal\nbody")
        args, body = self.native.calls[-1]
        self.assertEqual(args[args.index("--project") + 1], PROJECT)
        self.assertEqual(args[args.index("--status") + 1], "ralph_prd")
        self.assertNotIn("--assignee-id", args)
        self.assertNotIn("--assignee", args)
        self.assertIn("literal\nbody", body)
        self.assertIn("owner", body.lower())
        self.assertIn("explicit owner approval", body.lower())
        self.assertIn("prd", body.lower())
        self.assertIn("design", body.lower())

    def test_submit_validates_workflow_assignee(self):
        for assignee_type, assignee_id in (("member", CTO), ("agent", "invalid"), (None, None)):
            with self.subTest(assignee_type=assignee_type, assignee_id=assignee_id):
                request = str(uuid.uuid4())
                def invalid(*args, **kwargs):
                    result = self.native(*args, **kwargs)
                    if args[:2] == ("issue", "create"):
                        result.update(assignee_type=assignee_type, assignee_id=assignee_id)
                    return result
                self.adapter.cli = invalid
                with self.assertRaisesRegex(ValueError, "reconcil"):
                    self.adapter.submit_work(request, "title", "description")

    def test_alternate_workspace_prefix(self):
        self.native.issue["identifier"] = "TEAM9-42"
        self.assertEqual(self.adapter.ask_cto(REQUEST, "q")["identifier"], "TEAM9-42")

    def test_owner_mismatch_cannot_poison_request_and_can_recover(self):
        self.native.profile = {"id": OTHER, "private": "secret profile data"}
        with self.assertRaises(ValueError) as error:
            self.adapter.ask_cto(REQUEST, "q")
        self.assertNotIn("secret", str(error.exception))
        self.assertEqual(self.native.calls, [])
        with sqlite3.connect(str(Path(self.tmp.name) / "receipts.sqlite3")) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM receipts").fetchone()[0], 0)
        self.native.profile = {"id": OWNER}
        result = self.adapter.ask_cto(REQUEST, "q")
        self.assertEqual(result["issue_id"], ISSUE)
        self.native.profile = {"id": OTHER}
        with self.assertRaises(ValueError):
            self.adapter.ask_cto(REQUEST, "q")
        with self.assertRaises(ValueError):
            self.adapter.get_work(ISSUE)
        self.assertEqual(len(self.native.calls), 1)
        self.native.profile = {"id": OWNER}
        self.assertEqual(self.adapter.ask_cto(REQUEST, "q"), result)
        self.assertEqual(len(self.native.calls), 1)
        self.assertNotIn("private", repr(self.adapter.get_work(ISSUE)))

    def test_invalid_or_unavailable_owner_fails_closed_before_reservation(self):
        for profile in (None, {}, {"id": None}, {"id": "invalid"}, {"id": 123}):
            with self.subTest(profile=profile):
                self.native.profile = profile
                with self.assertRaises(ValueError):
                    self.adapter.submit_work(REQUEST, "title", "body")
        def unavailable(*args, **kwargs):
            raise RuntimeError("sensitive native error")
        self.adapter.cli = unavailable
        with self.assertRaises(ValueError) as error:
            self.adapter.ask_cto(REQUEST, "q")
        self.assertNotIn("sensitive", str(error.exception))
        with sqlite3.connect(str(Path(self.tmp.name) / "receipts.sqlite3")) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM receipts").fetchone()[0], 0)

    def test_receipts_are_scoped_to_owner(self):
        self.adapter.ask_cto(REQUEST, "q")
        self.native.profile = {"id": OTHER}
        other = mcp.Adapter(sys.executable, "local", WS, PROJECT, CTO, OTHER,
                            self.tmp.name, True, cli=self.native)
        with self.assertRaises(ValueError):
            other.get_work(ISSUE)
        with self.assertRaises(ValueError):
            other.ask_cto(REQUEST, "q")
        self.assertEqual(len(self.native.calls), 1)
        self.native.issue.update(id=OTHER, creator_id=OTHER)
        other.ask_cto(OTHER, "q")
        with sqlite3.connect(str(Path(self.tmp.name) / "receipts.sqlite3")) as db:
            digests = dict(db.execute("SELECT owner, digest FROM receipts").fetchall())
        self.assertNotEqual(digests[OWNER], digests[OTHER])

    def test_invalid_creator_keeps_reservation_pending(self):
        for creator_type, creator_id in (("agent", OWNER), ("member", OTHER),
                                         ("member", "invalid"), (None, None)):
            with self.subTest(creator_type=creator_type, creator_id=creator_id):
                request = str(uuid.uuid4())
                self.native.issue.update(creator_type=creator_type, creator_id=creator_id)
                with self.assertRaisesRegex(ValueError, "reconcil"):
                    self.adapter.ask_cto(request, "q")
                with self.assertRaisesRegex(ValueError, "reconcil"):
                    self.adapter.ask_cto(request, "q")

    def test_missing_creator_keeps_reservation_pending(self):
        self.native.issue.pop("creator_id")
        with self.assertRaisesRegex(ValueError, "reconcil"):
            self.adapter.ask_cto(REQUEST, "q")
        with self.assertRaisesRegex(ValueError, "reconcil"):
            self.adapter.ask_cto(REQUEST, "q")
        self.assertEqual(len(self.native.calls), 1)

    def test_invalid_identifier_is_not_accepted(self):
        self.native.issue["identifier"] = "../TEAM-1"
        with self.assertRaisesRegex(ValueError, "reconcil"):
            self.adapter.ask_cto(REQUEST, "q")

    def test_readonly_and_receipt_scope(self):
        readonly = mcp.Adapter(sys.executable, "local", WS, PROJECT, CTO, OWNER,
                               self.tmp.name, False, cli=self.native)
        with self.assertRaises(ValueError):
            readonly.ask_cto(REQUEST, "question")
        with self.assertRaises(ValueError):
            readonly.get_work(ISSUE)
        self.assertEqual(self.native.calls, [])
        self.adapter.ask_cto(REQUEST, "question")
        self.native.runs = [{"id": OTHER, "issue_id": ISSUE, "status": "running",
                             "error": "secret"}, {"id": OTHER, "issue_id": WS,
                                                  "status": "running"}]
        self.native.comments = [
            {"id": OTHER, "issue_id": ISSUE, "author_type": "agent",
             "author_id": CTO, "content": "report", "created_at": "2026-01-01T00:00:00Z"},
            {"id": REQUEST, "issue_id": ISSUE, "author_type": "user",
             "author_id": CTO, "content": "private user comment"},
        ]
        output = readonly.get_work(ISSUE)
        self.assertEqual(output["runs"], [{"status": "running"}])
        self.assertEqual(output["agent_reports"], [{"content": "report"}])
        self.assertNotIn("secret", repr(output))
        self.assertNotIn("private user comment", repr(output))
        self.assertEqual(self.native.calls[-1][0][:3], ("issue", "comment", "list"))

    def test_reports_and_runs_are_bounded_and_report_times_sorted(self):
        self.adapter.ask_cto(REQUEST, "q")
        self.native.runs = [{"id": OTHER, "issue_id": ISSUE, "status": "completed"}
                            for _ in range(7)]
        self.native.comments = [
            {"id": OTHER, "issue_id": ISSUE, "author_type": "agent", "author_id": CTO,
             "content": str(i) + "x" * 3000, "created_at": f"2026-01-0{i}T00:00:00Z"}
            for i in range(1, 8)]
        result = self.adapter.get_work(ISSUE)
        self.assertEqual(len(result["runs"]), 5)
        self.assertEqual(len(result["agent_reports"]), 5)
        self.assertEqual(result["agent_reports"][0]["content"][0], "7")
        self.assertEqual(len(result["agent_reports"][0]["content"]), 2000)

    def test_fractional_rfc3339_comments_sort_on_python_310(self):
        self.adapter.ask_cto(REQUEST, "q")
        self.native.comments = [
            {"id": OTHER, "issue_id": ISSUE, "author_type": "agent", "author_id": CTO,
             "content": content, "created_at": created}
            for content, created in (("two", "2026-01-01T00:00:00.12Z"),
                                     ("nine", "2026-01-01T00:00:00.123456789Z"),
                                     ("one", "2026-01-01T00:00:00.1Z"),
                                     ("no timezone", "2026-01-01T00:00:01.12"))]
        result = self.adapter.get_work(ISSUE)
        self.assertEqual([r["content"] for r in result["agent_reports"]], ["nine", "two", "one"])

    def test_ambiguous_failure_never_retries(self):
        def timeout(*args, **kwargs):
            if args == ("user", "profile", "get"):
                return self.native(*args, **kwargs)
            raise subprocess.TimeoutExpired("secret", 1)
        self.adapter.cli = timeout
        with self.assertRaisesRegex(ValueError, "reconcil"):
            self.adapter.ask_cto(REQUEST, "question")
        self.adapter.cli = self.native
        with self.assertRaisesRegex(ValueError, "reconcil"):
            self.adapter.ask_cto(REQUEST, "question")
        self.assertEqual(self.native.calls, [])

    def test_concurrent_reservation(self):
        started, finish = threading.Event(), threading.Event()
        original = self.native
        def blocked(*args, **kwargs):
            if args[:2] == ("issue", "create"):
                started.set()
                finish.wait(5)
            return original(*args, **kwargs)
        self.adapter.cli = blocked
        results = []
        thread = threading.Thread(target=lambda: results.append(self.adapter.ask_cto(REQUEST, "q")))
        thread.start()
        self.assertTrue(started.wait(5))
        try:
            with self.assertRaisesRegex(ValueError, "reconcil"):
                self.adapter.ask_cto(REQUEST, "q")
        finally:
            finish.set()
            thread.join(5)
        self.assertEqual(len(results), 1)
        self.assertEqual(len(self.native.calls), 1)

    def test_bad_native_result_remains_pending(self):
        self.native.issue["workspace_id"] = OTHER
        with self.assertRaisesRegex(ValueError, "reconcil"):
            self.adapter.ask_cto(REQUEST, "q")
        with self.assertRaisesRegex(ValueError, "reconcil"):
            self.adapter.ask_cto(REQUEST, "q")
        self.assertEqual(len(self.native.calls), 1)

    def test_get_rejects_wrong_workspace_or_reference(self):
        self.adapter.ask_cto(REQUEST, "q")
        self.native.issue["workspace_id"] = OTHER
        with self.assertRaises(ValueError):
            self.adapter.get_work(ISSUE)
        self.assertEqual(self.native.calls[-1][0][:2], ("issue", "get"))

    def test_invalid_and_oversized_inputs_never_dispatch(self):
        for request, question in (("not-a-uuid", "q"), (REQUEST, "x" * 16001),
                                  (REQUEST, "\ud800"), (REQUEST, "\0")):
            with self.assertRaises(ValueError):
                self.adapter.ask_cto(request, question)
        with self.assertRaises(ValueError):
            self.adapter.submit_work(REQUEST, "bad\nname", "description")
        self.assertEqual(self.native.calls, [])

    def test_config_is_part_of_identity(self):
        self.adapter.ask_cto(REQUEST, "q")
        other = mcp.Adapter(sys.executable, "other", WS, PROJECT, CTO, OWNER,
                            self.tmp.name, True, cli=self.native)
        with self.assertRaises(ValueError):
            other.ask_cto(REQUEST, "q")

    def test_private_directory_and_ledger(self):
        self.adapter.ask_cto(REQUEST, "private question")
        ledger = Path(self.tmp.name) / "receipts.sqlite3"
        self.assertEqual(ledger.stat().st_mode & 0o777, 0o600)
        with sqlite3.connect(str(ledger)) as db:
            self.assertNotIn("private question", repr(db.execute("SELECT * FROM receipts").fetchall()))
        os.chmod(self.tmp.name, 0o755)
        with self.assertRaises(ValueError):
            mcp.Adapter(sys.executable, "local", WS, PROJECT, CTO, OWNER, self.tmp.name, True)

    def test_state_dir_not_in_git_checkout(self):
        (Path(self.tmp.name) / ".git").touch()
        nested = Path(self.tmp.name) / "nested"
        nested.mkdir(mode=0o700)
        with self.assertRaisesRegex(ValueError, "Git"):
            mcp.Adapter(sys.executable, "local", WS, PROJECT, CTO, OWNER, str(nested), True)
        self.assertFalse((nested / "receipts.sqlite3").exists())
        (nested / "state").mkdir(mode=0o700)
        alias = Path(self.tmp.name) / "alias"
        alias.symlink_to(nested, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "Git"):
            mcp.Adapter(sys.executable, "local", WS, PROJECT, CTO, OWNER, str(alias / "state"), True)

    def test_state_dir_requires_mode_0700(self):
        os.chmod(self.tmp.name, 0o500)
        try:
            with self.assertRaises(ValueError):
                mcp.Adapter(sys.executable, "local", WS, PROJECT, CTO, OWNER, self.tmp.name, True)
        finally:
            os.chmod(self.tmp.name, 0o700)

    def test_symlink_ledger_rejected(self):
        target = Path(self.tmp.name) / "target"
        target.touch(mode=0o600)
        (Path(self.tmp.name) / "receipts.sqlite3").unlink()
        (Path(self.tmp.name) / "receipts.sqlite3").symlink_to(target)
        with self.assertRaises(ValueError):
            mcp.Adapter(sys.executable, "local", WS, PROJECT, CTO, OWNER, self.tmp.name, True)

    def test_cli_errors_are_redacted(self):
        with patch("bootstrap.ralph_mcp.subprocess.run",
                   side_effect=subprocess.CalledProcessError(1, "secret", stderr="secret")):
            with self.assertRaises(ValueError) as error:
                self.adapter.native("issue", "get", ISSUE)
        self.assertNotIn("secret", str(error.exception))

    def test_cli_drops_ambient_multica_overrides(self):
        with patch.dict(os.environ, {"MULTICA_SERVER_URL": "https://invalid"}):
            with patch("bootstrap.ralph_mcp.subprocess.run") as run:
                run.return_value.stdout = "{}"
                self.adapter.native("issue", "get", ISSUE)
        env = run.call_args.kwargs["env"]
        self.assertFalse(any(k.startswith("MULTICA_") for k in env))
        self.assertEqual(env["HOME"], os.environ["HOME"])
        self.assertEqual(env["PATH"], os.environ["PATH"])
        self.assertEqual(run.call_args.args[0],
                         [sys.executable, "--profile", "local", "--workspace-id", WS,
                          "issue", "get", ISSUE, "--output", "json"])
        self.assertEqual(run.call_args.kwargs["timeout"], 30)

    def test_owner_check_uses_fixed_native_command(self):
        self.adapter.cli = self.adapter.native
        with patch("bootstrap.ralph_mcp.subprocess.run") as run:
            run.return_value.stdout = '{"id":"' + OWNER + '","private":"secret"}'
            self.assertIsNone(self.adapter.check_owner())
        self.assertEqual(run.call_args.args[0],
                         [sys.executable, "--profile", "local", "--workspace-id", WS,
                          "user", "profile", "get", "--output", "json"])

    def test_managed_or_token_context_refused_without_fallback(self):
        for variable in ("MULTICA_TASK_CONFIG_ROOT", "MULTICA_TOKEN"):
            with self.subTest(variable=variable):
                with patch.dict(os.environ, {variable: "secret"}):
                    with self.assertRaises(ValueError) as error:
                        mcp.Adapter(sys.executable, "local", WS, PROJECT, CTO, OWNER, self.tmp.name, True)
                    self.assertNotIn("secret", str(error.exception))
                    for invoke in (lambda: self.adapter.ask_cto(REQUEST, "q"),
                                   lambda: self.adapter.submit_work(REQUEST, "title", "body"),
                                   lambda: self.adapter.get_work(ISSUE)):
                        with self.assertRaises(ValueError):
                            invoke()
                    self.assertEqual(self.native.calls, [])
                    with patch("bootstrap.ralph_mcp.subprocess.run") as run:
                        with self.assertRaises(ValueError):
                            self.adapter.native("issue", "get", ISSUE)
                        run.assert_not_called()

    def test_empty_auth_overrides_are_not_managed_context(self):
        with patch.dict(os.environ, {"MULTICA_TASK_CONFIG_ROOT": "", "MULTICA_TOKEN": ""}):
            self.assertEqual(self.adapter.ask_cto(REQUEST, "q")["issue_id"], ISSUE)

    def test_tools_have_user_facing_descriptions(self):
        for method in (self.adapter.ask_cto, self.adapter.submit_work, self.adapter.get_work):
            self.assertTrue(method.__doc__)


if __name__ == "__main__":
    unittest.main()
