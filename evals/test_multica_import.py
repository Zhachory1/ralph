"""Offline checks for the native Multica bootstrap CLI boundary."""

import json
from contextlib import redirect_stdout
import hashlib
from io import StringIO
import subprocess
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from bootstrap import multica_import


class FakeCLI:
    def __init__(self):
        self.agents = []
        self.statuses = []
        self.workflows = []
        self.projects = []
        self.skills = []
        self.writes = []

    def __call__(self, *args):
        command = args[:2]
        if command == ("workspace", "list"):
            return [{"id": "ws"}]
        if command == ("runtime", "list"):
            return [{"id": "rt", "workspace_id": "ws", "provider": "opencode"}]
        if command == ("project", "list") and "--archived" in args:
            return [p for p in self.projects if p.get("archived_at")]
        if args[1] == "list":
            return getattr(self, args[0].replace("issue-status", "statuses") +
                           ("s" if args[0] in ("agent", "workflow", "project", "skill") else ""))
        if command == ("agent", "get"):
            return next(a for a in self.agents if a["id"] == args[2])
        if command == ("skill", "get"):
            return next(s for s in self.skills if s["id"] == args[2])
        if command == ("workflow", "get"):
            return next(w for w in self.workflows if w["id"] == args[2])
        if command == ("project", "get"):
            return next(p for p in self.projects if p["id"] == args[2])
        if args[:3] == ("project", "workflow", "set"):
            self.writes.append(args)
            project = next(p for p in self.projects if p["id"] == args[3])
            project["workflow_id"] = args[4]
            return project
        self.writes.append(args)
        flags = dict(zip(args[2::2], args[3::2]))
        if command == ("agent", "create"):
            obj = {"id": "a" + str(len(self.agents)), "name": flags["--name"],
                   "runtime_id": flags["--runtime-id"], "model": flags["--model"],
                   "thinking_level": flags.get("--thinking-level", ""),
                   "instructions": flags["--instructions"], "permission_mode": "private",
                   "max_concurrent_tasks": 1}
            self.agents.append(obj)
        elif command == ("issue-status", "create"):
            obj = {k[2:].replace("-", "_"): v for k, v in flags.items()}
            if obj["category"] == "started":
                obj["category"] = "in_progress"
            obj["id"] = obj["key"]
            self.statuses.append(obj)
        elif command == ("workflow", "create"):
            obj = {"id": "wf", "name": flags["--name"],
                   "steps": json.loads(Path(flags["--steps-file"]).read_text())}
            for step in obj["steps"]:
                if "instructions" in step:
                    step["instructions"] = step["instructions"].strip()
            self.workflows.append(obj)
        elif command == ("project", "create"):
            obj = {"id": "p", "title": flags["--title"],
                   "description": flags["--description"], "workflow_id": None}
            self.projects.append(obj)
        elif command == ("skill", "import"):
            with ZipFile(flags["--file"]) as archive:
                files = {n: archive.read(n).decode() for n in archive.namelist()}
            content = files.pop("SKILL.md")
            name = next(line[6:].strip() for line in content.splitlines()
                        if line.startswith("name: "))
            obj = {"id": "s" + str(len(self.skills)), "name": name, "content": content,
                   "files": [{"path": p, "content": c} for p, c in files.items()]}
            self.skills.append(obj)
            return {"status": "imported", "skill": obj}
        else:
            raise AssertionError(args)
        return obj


