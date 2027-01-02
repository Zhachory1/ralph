"""Cutover verifier accepts complete stage records matching tested pins and rejects malformed ones."""

import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest import mock

from ralph_control.cutover import (
    DEFAULT_TARGET_CHECKOUT,
    KNOWN_LEGACY_TRIGGERS,
    STAGES,
    VERSION_KEYS,
    _extract_snapshot,
    checkout_identity,
    validate_checkout_identity,
    validate_cutover_record,
    validate_pins,
)
from ralph_control.versions import version_manifest

ROOT = Path(__file__).resolve().parents[1]
REVISION = "a" * 40


def valid_pins():
    return {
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
        "rollback_versions": {
            "repository_revision": "e" * 40,
            "manifest_digest": version_manifest()["manifest_digest"],
            "temporal": "1.23.0",
            "postgresql": "16.3",
            "tuff": "0.3.0",
            "opencode_image": "sha256:" + "d" * 64,
            "gateway_image": "sha256:" + "f" * 64,
            "deployment": "2026-12-01.5",
        },
        "legacy_triggers": list(KNOWN_LEGACY_TRIGGERS),
        "replacement_schedules": [
            {"id": "pr-review-discovery", "cadence_seconds": 300},
            {"id": "gmail-code-intake", "cadence_seconds": 600},
        ],
    }


def valid_pre_record(pins=None):
    pins = pins or valid_pins()
    return {
        "schema_version": 1,
        "owner_approval": {
            "approved": True,
            "approver": "owner",
            "window": "2027-01-02T10:00Z/2027-01-02T12:00Z",
        },
        "versions": dict(pins["versions"]),
    }


def valid_post_record(pins=None):
    pins = pins or valid_pins()
    return {
        "schema_version": 1,
        "versions": dict(pins["versions"]),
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
            for label in pins["legacy_triggers"]
        ],
        "schedules": [
            {
                "id": item["id"],
                "cadence_seconds": item["cadence_seconds"],
                "healthy_path_model_calls": 0,
                "active_triggers": 1,
            }
            for item in pins["replacement_schedules"]
        ],
        "smoke": {
            "first_request": "plan -> review_cycle -> gate -> action",
            "approval_denied_no_side_effect": True,
            "memory_read": True,
            "document_read": True,
            "legacy_unreviewed_blocked": True,
        },
    }


def valid_rollback_record(pins=None):
    pins = pins or valid_pins()
    return {
        "schema_version": 1,
        "fence_drain": "workers stopped and workflows drained",
        "restored_versions": dict(pins["rollback_versions"]),
        "unresolved_actions": 0,
        "memory_read_verified": True,
        "document_read_verified": True,
    }


