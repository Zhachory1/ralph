"""Offline checks for the default setup facade."""

import hashlib
import json
import os
from pathlib import Path
import plistlib
import pwd
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from bootstrap import ralph_setup
from evals.test_hindsight_handoffs import NativeWorkspace
from evals.test_skill_bindings import populate_bundled
from evals.test_style_skills import CORE
from evals.test_support_roles import NativeRoles


MODULES = ("chat_intake.py", "correspondence_intake.py", "gmail_intake.py", "pr_review_poll.py")


def release_for(home, root):
    digest = hashlib.sha256()
    for name in MODULES:
        content = (root / "bootstrap" / name).read_bytes()
        digest.update(name.encode() + b"\0" + len(content).to_bytes(8, "big") + content)
    return home / "releases" / digest.hexdigest()


class SetupTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.home = self.base / "home"
        self.cli_path = self.base / "multica"
        self.cli_path.write_text("#!/bin/sh\n")
        self.cli_path.chmod(0o700)
        self.review = self.base / "review.json"
        self.maintenance = self.base / "maintenance.json"
        self.review.write_text(json.dumps({
            "review_target": "reviewer", "publisher_login": "publisher", "publisher_id": 42,
            "authors": ["author"], "all_authors": False, "repositories": ["owner/repo"],
            "all_repositories": False, "delivery": "report-only",
        }))
        self.maintenance.write_text(json.dumps({
            "author_login": "author", "author_id": 17, "publisher_login": "publisher",
            "publisher_id": 42, "repositories": ["owner/repo"], "include_drafts": False,
            "publish": False,
        }))
        self.review.chmod(0o600)
        self.maintenance.chmod(0o600)
        self.config = {
            "cli": str(self.cli_path), "profile": "ralph", "workspace_slug": "ralph",
            "review_config": str(self.review), "maintenance_config": str(self.maintenance),
            "google": {"email": "private@example.invalid", "chat_user": "users/1",
                       "gmail_dir": "/private/gmail", "chat_dir": "/private/chat",
                       "chat_spaces": ["spaces/1"]},
        }
        self.config_path = self.base / "setup.json"
        self.config_path.write_text(json.dumps(self.config))
        self.config_path.chmod(0o600)
        self.workspace = "00000000-0000-4000-8000-000000000001"
        self.runtime = "00000000-0000-4000-8000-000000000002"
        self.owner = "00000000-0000-4000-8000-000000000003"
        self.project = "00000000-0000-4000-8000-000000000004"
        self.cto = "00000000-0000-4000-8000-000000000005"
        self.roles = {role: f"00000000-0000-4000-8000-{number:012d}"
                      for number, role in enumerate(
                          ("pr_review", "pr_maintainer", "correspondence", "chat_triage"), 6)}
        self.integrated = {"status": "prepared", "roles": self.roles,
                           "label_id": "Label_1", "identity_space": "spaces/abc"}
        self.runtimes = [{"id": self.runtime, "workspace_id": self.workspace,
                           "provider": "opencode", "status": "online", "name": "local",
                           "daemon_id": "local-daemon"}]
        self.server_url = "http://localhost:8081"
        self.calls = []
        self.styles = NativeWorkspace()
        populate_bundled(self.styles)
        self.supports = NativeRoles()

    def cli(self, *args):
        self.calls.append(args)
        if args[0] == "skill" or args[:2] == ("agent", "skills"):
            return self.styles(*args)
        if (args[:2] == ("agent", "create") and args[3] in
                ("Researcher", "Writer", "Chat Triage Agent")):
            self.supports.workspace = self.workspace
            return self.supports(*args)
        if args[:2] == ("agent", "get") and any(a["id"] == args[2] for a in self.supports.agents):
            return self.supports(*args)
        return {
            ("workspace", "list"): [{"id": self.workspace, "slug": "ralph"}],
            ("user", "profile", "get"): {"id": self.owner},
            ("workspace", "member", "list", self.workspace):
                [{"user_id": self.owner, "role": "owner", "workspace_id": self.workspace}],
            ("daemon", "status"): {"status": "running", "daemon_id": "local-daemon",
                                   "server_url": self.server_url},
            ("runtime", "list"): self.runtimes,
            ("project", "list"): [{"id": self.project, "title": "Ralph"}],
            ("agent", "list", "--include-archived"):
                [{"id": self.cto, "name": "Chief Technology Officer"}, *self.supports.agents],
        }[args]

    def run_setup(self, start_stack=False):
        with patch.object(ralph_setup, "native_cli", return_value=self.cli), \
             patch.object(ralph_setup, "github_user", return_value={"login": "publisher", "id": 42}), \
             patch.object(ralph_setup, "import_workspace", return_value=CORE) as importer, \
             patch.object(ralph_setup, "prepare_integrations", return_value=self.integrated) as integrations, \
             patch.object(ralph_setup.shutil, "which", side_effect=lambda name: "/bin/" + name), \
             patch.object(ralph_setup.sys, "platform", "darwin"):
            result = ralph_setup.setup(self.config_path, self.home, start_stack)
        return result, importer, integrations

    def test_default_wires_all_components_and_reuses_launcher(self):
        result, importer, integrations = self.run_setup()
        importer.assert_called_once_with(self.cli, self.workspace, self.runtime)
        integrations.assert_called_once()
        self.assertEqual(integrations.call_args.args[0], self.cli)
        self.assertEqual(integrations.call_args.args[2:], (self.workspace, self.runtime, self.config["google"]))
        launcher = self.home / "bin/ralph-mcp"
        self.assertEqual(launcher.stat().st_mode & 0o777, 0o700)
        content = launcher.read_text()
        self.assertIn(str(self.home / "pr-review-state"), content)
        self.assertIn(str(self.review), content)
        self.assertIn(str(self.maintenance), content)
        self.assertIn("--enable-writes", content)
        self.assertNotIn("private@example.invalid", json.dumps(result))
        self.assertIn("chosen project", result["mcp_registration_scope"])
        self.assertNotIn(str(ralph_setup.ROOT), result["mcp_registration_scope"])
        self.assertTrue((self.home / "pr-review-state/lock").exists())
        jobs_cli = self.home / "bin/ralph"
        self.assertEqual(jobs_cli.stat().st_mode & 0o777, 0o700)
        self.assertIn("status", result["job_status"])
        self.assertEqual(result["style_skills"], {"caveman": 19, "stop-slop": 19, "ponytail": 8})
        self.assertEqual(result["bundled_skill_bindings"],
                         {"enabled": 124, "disabled": 0, "portable_overrides": []})
        self.assertEqual(len(self.styles.skills), 73)
        self.assertEqual([agent["name"] for agent in self.supports.agents],
                         ["Researcher", "Writer", "Chat Triage Agent"])
        self.assertEqual((self.home / "scan-status").stat().st_mode & 0o777, 0o700)
        self.assertEqual(list((self.home / "scan-status").iterdir()), [])
        for name in ("pr-review", "pr-maintenance"):
            job = plistlib.loads((self.home / f"{name}-discovery.plist").read_bytes())
            self.assertEqual(job["ProgramArguments"][:8],
                             [ralph_setup.sys.executable, "-B", "-I", "-S", str(jobs_cli), "_run", name, "--"])
            self.assertEqual(job["ProgramArguments"][-1], "--apply")
        directory = self.home / "correspondence-config"
        release = release_for(self.home, ralph_setup.ROOT)
        self.assertNotEqual(release, ralph_setup.ROOT)
        for name in MODULES:
            path = release / "bootstrap" / name
            self.assertEqual(path.read_bytes(), (ralph_setup.ROOT / "bootstrap" / name).read_bytes())
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        account = pwd.getpwuid(os.getuid())
        contents = {}
        for channel, role in (("gmail", "correspondence"), ("chat", "chat_triage")):
            config_path = directory / f"{channel}.json"
            plist_path = directory / f"{channel}.plist"
            config = {"workspace_id": self.workspace, "owner_user_id": self.owner,
                      "worker_agent_id": self.roles[role], "owner_email": self.config["google"]["email"],
                      "google_config_dir": self.config["google"][f"{channel}_dir"]}
            if channel == "gmail":
                config["label_id"] = "Label_1"
            else:
                config.update(owner_chat_user="users/1", identity_space="spaces/abc",
                              selected_spaces=["spaces/1"])
            self.assertEqual(json.loads(config_path.read_text()), config)
            job = plistlib.loads(plist_path.read_bytes())
            self.assertEqual(job, {
                "Label": f"ai.ralph.{channel}-code-intake",
                "ProgramArguments": [ralph_setup.sys.executable, "-B", "-I", "-S", str(jobs_cli),
                                     "_run", channel, "--", ralph_setup.sys.executable, "-B", "-E", "-S", "-m",
                                     f"bootstrap.{channel}_intake", "--cli", str(self.cli_path),
                                     "--profile", "ralph", "--config", str(config_path),
                                     "--state-dir", str(self.home / f"{channel}-intake-state"), "--apply"],
                "WorkingDirectory": str(release),
                "EnvironmentVariables": {"PATH": str(Path("/bin/gws").resolve().parent) + os.pathsep + os.defpath,
                                         "HOME": account.pw_dir, "USER": account.pw_name,
                                         "LOGNAME": account.pw_name},
                "StartInterval": 900, "RunAtLoad": False, "Disabled": True, "Umask": 0o077,
            })
            self.assertEqual(config_path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(plist_path.stat().st_mode & 0o777, 0o600)
            contents[config_path] = config_path.read_bytes()
            contents[plist_path] = plist_path.read_bytes()
            self.assertFalse((self.home / f"{channel}-intake-state").exists())
            self.assertIn("seed", result["components"][channel])
            self.assertIn("activation", result["components"][channel])
        self.assertEqual(directory.stat().st_mode & 0o777, 0o700)
        self.run_setup()
        self.assertEqual(launcher.read_text(), content)
        self.assertEqual({path: path.read_bytes() for path in contents}, contents)

    def test_setup_reuses_exact_legacy_plists_without_replacing_them(self):
        self.run_setup()
        paths = [self.home / f"{name}-discovery.plist" for name in ("pr-review", "pr-maintenance")]
        paths += [self.home / "correspondence-config" / f"{name}.plist" for name in ("gmail", "chat")]
        plists = {}
        for path in paths:
            job = plistlib.loads(path.read_bytes())
            args = job["ProgramArguments"]
            job["ProgramArguments"] = args[args.index("--") + 1:]
            plists[path] = plistlib.dumps(job)
            path.write_bytes(plists[path])
        self.run_setup()
        self.assertEqual({path: path.read_bytes() for path in paths}, plists)

    def test_standard_setup_provisions_both_google_channels_on_a_fresh_workspace(self):
        from evals.test_ralph_integrations import GOOGLE, Native, Provider, RUNTIME, WORKSPACE

        native, provider = Native(), Provider()
        self.workspace, self.runtime = WORKSPACE, RUNTIME
        self.runtimes[0].update(id=RUNTIME, workspace_id=WORKSPACE)
        self.config["google"] = GOOGLE
        self.config_path.write_text(json.dumps(self.config))

        def cli(*args, stdin=None):
            if args == ("agent", "list", "--include-archived"):
                return self.cli(*args) + native(*args)
            try:
                return self.cli(*args)
            except KeyError:
                return native(*args, stdin=stdin)

        with patch.object(ralph_setup, "native_cli", return_value=cli), \
             patch.object(ralph_setup, "github_user", return_value={"login": "publisher", "id": 42}), \
             patch.object(ralph_setup, "import_workspace", return_value=CORE), \
             patch.object(ralph_setup, "google_cli",
                          side_effect=lambda directory, *args, **kwargs: provider(directory, *args)), \
             patch.object(ralph_setup.shutil, "which", side_effect=lambda name: "/bin/" + name), \
             patch.object(ralph_setup.sys, "platform", "darwin"):
            prepared = ralph_setup.setup(self.config_path, self.home)
            native.writes.clear()
            self.styles.writes.clear()
            self.supports.writes.clear()
            self.assertEqual(ralph_setup.setup(self.config_path, self.home), prepared)

        self.assertEqual(set(prepared["components"]), {"mcp", "pr_review", "pr_maintenance", "gmail", "chat"})
        self.assertEqual(len(native.agents), 4)
        self.assertFalse(native.writes)
        self.assertFalse(self.styles.writes)
        self.assertFalse(self.supports.writes)
        self.assertEqual(prepared["style_skills"], {"caveman": 19, "stop-slop": 19, "ponytail": 8})
        self.assertEqual(prepared["bundled_skill_bindings"],
                         {"enabled": 124, "disabled": 0, "portable_overrides": []})
        self.assertFalse(any("messages" in call or "history" in call for call in provider.calls))

    def test_ambiguous_runtime_stops_before_import(self):
        self.runtimes.append(dict(self.runtimes[0], id="another"))
        with self.assertRaisesRegex(ValueError, "runtime"):
            self.run_setup()

    def test_remote_profile_stops_before_preparation(self):
        self.server_url = "https://other.example.invalid"
        with self.assertRaisesRegex(ValueError, "loopback"):
            self.run_setup()
        self.assertTrue(self.home.is_dir())
        self.assertFalse((self.home / "bin/ralph-mcp").exists())
        self.assertFalse(list(self.home.glob("*.plist")))
        self.assertEqual(self.calls, [("workspace", "list"), ("user", "profile", "get"),
                                      ("workspace", "member", "list", self.workspace),
                                      ("daemon", "status")])

    def test_github_preflight_uses_launchd_credentials_and_private_cwd(self):
        terminal = {"GH_TOKEN": "terminal-token", "GITHUB_TOKEN": "terminal-token",
                    "GH_CONFIG_DIR": "/terminal", "GH_HOST": "example.invalid",
                    "HTTPS_PROXY": "http://proxy.invalid", "HOME": "/terminal-home"}
        with patch.dict(os.environ, terminal), \
             patch.object(ralph_setup.shutil, "which", side_effect=lambda name: "/opt/example/bin/" + name), \
             patch.object(ralph_setup.sys, "platform", "darwin"), \
             patch.object(ralph_setup, "native_cli") as native, \
             patch.object(ralph_setup.subprocess, "run") as run:
            def credentials_only_in_terminal(argv, **kwargs):
                if kwargs["env"].get("GH_TOKEN"):
                    return subprocess.CompletedProcess(argv, 0, '{"login":"publisher","id":42}', "")
                raise subprocess.CalledProcessError(1, argv)
            run.side_effect = credentials_only_in_terminal
            with self.assertRaises(ralph_setup.Blocker):
                ralph_setup.setup(self.config_path, self.home)
            args, kwargs = run.call_args
            self.assertEqual(args[0], ["/opt/example/bin/gh", "api", "user"])
            self.assertEqual(kwargs["cwd"], self.home)
            self.assertEqual(kwargs["env"], {
                "HOME": pwd.getpwuid(os.getuid()).pw_dir,
                "PATH": "/opt/example/bin" + os.pathsep + os.defpath,
                "GH_PROMPT_DISABLED": "1",
            })
            self.assertEqual(self.home.stat().st_mode & 0o777, 0o700)
            native.assert_not_called()
            self.assertFalse((self.home / "bin/ralph-mcp").exists())
            self.assertFalse(list(self.home.glob("*.plist")))

    def test_selected_runtime_is_online_and_on_this_daemon(self):
        self.runtimes.append(dict(self.runtimes[0], id="another", name="other"))
        self.config["runtime_name"] = "local"
        self.config_path.write_text(json.dumps(self.config))
        self.run_setup()
        self.runtimes[0]["daemon_id"] = "other-daemon"
        with self.assertRaisesRegex(ValueError, "runtime"):
            self.run_setup()

    def test_empty_spaces_still_prepares_chat_for_direct_messages(self):
        self.config["google"]["chat_spaces"] = []
        self.config_path.write_text(json.dumps(self.config))
        _, _, integrations = self.run_setup()
        self.assertEqual(integrations.call_args.args[4]["chat_spaces"], [])

    def test_all_group_mentions_is_a_boolean_that_reaches_the_chat_scan_config(self):
        self.config["google"]["chat_all_group_mentions"] = "yes"
        self.config_path.write_text(json.dumps(self.config))
        with self.assertRaises(ralph_setup.Blocker):
            self.run_setup()
        self.config["google"]["chat_all_group_mentions"] = True
        self.config_path.write_text(json.dumps(self.config))
        self.run_setup()
        chat = json.loads((self.home / "correspondence-config" / "chat.json").read_text())
        self.assertIs(chat["all_group_mentions"], True)

    def test_notify_space_must_be_a_chat_space_and_reaches_the_chat_scan_config(self):
        self.config["google"]["chat_notify_space"] = "https://example.invalid/room"
        self.config_path.write_text(json.dumps(self.config))
        with self.assertRaises(ralph_setup.Blocker):
            self.run_setup()
        self.config["google"]["chat_notify_space"] = "spaces/mine"
        self.config_path.write_text(json.dumps(self.config))
        self.run_setup()
        chat = json.loads((self.home / "correspondence-config" / "chat.json").read_text())
        gmail = json.loads((self.home / "correspondence-config" / "gmail.json").read_text())
        self.assertEqual(chat["notify_space"], "spaces/mine")
        self.assertNotIn("notify_space", gmail)

    def test_chat_replies_requires_an_explicit_boolean(self):
        for value in (True, False, "true", 1, None):
            with self.subTest(value=value):
                self.config["google"]["chat_replies"] = value
                self.config_path.write_text(json.dumps(self.config))
                if type(value) is bool:
                    config = ralph_setup.checked_config(self.config_path)
                    self.assertIs(config["google"]["chat_replies"], value)
                else:
                    with self.assertRaisesRegex(ValueError, "Chat"):
                        ralph_setup.checked_config(self.config_path)

    def test_identity_space_is_an_optional_string(self):
        self.config["google"]["identity_space"] = "spaces/pinned"
        self.config_path.write_text(json.dumps(self.config))
        self.assertEqual(ralph_setup.checked_config(self.config_path)["google"]["identity_space"],
                         "spaces/pinned")
        for value in (None, 7, "", "  "):
            with self.subTest(value=value):
                self.config["google"]["identity_space"] = value
                self.config_path.write_text(json.dumps(self.config))
                with self.assertRaisesRegex(ValueError, "Chat"):
                    ralph_setup.checked_config(self.config_path)

    def test_publisher_mismatch_stops_before_import(self):
        self.maintenance.write_text(self.maintenance.read_text().replace('"publisher_id": 42', '"publisher_id": 43'))
        with self.assertRaisesRegex(ValueError, "publisher"):
            self.run_setup()

    def test_private_config_and_collision(self):
        self.config_path.chmod(0o644)
        with self.assertRaisesRegex(ValueError, "owner-only"):
            self.run_setup()
        self.config_path.chmod(0o600)
        self.run_setup()
        launcher = self.home / "bin/ralph-mcp"
        launcher.write_text("do not overwrite")
        with self.assertRaisesRegex(ValueError, "launcher"):
            self.run_setup()
        self.assertEqual(launcher.read_text(), "do not overwrite")

    def test_existing_unresolved_intent_is_preserved(self):
        self.run_setup()
        intent = self.home / "pr-review-state/intent.json"
        intent.write_text("unresolved")
        self.run_setup()
        self.assertEqual(intent.read_text(), "unresolved")

    def test_stack_start_is_explicit_and_non_recreating(self):
        with patch.object(ralph_setup.subprocess, "run") as run:
            self.run_setup()
            run.assert_not_called()
            self.run_setup(start_stack=True)
            command = run.call_args.args[0]
            self.assertEqual(command[:3], ["docker", "compose", "--env-file"])
            self.assertEqual(command[-5:], ["-d", "--wait", "--wait-timeout", "240", "--no-recreate"])
            self.assertEqual((self.home / "stack.env").stat().st_mode & 0o777, 0o600)

    def test_native_and_google_boundaries_capture_and_select_profiles(self):
        response = subprocess.CompletedProcess([], 0, stdout='{"ok":true}', stderr="secret")
        with patch.object(ralph_setup.subprocess, "run", return_value=response) as run, \
             patch.object(ralph_setup.shutil, "which", return_value="/bin/gws"), \
             patch.dict(os.environ, {"HOME": "/terminal", "USER": "terminal",
                                     "LOGNAME": "terminal", "PATH": "/terminal/bin",
                                     "GOOGLE_WORKSPACE_CLI_CLIENT_ID": "unrelated",
                                     "GOOGLE_WORKSPACE_CLI_TOKEN": "terminal-token",
                                     "GOOGLE_APPLICATION_CREDENTIALS": "/terminal/credentials"}):
            cli = ralph_setup.native_cli(str(self.cli_path), "ralph", self.workspace)
            cli("agent", "create", "--custom-env-stdin", stdin='{"secret":"value"}')
            self.assertEqual(run.call_args.kwargs["input"], '{"secret":"value"}')
            self.assertNotIn('{"secret":"value"}', run.call_args.args[0])
            ralph_setup.google_cli("/private/gmail", "auth", "status")
            self.assertEqual(run.call_args.kwargs["env"]["GOOGLE_WORKSPACE_CLI_CONFIG_DIR"],
                             "/private/gmail")
            self.assertNotIn("GOOGLE_WORKSPACE_CLI_CLIENT_ID", run.call_args.kwargs["env"])
            account = pwd.getpwuid(os.getuid())
            self.assertEqual(run.call_args.kwargs["env"], {
                "PATH": str(Path("/bin/gws").resolve().parent) + os.pathsep + os.defpath,
                "HOME": account.pw_dir, "USER": account.pw_name, "LOGNAME": account.pw_name,
                "GOOGLE_WORKSPACE_CLI_CONFIG_DIR": "/private/gmail",
            })
            self.assertEqual(run.call_args.kwargs["cwd"], "/")
            self.assertNotIn("/private/gmail", run.call_args.args[0])

    def test_google_preflight_uses_the_job_environment_not_terminal_credentials(self):
        account = pwd.getpwuid(os.getuid())
        terminal = {"HOME": "/terminal", "USER": "terminal", "LOGNAME": "terminal",
                    "PATH": "/terminal/bin", "GOOGLE_WORKSPACE_CLI_CLIENT_ID": "terminal-only",
                    "SOME_TOKEN": "terminal-token"}
        def terminal_only(argv, **kwargs):
            if kwargs["env"].get("HOME") == "/terminal":
                return subprocess.CompletedProcess(argv, 0, '{"ok":true}', "")
            raise subprocess.CalledProcessError(1, argv)

        with patch.dict(os.environ, terminal), \
             patch.object(ralph_setup, "native_cli", return_value=self.cli), \
             patch.object(ralph_setup, "github_user", return_value={"login": "publisher", "id": 42}), \
             patch.object(ralph_setup, "import_workspace"), \
             patch.object(ralph_setup, "prepare_integrations",
                          side_effect=lambda cli, gws, workspace, runtime, google:
                              (gws(google["gmail_dir"], "auth", "status"), self.integrated)[1]), \
             patch.object(ralph_setup.shutil, "which", return_value="/bin/gws"), \
             patch.object(ralph_setup.sys, "platform", "darwin"), \
             patch.object(ralph_setup.subprocess, "run", side_effect=terminal_only) as run:
            with self.assertRaises(ralph_setup.Blocker):
                ralph_setup.setup(self.config_path, self.home)
            preflight_env = run.call_args.kwargs["env"].copy()
            self.assertFalse((self.home / "correspondence-config/gmail.plist").exists())
        self.run_setup()
        job = plistlib.loads((self.home / "correspondence-config/gmail.plist").read_bytes())
        self.assertEqual(preflight_env.pop("GOOGLE_WORKSPACE_CLI_CONFIG_DIR"), "/private/gmail")
        self.assertEqual(preflight_env, job["EnvironmentVariables"])
        self.assertEqual(preflight_env["HOME"], account.pw_dir)

    def test_google_auth_overrides_remain_blocked_by_setup(self):
        for key in ("GOOGLE_WORKSPACE_CLI_TOKEN", "GOOGLE_WORKSPACE_CLI_CREDENTIALS_FILE",
                    "GOOGLE_APPLICATION_CREDENTIALS"):
            with self.subTest(key=key), patch.dict(os.environ, {key: "terminal-only"}), \
                 patch.object(ralph_setup, "native_cli") as native:
                with self.assertRaises(ralph_setup.Blocker):
                    ralph_setup.setup(self.config_path, self.home)
                native.assert_not_called()

    def test_root_dotenv_blocks_google_preflight(self):
        with patch.object(ralph_setup.os.path, "lexists", return_value=True), \
             patch.object(ralph_setup, "run_json") as run:
            with self.assertRaises(ralph_setup.Blocker):
                ralph_setup.google_cli("/private/gmail", "auth", "status")
            run.assert_not_called()

    def test_release_is_stable_after_checkout_changes_and_conflicts_fail_closed(self):
        root = self.base / "checkout"
        (root / "bootstrap").mkdir(parents=True)
        for name in (*MODULES, "ralph_jobs.py"):
            (root / "bootstrap" / name).write_bytes((ralph_setup.ROOT / "bootstrap" / name).read_bytes())
        with patch.object(ralph_setup, "ROOT", root):
            self.run_setup()
            release = release_for(self.home, root)
            installed = {name: (release / "bootstrap" / name).read_bytes() for name in MODULES}
            job_path = self.home / "correspondence-config/gmail.plist"
            job = job_path.read_bytes()
            self.assertEqual(plistlib.loads(job)["WorkingDirectory"], str(release))
            (root / "bootstrap/gmail_intake.py").write_text("changed checkout")
            self.assertEqual({name: (release / "bootstrap" / name).read_bytes() for name in MODULES}, installed)
            self.assertEqual(job_path.read_bytes(), job)
            with self.assertRaises(ralph_setup.Blocker):
                self.run_setup()
            self.assertEqual(job_path.read_bytes(), job)
            self.assertFalse((self.home / "gmail-intake-state").exists())
            self.assertFalse((self.home / "chat-intake-state").exists())

    def test_installed_source_conflict_is_rejected(self):
        self.run_setup()
        release = release_for(self.home, ralph_setup.ROOT)
        path = release / "bootstrap/gmail_intake.py"
        path.write_text("unexpected")
        with self.assertRaises(ralph_setup.Blocker):
            self.run_setup()
        self.assertEqual(path.read_text(), "unexpected")

    def test_changed_setup_profile_does_not_retarget_existing_jobs(self):
        self.run_setup()
        path = self.home / "correspondence-config/gmail.plist"
        job = path.read_bytes()
        self.config["profile"] = "another"
        self.config_path.write_text(json.dumps(self.config))
        with self.assertRaises(ralph_setup.Blocker):
            self.run_setup()
        self.assertEqual(path.read_bytes(), job)

    def test_installed_source_symlink_and_unsafe_mode_are_rejected(self):
        self.run_setup()
        path = release_for(self.home, ralph_setup.ROOT) / "bootstrap/gmail_intake.py"
        path.chmod(0o644)
        with self.assertRaises(ralph_setup.Blocker):
            self.run_setup()
        path.unlink()
        path.symlink_to(ralph_setup.ROOT / "bootstrap/gmail_intake.py")
        with self.assertRaises(ralph_setup.Blocker):
            self.run_setup()
        self.assertTrue(path.is_symlink())

    def test_unexpected_release_file_is_rejected(self):
        self.run_setup()
        release = release_for(self.home, ralph_setup.ROOT)
        extra = release / "bootstrap.py"
        extra.write_text("unexpected")
        with self.assertRaises(ralph_setup.Blocker):
            self.run_setup()
        self.assertEqual(extra.read_text(), "unexpected")

    def test_release_directory_symlink_is_rejected(self):
        self.home.mkdir(mode=0o700)
        target = self.base / "elsewhere"
        target.mkdir(mode=0o700)
        (self.home / "releases").symlink_to(target)
        with self.assertRaises(ralph_setup.Blocker):
            self.run_setup()
        self.assertFalse(list(target.iterdir()))

    def test_installed_modules_load_from_the_release(self):
        self.run_setup()
        alternate = self.base / "alternate" / "bootstrap"
        alternate.mkdir(parents=True)
        (alternate / "__init__.py").write_text("raise RuntimeError('unexpected bootstrap package')\n")
        for channel in ("gmail", "chat"):
            job = plistlib.loads((self.home / f"correspondence-config/{channel}.plist").read_bytes())
            argv = job["ProgramArguments"]
            command = argv[:argv.index("-m") + 2] + ["--help"]
            result = subprocess.run(command, cwd=job["WorkingDirectory"],
                                    env={**job["EnvironmentVariables"], "PYTHONPATH": str(alternate.parent)},
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_installed_scan_runner_records_summary_without_changing_intake(self):
        self.run_setup()
        job = plistlib.loads((self.home / "correspondence-config/chat.plist").read_bytes())
        args = job["ProgramArguments"]
        argv = args[:args.index("--") + 1] + [
            ralph_setup.sys.executable, "-c", 'print(\'{"candidates":1,"admitted":1}\')',
        ]
        subprocess.run(argv, cwd=job["WorkingDirectory"], env=job["EnvironmentVariables"],
                       check=True, capture_output=True)
        record = json.loads((self.home / "scan-status/chat.json").read_bytes())
        self.assertEqual(record["counts"], {"admitted": 1, "candidates": 1})
        self.assertEqual(record["last_success"], record["last_attempt"])
        self.assertFalse((self.home / "chat-intake-state").exists())

    def test_google_failure_is_redacted(self):
        with patch.object(ralph_setup, "native_cli", return_value=self.cli), \
             patch.object(ralph_setup, "github_user", return_value={"login": "publisher", "id": 42}), \
             patch.object(ralph_setup, "import_workspace"), \
             patch.object(ralph_setup, "prepare_integrations",
                          side_effect=ValueError("private@example.invalid secret")), \
             patch.object(ralph_setup.shutil, "which", return_value="/bin/tool"), \
             patch.object(ralph_setup.sys, "platform", "darwin"):
            with self.assertRaises(ValueError) as error:
                ralph_setup.setup(self.config_path, self.home)
        self.assertNotIn("secret", str(error.exception))
        self.assertNotIn("private@example.invalid", str(error.exception))

    def test_incomplete_integration_result_stops_before_preparing_jobs(self):
        for result in (None, {}, {**self.integrated, "status": "pending"},
                       {**self.integrated, "roles": {}},
                       {**self.integrated, "roles": {**self.roles, "chat_triage": "not-a-uuid"}},
                       {**self.integrated, "roles": {**self.roles, "chat_triage": self.roles["correspondence"]}},
                       {**self.integrated, "label_id": "../unsafe"},
                       {**self.integrated, "identity_space": "invalid"}):
            with self.subTest(result=result), \
                 patch.object(ralph_setup, "native_cli", return_value=self.cli), \
                 patch.object(ralph_setup, "github_user", return_value={"login": "publisher", "id": 42}), \
                 patch.object(ralph_setup, "import_workspace"), \
                 patch.object(ralph_setup, "prepare_integrations", return_value=result), \
                 patch.object(ralph_setup.shutil, "which", side_effect=lambda name: "/bin/" + name), \
                 patch.object(ralph_setup.sys, "platform", "darwin"):
                with self.assertRaises(ralph_setup.Blocker):
                    ralph_setup.setup(self.config_path, self.home)
            self.assertFalse((self.home / "correspondence-config").exists())

    def test_correspondence_collision_is_not_overwritten(self):
        self.run_setup()
        path = self.home / "correspondence-config/chat.json"
        path.write_text("unexpected")
        with self.assertRaises(ralph_setup.Blocker):
            self.run_setup()
        self.assertEqual(path.read_text(), "unexpected")

    def test_correspondence_symlink_is_not_followed(self):
        self.run_setup()
        path = self.home / "correspondence-config/gmail.plist"
        path.unlink()
        path.symlink_to(self.config_path)
        with self.assertRaises(ralph_setup.Blocker):
            self.run_setup()
        self.assertTrue(path.is_symlink())

    def test_correspondence_file_with_unsafe_mode_is_rejected(self):
        self.run_setup()
        path = self.home / "correspondence-config/gmail.json"
        content = path.read_bytes()
        path.chmod(0o644)
        with self.assertRaises(ralph_setup.Blocker):
            self.run_setup()
        self.assertEqual(path.read_bytes(), content)

if __name__ == "__main__":
    unittest.main()
