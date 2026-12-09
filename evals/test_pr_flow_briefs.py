"""The Fleet Bar's PR flow in the agent briefs that open or push to PRs."""

from pathlib import Path
import unittest

from bootstrap.ralph_integrations import instructions

STAGES = Path(__file__).resolve().parents[1] / "agents" / "stages"


def stage(name):
    return " ".join((STAGES / (name + ".md")).read_text().split())


class FleetPrFlowTest(unittest.TestCase):
    def test_implement_opens_prs_body_first_after_a_single_push_and_green_checks(self):
        text = stage("implement")
        for phrase in ("Fleet-scored repositories", "Write the PR body first",
                       "Class: X0-X4", "Measurement:", "Adversarial review:", "Opener review:",
                       "Feature flags: none because", "default branch's validator, not the branch copy",
                       "check-pr-fleet-readiness.py", "push the branch once", "not even as a draft",
                       "every check on the pushed commit has passed", "gh pr create --body-file",
                       "ready for review", "do not push again unless a finding needs a fix",
                       "resolve every review thread"):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, text)

    def test_a_check_that_only_starts_after_opening_is_flagged_not_skipped(self):
        self.assertIn("only starts after opening", stage("implement"))
        self.assertIn("rather than skipping it", stage("implement"))

    def test_repair_roles_batch_pushes_after_the_automated_review_and_resolve_threads(self):
        for name, text in (("maintain stage", stage("maintain")),
                           ("pr maintainer", " ".join(instructions("pr_maintainer").split()))):
            with self.subTest(role=name):
                self.assertIn("After an automated review reports", text)
                self.assertIn("do not push again unless a finding needs a fix", text)
                self.assertIn("one push", text)
                self.assertIn("resolve every review thread", text)
                self.assertIn("fresh automated review", text)

    def test_publication_limits_and_existing_rules_are_kept(self):
        pm = " ".join(instructions("pr_maintainer").split())
        for phrase in ("Never push, post or resolve threads without explicit task or standing publication authority",
                       "`publish=false` forbids all those writes", "do not steal a feature issue",
                       "rewrite published history or merge"):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, pm)
        self.assertIn("Never merge or bypass branch protections", stage("maintain"))
        self.assertIn("do not rebase published history, force-push, or merge a PR", stage("implement"))


if __name__ == "__main__":
    unittest.main()
