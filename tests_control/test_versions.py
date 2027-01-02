"""Cutover version pins are deterministic and cover every registered role/template."""

import json
from pathlib import Path
import subprocess
import sys
import unittest

from ralph_control.contracts import canonical_json, sha256_text
from ralph_control.plans import ROLE_REGISTRY, TEMPLATES
from ralph_control.versions import version_manifest


class VersionManifestTests(unittest.TestCase):
    def test_manifest_is_deterministic_and_covers_registries(self):
        first = version_manifest()
        second = version_manifest()
        self.assertEqual(first, second)
        self.assertEqual(first["schema_version"], 1)
        self.assertEqual({item["id"] for item in first["templates"]},
                         {template_id for template_id, _ in TEMPLATES})
        self.assertEqual({item["name"] for item in first["roles"]}, set(ROLE_REGISTRY))
        for item in first["templates"]:
            self.assertEqual(item["version"], TEMPLATES[(item["id"], item["version"])]["plan_version"])
        for item in first["roles"]:
            self.assertEqual(item["version"], ROLE_REGISTRY[item["name"]]["version"])
        body = {key: value for key, value in first.items() if key != "manifest_digest"}
        self.assertEqual(first["manifest_digest"], sha256_text(canonical_json(body)))

    def test_cli_prints_the_same_manifest(self):
        root = Path(__file__).resolve().parents[1]
        result = subprocess.run(
            [sys.executable, "-m", "ralph_control.versions"],
            cwd=root, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), version_manifest())


if __name__ == "__main__":
    unittest.main()
