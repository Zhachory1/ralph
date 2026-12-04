"""Report source asset counts without loading skills or contacting a workspace."""

import argparse
import json
import os
from pathlib import Path
import stat
import sys


def require_type(path, matches, label):
    mode = path.lstat().st_mode
    if stat.S_ISLNK(mode):
        raise ValueError(f"{path}: symlink is not allowed")
    if not matches(mode):
        raise ValueError(f"{path}: expected {label}")


def source_root(path):
    if path is None:
        return Path(__file__).resolve().parents[1]
    path = Path.cwd() / path
    current = Path(path.anchor)
    for part in path.parts[1:]:
        current /= part
        require_type(current, stat.S_ISDIR, "a directory")
    return current


def reject_json_constant(_literal):
    raise ValueError("non-JSON numeric literal")


def count_roles(root):
    agents = root / "agents"
    require_type(agents, stat.S_ISDIR, "a directory")
    roster = agents / "roster.json"
    require_type(roster, stat.S_ISREG, "a regular file")
    try:
        data = json.loads(roster.read_text(encoding="utf-8"), parse_constant=reject_json_constant)
    except (ValueError, RecursionError):
        raise ValueError(f"{roster}: expected UTF-8 JSON") from None
    if not isinstance(data, dict) or not isinstance(data.get("agents"), list):
        raise ValueError(f"{roster}: expected an object with an agents list")

    count = 0
    for index, role in enumerate(data["agents"]):
        kind = role.get("kind") if isinstance(role, dict) else None
        if kind not in ("llm", "retired-process"):
            raise ValueError(f"{roster}: invalid role kind at agents[{index}]")
        count += kind == "llm"
    return count


def count_skills(skills):
    require_type(skills, stat.S_ISDIR, "a directory")
    pending = [skills]
    count = 0
    while pending:
        with os.scandir(pending.pop()) as entries:
            for entry in entries:
                mode = entry.stat(follow_symlinks=False).st_mode
                if stat.S_ISLNK(mode):
                    raise ValueError(f"{entry.path}: symlink is not allowed")
                if stat.S_ISDIR(mode):
                    pending.append(entry.path)
                elif stat.S_ISREG(mode) and entry.name == "SKILL.md":
                    count += 1
    return count


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, help="source checkout (defaults to this checkout)")
    args = parser.parse_args()
    try:
        root = source_root(args.root)
        summary = {
            "source_llm_roles": count_roles(root),
            "source_skill_definitions": count_skills(root / "skills"),
        }
    except (OSError, ValueError) as error:
        print(f"{parser.prog}: {error}", file=sys.stderr)
        return 1
    print(json.dumps(summary))
    return 0


if __name__ == "__main__":
    sys.exit(main())
