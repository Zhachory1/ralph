"""Prepare dedicated integration roles without starting intake."""

import json
import os
from pathlib import Path
import re
import uuid

from bootstrap.multica_import import one


ROOT = Path(__file__).resolve().parents[1]
AUTH = "https://www.googleapis.com/auth/"
CONTROL = "Ralph correspondence intake checkpoint"
STATE = json.dumps({"version": 1, "status": "DISABLED", "initialized": False},
                   separators=(",", ":"))
ROLES = {
    "pr_review": ("PR Review Agent", "openai/gpt-6.2-sol", "agents/stages/pr-review.md"),
    "pr_maintainer": ("PR Maintainer", "openai/gpt-6.2-sol", "agents/stages/pr-maintainer.md"),
    "correspondence": ("Correspondence Agent", "openai/gpt-6.1-terra", "agents/stages/correspondence.md"),
    "chat_triage": ("Chat Triage Agent", "openai/gpt-5.4-mini", "agents/autopilots/chat-triage.md"),
    "gmail_intake": ("Gmail Intake Agent", "openai/gpt-5.4-mini", "agents/autopilots/gmail-intake.md"),
}
AUTOPILOTS = {"chat_triage": "Ralph Chat intake", "gmail_intake": "Ralph Gmail intake"}
ACTIVATION = ("\n\nVerify the signed-in Google email matches RALPH_CORRESPONDENCE_EMAIL. "
              "Stop without admission when the checkpoint is DISABLED or uninitialized. "
              "Only separately authorized activation seeds the Chat account cutoff or "
              "Gmail history cursor; never seed or process backlog during setup.")


class IntegrationRecovery(ValueError):
    def __init__(self, kind, identity, item):
        checked_uuid(identity)
        if kind == "autopilot" and item in AUTOPILOTS:
            message = (f"Autopilot {identity} ({item}) requires operator verification: "
                       "inspect its identity, status and triggers with the native CLI before retrying; "
                       "do not trigger it.")
        elif kind == "checkpoint" and item in ("chat_triage_state", "gmail_intake_state"):
            message = (f"Checkpoint issue {identity}, key {item}, requires operator verification: "
                       "inspect the exact issue and metadata with the native CLI before retrying; "
                       "do not reset state.")
        else:
            raise ValueError("invalid integration recovery reference")
        self.kind = kind
        self.record_id = identity
        self.item = item
        super().__init__(message)


def checked_uuid(value):
    try:
        if str(uuid.UUID(value)) != value:
            raise ValueError
    except (ValueError, TypeError, AttributeError):
        raise ValueError("expected canonical UUID") from None
    return value


def params(**values):
    return json.dumps(values, separators=(",", ":"))


