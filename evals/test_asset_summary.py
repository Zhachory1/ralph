"""Exercise the offline asset summary through its command-line interface."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "bootstrap/asset_summary.py"


class AssetSummaryTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.sandbox = Path(temp.name).resolve()
        self.root = self.sandbox / "source"
        self.skills = self.root / "skills"
        self.skills.mkdir(parents=True)
        self.roster = self.root / "agents/roster.json"
        self.roster.parent.mkdir()
        self.roster.write_text('{"agents": []}', encoding="utf-8")

    def cli(self, *args, cwd=None, env=None, prelude=None):
        command = [sys.executable, "-B"]
        if prelude is not None:
            command += ["-I", "-c",
                        prelude + "\nrunpy.run_path(sys.argv.pop(1), run_name='__main__')"]
        return subprocess.run(
            [*command, str(SCRIPT), *map(str, args)],
            cwd=cwd or self.sandbox, env=env, capture_output=True, timeout=10,
        )

    def assert_summary(self, result, roles, skills):
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, b"")
        expected = json.dumps({"source_llm_roles": roles, "source_skill_definitions": skills})
        self.assertEqual(result.stdout, (expected + "\n").encode())

    def assert_input_error(self, result, diagnostic):
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, b"")
        self.assertIn(diagnostic, result.stderr)
        self.assertNotIn(b"Traceback", result.stderr)

    def test_default_checkout_counts_and_bytes_are_independent_of_cwd(self):
        self.assert_summary(self.cli(cwd=ROOT), 12, 50)
        self.assert_summary(self.cli(), 12, 50)

    def test_source_counts_follow_fixture_contents(self):
        self.assert_summary(self.cli("--root", self.root), 0, 0)
        self.roster.write_text(json.dumps({"agents": [
            {"kind": "llm", "name": "same"},
            {"kind": "retired-process"},
            {"kind": "llm", "name": "same"},
        ]}), encoding="utf-8")
        (self.root / "agents/SKILL.md").touch()
        (self.skills / "SKILL.md").touch()
        nested = self.skills / "nested"
        nested.mkdir()
        (nested / "skill.md.example").touch()
        (nested / "case").mkdir()
        (nested / "case/skill.md").touch()
        (nested / "SKILL.md").mkdir()
        (nested / "support.md").touch()
        definition = nested / "SKILL.md/SKILL.md"
        definition.touch()
        self.assert_summary(self.cli("--root", "source"), 2, 2)
        definition.unlink()
        self.assert_summary(self.cli("--root", self.root), 2, 1)

    def test_missing_and_wrong_type_inputs_fail(self):
        self.assert_input_error(self.cli("--root", "absent"), b"absent")
        self.roster.unlink()
        self.assert_input_error(self.cli("--root", self.root), b"roster.json")
        self.roster.mkdir()
        self.assert_input_error(self.cli("--root", self.root), b"roster.json")
        self.roster.rmdir()
        self.roster.write_text('{"agents": []}', encoding="utf-8")
        self.skills.rmdir()
        self.assert_input_error(self.cli("--root", self.root), b"skills")
        self.skills.touch()
        self.assert_input_error(self.cli("--root", self.root), b"skills")

    def test_malformed_roster_fails_without_echoing_contents(self):
        for contents in (b"\xff", b"{", b"[]", b"{}", b'{"agents":{}}',
                         b'{"agents":[null]}', b'{"agents":[{}]}',
                         b'{"agents":[{"kind":"synthetic-unknown-kind"}]}'):
            with self.subTest(contents=contents):
                self.roster.write_bytes(contents)
                result = self.cli("--root", self.root)
                self.assert_input_error(result, b"roster.json")
                self.assertNotIn(b"synthetic-unknown-kind", result.stderr)

    def test_non_json_numeric_literals_fail_in_ignored_fields(self):
        for literal in ("NaN", "Infinity", "-Infinity"):
            with self.subTest(literal=literal):
                self.roster.write_text(
                    '{"agents":[{"kind":"llm","weight":' + literal + '}]}',
                    encoding="utf-8",
                )
                self.assert_input_error(self.cli("--root", self.root), b"roster.json")

    def test_linked_root_and_ancestors_fail(self):
        alias = self.sandbox / "alias"
        alias.symlink_to(self.root, target_is_directory=True)
        self.assert_input_error(self.cli("--root", alias), b"symlink")
        alias.unlink()
        alias.symlink_to(self.sandbox, target_is_directory=True)
        self.assert_input_error(self.cli("--root", alias / "source"), b"symlink")

    def test_linked_inputs_and_skills_fail(self):
        for path in (self.roster, self.roster.parent, self.skills, self.skills / "SKILL.md"):
            with self.subTest(path=path):
                original = self.sandbox / "original"
                present = path.exists()
                if present:
                    path.rename(original)
                path.symlink_to(original)
                self.assert_input_error(self.cli("--root", self.root), b"symlink")
                path.unlink()
                if present:
                    original.rename(path)
        definition = self.skills / "SKILL.md"
        definition.touch()
        (self.skills / "linked.md").symlink_to(definition)
        self.assert_input_error(self.cli("--root", self.root), b"symlink")

    def test_traversal_failure_has_no_partial_output(self):
        (self.skills / "unreadable").mkdir()
        prelude = """
