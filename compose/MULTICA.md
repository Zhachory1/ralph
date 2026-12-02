# Multica setup preparation

**Status:** proposed setup, not installed or qualified. Read the
[migration report](../docs/paperclip-to-multica-migration.md) before execution.
The user authorized branch changes, not deployment or provider activity.

## Use upstream machinery

Use Multica's own pinned server/CLI distribution rather than translating the
removed Paperclip adapters. Its documented entry points include `make selfhost`,
`multica setup self-host`, and `multica daemon status`.
Do not run them as part of this branch preparation.

The report links the checked upstream source revision. Select a released version
for the pilot and consult that version's setup guide. Pin container images and
the CLI; do not copy a mutable installer or `latest` image into this repository.
No Multica Compose file is vendored here because a release and host have not
been selected.

## Before setup

1. Confirm the approved host, available ports, storage, access restrictions, and
   exact Multica/OpenCode versions. Default upstream ports are not reservations.
2. Configure production login and secret storage. Keep keys, OAuth client files,
   agent environment, and private preferences outside this public repository.
3. Define a separate pilot spend allowance and attempt limit. Preserve
   already-incurred spend toward the existing email project's $50 lifetime
   hard stop; that limit is not a new allowance for the migration pilot.
4. Inventory the [retained assets](../agents/README.md). Select needed roles and
   skills; do not bulk-install reference prompts or their old platform commands.
5. Decide telemetry policy before startup and keep optional memory/collaboration
   services out of the first pilot.
6. Keep the installed Paperclip company and its routines paused.

## Configure the pilot after authorization

- Run the daemon on an always-on host with the intended scoped OpenCode tools.
- Give one isolated project the workflow in [workflows.md](../docs/workflows.md).
- Start with issues in Backlog and Autopilots paused. Creation can otherwise start
  agents before credentials, budgets, and pause semantics have been qualified.
- Register reviewed [stage briefs](../agents/stages/) and chosen skills explicitly.
  Multica registration and runtime compatibility remain unverified.
- Use the native GitHub integration for read-side PR state. Agent branch/review
  writes need their own scoped authority; keep human-controlled merges.
- Configure both PR scans for `*/15 * * * *` in UTC. Add bounded Issue Wakeups
  for existing work instead of another always-running coordinator.

## Qualification and rollback

Follow the report's feature/rework, PR repair, pause, spend, privacy, and email
acceptance cases. A healthy server or offline asset test is not a completed pilot.
Keep one live owner per job. Pause target work before reconciling any rollback;
do not resume Paperclip, delete volumes, or change credentials without an explicit
request covering that action.
