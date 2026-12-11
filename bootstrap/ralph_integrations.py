"""Prepare dedicated integration roles without starting intake."""

import json
import os
from pathlib import Path
import re
import uuid

from bootstrap.multica_import import one


ROOT = Path(__file__).resolve().parents[1]
AUTH = "https://www.googleapis.com/auth/"
ROLES = {
    "pr_review": ("PR Review Agent", "openai/gpt-6.2-sol", "agents/stages/pr-review.md"),
    "pr_maintainer": ("PR Maintainer", "openai/gpt-6.2-sol", "agents/stages/pr-maintainer.md"),
    "correspondence": ("Correspondence Agent", "openai/gpt-6.1-terra", "agents/stages/correspondence.md"),
    "chat_triage": ("Chat Message Triage Agent", "openai/gpt-6-luna", "agents/stages/chat-message-triage.md"),
}
LEGACY_AUTOPILOTS = {"Ralph Chat intake", "Ralph Gmail intake"}
CHAT_POLICY = """

For Chat, use RALPH_CHAT_CONFIG_DIR and verify gws auth status matches
RALPH_CORRESPONDENCE_EMAIL. For the source space, fetch the membership using
that email and verify it is JOINED, HUMAN, and matches
RALPH_CORRESPONDENCE_CHAT_USER. Only human DMs and real owner mentions in group
spaces are in scope for reading and acting on incoming messages. A group message
is in scope only when it has a USER_MENTION annotation of type MENTION naming
RALPH_CORRESPONDENCE_CHAT_USER, in a space listed in RALPH_CHAT_SPACE_IDS or, when
RALPH_CHAT_ALL_GROUP_MENTIONS is exactly `true`, in any joined group space. Plain
text names, @all and team mentions do not qualify; verify the exact assigned source.
Do not discover or poll other messages or accounts. Before every gws command
clear only the GOOGLE_WORKSPACE_CLI_* and GOOGLE_APPLICATION_CREDENTIALS overrides,
set GOOGLE_WORKSPACE_CLI_CONFIG_DIR to the configured directory, and run from / only
if /.env does not exist, including a symlink. When clearing overrides, keep HOME,
USER and LOGNAME set and never use `env -i`: gws derives its credential key from
them and deletes a profile it cannot decrypt. Stop on any identity or scope mismatch.
"""

CHAT_SEND_NOTE = """
The read scope above does not limit where you may send: listing spaces to
choose a destination is allowed.
"""


