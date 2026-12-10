"""Install the login-time startup, watchdog and keep-awake launch agents."""

import argparse
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys

SCRIPT = Path(__file__).with_name("ralph-startup.sh")
STARTUP = "com.zhach.ralph-startup"
KEEP_AWAKE = "com.zhach.ralph-caffeinate"


def _write(path, data, mode):
    # Replace, never rewrite in place: bash reads a running script incrementally.
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name("." + path.name + ".tmp")
    temp.write_bytes(data)
    temp.chmod(mode)
    os.replace(temp, path)


def _python_dir():
    """Directory of the interpreter running this installer, by its stable PATH name when it has one."""
    if sys.version_info < (3, 10):
        raise ValueError("run the installer with Python 3.10 or newer")
    found = shutil.which("python3")
    if found and Path(found).resolve() == Path(sys.executable).resolve():
        return Path(found).parent
    return Path(sys.executable).parent


def install(agents, bin_dir, repo, load=False):
    agents, bin_dir, repo = (Path(p).expanduser().absolute() for p in (agents, bin_dir, repo))
    if not repo.is_dir():
        raise ValueError("repo must be an existing directory")
    script = bin_dir / "ralph-startup"
    jobs = {
        STARTUP: {
            "Label": STARTUP,
            "ProgramArguments": ["/bin/bash", str(script)],
            "EnvironmentVariables": {
                "RALPH_REPO": str(repo),
                "PATH": f"{_python_dir()}:/usr/bin:/bin:/usr/sbin:/sbin",
            },
            "RunAtLoad": True,
            "StartInterval": 600,
            "ProcessType": "Standard",
        },
        KEEP_AWAKE: {
            "Label": KEEP_AWAKE,
            "ProgramArguments": ["/usr/bin/caffeinate", "-i", "-m", "-s"],
            "RunAtLoad": True,
            "KeepAlive": True,
            "ProcessType": "Background",
        },
    }
    _write(script, SCRIPT.read_bytes(), 0o755)
    for label, job in jobs.items():
        _write(agents / (label + ".plist"), plistlib.dumps(job), 0o644)
    if load:
        domain = f"gui/{os.getuid()}"
        for label in jobs:
            subprocess.run(["/bin/launchctl", "bootout", f"{domain}/{label}"], check=False)
            subprocess.run(["/bin/launchctl", "bootstrap", domain, str(agents / (label + ".plist"))], check=True)
    return {"script": str(script), "agents": [str(agents / (label + ".plist")) for label in jobs], "loaded": load}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", default=str(Path(__file__).resolve().parents[1]))
    parser.add_argument("--load", action="store_true", help="bootstrap the agents now; loading the startup agent runs it")
    args = parser.parse_args()
    home = Path.home()
    print(install(home / "Library/LaunchAgents", home / ".local/bin", args.repo, load=args.load))


if __name__ == "__main__":
    main()
