"""Stage-aware readiness evidence verifier for the full cutover to the Temporal control plane."""

import argparse
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile

DEFAULT_TARGET_CHECKOUT = Path(__file__).resolve().parents[1]

# Initial known launchd labels from the runbook; completeness comes from the
# trusted pins inventory, not this list.
KNOWN_LEGACY_TRIGGERS = (
    "ai.ralph.pr-review-discovery",
    "ai.ralph.pr-maintenance-discovery",
    "ai.ralph.gmail-code-intake",
    "ai.ralph.chat-code-intake",
)

STAGES = ("pre", "post", "rollback")

VERSION_KEYS = (
    "repository_revision",
    "manifest_digest",
    "temporal",
    "postgresql",
    "tuff",
    "opencode_image",
    "gateway_image",
    "deployment",
)

PINS_KEYS = ("versions", "rollback_versions", "legacy_triggers", "replacement_schedules")

STAGE_KEYS = {
    "pre": ("schema_version", "owner_approval", "versions"),
    "post": (
        "schema_version",
        "versions",
        "memory",
        "documents",
        "old_triggers",
        "schedules",
        "smoke",
    ),
    "rollback": (
        "schema_version",
        "fence_drain",
        "restored_versions",
        "unresolved_actions",
        "memory_read_verified",
        "document_read_verified",
    ),
}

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


def _check_schema_version(record, errors):
    if "schema_version" not in record:
        return
    version = record["schema_version"]
    if type(version) is not int or version != 1:
        errors.append("record.schema_version: expected integer 1")


def _validate_version_values(obj, path, errors):
    if "repository_revision" in obj:
        revision = obj["repository_revision"]
        if not (
            isinstance(revision, str)
            and len(revision) == 40
            and all(char in HEX_DIGITS for char in revision)
        ):
            errors.append(f"{path}.repository_revision: expected a 40-character lowercase hex revision")
    for key in VERSION_KEYS:
        if key != "repository_revision":
            _check_string(obj, key, path, errors)


def _validate_versions_section(section, path, errors):
    versions = _object_with_keys(section, VERSION_KEYS, path, errors)
    if versions is None:
        return None
    _validate_version_values(versions, path, errors)
    return versions


def validate_pins(pins):
    errors = []
    obj = _object_with_keys(pins, PINS_KEYS, "pins", errors)
    if obj is None:
        return errors
    if "versions" in obj:
        _validate_versions_section(obj["versions"], "pins.versions", errors)
    if "rollback_versions" in obj:
        _validate_versions_section(obj["rollback_versions"], "pins.rollback_versions", errors)
    if "legacy_triggers" in obj:
        _validate_legacy_triggers(obj["legacy_triggers"], errors)
    if "replacement_schedules" in obj:
        _validate_replacement_schedules(obj["replacement_schedules"], errors)
    return errors


def _validate_legacy_triggers(value, errors):
    path = "pins.legacy_triggers"
    if not isinstance(value, list) or not value:
        errors.append(f"{path}: expected a non-empty list")
        return
    seen = set()
    for index, item in enumerate(value):
        item_path = f"{path}[{index}]"
        if not _nonempty_string(item):
            errors.append(f"{item_path}: expected a non-empty string")
        elif item in seen:
            errors.append(f"{path}: duplicate legacy trigger '{item}'")
        else:
            seen.add(item)


def _validate_replacement_schedules(value, errors):
    path = "pins.replacement_schedules"
    if not isinstance(value, list) or not value:
        errors.append(f"{path}: expected a non-empty list")
        return
    seen = set()
    for index, item in enumerate(value):
        item_path = f"{path}[{index}]"
        obj = _object_with_keys(item, ("id", "cadence_seconds"), item_path, errors)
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


def _validate_versions_against_pins(section, pins_versions, errors, path="versions"):
    obj = _object_with_keys(section, VERSION_KEYS, path, errors)
    if obj is None:
        return
    _validate_version_values(obj, path, errors)
    if not isinstance(pins_versions, dict):
        return
    for key in VERSION_KEYS:
        if key not in obj or key not in pins_versions:
            continue
        value = obj[key]
        expected = pins_versions[key]
        if type(value) is not type(expected) or value != expected:
            errors.append(f"{path}.{key}: does not match tested pins")


