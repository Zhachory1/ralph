"""Check the offline migration handoff and preserved agent asset inventory."""

import hashlib
import json
from pathlib import Path
import re
import unittest
from urllib.parse import unquote, urlsplit


ROOT = Path(__file__).resolve().parents[1]
CONFIGURED_ROLES = {
    "ceo", "cto", "software-engineer", "code-reviewer", "technical-writer",
    "product-owner", "qa-engineer", "devops-engineer", "security-engineer",
    "designer", "cmo", "cfo",
}


class MigrationAssetsTest(unittest.TestCase):
    def test_paperclip_runtime_and_database_setup_are_not_shipped(self):
        self.assertEqual(list((ROOT / "bootstrap").glob("paperclip_*.py")), [])
        for relative in (
            "compose/compose.yaml",
            "compose/PAPERCLIP.md",
            "compose/feature-delivery.example.json",
            "compose/pr-review.example.json",
            "compose/pr-maintenance.example.json",
        ):
            with self.subTest(path=relative):
                self.assertFalse((ROOT / relative).exists())

    def test_inventory_files_are_complete_and_unchanged(self):
        manifest = json.loads((ROOT / "agents/assets.json").read_text())
        self.assertEqual(manifest["version"], 1)
        self.assertEqual(
            manifest["publicSourceCommit"],
            "bbfaab5b4c42eb15885a955d8363352ad291886d",
        )
        entries = manifest["files"]
        self.assertTrue(entries)
        paths = [entry["path"] for entry in entries]
        self.assertEqual(len(paths), len(set(paths)))
        for entry in entries:
            with self.subTest(path=entry["path"]):
                relative = Path(entry["path"])
                self.assertFalse(relative.is_absolute())
                self.assertNotIn("..", relative.parts)
                file = ROOT / relative
                self.assertTrue(file.is_file())
                self.assertFalse(file.is_symlink())
                self.assertEqual(hashlib.sha256(file.read_bytes()).hexdigest(), entry["sha256"])
                self.assertTrue(entry["sourceKind"])
        preserved = {
            str(file.relative_to(ROOT))
            for directory in (
                "profiles", "skills", "agents/reference/configured", "agents/reference/feature-delivery",
            )
            for file in (ROOT / directory).rglob("*")
            if file.is_file()
            and file.name not in {".DS_Store"}
            and "__pycache__" not in file.parts
        }
        preserved -= {
            "profiles/PRINCIPLES.md", "profiles/STANDARDS.md", "skills/README.md",
            "agents/reference/feature-delivery/README.md",
        }
        self.assertEqual(set(paths), preserved)

    def test_configured_roster_preserves_roles_without_live_configuration(self):
        roster = json.loads((ROOT / "agents/roster.json").read_text())
        self.assertEqual(roster["version"], 1)
        roles = roster["agents"]
        self.assertEqual(len(roles), len({role["slug"] for role in roles}))
        self.assertEqual({role["slug"] for role in roles if role["kind"] == "llm"}, CONFIGURED_ROLES)
        checkers = [role for role in roles if role["kind"] == "retired-process"]
        self.assertEqual(len(checkers), 2)
        for role in roles:
            with self.subTest(role=role["slug"]):
                self.assertEqual(set(role), {"slug", "name", "kind", "model", "variant"})
                self.assertIn(role["kind"], {"llm", "retired-process"})
                self.assertIsInstance(role["name"], str)
                self.assertTrue(role["name"])
                for field in ("model", "variant"):
                    self.assertTrue(role[field] is None or isinstance(role[field], str))
                if role["kind"] == "retired-process":
                    self.assertIsNone(role["model"])
                    continue
                for name in ("AGENTS.reference.md", "SOUL.md", "HEARTBEAT.md", "TOOLS.md"):
                    self.assertTrue((ROOT / "agents/reference/configured" / role["slug"] / name).is_file())

    def test_reference_prompts_do_not_autoload_as_agent_instructions(self):
        self.assertEqual(list((ROOT / "agents/reference").rglob("AGENTS.md")), [])
        for stage in ("prd", "design-plan", "implement", "review", "maintain"):
            with self.subTest(stage=stage):
                self.assertTrue((ROOT / "agents/stages" / f"{stage}.md").is_file())

    def test_chat_triage_read_only_probe_cannot_write_or_dispatch(self):
        brief = (ROOT / "agents/autopilots/chat-triage.md").read_text()
        admission = " ".join(brief.split("## Admission and checkpoints\n", 1)[1].split())
        prohibition = "do not write any checkpoint state or dispatch response work"
        self.assertIn(prohibition, admission)
        self.assertLess(admission.index(prohibition), admission.index("persist the decision"))
        self.assertIn("even if the batch is empty or contains only ignored sources", admission)

    def test_chat_reply_guidance_distinguishes_ordinary_dms_from_threaded_sessions(self):
        for path in ("agents/autopilots/chat-triage.md", "docs/workflows.md"):
            with self.subTest(path=path):
                guidance = " ".join((ROOT / path).read_text().split())
                self.assertIn("spaces or sessions that support thread replies", guidance)
                self.assertIn(
                    "plain text in the same DM even if the source includes `thread.name`",
                    guidance,
                )
                self.assertIn("omit `thread` and `messageReplyOption`", guidance)

    def test_current_guidance_local_links_resolve(self):
        for relative in (
            "README.md", "AGENTS.md", "agents/README.md", "agents/PRINCIPLES.md",
            "agents/reference/feature-delivery/README.md",
            "compose/README.md", "compose/MULTICA.md", "evals/README.md",
            "docs/infrastructure.md", "docs/operations.md", "docs/workflows.md",
            "docs/paperclip-to-multica-migration.md",
        ):
            file = ROOT / relative
            for target in re.findall(r"\[[^\]\n]*\]\(([^)\s]+)\)", file.read_text()):
                link = urlsplit(target)
                if link.scheme or link.netloc or not link.path:
                    continue
                with self.subTest(document=relative, target=target):
                    self.assertTrue((file.parent / unquote(link.path)).exists())


if __name__ == "__main__":
    unittest.main()