import os, runpy, sys
scandir = os.scandir
def guarded_scandir(path):
    if os.path.basename(path) == "unreadable":
        raise PermissionError("synthetic scan denied: unreadable")
    return scandir(path)
os.scandir = guarded_scandir
"""
        self.assert_input_error(self.cli("--root", self.root, prelude=prelude), b"unreadable")

    def test_cli_uses_only_source_inputs_without_side_effects(self):
        home = self.sandbox / "home"
        home.mkdir()
        cwd = self.sandbox / "cwd"
        cwd.mkdir()
        (home / "private-settings.json").touch()
        (cwd / "private-settings.json").touch()
        (self.skills / "SKILL.md").write_text("body must not be opened", encoding="utf-8")
        before = self.snapshot()
        env = {"HOME": str(home)}
        normal = self.cli("--root", self.root, cwd=cwd, env=env)
        self.assert_summary(normal, 0, 1)
        prelude = """
import os, runpy, sys
script, _, root = sys.argv[1:]
roster = os.path.join(root, "agents", "roster.json")
sandbox = os.path.dirname(root) + os.sep
mutations = {"os.remove", "os.rename", "os.rmdir", "os.mkdir", "os.link",
             "os.symlink", "os.chmod", "os.chown", "os.utime", "os.truncate"}
def guard(event, args):
    if event.startswith(("socket.", "subprocess.", "os.exec", "os.posix_spawn",
                         "os.spawn", "os.fork")) or event in mutations | {"os.system"}:
        raise AssertionError(event)
    if event == "open":
        path, _, flags = args
        if flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND):
            raise AssertionError("unexpected write")
        if isinstance(path, (str, bytes)):
            path = os.path.abspath(os.fsdecode(path))
            if path.startswith(sandbox) and path != roster:
                raise AssertionError(f"unexpected sandbox file read: {path}")
    if event in {"os.scandir", "os.listdir"} and args[0] is not None:
        path = os.path.abspath(os.fsdecode(args[0]))
        if path.startswith(sandbox) and not path.startswith(os.path.join(root, "skills")):
            raise AssertionError("unexpected sandbox directory scan")
sys.addaudithook(guard)
"""
        observed = self.cli(
            "--root", self.root, cwd=cwd, prelude=prelude,
            env={**env, "MULTICA_CONFIG": str(home / "private-settings.json")},
        )
        self.assert_summary(observed, 0, 1)
        self.assertEqual(observed.stdout, normal.stdout)
        self.assertEqual(self.snapshot(), before)

    def snapshot(self):
        return {
            path.relative_to(self.sandbox): (path.stat().st_mode, path.stat().st_mtime_ns,
                                             path.read_bytes() if path.is_file() else None)
            for path in self.sandbox.rglob("*")
        }
