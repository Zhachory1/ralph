"""Bind the reviewed public role map without replacing existing assignments."""

import json
import re

from bootstrap.multica_import import ROOT, apply_skill_plan, binding, bundled_skills, one, same_skill, verify_skill


MANIFEST = ROOT / "agents/skill-bindings.json"


def portable_skill(name):
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", name):
        raise ValueError("Invalid portable skill name.")
    path = ROOT / "agents/portable" / name / "SKILL.md"
    if path.resolve() != path or not path.is_file():
        raise ValueError(f"Unknown portable skill: {name}.")
    content = path.read_text()
    if content.splitlines()[:2] != ["---", f"name: {name}"]:
        raise ValueError(f"Portable skill identity differs: {name}.")
    return {"SKILL.md": content}


def install(cli, roles, *, manifest=MANIFEST):
    assignments = json.loads(manifest.read_text())
    if (not isinstance(assignments, dict) or assignments.keys() != roles.keys()
            or not all(isinstance(agent, str) and agent for agent in roles.values())
            or len(set(roles.values())) != len(roles)):
        raise ValueError("Public skill map must match the standard Ralph roles.")
    catalog = bundled_skills()
    targets = {}
    for role, names in assignments.items():
        if (not isinstance(names, list) or not all(isinstance(name, str) for name in names)
                or len(set(names)) != len(names)):
            raise ValueError(f"Invalid skill names for {role}.")
        for name in names:
            targets.setdefault(name, []).append(roles[role])

    library = cli("skill", "list")
    plan, counts = {}, {"enabled": 0, "disabled": 0, "portable_overrides": []}
    for name, agents in targets.items():
        entry = one(library, "name", name, "skill")
        if name in catalog:
            files = catalog[name]
            skill_id = verify_skill(cli, entry, name, files)
        else:
            files = portable_skill(name)
            skill_id = None
            if entry:
                actual = cli("skill", "get", entry["id"], "--with-content")
                if actual.get("id") != entry["id"] or actual.get("name") != name:
                    raise ValueError(f"Native skill identity changed: {name}.")
                if not same_skill(actual, files):
                    counts["portable_overrides"].append(name)
                    continue
                skill_id = entry["id"]
        missing = []
        for agent in agents:
            current = binding(cli, agent, skill_id) if skill_id else None
            if current is False:
                counts["disabled"] += 1
            else:
                counts["enabled"] += 1
                if current is None:
                    missing.append(agent)
        plan[name] = (files, skill_id, missing)
    apply_skill_plan(cli, plan)
    counts["portable_overrides"].sort()
    return counts