def _validate_owner_approval(section, errors):
    path = "owner_approval"
    obj = _object_with_keys(section, ("approved", "approver", "window"), path, errors)
    if obj is None:
        return
    _check_bool(obj, "approved", path, errors)
    _check_string(obj, "approver", path, errors)
    _check_string(obj, "window", path, errors)


def _validate_store_section(section, path, errors):
    obj = _object_with_keys(section, ("source", "destination", "rollback_source", "evidence", "verified"), path, errors)
    if obj is None:
        return
    for key in ("source", "destination", "rollback_source", "evidence"):
        _check_string(obj, key, path, errors)
    _check_bool(obj, "verified", path, errors)


def _validate_post_old_triggers(value, pins_triggers, errors):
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
    if not isinstance(pins_triggers, list):
        return
    expected = {item for item in pins_triggers if _nonempty_string(item)}
    for label in sorted(expected - set(labels)):
        errors.append(f"{path}: missing legacy trigger '{label}' from pins")
    for label in sorted(set(labels) - expected):
        errors.append(f"{path}: unexpected trigger label '{label}' not in pins")


def _validate_post_schedules(value, pins_schedules, errors):
    path = "schedules"
    if not isinstance(value, list) or not value:
        errors.append(f"{path}: expected a non-empty list")
        return
    cadences = {}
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
            elif schedule_id in cadences:
                errors.append(f"{path}: duplicate schedule id '{schedule_id}'")
            else:
                cadences[schedule_id] = (index, obj.get("cadence_seconds"))
        _check_int(obj, "cadence_seconds", item_path, errors, minimum=60)
        _check_int(obj, "healthy_path_model_calls", item_path, errors, required=0)
        _check_int(obj, "active_triggers", item_path, errors, required=1)
    if not isinstance(pins_schedules, list):
        return
    expected = {
        item["id"]: item.get("cadence_seconds")
        for item in pins_schedules
        if isinstance(item, dict) and _nonempty_string(item.get("id"))
    }
    for schedule_id in sorted(set(expected) - set(cadences)):
        errors.append(f"{path}: missing replacement schedule '{schedule_id}' from pins")
    for schedule_id in sorted(set(cadences) - set(expected)):
        errors.append(f"{path}: unexpected schedule id '{schedule_id}' not in pins")
    for schedule_id in sorted(set(cadences) & set(expected)):
        index, cadence = cadences[schedule_id]
        expected_cadence = expected[schedule_id]
        if type(cadence) is not int or cadence != expected_cadence:
            errors.append(f"{path}[{index}].cadence_seconds: does not match pins cadence for '{schedule_id}'")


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


def validate_checkout_revision(actual_revision, versions_pin):
    if not isinstance(versions_pin, dict):
        return ["target checkout: pinned versions are missing"]
    if not isinstance(actual_revision, str) or not actual_revision:
        return ["target checkout: could not determine Git HEAD revision"]
    if actual_revision != versions_pin.get("repository_revision"):
        return ["target checkout: Git HEAD revision does not match pinned repository_revision"]
    return []


def validate_checkout_manifest_digest(actual_manifest_digest, versions_pin):
    if not isinstance(versions_pin, dict):
        return ["target checkout: pinned versions are missing"]
    if not isinstance(actual_manifest_digest, str) or not actual_manifest_digest:
        return [
            "target checkout version manifest unavailable: could not determine version_manifest() digest "
            "from target checkout; run the verifier from the known-good checkout and point --target-checkout "
            "at a checkout that contains ralph_control.versions"
        ]
    if actual_manifest_digest != versions_pin.get("manifest_digest"):
        return ["target checkout: version_manifest() digest does not match pinned manifest_digest"]
    return []


