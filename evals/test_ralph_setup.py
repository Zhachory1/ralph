"""Offline checks for the default setup facade."""

import json
import os
from pathlib import Path
import pwd
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from bootstrap import ralph_setup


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
        self.runtimes = [{"id": self.runtime, "workspace_id": self.workspace,
                           "provider": "opencode", "status": "online", "name": "local",
                           "daemon_id": "local-daemon"}]
        self.server_url = "http://localhost:8081"
        self.calls = []

    def cli(self, *args):
        self.calls.append(args)
        return {
            ("workspace", "list"): [{"id": self.workspace, "slug": "ralph"}],
            ("user", "profile", "get"): {"id": self.owner},
            ("workspace", "member", "list", self.workspace):
                [{"user_id": self.owner, "role": "owner"}],
            ("daemon", "status"): {"status": "running", "daemon_id": "local-daemon",
                                   "server_url": self.server_url},
            ("runtime", "list"): self.runtimes,
            ("project", "list"): [{"id": self.project, "title": "Ralph"}],
            ("agent", "list", "--include-archived"):
                [{"id": self.cto, "name": "Chief Technology Officer"}],
        }[args]

    def run_setup(self, start_stack=False):
        with patch.object(ralph_setup, "native_cli", return_value=self.cli), \
             patch.object(ralph_setup, "github_user", return_value={"login": "publisher", "id": 42}), \
             patch.object(ralph_setup, "import_workspace") as importer, \
             patch.object(ralph_setup, "prepare_integrations") as integrations, \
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
        self.assertTrue((self.home / "pr-review-discovery.plist").exists())
        self.assertTrue((self.home / "pr-maintenance-discovery.plist").exists())
        self.run_setup()
        self.assertEqual(launcher.read_text(), content)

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
             patch.object(ralph_setup, "import_workspace"), \
             patch.object(ralph_setup, "google_cli", provider), \
             patch.object(ralph_setup.shutil, "which", side_effect=lambda name: "/bin/" + name), \
             patch.object(ralph_setup.sys, "platform", "darwin"):
            prepared = ralph_setup.setup(self.config_path, self.home)
            native.writes.clear()
            self.assertEqual(ralph_setup.setup(self.config_path, self.home), prepared)

        self.assertEqual(set(prepared["components"]), {"mcp", "pr_review", "pr_maintenance", "gmail", "chat"})
        self.assertEqual(len(native.agents), 5)
        self.assertEqual({p["title"] for p in native.pilots.values()},
                         {"Ralph Gmail intake", "Ralph Chat intake"})
        self.assertTrue(all(p["status"] == "paused" for p in native.pilots.values()))
        self.assertFalse(native.writes)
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
             patch.object(ralph_setup.shutil, "which", return_value="/bin/gws"):
            cli = ralph_setup.native_cli(str(self.cli_path), "ralph", self.workspace)
            cli("agent", "create", "--custom-env-stdin", stdin='{"secret":"value"}')
            self.assertEqual(run.call_args.kwargs["input"], '{"secret":"value"}')
            self.assertNotIn('{"secret":"value"}', run.call_args.args[0])
            ralph_setup.google_cli("/private/gmail", "auth", "status")
            self.assertEqual(run.call_args.kwargs["env"]["GOOGLE_WORKSPACE_CLI_CONFIG_DIR"],
                             "/private/gmail")
            self.assertNotIn("/private/gmail", run.call_args.args[0])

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

    def test_report_exact_sanitized_integration_recovery(self):
        recovery = ralph_setup.IntegrationRecovery("checkpoint", self.project, "gmail_intake_state")
        with patch.object(ralph_setup, "native_cli", return_value=self.cli), \
             patch.object(ralph_setup, "github_user", return_value={"login": "publisher", "id": 42}), \
             patch.object(ralph_setup, "import_workspace"), \
             patch.object(ralph_setup, "prepare_integrations", side_effect=recovery), \
             patch.object(ralph_setup.shutil, "which", side_effect=lambda name: "/bin/" + name), \
             patch.object(ralph_setup.sys, "platform", "darwin"):
            with self.assertRaises(ralph_setup.Blocker) as context:
                ralph_setup.setup(self.config_path, self.home)
        self.assertEqual(str(context.exception), str(recovery))

if __name__ == "__main__":
    unittest.main()
