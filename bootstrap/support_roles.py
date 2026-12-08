"""Create missing private support roles; do not change intake dispatch."""

from bootstrap.multica_import import ROOT, one


SUPPORT = {
    "researcher": ("Researcher", "openai/gpt-6.2-sol", "", "researcher.md"),
    "writer": ("Writer", "openai/gpt-6.2-sol", "", "writer.md"),
    "chat-triage": ("Chat Triage Agent", "openai/gpt-5.4-mini", "low", "chat-triage-manual.md"),
}


def checked_agent(cli, record, name, workspace):
    if not record or not isinstance(record.get("id"), str) or not record["id"]:
        raise ValueError(f"Missing native identity for {name}.")
    actual = cli("agent", "get", record["id"])
    if (actual.get("id") != record["id"] or actual.get("name") != name
            or actual.get("workspace_id") != workspace or actual.get("archived_at")
            or actual.get("permission_mode") != "private" or not actual.get("runtime_id")):
        raise ValueError(f"Expected active private {name} in the selected workspace.")
    return actual


def prepare(cli, workspace, runtime):
    agents = cli("agent", "list", "--include-archived")
    ids, missing = {}, []
    for role, (name, model, variant, brief) in SUPPORT.items():
        existing = one(agents, "name", name, "agent")
        if existing:
            ids[role] = checked_agent(cli, existing, name, workspace)["id"]
        else:
            missing.append((role, name, model, variant, (ROOT / "agents/stages" / brief).read_text()))
    for role, name, model, variant, instructions in missing:
        args = ["agent", "create", "--name", name, "--runtime-id", runtime, "--model", model,
                "--instructions", instructions, "--max-concurrent-tasks", "1", "--permission-mode", "private"]
        if variant:
            args += ["--thinking-level", variant]
        agent = checked_agent(cli, cli(*args), name, workspace)
        if (agent["runtime_id"] != runtime or agent.get("model") != model
                or agent.get("instructions") != instructions or agent.get("thinking_level", "") != variant
                or agent.get("max_concurrent_tasks") != 1):
            raise ValueError(f"New {name} did not match the support preset.")
        ids[role] = agent["id"]
    return ids
