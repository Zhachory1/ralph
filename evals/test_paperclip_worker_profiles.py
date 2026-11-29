"""Test the direct reviewer's narrow primary-agent permissions."""

import json
import unittest

from bootstrap.paperclip_worker_profiles import reviewer_profile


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
        self.assertIn({"action": "edit", "resource": ".ralph/*/result.json", "effect": "allow"}, rules)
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


if __name__ == "__main__":
    unittest.main()
