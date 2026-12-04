# Ralph: Multica migration

This branch replaces the Paperclip-specific setup with portable agent assets and a
native-Multica stack and import tooling. OpenCode is the execution runtime.

**Status:** pinned local stack and native workspace importer implemented.
Start with [the setup guide](compose/MULTICA.md): UI on `http://localhost:3001`,
API on `http://localhost:8081`. Owner sign-in is required to populate a workspace.
No model tasks or external publication are started by the bootstrap.
The user requested Paperclip shutdown; its stored data and source branches remain.

## Start here

- [Expanded comparison and migration report](docs/paperclip-to-multica-migration.md):
  decision, evidence, preserved requirements, staged rollout, and acceptance.
- [Multica setup](compose/MULTICA.md): startup, native owner login, and agent/workflow import.
- [Agent assets](agents/README.md): retained role prompts, skills, supporting docs,
  model choices, and source inventory.
- [Project workflow](docs/workflows.md): same-issue handoffs and rework.
- [Operations](docs/operations.md): normal checks, stopping, recovery, and budget.

## What this branch preserves

| Asset | Location | Use |
| --- | --- | --- |
| Active portable principles | [agents/PRINCIPLES.md](agents/PRINCIPLES.md) | Apply with repository instructions; no grants of authority. |
| Original principles and standards | [profiles/](profiles/) | Unchanged historical source; retired runtime/write procedures do not apply. |
| Historical role SOUL prompts | [profiles/](profiles/) | Reference when writing Multica role briefs; not installed or auto-executed. |
| Skills and their support files | [skills/](skills/) | Preserved source; select and qualify before registration. |
| Configured role instruction bundles | [agents/reference/configured/](agents/reference/configured/) | Reference snapshots; entry files use `AGENTS.reference.md` to prevent autoload. |
| Earlier feature-stage prompts | [agents/reference/feature-delivery/](agents/reference/feature-delivery/) | Original source for adaptation, including its obsolete platform language. |
| Target stage briefs | [agents/stages/](agents/stages/) | Native workflow briefs used by the importer. |
| Historical operating guides | [docs/history/](docs/history/) | Prior Hermes procedures, not current setup instructions. |

The source inventory records preserved file hashes. Private preferences, credentials,
instance IDs, environment settings, and live permission configuration do not belong
in this public repository. Original Paperclip source remains on the parent branch.

## What was removed

This branch no longer ships the Paperclip API client, feature/PR adapters,
worker-profile renderer, database Compose file, enrollment examples, or their
platform-specific tests. Retaining a reference prompt does not retain its executor.
Do not use old helper commands embedded in reference material.

Multica's upstream services own tracking, dispatch, workflow handlers, Autopilots,
and Issue Wakeups. A one-time native CLI importer registers the retained content;
this branch adds no compatibility shim or custom replacement control plane.

## Source asset summary and local checks

Run `python3 bootstrap/asset_summary.py` from the checkout, or invoke the script
by absolute path from another directory. It defaults to the script's checkout;
pass `--root PATH` to summarize a different source tree.

The command prints one JSON line, for example:

```json
{"source_llm_roles": 12, "source_skill_definitions": 50}
```

It counts `llm` roster entries (excluding retired process entries) and regular
files named `SKILL.md` under `skills/`. These are source counts, not installed or
live workspace assets. The command runs offline and writes no files.

If source inputs are invalid or unreadable, the command exits nonzero, reports
the error on stderr, and leaves stdout empty.

```sh
python3 -m unittest discover -s evals -p 'test_*.py'
git diff --check
```

These checks verify repository assets, private configuration, Compose rendering,
and importer behavior. They do not start containers, agents, or provider calls.
The setup guide includes ordinary service health checks; no separate runtime
qualification program is required to build or use the local setup.

## License

Ralph's license remains [MIT](LICENSE). Retain source notices and third-party pins;
do not apply Ralph's license to external components. Multica has its own
source-available license; review the exact selected release before deployment.