def validate_checkout_identity(actual_revision, actual_manifest_digest, versions_pin):
    if not isinstance(versions_pin, dict):
        return ["target checkout: pinned versions are missing"]
    return validate_checkout_revision(actual_revision, versions_pin) + validate_checkout_manifest_digest(
        actual_manifest_digest, versions_pin
    )


def _extract_snapshot(archive_bytes, destination):
    root = Path(destination).resolve()
    with tarfile.open(fileobj=io.BytesIO(archive_bytes), mode="r:") as archive:
        for member in archive.getmembers():
            member_path = Path(member.name)
            if member_path.is_absolute() or ".." in member_path.parts:
                raise ValueError(f"snapshot entry escapes destination: {member.name}")
            target = (root / member_path).resolve()
            if not target.is_relative_to(root):
                raise ValueError(f"snapshot entry escapes destination: {member.name}")
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
            elif member.isfile():
                target.parent.mkdir(parents=True, exist_ok=True)
                source = archive.extractfile(member)
                with open(target, "wb") as handle:
                    shutil.copyfileobj(source, handle)
                os.chmod(target, member.mode & 0o777)
            else:
                raise ValueError(f"snapshot entry is not a regular file or directory: {member.name}")


def _git_env():
    return {**os.environ, "GIT_NO_REPLACE_OBJECTS": "1"}


def _git(path, *args, text=True):
    return subprocess.run(
        ["git", "--no-replace-objects", "-C", str(path), *args],
        env=_git_env(),
        text=text,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )


def _worktree_dirty_errors(path, phase):
    try:
        status = _git(path, "status", "--porcelain", "--untracked-files=all")
    except OSError as exc:
        return [f"target checkout: cannot run git status: {exc}"]
    if status.returncode != 0:
        detail = status.stderr.strip() or "unknown error"
        return [f"target checkout: git status failed: {detail}"]
    if not status.stdout.strip():
        return []
    if phase == "before":
        return [
            "target checkout: worktree has uncommitted or untracked changes; "
            "clean and commit the target checkout before verification"
        ]
    return [
        "target checkout: worktree has uncommitted or untracked changes after verification; "
        "worktree changed during verification"
    ]


def _snapshot_revision(path, revision):
    result = _git(path, "archive", "--format=tar", revision, text=False)
    if result.returncode != 0:
        detail = result.stderr.decode("utf-8", "replace").strip() or "git archive failed"
        raise ValueError(detail)
    destination = tempfile.mkdtemp(prefix="ralph-cutover-snapshot-")
    try:
        _extract_snapshot(result.stdout, destination)
    except (OSError, ValueError, tarfile.TarError):
        shutil.rmtree(destination, ignore_errors=True)
        raise
    return destination


def _read_head_revision(path):
    try:
        result = _git(path, "rev-parse", "HEAD")
    except OSError as exc:
        return None, f"target checkout: cannot run git rev-parse HEAD: {exc}"
    if result.returncode != 0 or not result.stdout.strip():
        detail = result.stderr.strip() or "no revision"
        return None, f"target checkout: git rev-parse HEAD failed: {detail}"
    return result.stdout.strip(), None


def checkout_revision(target_checkout):
    path = Path(target_checkout).resolve()
    if not path.is_dir():
        return None, [f"target checkout: directory is missing: {path}"]
    revision, error = _read_head_revision(path)
    if error:
        return None, [error]
    return revision, []