def run_git(cwd, *args):
    result = subprocess.run(
        ["git", "-C", str(cwd), "-c", "user.name=Test", "-c", "user.email=test@example.invalid", *args],
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if result.returncode != 0:
        raise AssertionError(result.stderr)
    return result


def record_for(stage, pins=None):
    if stage == "pre":
        return valid_pre_record(pins)
    if stage == "post":
        return valid_post_record(pins)
    return valid_rollback_record(pins)


class PinsValidationTests(unittest.TestCase):
    def assert_pins_invalid(self, pins, fragment=None):
        errors = validate_pins(pins)
        self.assertTrue(errors, "expected pins validation errors")
        if fragment is not None:
            self.assertTrue(
                any(fragment in error for error in errors),
                f"expected an error containing {fragment!r}, got {errors!r}",
            )

    def test_valid_pins(self):
        self.assertEqual(validate_pins(valid_pins()), [])

    def test_pins_reject_null_and_non_object(self):
        self.assert_pins_invalid(None, "pins: expected an object")
        self.assert_pins_invalid([], "pins: expected an object")
        self.assert_pins_invalid("pins", "pins: expected an object")

    def test_pins_manifest_digest_shape_is_not_bound_to_verifier_checkout(self):
        pins = valid_pins()
        pins["versions"]["manifest_digest"] = "sha256:target-checkout-only"
        pins["rollback_versions"]["manifest_digest"] = "sha256:restored-checkout-only"
        self.assertNotEqual(pins["versions"]["manifest_digest"], version_manifest()["manifest_digest"])
        self.assertNotEqual(pins["rollback_versions"]["manifest_digest"], version_manifest()["manifest_digest"])
        self.assertEqual(validate_pins(pins), [])
        self.assertEqual(validate_cutover_record(valid_pre_record(pins), pins, "pre"), [])
        self.assertEqual(validate_cutover_record(valid_rollback_record(pins), pins, "rollback"), [])
        pins = valid_pins()
        pins["versions"]["manifest_digest"] = ""
        self.assert_pins_invalid(pins, "pins.versions.manifest_digest")
        pins = valid_pins()
        pins["rollback_versions"]["manifest_digest"] = ""
        self.assert_pins_invalid(pins, "pins.rollback_versions.manifest_digest")

    def test_pins_shape_and_keys(self):
        self.assert_pins_invalid([], "expected an object")
        pins = valid_pins()
        pins["extra"] = "x"
        self.assert_pins_invalid(pins, "unexpected key 'extra'")
        pins = valid_pins()
        del pins["legacy_triggers"]
        self.assert_pins_invalid(pins, "missing key 'legacy_triggers'")
        pins = valid_pins()
        del pins["rollback_versions"]
        self.assert_pins_invalid(pins, "missing key 'rollback_versions'")
        pins = valid_pins()
        pins["versions"]["extra"] = "x"
        self.assert_pins_invalid(pins, "unexpected key 'extra'")
        pins = valid_pins()
        pins["rollback_versions"]["extra"] = "x"
        self.assert_pins_invalid(pins, "unexpected key 'extra'")
        pins = valid_pins()
        pins["versions"]["repository_revision"] = "A" * 40
        self.assert_pins_invalid(pins, "repository_revision")
        pins = valid_pins()
        pins["rollback_versions"]["repository_revision"] = "A" * 40
        self.assert_pins_invalid(pins, "pins.rollback_versions.repository_revision")
        pins = valid_pins()
        pins["versions"]["temporal"] = ""
        self.assert_pins_invalid(pins, "pins.versions.temporal")
        pins = valid_pins()
        pins["rollback_versions"]["temporal"] = ""
        self.assert_pins_invalid(pins, "pins.rollback_versions.temporal")

    def test_pins_inventory_validation(self):
        pins = valid_pins()
        pins["legacy_triggers"] = []
        self.assert_pins_invalid(pins, "legacy_triggers")
        pins = valid_pins()
        pins["legacy_triggers"].append(pins["legacy_triggers"][0])
        self.assert_pins_invalid(pins, "duplicate legacy trigger")
        pins = valid_pins()
        pins["legacy_triggers"][0] = ""
        self.assert_pins_invalid(pins, "legacy_triggers[0]")
        pins = valid_pins()
        pins["replacement_schedules"] = []
        self.assert_pins_invalid(pins, "replacement_schedules")
        pins = valid_pins()
        pins["replacement_schedules"][0]["cadence_seconds"] = 59
        self.assert_pins_invalid(pins, "cadence_seconds")
        pins = valid_pins()
        pins["replacement_schedules"][0]["cadence_seconds"] = True
        self.assert_pins_invalid(pins, "cadence_seconds")
        pins = valid_pins()
        pins["replacement_schedules"][1]["id"] = pins["replacement_schedules"][0]["id"]
        self.assert_pins_invalid(pins, "duplicate schedule id")
        pins = valid_pins()
        pins["replacement_schedules"][0]["extra"] = "x"
        self.assert_pins_invalid(pins, "unexpected key 'extra'")


class StageRecordValidationTests(unittest.TestCase):
    def assert_invalid(self, record, stage, fragment=None, pins=None):
        errors = validate_cutover_record(record, pins if pins is not None else valid_pins(), stage)
        self.assertTrue(errors, "expected validation errors")
        if fragment is not None:
            self.assertTrue(
                any(fragment in error for error in errors),
                f"expected an error containing {fragment!r}, got {errors!r}",
            )
        return errors

    def test_valid_records_for_every_stage(self):
        for stage in STAGES:
            with self.subTest(stage=stage):
                self.assertEqual(validate_cutover_record(record_for(stage), valid_pins(), stage), [])

    def test_invalid_stage(self):
        self.assertTrue(validate_cutover_record(valid_pre_record(), valid_pins(), "cutover"))

    def test_pins_errors_are_reported(self):
        pins = valid_pins()
        pins["versions"]["repository_revision"] = "bad-revision"
        self.assert_invalid(valid_pre_record(), "pre", "repository_revision", pins=pins)

    def test_null_and_malformed_record_rejected(self):
        for stage in STAGES:
            self.assert_invalid(None, stage, f"record ({stage}): expected an object")
            self.assert_invalid([], stage, f"record ({stage}): expected an object")
            self.assert_invalid("null", stage, f"record ({stage}): expected an object")
        for stage in STAGES:
            errors = validate_cutover_record(record_for(stage), None, stage)
            self.assertTrue(any("pins: expected an object" in error for error in errors), errors)
            errors = validate_cutover_record(record_for(stage), [], stage)
            self.assertTrue(any("pins: expected an object" in error for error in errors), errors)

    def test_stage_specific_keys_are_exact(self):
        pre = valid_pre_record()
        pre["memory"] = valid_post_record()["memory"]
        self.assert_invalid(pre, "pre", "unexpected key 'memory'")
        post = valid_post_record()
        post["rollback"] = {"fence_drain": "x", "restored_config": "x", "unresolved_actions": 0}
        self.assert_invalid(post, "post", "unexpected key 'rollback'")
        rollback = valid_rollback_record()
        rollback["versions"] = valid_pins()["versions"]
        self.assert_invalid(rollback, "rollback", "unexpected key 'versions'")
        rollback = valid_rollback_record()
        rollback["restored_config"] = "config revision 7"
        self.assert_invalid(rollback, "rollback", "unexpected key 'restored_config'")
        rollback = valid_rollback_record()
        del rollback["memory_read_verified"]
        self.assert_invalid(rollback, "rollback", "missing key 'memory_read_verified'")
        rollback = valid_rollback_record()
        del rollback["restored_versions"]
        self.assert_invalid(rollback, "rollback", "missing key 'restored_versions'")

    def test_pre_does_not_require_post_or_rollback_evidence(self):
        pre = valid_pre_record()
        self.assertNotIn("smoke", pre)
        self.assertNotIn("rollback", pre)
        self.assertEqual(validate_cutover_record(pre, valid_pins(), "pre"), [])

    def test_post_does_not_require_rollback_evidence(self):
        post = valid_post_record()
        self.assertNotIn("rollback", post)
        self.assertNotIn("fence_drain", post)
        self.assertEqual(validate_cutover_record(post, valid_pins(), "post"), [])

    def test_target_identity_uses_stage_pins(self):
        pins = valid_pins()
        forward_identity = (pins["versions"]["repository_revision"], pins["versions"]["manifest_digest"])
        rollback_identity = (
            pins["rollback_versions"]["repository_revision"],
            pins["rollback_versions"]["manifest_digest"],
        )
        self.assertEqual(
            validate_cutover_record(valid_pre_record(pins), pins, "pre", target_identity=forward_identity), []
        )
        self.assertEqual(
            validate_cutover_record(valid_post_record(pins), pins, "post", target_identity=forward_identity), []
        )
        self.assertEqual(
            validate_cutover_record(valid_rollback_record(pins), pins, "rollback", target_identity=rollback_identity),
            [],
        )
        errors = validate_cutover_record(valid_pre_record(pins), pins, "pre", target_identity=rollback_identity)
        self.assertTrue(any("target checkout" in error for error in errors), errors)
        errors = validate_cutover_record(valid_rollback_record(pins), pins, "rollback", target_identity=forward_identity)
        self.assertTrue(any("target checkout" in error for error in errors), errors)

    def test_target_identity_manifest_mismatch(self):
        pins = valid_pins()
        identity = (pins["versions"]["repository_revision"], "0" * 64)
        errors = validate_cutover_record(valid_post_record(pins), pins, "post", target_identity=identity)
        self.assertTrue(any("version_manifest() digest" in error for error in errors), errors)

    def test_validate_cutover_record_accepts_revision_separately_from_digest(self):
        pins = valid_pins()
        revision = pins["versions"]["repository_revision"]
        self.assertEqual(
            validate_cutover_record(valid_pre_record(pins), pins, "pre", actual_revision=revision), []
        )
        errors = validate_cutover_record(valid_pre_record(pins), pins, "pre", actual_revision="b" * 40)
        self.assertTrue(any("Git HEAD revision" in error for error in errors), errors)
        self.assertFalse(any("version_manifest() digest" in error for error in errors), errors)
        rollback_pin = pins["rollback_versions"]
        self.assertEqual(
            validate_cutover_record(
                valid_rollback_record(pins), pins, "rollback", actual_revision=rollback_pin["repository_revision"]
            ),
            [],
        )
        errors = validate_cutover_record(
            valid_post_record(pins),
            pins,
            "post",
            actual_revision=revision,
            actual_manifest_digest="0" * 64,
        )
        self.assertTrue(any("version_manifest() digest" in error for error in errors), errors)

    def test_schema_version_checks(self):
        for stage in STAGES:
            for bad in ("1", True, 2, None):
                record = record_for(stage)
                record["schema_version"] = bad
                self.assert_invalid(record, stage, "schema_version")

    def test_versions_mismatch_per_field(self):
        for stage in ("pre", "post"):
            for key in VERSION_KEYS:
                with self.subTest(stage=stage, key=key):
                    pins = valid_pins()
                    record = record_for(stage, pins)
                    if key == "repository_revision":
                        record["versions"][key] = "d" * 40
                    else:
                        record["versions"][key] = "different-" + pins["versions"][key]
                    self.assert_invalid(record, stage, f"versions.{key}")

    def test_versions_manifest_mismatch_against_pins(self):
        pins = valid_pins()
        record = valid_post_record(pins)
        record["versions"]["manifest_digest"] = "0" * 64
        self.assert_invalid(record, "post", "versions.manifest_digest", pins=pins)

    def test_versions_shape(self):
        for stage in ("pre", "post"):
            record = record_for(stage)
            record["versions"]["extra"] = "x"
            self.assert_invalid(record, stage, "unexpected key 'extra'")
            record = record_for(stage)
            del record["versions"]["deployment"]
            self.assert_invalid(record, stage, "missing key 'deployment'")
            record = record_for(stage)
            record["versions"]["repository_revision"] = "A" * 40
            self.assert_invalid(record, stage, "repository_revision")
            record = record_for(stage)
            record["versions"]["temporal"] = ""
            self.assert_invalid(record, stage, "versions.temporal")

    def test_pre_owner_approval_checks(self):
        record = valid_pre_record()
        record["owner_approval"]["approved"] = False
        self.assert_invalid(record, "pre", "owner_approval.approved")
        record = valid_pre_record()
        record["owner_approval"]["approved"] = 1
        self.assert_invalid(record, "pre", "owner_approval.approved")
        record = valid_pre_record()
        record["owner_approval"]["approver"] = ""
        self.assert_invalid(record, "pre", "owner_approval.approver")
        record = valid_pre_record()
        record["owner_approval"]["window"] = ""
        self.assert_invalid(record, "pre", "owner_approval.window")
        record = valid_pre_record()
        record["owner_approval"]["extra"] = "x"
        self.assert_invalid(record, "pre", "unexpected key 'extra'")
        record = valid_pre_record()
        del record["owner_approval"]
        self.assert_invalid(record, "pre", "missing key 'owner_approval'")


class PostRecordValidationTests(unittest.TestCase):
    assert_invalid = StageRecordValidationTests.assert_invalid

    def test_legacy_trigger_labels_missing_extra_duplicate(self):
        record = valid_post_record()
        record["old_triggers"] = record["old_triggers"][:-1]
        self.assert_invalid(record, "post", "missing legacy trigger")
        record = valid_post_record()
        record["old_triggers"].append({"label": "ai.ralph.unlisted", "disabled": True, "readback": "off"})
        self.assert_invalid(record, "post", "unexpected trigger label")
        record = valid_post_record()
        record["old_triggers"][1]["label"] = record["old_triggers"][0]["label"]
        self.assert_invalid(record, "post", "duplicate trigger label")
        record = valid_post_record()
        record["old_triggers"] = {}
        self.assert_invalid(record, "post", "old_triggers: expected a list")

    def test_extra_discovered_legacy_trigger_accepted_when_in_pins(self):
        pins = valid_pins()
        pins["legacy_triggers"].append("ai.ralph.discovered-extra")
        record = valid_post_record(pins)
        self.assertEqual(len(record["old_triggers"]), len(KNOWN_LEGACY_TRIGGERS) + 1)
        self.assertEqual(validate_cutover_record(record, pins, "post"), [])

    def test_old_trigger_disabled_and_readback(self):
        record = valid_post_record()
        record["old_triggers"][0]["disabled"] = False
        self.assert_invalid(record, "post", "old_triggers[0].disabled")
        record = valid_post_record()
        record["old_triggers"][0]["disabled"] = 1
        self.assert_invalid(record, "post", "old_triggers[0].disabled")
        record = valid_post_record()
        record["old_triggers"][0]["readback"] = ""
        self.assert_invalid(record, "post", "old_triggers[0].readback")
        record = valid_post_record()
        record["old_triggers"][0]["extra"] = "x"
        self.assert_invalid(record, "post", "unexpected key 'extra'")

    def test_schedule_completeness_against_pins(self):
        record = valid_post_record()
        record["schedules"] = record["schedules"][:-1]
        self.assert_invalid(record, "post", "missing replacement schedule")
        record = valid_post_record()
        record["schedules"].append({
            "id": "unlisted-schedule",
            "cadence_seconds": 60,
            "healthy_path_model_calls": 0,
            "active_triggers": 1,
        })
        self.assert_invalid(record, "post", "unexpected schedule id")
        record = valid_post_record()
        record["schedules"][1]["id"] = record["schedules"][0]["id"]
        self.assert_invalid(record, "post", "duplicate schedule id")
        record = valid_post_record()
        record["schedules"] = []
        self.assert_invalid(record, "post", "schedules: expected a non-empty list")

    def test_schedule_cadence_and_healthy_path(self):
        record = valid_post_record()
        record["schedules"][0]["cadence_seconds"] = record["schedules"][0]["cadence_seconds"] + 1
        self.assert_invalid(record, "post", "does not match pins cadence")
        record = valid_post_record()
        record["schedules"][0]["cadence_seconds"] = 59
        self.assert_invalid(record, "post", "cadence_seconds")
        record = valid_post_record()
        record["schedules"][0]["cadence_seconds"] = True
        self.assert_invalid(record, "post", "cadence_seconds")
        record = valid_post_record()
        record["schedules"][0]["healthy_path_model_calls"] = 1
        self.assert_invalid(record, "post", "healthy_path_model_calls")
        record = valid_post_record()
        record["schedules"][0]["healthy_path_model_calls"] = False
        self.assert_invalid(record, "post", "healthy_path_model_calls")
        record = valid_post_record()
        record["schedules"][0]["active_triggers"] = 0
        self.assert_invalid(record, "post", "active_triggers")
        record = valid_post_record()
        record["schedules"][0]["active_triggers"] = 2
        self.assert_invalid(record, "post", "active_triggers")
        record = valid_post_record()
        record["schedules"][0]["active_triggers"] = True
        self.assert_invalid(record, "post", "active_triggers")
        record = valid_post_record()
        record["schedules"][0]["extra"] = "x"
        self.assert_invalid(record, "post", "unexpected key 'extra'")

    def test_memory_and_document_checks(self):
        for section in ("memory", "documents"):
            record = valid_post_record()
            record[section]["verified"] = False
            self.assert_invalid(record, "post", f"{section}.verified")
            record = valid_post_record()
            record[section]["verified"] = 1
            self.assert_invalid(record, "post", f"{section}.verified")
            record = valid_post_record()
            record[section]["evidence"] = ""
            self.assert_invalid(record, "post", f"{section}.evidence")
            record = valid_post_record()
            record[section]["source"] = "   "
            self.assert_invalid(record, "post", f"{section}.source")
            record = valid_post_record()
            del record[section]["rollback_source"]
            self.assert_invalid(record, "post", "missing key 'rollback_source'")
            record = valid_post_record()
            record[section]["extra"] = "x"
            self.assert_invalid(record, "post", "unexpected key 'extra'")

    def test_smoke_checks(self):
        record = valid_post_record()
        record["smoke"]["first_request"] = ""
        self.assert_invalid(record, "post", "smoke.first_request")
        for key in ("approval_denied_no_side_effect", "memory_read", "document_read", "legacy_unreviewed_blocked"):
            record = valid_post_record()
            record["smoke"][key] = False
            self.assert_invalid(record, "post", f"smoke.{key}")
            record = valid_post_record()
            record["smoke"][key] = 1
            self.assert_invalid(record, "post", f"smoke.{key}")


class RollbackRecordValidationTests(unittest.TestCase):
    assert_invalid = StageRecordValidationTests.assert_invalid

    def test_rollback_succeeds_from_matching_restored_manifest(self):
        pins = valid_pins()
        record = valid_rollback_record(pins)
        identity = (
            pins["rollback_versions"]["repository_revision"],
            pins["rollback_versions"]["manifest_digest"],
        )
        self.assertEqual(validate_cutover_record(record, pins, "rollback", target_identity=identity), [])

    def test_rollback_succeeds_with_known_good_verifier_from_different_manifest(self):
        pins = valid_pins()
        pins["versions"]["manifest_digest"] = "sha256:target-forward-only"
        pins["rollback_versions"]["manifest_digest"] = "sha256:target-restored-only"
        record = valid_rollback_record(pins)
        identity = (
            pins["rollback_versions"]["repository_revision"],
            pins["rollback_versions"]["manifest_digest"],
        )
        self.assertEqual(validate_cutover_record(record, pins, "rollback", target_identity=identity), [])

    def test_rollback_fails_when_target_manifest_differs_from_rollback_pin(self):
        pins = valid_pins()
        record = valid_rollback_record(pins)
        identity = (pins["rollback_versions"]["repository_revision"], "0" * 64)
        errors = validate_cutover_record(record, pins, "rollback", target_identity=identity)
        self.assertTrue(any("version_manifest() digest" in error for error in errors), errors)

    def test_rollback_fails_when_target_revision_differs_from_rollback_pin(self):
        pins = valid_pins()
        record = valid_rollback_record(pins)
        identity = ("b" * 40, pins["rollback_versions"]["manifest_digest"])
        errors = validate_cutover_record(record, pins, "rollback", target_identity=identity)
        self.assertTrue(any("Git HEAD revision" in error for error in errors), errors)

    def test_pre_post_ignore_rollback_manifest_pins(self):
        pins = valid_pins()
        pins["rollback_versions"]["manifest_digest"] = "0" * 64
        pins["rollback_versions"]["repository_revision"] = "e" * 40
        forward_identity = (pins["versions"]["repository_revision"], pins["versions"]["manifest_digest"])
        self.assertEqual(
            validate_cutover_record(valid_pre_record(pins), pins, "pre", target_identity=forward_identity), []
        )
        self.assertEqual(
            validate_cutover_record(valid_post_record(pins), pins, "post", target_identity=forward_identity), []
        )

    def test_restored_versions_mismatch_per_field(self):
        for key in VERSION_KEYS:
            with self.subTest(key=key):
                pins = valid_pins()
                record = valid_rollback_record(pins)
                if key == "repository_revision":
                    record["restored_versions"][key] = "f" * 40
                else:
                    record["restored_versions"][key] = "different-" + pins["rollback_versions"][key]
                self.assert_invalid(record, "rollback", f"restored_versions.{key}", pins=pins)

    def test_restored_revision_from_forward_pins_is_rejected(self):
        pins = valid_pins()
        record = valid_rollback_record(pins)
        record["restored_versions"]["repository_revision"] = pins["versions"]["repository_revision"]
        self.assert_invalid(record, "rollback", "restored_versions.repository_revision")

    def test_restored_versions_shape(self):
        record = valid_rollback_record()
        record["restored_versions"]["extra"] = "x"
        self.assert_invalid(record, "rollback", "unexpected key 'extra'")
        record = valid_rollback_record()
        del record["restored_versions"]["deployment"]
        self.assert_invalid(record, "rollback", "missing key 'deployment'")
        record = valid_rollback_record()
        record["restored_versions"]["repository_revision"] = "A" * 40
        self.assert_invalid(record, "rollback", "restored_versions.repository_revision")
        record = valid_rollback_record()
        record["restored_versions"] = []
        self.assert_invalid(record, "rollback", "restored_versions: expected an object")

    def test_rollback_evidence_checks(self):
        record = valid_rollback_record()
        record["unresolved_actions"] = 1
        self.assert_invalid(record, "rollback", "unresolved_actions")
        record = valid_rollback_record()
        record["unresolved_actions"] = False
        self.assert_invalid(record, "rollback", "unresolved_actions")
        record = valid_rollback_record()
        record["fence_drain"] = ""
        self.assert_invalid(record, "rollback", "fence_drain")
        record = valid_rollback_record()
        record["memory_read_verified"] = False
        self.assert_invalid(record, "rollback", "memory_read_verified")
        record = valid_rollback_record()
        record["memory_read_verified"] = 1
        self.assert_invalid(record, "rollback", "memory_read_verified")
        record = valid_rollback_record()
        record["document_read_verified"] = 1
        self.assert_invalid(record, "rollback", "document_read_verified")
        record = valid_rollback_record()
        record["extra"] = "x"
        self.assert_invalid(record, "rollback", "unexpected key 'extra'")


class CheckoutIdentityTests(unittest.TestCase):
    def test_default_target_is_verifier_repo_root(self):
        self.assertEqual(DEFAULT_TARGET_CHECKOUT, ROOT)

    def test_pure_identity_match_and_mismatch(self):
        pin = {"repository_revision": "a" * 40, "manifest_digest": "digest-1"}
        self.assertEqual(validate_checkout_identity("a" * 40, "digest-1", pin), [])
        errors = validate_checkout_identity("b" * 40, "digest-1", pin)
        self.assertTrue(any("Git HEAD revision" in error for error in errors), errors)
        errors = validate_checkout_identity("a" * 40, "digest-2", pin)
        self.assertTrue(any("version_manifest() digest" in error for error in errors), errors)
        errors = validate_checkout_identity(None, None, pin)
        self.assertEqual(len(errors), 2)
        errors = validate_checkout_identity("", "", pin)
        self.assertEqual(len(errors), 2)
        self.assertTrue(validate_checkout_identity("a" * 40, "digest-1", None))

    def test_missing_manifest_digest_fails_with_known_good_instruction(self):
        pin = {"repository_revision": "a" * 40, "manifest_digest": "digest-1"}
        errors = validate_checkout_identity("a" * 40, None, pin)
        self.assertEqual(len(errors), 1)
        self.assertIn("known-good checkout", errors[0])
        self.assertIn("ralph_control.versions", errors[0])

    def test_current_checkout_identity_reads_git_head_and_manifest(self):
        revision, manifest_digest, errors = checkout_identity(ROOT)
        self.assertEqual(errors, [])
        self.assertRegex(revision, r"^[0-9a-f]{40}$")
        self.assertEqual(manifest_digest, version_manifest()["manifest_digest"])

    def test_missing_target_checkout_directory(self):
        revision, manifest_digest, errors = checkout_identity(ROOT / "missing-checkout-dir")
        self.assertIsNone(revision)
        self.assertIsNone(manifest_digest)
        self.assertTrue(any("directory is missing" in error for error in errors), errors)

    def test_target_checkout_without_versions_module_fails_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory)
            result = subprocess.run(
                ["git", "-C", str(target), "init", "-q"],
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            (target / "README.md").write_text("pre-cutover checkout\n", encoding="utf-8")
            run_git(target, "add", ".")
            run_git(target, "commit", "-q", "-m", "pre-cutover")
            revision, manifest_digest, errors = checkout_identity(target)
        self.assertRegex(revision, r"^[0-9a-f]{40}$")
        self.assertIsNone(manifest_digest)
        self.assertTrue(any("known-good checkout" in error for error in errors), errors)
        self.assertTrue(any("ralph_control.versions" in error for error in errors), errors)

    @staticmethod
    def make_decoy(directory, digest):
        decoy = Path(directory) / "decoy"
        (decoy / "ralph_control").mkdir(parents=True)
        (decoy / "ralph_control" / "__init__.py").write_text("", encoding="utf-8")
        (decoy / "ralph_control" / "versions.py").write_text(
            "def version_manifest():\n    return {'manifest_digest': %r}\n" % digest, encoding="utf-8",
        )
        return decoy

    def make_git_repo(self, target, files=None):
        target.mkdir(parents=True, exist_ok=True)
        result = subprocess.run(
            ["git", "-C", str(target), "init", "-q"],
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        for relative, content in (files or {"README.md": "checkout\n"}).items():
            path = target / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        run_git(target, "add", ".")
        run_git(target, "commit", "-q", "-m", "target")
        return run_git(target, "rev-parse", "HEAD").stdout.strip()

    def test_pythonpath_does_not_supply_target_manifest(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "target"
            self.make_git_repo(target)
            decoy = self.make_decoy(directory, "sha256:decoy-matches")
            with mock.patch.dict(os.environ, {"PYTHONPATH": str(decoy)}):
                revision, manifest_digest, errors = checkout_identity(target)
        self.assertRegex(revision, r"^[0-9a-f]{40}$")
        self.assertIsNone(manifest_digest)
        self.assertTrue(any("version manifest unavailable" in error for error in errors), errors)

    def test_symlinked_versions_module_outside_target_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "target"
            self.make_git_repo(target, {"ralph_control/__init__.py": ""})
            decoy = self.make_decoy(directory, "sha256:decoy-matches")
            os.symlink(decoy / "ralph_control" / "versions.py", target / "ralph_control" / "versions.py")
            run_git(target, "add", ".")
            run_git(target, "commit", "-q", "-m", "add symlink")
            revision, manifest_digest, errors = checkout_identity(target)
        self.assertRegex(revision, r"^[0-9a-f]{40}$")
        self.assertIsNone(manifest_digest)
        self.assertTrue(any("version manifest unavailable" in error for error in errors), errors)

    def test_symlinked_package_directory_outside_target_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            decoy = self.make_decoy(directory, "sha256:decoy-matches")
            target = Path(directory) / "target"
            self.make_git_repo(target)
            os.symlink(decoy / "ralph_control", target / "ralph_control", target_is_directory=True)
            run_git(target, "add", ".")
            run_git(target, "commit", "-q", "-m", "add symlink package")
            revision, manifest_digest, errors = checkout_identity(target)
        self.assertRegex(revision, r"^[0-9a-f]{40}$")
        self.assertIsNone(manifest_digest)
        self.assertTrue(any("version manifest unavailable" in error for error in errors), errors)

    def test_clean_committed_target_reads_manifest_from_snapshot(self):
        digest = "sha256:committed-snapshot"
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "target"
            head = self.make_git_repo(
                target,
                {
                    "ralph_control/__init__.py": "",
                    "ralph_control/versions.py": (
                        "def version_manifest():\n    return {'manifest_digest': %r}\n" % digest
                    ),
                },
            )
            revision, manifest_digest, errors = checkout_identity(target)
        self.assertEqual(errors, [])
        self.assertEqual(revision, head)
        self.assertEqual(manifest_digest, digest)

    def test_dirty_worktree_fails_closed_without_running_modified_module(self):
        digest = "sha256:committed-snapshot"
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "target"
            head = self.make_git_repo(
                target,
                {
                    "ralph_control/__init__.py": "",
                    "ralph_control/versions.py": (
                        "def version_manifest():\n    return {'manifest_digest': %r}\n" % digest
                    ),
                },
            )
            (target / "ralph_control" / "versions.py").write_text(
                "def version_manifest():\n    return {'manifest_digest': 'sha256:tampered'}\n",
                encoding="utf-8",
            )
            revision, manifest_digest, errors = checkout_identity(target)
        self.assertEqual(revision, head)
        self.assertIsNone(manifest_digest)
        self.assertTrue(any("uncommitted or untracked changes" in error for error in errors), errors)

    def test_untracked_file_marks_worktree_dirty(self):
        digest = "sha256:committed-snapshot"
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "target"
            self.make_git_repo(
                target,
                {
                    "ralph_control/__init__.py": "",
                    "ralph_control/versions.py": (
                        "def version_manifest():\n    return {'manifest_digest': %r}\n" % digest
                    ),
                },
            )
            (target / "untracked.txt").write_text("scratch\n", encoding="utf-8")
            revision, manifest_digest, errors = checkout_identity(target)
        self.assertRegex(revision, r"^[0-9a-f]{40}$")
        self.assertIsNone(manifest_digest)
        self.assertTrue(any("uncommitted or untracked changes" in error for error in errors), errors)

    def test_git_replace_refs_are_ignored(self):
        digest = "sha256:original-manifest"
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "target"
            head_a = self.make_git_repo(
                target,
                {
                    "ralph_control/__init__.py": "",
                    "ralph_control/versions.py": (
                        "def version_manifest():\n    return {'manifest_digest': %r}\n" % digest
                    ),
                },
            )
            run_git(target, "checkout", "-q", "-b", "alt")
            (target / "ralph_control" / "versions.py").write_text(
                "def version_manifest():\n    return {'manifest_digest': 'sha256:replaced'}\n", encoding="utf-8",
            )
            run_git(target, "add", ".")
            run_git(target, "commit", "-q", "-m", "replacement")
            head_b = run_git(target, "rev-parse", "HEAD").stdout.strip()
            run_git(target, "checkout", "-q", head_a)
            run_git(target, "replace", head_a, head_b)
            revision, manifest_digest, errors = checkout_identity(target)
        self.assertEqual(errors, [])
        self.assertEqual(revision, head_a)
        self.assertEqual(manifest_digest, digest)

    def test_head_changing_during_probe_fails_closed(self):
        digest = "sha256:computed"
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "target"
            code = (
                "import subprocess\n"
                "def version_manifest():\n"
                "    subprocess.run(['git', '-C', %r, '-c', 'user.name=T', "
                "'-c', 'user.email=t@example.invalid', 'commit', '--allow-empty', '-m', 'moved', '--quiet'], "
                "check=True)\n"
                "    return {'manifest_digest': %r}\n"
            ) % (str(target), digest)
            head = self.make_git_repo(
                target,
                {
                    "ralph_control/__init__.py": "",
                    "ralph_control/versions.py": code,
                },
            )
            revision, manifest_digest, errors = checkout_identity(target)
        self.assertEqual(revision, head)
        self.assertIsNone(manifest_digest)
        self.assertTrue(any("HEAD changed during verification" in error for error in errors), errors)

    def test_worktree_change_during_probe_without_head_move_fails_closed(self):
        digest = "sha256:computed"
        cases = (("tracked", "README.md"), ("untracked", "nested/new.txt"))
        for kind, relative in cases:
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as directory:
                target = Path(directory) / "target"
                changed_path = target / relative
                code = (
                    "import pathlib\n"
                    "def version_manifest():\n"
                    "    path = pathlib.Path(%r)\n"
                    "    path.parent.mkdir(parents=True, exist_ok=True)\n"
                    "    path.write_text('changed during probe', encoding='utf-8')\n"
                    "    return {'manifest_digest': %r}\n"
                ) % (str(changed_path), digest)
                head = self.make_git_repo(
                    target,
                    {
                        "README.md": "clean\n",
                        "ralph_control/__init__.py": "",
                        "ralph_control/versions.py": code,
                    },
                )
                revision, manifest_digest, errors = checkout_identity(target)
                self.assertEqual(revision, head)
                self.assertIsNone(manifest_digest)
                self.assertTrue(any("uncommitted or untracked changes" in error for error in errors), errors)
                self.assertTrue(any("changed during verification" in error for error in errors), errors)

    def test_concurrent_checkout_switch_between_final_checks_fails_closed(self):
        from ralph_control import cutover as cutover_module

        digest = "sha256:committed"
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "target"
            head_a = self.make_git_repo(
                target,
                {
                    "ralph_control/__init__.py": "",
                    "ralph_control/versions.py": (
                        "def version_manifest():\n    return {'manifest_digest': %r}\n" % digest
                    ),
                },
            )
            (target / "README.md").write_text("second revision\n", encoding="utf-8")
            run_git(target, "add", "README.md")
            run_git(target, "commit", "-q", "-m", "second revision")
            head_b = run_git(target, "rev-parse", "HEAD").stdout.strip()
            run_git(target, "checkout", "-q", head_a)
            original = cutover_module._worktree_dirty_errors
            switched = []

            def interleaved(path, phase):
                if phase == "after" and not switched:
                    switched.append(True)
                    run_git(target, "checkout", "-q", head_b)
                    return []
                return original(path, phase)

            with mock.patch.object(cutover_module, "_worktree_dirty_errors", side_effect=interleaved):
                revision, manifest_digest, errors = checkout_identity(target)
        self.assertTrue(switched)
        self.assertEqual(revision, head_a)
        self.assertIsNone(manifest_digest)
        self.assertTrue(any("HEAD changed during verification" in error for error in errors), errors)

    def test_snapshot_extraction_rejects_escaping_entries(self):
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / "snapshot"
            destination.mkdir()
            buffer = io.BytesIO()
            with tarfile.open(fileobj=buffer, mode="w") as archive:
                info = tarfile.TarInfo("../escape.txt")
                payload = b"outside"
                info.size = len(payload)
                archive.addfile(info, io.BytesIO(payload))
            with self.assertRaises(ValueError):
                _extract_snapshot(buffer.getvalue(), destination)
            self.assertFalse((Path(directory) / "escape.txt").exists())
            buffer = io.BytesIO()
            with tarfile.open(fileobj=buffer, mode="w") as archive:
                info = tarfile.TarInfo("link")
                info.type = tarfile.SYMTYPE
                info.linkname = "/etc/hosts"
                archive.addfile(info)
            with self.assertRaises(ValueError):
                _extract_snapshot(buffer.getvalue(), destination)
            self.assertFalse((destination / "link").exists())


class CutoverCliTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.target = Path(cls._tmp.name) / "target"
        (cls.target / "ralph_control").mkdir(parents=True)
        (cls.target / "ralph_control" / "__init__.py").write_text("", encoding="utf-8")
        digest = version_manifest()["manifest_digest"]
        (cls.target / "ralph_control" / "versions.py").write_text(
            "def version_manifest():\n    return {'manifest_digest': %r}\n" % digest, encoding="utf-8",
        )
        result = subprocess.run(
            ["git", "-C", str(cls.target), "init", "-q"],
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )
        if result.returncode != 0:
            raise AssertionError(result.stderr)
        run_git(cls.target, "add", ".")
        run_git(cls.target, "commit", "-q", "-m", "pinned target")
        cls.head = run_git(cls.target, "rev-parse", "HEAD").stdout.strip()

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def cli_pins(self):
        pins = valid_pins()
        pins["versions"]["repository_revision"] = self.head
        pins["rollback_versions"]["repository_revision"] = self.head
        return pins

    def run_cli(self, record_path, pins_path, stage, target_checkout=None, env=None, cwd=None):
        target = self.target if target_checkout is None else target_checkout
        return subprocess.run(
            [
                sys.executable,
                "-m",
                "ralph_control.cutover",
                "--record",
                str(record_path),
                "--pins",
                str(pins_path),
                "--stage",
                stage,
                "--target-checkout",
                str(target),
            ],
            cwd=ROOT if cwd is None else cwd,
            env=env,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )

    def write_private(self, directory, name, payload):
        path = Path(directory) / name
        path.write_text(json.dumps(payload), encoding="utf-8")
        os.chmod(path, 0o600)
        return path

    def test_valid_records_exit_zero_for_every_stage(self):
        pins = self.cli_pins()
        with tempfile.TemporaryDirectory() as directory:
            pins_path = self.write_private(directory, "pins.json", pins)
            for stage in STAGES:
                with self.subTest(stage=stage):
                    record_path = self.write_private(directory, f"{stage}.json", record_for(stage, pins))
                    result = self.run_cli(record_path, pins_path, stage)
                    self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
                    self.assertEqual(json.loads(result.stdout), {"valid": True, "errors": []})

    def test_invalid_record_exits_nonzero(self):
        pins = self.cli_pins()
        record = valid_post_record(pins)
        record["rollback"] = {"fence_drain": "x", "restored_versions": pins["rollback_versions"], "unresolved_actions": 0}
        with tempfile.TemporaryDirectory() as directory:
            pins_path = self.write_private(directory, "pins.json", pins)
            record_path = self.write_private(directory, "post.json", record)
            result = self.run_cli(record_path, pins_path, "post")
        self.assertEqual(result.returncode, 1)
        payload = json.loads(result.stdout)
        self.assertFalse(payload["valid"])
        self.assertTrue(any("unexpected key 'rollback'" in error for error in payload["errors"]))

    def test_invalid_pins_and_missing_files_exit_nonzero(self):
        pins = self.cli_pins()
        pins["versions"]["manifest_digest"] = "0" * 64
        with tempfile.TemporaryDirectory() as directory:
            pins_path = self.write_private(directory, "pins.json", pins)
            record_path = self.write_private(directory, "pre.json", valid_pre_record(self.cli_pins()))
            result = self.run_cli(record_path, pins_path, "pre")
            self.assertEqual(result.returncode, 1)
            payload = json.loads(result.stdout)
            self.assertFalse(payload["valid"])
            self.assertTrue(any("manifest_digest" in error for error in payload["errors"]))

            good_pins = self.write_private(directory, "good-pins.json", self.cli_pins())
            missing_record = Path(directory) / "missing.json"
            result = self.run_cli(missing_record, good_pins, "pre")
            self.assertEqual(result.returncode, 1)
            payload = json.loads(result.stdout)
            self.assertFalse(payload["valid"])
            self.assertTrue(payload["errors"])

            missing_pins = Path(directory) / "missing-pins.json"
            result = self.run_cli(record_path, missing_pins, "pre")
            self.assertEqual(result.returncode, 1)
            payload = json.loads(result.stdout)
            self.assertFalse(payload["valid"])
            self.assertTrue(payload["errors"])

    def test_rollback_with_mismatched_manifest_pins_exits_nonzero(self):
        pins = self.cli_pins()
        pins["rollback_versions"]["manifest_digest"] = "0" * 64
        record = valid_rollback_record(pins)
        with tempfile.TemporaryDirectory() as directory:
            pins_path = self.write_private(directory, "pins.json", pins)
            record_path = self.write_private(directory, "rollback.json", record)
            result = self.run_cli(record_path, pins_path, "rollback")
        self.assertEqual(result.returncode, 1)
        payload = json.loads(result.stdout)
        self.assertFalse(payload["valid"])
        self.assertTrue(any("version_manifest() digest" in error for error in payload["errors"]), payload["errors"])

    def make_target(self, directory, digest):
        target = Path(directory) / "custom-target"
        (target / "ralph_control").mkdir(parents=True)
        (target / "ralph_control" / "__init__.py").write_text("", encoding="utf-8")
        (target / "ralph_control" / "versions.py").write_text(
            "def version_manifest():\n    return {'manifest_digest': %r}\n" % digest, encoding="utf-8",
        )
        result = subprocess.run(
            ["git", "-C", str(target), "init", "-q"],
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        run_git(target, "add", ".")
        run_git(target, "commit", "-q", "-m", "custom target")
        return target, run_git(target, "rev-parse", "HEAD").stdout.strip()

    def test_known_good_verifier_with_different_manifest_succeeds(self):
        digest = "sha256:target-only-manifest"
        self.assertNotEqual(digest, version_manifest()["manifest_digest"])
        with tempfile.TemporaryDirectory() as directory:
            target, head = self.make_target(directory, digest)
            pins = valid_pins()
            pins["versions"].update(repository_revision=head, manifest_digest=digest)
            pins["rollback_versions"].update(repository_revision=head, manifest_digest=digest)
            pins_path = self.write_private(directory, "pins.json", pins)
            for stage in STAGES:
                with self.subTest(stage=stage):
                    record_path = self.write_private(directory, f"{stage}.json", record_for(stage, pins))
                    result = self.run_cli(record_path, pins_path, stage, target_checkout=target)
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    self.assertEqual(json.loads(result.stdout), {"valid": True, "errors": []})

    def test_null_and_malformed_record_and_pins_files_exit_nonzero(self):
        pins = self.cli_pins()
        with tempfile.TemporaryDirectory() as directory:
            pins_path = self.write_private(directory, "pins.json", pins)
            record_path = Path(directory) / "null-record.json"
            record_path.write_text("null", encoding="utf-8")
            result = self.run_cli(record_path, pins_path, "pre")
            self.assertEqual(result.returncode, 1)
            payload = json.loads(result.stdout)
            self.assertFalse(payload["valid"])
            self.assertTrue(any("expected an object" in error for error in payload["errors"]), payload["errors"])

            good_record = self.write_private(directory, "pre.json", valid_pre_record(pins))
            null_pins = Path(directory) / "null-pins.json"
            null_pins.write_text("null", encoding="utf-8")
            result = self.run_cli(good_record, null_pins, "pre")
            self.assertEqual(result.returncode, 1)
            payload = json.loads(result.stdout)
            self.assertFalse(payload["valid"])
            self.assertTrue(any("pins: expected an object" in error for error in payload["errors"]), payload["errors"])

            result = self.run_cli(record_path, null_pins, "pre")
            self.assertEqual(result.returncode, 1)
            payload = json.loads(result.stdout)
            self.assertFalse(payload["valid"])
            self.assertTrue(payload["errors"])

            list_record = Path(directory) / "list-record.json"
            list_record.write_text("[1, 2]", encoding="utf-8")
            result = self.run_cli(list_record, pins_path, "pre")
            self.assertEqual(result.returncode, 1)
            payload = json.loads(result.stdout)
            self.assertFalse(payload["valid"])
            self.assertTrue(any("expected an object" in error for error in payload["errors"]), payload["errors"])

            list_pins = Path(directory) / "list-pins.json"
            list_pins.write_text("[1, 2]", encoding="utf-8")
            result = self.run_cli(good_record, list_pins, "pre")
            self.assertEqual(result.returncode, 1)
            payload = json.loads(result.stdout)
            self.assertFalse(payload["valid"])
            self.assertTrue(any("pins: expected an object" in error for error in payload["errors"]), payload["errors"])

    def test_revision_mismatch_exits_nonzero(self):
        pins = self.cli_pins()
        pins["versions"]["repository_revision"] = "a" * 40
        record = valid_pre_record(pins)
        with tempfile.TemporaryDirectory() as directory:
            pins_path = self.write_private(directory, "pins.json", pins)
            record_path = self.write_private(directory, "pre.json", record)
            result = self.run_cli(record_path, pins_path, "pre")
        self.assertEqual(result.returncode, 1)
        payload = json.loads(result.stdout)
        self.assertFalse(payload["valid"])
        self.assertTrue(any("Git HEAD revision" in error for error in payload["errors"]), payload["errors"])

    def test_rollback_target_mismatch_exits_nonzero_and_pre_passes(self):
        pins = self.cli_pins()
        pins["rollback_versions"]["repository_revision"] = "e" * 40
        with tempfile.TemporaryDirectory() as directory:
            pins_path = self.write_private(directory, "pins.json", pins)
            pre_path = self.write_private(directory, "pre.json", valid_pre_record(pins))
            result = self.run_cli(pre_path, pins_path, "pre")
            self.assertEqual(result.returncode, 0, result.stdout)
            rollback_path = self.write_private(directory, "rollback.json", valid_rollback_record(pins))
            result = self.run_cli(rollback_path, pins_path, "rollback")
        self.assertEqual(result.returncode, 1)
        payload = json.loads(result.stdout)
        self.assertFalse(payload["valid"])
        self.assertTrue(any("Git HEAD revision" in error for error in payload["errors"]), payload["errors"])

    def test_target_checkout_without_versions_module_exits_nonzero(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "pre-cutover"
            target.mkdir()
            result = subprocess.run(
                ["git", "-C", str(target), "init", "-q"],
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            (target / "README.md").write_text("pre-cutover checkout\n", encoding="utf-8")
            run_git(target, "add", ".")
            run_git(target, "commit", "-q", "-m", "pre-cutover")
            head = run_git(target, "rev-parse", "HEAD").stdout.strip()
            pins = self.cli_pins()
            pins["versions"]["repository_revision"] = head
            pins_path = self.write_private(directory, "pins.json", pins)
            record_path = self.write_private(directory, "pre.json", valid_pre_record(pins))
            result = self.run_cli(record_path, pins_path, "pre", target_checkout=target)
        self.assertEqual(result.returncode, 1)
        payload = json.loads(result.stdout)
        self.assertFalse(payload["valid"])
        self.assertTrue(any("known-good checkout" in error for error in payload["errors"]), payload["errors"])

    def test_cli_rejects_pythonpath_supplied_matching_manifest(self):
        digest = "sha256:decoy-matches"
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "target"
            target.mkdir()
            result = subprocess.run(
                ["git", "-C", str(target), "init", "-q"],
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            (target / "README.md").write_text("no package\n", encoding="utf-8")
            run_git(target, "add", ".")
            run_git(target, "commit", "-q", "-m", "no package")
            head = run_git(target, "rev-parse", "HEAD").stdout.strip()
            decoy = CheckoutIdentityTests.make_decoy(directory, digest)
            pins = valid_pins()
            pins["versions"].update(repository_revision=head, manifest_digest=digest)
            pins_path = self.write_private(directory, "pins.json", pins)
            record_path = self.write_private(directory, "pre.json", valid_pre_record(pins))
            result = self.run_cli(
                record_path,
                pins_path,
                "pre",
                target_checkout=target,
                env={**os.environ, "PYTHONPATH": str(decoy)},
            )
        self.assertEqual(result.returncode, 1)
        payload = json.loads(result.stdout)
        self.assertFalse(payload["valid"])
        self.assertTrue(any("version manifest unavailable" in error for error in payload["errors"]), payload["errors"])

    def test_relative_target_checkout_resolves_against_cli_cwd(self):
        digest = version_manifest()["manifest_digest"]
        with tempfile.TemporaryDirectory() as directory:
            parent = Path(directory)
            target = parent / "child-checkout"
            (target / "ralph_control").mkdir(parents=True)
            (target / "ralph_control" / "__init__.py").write_text("", encoding="utf-8")
            (target / "ralph_control" / "versions.py").write_text(
                "def version_manifest():\n    return {'manifest_digest': %r}\n" % digest, encoding="utf-8",
            )
            result = subprocess.run(
                ["git", "-C", str(target), "init", "-q"],
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            run_git(target, "add", ".")
            run_git(target, "commit", "-q", "-m", "relative target")
            head = run_git(target, "rev-parse", "HEAD").stdout.strip()
            pins = valid_pins()
            pins["versions"]["repository_revision"] = head
            pins["rollback_versions"]["repository_revision"] = head
            pins_path = self.write_private(directory, "pins.json", pins)
            record_path = self.write_private(directory, "pre.json", valid_pre_record(pins))
            env = {**os.environ, "PYTHONPATH": str(ROOT)}
            result = self.run_cli(
                record_path, pins_path, "pre", target_checkout="child-checkout", env=env, cwd=parent
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(json.loads(result.stdout), {"valid": True, "errors": []})

            bad_pins = valid_pins()
            bad_pins["versions"]["repository_revision"] = "a" * 40
            bad_pins_path = self.write_private(directory, "bad-pins.json", bad_pins)
            bad_record_path = self.write_private(directory, "bad-pre.json", valid_pre_record(bad_pins))
            result = self.run_cli(
                bad_record_path, bad_pins_path, "pre", target_checkout="child-checkout", env=env, cwd=parent
            )
            self.assertEqual(result.returncode, 1)
            payload = json.loads(result.stdout)
            self.assertFalse(payload["valid"])
            self.assertTrue(any("Git HEAD revision" in error for error in payload["errors"]), payload["errors"])

    def make_marker_target(self, directory, digest, marker):
        target = Path(directory) / "marker-target"
        code = (
            "import pathlib\n"
            "def version_manifest():\n"
            "    pathlib.Path(%r).write_text('executed', encoding='utf-8')\n"
            "    return {'manifest_digest': %r}\n"
        ) % (str(marker), digest)
        (target / "ralph_control").mkdir(parents=True)
        (target / "ralph_control" / "__init__.py").write_text("", encoding="utf-8")
        (target / "ralph_control" / "versions.py").write_text(code, encoding="utf-8")
        result = subprocess.run(
            ["git", "-C", str(target), "init", "-q"],
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        run_git(target, "add", ".")
        run_git(target, "commit", "-q", "-m", "marker target")
        return target, run_git(target, "rev-parse", "HEAD").stdout.strip()

    def test_rejected_pins_record_or_head_never_executes_target_python(self):
        digest = "sha256:marker-target"
        with tempfile.TemporaryDirectory() as directory:
            marker = Path(directory) / "probe-executed.marker"
            target, head = self.make_marker_target(directory, digest, marker)
            pins = valid_pins()
            pins["versions"].update(repository_revision=head, manifest_digest=digest)
            pins["rollback_versions"].update(repository_revision=head, manifest_digest=digest)

            bad_pins = valid_pins()
            bad_pins["versions"]["repository_revision"] = "bad-revision"
            bad_pins_path = self.write_private(directory, "bad-pins.json", bad_pins)
            bad_pins_record = self.write_private(directory, "bad-pins-record.json", valid_pre_record(bad_pins))
            result = self.run_cli(bad_pins_record, bad_pins_path, "pre", target_checkout=target)
            self.assertEqual(result.returncode, 1)
            self.assertTrue(json.loads(result.stdout)["errors"])
            self.assertFalse(marker.exists(), "invalid pins must not execute target Python")

            pins_path = self.write_private(directory, "pins.json", pins)
            bad_record = valid_pre_record(pins)
            bad_record["owner_approval"]["approved"] = False
            bad_record_path = self.write_private(directory, "bad-record.json", bad_record)
            result = self.run_cli(bad_record_path, pins_path, "pre", target_checkout=target)
            self.assertEqual(result.returncode, 1)
            self.assertTrue(any("owner_approval.approved" in error for error in json.loads(result.stdout)["errors"]))
            self.assertFalse(marker.exists(), "invalid record must not execute target Python")

            mismatched_pins = valid_pins()
            mismatched_pins["versions"].update(repository_revision="a" * 40, manifest_digest=digest)
            mismatched_pins_path = self.write_private(directory, "mismatched-pins.json", mismatched_pins)
            mismatched_record_path = self.write_private(
                directory, "mismatched-record.json", valid_pre_record(mismatched_pins)
            )
            result = self.run_cli(mismatched_record_path, mismatched_pins_path, "pre", target_checkout=target)
            self.assertEqual(result.returncode, 1)
            payload = json.loads(result.stdout)
            self.assertTrue(any("Git HEAD revision" in error for error in payload["errors"]), payload["errors"])
            self.assertFalse(marker.exists(), "mismatched HEAD must not execute target Python")

            good_record_path = self.write_private(directory, "pre.json", valid_pre_record(pins))
            result = self.run_cli(good_record_path, pins_path, "pre", target_checkout=target)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertTrue(marker.exists(), "valid verification should execute the snapshot probe")

    def test_invalid_json_exits_nonzero(self):
        with tempfile.TemporaryDirectory() as directory:
            pins_path = self.write_private(directory, "pins.json", self.cli_pins())
            record_path = Path(directory) / "post.json"
            record_path.write_text("{not json", encoding="utf-8")
            result = self.run_cli(record_path, pins_path, "post")
            self.assertEqual(result.returncode, 1)
            payload = json.loads(result.stdout)
            self.assertFalse(payload["valid"])
            self.assertTrue(payload["errors"])


if __name__ == "__main__":
    unittest.main()