class ImportTest(unittest.TestCase):
    def setUp(self):
        output = redirect_stdout(StringIO())
        output.__enter__()
        self.addCleanup(output.__exit__, None, None, None)

    def test_import_and_reuse(self):
        cli = FakeCLI()
        multica_import.import_workspace(cli, "ws", "rt")
        self.assertEqual(len(cli.agents), 12)
        self.assertEqual(len(cli.skills), 50)
        self.assertEqual({s["category"] for s in cli.statuses}, {"in_progress"})
        self.assertEqual(cli.projects[0]["workflow_id"], "wf")
        steps = {s["status_key"]: s for s in cli.workflows[0]["steps"]}
        self.assertEqual(steps["ralph_maintain"]["back_status_key"], "ralph_review")
        self.assertEqual(steps["ralph_review"]["next_status_key"], "ralph_maintain")
        self.assertEqual(steps["ralph_review"]["handler"]["type"], "agent")
        first = len(cli.writes)
        multica_import.import_workspace(cli, "ws", "rt")
        self.assertEqual(len(cli.writes), first)

    def test_core_roles_receive_handoff_and_closeout_instructions(self):
        cli = FakeCLI()
        multica_import.import_workspace(cli, "ws", "rt")

        for agent in cli.agents:
            with self.subTest(agent=agent["name"]):
                instructions = agent["instructions"]
                self.assertIn("## Handoff and closeout", instructions)
                self.assertIn("exact return", instructions)
                self.assertIn("read the full authoritative brief", instructions)
                self.assertIn("verify that the intended recipient can retrieve", instructions)
                self.assertIn("Read back the comment in the named return thread", instructions)
                self.assertIn("If either receipt is missing, do not advance", instructions)

    def test_public_archive_excludes_uninventoried_files_and_rejects_drift(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            skill = root / "skills/write/example/SKILL.md"
            skill.parent.mkdir(parents=True)
            content = b"---\nname: example\n---\nPublic skill.\n"
            skill.write_bytes(content)
            (skill.parent / "local-note.md").write_text("not inventoried")
            (root / "agents").mkdir()
            (root / "agents/assets.json").write_text(json.dumps({"files": [
                {"path": "skills/write/example/SKILL.md", "sha256": hashlib.sha256(content).hexdigest()},
            ]}))
            with patch.object(multica_import, "ROOT", root):
                self.assertEqual(multica_import.bundled_skills(), {"example": {"SKILL.md": content.decode()}})
                skill.write_text("modified")
                with self.assertRaisesRegex(ValueError, "differs from inventory"):
                    multica_import.bundled_skills()

    def test_rejects_wrong_runtime_before_writes(self):
        cli = FakeCLI()
        with self.assertRaisesRegex(ValueError, "runtime"):
            multica_import.import_workspace(cli, "ws", "wrong")
        self.assertEqual(cli.writes, [])

    def test_a_tuned_concurrency_limit_is_not_a_difference(self):
        cli = FakeCLI()
        multica_import.import_workspace(cli, "ws", "rt")
        first = len(cli.writes)
        for agent in cli.agents:
            agent["max_concurrent_tasks"] = 4
        multica_import.import_workspace(cli, "ws", "rt")
        self.assertEqual(len(cli.writes), first)
        for bad in (0, 51, "4", None):
            with self.subTest(bad=bad):
                cli.agents[0]["max_concurrent_tasks"] = bad
                with self.assertRaisesRegex(ValueError, "agent"):
                    multica_import.import_workspace(cli, "ws", "rt")

    def test_rejects_changed_agent_without_overwrite(self):
        cli = FakeCLI()
        multica_import.import_workspace(cli, "ws", "rt")
        cli.agents[0]["model"] = "human-choice"
        first = len(cli.writes)
        with self.assertRaisesRegex(ValueError, "agent"):
            multica_import.import_workspace(cli, "ws", "rt")
        self.assertEqual(len(cli.writes), first)

    def test_rejects_changed_skill_without_overwrite(self):
        cli = FakeCLI()
        multica_import.import_workspace(cli, "ws", "rt")
        cli.skills[0]["content"] = "human edit"
        first = len(cli.writes)
        with self.assertRaisesRegex(ValueError, "skill"):
            multica_import.import_workspace(cli, "ws", "rt")
        self.assertEqual(len(cli.writes), first)

    def test_resumes_its_unbound_project_after_interrupted_attachment(self):
        native = FakeCLI()
        interrupted = False

        def cli(*args):
            nonlocal interrupted
            if args[:3] == ("project", "workflow", "set") and not interrupted:
                interrupted = True
                raise subprocess.CalledProcessError(1, "multica")
            return native(*args)

        with self.assertRaises(subprocess.CalledProcessError):
            multica_import.import_workspace(cli, "ws", "rt")
        self.assertEqual(len(native.projects), 1)
        self.assertIsNone(native.projects[0]["workflow_id"])
        multica_import.import_workspace(cli, "ws", "rt")
        self.assertEqual(len(native.projects), 1)
        self.assertEqual(native.projects[0]["workflow_id"], "wf")

    def test_does_not_adopt_an_unbound_human_project(self):
        cli = FakeCLI()
        multica_import.import_workspace(cli, "ws", "rt")
        cli.projects[0].update(workflow_id=None, description="Human-owned project")
        first = len(cli.writes)
        with self.assertRaisesRegex(ValueError, "project"):
            multica_import.import_workspace(cli, "ws", "rt")
        self.assertEqual(len(cli.writes), first)


if __name__ == "__main__":
    unittest.main()
