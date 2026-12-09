"""Import the preserved Ralph assets using the native Multica 0.14 CLI."""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile


ROOT = Path(__file__).resolve().parents[1]
PROJECT = "Ralph"
WORKFLOW = "Ralph feature delivery"
DESCRIPTION = "Ralph feature delivery bootstrap"
STAGES = (
    ("prd", "PRD", "product-owner", "ralph_design_plan", ""),
    ("design-plan", "Design Plan", "cto", "ralph_implement", "ralph_prd"),
    ("implement", "Implement", "software-engineer", "ralph_review", "ralph_design_plan"),
    ("review", "Review", "code-reviewer", "ralph_maintain", "ralph_implement"),
    ("maintain", "Maintain", "devops-engineer", "done", "ralph_review"),
)


def key(slug):
    return "ralph_" + slug.replace("-", "_")


def one(items, field, value, kind):
    matches = [item for item in items if item.get(field) == value]
    if len(matches) > 1:
        raise ValueError(f"multiple {kind} records match {value!r}; resolve manually")
    return matches[0] if matches else None


def skill_files(directory, inventory=None):
    result = {}
    paths = directory.rglob("*") if inventory is None else inventory
    for path in sorted(paths):
        if path.is_symlink() or (inventory is not None and path.resolve() != path):
            raise ValueError(f"skill contains a symlink: {path}")
        if inventory is not None and not path.is_file():
            raise ValueError(f"Missing bundled skill asset: {path}")
        if path.is_file():
            rel = path.relative_to(directory).as_posix()
            data = path.read_bytes()
            if inventory is not None and hashlib.sha256(data).hexdigest() != inventory[path]:
                raise ValueError(f"Bundled skill asset differs from inventory: {path}")
            # Multica silently ignores hidden/license files, binary and oversized assets.
            if (any(p.startswith(".") or p == "__MACOSX" for p in Path(rel).parts)
                    or path.name.lower() in ("license", "license.md", "license.txt")
                    or len(data) > 1024 * 1024 or b"\0" in data):
                raise ValueError(f"native skill import cannot preserve {path}")
            result[rel] = data.decode("utf-8")
    return result


def bundled_skills():
    directories = {}
    for entry in json.loads((ROOT / "agents/assets.json").read_text())["files"]:
        relative = Path(entry["path"])
        if relative.parts[:1] != ("skills",) or len(relative.parts) < 4:
            continue
        if ".." in relative.parts:
            raise ValueError("Invalid public skill inventory path.")
        directory = ROOT.joinpath(*relative.parts[:3])
        directories.setdefault(directory, {})[ROOT / relative] = entry["sha256"]
    catalog = {}
    for directory, entries in sorted(directories.items()):
        files = skill_files(directory, entries)
        name = next((line[5:].strip() for line in files.get("SKILL.md", "").splitlines()
                     if line.startswith("name:")), None)
        if not name or name in catalog:
            raise ValueError(f"Missing or duplicate bundled skill name: {directory}")
        catalog[name] = files
    return catalog


def same_skill(actual, files):
    return (actual.get("content") == files["SKILL.md"] and
            {f["path"]: f["content"] for f in actual.get("files", [])} ==
            {p: c for p, c in files.items() if p != "SKILL.md"})


def verify_skill(cli, record, name, files):
    if not record or not record.get("id"):
        raise ValueError(f"Missing native skill record for {name}.")
    actual = cli("skill", "get", record["id"], "--with-content")
    if actual.get("id") != record["id"] or actual.get("name") != name or not same_skill(actual, files):
        raise ValueError(f"Skill {name} differs; reconcile before changing assignments.")
    return record["id"]


def binding(cli, agent, skill_id):
    rows = cli("agent", "skills", "list", agent)
    if not isinstance(rows, list):
        raise ValueError("Agent skill assignments could not be verified.")
    record = one(rows, "id", skill_id, "skill binding")
    return None if record is None else record.get("enabled", True) is True


def apply_skill_plan(cli, plan):
    with tempfile.TemporaryDirectory(prefix="ralph-native-skills-") as temp:
        for name, (files, skill_id, missing) in plan.items():
            if skill_id is None:
                archive = Path(temp) / f"{name}.zip"
                with ZipFile(archive, "w", ZIP_DEFLATED) as bundle:
                    for path, content in files.items():
                        bundle.writestr(path, content)
                result = cli("skill", "import", "--file", str(archive), "--on-conflict", "skip")
                skill_id = verify_skill(cli, result.get("skill") or result.get("existing_skill"), name, files)
            for agent in missing:
                cli("agent", "skills", "add", agent, "--skill-ids", skill_id)
                if binding(cli, agent, skill_id) is not True:
                    raise ValueError(f"{name} binding was not confirmed; inspect it before retrying.")


def steps_for(agents):
    steps = [{"status_key": "backlog", "handler": {"type": "none"}},
             {"status_key": "todo", "handler": {"type": "none"}}]
    for slug, _, role, forward, back in STAGES:
        step = {
            "status_key": key(slug),
            "handler": {"type": "agent", "id": agents[role]},
            "instructions": (ROOT / "agents/stages" / (slug + ".md")).read_text().strip(),
            "next_status_key": forward,
        }
        if back:
            step["back_status_key"] = back
        steps.append(step)
    steps.extend({"status_key": name, "handler": {"type": "none"}}
                 for name in ("done", "cancelled"))
    return steps


def same_steps(actual, expected):
    fields = ("status_key", "handler", "instructions", "next_status_key", "back_status_key")
    def normalized(step):
        return {field: step.get(field, "" if field != "handler" else {"type": "none"})
                for field in fields}
    return [normalized(s) for s in actual] == [normalized(s) for s in expected]


