"""Readiness evidence verifier for the full cutover to the Temporal control plane."""

import argparse
import json
from pathlib import Path

from .versions import version_manifest

EXPECTED_TRIGGERS = (
    "ai.ralph.pr-review-discovery",
    "ai.ralph.pr-maintenance-discovery",
    "ai.ralph.gmail-code-intake",
    "ai.ralph.chat-code-intake",
)

TOP_LEVEL_KEYS = (
    "schema_version",
    "owner_approval",
    "versions",
    "memory",
    "documents",
    "old_triggers",
    "schedules",
    "smoke",
    "rollback",
)

HEX_DIGITS = set("0123456789abcdef")


def _nonempty_string(value):
    return isinstance(value, str) and value.strip() != ""


def _object_with_keys(value, expected, path, errors):
    if not isinstance(value, dict):
        errors.append(f"{path}: expected an object")
        return None
    keys = set(value)
    expected = set(expected)
    for key in sorted(expected - keys):
        errors.append(f"{path}: missing key '{key}'")
    for key in sorted(keys - expected):
        errors.append(f"{path}: unexpected key '{key}'")
    return value


def _check_string(record, key, path, errors):
    if key not in record:
        return
    if not _nonempty_string(record[key]):
        errors.append(f"{path}.{key}: expected a non-empty string")


def _check_bool(record, key, path, errors, expected=True):
    if key not in record:
        return
    value = record[key]
    if type(value) is not bool:
        errors.append(f"{path}.{key}: expected a boolean")
    elif value is not expected:
        errors.append(f"{path}.{key}: must be {str(expected).lower()}")


def _check_int(record, key, path, errors, minimum=None, required=None):
    if key not in record:
        return
    value = record[key]
    if type(value) is not int:
        errors.append(f"{path}.{key}: expected an integer")
        return
    if minimum is not None and value < minimum:
        errors.append(f"{path}.{key}: must be at least {minimum}")
    if required is not None and value != required:
        errors.append(f"{path}.{key}: must be {required}")


def _validate_owner_approval(section, errors):
    path = "owner_approval"
    obj = _object_with_keys(section, ("approved", "approver", "window"), path, errors)
    if obj is None:
        return
    _check_bool(obj, "approved", path, errors)
    _check_string(obj, "approver", path, errors)
    _check_string(obj, "window", path, errors)


def _validate_versions(section, expected_digest, errors):
    path = "versions"
    obj = _object_with_keys(
        section,
        (
            "repository_revision",
            "manifest_digest",
            "temporal",
            "postgresql",
            "tuff",
            "opencode_image",
            "gateway_image",
            "deployment",
        ),
        path,
        errors,
    )
    if obj is None:
        return
    if "repository_revision" in obj:
        revision = obj["repository_revision"]
        if not (
            isinstance(revision, str)
            and len(revision) == 40
            and all(char in HEX_DIGITS for char in revision)
        ):
            errors.append(f"{path}.repository_revision: expected a 40-character lowercase hex revision")
    if "manifest_digest" in obj:
        digest = obj["manifest_digest"]
        if not _nonempty_string(digest):
            errors.append(f"{path}.manifest_digest: expected a non-empty string")
        elif digest != expected_digest:
            errors.append(f"{path}.manifest_digest: does not match the pinned manifest digest")
    for key in ("temporal", "postgresql", "tuff", "opencode_image", "gateway_image", "deployment"):
        _check_string(obj, key, path, errors)


def _validate_store_section(section, path, errors):
    obj = _object_with_keys(section, ("source", "destination", "rollback_source", "evidence", "verified"), path, errors)
    if obj is None:
        return
    for key in ("source", "destination", "rollback_source", "evidence"):
        _check_string(obj, key, path, errors)
    _check_bool(obj, "verified", path, errors)


def _validate_old_triggers(value, errors):
    path = "old_triggers"
    if not isinstance(value, list):
        errors.append(f"{path}: expected a list")
        return
    labels = []
    for index, item in enumerate(value):
        item_path = f"{path}[{index}]"
        obj = _object_with_keys(item, ("label", "disabled", "readback"), item_path, errors)
        if obj is None:
            continue
        if "label" in obj:
            label = obj["label"]
            if not _nonempty_string(label):
                errors.append(f"{item_path}.label: expected a non-empty string")
            else:
                labels.append(label)
        _check_bool(obj, "disabled", item_path, errors)
        _check_string(obj, "readback", item_path, errors)
    for label in sorted({label for label in labels if labels.count(label) > 1}):
        errors.append(f"{path}: duplicate trigger label '{label}'")
    for label in sorted(set(EXPECTED_TRIGGERS) - set(labels)):
        errors.append(f"{path}: missing trigger label '{label}'")
    for label in sorted(set(labels) - set(EXPECTED_TRIGGERS)):
        errors.append(f"{path}: unexpected trigger label '{label}'")


