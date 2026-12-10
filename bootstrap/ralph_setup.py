"""Prepare the standard Ralph setup without starting agent work."""

import argparse
from contextlib import redirect_stdout
from functools import partial
import hashlib
import io
import json
import os
from pathlib import Path
import plistlib
import pwd
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit
import uuid

from bootstrap.multica_import import import_workspace, one
from bootstrap.multica_setup import DEFAULT_HOME, initialize
from bootstrap.chat_intake import validate_config as validate_chat
from bootstrap.correspondence_intake import validate_common
from bootstrap.gmail_intake import validate_config as validate_gmail
from bootstrap.pr_maintenance_poll import load_config
from bootstrap.pr_review_poll import load_scope, state_guard
from bootstrap.pr_review_schedule import prepare
from bootstrap.ralph_integrations import TriageBriefUpdate, prepare_integrations
from bootstrap.ralph_jobs import scheduled_command
from bootstrap import skill_bindings, style_skills, support_roles


ROOT = Path(__file__).resolve().parents[1]


class Blocker(ValueError):
    pass


def private_file(path):
    path = Path(path)
    if not path.is_absolute() or any((p / ".git").exists() for p in (path.resolve().parent, *path.resolve().parents)):
        raise Blocker("Private files must be absolute and outside Git.")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "r") as source:
        info = os.fstat(source.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or stat.S_IMODE(info.st_mode) & 0o077):
            raise Blocker("Private files must be owner-only regular files.")
        return json.load(source)