def import_workspace(cli, workspace, runtime):
    # Workspace listing is an authenticated API call; auth status itself exits 0 on failure.
    if not one(cli("workspace", "list"), "id", workspace, "workspace"):
        raise ValueError("workspace is not accessible to this profile")
    rt = one(cli("runtime", "list"), "id", runtime, "runtime")
    if not rt or rt.get("workspace_id") != workspace or rt.get("provider") != "opencode":
        raise ValueError("runtime must be an OpenCode runtime in the selected workspace")

    agents = cli("agent", "list", "--include-archived")
    statuses = cli("issue-status", "list", "--include-archived")
    workflows = cli("workflow", "list")
    projects = cli("project", "list") + cli("project", "list", "--archived")
    skills = cli("skill", "list")
    roster = json.loads((ROOT / "agents/roster.json").read_text())["agents"]
    principles = (ROOT / "agents/PRINCIPLES.md").read_text()
    roles = [r for r in roster if r["kind"] == "llm"]
    role_ids = {}
    missing_roles = []
    for role in roles:
        instructions = principles + "\n\n" + (
            ROOT / "agents/reference/configured" / role["slug"] / "SOUL.md").read_text()
        existing = one(agents, "name", role["name"], "agent")
        if existing:
            actual = cli("agent", "get", existing["id"])
            expected = {"runtime_id": runtime, "model": role["model"],
                        "thinking_level": role["variant"] or "", "instructions": instructions,
                        "permission_mode": "private"}
            limit = actual.get("max_concurrent_tasks")
            if (actual.get("archived_at") or any(actual.get(k) != v for k, v in expected.items())
                    or type(limit) is not int or not 1 <= limit <= 50):
                raise ValueError(f"agent {role['name']!r} differs; resolve manually")
            role_ids[role["slug"]] = actual["id"]
        else:
            missing_roles.append((role, instructions))

    missing_statuses = []
    for slug, name, _, _, _ in STAGES:
        status = one(statuses, "key", key(slug), "status")
        named = one(statuses, "name", name, "status")
        if status:
            if (status.get("name") != name or status.get("category") != "in_progress"
                    or status.get("archived_at") or (named and named["id"] != status["id"])):
                raise ValueError(f"status {name!r} differs; resolve manually")
        elif named:
            raise ValueError(f"status name {name!r} already has a different key")
        else:
            missing_statuses.append((slug, name))

    skill_sources = []
    for name, files in bundled_skills().items():
        existing = one(skills, "name", name, "skill")
        if existing and not same_skill(cli("skill", "get", existing["id"], "--with-content"), files):
            raise ValueError(f"skill {name!r} differs; resolve manually")
        skill_sources.append((name, files, existing))

    workflow = one(workflows, "name", WORKFLOW, "workflow")
    if workflow:
        if missing_roles or missing_statuses or not same_steps(
                cli("workflow", "get", workflow["id"])["steps"], steps_for(role_ids)):
            raise ValueError("workflow differs from the preserved briefs; resolve manually")
    project = one(projects, "title", PROJECT, "project")
    if project:
        project = cli("project", "get", project["id"])
        unbound_bootstrap = (project.get("workflow_id") is None
                             and project.get("description") == DESCRIPTION)
        if (project.get("archived_at") or not workflow
                or project.get("workflow_id") != workflow["id"] and not unbound_bootstrap):
            raise ValueError("existing Ralph project uses another workflow; resolve manually")

    for role, instructions in missing_roles:
        args = ["agent", "create", "--name", role["name"], "--runtime-id", runtime,
                "--instructions", instructions, "--model", role["model"],
                "--max-concurrent-tasks", "1", "--permission-mode", "private"]
        if role["variant"]:
            args += ["--thinking-level", role["variant"]]
        role_ids[role["slug"]] = cli(*args)["id"]
    for slug, name in missing_statuses:
        cli("issue-status", "create", "--name", name, "--key", key(slug),
            "--category", "started", "--color", "#3b82f6")
    with tempfile.TemporaryDirectory(prefix="ralph-multica-") as temp:
        if not workflow:
            path = Path(temp) / "steps.json"
            path.write_text(json.dumps(steps_for(role_ids)))
            workflow = cli("workflow", "create", "--name", WORKFLOW, "--steps-file", str(path))
        if not project:
            project = cli("project", "create", "--title", PROJECT, "--description", DESCRIPTION)
        if project.get("workflow_id") != workflow["id"]:
            cli("project", "workflow", "set", project["id"], workflow["id"])
        for name, files, existing in skill_sources:
            if existing:
                continue
            archive = Path(temp) / (name + ".zip")
            with ZipFile(archive, "w", ZIP_DEFLATED) as out:
                for path, content in files.items():
                    out.writestr(path, content)
            result = cli("skill", "import", "--file", str(archive), "--on-conflict", "skip")
            identity = result.get("skill") or result.get("existing_skill") or {}
            if not identity.get("id") or not same_skill(
                    cli("skill", "get", identity["id"], "--with-content"), files):
                raise ValueError(f"imported skill {name!r} differs; resolve manually")
    print(f"Ralph: {len(roles)} agents, {len(skill_sources)} skills, 5 stages; "
          "0 skills assigned. No issues or autopilots created.")
    return role_ids


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cli", required=True)
    parser.add_argument("--profile", required=True)
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--runtime", required=True)
    args = parser.parse_args()

    def cli(*command):
        argv = [args.cli, "--profile", args.profile, "--workspace-id", args.workspace,
                *command, "--output", "json"]
        return json.loads(subprocess.run(argv, check=True, stdout=subprocess.PIPE, text=True).stdout)

    try:
        import_workspace(cli, args.workspace, args.runtime)
    except (ValueError, KeyError, OSError, subprocess.CalledProcessError) as error:
        print(f"Import stopped: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
