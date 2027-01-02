"""Deterministic version manifest for cutover pinning."""

import json

from .contracts import SCHEMA_VERSION, canonical_json, sha256_text
from .plans import ORG_LIMITS, ROLE_REGISTRY, TEMPLATES


def _jsonable(value):
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))}
    if isinstance(value, (set, frozenset)):
        return sorted(_jsonable(item) for item in value)
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    return value


def version_manifest():
    templates = [
        {
            "id": template_id,
            "version": version,
            "digest": sha256_text(canonical_json(_jsonable(definition))),
        }
        for (template_id, version), definition in sorted(TEMPLATES.items())
    ]
    roles = [
        {
            "name": name,
            "version": definition["version"],
            "digest": sha256_text(canonical_json(_jsonable(definition))),
        }
        for name, definition in sorted(ROLE_REGISTRY.items())
    ]
    body = {
        "schema_version": 1,
        "contracts_schema": SCHEMA_VERSION,
        "templates": templates,
        "roles": roles,
        "organization_limits": {key: ORG_LIMITS[key] for key in sorted(ORG_LIMITS)},
    }
    return {**body, "manifest_digest": sha256_text(canonical_json(body))}


def main():
    print(json.dumps(version_manifest(), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
