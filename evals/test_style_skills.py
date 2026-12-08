import json
import unittest

from bootstrap import style_skills
from bootstrap.multica_import import ROOT
from evals.test_hindsight_handoffs import NativeWorkspace


CORE = {row["slug"]: f"id-{row['slug']}"
        for row in json.loads((ROOT / "agents/roster.json").read_text())["agents"]
        if row["kind"] == "llm"}
INTEGRATIONS = {role: f"id-{role}"
                for role in ("pr_review", "pr_maintainer", "correspondence", "chat_triage")}
ENGINEERING = {
    "cto", "software-engineer", "code-reviewer", "qa-engineer", "devops-engineer",
    "security-engineer", "pr_review", "pr_maintainer",
}


class StyleSkillsTest(unittest.TestCase):
    def test_fresh_bindings_and_repeat_setup(self):
        native = NativeWorkspace()
        native.bindings["id-software-engineer"] = [{"id": "existing", "enabled": True}]
        defaults = style_skills.install(native, CORE, INTEGRATIONS)
        self.assertEqual(defaults, {"caveman": 16, "stop-slop": 16, "ponytail": 8})
        self.assertEqual(len(native.skills), 3)
        names = {skill["id"]: skill["name"] for skill in native.skills}
        for role, agent in {**CORE, **INTEGRATIONS}.items():
            actual = {names[item["id"]] for item in native.bindings[agent] if item["id"] in names}
            expected = {"caveman", "stop-slop"} | ({"ponytail"} if role in ENGINEERING else set())
            self.assertEqual(actual, expected, role)
        self.assertEqual(native.bindings["id-software-engineer"][0]["id"], "existing")
        self.assertTrue(all(args[:2] == ("skill", "import") or args[:3] == ("agent", "skills", "add")
                            for args in native.writes))
        native.writes.clear()
        self.assertEqual(style_skills.install(native, CORE, INTEGRATIONS), defaults)
        self.assertEqual(native.writes, [])

    def test_preserves_disabled_binding(self):
        native = NativeWorkspace()
        style_skills.install(native, CORE, INTEGRATIONS)
        caveman = next(skill["id"] for skill in native.skills if skill["name"] == "caveman")
        target = next(item for item in native.bindings["id-ceo"] if item["id"] == caveman)
        target["enabled"] = False
        native.writes.clear()
        self.assertEqual(style_skills.install(native, CORE, INTEGRATIONS)["caveman"], 15)
        self.assertFalse(target["enabled"])
        self.assertEqual(native.writes, [])

    def test_conflicting_skill_or_role_ids_stop_before_writes(self):
        native = NativeWorkspace()
        native.skills.append({"id": "foreign", "name": "stop-slop", "content": "operator version", "files": []})
        with self.assertRaisesRegex(ValueError, "differs"):
            style_skills.install(native, CORE, INTEGRATIONS)
        self.assertEqual(native.writes, [])
        with self.assertRaisesRegex(ValueError, "role"):
            style_skills.install(native, CORE, {**INTEGRATIONS, "chat_triage": CORE["cto"]})
        self.assertEqual(native.writes, [])


if __name__ == "__main__":
    unittest.main()
