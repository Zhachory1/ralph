"""Cutover readiness evidence verifier accepts complete records and rejects malformed ones."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from ralph_control.cutover import EXPECTED_TRIGGERS, validate_cutover_record
from ralph_control.versions import version_manifest

ROOT = Path(__file__).resolve().parents[1]
REVISION = "a" * 40


def valid_record():
    return {
        "schema_version": 1,
        "owner_approval": {
            "approved": True,
            "approver": "owner",
            "window": "2027-01-02T10:00Z/2027-01-02T12:00Z",
        },
        "versions": {
            "repository_revision": REVISION,
            "manifest_digest": version_manifest()["manifest_digest"],
            "temporal": "1.24.2",
            "postgresql": "16.4",
            "tuff": "0.4.0",
            "opencode_image": "sha256:" + "b" * 64,
            "gateway_image": "sha256:" + "c" * 64,
            "deployment": "2027-01-02.1",
        },
        "memory": {
            "source": "legacy-memory",
            "destination": "temporal-memory",
            "rollback_source": "legacy-memory-snapshot-1",
            "evidence": "query returned expected record",
            "verified": True,
        },
        "documents": {
            "source": "legacy-documents",
            "destination": "temporal-documents",
            "rollback_source": "legacy-documents-snapshot-1",
            "evidence": "document read returned expected content",
            "verified": True,
        },
        "old_triggers": [
            {"label": label, "disabled": True, "readback": f"{label} disabled"}
            for label in EXPECTED_TRIGGERS
        ],
        "schedules": [
            {
                "id": "pr-review-discovery",
                "cadence_seconds": 300,
                "healthy_path_model_calls": 0,
                "active_triggers": 1,
            },
            {
                "id": "gmail-code-intake",
                "cadence_seconds": 600,
                "healthy_path_model_calls": 0,
                "active_triggers": 1,
            },
        ],
        "smoke": {
            "first_request": "plan -> review_cycle -> gate -> action",
            "approval_denied_no_side_effect": True,
            "memory_read": True,
            "document_read": True,
            "legacy_unreviewed_blocked": True,
        },
        "rollback": {
            "fence_drain": "workers stopped and workflows drained",
            "restored_config": "config revision 7",
            "unresolved_actions": 0,
        },
    }


class CutoverRecordValidationTests(unittest.TestCase):
    def assert_invalid(self, record, fragment=None, expected_digest=None):
        errors = validate_cutover_record(record, expected_digest)
        self.assertTrue(errors, "expected validation errors")
        if fragment is not None:
            self.assertTrue(
                any(fragment in error for error in errors),
                f"expected an error containing {fragment!r}, got {errors!r}",
            )
        return errors

    def test_valid_record(self):
        self.assertEqual(validate_cutover_record(valid_record()), [])

    def test_valid_record_with_explicit_expected_digest(self):
        digest = version_manifest()["manifest_digest"]
        self.assertEqual(validate_cutover_record(valid_record(), digest), [])

    def test_manifest_digest_mismatch(self):
        record = valid_record()
        record["versions"]["manifest_digest"] = "0" * 64
        self.assert_invalid(record, "manifest_digest")
        self.assertTrue(validate_cutover_record(valid_record(), "0" * 64))

    def test_non_object_and_missing_top_level_key(self):
        self.assert_invalid([], "expected an object")
        record = valid_record()
        del record["smoke"]
        self.assert_invalid(record, "missing key 'smoke'")

    def test_extra_top_level_and_nested_keys(self):
        record = valid_record()
        record["notes"] = "extra"
        self.assert_invalid(record, "unexpected key 'notes'")
        record = valid_record()
        record["versions"]["extra"] = "x"
        self.assert_invalid(record, "unexpected key 'extra'")
        record = valid_record()
        record["memory"]["extra"] = "x"
        self.assert_invalid(record, "unexpected key 'extra'")
        record = valid_record()
        record["old_triggers"][0]["extra"] = "x"
        self.assert_invalid(record, "unexpected key 'extra'")
        record = valid_record()
        record["schedules"][0]["extra"] = "x"
        self.assert_invalid(record, "unexpected key 'extra'")

    def test_bad_revision_and_shape(self):
        for revision in ("A" * 40, "a" * 39, "g" * 40, 123, "", None):
            record = valid_record()
            record["versions"]["repository_revision"] = revision
            self.assert_invalid(record, "repository_revision")
        record = valid_record()
        record["versions"]["temporal"] = ""
        self.assert_invalid(record, "versions.temporal")
        record = valid_record()
        record["memory"] = []
        self.assert_invalid(record, "memory: expected an object")
        record = valid_record()
        record["old_triggers"] = {}
        self.assert_invalid(record, "old_triggers: expected a list")
        record = valid_record()
        record["schedules"] = []
        self.assert_invalid(record, "schedules: expected a non-empty list")
        record = valid_record()
        record["schema_version"] = "1"
        self.assert_invalid(record, "schema_version")

    def test_bool_vs_int(self):
        record = valid_record()
        record["schema_version"] = True
        self.assert_invalid(record, "schema_version")
        record = valid_record()
        record["owner_approval"]["approved"] = 1
        self.assert_invalid(record, "owner_approval.approved")
        record = valid_record()
        record["memory"]["verified"] = 1
        self.assert_invalid(record, "memory.verified")
        record = valid_record()
        record["schedules"][0]["cadence_seconds"] = True
        self.assert_invalid(record, "cadence_seconds")
        record = valid_record()
        record["schedules"][0]["active_triggers"] = True
        self.assert_invalid(record, "active_triggers")
        record = valid_record()
        record["rollback"]["unresolved_actions"] = False
        self.assert_invalid(record, "unresolved_actions")
        record = valid_record()
        record["old_triggers"][0]["disabled"] = 1
        self.assert_invalid(record, "old_triggers[0].disabled")

    def test_trigger_labels_missing_duplicate_unexpected(self):
        record = valid_record()
        record["old_triggers"] = record["old_triggers"][:-1]
        self.assert_invalid(record, "missing trigger label")
        record = valid_record()
        record["old_triggers"][1]["label"] = record["old_triggers"][0]["label"]
        self.assert_invalid(record, "duplicate trigger label")
        record = valid_record()
        record["old_triggers"].append({"label": "ai.ralph.other", "disabled": True, "readback": "off"})
        self.assert_invalid(record, "unexpected trigger label")

    def test_trigger_disabled_false_and_empty_readback(self):
        record = valid_record()
        record["old_triggers"][0]["disabled"] = False
        self.assert_invalid(record, "old_triggers[0].disabled")
        record = valid_record()
        record["old_triggers"][0]["readback"] = ""
        self.assert_invalid(record, "old_triggers[0].readback")

    def test_schedule_checks(self):
        record = valid_record()
        record["schedules"][0]["cadence_seconds"] = 59
        self.assert_invalid(record, "cadence_seconds")
        record = valid_record()
        record["schedules"][0]["healthy_path_model_calls"] = 1
        self.assert_invalid(record, "healthy_path_model_calls")
        record = valid_record()
        record["schedules"][0]["active_triggers"] = 0
        self.assert_invalid(record, "active_triggers")
        record = valid_record()
        record["schedules"][0]["active_triggers"] = 2
        self.assert_invalid(record, "active_triggers")
        record = valid_record()
        record["schedules"][1]["id"] = record["schedules"][0]["id"]
        self.assert_invalid(record, "duplicate schedule id")
        record = valid_record()
        record["schedules"][0]["id"] = ""
        self.assert_invalid(record, "id")

    def test_unresolved_actions(self):
        record = valid_record()
        record["rollback"]["unresolved_actions"] = 1
        self.assert_invalid(record, "rollback.unresolved_actions")
        record = valid_record()
        record["rollback"]["fence_drain"] = ""
        self.assert_invalid(record, "rollback.fence_drain")

    def test_memory_and_document_unverified(self):
        for section in ("memory", "documents"):
            record = valid_record()
            record[section]["verified"] = False
            self.assert_invalid(record, f"{section}.verified")
            record = valid_record()
            record[section]["evidence"] = ""
            self.assert_invalid(record, f"{section}.evidence")
            record = valid_record()
            record[section]["source"] = "   "
            self.assert_invalid(record, f"{section}.source")
            record = valid_record()
            del record[section]["rollback_source"]
            self.assert_invalid(record, "missing key 'rollback_source'")

    def test_owner_approval_checks(self):
        record = valid_record()
        record["owner_approval"]["approved"] = False
        self.assert_invalid(record, "owner_approval.approved")
        record = valid_record()
        record["owner_approval"]["approver"] = ""
        self.assert_invalid(record, "owner_approval.approver")
        record = valid_record()
        record["owner_approval"]["window"] = ""
        self.assert_invalid(record, "owner_approval.window")

    def test_smoke_checks(self):
        record = valid_record()
        record["smoke"]["first_request"] = ""
        self.assert_invalid(record, "smoke.first_request")
        for key in ("approval_denied_no_side_effect", "memory_read", "document_read", "legacy_unreviewed_blocked"):
            record = valid_record()
            record["smoke"][key] = False
            self.assert_invalid(record, f"smoke.{key}")


class CutoverCliTests(unittest.TestCase):
    def run_cli(self, record_path):
        return subprocess.run(
            [sys.executable, "-m", "ralph_control.cutover", "--record", str(record_path)],
            cwd=ROOT,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )

    def test_valid_record_exits_zero(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "cutover-record.json"
            path.write_text(json.dumps(valid_record()), encoding="utf-8")
            os.chmod(path, 0o600)
            result = self.run_cli(path)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {"valid": True, "errors": []})

    def test_invalid_record_exits_nonzero(self):
        record = valid_record()
        record["rollback"]["unresolved_actions"] = 2
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "cutover-record.json"
            path.write_text(json.dumps(record), encoding="utf-8")
            result = self.run_cli(path)
        self.assertEqual(result.returncode, 1)
        payload = json.loads(result.stdout)
        self.assertFalse(payload["valid"])
        self.assertTrue(any("unresolved_actions" in error for error in payload["errors"]))

    def test_invalid_json_and_missing_file_exit_nonzero(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "cutover-record.json"
            path.write_text("{not json", encoding="utf-8")
            result = self.run_cli(path)
            self.assertEqual(result.returncode, 1)
            payload = json.loads(result.stdout)
            self.assertFalse(payload["valid"])
            self.assertTrue(payload["errors"])
            missing = Path(directory) / "missing.json"
            result = self.run_cli(missing)
            self.assertEqual(result.returncode, 1)
            payload = json.loads(result.stdout)
            self.assertFalse(payload["valid"])
            self.assertTrue(payload["errors"])


if __name__ == "__main__":
    unittest.main()
