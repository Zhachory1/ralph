"""Bind the reviewed public role map without replacing existing assignments."""

import json

from bootstrap.multica_import import ROOT, apply_skill_plan, binding, bundled_skills, one, verify_skill


MANIFEST = ROOT / "agents/skill-bindings.json"


def install(cli, roles, *, manifest=MANIFEST):
    assignments = json.loads(manifest.read_text())
    if (not isinstance(assignments, dict) or assignments.keys() != roles.keys()
            or not all(isinstance(agent, str) and agent for agent in roles.values())
            or len(set(roles.values())) != len(roles)):
        raise ValueError("Public skill map must match the standard Ralph roles.")
    catalog = bundled_skills()
    targets = {}
    for role, names in assignments.items():
        if (not isinstance(names, list) or not all(isinstance(name, str) and name in catalog for name in names)
                or len(set(names)) != len(names)):
            raise ValueError(f"Invalid bundled skill names for {role}.")
        for name in names:
            targets.setdefault(name, []).append(roles[role])

    library = cli("skill", "list")
    plan, counts = {}, {"enabled": 0, "disabled": 0}
    for name, agents in targets.items():
        files = catalog[name]
        skill_id = verify_skill(cli, one(library, "name", name, "skill"), name, files)
        missing = []
        for agent in agents:
            current = binding(cli, agent, skill_id)
            if current is False:
                counts["disabled"] += 1
            else:
                counts["enabled"] += 1
                if current is None:
                    missing.append(agent)
        plan[name] = (files, skill_id, missing)
    apply_skill_plan(cli, plan)
    return counts
