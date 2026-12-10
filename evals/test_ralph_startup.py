"""Check the boot-time startup and watchdog installer without loading anything."""

from pathlib import Path
import plistlib
import stat
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from bootstrap import ralph_startup


class RalphStartupTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.agents = root / "LaunchAgents"
        self.bin = root / "bin"
        self.repo = root / "ralph"
        self.repo.mkdir()

    def install(self, **kwargs):
        return ralph_startup.install(self.agents, self.bin, self.repo, **kwargs)

    def plist(self, name):
        return plistlib.loads((self.agents / name).read_bytes())

    def test_script_is_valid_bash_and_has_no_machine_specific_paths(self):
        script = Path(ralph_startup.SCRIPT)
        subprocess.run(["/bin/bash", "-n", str(script)], check=True)
        self.assertNotIn("/Users/", script.read_text())

    def test_install_writes_executable_script_and_two_launch_agents_without_loading(self):
        with patch("subprocess.run") as process:
            result = self.install()
        process.assert_not_called()
        self.assertFalse(result["loaded"])
        script = self.bin / "ralph-startup"
        self.assertTrue(script.stat().st_mode & stat.S_IXUSR)
        self.assertEqual(script.read_bytes(), Path(ralph_startup.SCRIPT).read_bytes())
        self.assertEqual({p.name for p in self.agents.iterdir()},
                         {"com.zhach.ralph-startup.plist", "com.zhach.ralph-caffeinate.plist"})

    def test_startup_agent_runs_at_login_and_every_ten_minutes_against_this_repo(self):
        self.install()
        job = self.plist("com.zhach.ralph-startup.plist")
        self.assertEqual(job["ProgramArguments"], ["/bin/bash", str(self.bin / "ralph-startup")])
        self.assertTrue(job["RunAtLoad"])
        self.assertEqual(job["StartInterval"], 600)
        self.assertEqual(job["EnvironmentVariables"], {"RALPH_REPO": str(self.repo)})

    def test_keep_awake_agent_is_restarted_by_launchd(self):
        self.install()
        job = self.plist("com.zhach.ralph-caffeinate.plist")
        self.assertEqual(job["ProgramArguments"], ["/usr/bin/caffeinate", "-i", "-m", "-s"])
        self.assertTrue(job["RunAtLoad"])
        self.assertTrue(job["KeepAlive"])

    def test_install_is_idempotent(self):
        self.install()
        before = {p: p.read_bytes() for p in (*self.agents.iterdir(), *self.bin.iterdir())}
        self.install()
        after = {p: p.read_bytes() for p in (*self.agents.iterdir(), *self.bin.iterdir())}
        self.assertEqual(before, after)

    def test_load_boots_out_then_bootstraps_each_agent(self):
        with patch("subprocess.run") as process:
            result = self.install(load=True)
        self.assertTrue(result["loaded"])
        verbs = [call.args[0][1] for call in process.call_args_list]
        self.assertEqual(verbs, ["bootout", "bootstrap", "bootout", "bootstrap"])

    def test_repo_must_exist(self):
        with self.assertRaises(ValueError):
            ralph_startup.install(self.agents, self.bin, self.repo / "missing")


if __name__ == "__main__":
    unittest.main()