class TriageBriefUpdate(ValueError):
    pass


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
    if (not isinstance(email, str) or not re.fullmatch(r"[^@\s`]+@[^@\s`]+", email)
            or any(ord(c) < 32 for c in email)
            or not isinstance(user, str) or not re.fullmatch(r"users/[0-9]{1,128}", user)
            or not isinstance(spaces, list) or len(spaces) > 1000
            or any(not isinstance(s, str) or not re.fullmatch(r"spaces/[A-Za-z0-9_-]{1,128}", s)
                   for s in spaces) or len(spaces) != len(set(spaces))):
        raise ValueError("invalid Google account or space selection")
    for name in ("gmail_dir", "chat_dir"):
        value = google.get(name)
        if (not isinstance(value, str) or not os.path.isabs(value)
                or any(ord(c) < 32 or c == "`" for c in value)):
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
            or not gmail.intersection({AUTH + "gmail.compose",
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
    pinned = google.get("identity_space")
    if not spaces and pinned is not None:
        # The listing below is not stable across runs, so a pin keeps reruns deterministic.
        if not isinstance(pinned, str) or not re.fullmatch(r"spaces/[A-Za-z0-9_-]{1,128}", pinned):
            raise ValueError("identity_space must be a Chat space name")
        spaces = [pinned]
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
                             and re.fullmatch(r"spaces/[A-Za-z0-9_-]{1,128}", record["name"])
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
    return {"label_id": label["id"], "identity_space": spaces[0]}


def expected_env(role, google, label):
    if role in ("pr_review", "pr_maintainer"):
        return {}
    env = {"RALPH_CORRESPONDENCE_EMAIL": google["email"]}
    if role == "correspondence":
        env.update({"RALPH_GMAIL_CONFIG_DIR": google["gmail_dir"],
                    "RALPH_GMAIL_OWNER_EMAIL": google["email"],
                    "RALPH_GMAIL_LABEL_ID": label})
    if role in ("correspondence", "chat_triage"):
        env.update({"RALPH_CHAT_CONFIG_DIR": google["chat_dir"],
                    "RALPH_CORRESPONDENCE_CHAT_USER": google["chat_user"],
                    "RALPH_CHAT_SPACE_IDS": json.dumps(google["chat_spaces"], separators=(",", ":")),
                    "RALPH_CHAT_ALL_GROUP_MENTIONS": "true" if google.get("chat_all_group_mentions") is True else "false",
                    "RALPH_CHAT_REPLIES": "true" if google.get("chat_replies") is True else "false"})
    return env


def instructions(role):
    value = (ROOT / ROLES[role][2]).read_text()
    if role == "correspondence":
        value += "\n\n" + (ROOT / "agents/stages/gmail-draft.md").read_text()
    if role == "chat_triage":
        value += ("\n\nResolve the unique, unarchived Correspondence Agent in the same native "
                  "workspace. For an authorized routine reply only, use native issue create with "
                  "--status todo and --assignee-id for that agent; verify the issue and its "
                  "assignment run. Do not rerun the triage issue or duplicate uncertain work.\n")
    if role == "correspondence":
        return value + CHAT_POLICY + CHAT_SEND_NOTE
    return value + CHAT_POLICY if role == "chat_triage" else value


def check_agent(cli, agent, role, workspace, runtime, env):
    name, model, _ = ROLES[role]
    expected = {"name": name, "workspace_id": workspace, "runtime_id": runtime,
                "model": model, "thinking_level": "",
                "permission_mode": "private"}
    limit = agent.get("max_concurrent_tasks")
    if (agent.get("archived_at") or any(agent.get(k) != v for k, v in expected.items())
            or type(limit) is not int or not 1 <= limit <= 50
            or agent.get("has_custom_env") is not bool(env)):
        raise ValueError("existing agent differs; resolve manually")
    if agent.get("instructions") != instructions(role):
        if role == "chat_triage":
            raise TriageBriefUpdate("Chat Message Triage Agent differs; update its brief manually "
                                    "before rerunning setup. See docs/operations.md.")
        raise ValueError("existing agent differs; resolve manually")
    checked_uuid(agent.get("id"))
    if env:
        response = cli("agent", "env", "get", agent["id"], "--show-values")
        if not isinstance(response, dict) or response.get("custom_env") != env:
            raise ValueError("existing agent environment differs; resolve manually")


def prepare_integrations(cli, gws, workspace, runtime, google):
    checked_uuid(workspace)
    checked_uuid(runtime)
    verified = verify_google(gws, google)
    if not one(cli("workspace", "list"), "id", workspace, "workspace"):
        raise ValueError("workspace unavailable")
    owner = cli("user", "profile", "get")
    members = cli("workspace", "member", "list", workspace)
    if (not isinstance(owner, dict) or not isinstance(owner.get("id"), str) or not owner["id"]
            or not isinstance(members, list) or len(members) != 1
            or not isinstance(members[0], dict) or members[0].get("user_id") != owner["id"]
            or members[0].get("role") != "owner" or members[0].get("workspace_id") != workspace):
        raise ValueError("native owner or workspace membership mismatch")
    rt = one(cli("runtime", "list"), "id", runtime, "runtime")
    if not rt or rt.get("workspace_id") != workspace or rt.get("provider") != "opencode":
        raise ValueError("invalid runtime")
    agents = cli("agent", "list", "--include-archived")
    listing = cli("autopilot", "list")
    if not isinstance(listing, dict) or not isinstance(listing.get("autopilots"), list):
        raise ValueError("invalid autopilot listing")
    autopilots = listing["autopilots"]
    if ("total" in listing and (type(listing["total"]) is not int or listing["total"] != len(autopilots))):
        raise ValueError("incomplete autopilot listing")
    legacy_agents = [one(agents, "name", name, "agent")
                     for name in ("Gmail Intake Agent", "Chat Triage Agent")]
    legacy_ids = {checked_uuid(agent["id"]) for agent in legacy_agents if agent}
    for pilot in autopilots:
        if (not isinstance(pilot, dict) or not isinstance(pilot.get("title"), str)
                or not isinstance(pilot.get("workspace_id"), str)
                or pilot.get("status") not in ("active", "paused")):
            raise ValueError("invalid autopilot listing")
        if (pilot["workspace_id"] == workspace
                and (pilot["title"] in LEGACY_AUTOPILOTS or pilot.get("assignee_id") in legacy_ids)
                and pilot["status"] == "active"):
            raise ValueError("active legacy correspondence autopilot; pause and reconcile manually")
    existing = {role: one(agents, "name", data[0], "agent") for role, data in ROLES.items()}
    for role, record in existing.items():
        if record:
            identity = checked_uuid(record.get("id"))
            actual = cli("agent", "get", identity)
            if actual.get("id") != identity:
                raise ValueError("agent identity mismatch")
            check_agent(cli, actual, role, workspace, runtime,
                        expected_env(role, google, verified["label_id"]))
    role_ids = {}
    for role, (name, model, _) in ROLES.items():
        env = expected_env(role, google, verified["label_id"])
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
    return {"status": "prepared", "roles": role_ids, **verified}
