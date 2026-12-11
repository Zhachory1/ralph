"""Check private local configuration and the native Multica Compose stack."""

import importlib.util
import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]


class PrivateConfigurationTest(unittest.TestCase):
    def load_setup(self):
        spec = importlib.util.spec_from_file_location(
            "multica_setup", ROOT / "bootstrap/multica_setup.py",
        )
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_initialization_writes_private_random_secrets(self):
        with tempfile.TemporaryDirectory() as temp:
            file = self.load_setup().initialize(Path(temp) / "instance")
            values = dict(line.split("=", 1) for line in file.read_text().splitlines())
            self.assertEqual(stat.S_IMODE(file.stat().st_mode), 0o600)
            for name in ("MULTICA_DB_PASSWORD", "MULTICA_JWT_SECRET"):
                self.assertRegex(values[name], r"^[0-9a-f]{64}$")
            self.assertNotEqual(values["MULTICA_DB_PASSWORD"], values["MULTICA_JWT_SECRET"])
            self.assertEqual(values["MULTICA_WEB_PORT"], "3001")
            self.assertEqual(values["MULTICA_API_PORT"], "8081")

    def test_initialization_does_not_replace_existing_configuration(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            file = home / "stack.env"
            file.write_text("EXISTING_CONFIGURATION=keep\n")
            file.chmod(0o600)
            self.assertEqual(self.load_setup().initialize(home), file)
            self.assertEqual(file.read_text(), "EXISTING_CONFIGURATION=keep\n")

    def test_rejects_home_in_a_git_worktree_before_writing(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / ".git").write_text("gitdir: /example/worktree\n")
            home = root / "private"
            with self.assertRaisesRegex(ValueError, "outside Git"):
                self.load_setup().initialize(home)
            self.assertFalse(home.exists())

    def test_rejects_nonprivate_stack_environment_without_replacing_it(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            path = home / "stack.env"
            path.write_text("keep\n")
            path.chmod(0o644)
            setup = self.load_setup()
            with self.assertRaisesRegex(ValueError, "owner-only"):
                setup.initialize(home)
            self.assertEqual(path.read_text(), "keep\n")
            path.unlink()
            path.symlink_to(home / "missing")
            with self.assertRaisesRegex(ValueError, "owner-only"):
                setup.initialize(home)
            self.assertTrue(path.is_symlink())
            self.assertFalse(path.exists())

    def test_rejects_nonprivate_setup_directory(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp) / "shared"
            home.mkdir(mode=0o755)
            with self.assertRaisesRegex(ValueError, "owner-only"):
                self.load_setup().initialize(home)
            self.assertFalse((home / "stack.env").exists())

    def test_interrupted_initialization_does_not_publish_a_partial_file(self):
        setup = self.load_setup()
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp) / "instance"
            with patch.object(setup.secrets, "token_hex",
                              side_effect=["0" * 64, OSError("generation interrupted")]):
                with self.assertRaisesRegex(OSError, "interrupted"):
                    setup.initialize(home)
            self.assertFalse((home / "stack.env").exists())
            self.assertTrue(setup.initialize(home).is_file())


class NativeComposeTest(unittest.TestCase):
    def test_stack_is_pinned_private_persistent_and_separate_from_paperclip(self):
        env = dict(os.environ, MULTICA_DB_PASSWORD="example-not-a-real-password",
                   MULTICA_JWT_SECRET="example-not-a-real-jwt-secret",
                   MULTICA_WEB_PORT="3001", MULTICA_API_PORT="8081")
        result = subprocess.run(
            ["docker", "compose", "--env-file", os.devnull,
             "-f", str(ROOT / "compose/multica.yaml"), "config", "--format", "json"],
            env=env, capture_output=True, text=True, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        config = json.loads(result.stdout)
        self.assertEqual(config["name"], "ralph-multica")
        services = config["services"]
        self.assertEqual(set(services), {"postgres", "backend", "frontend"})
        self.assertNotIn("ports", services["postgres"])
        for service in services.values():
            self.assertRegex(service["image"], r"@sha256:[0-9a-f]{64}$")
            self.assertTrue(service["volumes"] if "volumes" in service else service["healthcheck"])
        for name, port in (("backend", "8081"), ("frontend", "3001")):
            self.assertEqual(services[name]["ports"][0]["host_ip"], "127.0.0.1")
            self.assertEqual(services[name]["ports"][0]["published"], port)
        backend = services["backend"]["environment"]
        self.assertEqual(backend["APP_ENV"], "production")
        self.assertEqual(backend["DO_NOT_TRACK"], "true")
        self.assertNotIn("MULTICA_DEV_VERIFICATION_CODE", backend)
        self.assertEqual(services["frontend"]["environment"]["REMOTE_API_URL"], "http://backend:8080")
        self.assertEqual(len(config["volumes"]), 2)


    def render_backend(self, **extra):
        env = dict(os.environ, MULTICA_DB_PASSWORD="example-not-a-real-password",
                   MULTICA_JWT_SECRET="example-not-a-real-jwt-secret", **extra)
        result = subprocess.run(
            ["docker", "compose", "--env-file", os.devnull,
             "-f", str(ROOT / "compose/multica.yaml"), "config", "--format", "json"],
            env=env, capture_output=True, text=True, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)["services"]["backend"]["environment"]

    def test_public_url_is_optional_and_adds_its_origin_without_dropping_localhost(self):
        local = self.render_backend()
        self.assertEqual(local["FRONTEND_ORIGIN"], "http://localhost:3001")
        self.assertEqual(local["MULTICA_APP_URL"], "http://localhost:3001")
        self.assertEqual(local["CORS_ALLOWED_ORIGINS"], "http://localhost:3001,http://127.0.0.1:3001")
        public = self.render_backend(MULTICA_PUBLIC_URL="https://multica.example.com")
        self.assertEqual(public["FRONTEND_ORIGIN"], "https://multica.example.com")
        self.assertEqual(public["MULTICA_APP_URL"], "https://multica.example.com")
        self.assertEqual(public["CORS_ALLOWED_ORIGINS"],
                         "https://multica.example.com,http://localhost:3001,http://127.0.0.1:3001")
        self.assertEqual(public["MULTICA_DAEMON_SERVER_URL"], "http://localhost:8081")

    def test_email_settings_are_optional_and_pass_through_to_the_backend(self):
        off = self.render_backend()
        self.assertEqual(off["RESEND_API_KEY"], "")
        self.assertEqual(off["RESEND_FROM_EMAIL"], "noreply@multica.ai")
        on = self.render_backend(RESEND_API_KEY="re_example_not_a_real_key",
                                 RESEND_FROM_EMAIL="Ralph <noreply@example.invalid>")
        self.assertEqual(on["RESEND_API_KEY"], "re_example_not_a_real_key")
        self.assertEqual(on["RESEND_FROM_EMAIL"], "Ralph <noreply@example.invalid>")

if __name__ == "__main__":
    unittest.main()
