"""Render execution-only OpenCode primary profiles for direct PR tasks."""

import argparse
import json
import os
import re
import sys

REVIEW_RESULT = ".ralph/direct-review-result.json"


def reviewer_profile(python_path, helper_path, config_path):
    paths = (python_path, helper_path, config_path)
    if any(not isinstance(path, str) or not re.fullmatch(r"/[A-Za-z0-9_./-]+", path)
           or os.path.normpath(path) != path for path in paths):
        raise ValueError("Profile commands require fixed absolute paths")
    commands = [
        "{} {} {} --review-config {}".format(python_path, helper_path, action, config_path)
        for action in ("begin", "record-result")
    ]
    permissions = [
        {"action": "subagent", "resource": "*", "effect": "deny"},
        {"action": "edit", "resource": "*", "effect": "deny"},
        {"action": "edit", "resource": REVIEW_RESULT, "effect": "allow"},
        {"action": "external_directory", "resource": "*", "effect": "deny"},
        {"action": "shell", "resource": "*", "effect": "deny"},
    ]
    permissions.extend({"action": "shell", "resource": command, "effect": "allow"} for command in commands)
    frontmatter = {"description": "Review pinned pull requests using the trusted helper",
                   "mode": "primary", "permissions": permissions}
    system = ("Review the assigned pull request. Use the provided helper commands and fixed result file. "
               "Do not run PR tests, launch other agents, or publish directly.")
    return "---\n" + json.dumps(frontmatter, indent=2) + "\n---\n" + system + "\n"


def maintainer_profile():
    frontmatter = {
        "description": "Repair the assigned pull request through checked publication",
        "mode": "primary",
        "permissions": [{"action": "subagent", "resource": "*", "effect": "deny"}],
    }
    system = (
        "Execute only the assigned maintenance task. Use its trusted helper for "
        "preflight, preparation and checked publication. "
        "Diagnose, make scoped fixes, merge the actual target base locally and run focused tests. "
        "Normal PR review checks the pushed head; do not create other agents or plan a fleet. "
        "Keep unknown writes for readback and stop on a hold. "
        "Do not merge a pull request, rebase, force-push or bypass the managed GitHub identity."
    )
    return "---\n" + json.dumps(frontmatter, indent=2) + "\n---\n" + system + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description="Render a direct PR worker profile offline.")
    parser.add_argument("role", choices=("reviewer", "maintainer"))
    parser.add_argument("--python")
    parser.add_argument("--helper")
    parser.add_argument("--config")
    args = parser.parse_args(argv)
    try:
        if args.role == "maintainer":
            if any((args.python, args.helper, args.config)):
                raise ValueError("Maintainer inherits existing writer permissions; no command paths needed")
            text = maintainer_profile()
        else:
            text = reviewer_profile(args.python, args.helper, args.config)
    except ValueError as error:
        parser.error(str(error))
    print(text, end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