def verify_google(gws, google):
    email = google.get("email")
    user = google.get("chat_user")
    spaces = google.get("chat_spaces")
    if (not isinstance(email, str) or not re.fullmatch(r"[^@\s]+@[^@\s]+", email)
            or not isinstance(user, str) or not re.fullmatch(r"users/[0-9]+", user)
            or not isinstance(spaces, list)
            or any(not isinstance(s, str) or not re.fullmatch(r"spaces/[A-Za-z0-9_-]+", s)
                   for s in spaces) or len(spaces) != len(set(spaces))):
        raise ValueError("invalid Google account or space selection")
    for name in ("gmail_dir", "chat_dir"):
        value = google.get(name)
        if not isinstance(value, str) or not os.path.isabs(value) or "\0" in value:
            raise ValueError("Google profile directories must be absolute")
    statuses = []
    for directory in (google["gmail_dir"], google["chat_dir"]):
        status = gws(directory, "auth", "status")
        if (not isinstance(status, dict) or status.get("token_valid") is not True
                or status.get("user") != email
                or not isinstance(status.get("scopes"), list)
                or any(not isinstance(s, str) for s in status["scopes"])):
            raise ValueError("Google authentication or account could not be verified")
        statuses.append(set(status["scopes"]))
    gmail, chat = statuses
    if (not gmail.intersection({AUTH + "gmail.readonly", AUTH + "gmail.modify", "https://mail.google.com/"})
            or not gmail.intersection({AUTH + "gmail.send", AUTH + "gmail.compose",
                                       AUTH + "gmail.modify", "https://mail.google.com/"})
            or not chat.intersection({AUTH + "chat.spaces", AUTH + "chat.spaces.readonly"})
            or not chat.intersection({AUTH + "chat.messages", AUTH + "chat.messages.readonly"})
            or not chat.intersection({AUTH + "chat.messages", AUTH + "chat.messages.create"})
            or not chat.intersection({AUTH + "chat.memberships", AUTH + "chat.memberships.readonly"})):
        raise ValueError("Google required scopes not verified")
    profile = gws(google["gmail_dir"], "gmail", "users", "getProfile",
                  "--params", params(userId="me"))
    if not isinstance(profile, dict) or profile.get("emailAddress") != email:
        raise ValueError("Gmail profile mismatch")
    labels = gws(google["gmail_dir"], "gmail", "users", "labels", "list",
                 "--params", params(userId="me"))
    if not isinstance(labels, dict) or not isinstance(labels.get("labels"), list):
        raise ValueError("Gmail labels unavailable")
    label = one(labels["labels"], "name", "reply soon", "Gmail label")
    if not label or not isinstance(label.get("id"), str) or not label["id"]:
        raise ValueError("exact Gmail label unavailable")
    for space in spaces:
        record = gws(google["chat_dir"], "chat", "spaces", "get",
                     "--params", params(name=space))
        if (not isinstance(record, dict) or record.get("name") != space
                or record.get("spaceType") not in ("SPACE", "GROUP_CHAT")):
            raise ValueError("selected Chat space unavailable")
    if not spaces:
        try:
            listing = gws(google["chat_dir"], "chat", "spaces", "list",
                          "--params", params(pageSize=25))
        except ValueError:
            raise ValueError("Cannot verify Chat membership; sign in and accept or join a test DM or space") from None
        if not isinstance(listing, dict) or not isinstance(listing.get("spaces", []), list):
            raise ValueError("Chat spaces listing unavailable")
        candidates = sorted(record["name"] for record in listing.get("spaces", [])
                            if isinstance(record, dict)
                            and isinstance(record.get("name"), str)
                            and re.fullmatch(r"spaces/[A-Za-z0-9_-]+", record["name"])
                            and record.get("spaceType") in ("SPACE", "GROUP_CHAT", "DIRECT_MESSAGE"))
        if not candidates:
            raise ValueError("Cannot verify Chat membership; sign in and accept or join a test DM or space")
        spaces = candidates[:1]
    for space in spaces:
        try:
            membership = gws(google["chat_dir"], "chat", "spaces", "members", "get",
                             "--params", params(name=space + "/members/" + email))
        except ValueError:
            raise ValueError("Cannot verify Chat membership; sign in and accept or join a test DM or space") from None
        if (not isinstance(membership, dict)
                or membership.get("name") != space + "/members/" + user[6:]
                or membership.get("state") != "JOINED"
                or not isinstance(membership.get("member"), dict)
                or membership["member"].get("name") != user
                or membership["member"].get("type") != "HUMAN"):
            raise ValueError("Chat owner membership mismatch; check identity and sign in or join a test DM or space")
    return label["id"]


def issue_records(cli):
    result = []
    offset = 0
    while True:
        page = cli("issue", "list", "--limit", "100", "--offset", str(offset))
        if (not isinstance(page, dict) or not isinstance(page.get("issues"), list)
                or type(page.get("has_more")) is not bool
                or (page["has_more"] and not page["issues"])):
            raise ValueError("invalid native issue listing")
        result.extend(page["issues"])
        if not page["has_more"]:
            return result
        offset += len(page["issues"])


