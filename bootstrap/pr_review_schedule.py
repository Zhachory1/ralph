"""Prepare an unloaded, private launchd job for code-only PR discovery."""

import argparse
import json
import os
from pathlib import Path
import plistlib
import shutil
import stat
import sys
import tempfile

from bootstrap.multica_setup import DEFAULT_HOME
from bootstrap.pr_review_poll import load_scope
from bootstrap.ralph_jobs import scheduled_command


POLLER = Path(__file__).with_name("pr_review_poll.py")
MAINTENANCE_POLLER = Path(__file__).with_name("pr_maintenance_poll.py")
LABEL = "ai.ralph.pr-review-discovery"


def check_directory(path):
    if path.is_symlink() or (path.exists() and (
            not path.is_dir() or path.stat().st_uid != os.getuid()
            or stat.S_IMODE(path.stat().st_mode) & 0o022)):
        raise ValueError(f"unsafe discovery setup directory: {path}")


def reuse_file(path, content, mode, legacy=None):
    if not path.exists() and not path.is_symlink():
        return False
    if (path.is_symlink() or not path.is_file() or path.read_bytes() not in (content, legacy)
            or stat.S_IMODE(path.stat().st_mode) != mode):
        raise ValueError(f"existing discovery setup differs: {path}")
    return True


def prepare(home, config, cli, profile, workspace, runtime, flow="review", *, runner=None):
    if flow not in ("review", "maintenance"):
        raise ValueError("unknown PR intake flow")
    home = Path(home).expanduser().absolute()
    resolved = home.resolve()
    if any((path / ".git").exists() for path in (resolved, *resolved.parents)):
        raise ValueError("prepare discovery outside Git")
    auto_load = [Path.home() / "Library/LaunchAgents",
                 Path("/Library/LaunchAgents"), Path("/Library/LaunchDaemons"),
                 Path("/System/Library/LaunchAgents"), Path("/System/Library/LaunchDaemons")]
    if any(path.resolve() in (resolved, *resolved.parents) for path in auto_load):
        raise ValueError("prepare discovery outside launchd auto-load directories")
    config = Path(config).expanduser().absolute()
    cli = Path(cli).expanduser().absolute()
    if flow == "maintenance":
        from bootstrap.pr_maintenance_poll import load_config
        load_config(config)
    else:
        load_scope(config)
    if not cli.is_file() or not os.access(cli, os.X_OK):
        raise ValueError("native CLI must be an executable file")
    gh = shutil.which("gh")
    if not gh:
        raise ValueError("GitHub CLI gh must be available on PATH")
    stem = "pr-review" if flow == "review" else "pr-maintenance"
    script = home / "bin" / (stem + "-poll.py")
    plist = home / (stem + "-discovery.plist")
    check_directory(home)
    check_directory(script.parent)
    job = {
        "Label": LABEL if flow == "review" else "ai.ralph.pr-maintenance-discovery",
        "ProgramArguments": [
            sys.executable, str(script), "--cli", str(cli), "--profile", profile,
            "--workspace", workspace, "--runtime", runtime, "--config", str(config),
            "--state-dir", str(home / "pr-review-state"), "--apply",
        ],
        "WorkingDirectory": str(home),
        "EnvironmentVariables": {
            "PATH": str(Path(gh).absolute().parent) + os.pathsep + os.defpath,
            "GH_PROMPT_DISABLED": "1",
        },
        "StartInterval": 900,
        "RunAtLoad": False,
        "Disabled": True,
        "Umask": 0o077,
    }
    legacy = {}
    if runner is not None:
        legacy[plist] = plistlib.dumps(job)
        job["ProgramArguments"] = scheduled_command(runner, stem, job["ProgramArguments"])
    source = POLLER if flow == "review" else MAINTENANCE_POLLER
    files = {script: (source.read_bytes(), 0o700), plist: (plistlib.dumps(job), 0o600)}
    if flow == "maintenance":
        files[home / "bin/pr_review_poll.py"] = (POLLER.read_bytes(), 0o700)
    for path, (content, mode) in files.items():
        reuse_file(path, content, mode, legacy.get(path))
    home.mkdir(parents=True, exist_ok=True, mode=0o700)
    check_directory(home)
    for path, (content, mode) in files.items():
        check_directory(path.parent)
        if reuse_file(path, content, mode, legacy.get(path)):
            continue
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        check_directory(path.parent)
        fd, temporary = tempfile.mkstemp(prefix=".review-", dir=path.parent)
        try:
            with os.fdopen(fd, "wb") as output:
                os.fchmod(output.fileno(), mode)
                output.write(content)
                output.flush()
                os.fsync(output.fileno())
            try:
                os.link(temporary, path)
            except FileExistsError:
                if not reuse_file(path, content, mode, legacy.get(path)):
                    raise ValueError(f"existing discovery setup differs: {path}")
        finally:
            os.unlink(temporary)
    return {"script": str(script), "plist": str(plist),
            "interval_seconds": 900, "loaded": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", type=Path, default=DEFAULT_HOME)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--cli", required=True)
    parser.add_argument("--profile", required=True)
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--runtime", required=True)
    parser.add_argument("--flow", choices=("review", "maintenance"), default="review")
    args = parser.parse_args()
    try:
        result = prepare(args.home, args.config, args.cli, args.profile,
                         args.workspace, args.runtime, args.flow)
    except (ValueError, OSError) as error:
        print(f"Setup stopped: {error}", file=sys.stderr)
        return 1
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
