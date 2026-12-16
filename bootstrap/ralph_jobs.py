#!/usr/bin/env python3
"""Check the four Ralph launchd schedules and their latest scan records."""

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile


LABELS = {
    "pr-review": "ai.ralph.pr-review-discovery",
    "pr-maintenance": "ai.ralph.pr-maintenance-discovery",
    "gmail": "ai.ralph.gmail-code-intake",
    "chat": "ai.ralph.chat-code-intake",
}
COUNTERS = ("candidates", "admitted", "created", "updated", "deferred", "unchanged")
LOG_LIMIT = 64 * 1024
STAMP = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ")


def scheduled_command(runner, job, command):
    return [sys.executable, "-B", "-I", "-S", str(runner), "_run", job, "--", *command]


def record_path(home, job):
    directory = home / "scan-status"
    info = directory.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid()
            or stat.S_IMODE(info.st_mode) != 0o700):
        raise ValueError("unsafe scan status directory")
    if job not in LABELS:
        raise ValueError("unknown Ralph job")
    return directory / f"{job}.json"


def counters(value):
    return {key: value[key] for key in COUNTERS
            if key in value and type(value[key]) is int and value[key] >= 0}


def read_record(home, job):
    try:
        path = record_path(home, job)
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, "r", encoding="utf-8") as file:
        info = os.fstat(file.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1
                or info.st_size > 4096):
            raise ValueError("unsafe scan status file")
        try:
            value = json.load(file)
        except RecursionError:
            raise ValueError("invalid scan status file") from None
    if (not isinstance(value, dict)
            or set(value) != {"last_attempt", "exit_code", "last_success", "counts"}
            or type(value["exit_code"]) is not int
            or not isinstance(value["counts"], dict) or value["counts"] != counters(value["counts"])
            or not isinstance(value["last_attempt"], str) or not STAMP.fullmatch(value["last_attempt"])
            or (value["last_success"] is not None and
                (not isinstance(value["last_success"], str) or not STAMP.fullmatch(value["last_success"])))):
        raise ValueError("invalid scan status file")
    return value


def save_record(home, job, code, values):
    path = record_path(home, job)
    previous = read_record(home, job)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    latest = {"last_attempt": now, "exit_code": code, "counts": values,
              "last_success": now if code == 0 else (previous or {}).get("last_success")}
    fd, temp = tempfile.mkstemp(prefix=".scan-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump(latest, file)
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def append_log(home, job, code, error):
    # launchd discards the jobs' stderr, so keep failures where an operator can read them.
    path = record_path(home, job).with_suffix(".log")
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    text = " | ".join(line.strip() for line in error[-LOG_LIMIT // 8:]
                      .decode("utf-8", "replace").splitlines() if line.strip())
    content = f"{now} exit {code}: {text or 'no error output'}\n".encode()
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        pass
    else:
        with os.fdopen(fd, "rb") as file:
            info = os.fstat(file.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                    or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1):
                raise ValueError("unsafe scan log file")
            file.seek(max(0, info.st_size - LOG_LIMIT))
            content = file.read(LOG_LIMIT) + content
    if len(content) > LOG_LIMIT:
        content = content[-LOG_LIMIT:]
        content = content[content.find(b"\n") + 1:]
    fd, temp = tempfile.mkstemp(prefix=".scan-log-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as file:
            file.write(content)
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def record_scan(home, job, command):
    error = b""
    try:
        result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except OSError:
        code = 127
        error = b"scan command could not start"
    else:
        code = result.returncode
        error = result.stderr
        sys.stderr.buffer.write(error)
        sys.stderr.flush()
    try:
        values = {}
        if code == 0:
            summary = json.loads(result.stdout)
            values = counters(summary) if isinstance(summary, dict) else {}
            if "candidates" not in values:
                raise ValueError("missing scan counters")
        save_record(home, job, code, values)
    except (ValueError, OSError, RecursionError):
        print("Ralph could not update the private scan record.", file=sys.stderr)
    if code:
        try:
            append_log(home, job, code, error)
        except (ValueError, OSError):
            print("Ralph could not update the private scan log.", file=sys.stderr)
    return code


def scheduler_status(label):
    try:
        result = subprocess.run(
            ["/bin/launchctl", "print", f"gui/{os.getuid()}/{label}"],
            capture_output=True, text=True, timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode:
        return "not loaded" if f'Could not find service "{label}"' in result.stderr else None
    match = re.search(r"(?m)^\s*state = (.+)$", result.stdout)
    if match and match[1] in ("running", "not running"):
        return "loaded (running)" if match[1] == "running" else "loaded (idle)"
    return "loaded"


def status(home):
    rows, code = [], 0
    for job, label in LABELS.items():
        scheduler = scheduler_status(label)
        if scheduler is None:
            code = 1
            scheduler = "scheduler status unavailable"
        try:
            record = read_record(home, job)
        except (ValueError, OSError):
            code = 1
            scan = "scan record unavailable"
        else:
            if record is None:
                scan = "no recorded scan"
            else:
                result = record["exit_code"]
                scan = "last scan succeeded" if result == 0 else f"last scan failed (exit {result})"
                scan += f" at {record['last_attempt']}"
                if record["counts"]:
                    scan += " (" + ", ".join(f"{k}={v}" for k, v in record["counts"].items()) + ")"
                scan += f"; last success: {record['last_success'] or 'none recorded'}"
        rows.append(f"{job}: {scheduler}; {scan}")
    return rows, code


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("status",))
    home = Path(__file__).resolve().parent.parent
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) > 3 and argv[0] == "_run" and argv[1] in LABELS and argv[2] == "--":
        code = record_scan(home, argv[1], argv[3:])
        return code if code >= 0 else 128 - code
    parser.parse_args(argv)
    rows, code = status(home)
    print("\n".join(rows))
    return code


if __name__ == "__main__":
    sys.exit(main())
