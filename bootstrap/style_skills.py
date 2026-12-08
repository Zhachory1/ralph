"""Install the three portable style defaults for standard Ralph roles."""

from bootstrap.multica_import import ROOT, apply_skill_plan, binding, one, skill_files, verify_skill


ENGINEERING = (
    "cto", "software-engineer", "code-reviewer", "qa-engineer", "devops-engineer",
    "security-engineer", "pr_review", "pr_maintainer",
)


def install(cli, core_roles, integration_roles):
    roles = {**core_roles, **integration_roles}
    ids = list(roles.values())
    if (len(roles) != len(core_roles) + len(integration_roles)
            or not all(isinstance(agent, str) and agent for agent in ids)
            or len(set(ids)) != len(roles) or any(role not in roles for role in ENGINEERING)):
        raise ValueError("Invalid Ralph role identities for style skills.")

    skills = cli("skill", "list")
    plan, counts = {}, {}
    for name, targets in (
        ("caveman", ids), ("stop-slop", ids), ("ponytail", [roles[role] for role in ENGINEERING]),
    ):
        files = skill_files(ROOT / "agents" / "style" / name)
        existing = one(skills, "name", name, "skill")
        skill_id = verify_skill(cli, existing, name, files) if existing else None
        missing, enabled = [], 0
        for agent in targets:
            current = binding(cli, agent, skill_id) if skill_id else None
            if current is None:
                missing.append(agent)
            elif current is True:
                enabled += 1
        plan[name] = (files, skill_id, missing)
        counts[name] = enabled + len(missing)
    apply_skill_plan(cli, plan)
    return counts