def _validate_schedules(value, errors):
    path = "schedules"
    if not isinstance(value, list) or not value:
        errors.append(f"{path}: expected a non-empty list")
        return
    seen = set()
    for index, item in enumerate(value):
        item_path = f"{path}[{index}]"
        obj = _object_with_keys(
            item, ("id", "cadence_seconds", "healthy_path_model_calls", "active_triggers"), item_path, errors
        )
        if obj is None:
            continue
        if "id" in obj:
            schedule_id = obj["id"]
            if not _nonempty_string(schedule_id):
                errors.append(f"{item_path}.id: expected a non-empty string")
            elif schedule_id in seen:
                errors.append(f"{path}: duplicate schedule id '{schedule_id}'")
            else:
                seen.add(schedule_id)
        _check_int(obj, "cadence_seconds", item_path, errors, minimum=60)
        _check_int(obj, "healthy_path_model_calls", item_path, errors, required=0)
        _check_int(obj, "active_triggers", item_path, errors, required=1)


def _validate_smoke(section, errors):
    path = "smoke"
    obj = _object_with_keys(
        section,
        ("first_request", "approval_denied_no_side_effect", "memory_read", "document_read", "legacy_unreviewed_blocked"),
        path,
        errors,
    )
    if obj is None:
        return
    _check_string(obj, "first_request", path, errors)
    for key in ("approval_denied_no_side_effect", "memory_read", "document_read", "legacy_unreviewed_blocked"):
        _check_bool(obj, key, path, errors)


def _validate_rollback(section, errors):
    path = "rollback"
    obj = _object_with_keys(section, ("fence_drain", "restored_config", "unresolved_actions"), path, errors)
    if obj is None:
        return
    _check_string(obj, "fence_drain", path, errors)
    _check_string(obj, "restored_config", path, errors)
    _check_int(obj, "unresolved_actions", path, errors, required=0)


def validate_cutover_record(record, expected_manifest_digest=None):
    if expected_manifest_digest is None:
        expected_manifest_digest = version_manifest()["manifest_digest"]
    errors = []
    obj = _object_with_keys(record, TOP_LEVEL_KEYS, "record", errors)
    if obj is None:
        return errors
    if "schema_version" in obj:
        version = obj["schema_version"]
        if type(version) is not int or version != 1:
            errors.append("record.schema_version: expected integer 1")
    if "owner_approval" in obj:
        _validate_owner_approval(obj["owner_approval"], errors)
    if "versions" in obj:
        _validate_versions(obj["versions"], expected_manifest_digest, errors)
    if "memory" in obj:
        _validate_store_section(obj["memory"], "memory", errors)
    if "documents" in obj:
        _validate_store_section(obj["documents"], "documents", errors)
    if "old_triggers" in obj:
        _validate_old_triggers(obj["old_triggers"], errors)
    if "schedules" in obj:
        _validate_schedules(obj["schedules"], errors)
    if "smoke" in obj:
        _validate_smoke(obj["smoke"], errors)
    if "rollback" in obj:
        _validate_rollback(obj["rollback"], errors)
    return errors


def _load_record(path):
    path = Path(path)
    if not path.is_file():
        raise ValueError(f"file is missing: {path}")
    text = path.read_text(encoding="utf-8")
    return json.loads(text)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Verify a full-cutover readiness evidence record.")
    parser.add_argument("--record", required=True, help="Path to the private owner-only cutover evidence JSON record.")
    args = parser.parse_args(argv)
    try:
        record = _load_record(args.record)
    except OSError as exc:
        errors = [f"record: cannot read {args.record}: {exc.strerror or exc}"]
    except ValueError as exc:
        errors = [f"record: invalid JSON in {args.record}: {exc}"]
    else:
        errors = validate_cutover_record(record)
    print(json.dumps({"valid": not errors, "errors": errors}, sort_keys=True))
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