def check_control(issue, workspace):
    if (issue.get("workspace_id") != workspace or issue.get("title") != CONTROL
            or issue.get("status") != "backlog" or issue.get("assignee_id") is not None
            or issue.get("assignee_type") is not None
            or issue.get("project_id") is not None or issue.get("parent_issue_id") is not None):
        raise ValueError("checkpoint issue differs; resolve manually")
    checked_uuid(issue.get("id"))


def expected_env(role, google, label, control):
    if role in ("pr_review", "pr_maintainer"):
        return {}
    env = {"RALPH_CORRESPONDENCE_EMAIL": google["email"]}
    if role in ("correspondence", "gmail_intake"):
        env.update({"RALPH_GMAIL_CONFIG_DIR": google["gmail_dir"],
                     "RALPH_GMAIL_LABEL_ID": label,
                    "RALPH_GMAIL_INTAKE_CONTROL_ISSUE": control})
    if role in ("correspondence", "chat_triage"):
        env.update({"RALPH_CHAT_CONFIG_DIR": google["chat_dir"],
                    "RALPH_CORRESPONDENCE_CHAT_USER": google["chat_user"],
                    "RALPH_CHAT_SPACE_IDS": json.dumps(google["chat_spaces"], separators=(",", ":")),
                    "RALPH_CHAT_TRIAGE_CONTROL_ISSUE": control})
    return env


def instructions(role):
    value = (ROOT / ROLES[role][2]).read_text()
    return value + ACTIVATION if role in AUTOPILOTS else value


def check_agent(cli, agent, role, workspace, runtime, env):
    name, model, _ = ROLES[role]
    expected = {"name": name, "workspace_id": workspace, "runtime_id": runtime,
                "model": model, "thinking_level": "", "instructions": instructions(role),
                "permission_mode": "private", "max_concurrent_tasks": 1}
    if (agent.get("archived_at") or any(agent.get(k) != v for k, v in expected.items())
            or agent.get("has_custom_env") is not bool(env)):
        raise ValueError("existing agent differs; resolve manually")
    checked_uuid(agent.get("id"))
    if env:
        response = cli("agent", "env", "get", agent["id"], "--show-values")
        if not isinstance(response, dict) or response.get("custom_env") != env:
            raise ValueError("existing agent environment differs; resolve manually")


def check_autopilot(cli, identity, role, agent_id, workspace):
    result = cli("autopilot", "get", identity)
    if not isinstance(result, dict) or not isinstance(result.get("autopilot"), dict):
        raise ValueError("invalid autopilot")
    actual = result["autopilot"]
    expected = {"id": identity, "workspace_id": workspace, "title": AUTOPILOTS[role],
                "description": instructions(role), "execution_mode": "run_only",
                "assignee_type": "agent", "assignee_id": agent_id}
    if any(actual.get(k) != v for k, v in expected.items()) or result.get("triggers") != []:
        raise ValueError("autopilot differs or has triggers; resolve manually")
    if actual.get("status") == "active":
        raise IntegrationRecovery("autopilot", identity, role)
    if actual.get("status") != "paused":
        raise ValueError("autopilot differs; resolve manually")


