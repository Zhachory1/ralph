"""Preview or bind Ralph's decision handoff skills without enabling memory writes."""

import argparse
import json
from urllib.parse import urlsplit

from bootstrap.multica_import import ROOT, apply_skill_plan, binding, one, skill_files, verify_skill
from bootstrap.multica_setup import DEFAULT_HOME
from bootstrap.ralph_setup import identifier, native_cli


ROLE_SKILLS = {
    "ralph-decision-candidate": ("Correspondence Agent", "Chat Message Triage Agent", "PR Maintainer"),
    "ralph-decision-memory": ("Chief Technology Officer", "DevOps Engineer", "Writer"),
}


def configure(cli, workspace, *, apply=False):
    owner = cli("user", "profile", "get")
    members = cli("workspace", "member", "list", workspace)
    if (not one(cli("workspace", "list"), "id", workspace, "workspace")
            or not isinstance(owner.get("id"), str) or not owner["id"]
            or not isinstance(members, list) or len(members) != 1
            or members[0].get("user_id") != owner["id"] or members[0].get("role") != "owner"
            or members[0].get("workspace_id") != workspace):
        raise ValueError("Use the signed-in sole owner of the intended Ralph workspace.")

    agents = [item for item in cli("agent", "list", "--include-archived") if not item.get("archived_at")]
    skills = cli("skill", "list")
    plan = {}
    roles = {}
    for name, names in ROLE_SKILLS.items():
        files = skill_files(ROOT / "agents" / "memory" / name)
        present = one(skills, "name", name, "skill")
        skill_id = verify_skill(cli, present, name, files) if present else None
        roles[name], missing = [], []
        for role in names:
            target = one(agents, "name", role, "native agent")
            if target is None and role == "Writer":
                continue
            if not target or target.get("workspace_id") != workspace or not target.get("id"):
                raise ValueError(f"Expected active {role} in the selected workspace.")
            roles[name].append(role)
            enabled = binding(cli, target["id"], skill_id) if skill_id else None
            if enabled is False:
                raise ValueError(f"Existing {name} binding is disabled; resolve manually.")
            if enabled is None:
                missing.append(target["id"])
        plan[name] = (files, skill_id, missing)

    if apply:
        apply_skill_plan(cli, plan)
    return {"mode": "applied" if apply else "preview", "roles": roles,
            "writer_present": "Writer" in roles["ralph-decision-memory"],
            "changes": {"imports": sum(skill_id is None for _, skill_id, _ in plan.values()),
                        "bindings": sum(len(missing) for _, _, missing in plan.values())}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cli", default=str(DEFAULT_HOME / "bin/multica"))
    parser.add_argument("--profile", default="ralph")
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--apply", action="store_true", help="import and bind the two skills")
    args = parser.parse_args()
    try:
        workspace = identifier(args.workspace)
        cli = native_cli(args.cli, args.profile, workspace)
        daemon = cli("daemon", "status")
        endpoint = urlsplit(daemon.get("server_url") or "")
        if (daemon.get("status") != "running" or endpoint.hostname not in ("localhost", "127.0.0.1", "::1")
                or endpoint.scheme not in ("http", "https") or endpoint.username is not None):
            raise ValueError("Use a profile connected to the local Ralph daemon.")
        result = configure(cli, workspace, apply=args.apply)
    except (OSError, ValueError, TypeError, KeyError) as error:
        parser.exit(1, f"Decision handoff setup stopped: {error}\n")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
