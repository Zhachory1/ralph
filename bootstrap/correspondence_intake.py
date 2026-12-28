"""Shared, code-only correspondence admission with durable replay protection."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys

from bootstrap.pr_review_poll import (assignment_source, load_scope, native_issues, save_intent,
                                      state_guard, stop_reason)


ROLES = {"gmail": "Correspondence Agent", "chat": "Chat Message Triage Agent"}


class ProviderNotFound(Exception):
    pass


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def validate_common(config):
    for key in ("workspace_id", "owner_user_id", "worker_agent_id", "owner_email", "google_config_dir"):
        if not isinstance(config.get(key), str) or not config[key].strip():
            raise ValueError("invalid correspondence configuration")
    if not os.path.isabs(config["google_config_dir"]):
        raise ValueError("Google configuration directory must be absolute")
    if (not re.fullmatch(r"[^@\s`]+@[^@\s`]+", config["owner_email"])
            or any(ord(c) < 32 or c == "`" for c in config["google_config_dir"])):
        raise ValueError("invalid Google identity or directory")


def native_context(cli, config, channel):
    owner = cli("user", "profile", "get")
    workspaces = cli("workspace", "list")
    members = cli("workspace", "member", "list", config["workspace_id"])
    agent = cli("agent", "get", config["worker_agent_id"])
    if (not isinstance(owner, dict) or owner.get("id") != config["owner_user_id"]
            or not isinstance(workspaces, list)
            or sum(isinstance(w, dict) and w.get("id") == config["workspace_id"] for w in workspaces) != 1
            or not isinstance(members, list) or len(members) != 1
            or not isinstance(members[0], dict) or members[0].get("user_id") != config["owner_user_id"]
            or members[0].get("role") != "owner" or members[0].get("workspace_id") != config["workspace_id"]
            or not isinstance(agent, dict) or agent.get("id") != config["worker_agent_id"]
            or agent.get("workspace_id") != config["workspace_id"] or agent.get("archived_at")
            or agent.get("name") != ROLES[channel]):
        raise ValueError("native owner, workspace or agent mismatch")


def verify_issue(cli, config, issue, title, payload_hash):
    if (not isinstance(issue, dict) or not isinstance(issue.get("id"), str) or not issue["id"]
            or issue.get("title") != title or not isinstance(issue.get("description"), str)
            or digest(issue["description"]) != payload_hash
            or issue.get("workspace_id") != config["workspace_id"]
            or issue.get("creator_type") != "member" or issue.get("creator_id") != config["owner_user_id"]
            or issue.get("assignee_type") != "agent" or issue.get("assignee_id") != config["worker_agent_id"]
            or issue.get("project_id") or issue.get("parent_issue_id")):
        raise ValueError("uncertain native issue")
    if not assignment_source(cli("issue", "runs", issue["id"]), issue["id"], config["worker_agent_id"]):
        raise ValueError("missing native assignment run")


def run_intake(channel, config, state_dir, google, cli, discover, *, seed=False, apply=False, after=None):
    validate_common(config)
    profile = getattr(cli, "profile", None)
    if (not isinstance(channel, str) or channel not in ROLES
            or not isinstance(profile, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", profile)
            or seed and apply):
        raise ValueError("invalid intake scope")
    binding = digest(json.dumps([channel, profile, config], sort_keys=True, separators=(",", ":")))
    with state_guard(state_dir) as path:
        if path.is_symlink():
            raise ValueError("invalid intake state")
        state = None
        if path.exists():
            info = path.stat()
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                    or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1):
                raise ValueError("invalid intake state")
            state = json.loads(path.read_text())
            if (not isinstance(state, dict) or set(state) != {"binding", "cursor", "receipts"}
                    or state["binding"] != binding or not isinstance(state["cursor"], dict)
                    or not isinstance(state["receipts"], dict)):
                raise ValueError("intake scope or state mismatch")
        identity = google("auth", "status")
        if (not isinstance(identity, dict) or identity.get("token_valid") is not True
                or not isinstance(identity.get("user"), str)
                or identity["user"].lower() != config["owner_email"].lower()):
            raise ValueError("Google account mismatch")
        if seed:
            if state is not None:
                raise ValueError("intake already seeded")
            cursor, sources = discover(google, config, None)
            if not isinstance(cursor, dict) or sources != []:
                raise ValueError("invalid seed")
            save_intent(path, {"binding": binding, "cursor": cursor, "receipts": {}})
            return {"candidates": 0, "admitted": 0, "deferred": 0}
        if state is None:
            raise ValueError("intake must be seeded")

        pending = [(key, value) for key, value in state["receipts"].items()
                   if isinstance(value, dict) and value.get("issue_id") is None]
        if any(not isinstance(k, str) or not isinstance(v, dict)
               or set(v) != {"payload_hash", "issue_id"}
               or not re.fullmatch(r"[0-9a-f]{64}", k)
               or not isinstance(v["payload_hash"], str)
               or not re.fullmatch(r"[0-9a-f]{64}", v["payload_hash"])
               or (v["issue_id"] is not None and not isinstance(v["issue_id"], str))
               for k, v in state["receipts"].items()):
            raise ValueError("invalid receipt")
        if pending:
            native_context(cli, config, channel)
            issues = native_issues(cli)
            for key, receipt in pending:
                title = f"{channel.capitalize()} correspondence {key}"
                matches = [issue for issue in issues if issue.get("title") == title]
                if len(matches) != 1:
                    raise ValueError("pending issue requires reconciliation")
                verify_issue(cli, config, matches[0], title, receipt["payload_hash"])
                if apply:
                    receipt["issue_id"] = matches[0]["id"]
                    save_intent(path, state)
            if not apply:
                raise ValueError("pending issue requires reconciliation")

        cursor, sources = discover(google, config, state["cursor"])
        if not isinstance(cursor, dict) or not isinstance(sources, list):
            raise ValueError("invalid discovery result")
        keys = set()
        new = []
        for source in sources:
            if (not isinstance(source, tuple) or len(source) != 2
                    or not all(isinstance(v, str) and v for v in source)):
                raise ValueError("invalid source")
            key = digest(channel + "\0" + source[0])
            if key in keys:
                raise ValueError("duplicate source")
            keys.add(key)
            if key not in state["receipts"]:
                new.append((key, source[1]))
        result = {"candidates": len(sources), "admitted": 0, "deferred": max(0, len(new) - 20)}
        if not apply:
            return result
        if new:
            native_context(cli, config, channel)
            for key, description in new[:20]:
                title = f"{channel.capitalize()} correspondence {key}"
                payload = f"<!-- ralph-correspondence:{channel}:{key} -->\n\n{description}"
                if any(issue.get("title") == title for issue in native_issues(cli)):
                    raise ValueError("unexpected native issue requires reconciliation")
                native_context(cli, config, channel)
                receipt = {"payload_hash": digest(payload), "issue_id": None}
                state["receipts"][key] = receipt
                save_intent(path, state)
                created = cli("issue", "create", "--title", title, "--description-stdin",
                              "--status", "todo", "--assignee-id", config["worker_agent_id"],
                              "--pr-auto-complete", "off", stdin=payload)
                if not isinstance(created, dict) or not isinstance(created.get("id"), str):
                    raise ValueError("uncertain native create")
                if created.get("status") != "todo":
                    raise ValueError("uncertain native create")
                saved = cli("issue", "get", created["id"])
                if not isinstance(saved, dict) or saved.get("id") != created["id"]:
                    raise ValueError("uncertain native create")
                verify_issue(cli, config, saved, title, receipt["payload_hash"])
                receipt["issue_id"] = saved["id"]
                save_intent(path, state)
                result["admitted"] += 1
        if not result["deferred"]:
            state["cursor"] = cursor
            save_intent(path, state)
        if after is not None:
            after(state["receipts"], Path(state_dir))
        return result


def main(channel, validate_config, discover, after=None):
    parser = argparse.ArgumentParser()
    for name in ("config", "state-dir", "cli", "profile"):
        parser.add_argument("--" + name, required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--seed", action="store_true")
    mode.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    try:
        if "MULTICA_TASK_CONFIG_ROOT" in os.environ or "MULTICA_TOKEN" in os.environ:
            raise ValueError("managed or overridden authentication is not supported")
        config = load_scope(args.config, validate_config)
        validate_common(config)
        if not os.path.isabs(args.cli) or not os.path.isabs(args.state_dir):
            raise ValueError("CLI and state paths must be absolute")

        def run(command, stdin=None, env=None, cwd=None):
            result = subprocess.run(command, input=stdin, text=True, capture_output=True,
                                    check=True, timeout=120, env=env, cwd=cwd)
            return json.loads(result.stdout)

        def google(*parts, params=None, body=None):
            if os.path.lexists("/.env"):
                raise ValueError("root dotenv prevents isolated Google authentication")
            env = {k: v for k, v in os.environ.items()
                   if not k.startswith("GOOGLE_WORKSPACE_CLI_") and k != "GOOGLE_APPLICATION_CREDENTIALS"}
            env["GOOGLE_WORKSPACE_CLI_CONFIG_DIR"] = config["google_config_dir"]
            command = ["gws", *parts]
            if params is not None:
                command += ["--params", json.dumps(params)]
            if body is not None:
                command += ["--json", json.dumps(body)]
            try:
                return run(command, env=env, cwd="/")
            except subprocess.CalledProcessError as exc:
                try:
                    response = json.loads(exc.stdout)
                except (TypeError, ValueError):
                    response = None
                error = response.get("error") if isinstance(response, dict) else None
                if (isinstance(error, dict) and type(error.get("code")) is int
                        and error["code"] == 404):
                    raise ProviderNotFound("Google resource not found") from None
                raise

        def cli(*parts, stdin=None):
            if "MULTICA_TASK_CONFIG_ROOT" in os.environ or "MULTICA_TOKEN" in os.environ:
                raise ValueError("managed or overridden authentication is not supported")
            env = {k: v for k, v in os.environ.items() if not k.startswith("MULTICA_")}
            return run([args.cli, "--profile", args.profile, "--workspace-id", config["workspace_id"],
                        *parts, "--output", "json"], stdin, env)

        cli.profile = args.profile
        hook = after(config, google, cli) if after and args.apply else None
        print(json.dumps(run_intake(channel, config, args.state_dir, google, cli, discover,
                                    seed=args.seed, apply=args.apply, after=hook)))
    except Exception as error:
        print(f"Correspondence intake stopped ({stop_reason(error)}); "
              "reconcile state before retrying.", file=sys.stderr)
        return 1
    return 0