def probe_checkout_manifest(target_checkout, revision):
    path = Path(target_checkout).resolve()
    errors = []
    dirty_errors = _worktree_dirty_errors(path, "before")
    if dirty_errors:
        return None, dirty_errors
    try:
        snapshot_dir = _snapshot_revision(path, revision)
    except (OSError, ValueError, tarfile.TarError) as exc:
        return None, [
            f"target checkout version manifest unavailable: could not export a clean snapshot of "
            f"{revision} from {path} ({exc}); run the verifier from the known-good checkout and pin/check "
            "the restored checkout explicitly via --target-checkout"
        ]
    manifest_digest = None
    snippet = (
        "import importlib.util, pathlib, sys\n"
        "root = pathlib.Path(sys.argv[1]).resolve()\n"
        "sys.path.insert(0, str(root))\n"
        "def verified_origin(origin, label):\n"
        "    if not origin:\n"
        "        raise SystemExit(f'{label} origin is missing; target checkout version manifest unavailable')\n"
        "    path = pathlib.Path(origin).resolve()\n"
        "    if not path.is_relative_to(root) or not path.is_file():\n"
        "        raise SystemExit(\n"
        "            f'{label} origin is outside target checkout snapshot or not a regular file; '\n"
        "            'target checkout version manifest unavailable'\n"
        "        )\n"
        "package = importlib.util.find_spec('ralph_control')\n"
        "verified_origin(package.origin if package else None, 'ralph_control')\n"
        "module = importlib.util.find_spec('ralph_control.versions')\n"
        "verified_origin(module.origin if module else None, 'ralph_control.versions')\n"
        "from ralph_control.versions import version_manifest\n"
        "print(version_manifest()['manifest_digest'])\n"
    )
    try:
        try:
            result = subprocess.run(
                [sys.executable, "-I", "-c", snippet, snapshot_dir],
                cwd=snapshot_dir,
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=False,
            )
        except OSError as exc:
            errors.append(f"target checkout: cannot inspect version_manifest(): {exc}")
        else:
            lines = result.stdout.strip().splitlines()
            if result.returncode == 0 and lines:
                manifest_digest = lines[-1].strip()
            else:
                detail = result.stderr.strip().splitlines()[-1] if result.stderr.strip() else "no output"
                errors.append(
                    f"target checkout version manifest unavailable: ralph_control.versions could not be loaded "
                    f"from snapshot of {path} ({detail}); run the verifier from the known-good checkout and "
                    "pin/check the restored checkout explicitly via --target-checkout"
                )
    finally:
        shutil.rmtree(snapshot_dir, ignore_errors=True)
    head_before, head_before_error = _read_head_revision(path)
    if head_before_error:
        errors.append(f"target checkout: cannot recheck Git HEAD after verification: {head_before_error}")
        manifest_digest = None
    elif head_before != revision:
        errors.append(
            f"target checkout: HEAD changed during verification; expected {revision}, got {head_before or 'unknown'}"
        )
        manifest_digest = None
    dirty_errors = _worktree_dirty_errors(path, "after")
    if dirty_errors:
        errors.extend(dirty_errors)
        manifest_digest = None
    head_after, head_after_error = _read_head_revision(path)
    if head_after_error:
        errors.append(f"target checkout: cannot recheck Git HEAD after worktree check: {head_after_error}")
        manifest_digest = None
    elif head_after != revision:
        errors.append(
            "target checkout: HEAD changed during verification while checking worktree cleanliness; "
            f"expected {revision}, got {head_after or 'unknown'}"
        )
        manifest_digest = None
    return manifest_digest, errors


def checkout_identity(target_checkout):
    path = Path(target_checkout).resolve()
    revision, revision_errors = checkout_revision(path)
    if revision_errors:
        return None, None, revision_errors
    manifest_digest, probe_errors = probe_checkout_manifest(path, revision)
    return revision, manifest_digest, probe_errors


def _stage_versions_pin(pins, stage):
    if not isinstance(pins, dict):
        return None
    return pins.get("rollback_versions" if stage == "rollback" else "versions")


def _validate_rollback(obj, pins_versions, errors):
    path = "rollback"
    _check_string(obj, "fence_drain", path, errors)
    if "restored_versions" in obj:
        _validate_versions_against_pins(obj["restored_versions"], pins_versions, errors, path="restored_versions")
    _check_int(obj, "unresolved_actions", path, errors, required=0)
    _check_bool(obj, "memory_read_verified", path, errors)
    _check_bool(obj, "document_read_verified", path, errors)


