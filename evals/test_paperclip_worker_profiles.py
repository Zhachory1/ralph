"""Test the direct reviewer's narrow primary-agent permissions."""

import contextlib
import io
import json
import unittest

from bootstrap import paperclip_worker_profiles as profiles
from bootstrap.paperclip_worker_profiles import maintainer_profile, reviewer_profile


class ReviewerProfileTest(unittest.TestCase):
    def test_profile_denies_shell_and_subagents_except_fixed_helper_calls(self):
        text = reviewer_profile("/usr/bin/python3", "/ralph/bootstrap/paperclip_direct.py", "/private/review.json")
        frontmatter, system = text.split("---\n", 2)[1:]
        config = json.loads(frontmatter)
        self.assertEqual(config["mode"], "primary")
        self.assertTrue(system.strip())
        rules = config["permissions"]
        self.assertIn({"action": "subagent", "resource": "*", "effect": "deny"}, rules)
        self.assertIn({"action": "edit", "resource": "*", "effect": "deny"}, rules)
        self.assertEqual([rule["resource"] for rule in rules if rule["action"] == "edit"
                          and rule["effect"] == "allow"], [".ralph/direct-review-result.json"])
        self.assertIn({"action": "external_directory", "resource": "*", "effect": "deny"}, rules)
        self.assertIn({"action": "shell", "resource": "*", "effect": "deny"}, rules)
        allowed = [rule["resource"] for rule in rules if rule["action"] == "shell" and rule["effect"] == "allow"]
        self.assertEqual(allowed, [
            "/usr/bin/python3 /ralph/bootstrap/paperclip_direct.py begin --review-config /private/review.json",
            "/usr/bin/python3 /ralph/bootstrap/paperclip_direct.py record-result --review-config /private/review.json",
        ])
        self.assertTrue(all("*" not in command and "?" not in command for command in allowed))

    def test_untrusted_command_path_is_rejected(self):
        for path in ("/private/review*.json", "/private/x;echo", "relative", "/private/../other"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                reviewer_profile("/usr/bin/python3", "/ralph/bootstrap/paperclip_direct.py", path)

class MaintainerProfileTest(unittest.TestCase):
    def test_maintainer_executes_without_subagents_or_changing_shell_authority(self):
        text = maintainer_profile()
        frontmatter, system = text.split("---\n", 2)[1:]
        config = json.loads(frontmatter)
        self.assertEqual(config["mode"], "primary")
        self.assertEqual(config["permissions"], [
            {"action": "subagent", "resource": "*", "effect": "deny"},
        ])
        self.assertIn("trusted helper", system)
        self.assertIn("normal pr review", system.casefold())
        self.assertNotIn("independent review", system)
        self.assertNotIn("pre-push", system)
        self.assertIn("Do not merge", system)


class ProfileRendererTest(unittest.TestCase):
    def test_reviewer_cli_renders_offline_with_fixed_command_paths(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            status = profiles.main([
                "reviewer", "--python", "/usr/bin/python3",
                "--helper", "/ralph/bootstrap/paperclip_direct.py", "--config", "/private/review.json",
            ])
        self.assertEqual(status, 0)
        self.assertEqual(output.getvalue(), reviewer_profile(
            "/usr/bin/python3", "/ralph/bootstrap/paperclip_direct.py", "/private/review.json"))

    def test_maintainer_cli_renders_without_runtime_credentials(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            status = profiles.main(["maintainer"])
        self.assertEqual(status, 0)
        self.assertEqual(output.getvalue(), maintainer_profile())

    def test_maintenance_reviewer_cli_role_is_rejected(self):
        error = io.StringIO()
        with contextlib.redirect_stderr(error), self.assertRaises(SystemExit) as raised:
            profiles.main(["maintenance-reviewer"])
        self.assertEqual(raised.exception.code, 2)
        self.assertIn("usage:", error.getvalue())


if __name__ == "__main__":
    unittest.main()
