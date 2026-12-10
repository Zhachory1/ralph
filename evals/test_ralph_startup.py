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
        self.assertEqual(job["EnvironmentVariables"]["RALPH_REPO"], str(self.repo))
        self.assertTrue(job["EnvironmentVariables"]["PATH"].endswith(":/usr/bin:/bin:/usr/sbin:/sbin"))
        self.assertTrue(Path(job["EnvironmentVariables"]["PATH"].split(":")[0]).is_dir())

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

    def test_reinstall_replaces_the_script_instead_of_rewriting_it_in_place(self):
        self.install()
        script = self.bin / "ralph-startup"
        inode = script.stat().st_ino
        self.install()
        self.assertNotEqual(script.stat().st_ino, inode)

    def test_repo_must_exist(self):
        with self.assertRaises(ValueError):
            ralph_startup.install(self.agents, self.bin, self.repo / "missing")


class StartupScriptTest(unittest.TestCase):
    """Run the real script under a temporary HOME with every external command stubbed."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name) / "home"
        self.stubs = Path(self.temp.name) / "stubs"
        self.calls = Path(self.temp.name) / "calls"
        self.repo = Path(self.temp.name) / "repo"
        for path in (self.stubs, self.repo, self.home / ".local/share/ralph-multica/bin"):
            path.mkdir(parents=True)
        for name in ("colima", "docker", "launchctl", "python3"):
            self.stub(self.stubs / name, f'echo "{name} $*" >>"{self.calls}"\n' + self.reply(name))
        self.daemon_status = "Daemon [ralph]:  running (pid 1)"
        self.disabled = ""
        self.write_multica()

    def reply(self, name):
        if name == "launchctl":
            return ('case "$1" in print) exit 1;; print-disabled) echo \'' + "'$DISABLED'" + '\'; exit 0;; esac\n')
        return ""

    def stub(self, path, body):
        path.write_text("#!/bin/bash\n" + body)
        path.chmod(0o755)

    def write_multica(self):
        self.stub(self.home / ".local/share/ralph-multica/bin/multica",
                  f'echo "multica $*" >>"{self.calls}"\n'
                  f'[ "$4" = status ] && echo "{self.daemon_status}"\nexit 0\n')

    def run_script(self):
        self.write_multica()
        env = {"HOME": str(self.home), "PATH": f"{self.stubs}:/usr/bin:/bin", "RALPH_REPO": str(self.repo),
               "DISABLED": self.disabled}
        subprocess.run(["/bin/bash", str(ralph_startup.SCRIPT)], env=env, check=True, capture_output=True)
        return self.calls.read_text() if self.calls.exists() else ""

    def test_paused_run_starts_nothing(self):
        state = self.home / ".local/state"
        state.mkdir(parents=True)
        (state / "ralph-startup.paused").touch()
        self.assertEqual(self.run_script(), "")

    def test_running_daemon_is_left_alone(self):
        self.assertNotIn("daemon start", self.run_script())

    def test_stopped_daemon_is_started(self):
        self.daemon_status = "Daemon [ralph] is not running."
        self.assertIn("multica --profile ralph daemon start", self.run_script())

    def test_compose_never_recreates_containers(self):
        self.assertIn("--no-recreate", self.run_script())

    def test_unloaded_jobs_are_bootstrapped_without_enable_or_kickstart(self):
        calls = self.run_script()
        self.assertEqual(calls.count("launchctl bootstrap"), 4)
        self.assertNotIn("launchctl enable", calls)
        self.assertNotIn("launchctl kickstart", calls)

    def test_disabled_job_is_skipped(self):
        self.disabled = '"ai.ralph.chat-code-intake" => disabled'
        calls = self.run_script()
        self.assertEqual(calls.count("launchctl bootstrap"), 3)
        self.assertNotIn("chat.plist", calls)

    def test_a_held_lock_skips_the_run(self):
        state = self.home / ".local/state"
        state.mkdir(parents=True)
        holder = subprocess.Popen(["/bin/sleep", "30"])
        self.addCleanup(holder.wait)
        self.addCleanup(holder.kill)
        (state / "ralph-startup.lock").write_text(f"{holder.pid}\n")
        self.assertEqual(self.run_script(), "")


if __name__ == "__main__":
    unittest.main()
