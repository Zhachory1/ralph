import json
import os
from pathlib import Path
from subprocess import CompletedProcess
import sys
import tempfile
import unittest
from unittest.mock import patch

from bootstrap import ralph_jobs


class JobsTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.records = self.home / "scan-status"
        self.records.mkdir(mode=0o700)

    def test_records_only_counts_and_keeps_last_success_after_failure(self):
        scan = [sys.executable, "-c",
                'print(\'{"candidates":0,"admitted":0,"extra":"not a counter"}\')']
        self.assertEqual(ralph_jobs.record_scan(self.home, "gmail", scan), 0)
        receipt = self.records / "gmail.json"
        self.assertEqual(receipt.stat().st_mode & 0o777, 0o600)
        first = json.loads(receipt.read_text())
        self.assertEqual(first["counts"], {"admitted": 0, "candidates": 0})
        self.assertNotIn("not a counter", receipt.read_text())
        failure = [sys.executable, "-c", "print('fixture error'); raise SystemExit(1)"]
        self.assertEqual(ralph_jobs.record_scan(self.home, "gmail", failure), 1)
        latest = json.loads(receipt.read_text())
        self.assertEqual(latest["last_success"], first["last_success"])
        self.assertNotIn("fixture error", receipt.read_text())
        self.assertEqual(latest["exit_code"], 1)

    def test_status_reads_only_launchd_and_distinguishes_scan_results(self):
        self.assertEqual(ralph_jobs.record_scan(self.home, "gmail", [
            sys.executable, "-c", 'print(\'{"candidates":0,"admitted":0}\')']), 0)
        self.assertEqual(ralph_jobs.record_scan(self.home, "chat", [
            sys.executable, "-c", "raise SystemExit(2)"]), 2)

        def launchctl(args, **kwargs):
            label = args[-1].rsplit("/", 1)[-1]
            self.assertEqual(args, ["/bin/launchctl", "print", f"gui/{os.getuid()}/{label}"])
            if label.endswith("maintenance-discovery"):
                return CompletedProcess(args, 113, "", f'Could not find service "{label}"')
            if label.endswith("review-discovery"):
                return CompletedProcess(args, 1, "", "Permission denied")
            return CompletedProcess(args, 0, "\tstate = not running\n\truns = 2\n", "")

        with patch.object(ralph_jobs.subprocess, "run", side_effect=launchctl) as run:
            rows, result = ralph_jobs.status(self.home)
        self.assertEqual(run.call_count, 4)
        self.assertEqual(result, 1)
        self.assertIn("scheduler status unavailable", rows[0])
        self.assertIn("not loaded; no recorded scan", rows[1])
        self.assertIn("loaded (idle); last scan succeeded", rows[2])
        self.assertIn("candidates=0", rows[2])
        self.assertIn("last success", rows[2])
        self.assertIn("last scan failed (exit 2)", rows[3])

    def test_status_refuses_symlinked_receipts(self):
        other = self.home / "other.json"
        other.write_text("{}")
        (self.records / "gmail.json").symlink_to(other)
        with patch.object(ralph_jobs.subprocess, "run",
                          return_value=CompletedProcess([], 0, "", "")):
            rows, result = ralph_jobs.status(self.home)
        self.assertEqual(result, 1)
        self.assertIn("scan record unavailable", rows[2])

    def test_corrupt_or_unsafe_status_does_not_block_scan(self):
        path = self.records / "gmail.json"
        path.write_text("invalid JSON")
        path.chmod(0o600)
        command = [sys.executable, "-c", "raise SystemExit(7)"]
        with patch("sys.stderr"):
            self.assertEqual(ralph_jobs.record_scan(self.home, "gmail", command), 7)
        path.unlink()
        other = self.home / "other.json"
        other.write_text("keep")
        path.symlink_to(other)
        with patch("sys.stderr"):
            self.assertEqual(ralph_jobs.record_scan(self.home, "gmail", command), 7)
        self.assertTrue(path.is_symlink())
        self.assertEqual(other.read_text(), "keep")

    def test_failed_scan_appends_bounded_private_error_log(self):
        log = self.records / "pr-review.log"
        ok = [sys.executable, "-c", "import sys; print('{\"candidates\":0}'); "
              "print('success noise', file=sys.stderr)"]
        with patch("sys.stderr"):
            self.assertEqual(ralph_jobs.record_scan(self.home, "pr-review", ok), 0)
        self.assertFalse(log.exists())
        failure = [sys.executable, "-c", "import sys; print('stdout data'); "
                   "print('Review intake stopped (ambiguous prepared update).', file=sys.stderr); "
                   "print('second line', file=sys.stderr); raise SystemExit(1)"]
        with patch("sys.stderr"):
            self.assertEqual(ralph_jobs.record_scan(self.home, "pr-review", failure), 1)
        self.assertEqual(log.stat().st_mode & 0o777, 0o600)
        text = log.read_text()
        self.assertRegex(text, r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ exit 1: "
                               r"Review intake stopped \(ambiguous prepared update\)\. \| second line\n$")
        self.assertNotIn("stdout data", text)
        noisy = [sys.executable, "-c", "import sys; sys.stderr.write('x' * 5000); raise SystemExit(2)"]
        with patch("sys.stderr"):
            for _ in range(20):
                self.assertEqual(ralph_jobs.record_scan(self.home, "pr-review", noisy), 2)
        self.assertLessEqual(log.stat().st_size, ralph_jobs.LOG_LIMIT)
        self.assertTrue(all(" exit 2: " in line for line in log.read_text().splitlines()))
        with patch("sys.stderr"):
            self.assertEqual(ralph_jobs.record_scan(
                self.home, "gmail", [str(self.home / "missing-command")]), 127)
        self.assertIn("exit 127: scan command could not start",
                      (self.records / "gmail.log").read_text())

    def test_unsafe_scan_log_is_not_followed_and_keeps_exit(self):
        other = self.home / "other"
        other.write_text("keep")
        (self.records / "chat.log").symlink_to(other)
        with patch("sys.stderr"):
            self.assertEqual(ralph_jobs.record_scan(
                self.home, "chat", [sys.executable, "-c", "raise SystemExit(5)"]), 5)
        self.assertEqual(other.read_text(), "keep")

    def test_write_failure_preserves_scan_exit(self):
        command = [sys.executable, "-c", "raise SystemExit(3)"]
        with patch.object(ralph_jobs.os, "replace", side_effect=OSError), patch("sys.stderr"):
            self.assertEqual(ralph_jobs.record_scan(self.home, "gmail", command), 3)

    def test_deeply_nested_record_does_not_abort_status_or_mask_scan_exit(self):
        path = self.records / "gmail.json"
        depth = sys.getrecursionlimit() + 1
        path.write_text("[" * depth + "]" * depth)
        path.chmod(0o600)
        with patch.object(ralph_jobs, "scheduler_status", return_value="not loaded"):
            rows, result = ralph_jobs.status(self.home)
        self.assertEqual(result, 1)
        self.assertEqual(len(rows), 4)
        self.assertIn("scan record unavailable", rows[2])
        with patch("sys.stderr"):
            self.assertEqual(ralph_jobs.record_scan(
                self.home, "gmail", [sys.executable, "-c", "raise SystemExit(7)"]), 7)


if __name__ == "__main__":
    unittest.main()
