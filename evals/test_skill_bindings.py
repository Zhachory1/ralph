import json
from pathlib import Path
import tempfile
import unittest

from bootstrap import skill_bindings
from bootstrap.multica_import import ROOT, bundled_skills
from evals.test_hindsight_handoffs import NativeWorkspace
from evals.test_style_skills import CORE, INTEGRATIONS
from evals.test_support_roles import SUPPORT_IDS


ROLE_IDS = {**CORE, **INTEGRATIONS, **SUPPORT_IDS}
ASSIGNMENTS = json.loads((ROOT / "agents/skill-bindings.json").read_text())
BUNDLED = bundled_skills()


def populate_bundled(native):
    for name, files in BUNDLED.items():
        native.skills.append({"id": f"bundle-{name}", "name": name, "content": files["SKILL.md"],
                              "files": [{"path": path, "content": content}
                                        for path, content in files.items() if path != "SKILL.md"]})


class SkillBindingsTest(unittest.TestCase):
    def setUp(self):
        self.native = NativeWorkspace()
        populate_bundled(self.native)

    def test_scheduled_pr_review_keeps_the_admitted_head_boundary(self):
        self.assertTrue({"better-interface", "interface-review"}.isdisjoint(ASSIGNMENTS["pr_review"]))

    def test_applies_public_role_map_and_imports_portable_skills(self):
        self.assertEqual(skill_bindings.install(self.native, ROLE_IDS),
                         {"enabled": 124, "disabled": 0, "portable_overrides": []})
        self.assertEqual(set(ROLE_IDS), set(ASSIGNMENTS))
        skill_ids = {skill["name"]: skill["id"] for skill in self.native.skills}
        self.assertEqual(len(skill_ids) - len(BUNDLED), 20)
        for role, skill_names in ASSIGNMENTS.items():
            self.assertCountEqual(
                [item["id"] for item in self.native.bindings.get(ROLE_IDS[role], [])],
                [skill_ids[name] for name in skill_names],
            )
        self.assertIn("test-maker", ASSIGNMENTS["software-engineer"])
        self.assertIn("better-accessibility", ASSIGNMENTS["pr_review"])
        self.assertEqual(ASSIGNMENTS["chat_triage"], ["gws-chat"])
        self.assertTrue(all(args[:3] == ("agent", "skills", "add") or args[:2] == ("skill", "import")
                            for args in self.native.writes))

    def test_keeps_local_portable_overrides_without_adding_new_bindings(self):
        self.native.skills.append({"id": "local-chat", "name": "gws-chat",
                                   "content": "Owner-customized Chat brief", "files": []})
        self.native.bindings[ROLE_IDS["correspondence"]] = [{"id": "local-chat", "enabled": True}]
        result = skill_bindings.install(self.native, ROLE_IDS)
        self.assertEqual(result["portable_overrides"], ["gws-chat"])
        self.assertEqual(self.native.bindings[ROLE_IDS["correspondence"]][0]["id"], "local-chat")
        self.assertFalse(any(args[-1] == "local-chat" for args in self.native.writes))

    def test_preserves_disabled_and_unrelated_bindings(self):
        agent = ROLE_IDS["software-engineer"]
        existing = [{"id": "bundle-test-maker", "enabled": False}, {"id": "extra", "enabled": True}]
        self.native.bindings[agent] = existing.copy()
        self.assertEqual(skill_bindings.install(self.native, ROLE_IDS),
                         {"enabled": 123, "disabled": 1, "portable_overrides": []})
        self.assertEqual(self.native.bindings[agent][:2], existing)
        self.native.writes.clear()
        self.assertEqual(skill_bindings.install(self.native, ROLE_IDS),
                         {"enabled": 123, "disabled": 1, "portable_overrides": []})
        self.assertEqual(self.native.writes, [])

    def test_rejects_foreign_role_names_and_skills_before_writes(self):
        variants = (
            {**ASSIGNMENTS, "unknown-agent": ["test-maker"]},
            {**ASSIGNMENTS, "chat_triage": ["unknown-public-skill"]},
            {**ASSIGNMENTS, "chat_triage": ["test-maker", "test-maker"]},
        )
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "bindings.json"
            for assignments in variants:
                with self.subTest(roles=len(assignments)):
                    path.write_text(json.dumps(assignments))
                    with self.assertRaises(ValueError):
                        skill_bindings.install(self.native, ROLE_IDS, manifest=path)
                    self.assertEqual(self.native.writes, [])

    def test_conflicting_content_or_missing_import_fails_closed(self):
        target = next(s for s in self.native.skills if s["name"] == "test-maker")
        target["content"] = "different operator version"
        with self.assertRaisesRegex(ValueError, "differs"):
            skill_bindings.install(self.native, ROLE_IDS)
        self.native.skills.remove(target)
        with self.assertRaisesRegex(ValueError, "Missing native skill"):
            skill_bindings.install(self.native, ROLE_IDS)
        self.assertEqual(self.native.writes, [])


if __name__ == "__main__":
    unittest.main()
