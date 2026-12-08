from pathlib import Path
import unittest
from zipfile import ZipFile

from bootstrap import hindsight_handoffs as handoffs


class NativeWorkspace:
    def __init__(self):
        self.roles = [
            "Correspondence Agent", "Chat Message Triage Agent", "PR Maintainer",
            "Chief Technology Officer", "DevOps Engineer", "Writer", "Technical Writer",
            "Code Reviewer", "Gmail Intake Agent",
        ]
        self.agents = [{"id": f"agent-{i}", "workspace_id": "ws", "name": name}
                       for i, name in enumerate(self.roles)]
        self.skills = []
        self.bindings = {"agent-0": [{"id": "existing", "enabled": True}]}
        self.members = [{"workspace_id": "ws", "user_id": "owner", "role": "owner"}]
        self.writes = []

    def __call__(self, *args):
        if args == ("workspace", "list"):
            return [{"id": "ws"}]
        if args == ("user", "profile", "get"):
            return {"id": "owner"}
        if args == ("workspace", "member", "list", "ws"):
            return self.members
        if args[:2] == ("agent", "list"):
            return self.agents
        if args[:2] == ("skill", "list"):
            return self.skills
        if args[:2] == ("skill", "get"):
            return next(skill for skill in self.skills if skill["id"] == args[2])
        if args[:3] == ("agent", "skills", "list"):
            return self.bindings.get(args[3], [])
        self.writes.append(args)
        if args[:2] == ("skill", "import"):
            with ZipFile(Path(args[args.index("--file") + 1])) as bundle:
                content = bundle.read("SKILL.md").decode()
            name = next(line[6:] for line in content.splitlines() if line.startswith("name: "))
            skill = {"id": f"skill-{len(self.skills)}", "name": name, "content": content, "files": []}
            self.skills.append(skill)
            return {"skill": skill}
        if args[:3] == ("agent", "skills", "add"):
            self.bindings.setdefault(args[3], []).append({"id": args[5], "enabled": True})
            return {}
        raise AssertionError(args)


class HandoffsTest(unittest.TestCase):
    def test_preview_and_idempotent_enrollment_preserve_other_assignments(self):
        cli = NativeWorkspace()
        before = handoffs.configure(cli, "ws")
        self.assertEqual(before["mode"], "preview")
        self.assertEqual(before["changes"], {"imports": 2, "bindings": 6})
        self.assertEqual(before["roles"]["ralph-decision-candidate"],
                         cli.roles[:3])
        self.assertEqual(before["roles"]["ralph-decision-memory"], cli.roles[3:6])
        self.assertEqual(cli.writes, [])
        handoffs.configure(cli, "ws", apply=True)
        self.assertEqual(len(cli.writes), 8)
        self.assertEqual(cli.bindings["agent-0"][0]["id"], "existing")
        for i in range(6, len(cli.roles)):
            self.assertNotIn(f"agent-{i}", cli.bindings)
        cli.writes.clear()
        self.assertEqual(handoffs.configure(cli, "ws")["changes"], {"imports": 0, "bindings": 0})
        handoffs.configure(cli, "ws", apply=True)
        self.assertEqual(cli.writes, [])

    def test_does_not_substitute_technical_writer_for_missing_writer(self):
        cli = NativeWorkspace()
        cli.agents[5]["archived_at"] = "fixture"
        plan = handoffs.configure(cli, "ws", apply=True)
        self.assertFalse(plan["writer_present"])
        self.assertNotIn("agent-6", cli.bindings)

    def test_invalid_boundary_or_drift_stops_before_any_write(self):
        for case in ("second_member", "foreign_agent", "drifted_skill", "disabled_skill"):
            with self.subTest(case=case):
                cli = NativeWorkspace()
                if case == "second_member":
                    cli.members.append({"user_id": "other", "role": "member"})
                elif case == "foreign_agent":
                    cli.agents[2]["workspace_id"] = "other"
                else:
                    handoffs.configure(cli, "ws", apply=True)
                    cli.writes.clear()
                    if case == "drifted_skill":
                        cli.skills[0]["content"] = "different local guidance"
                    else:
                        cli.bindings["agent-0"][-1]["enabled"] = False
                with self.assertRaises(ValueError):
                    handoffs.configure(cli, "ws", apply=True)
                self.assertEqual(cli.writes, [])

    def test_does_not_report_success_after_uncertain_binding(self):
        native = NativeWorkspace()

        def cli(*args):
            if args[:3] == ("agent", "skills", "add"):
                native.writes.append(args)
                return {}
            return native(*args)

        with self.assertRaisesRegex(ValueError, "binding was not confirmed"):
            handoffs.configure(cli, "ws", apply=True)
        self.assertEqual(sum(args[:3] == ("agent", "skills", "add") for args in native.writes), 1)


if __name__ == "__main__":
    unittest.main()