def checked_config(path):
    config = private_file(path)
    required = {"cli", "profile", "workspace_slug", "review_config", "maintenance_config", "google"}
    if not isinstance(config, dict) or not required <= config.keys() or config.keys() - required - {"runtime_name"}:
        raise Blocker("Setup configuration has missing or unknown fields.")
    if (not isinstance(config["cli"], str) or not os.path.isabs(config["cli"])
            or not os.path.isfile(config["cli"]) or not os.access(config["cli"], os.X_OK)):
        raise Blocker("Provide an absolute executable native CLI.")
    if not isinstance(config["profile"], str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", config["profile"]):
        raise Blocker("Provide a valid native profile name.")
    for key in ("workspace_slug", "runtime_name"):
        if key in config and (not isinstance(config[key], str) or not config[key].strip()):
            raise Blocker("Provide a nonempty workspace slug and runtime name.")
    google = config["google"]
    google_required = {"email", "chat_user", "gmail_dir", "chat_dir", "chat_spaces"}
    if (not isinstance(google, dict) or not google_required <= google.keys()
            or google.keys() - google_required - {"chat_replies", "identity_space", "chat_all_group_mentions", "chat_notify_space"}
            or type(google.get("chat_replies", False)) is not bool
            or type(google.get("chat_all_group_mentions", False)) is not bool
            or ("chat_notify_space" in google and (not isinstance(google["chat_notify_space"], str)
                                                   or not re.fullmatch(r"spaces/[A-Za-z0-9_-]{1,128}", google["chat_notify_space"])))
            or ("identity_space" in google
                and (not isinstance(google["identity_space"], str) or not google["identity_space"].strip()))
            or any(not isinstance(google[k], str) or not google[k].strip()
                   for k in ("email", "chat_user", "gmail_dir", "chat_dir"))
            or not isinstance(google["chat_spaces"], list)
            or any(not isinstance(x, str) or not x.strip() for x in google["chat_spaces"])):
        raise Blocker("Provide all Google setup fields, including the Chat space list; chat_replies must be boolean.")
    for key in ("review_config", "maintenance_config"):
        if not isinstance(config[key], str):
            raise Blocker("Provide absolute private PR configuration files.")
        private_file(config[key])
    return config


def run_json(argv, *, env=None, stdin=None, cwd=None):
    try:
        result = subprocess.run(argv, input=stdin, capture_output=True, text=True, check=True,
                                timeout=60, env=env, cwd=cwd)
        return json.loads(result.stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        raise Blocker("A CLI request failed. Check authentication and prerequisites.") from None


def native_cli(binary, profile, workspace=None):
    def call(*command, stdin=None):
        env = {k: v for k, v in os.environ.items() if not k.startswith("MULTICA_")}
        argv = [binary, "--profile", profile]
        if workspace:
            argv += ["--workspace-id", workspace]
        return run_json([*argv, *command, "--output", "json"], env=env, stdin=stdin)
    return call


def github_user(home):
    gh = Path(shutil.which("gh")).absolute()
    env = {"PATH": str(gh.parent) + os.pathsep + os.defpath,
           "GH_PROMPT_DISABLED": "1", "HOME": pwd.getpwuid(os.getuid()).pw_dir}
    return run_json([str(gh), "api", "user"], env=env, cwd=home)


def google_environment(binary):
    account = pwd.getpwuid(os.getuid())
    return {"PATH": str(Path(binary).parent) + os.pathsep + os.defpath,
            "HOME": account.pw_dir, "USER": account.pw_name, "LOGNAME": account.pw_name}


def google_binary():
    path = Path(shutil.which("gws"))
    return str(path.parent.resolve() / path.name)


def google_cli(directory, *command, binary=None, environment=None):
    if os.path.lexists("/.env"):
        raise Blocker("Root dotenv prevents isolated Google authentication.")
    binary = binary or google_binary()
    env = dict(environment if environment is not None else google_environment(binary))
    env["GOOGLE_WORKSPACE_CLI_CONFIG_DIR"] = directory
    return run_json([binary, *command], env=env, cwd="/")


def identifier(value):
    try:
        return str(uuid.UUID(value))
    except (ValueError, TypeError, AttributeError):
        raise Blocker("Native identity is missing or invalid.") from None


def private_directory(path):
    if path.is_symlink():
        raise Blocker("Private setup directory must not be a symlink.")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.stat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700:
        raise Blocker("Private setup directory must have owner-only mode 0700.")


def install_executable(path, content):
    private_directory(path.parent)

    def matches():
        if path.is_symlink() or not path.is_file():
            return False
        info = path.stat()
        return (info.st_uid == os.geteuid() and stat.S_IMODE(info.st_mode) == 0o700
                and path.read_bytes() == content)

    if path.exists() or path.is_symlink():
        if not matches():
            raise Blocker(f"Existing {path.name} launcher differs; reconcile it manually.")
        return path
    fd, temporary = tempfile.mkstemp(prefix=".ralph-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as output:
            os.fchmod(output.fileno(), 0o700)
            output.write(content)
            output.flush()
            os.fsync(output.fileno())
        try:
            os.link(temporary, path)
        except FileExistsError:
            if not matches():
                raise Blocker(f"Existing {path.name} launcher differs; reconcile it manually.") from None
    finally:
        os.unlink(temporary)
    return path


def launcher(home, args):
    command = " ".join(shlex.quote(str(arg)) for arg in args)
    content = ("#!/bin/sh\n"
               'if [ "$#" -eq 0 ]; then\n'
               f"  exec {command}\n"
               'elif [ "$#" -eq 1 ] && [ "$1" = "--enable-writes" ]; then\n'
               f"  exec {command} --enable-writes\n"
               "fi\nexit 2\n").encode()
    return install_executable(home / "bin" / "ralph-mcp", content)


def prepare_correspondence(home, config, workspace, owner, integrated, environment, runner):
    if (not isinstance(integrated, dict)
            or set(integrated) != {"status", "roles", "label_id", "identity_space"}
            or integrated["status"] != "prepared"
            or not isinstance(integrated["roles"], dict)
            or set(integrated["roles"]) != {"pr_review", "pr_maintainer", "correspondence", "chat_triage"}):
        raise ValueError("invalid integration result")
    roles = {key: identifier(value) for key, value in integrated["roles"].items()}
    if len(set(roles.values())) != 4 or not os.path.isabs(sys.executable):
        raise ValueError("invalid integration identities or Python executable")
    google = config["google"]
    common = {"workspace_id": workspace, "owner_user_id": owner, "owner_email": google["email"]}
    gmail = {**common, "worker_agent_id": roles["correspondence"],
             "google_config_dir": google["gmail_dir"], "label_id": integrated["label_id"]}
    chat = {**common, "worker_agent_id": roles["chat_triage"],
            "google_config_dir": google["chat_dir"], "owner_chat_user": google["chat_user"],
            "identity_space": integrated["identity_space"], "selected_spaces": google["chat_spaces"]}
    if google.get("chat_all_group_mentions") is True:
        chat["all_group_mentions"] = True
    if "chat_notify_space" in google:
        chat["notify_space"] = google["chat_notify_space"]
    validate_gmail(gmail)
    validate_common(chat)
    validate_chat(chat)
    directory = home / "correspondence-config"
    private_directory(directory)
    names = ("chat_intake.py", "correspondence_intake.py", "gmail_intake.py", "pr_review_poll.py")
    sources = {name: (ROOT / "bootstrap" / name).read_bytes() for name in names}
    digest = hashlib.sha256()
    for name, content in sources.items():
        digest.update(name.encode() + b"\0" + len(content).to_bytes(8, "big") + content)
    releases = home / "releases"
    release = releases / digest.hexdigest()
    for path in (releases, release, release / "bootstrap"):
        private_directory(path)
    if (set(p.name for p in release.iterdir()) != {"bootstrap"}
            or set(p.name for p in (release / "bootstrap").iterdir()) - set(names)):
        raise ValueError("unexpected correspondence release files")
    files = {release / "bootstrap" / name: content for name, content in sources.items()}
    legacy = {}
    for channel, channel_config in (("gmail", gmail), ("chat", chat)):
        config_path = directory / f"{channel}.json"
        plist_path = directory / f"{channel}.plist"
        job = {
            "Label": f"ai.ralph.{channel}-code-intake",
            # Prevent inherited Python paths or site-packages from shadowing this release.
            "ProgramArguments": [
                sys.executable, "-B", "-E", "-S", "-m", f"bootstrap.{channel}_intake",
                "--cli", config["cli"], "--profile", config["profile"],
                "--config", str(config_path),
                "--state-dir", str(home / f"{channel}-intake-state"), "--apply",
            ],
            "WorkingDirectory": str(release),
            "EnvironmentVariables": environment,
            "StartInterval": 900, "RunAtLoad": False, "Disabled": True, "Umask": 0o077,
        }
        legacy[plist_path] = plistlib.dumps(job)
        job["ProgramArguments"] = scheduled_command(runner, channel, job["ProgramArguments"])
        files[config_path] = (json.dumps(channel_config, sort_keys=True, indent=2) + "\n").encode()
        files[plist_path] = plistlib.dumps(job)

    def matches(path, content):
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except FileNotFoundError:
            return False
        with os.fdopen(fd, "rb") as source:
            info = os.fstat(source.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                    or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1
                    or source.read() not in (content, legacy.get(path))):
                raise ValueError("existing correspondence setup differs")
        return True

    for path, content in files.items():
        matches(path, content)
    for path, content in files.items():
        if matches(path, content):
            continue
        fd, temporary = tempfile.mkstemp(prefix=".correspondence-", dir=path.parent)
        try:
            with os.fdopen(fd, "wb") as output:
                os.fchmod(output.fileno(), 0o600)
                output.write(content)
                output.flush()
                os.fsync(output.fileno())
            try:
                os.link(temporary, path)
            except FileExistsError:
                if not matches(path, content):
                    raise ValueError("existing correspondence setup differs") from None
        finally:
            os.unlink(temporary)


def setup(config_path, home=DEFAULT_HOME, start_stack=False):
    config = checked_config(config_path)
    if any(os.environ.get(key) for key in ("MULTICA_TOKEN", "MULTICA_TASK_CONFIG_ROOT",
           "MULTICA_SERVER_URL", "MULTICA_WORKSPACE_ID", "GOOGLE_WORKSPACE_CLI_TOKEN",
           "GOOGLE_WORKSPACE_CLI_CREDENTIALS_FILE", "GOOGLE_APPLICATION_CREDENTIALS")):
        raise Blocker("Remove authentication and workspace overrides before using the owner profiles.")
    home = Path(home).expanduser().absolute()
    resolved = home.resolve()
    if any((p / ".git").exists() for p in (resolved, *resolved.parents)):
        raise Blocker("Setup home must be outside Git.")
    auto_load = [Path.home() / "Library/LaunchAgents", Path("/Library/LaunchAgents"),
                 Path("/Library/LaunchDaemons"), Path("/System/Library/LaunchAgents"),
                 Path("/System/Library/LaunchDaemons")]
    if any(path.resolve() in (resolved, *resolved.parents) for path in auto_load):
        raise Blocker("Setup home must be outside launchd auto-load directories.")
    if config["google"]["email"].lower() in str(home).lower():
        raise Blocker("Setup home must not include the Google email address.")
    if sys.platform != "darwin":
        raise Blocker("PR schedules require macOS; prepare them on the host.")
    for dependency in ("gh", "gws", "uv", "opencode"):
        if not shutil.which(dependency):
            raise Blocker("Install gh, gws, uv and opencode before setup.")
    try:
        review = load_scope(config["review_config"])
        maintenance = load_config(config["maintenance_config"])
    except (ValueError, OSError):
        raise Blocker("Review or maintenance configuration is invalid; check its private file and scope.") from None
    private_directory(home)
    actor = github_user(home)
    for scope in (review, maintenance):
        if (not isinstance(actor, dict) or not isinstance(actor.get("login"), str)
                or actor["login"].lower() != scope["publisher_login"].lower()
                or type(actor.get("id")) is not int or actor["id"] != scope["publisher_id"]):
            raise Blocker("GitHub publisher does not match both private configurations.")
    if start_stack:
        try:
            envfile = initialize(home)
        except ValueError as error:
            raise Blocker(str(error)) from None
        try:
            subprocess.run(["docker", "compose", "--env-file", str(envfile), "-f",
                            str(ROOT / "compose/multica.yaml"), "up", "-d", "--wait",
                            "--wait-timeout", "240", "--no-recreate"],
                           check=True, capture_output=True, timeout=300)
        except (OSError, subprocess.SubprocessError):
            raise Blocker("Stack start failed; check Docker and compose/MULTICA.md.") from None
    cli = native_cli(config["cli"], config["profile"])
    workspace_record = one(cli("workspace", "list"), "slug", config["workspace_slug"], "workspace")
    if not workspace_record:
        raise Blocker("Workspace unavailable; sign in and create or select it using compose/MULTICA.md.")
    workspace = identifier(workspace_record.get("id"))
    cli = native_cli(config["cli"], config["profile"], workspace)
    owner = identifier(cli("user", "profile", "get").get("id"))
    members = cli("workspace", "member", "list", workspace)
    member = one(members, "user_id", owner, "workspace owner")
    if not member or member.get("role") != "owner":
        raise Blocker("Sign in as the workspace owner using compose/MULTICA.md.")
    daemon = cli("daemon", "status")
    if not isinstance(daemon, dict) or daemon.get("status") != "running" or not daemon.get("daemon_id"):
        raise Blocker("Start the profile's host daemon using compose/MULTICA.md.")
    url = urlsplit(daemon.get("server_url") or "")
    if (url.scheme not in ("http", "https") or url.hostname not in ("localhost", "127.0.0.1", "::1")
            or url.username is not None or url.password is not None):
        raise Blocker("Use a profile and daemon connected to the local loopback Multica API.")
    runtimes = [r for r in cli("runtime", "list")
                if r.get("workspace_id") == workspace and r.get("provider") == "opencode"
                and r.get("status") == "online" and r.get("daemon_id") == daemon["daemon_id"]
                and ("runtime_name" not in config or r.get("name") == config["runtime_name"])]
    if len(runtimes) != 1:
        raise Blocker("Select one online host OpenCode runtime; set runtime_name if ambiguous.")
    runtime = identifier(runtimes[0].get("id"))
    try:
        with redirect_stdout(io.StringIO()):
            core_roles = import_workspace(cli, workspace, runtime)
    except (ValueError, KeyError, OSError):
        raise Blocker("Workspace import failed or differs; reconcile native records before retrying.") from None
    project = one(cli("project", "list"), "title", "Ralph", "project")
    cto = one(cli("agent", "list", "--include-archived"), "name", "Chief Technology Officer", "agent")
    if not project or not cto or project.get("archived_at") or cto.get("archived_at"):
        raise Blocker("Ralph project or CTO agent unavailable after import.")
    project_id, cto_id = identifier(project.get("id")), identifier(cto.get("id"))
    private_directory(home / "scan-status")
    runner = install_executable(home / "bin" / "ralph", (ROOT / "bootstrap/ralph_jobs.py").read_bytes())
    try:
        gws = google_binary()
        environment = google_environment(gws)
        with redirect_stdout(io.StringIO()):
            integrated = prepare_integrations(cli, partial(google_cli, binary=gws, environment=environment),
                                              workspace, runtime, config["google"])
        prepare_correspondence(home, config, workspace, owner, integrated, environment, runner)
    except TriageBriefUpdate as error:
        raise Blocker(str(error)) from None
    except (ValueError, KeyError, OSError, TypeError, ImportError):
        raise Blocker("Google integration unavailable or differs; verify both profiles, scopes, "
                      "spaces, Gmail label and existing native records.") from None
    try:
        support = support_roles.prepare(cli, workspace, runtime)
        if core_roles.keys() & support.keys():
            raise ValueError("Support roles conflict with the core roster.")
        core_roles = {**core_roles, **support}
    except (ValueError, OSError, KeyError, TypeError):
        raise Blocker("Support roles could not be prepared; reconcile their native records.") from None
    try:
        style_counts = style_skills.install(cli, core_roles, integrated["roles"])
    except (ValueError, OSError, KeyError, TypeError):
        raise Blocker("Style skills could not be installed; reconcile their native records and bindings.") from None
    try:
        bundled_counts = skill_bindings.install(cli, {**core_roles, **integrated["roles"]})
    except (ValueError, OSError, KeyError, TypeError):
        raise Blocker("Bundled skill bindings could not be installed; reconcile their native records.") from None
    private_directory(home)
    try:
        for flow, key in (("review", "review_config"), ("maintenance", "maintenance_config")):
            prepare(home, config[key], config["cli"], config["profile"], workspace, runtime, flow,
                    runner=runner)
        with state_guard(home / "pr-review-state"):
            pass
    except (ValueError, OSError):
        raise Blocker("PR schedules or shared lock differ or are unavailable; reconcile them manually.") from None
    receipts = home / "mcp-state"
    private_directory(receipts)
    path = launcher(home, [shutil.which("uv"), "run", "--script", ROOT / "bootstrap/ralph_mcp.py",
                           "--cli", config["cli"], "--profile", config["profile"],
                           "--workspace", workspace, "--project", project_id, "--cto-agent", cto_id,
                           "--owner-user", owner, "--state-dir", receipts,
                           "--review-config", config["review_config"],
                           "--maintenance-config", config["maintenance_config"],
                           "--pr-state-dir", home / "pr-review-state", "--pr-runtime", runtime])
    return {"mcp_registration": "opencode mcp add ralph -- " + shlex.quote(str(path)),
            "mcp_registration_scope": "Run from the chosen project to register there.",
            "job_status": shlex.quote(str(runner)) + " status",
            "style_skills": style_counts,
            "bundled_skill_bindings": bundled_counts,
            "status": "prepared",
            "components": {
                "mcp": "launcher installed; client registration required; writes off by default",
                "pr_review": "job prepared; setup did not load it",
                "pr_maintenance": "job prepared; setup did not load it",
                "gmail": "job prepared; separate fresh seed and activation required",
                "chat": "job prepared; separate fresh seed and activation required",
            }}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--home", type=Path, default=DEFAULT_HOME)
    parser.add_argument("--start-stack", action="store_true")
    args = parser.parse_args()
    try:
        result = setup(args.config, args.home, args.start_stack)
    except Blocker as error:
        print(f"Setup stopped: {error}", file=sys.stderr)
        return 1
    except (ValueError, OSError, KeyError, TypeError, subprocess.SubprocessError, ImportError):
        print("Setup stopped. Check private configuration, authentication and prerequisites; "
              "see compose/MULTICA.md. No readiness is claimed.", file=sys.stderr)
        return 1
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