def validate_cutover_record(
    record, pins, stage, target_identity=None, actual_revision=None, actual_manifest_digest=None
):
    errors = []
    if stage not in STAGES:
        return [f"stage: expected one of {', '.join(STAGES)}"]
    pins_errors = validate_pins(pins)
    if pins_errors:
        return pins_errors
    stage_pin = _stage_versions_pin(pins, stage)
    if target_identity is not None:
        actual_revision, actual_manifest_digest = target_identity
        errors.extend(validate_checkout_identity(actual_revision, actual_manifest_digest, stage_pin))
    elif actual_revision is not None or actual_manifest_digest is not None:
        if actual_revision is not None:
            errors.extend(validate_checkout_revision(actual_revision, stage_pin))
        if actual_manifest_digest is not None:
            errors.extend(validate_checkout_manifest_digest(actual_manifest_digest, stage_pin))
    obj = _object_with_keys(record, STAGE_KEYS[stage], f"record ({stage})", errors)
    if obj is None:
        return errors
    _check_schema_version(obj, errors)
    pins_versions = pins.get("versions")
    if stage == "pre":
        if "owner_approval" in obj:
            _validate_owner_approval(obj["owner_approval"], errors)
        if "versions" in obj:
            _validate_versions_against_pins(obj["versions"], pins_versions, errors)
    elif stage == "post":
        if "versions" in obj:
            _validate_versions_against_pins(obj["versions"], pins_versions, errors)
        if "memory" in obj:
            _validate_store_section(obj["memory"], "memory", errors)
        if "documents" in obj:
            _validate_store_section(obj["documents"], "documents", errors)
        if "old_triggers" in obj:
            _validate_post_old_triggers(obj["old_triggers"], pins.get("legacy_triggers"), errors)
        if "schedules" in obj:
            _validate_post_schedules(obj["schedules"], pins.get("replacement_schedules"), errors)
        if "smoke" in obj:
            _validate_smoke(obj["smoke"], errors)
    else:
        _validate_rollback(obj, pins.get("rollback_versions"), errors)
    return errors


def _load_json(path, label):
    path = Path(path)
    if not path.is_file():
        raise ValueError(f"{label} file is missing: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def main(argv=None):
    parser = argparse.ArgumentParser(description="Verify stage-specific full-cutover evidence against tested pins.")
    parser.add_argument("--record", required=True, help="Path to the private owner-only cutover evidence JSON record.")
    parser.add_argument("--pins", required=True, help="Path to the trusted tested deployment pins JSON file.")
    parser.add_argument("--stage", required=True, choices=STAGES, help="Cutover stage to verify.")
    parser.add_argument(
        "--target-checkout",
        default=str(DEFAULT_TARGET_CHECKOUT),
        help="Path to the checkout to verify against the stage pin (defaults to the repository containing this verifier).",
    )
    args = parser.parse_args(argv)
    errors = []
    record = pins = None
    record_loaded = pins_loaded = False
    try:
        record = _load_json(args.record, "record")
        record_loaded = True
    except OSError as exc:
        errors.append(f"record: cannot read {args.record}: {exc.strerror or exc}")
    except ValueError as exc:
        errors.append(f"record: invalid JSON in {args.record}: {exc}")
    try:
        pins = _load_json(args.pins, "pins")
        pins_loaded = True
    except OSError as exc:
        errors.append(f"pins: cannot read {args.pins}: {exc.strerror or exc}")
    except ValueError as exc:
        errors.append(f"pins: invalid JSON in {args.pins}: {exc}")
    if record_loaded and pins_loaded:
        errors.extend(validate_cutover_record(record, pins, args.stage))
        target_path = Path(args.target_checkout).resolve()
        revision, revision_errors = checkout_revision(target_path)
        errors.extend(revision_errors)
        stage_pin = _stage_versions_pin(pins, args.stage)
        if not errors:
            errors.extend(validate_checkout_revision(revision, stage_pin))
        if not errors:
            manifest_digest, probe_errors = probe_checkout_manifest(target_path, revision)
            errors.extend(probe_errors)
            if not probe_errors:
                errors.extend(validate_checkout_manifest_digest(manifest_digest, stage_pin))
    print(json.dumps({"valid": not errors, "errors": errors}, sort_keys=True))
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
