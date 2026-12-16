"""Offline tests for maintenance intake."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from bootstrap import pr_maintenance_poll as poll
from evals.test_pr_review_poll import (ASSIGNMENT, KEY, SCOPE, URL, GitHub as ReviewGitHub,
                                      Native as ReviewNative)


CONFIG = {"author_login": "author", "author_id": 11, "publisher_login": "publisher",
          "publisher_id": 42, "repositories": ["owner/repo"], "include_drafts": False,
          "publish": False}


class GitHub(ReviewGitHub):
    def __init__(self):
        super().__init__()
        self.pull["user"]["id"] = 11
        self.pull["mergeable"] = True
        self.checks = []
        self.statuses = []
        self.reviews = []
        self.comments = []
        self.threads = []
        self.suite_status = "completed"
        self.suite_overrides = {}
        self.suite_calls = []

    def __call__(self, endpoint, *, paginate=False, query=None, variables=None):
        if endpoint == "users/author":
            return {"login": "author", "id": 11}
        if endpoint == "graphql":
            if "reviewThreads" in query:
                return {"data": {"repository": {"pullRequest": {"reviewThreads": {
                    "nodes": deepcopy(self.threads),
                    "pageInfo": {"hasNextPage": False, "endCursor": None}}}}}}
            return {"data": {"node": {"comments": {
                "nodes": [], "pageInfo": {"hasNextPage": False, "endCursor": None}}}}}
        if endpoint.endswith("/check-runs"):
            return [{"total_count": len(self.checks), "check_runs": deepcopy(self.checks)}]
        if endpoint == "repos/owner/repo/check-suites/44":
            self.suite_calls.append(endpoint)
            return {"id": 44, "head_sha": self.pull["head"]["sha"], "status": self.suite_status,
                    **self.suite_overrides}
        if endpoint.endswith("/statuses"):
            return [deepcopy(self.statuses)]
        if endpoint.endswith("/reviews"):
            return [deepcopy(self.reviews)]
        if endpoint.endswith("/comments"):
            return [deepcopy(self.comments)]
        return super().__call__(endpoint, paginate=paginate, query=query)


class Native(ReviewNative):
    def __call__(self, *args, **kwargs):
        result = super().__call__(*args, **kwargs)
        if args[:2] == ("agent", "list"):
            result[0]["name"] = "PR Maintainer"
        elif args[:2] == ("agent", "get"):
            result["name"] = "PR Maintainer"
        return result


class MaintenanceTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.gh, self.native = GitHub(), Native()

    def scan(self, apply=True, state_dir=None, pr=None):
        return poll.scan(deepcopy(CONFIG), "ws", "rt", state_dir or self.temp.name,
                         self.gh, self.native, apply=apply, pr=pr)

    def test_advice_mention_does_not_own_pull_request(self):
        url = "https://github.com/owner/repo/pull/7"
        for owner_exists in (False, True):
            with self.subTest(owner_exists=owner_exists):
                self.native, self.gh = Native(), GitHub()
                self.gh.checks = [self.check()]
                if owner_exists:
                    self.assertEqual(self.scan()["created"], 1)
                self.native.issues.append({"id": "advice", "description": "CTO advice about " + url,
                                           "metadata": {}, "assignee_id": "cto"})
                result = self.scan()
                self.assertEqual(result["unchanged" if owner_exists else "created"], 1)
                self.assertEqual(len(self.native.writes), 1)

    def test_targeted_create_replay_scope_and_ownership(self):
        url = "https://github.com/owner/repo/pull/7"
        with poll.common.state_guard(self.temp.name):
            pass
        self.assertNotIn("issue", self.scan(pr=url))
        self.assertFalse(self.native.writes)
        self.gh.checks = [self.check()]
        result = self.scan(pr=url)
        self.assertEqual(result["issue"], {"id": "i1", "identifier": "RAL-1"})
        self.assertEqual(result["created"], 1)
        self.assertFalse(any(call[0] == "search/issues" for call in self.gh.calls))
        self.assertEqual(self.scan(pr=url)["unchanged"], 1)
        self.assertNotIn("issue", self.scan())
        self.assertEqual(len(self.native.writes), 1)
        self.native.issues[0]["assignee_id"] = "review-agent"
        self.assertNotIn("issue", self.scan(pr=url))
        self.native.issues[0]["assignee_id"] = "agent"
        self.gh.pull["user"]["id"] = 12
        self.assertNotIn("issue", self.scan(pr=url))
        self.gh.pull["user"]["id"] = 11
        self.native.issues[0]["identifier"] = ""
        self.assertNotIn("issue", self.scan(pr=url))
        self.native.issues[0]["identifier"] = "RAL-1"
        self.native.issues[0]["description"] = poll.common.block({
            "source": KEY, "url": url, "head": "head", "base": "base",
            "generation": 55, "scope": SCOPE})
        self.assertNotIn("issue", self.scan(pr=url))
        self.native.issues[0]["description"] = url
        self.native.issues[0]["metadata"] = {"source-key": KEY}
        self.assertNotIn("issue", self.scan(pr=url))
        self.assertEqual(len(self.native.writes), 1)

    def test_targeted_other_pending_intent_is_never_consumed(self):
        url = "https://github.com/owner/repo/pull/7"
        self.gh.comments = [self.comment()]
        self.scan()
        self.native.runs = [deepcopy(ASSIGNMENT)]
        self.gh.comments.append({**self.comment("New feedback"), "id": 51})
        self.native.fail_update = True
        with self.assertRaises(RuntimeError):
            self.scan()
        self.native.fail_update = False
        intent = Path(self.temp.name, "intent.json")
        before, writes = intent.read_bytes(), len(self.native.writes)
        with self.assertRaises(ValueError):
            self.scan(pr=url.replace("/7", "/8"))
        self.assertEqual(intent.read_bytes(), before)
        self.assertEqual(len(self.native.writes), writes)
        self.gh.pull["base"]["repo"]["id"] = 456
        with self.assertRaises(ValueError):
            self.scan(pr=url)
        self.assertEqual(intent.read_bytes(), before)
        self.assertEqual(len(self.native.writes), writes)
        self.gh.pull["base"]["repo"]["id"] = 123
        self.assertEqual(self.scan(False, pr=url)["issue"], {"id": "i1", "identifier": "RAL-1"})
        self.assertEqual(intent.read_bytes(), before)
        result = self.scan(pr=url)
        self.assertEqual(result["issue"], {"id": "i1", "identifier": "RAL-1"})
        self.assertEqual(result["updated"], 1)
        self.assertEqual(self.scan(pr=url)["unchanged"], 1)

    def test_targeted_recovery_requires_stable_provider_identity(self):
        url = "https://github.com/owner/repo/pull/7"
        self.gh.checks = [self.check()]
        self.native.commit_then_fail_create = True
        with self.assertRaises(RuntimeError):
            self.scan()
        self.native.commit_then_fail_create = False
        intent = Path(self.temp.name, "intent.json")
        before, writes = intent.read_bytes(), len(self.native.writes)
        for changes in ({"id": 456}, {"id": True}, {"full_name": "owner/other"}):
            with self.subTest(changes=changes):
                self.gh.pull["base"]["repo"].update(changes)
                calls = len(self.native.calls)
                with self.assertRaises(ValueError):
                    self.scan(pr=url)
                self.assertEqual(intent.read_bytes(), before)
                self.assertEqual(len(self.native.writes), writes)
                self.assertFalse(any(args[:2] == ("issue", "pull-requests")
                                     for args, _ in self.native.calls[calls:]))
                self.gh.pull["base"]["repo"] = {"id": 123, "full_name": "owner/repo"}
        self.gh.pull["state"] = "closed"
        self.scan(pr=url)
        self.assertFalse(intent.exists())
        self.assertEqual(len(self.native.writes), writes)

    def test_targeted_receipt_survives_repository_rename(self):
        self.gh.checks = [self.check()]
        self.scan()
        self.gh.pull["base"]["repo"]["full_name"] = "owner/renamed"
        self.gh.pull["html_url"] = "https://github.com/owner/renamed/pull/7"
        scope = {**CONFIG, "repositories": ["owner/renamed"]}
        gh = self.gh

        def renamed(endpoint, **kwargs):
            return gh(endpoint.replace("repos/owner/renamed/", "repos/owner/repo/"), **kwargs)

        result = poll.scan(scope, "ws", "rt", self.temp.name, renamed, self.native,
                           apply=True, pr=self.gh.pull["html_url"])
        self.assertEqual(result["issue"], {"id": "i1", "identifier": "RAL-1"})
        self.assertEqual(result["unchanged"], 1)
        self.assertEqual(len(self.native.writes), 1)

    def test_targeted_dispatched_recovery_requires_identity_not_eligibility(self):
        url = "https://github.com/owner/repo/pull/7"
        self.gh.comments = [self.comment()]
        self.scan()
        self.native.runs = [deepcopy(ASSIGNMENT)]
        self.gh.comments.append({**self.comment("New feedback"), "id": 51})
        self.native.commit_then_fail_rerun = True
        with self.assertRaises(RuntimeError):
            self.scan()
        intent = Path(self.temp.name, "intent.json")
        self.assertEqual(json.loads(intent.read_text())["phase"], "dispatching")
        before, writes = intent.read_bytes(), len(self.native.writes)
        self.gh.pull["base"]["repo"]["id"] = 456
        with self.assertRaises(ValueError):
            self.scan(pr=url)
        self.assertEqual(intent.read_bytes(), before)
        self.assertEqual(len(self.native.writes), writes)
        self.gh.pull["base"]["repo"]["id"] = 123
        self.gh.pull["state"] = "closed"
        self.scan(pr=url)
        self.assertFalse(intent.exists())
        self.assertEqual(len(self.native.writes), writes)

    def test_targeted_state_must_already_exist(self):
        url = "https://github.com/owner/repo/pull/7"
        missing = Path(self.temp.name, "missing")
        with self.assertRaises((ValueError, OSError)):
            self.scan(False, state_dir=missing, pr=url)
        self.assertFalse(missing.exists())
        with self.assertRaises((ValueError, OSError)):
            self.scan(False, pr=url)
        lock = Path(self.temp.name, "lock")
        self.assertFalse(lock.exists())
        lock.write_text("")
        lock.chmod(0o644)
        with self.assertRaises(ValueError):
            self.scan(False, pr=url)
        self.assertFalse(self.native.writes)

    def test_cli_forwards_target(self):
        url = "https://github.com/owner/repo/pull/7"
        config = Path(self.temp.name, "config.json")
        config.write_text(json.dumps(CONFIG))
        config.chmod(0o600)
        argv = ["poll", "--cli", "/cli", "--profile", "profile", "--workspace", "ws",
                "--runtime", "rt", "--config", str(config), "--state-dir", self.temp.name,
                "--pr", url, "--apply"]
        with patch.object(sys, "argv", argv), patch.object(poll, "scan", return_value={}) as scan, \
                redirect_stdout(StringIO()):
            self.assertEqual(poll.main(), 0)
        self.assertEqual(scan.call_args.kwargs, {"apply": True, "pr": url, "lock_wait": poll.common.LOCK_WAIT_SECONDS})

    def check(self, identifier=1, conclusion="failure", status="completed"):
        completed = (datetime(2026, 1, 1, tzinfo=timezone.utc)
                     + timedelta(seconds=identifier)).isoformat().replace("+00:00", "Z")
        return {"id": identifier, "name": "test", "app": {"id": 3}, "status": status,
                "conclusion": conclusion, "head_sha": self.gh.pull["head"]["sha"],
                "check_suite": {"id": 44},
                "started_at": "2025-12-31T23:59:00Z",
                "completed_at": completed if status == "completed" else None}

    def comment(self, body="Please investigate", updated="2026-01-01T00:00:00Z", login="reviewer"):
        return {"id": 50, "body": body, "updated_at": updated, "user": {"login": login}}

    def test_config_and_private_loader(self):
        poll.validate_config(CONFIG)
        for change in ({"author_id": True}, {"publisher_id": 0}, {"repositories": []},
                       {"repositories": ["owner/../repo"]}, {"include_drafts": 1},
                       {"publish": "false"}, {"extra": 1}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                poll.validate_config({**CONFIG, **change})
        path = Path(self.temp.name, "config")
        path.write_text(json.dumps(CONFIG))
        path.chmod(0o600)
        self.assertEqual(poll.load_config(path), CONFIG)
        path.chmod(0o644)
        with self.assertRaises(ValueError):
            poll.load_config(path)

    def test_search_and_scope_identity(self):
        self.gh.checks = [self.check()]
        self.scan(False)
        query = next(c[2] for c in self.gh.calls if c[0] == "search/issues")
        self.assertIn("author:author", query)
        self.assertIn("repo:owner/repo", query)
        self.assertNotIn("review-requested", query)
        for change in ({"user": {"login": "author", "id": 12}}, {"state": "closed"},
                       {"draft": True}, {"user": {"login": "other", "id": 11}}):
            with self.subTest(change=change):
                self.gh = GitHub()
                self.gh.pull.update(change)
                self.gh.checks = [self.check()]
                self.scan()
                self.assertFalse(self.native.writes)

    def test_organization_scope_searches_org_and_rejects_other_owners(self):
        scope = {**CONFIG, "repositories": ["Owner/*"]}
        poll.validate_config(scope)
        for entry in ("*/repo", "*", "owner/*/x", "owner/**"):
            with self.subTest(entry=entry), self.assertRaises(ValueError):
                poll.validate_config({**CONFIG, "repositories": [entry]})
        self.assertEqual(poll.candidates(self.gh, scope), [("owner/repo", 7)])
        query = next(c[2] for c in self.gh.calls if c[0] == "search/issues")
        self.assertIn("org:Owner", query)
        self.assertNotIn("repo:", query)
        self.gh.pull["user"]["id"] = 11
        self.assertIsNotNone(poll.fresh(self.gh, scope, "owner/repo", 7))
        self.gh.search[0]["items"][0]["repository_url"] = "https://api.github.com/repos/stranger/repo"
        with self.assertRaises(ValueError):
            poll.candidates(self.gh, scope)

    def test_incomplete_search_fails_closed(self):
        for change in ({"incomplete_results": True}, {"total_count": 1001}, {"total_count": 2}):
            self.gh = GitHub()
            self.gh.search[0].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.scan()
            self.assertFalse(self.native.writes)

    def test_all_search_pages_and_author_resolution(self):
        page = deepcopy(self.gh.search[0])
        page["total_count"] = 2
        next_page = deepcopy(page)
        next_page["items"][0].update(id=10, number=8)
        self.gh.search = [page, next_page]
        self.assertEqual(poll.candidates(self.gh, CONFIG), [("owner/repo", 7), ("owner/repo", 8)])
        original = self.gh

        def wrong_author(endpoint, **kwargs):
            if endpoint == "users/author":
                return {"login": "author", "id": 12}
            return original(endpoint, **kwargs)

        self.gh = wrong_author
        with self.assertRaises(ValueError):
            self.scan()
        self.assertFalse(self.native.writes)

    def test_latest_checks_and_conflict(self):
        for conclusion in ("cancelled", "stale", None):
            self.gh = GitHub()
            self.gh.checks = [self.check(1), self.check(2, conclusion)]
            self.scan()
            self.assertFalse(self.native.writes)
        self.gh = GitHub()
        self.gh.pull["mergeable"] = None
        self.scan()
        self.assertFalse(self.native.writes)
        self.gh.pull["mergeable"] = False
        self.scan()
        self.assertEqual(len(self.native.writes), 1)

    def test_mergeable_flipping_between_snapshot_reads_is_unknown_not_a_changed_pull(self):
        class Flapping(GitHub):
            reads, head = 0, None

            def __call__(self, endpoint, **kwargs):
                out = super().__call__(endpoint, **kwargs)
                if endpoint == "repos/owner/repo/pulls/7":
                    self.reads += 1
                    out["mergeable"] = (True, None)[self.reads % 2 == 0]
                    if self.head and self.reads % 2 == 0:
                        out["head"]["sha"] = self.head
                return out

        for first in (True, None):
            with self.subTest(first=first):
                gh = Flapping()
                gh.reads = 0 if first else 1
                snap = poll.snapshot(gh, deepcopy(CONFIG), "owner/repo", 7)
                self.assertIsNone(snap["mergeable"])
                self.assertTrue(snap["signals"]["mergeability_unknown"])
                self.assertEqual(snap["signals"]["conflict"], [])
        gh = Flapping()
        gh.head = "moved"
        with self.assertRaisesRegex(ValueError, "pull changed during snapshot"):
            poll.snapshot(gh, deepcopy(CONFIG), "owner/repo", 7)

    def test_latest_check_is_by_completion_not_id(self):
        older = self.check(99, "failure")
        newer = self.check(1, "success")
        older["completed_at"] = "2026-01-01T00:01:00Z"
        newer["completed_at"] = "2026-01-01T00:02:00Z"
        self.gh.checks = [older, newer]
        self.assertEqual(poll.check_evidence(self.gh, "owner/repo", "head"), ([], 0))
        older["conclusion"], newer["conclusion"] = "success", "failure"
        self.assertEqual(len(poll.check_evidence(self.gh, "owner/repo", "head")[0]), 1)
        newer["status"], newer["completed_at"] = "in_progress", None
        older["conclusion"] = "failure"
        self.assertEqual(poll.check_evidence(self.gh, "owner/repo", "head"), ([], 1))
        newer["status"], newer["completed_at"] = "completed", older["completed_at"]
        self.assertEqual(poll.check_evidence(self.gh, "owner/repo", "head"), ([], 1))
        newer["completed_at"] = None
        self.assertEqual(poll.check_evidence(self.gh, "owner/repo", "head"), ([], 1))
        newer["completed_at"] = "2026-01-01T00:02:00Z"
        newer["started_at"] = "2026-01-01T00:03:00Z"
        self.assertEqual(poll.check_evidence(self.gh, "owner/repo", "head"), ([], 1))

    def test_status_context_uses_first_not_largest_id(self):
        self.gh.statuses = [{"id": 1, "context": "build", "state": "success"},
                            {"id": 999, "context": "build", "state": "failure"}]
        self.assertEqual(poll.check_evidence(self.gh, "owner/repo", "head"), ([], 0))
        self.gh.statuses[0]["state"] = "failure"
        self.gh.statuses[1]["state"] = "success"
        self.assertEqual(len(poll.check_evidence(self.gh, "owner/repo", "head")[0]), 1)

    def test_pending_suite_defers_failed_run_and_caches_lookup(self):
        self.gh.checks = [self.check(), dict(self.check(2), name="other")]
        for status in ("queued", "in_progress", "waiting", None, "unknown"):
            self.gh.suite_calls = []
            self.gh.suite_status = status
            self.assertEqual(poll.check_evidence(self.gh, "owner/repo", "head"), ([], 2))
            self.assertEqual(len(self.gh.suite_calls), 1)
        self.scan()
        self.assertFalse(self.native.writes)
        self.gh.suite_status = "completed"
        self.assertEqual(len(poll.check_evidence(self.gh, "owner/repo", "head")[0]), 2)
        for override in ({"id": 45}, {"id": True}, {"head_sha": "other"}):
            self.gh.suite_overrides = override
            with self.assertRaises(ValueError):
                poll.check_evidence(self.gh, "owner/repo", "head")

    def test_missing_suite_defers_only_check_not_status(self):
        self.gh.checks = [self.check()]
        self.gh.checks[0]["check_suite"] = None
        self.gh.statuses = [{"id": 7, "context": "status", "state": "failure"}]
        failed, pending = poll.check_evidence(self.gh, "owner/repo", "head")
        self.assertEqual((len(failed), pending), (1, 1))
        self.assertFalse(self.gh.suite_calls)

    def test_null_review_and_thread_authors_do_not_block_other_evidence(self):
        self.gh.checks = [self.check()]
        self.gh.reviews = [
            {"id": 1, "state": "CHANGES_REQUESTED", "body": "Please fix this",
             "submitted_at": "2026-01-01T01:00:00Z", "user": None},
            {"id": 2, "state": "APPROVED", "body": "",
             "submitted_at": "2026-01-01T02:00:00Z", "user": None}]
        self.gh.comments = [self.comment()]
        self.gh.threads = [{"id": "thread", "isResolved": False, "isOutdated": False}]
        original = self.gh

        def github(endpoint, **kwargs):
            if endpoint == "graphql" and "reviewThreads" not in kwargs["query"]:
                return {"data": {"node": {"comments": {
                    "nodes": [{"id": "comment", "body": "Consider this", "author": None,
                               "updatedAt": "2026-01-01T00:00:00Z"}],
                    "pageInfo": {"hasNextPage": False, "endCursor": None}}}}}
            return original(endpoint, **kwargs)

        self.gh = github
        self.scan()
        marker = poll.managed(self.native.issues[0]["description"])
        self.assertEqual(len(marker["signals"]["ci"]), 1)
        self.assertEqual({(ref["kind"], ref["id"]) for ref in marker["feedback_refs"]},
                         {("review", 1), ("thread", "comment"), ("issue", 50)})
        self.assertEqual({ref["kind"] for ref in marker["feedback_refs"] if ref["unattributed"]},
                         {"review", "thread"})
        original.reviews[0]["user"] = {}
        with self.assertRaises(ValueError):
            poll.feedback_evidence(github, CONFIG, "owner/repo", 7)

    def test_rename_changes_marker_without_leaving_stale_url_in_brief(self):
        self.gh.comments = [self.comment()]
        self.scan()
        old = self.native.issues[0]["description"]
        data = poll.managed(old)
        data["url"] = "https://github.com/owner/newrepo/pull/7"
        data["scope"]["repositories"] = ["owner/newrepo"]
        updated = poll.MARKER.sub(lambda _: poll.block(data), old, count=1)
        self.assertEqual(poll.managed(updated)["url"], data["url"])
        self.assertNotIn("https://github.com/owner/repo/pull/7", updated.split("-->", 1)[1])
        self.assertIn("current managed JSON", updated.split("-->", 1)[1])

    def test_completion_brief_says_done_not_in_review_for_no_action_and_published_work(self):
        brief = poll.COMPLETION_BRIEF
        self.assertIn("verified no-action result", brief)
        self.assertIn("Done, never In Review", brief)
        self.assertIn("publication", brief)
        self.gh.comments = [self.comment()]
        self.scan()
        self.assertIn("Done, never In Review", self.native.issues[0]["description"])

    def test_worker_brief_hands_non_code_blockers_to_the_correspondence_agent(self):
        self.gh.comments = [self.comment()]
        self.scan()
        brief = self.native.issues[0]["description"]
        for phrase in ("Notify owner", "Correspondence Agent", "not code", "do not message anyone yourself"):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, brief)

    def test_worker_brief_resumes_ci_without_reassessing_feedback(self):
        self.gh.comments = [self.comment()]
        self.scan()
        brief = self.native.issues[0]["description"].split("-->", 1)[1]
        for phrase in ("previous native issue assessment receipts", "already assessed tokens",
                       "including no-action", "persist and verify", "before yielding",
                       "resume only the saved CI continuation", "verified post-repair remote head",
                       "unexpected remote head", "do not repeat"):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, brief)

    def test_feedback_delta_identifies_only_new_or_edited_items(self):
        self.gh.comments = [self.comment("First feedback")]
        self.scan()
        initial = poll.managed(self.native.issues[0]["description"])
        self.assertEqual(initial["feedback_refs"][0]["id"], 50)
        self.assertEqual(initial["feedback_refs"][0]["kind"], "issue")
        self.assertEqual(initial["feedback_refs"][0]["updated_at"], self.gh.comments[0]["updated_at"])
        self.assertEqual(initial["delta"], initial["signals"]["feedback"])
        self.native.runs = [deepcopy(ASSIGNMENT)]
        self.gh.pull["head"]["sha"] = "newhead"
        self.scan()
        self.assertEqual(len(self.native.writes), 1)
        self.gh.comments.append({**self.comment("Second feedback"), "id": 51})
        self.scan()
        second = poll.managed(self.native.issues[0]["description"])
        self.assertEqual([ref["id"] for ref in second["feedback_refs"]], [51])
        self.assertEqual(len(second["delta"]), 1)
        self.assertEqual(set(second["admitted"]), set(initial["admitted"]) | set(second["delta"]))
        self.assertNotIn("Second feedback", self.native.issues[0]["description"])
        self.assertIn("triage only", self.native.issues[0]["description"].lower())
        self.assertEqual(self.native.issues[0]["description"].count("issue status Done and read it back"), 1)
        self.native.runs[0]["status"] = "completed"
        self.gh.comments[0]["body"] = "First feedback edited"
        self.scan()
        edited = poll.managed(self.native.issues[0]["description"])
        self.assertEqual([ref["id"] for ref in edited["feedback_refs"]], [50])
        self.assertEqual(len(edited["delta"]), 1)

    def test_legacy_maintenance_update_carries_completion_instructions(self):
        self.gh.comments = [self.comment()]
        self.scan()
        self.native.runs = [deepcopy(ASSIGNMENT)]
        issue = self.native.issues[0]
        notes = "\n\nOperator notes\n\nDo not claim Done or approval from process success."
        issue["description"] = poll.block(poll.managed(issue["description"])) + notes
        self.gh.comments.append({**self.comment("New feedback"), "id": 51})
        self.assertEqual(self.scan()["updated"], 1)
        self.assertIn(notes, issue["description"])
        self.assertIn("issue status Done and read it back", issue["description"])
        self.assertIn("still assigned", issue["description"])
        self.assertEqual([ref["id"] for ref in poll.managed(issue["description"])["feedback_refs"]], [51])
        self.assertEqual(self.native.writes[-1][0][:2], ("issue", "rerun-task"))

    def test_done_maintenance_dispatches_new_delta_once_without_status_write(self):
        self.gh.comments = [self.comment()]
        self.scan()
        self.native.runs = [deepcopy(ASSIGNMENT)]
        self.native.issues[0]["status"] = "done"
        self.assertEqual(self.scan()["unchanged"], 1)
        self.assertEqual(self.native.issues[0]["status"], "done")
        self.assertEqual(len(self.native.writes), 1)
        self.gh.comments.append({**self.comment("New feedback"), "id": 51})
        self.assertEqual(self.scan()["updated"], 1)
        self.assertEqual(len(self.native.issues), 1)
        update, rerun = self.native.writes[-2:]
        self.assertIn("--no-start", update[0])
        self.assertNotIn("--status", update[0])
        self.assertIn("--fresh", rerun[0])
        self.assertEqual(self.native.issues[0]["status"], "done")
        self.assertEqual(self.scan()["unchanged"], 1)
        self.assertEqual(len(self.native.writes), 3)

    def test_done_maintenance_does_not_overwrite_cancellation_after_final_read(self):
        self.gh.comments = [self.comment()]
        self.scan()
        self.native.runs = [deepcopy(ASSIGNMENT)]
        self.native.issues[0]["status"] = "done"
        self.gh.comments.append({**self.comment("New feedback"), "id": 51})
        native = self.native
        reads = 0

        def cancelled(*args, **kwargs):
            nonlocal reads
            if args[:2] == ("issue", "get"):
                reads += 1
                if reads == 2:
                    native.issues[0]["status"] = "cancelled"
            return native(*args, **kwargs)

        self.native = cancelled
        self.assertEqual(self.scan()["deferred"], 1)
        self.assertEqual(self.scan()["deferred"], 1)
        self.assertEqual(native.issues[0]["status"], "cancelled")
        self.assertEqual(len(native.writes), 1)

    def test_maintenance_status_change_before_update_defers(self):
        self.gh.comments = [self.comment()]
        self.scan()
        self.native.runs = [deepcopy(ASSIGNMENT)]
        self.native.issues[0]["status"] = "in_review"
        self.gh.comments.append({**self.comment("New feedback"), "id": 51})
        native = self.native
        reads = 0

        def changed(*args, **kwargs):
            nonlocal reads
            if args[:2] == ("issue", "get"):
                reads += 1
                if reads == 2:
                    native.issues[0]["status"] = "in_progress"
            return native(*args, **kwargs)

        self.native = changed
        self.assertEqual(self.scan()["deferred"], 1)
        self.assertEqual(len(native.writes), 1)

    def test_maintenance_status_change_during_update_requires_reconciliation(self):
        self.gh.comments = [self.comment()]
        self.scan()
        self.native.runs = [deepcopy(ASSIGNMENT)]
        self.native.issues[0]["status"] = "in_review"
        self.gh.comments.append({**self.comment("New feedback"), "id": 51})
        native = self.native

        def changed(*args, **kwargs):
            if args[:2] == ("issue", "update"):
                native.issues[0]["status"] = "done"
            return native(*args, **kwargs)

        self.native = changed
        with self.assertRaisesRegex(ValueError, "reconciliation"):
            self.scan()
        self.assertEqual([args[:2] for args, _ in native.writes],
                         [("issue", "create"), ("issue", "update")])
        intent = Path(self.temp.name, "intent.json")
        self.assertEqual(json.loads(intent.read_text())["phase"], "prepared")
        self.assertEqual(self.scan()["updated"], 1)
        self.assertFalse(intent.exists())
        self.assertEqual(len(native.writes), 3)

    def test_maintenance_cancelled_during_update_keeps_prepared_intent(self):
        self.gh.comments = [self.comment()]
        self.scan()
        self.native.runs = [deepcopy(ASSIGNMENT)]
        self.gh.comments.append({**self.comment("New feedback"), "id": 51})
        native = self.native

        def cancelled(*args, **kwargs):
            if args[:2] == ("issue", "update"):
                native.issues[0]["status"] = "cancelled"
            return native(*args, **kwargs)

        self.native = cancelled
        with self.assertRaises(ValueError):
            self.scan()
        intent = Path(self.temp.name, "intent.json")
        self.assertEqual(json.loads(intent.read_text())["phase"], "prepared")
        with self.assertRaises(ValueError):
            self.scan()
        self.assertTrue(intent.exists())
        self.assertEqual(len(native.writes), 2)

    def test_prepared_maintenance_status_change_on_final_read_is_not_dispatched(self):
        self.gh.comments = [self.comment()]
        self.scan()
        self.native.runs = [deepcopy(ASSIGNMENT)]
        self.gh.comments.append({**self.comment("New feedback"), "id": 51})
        self.native.fail_update = True
        with self.assertRaises(RuntimeError):
            self.scan()
        native = self.native
        native.fail_update = False
        reads = 0

        def changed(*args, **kwargs):
            nonlocal reads
            if args[:2] == ("issue", "get"):
                reads += 1
                if reads == 2:
                    native.issues[0]["status"] = "cancelled"
            return native(*args, **kwargs)

        self.native = changed
        with self.assertRaises(ValueError):
            self.scan()
        self.assertTrue(Path(self.temp.name, "intent.json").exists())
        self.assertEqual(len(native.writes), 2)

    def test_prepared_maintenance_requires_briefs_on_final_read(self):
        for brief in (poll.common.STARTUP_BRIEF, poll.COMPLETION_BRIEF):
            with self.subTest(brief=brief), tempfile.TemporaryDirectory() as directory:
                self.native, self.gh = Native(), GitHub()
                self.gh.comments = [self.comment()]
                self.scan(state_dir=directory)
                self.native.runs = [deepcopy(ASSIGNMENT)]
                self.gh.comments.append({**self.comment("New feedback"), "id": 51})
                self.native.fail_update = True
                with self.assertRaises(RuntimeError):
                    self.scan(state_dir=directory)
                native = self.native
                native.fail_update = False
                intent = Path(directory, "intent.json")
                before = intent.read_bytes()
                marker = poll.managed(native.issues[0]["description"])
                reads = 0

                def changed(*args, **kwargs):
                    nonlocal reads
                    if args[:2] == ("issue", "get"):
                        reads += 1
                        if reads == 2:
                            native.issues[0]["description"] = native.issues[0]["description"].replace(brief, "")
                    return native(*args, **kwargs)

                self.native = changed
                with self.assertRaises(ValueError):
                    self.scan(state_dir=directory)
                self.assertEqual(poll.managed(native.issues[0]["description"]), marker)
                self.assertEqual(intent.read_bytes(), before)
                self.assertEqual(len(native.writes), 2)

    def test_maintenance_final_read_after_provider_refresh_blocks_changes(self):
        for change in ("cancelled", "owner", "description", "revision"):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as directory:
                self.native, self.gh = Native(), GitHub()
                self.gh.comments = [self.comment()]
                self.scan(state_dir=directory)
                self.native.runs = [deepcopy(ASSIGNMENT)]
                self.native.issues[0]["status"] = "done"
                self.gh.comments.append({**self.comment("New feedback"), "id": 51})
                native, github = self.native, self.gh
                mutated = False

                def changed(endpoint, **kwargs):
                    nonlocal mutated
                    result = github(endpoint, **kwargs)
                    if (not mutated and endpoint.endswith("/comments")
                            and native.writes[-1][0][:2] == ("issue", "update")):
                        mutated = True
                        issue = native.issues[0]
                        if change == "cancelled":
                            issue["status"] = "cancelled"
                        elif change == "owner":
                            issue["assignee_id"] = "other"
                        elif change == "description":
                            issue["description"] += "\nchanged"
                        else:
                            issue["description_revision"] += 1
                    return result

                self.gh = changed
                with self.assertRaises(ValueError):
                    self.scan(state_dir=directory)
                self.assertTrue(mutated)
                intent = Path(directory, "intent.json")
                self.assertEqual(json.loads(intent.read_text())["phase"], "prepared")
                self.assertEqual(len(native.writes), 2)

    def test_managed_rejects_inconsistent_delta_references(self):
        self.gh.comments = [self.comment()]
        self.scan()
        original = poll.managed(self.native.issues[0]["description"])
        variants = []
        missing = deepcopy(original)
        missing["feedback_refs"] = []
        variants.append(missing)
        wrong = deepcopy(original)
        wrong["feedback_refs"][0]["id"] = True
        variants.append(wrong)
        unadmitted = deepcopy(original)
        unadmitted["delta"] = ["feedback-" + "0" * 64]
        variants.append(unadmitted)
        raw = deepcopy(original)
        raw["feedback_refs"][0]["body"] = "untrusted"
        variants.append(raw)
        for value in variants:
            with self.subTest(value=value), self.assertRaises(ValueError):
                poll.managed(poll.block(value))

    def test_approval_note_is_feedback_but_plain_approval_is_not(self):
        self.gh.reviews = [{"id": 9, "state": "APPROVED", "body": "Approved",
                            "submitted_at": "2026-01-01T02:00:00Z",
                            "user": {"login": "reviewer"}}]
        self.assertFalse(poll.feedback_evidence(self.gh, CONFIG, "owner/repo", 7))
        self.gh.reviews[0]["body"] = "Approved, but please fix cleanup"
        refs = poll.feedback_evidence(self.gh, CONFIG, "owner/repo", 7)
        self.assertEqual([(ref["kind"], ref["id"]) for ref in refs], [("review", 9)])

    def test_feedback_versions_not_replayed_on_head_change(self):
        self.gh.comments = [self.comment()]
        self.scan()
        self.assertNotIn("Please investigate", self.native.issues[0]["description"])
        self.native.runs = [deepcopy(ASSIGNMENT)]
        self.gh.pull["head"]["sha"] = "newhead"
        self.scan()
        self.assertEqual(len(self.native.writes), 1)
        self.gh.comments[0]["body"] = "Please investigate this too"
        self.scan()
        self.assertEqual(len(self.native.writes), 3)
        self.assertIn("--no-start", self.native.writes[1][0])
        self.assertIn("--fresh", self.native.writes[2][0])

    def test_acknowledgements_and_self_are_not_work(self):
        self.gh.comments = [self.comment("LGTM"), self.comment("Thanks", login="author"),
                            self.comment("Request", login="publisher")]
        self.scan()
        self.assertFalse(self.native.writes)

    def test_worker_brief_allows_bounded_ci_continuation(self):
        self.gh.comments = [self.comment()]
        self.scan()
        brief = self.native.issues[0]["description"].split("-->", 1)[1]
        for phrase in ("bounded native time-based wakeup", "15 minutes",
                       "actual task execution allowance", "preserve unrelated saved waits",
                       "Read the current head and checks before and after registration",
                       "required checks", "disposition optional failures",
                       "pending or unknown checks", "unbounded recurring schedules",
                       "other PR jobs", "publish=false", "do not push", "Never merge",
                       "never rebase or force-push", "restart Paperclip", "delete data",
                       "write native issue status Done", "read it back",
                       "no-action", "unresolved repair", "independent PR review",
                       "cancelled", "still assigned", "before provider writes"):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, brief)
        self.assertNotIn("wakeups, helpers", brief)

    def test_status_attempts_and_pending_evidence(self):
        self.gh.statuses = [{"id": 2, "context": "build", "state": "pending"},
                            {"id": 1, "context": "build", "state": "failure"}]
        self.gh.pull["mergeable"] = False
        self.scan()
        marker = poll.managed(self.native.issues[0]["description"])
        self.assertFalse(marker["signals"]["ci"])
        self.assertEqual(marker["signals"]["pending"], 1)
        self.assertEqual(len(marker["signals"]["conflict"]), 1)

    def test_check_and_status_latest_definitive_failure(self):
        self.gh.checks = [self.check(1, "success"), self.check(2, "failure")]
        self.gh.statuses = [{"id": 3, "context": "build", "state": "error"}]
        self.scan()
        signals = poll.managed(self.native.issues[0]["description"])["signals"]
        self.assertEqual(len(signals["ci"]), 2)
        self.assertNotIn("Please investigate", self.native.writes[0][1])

    def test_ci_tokens_ignore_cosmetic_changes_but_track_attempts(self):
        self.gh.checks = [{**self.check(), "started_at": "2026-01-01T00:00:00Z",
                           "completed_at": "2026-01-01T00:01:00Z",
                           "output": {"summary": "original"}, "app": {"id": 3, "name": "old"}}]
        self.gh.statuses = [{"id": 5, "context": "build", "state": "failure",
                             "description": "old", "target_url": "https://example.test/old"}]
        first, _ = poll.check_evidence(self.gh, "owner/repo", "head")
        self.scan()
        self.native.runs = [deepcopy(ASSIGNMENT)]
        self.gh.checks[0]["output"] = {"summary": "changed"}
        self.gh.checks[0]["app"]["name"] = "renamed"
        self.gh.statuses[0]["description"] = "changed"
        self.gh.statuses[0]["target_url"] = "https://example.test/new"
        self.assertEqual(poll.check_evidence(self.gh, "owner/repo", "head")[0], first)
        self.scan()
        self.assertEqual(len(self.native.writes), 1)
        for field, value in (("id", 2), ("started_at", "2026-01-01T00:00:30Z"),
                             ("completed_at", "2026-01-01T00:03:00Z")):
            original = self.gh.checks[0][field]
            self.gh.checks[0][field] = value
            self.assertNotEqual(poll.check_evidence(self.gh, "owner/repo", "head")[0], first)
            self.gh.checks[0][field] = original
        self.gh.statuses[0]["id"] = 6
        self.assertNotEqual(poll.check_evidence(self.gh, "owner/repo", "head")[0], first)
        self.scan()
        self.assertEqual(len(self.native.writes), 3)

    def test_later_approval_supersedes_only_same_reviewers_changes_summary(self):
        old = {"id": 1, "state": "CHANGES_REQUESTED", "body": "Please fix this",
               "submitted_at": "2026-01-01T01:00:00Z", "user": {"login": "Reviewer"}}
        approval = {"id": 2, "state": "APPROVED", "body": "LGTM",
                    "submitted_at": "2026-01-01T02:00:00Z", "user": {"login": "reviewer"}}
        self.gh.reviews = [approval, old]
        self.scan()
        self.assertFalse(self.native.writes)
        self.gh.comments = [self.comment()]
        self.scan()
        self.assertEqual(len(self.native.writes), 1)
        self.gh.comments = []
        approval["user"]["login"] = "other"
        self.assertEqual(len(poll.feedback_evidence(self.gh, CONFIG, "owner/repo", 7)), 1)
        approval["user"]["login"] = "reviewer"
        approval["submitted_at"] = "2026-01-01T00:00:00Z"
        self.assertEqual(len(poll.feedback_evidence(self.gh, CONFIG, "owner/repo", 7)), 1)

    def test_approval_does_not_hide_unresolved_thread_or_comment(self):
        self.gh.reviews = [
            {"id": 1, "state": "CHANGES_REQUESTED", "body": "Please fix this",
             "submitted_at": "2026-01-01T01:00:00Z", "user": {"login": "reviewer"}},
            {"id": 2, "state": "APPROVED", "body": "",
             "submitted_at": "2026-01-01T02:00:00Z", "user": {"login": "reviewer"}}]
        self.gh.comments = [self.comment()]
        self.gh.threads = [{"id": "thread", "isResolved": False, "isOutdated": False}]
        original = self.gh

        def github(endpoint, **kwargs):
            if endpoint == "graphql" and "reviewThreads" not in kwargs["query"]:
                return {"data": {"node": {"comments": {
                    "nodes": [{"id": "comment", "body": "Please investigate",
                               "updatedAt": "2026-01-01T00:00:00Z",
                               "author": {"login": "reviewer"}}],
                    "pageInfo": {"hasNextPage": False, "endCursor": None}}}}}
            return original(endpoint, **kwargs)

        self.assertEqual(len(poll.feedback_evidence(github, CONFIG, "owner/repo", 7)), 2)
        self.gh.reviews[1]["submitted_at"] = "invalid"
        with self.assertRaises(ValueError):
            poll.feedback_evidence(github, CONFIG, "owner/repo", 7)

    def test_changed_head_during_snapshot_stops_before_write(self):
        original = self.gh
        calls = []

        def moving(endpoint, **kwargs):
            result = original(endpoint, **kwargs)
            if endpoint == "repos/owner/repo/pulls/7":
                calls.append(1)
                if len(calls) == 2:
                    result["head"]["sha"] = "newhead"
            return result

        original.checks = [self.check()]
        self.gh = moving
        with self.assertRaises(ValueError):
            self.scan()
        self.assertFalse(self.native.writes)

    def test_check_pages_must_be_complete_before_any_write(self):
        original = self.gh
        check = self.check()

        def incomplete(endpoint, **kwargs):
            if endpoint.endswith("/check-runs"):
                return [{"total_count": 2, "check_runs": [check]}]
            return original(endpoint, **kwargs)

        self.gh = incomplete
        with self.assertRaises(ValueError):
            self.scan()
        self.assertFalse(self.native.writes)

    def test_check_and_status_pages_are_all_considered(self):
        first = [dict(self.check(i, "success"), name="test" + str(i)) for i in range(1, 101)]
        last = dict(self.check(101, "failure"), name="last")

        def paged(endpoint, **kwargs):
            if endpoint.endswith("/check-runs"):
                return [{"total_count": 101, "check_runs": first},
                        {"total_count": 101, "check_runs": [last]}]
            if endpoint.endswith("/statuses"):
                return [[{"id": 2, "context": "status", "state": "pending"}],
                        [{"id": 1, "context": "status", "state": "failure"}]]
            if endpoint == "repos/owner/repo/check-suites/44":
                return {"id": 44, "head_sha": "head", "status": "completed"}
            raise AssertionError(endpoint)

        failed, pending = poll.check_evidence(paged, "owner/repo", "head")
        self.assertEqual(len(failed), 1)
        self.assertEqual(pending, 1)

    def test_nested_thread_pages_and_resolved_filter(self):
        original = self.gh
        original.threads = [{"id": "resolved", "isResolved": True, "isOutdated": False},
                            {"id": "open", "isResolved": False, "isOutdated": True}]
        calls = []

        def paged(endpoint, **kwargs):
            if endpoint == "graphql" and "reviewThreads" not in kwargs["query"]:
                variables = kwargs["variables"]
                calls.append((variables["id"], variables["cursor"]))
                first = variables["cursor"] is None
                return {"data": {"node": {"comments": {
                    "nodes": [{"id": variables["id"] + ("1" if first else "2"),
                               "body": "Please investigate", "updatedAt": "2026-01-01T00:00:00Z",
                               "author": {"login": "reviewer"}}],
                    "pageInfo": {"hasNextPage": first, "endCursor": "next" if first else None}}}}}
            return original(endpoint, **kwargs)

        self.gh = paged
        self.scan()
        marker = poll.managed(self.native.issues[0]["description"])
        signals = marker["signals"]
        self.assertEqual(len(signals["feedback"]), 2)
        self.assertEqual({r["thread_id"] for r in marker["feedback_refs"]}, {"open"})
        self.assertEqual({r["id"] for r in marker["feedback_refs"]}, {"open1", "open2"})
        self.assertIn(("open", "next"), calls)
        self.assertIn(("resolved", "next"), calls)

    def test_graphql_repeated_cursor_fails_closed(self):
        original = self.gh

        def broken(endpoint, **kwargs):
            if endpoint == "graphql" and "reviewThreads" in kwargs["query"]:
                return {"data": {"repository": {"pullRequest": {"reviewThreads": {
                    "nodes": [{"id": "t", "isResolved": False, "isOutdated": False}],
                    "pageInfo": {"hasNextPage": True, "endCursor": "same"}}}}}}
            return original(endpoint, **kwargs)

        self.gh = broken
        with self.assertRaises(ValueError):
            self.scan()
        self.assertFalse(self.native.writes)

    def test_thread_connection_reads_all_pages(self):
        def paged(endpoint, **kwargs):
            cursor = kwargs["variables"]["cursor"]
            return {"data": {"connection": {"nodes": [{"id": cursor or "first"}],
                    "pageInfo": {"hasNextPage": cursor is None,
                                 "endCursor": "second" if cursor is None else None}}}}

        nodes = poll.connection(paged, "query", {}, lambda data: data["connection"])
        self.assertEqual([node["id"] for node in nodes], ["first", "second"])

    def test_foreign_owner_and_wakeup_defer(self):
        self.gh.comments = [self.comment()]
        self.native.issues = [{"id": "i1", "workspace_id": "ws", "project_id": "project",
                               "description": "", "metadata": {}}]
        self.native.links["i1"] = [{"url": self.gh.pull["html_url"]}]
        self.assertEqual(self.scan()["deferred"], 1)
        self.assertFalse(self.native.writes)
        self.native = Native()
        self.scan()
        self.native.runs = [deepcopy(ASSIGNMENT)]
        self.native.wakeups = [{"id": "wake"}]
        self.gh.comments[0]["body"] = "New feedback"
        self.assertEqual(self.scan()["deferred"], 1)
        self.assertEqual(len(self.native.writes), 1)

    def test_managed_schema_rejects_forged_signal_types(self):
        self.gh.comments = [self.comment()]
        self.scan()
        data = poll.managed(self.native.issues[0]["description"])
        data["signals"]["ci"] = data["signals"]["feedback"]
        self.native.issues[0]["description"] = poll.block(data)
        with self.assertRaises(ValueError):
            self.scan()
        self.assertEqual(len(self.native.writes), 1)

    def test_uncertain_create_invisible_and_unknown_update_do_not_retry(self):
        self.gh.comments = [self.comment()]
        self.native.uncertain = True
        with self.assertRaises(RuntimeError):
            self.scan()
        with self.assertRaises(ValueError):
            self.scan()
        self.assertEqual(len(self.native.writes), 1)

    def test_prepared_update_resumes_once_and_preview_preserves_intent(self):
        self.gh.comments = [self.comment("private-feedback-sentinel")]
        self.scan()
        self.native.runs = [deepcopy(ASSIGNMENT), {
            "id": "other-run", "status": "completed",
            "result": {"body": "private-run-sentinel", "state": "ok"}}]
        self.native.issues[0]["status"] = "done"
        self.gh.comments.append({**self.comment("New feedback"), "id": 51})
        self.native.fail_update = True
        with self.assertRaises(RuntimeError):
            self.scan()
        self.native.fail_update = False
        intent = Path(self.temp.name, "intent.json")
        before = intent.read_bytes()
        self.assertNotIn(b"private-run-sentinel", before)
        self.assertNotIn(b"private-feedback-sentinel", before)
        self.native.runs[1]["result"]["body"] = "changed"
        with self.assertRaises(ValueError):
            self.scan()
        self.assertEqual(intent.read_bytes(), before)
        self.native.runs[1]["result"] = {"state": "ok", "body": "private-run-sentinel"}
        self.scan(False)
        self.assertEqual(intent.read_bytes(), before)
        self.assertEqual(len(self.native.writes), 2)
        self.assertEqual(self.scan()["updated"], 1)
        self.assertFalse(intent.exists())
        self.assertEqual(self.scan()["unchanged"], 1)
        self.assertEqual(len(self.native.writes), 3)

    def test_prepared_update_ambiguous_state_stays_protected(self):
        for variant in ("cancelled", "owner", "issue_id", "history", "lineage",
                        "wakeup", "active", "evidence", "marker", "legacy", "snapshot",
                        "missing_history", "not_found"):
            with self.subTest(variant=variant), tempfile.TemporaryDirectory() as directory:
                self.native, self.gh = Native(), GitHub()
                self.gh.comments = [self.comment()]
                self.scan(state_dir=directory)
                self.native.runs = [deepcopy(ASSIGNMENT)]
                self.gh.comments.append({**self.comment("New feedback"), "id": 51})
                self.native.fail_update = True
                with self.assertRaises(RuntimeError):
                    self.scan(state_dir=directory)
                self.native.fail_update = False
                intent = Path(directory, "intent.json")
                saved = json.loads(intent.read_text())
                if variant == "cancelled":
                    self.native.issues[0]["status"] = "cancelled"
                elif variant == "owner":
                    self.native.issues[0]["assignee_id"] = "other"
                elif variant == "issue_id":
                    saved["issue_id"] = "other"
                elif variant == "history":
                    self.native.runs.append({**deepcopy(ASSIGNMENT), "id": "extra"})
                elif variant == "lineage":
                    self.native.runs[0]["attribution"]["evidence"]["kind"] = "comment"
                elif variant == "wakeup":
                    self.native.wakeups = [{"id": "wake"}]
                elif variant == "active":
                    self.native.runs[0]["status"] = "running"
                elif variant == "evidence":
                    self.gh.comments[0]["body"] = "Superseded feedback"
                elif variant == "marker":
                    self.native.issues[0]["description"] = "unwritten marker"
                elif variant == "legacy":
                    saved.pop("issue_id", None)
                elif variant == "snapshot":
                    saved.pop("snapshot", None)
                elif variant == "missing_history":
                    saved.pop("prior_history_sha256", None)
                    saved["prior_history"] = deepcopy(self.native.runs)
                elif variant == "not_found":
                    self.gh.search[0].update(total_count=0, items=[])
                poll.common.save_intent(intent, saved)
                before = intent.read_bytes()
                with self.assertRaises(ValueError):
                    self.scan(state_dir=directory)
                self.assertEqual(intent.read_bytes(), before)
                self.assertEqual(len(self.native.writes), 2)

    def test_prepared_update_for_merged_pull_is_dropped_without_dispatch(self):
        with tempfile.TemporaryDirectory() as directory:
                self.native, self.gh = Native(), GitHub()
                self.gh.comments = [self.comment()]
                self.scan(state_dir=directory)
                self.native.runs = [deepcopy(ASSIGNMENT)]
                self.gh.comments.append({**self.comment("New feedback"), "id": 51})
                self.native.fail_update = True
                with self.assertRaises(RuntimeError):
                    self.scan(state_dir=directory)
                self.native.fail_update = False
                intent = Path(directory, "intent.json")
                before = intent.read_bytes()
                self.gh.search[0].update(total_count=0, items=[])
                self.gh.pull.update(state="closed", merged=True)
                self.assertEqual(self.scan(False, state_dir=directory)["candidates"], 0)
                self.assertEqual(intent.read_bytes(), before)
                self.assertEqual(self.scan(state_dir=directory)["updated"], 0)
                self.assertFalse(intent.exists())
                self.assertEqual(len(self.native.writes), 2)

    def test_prepared_update_for_unmerged_or_unproven_pull_stays_protected(self):
        for variant in ("closed_unmerged", "identity", "targeted"):
            with self.subTest(variant=variant), tempfile.TemporaryDirectory() as directory:
                self.native, self.gh = Native(), GitHub()
                self.gh.comments = [self.comment()]
                self.scan(state_dir=directory)
                self.native.runs = [deepcopy(ASSIGNMENT)]
                self.gh.comments.append({**self.comment("New feedback"), "id": 51})
                self.native.fail_update = True
                with self.assertRaises(RuntimeError):
                    self.scan(state_dir=directory)
                self.native.fail_update = False
                intent = Path(directory, "intent.json")
                before = intent.read_bytes()
                self.gh.pull.update(state="closed", merged=variant != "closed_unmerged")
                if variant != "targeted":
                    self.gh.search[0].update(total_count=0, items=[])
                if variant == "identity":
                    self.gh.pull["html_url"] = URL.replace("/7", "/8")
                with self.assertRaises(ValueError):
                    self.scan(state_dir=directory, pr=URL if variant == "targeted" else None)
                self.assertEqual(intent.read_bytes(), before)
                self.assertEqual(len(self.native.writes), 2)

    def test_prepared_recovery_dispatch_failure_is_not_retried(self):
        self.gh.comments = [self.comment()]
        self.scan()
        self.native.runs = [deepcopy(ASSIGNMENT)]
        self.gh.comments.append({**self.comment("New feedback"), "id": 51})
        self.native.fail_update = True
        with self.assertRaises(RuntimeError):
            self.scan()
        self.native.fail_update = False
        self.native.fail_rerun = True
        with self.assertRaises(RuntimeError):
            self.scan()
        intent = Path(self.temp.name, "intent.json")
        self.assertEqual(json.loads(intent.read_text())["phase"], "dispatching")
        with self.assertRaises(ValueError):
            self.scan()
        self.assertTrue(intent.exists())
        self.assertEqual(len(self.native.writes), 3)

    def test_uncertain_committed_rerun_reconciles_without_duplicate(self):
        self.gh.comments = [self.comment()]
        self.scan()
        self.native.runs = [deepcopy(ASSIGNMENT)]
        self.gh.comments[0]["body"] = "Edited feedback"
        self.native.commit_then_fail_rerun = True
        with self.assertRaises(RuntimeError):
            self.scan()
        self.native.commit_then_fail_rerun = False
        self.scan(False)
        self.assertTrue(Path(self.temp.name, "intent.json").exists())
        self.scan()
        self.assertFalse(Path(self.temp.name, "intent.json").exists())
        self.assertEqual(len(self.native.writes), 3)

    def test_foreign_intent_and_preview_preserved(self):
        intent = Path(self.temp.name, "intent.json")
        intent.write_text('{"kind":"create"}')
        intent.chmod(0o600)
        before = intent.read_bytes()
        for apply in (False, True):
            with self.assertRaises(ValueError):
                self.scan(apply)
            self.assertEqual(intent.read_bytes(), before)
        self.assertFalse(self.native.writes)

    def test_unknown_create_reconciles_only_with_assignment_proof(self):
        self.gh.checks = [self.check()]
        self.native.emit_assignment = False
        with self.assertRaises(ValueError):
            self.scan()
        intent = Path(self.temp.name, "intent.json")
        self.assertTrue(intent.exists())
        with self.assertRaises(ValueError):
            self.scan()
        self.native.runs = [deepcopy(ASSIGNMENT)]
        self.scan(False)
        self.assertTrue(intent.exists())
        self.scan()
        self.assertFalse(intent.exists())
        self.assertEqual(len(self.native.writes), 1)

    def test_ambiguous_committed_create_reconciles(self):
        self.gh.checks = [self.check()]
        self.native.commit_then_fail_create = True
        with self.assertRaises(RuntimeError):
            self.scan()
        self.native.commit_then_fail_create = False
        self.scan(False)
        self.assertTrue(Path(self.temp.name, "intent.json").exists())
        self.scan()
        self.assertEqual(len(self.native.writes), 1)
        self.assertFalse(Path(self.temp.name, "intent.json").exists())

    def test_active_run_defers_new_evidence(self):
        self.gh.comments = [self.comment()]
        self.scan()
        self.gh.comments[0]["body"] = "New feedback"
        self.assertEqual(self.scan()["deferred"], 1)
        self.assertEqual(len(self.native.writes), 1)

    def test_copied_companion_help(self):
        for module in (poll, poll.common):
            shutil.copyfile(module.__file__, Path(self.temp.name, Path(module.__file__).name))
        result = subprocess.run([sys.executable, str(Path(self.temp.name, "pr_maintenance_poll.py")), "--help"],
                                cwd=self.temp.name, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_package_import_does_not_mask_companion_import_error(self):
        package = Path(self.temp.name, "pkg")
        package.mkdir()
        (package / "__init__.py").write_text("")
        shutil.copyfile(poll.__file__, package / "pr_maintenance_poll.py")
        (package / "pr_review_poll.py").write_text('raise ImportError("inner failure")\n')
        Path(self.temp.name, "pr_review_poll.py").write_text("")
        result = subprocess.run([sys.executable, "-c", "import pkg.pr_maintenance_poll"],
                                cwd=self.temp.name, capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("inner failure", result.stderr)


if __name__ == "__main__":
    unittest.main()
