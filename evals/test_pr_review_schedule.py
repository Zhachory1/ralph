"""Check private, unloaded setup for code-only review discovery."""

import json
from pathlib import Path
import plistlib
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from bootstrap import pr_review_schedule


class ReviewScheduleTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.home = self.root / "instance"
        self.config = self.root / "scope.json"
        self.scope = {
            "review_target": "reviewer", "publisher_login": "publisher",
            "publisher_id": 42, "authors": ["author"], "all_authors": False,
            "repositories": ["owner/repo"], "all_repositories": False,
            "delivery": "report-only",
        }
        self.config.write_text(json.dumps(self.scope))
        self.config.chmod(0o600)
        self.cli = self.root / "multica"
        self.cli.write_text("placeholder executable")
        self.cli.chmod(0o700)
        github = patch("bootstrap.pr_review_schedule.shutil.which", return_value="/example/bin/gh")
        github.start()
        self.addCleanup(github.stop)

    def prepare(self):
        return pr_review_schedule.prepare(
            self.home, self.config, self.cli, "profile", "workspace", "runtime",
        )

    def prepare_maintenance(self):
        config = self.root / "maintenance.json"
        config.write_text(json.dumps({
            "author_login": "author", "author_id": 17,
            "publisher_login": "publisher", "publisher_id": 42,
            "repositories": ["owner/repo"], "include_drafts": False, "publish": False,
        }))
        config.chmod(0o600)
        return pr_review_schedule.prepare(
            self.home, config, self.cli, "profile", "workspace", "runtime",
            flow="maintenance",
        )

    def test_prepares_private_code_only_job_without_loading_it(self):
        with patch("subprocess.run") as process:
            result = self.prepare()
        process.assert_not_called()
        self.assertFalse(result["loaded"])
        self.assertEqual(result["interval_seconds"], 900)
        script, plist = Path(result["script"]), Path(result["plist"])
        self.assertEqual(stat.S_IMODE(self.home.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(script.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(plist.stat().st_mode), 0o600)
        self.assertEqual(script.read_bytes(), pr_review_schedule.POLLER.read_bytes())
        job = plistlib.loads(plist.read_bytes())
        self.assertEqual(job["StartInterval"], 900)
        self.assertTrue(job["Disabled"])
        self.assertFalse(job["RunAtLoad"])
        self.assertEqual(job["Umask"], 0o077)
        self.assertEqual(job["WorkingDirectory"], str(self.home))
        self.assertEqual(job["EnvironmentVariables"]["GH_PROMPT_DISABLED"], "1")
        self.assertTrue(job["EnvironmentVariables"]["PATH"].startswith("/example/bin:"))
        args = job["ProgramArguments"]
        self.assertEqual(args[1], str(script))
        self.assertIn("--apply", args)
        self.assertEqual(args[args.index("--config") + 1], str(self.config))
        self.assertEqual(args[args.index("--cli") + 1], str(self.cli))
        self.assertNotIn("opencode", args)
        self.assertNotIn("launchctl", args)
        self.assertNotIn("publisher", args)
        self.assertNotIn("LaunchAgents", plist.parts)
        self.assertNotIn("StandardOutPath", job)
        self.assertNotIn("StandardErrorPath", job)

    def test_identical_setup_reuses_files_without_writes(self):
        first = self.prepare()
        files = [Path(first["script"]), Path(first["plist"])]
        before = [(p.stat().st_ino, p.stat().st_mtime_ns) for p in files]
        self.assertEqual(first, self.prepare())
        self.assertEqual(before, [(p.stat().st_ino, p.stat().st_mtime_ns) for p in files])

    def test_installed_poller_runs_outside_the_source_repository(self):
        result = self.prepare()
        command = subprocess.run(
            [sys.executable, result["script"], "--help"], cwd=self.root,
            capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(command.returncode, 0, command.stderr)
        self.assertIn("--config", command.stdout)
        self.assertIn("--apply", command.stdout)

    def test_foreign_edit_is_not_overwritten(self):
        result = self.prepare()
        script, plist = Path(result["script"]), Path(result["plist"])
        script.write_text("owner-edited script")
        before = plist.stat().st_mtime_ns
        with self.assertRaisesRegex(ValueError, "differs"):
            self.prepare()
        self.assertEqual(script.read_text(), "owner-edited script")
        self.assertEqual(plist.stat().st_mtime_ns, before)

    def test_invalid_scope_creates_no_installation(self):
        self.scope["authors"] = []
        self.config.write_text(json.dumps(self.scope))
        with self.assertRaises(ValueError):
            self.prepare()
        self.assertFalse(self.home.exists())

    def test_public_scope_file_is_rejected(self):
        self.config.chmod(0o644)
        with self.assertRaisesRegex(ValueError, "owner-only"):
            self.prepare()
        self.assertFalse(self.home.exists())

    def test_missing_github_cli_creates_no_installation(self):
        with patch("bootstrap.pr_review_schedule.shutil.which", return_value=None):
            with self.assertRaisesRegex(ValueError, "GitHub CLI"):
                self.prepare()
        self.assertFalse(self.home.exists())

    def test_existing_symlink_is_not_followed_or_replaced(self):
        result = self.prepare()
        script = Path(result["script"])
        script.unlink()
        target = self.root / "owner-file"
        target.write_text("preserve")
        script.symlink_to(target)
        with self.assertRaisesRegex(ValueError, "differs"):
            self.prepare()
        self.assertTrue(script.is_symlink())
        self.assertEqual(target.read_text(), "preserve")

    def test_conflicting_file_appearing_after_preflight_is_rejected(self):
        self.home.mkdir()
        foreign = b"owner-created plist"
        original = pr_review_schedule.tempfile.mkstemp

        def intervening(*args, **kwargs):
            (self.home / "pr-review-discovery.plist").write_bytes(foreign)
            return original(*args, **kwargs)

        with patch("bootstrap.pr_review_schedule.tempfile.mkstemp", side_effect=intervening):
            with self.assertRaisesRegex(ValueError, "differs"):
                self.prepare()
        self.assertEqual((self.home / "pr-review-discovery.plist").read_bytes(), foreign)

    def test_symlinked_installation_directory_is_rejected(self):
        self.home.mkdir()
        elsewhere = self.root / "elsewhere"
        elsewhere.mkdir()
        (self.home / "bin").symlink_to(elsewhere)
        with self.assertRaisesRegex(ValueError, "directory"):
            self.prepare()
        self.assertEqual(list(elsewhere.iterdir()), [])
        self.assertFalse((self.home / "pr-review-discovery.plist").exists())

    def test_writable_installation_directory_is_rejected(self):
        self.home.mkdir(mode=0o777)
        self.home.chmod(0o777)
        with self.assertRaisesRegex(ValueError, "directory"):
            self.prepare()
        self.assertEqual(list(self.home.iterdir()), [])

    def test_relative_github_cli_path_is_saved_as_absolute(self):
        with patch("bootstrap.pr_review_schedule.shutil.which", return_value="./tools/gh"):
            result = self.prepare()
        job = plistlib.loads(Path(result["plist"]).read_bytes())
        first = job["EnvironmentVariables"]["PATH"].split(":")[0]
        self.assertEqual(first, str(Path.cwd() / "tools"))

    def test_launchd_auto_load_destination_is_rejected_before_writes(self):
        self.home = self.root / "Library/LaunchAgents/staging"
        with patch("bootstrap.pr_review_schedule.Path.home", return_value=self.root):
            with self.assertRaisesRegex(ValueError, "auto-load"):
                self.prepare()
        self.assertFalse((self.root / "Library").exists())

    def test_git_worktree_destination_is_rejected_before_writes(self):
        repository = self.root / "repository"
        repository.mkdir()
        (repository / ".git").write_text("gitdir: placeholder")
        self.home = repository / "staging"
        with self.assertRaisesRegex(ValueError, "outside Git"):
            self.prepare()
        self.assertFalse(self.home.exists())

    def test_maintenance_job_installs_entry_and_companion_without_loading(self):
        with patch("subprocess.run") as process:
            result = self.prepare_maintenance()
        process.assert_not_called()
        script, plist = Path(result["script"]), Path(result["plist"])
        companion = self.home / "bin/pr_review_poll.py"
        self.assertEqual(script.name, "pr-maintenance-poll.py")
        self.assertEqual(plist.name, "pr-maintenance-discovery.plist")
        self.assertEqual(script.read_bytes(), pr_review_schedule.MAINTENANCE_POLLER.read_bytes())
        self.assertEqual(companion.read_bytes(), pr_review_schedule.POLLER.read_bytes())
        self.assertEqual(stat.S_IMODE(companion.stat().st_mode), 0o700)
        job = plistlib.loads(plist.read_bytes())
        self.assertEqual(job["Label"], "ai.ralph.pr-maintenance-discovery")
        self.assertEqual(job["StartInterval"], 900)
        self.assertTrue(job["Disabled"])
        self.assertFalse(job["RunAtLoad"])
        args = job["ProgramArguments"]
        self.assertEqual(args[args.index("--state-dir") + 1], str(self.home / "pr-review-state"))
        self.assertFalse(result["loaded"])

    def test_maintenance_entry_runs_with_companion_outside_repository(self):
        result = self.prepare_maintenance()
        command = subprocess.run(
            [sys.executable, result["script"], "--help"], cwd=self.root,
            capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(command.returncode, 0, command.stderr)
        self.assertIn("--apply", command.stdout)

    def test_maintenance_staging_preserves_existing_review_files(self):
        review = self.prepare()
        paths = [Path(review["script"]), Path(review["plist"]), self.config]
        before = [(p.read_bytes(), p.stat().st_ino, p.stat().st_mtime_ns) for p in paths]
        self.prepare_maintenance()
        self.assertEqual(before, [(p.read_bytes(), p.stat().st_ino, p.stat().st_mtime_ns)
                                  for p in paths])

    def test_unknown_flow_creates_no_installation(self):
        with self.assertRaisesRegex(ValueError, "flow"):
            pr_review_schedule.prepare(
                self.home, self.config, self.cli, "profile", "workspace", "runtime",
                flow="unknown",
            )
        self.assertFalse(self.home.exists())


if __name__ == "__main__":
    unittest.main()