def prepare_integrations(cli, gws, workspace, runtime, google):
    checked_uuid(workspace)
    checked_uuid(runtime)
    label = verify_google(gws, google)
    if not one(cli("workspace", "list"), "id", workspace, "workspace"):
        raise ValueError("workspace unavailable")
    rt = one(cli("runtime", "list"), "id", runtime, "runtime")
    if not rt or rt.get("workspace_id") != workspace or rt.get("provider") != "opencode":
        raise ValueError("invalid runtime")
    agents = cli("agent", "list", "--include-archived")
    listing = cli("autopilot", "list")
    if not isinstance(listing, dict) or not isinstance(listing.get("autopilots"), list):
        raise ValueError("invalid autopilot listing")
    autopilots = listing["autopilots"]
    existing = {role: one(agents, "name", data[0], "agent") for role, data in ROLES.items()}
    pilots = {role: one(autopilots, "title", title, "autopilot")
              for role, title in AUTOPILOTS.items()}
    control = one(issue_records(cli), "title", CONTROL, "checkpoint issue")
    if control:
        control_id = checked_uuid(control.get("id"))
        control = cli("issue", "get", control_id)
        if control.get("id") != control_id:
            raise ValueError("checkpoint identity mismatch")
        check_control(control, workspace)
        for key in ("chat_triage_state", "gmail_intake_state"):
            try:
                value = cli("issue", "metadata", "get", control_id, "--key", key)
            except Exception:
                raise IntegrationRecovery("checkpoint", control_id, key) from None
            if value != STATE:
                raise IntegrationRecovery("checkpoint", control_id, key)
    elif any(existing[r] for r in ("correspondence", "chat_triage", "gmail_intake")) or any(pilots.values()):
        raise ValueError("existing integration records have no checkpoint")
    control_id = control["id"] if control else None
    for role, record in existing.items():
        if record:
            identity = checked_uuid(record.get("id"))
            actual = cli("agent", "get", identity)
            if actual.get("id") != identity:
                raise ValueError("agent identity mismatch")
            check_agent(cli, actual, role, workspace, runtime,
                        expected_env(role, google, label, control_id))
    for role, record in pilots.items():
        if record:
            if not existing[role]:
                raise ValueError("autopilot agent unavailable")
            checked_uuid(record["id"])
            check_autopilot(cli, record["id"], role, existing[role]["id"], workspace)
    if not control:
        control = cli("issue", "create", "--title", CONTROL, "--status", "backlog",
                      "--description", "Disabled intake checkpoint; not a work item.",
                      "--pr-auto-complete", "off")
        check_control(control, workspace)
        control_id = control["id"]
        for key in ("chat_triage_state", "gmail_intake_state"):
            try:
                cli("issue", "metadata", "set", control_id, "--key", key, "--type", "string", "--value", STATE)
                value = cli("issue", "metadata", "get", control_id, "--key", key)
            except Exception:
                raise IntegrationRecovery("checkpoint", control_id, key) from None
            if value != STATE:
                raise IntegrationRecovery("checkpoint", control_id, key)
    role_ids = {}
    for role, (name, model, _) in ROLES.items():
        env = expected_env(role, google, label, control_id)
        if existing[role]:
            role_ids[role] = existing[role]["id"]
            continue
        args = ["agent", "create", "--name", name, "--runtime-id", runtime,
                "--instructions", instructions(role), "--model", model,
                "--max-concurrent-tasks", "1", "--permission-mode", "private"]
        if env:
            args.append("--custom-env-stdin")
        created = cli(*args, stdin=json.dumps(env) if env else None)
        checked_uuid(created.get("id"))
        actual = cli("agent", "get", created["id"])
        if actual.get("id") != created["id"]:
            raise ValueError("agent identity mismatch")
        check_agent(cli, actual, role, workspace, runtime, env)
        role_ids[role] = created["id"]
    pilot_ids = {}
    for role, title in AUTOPILOTS.items():
        if pilots[role]:
            pilot_ids[role] = pilots[role]["id"]
            continue
        created = cli("autopilot", "create", "--title", title, "--description", instructions(role),
                      "--agent", role_ids[role], "--mode", "run_only")
        identity = checked_uuid(created.get("id"))
        try:
            cli("autopilot", "update", identity, "--status", "paused")
            check_autopilot(cli, identity, role, role_ids[role], workspace)
        except Exception:
            raise IntegrationRecovery("autopilot", identity, role) from None
        pilot_ids[role] = identity
    return {"status": "prepared", "roles": role_ids, "autopilots": pilot_ids,
            "checkpoint_issue": control_id}
