"""Render the direct reviewer's restricted OpenCode primary profile."""

import json
import os
import re


def reviewer_profile(python_path, helper_path, review_config):
    paths = (python_path, helper_path, review_config)
    if any(not isinstance(path, str) or not re.fullmatch(r"/[A-Za-z0-9_./-]+", path)
           or os.path.normpath(path) != path for path in paths):
        raise ValueError("Profile commands require fixed absolute paths")
    commands = [
        "{} {} {} --review-config {}".format(python_path, helper_path, action, review_config)
        for action in ("begin", "record-result")
    ]
    permissions = [
        {"action": "subagent", "resource": "*", "effect": "deny"},
        {"action": "edit", "resource": "*", "effect": "deny"},
        {"action": "edit", "resource": ".ralph/*/result.json", "effect": "allow"},
        {"action": "shell", "resource": "*", "effect": "deny"},
    ]
    permissions.extend({"action": "shell", "resource": command, "effect": "allow"} for command in commands)
    frontmatter = {"description": "Review pinned pull requests using the trusted helper",
                   "mode": "primary", "permissions": permissions}
    system = ("Review the assigned pull request. Use the provided helper commands and fixed result file. "
              "Do not run PR tests, launch other agents, or publish directly.")
    return "---\n" + json.dumps(frontmatter, indent=2) + "\n---\n" + system + "\n"
