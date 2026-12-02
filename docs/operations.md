# Operations and qualification

This branch prepares a migration. It contains no operational Multica deployment.
Use the [setup guide](../compose/MULTICA.md) and
[acceptance matrix](paperclip-to-multica-migration.md#11-acceptance-rollback-and-open-decisions)
for later authorized runtime work.

## Preserve the pause

Keep the installed Paperclip company and recurring work paused. Do not use the old
source branch to resume its agents or run its helpers while preparing this branch.
Repository edits are not a live migration or uninstall.

Before unattended Multica work, test stopping each enabled entry path: workflow
handoffs, Autopilots, Issue Wakeups, and webhook-triggered work.
Inspect active-run and in-flight provider behavior. Pausing an Autopilot alone
does not establish a workspace-wide stop.

## Recover saved work

Persist the wait and its owner before yielding. Verify the native wakeup and its
expiry, then resume the same issue from saved evidence. Reconcile uncertain
external writes before retrying; do not blindly resend, duplicate the writer,
reset attempt bounds, or treat manual recovery as an end-to-end pass.

## Money and private material

Preserve the existing email project's $50 lifetime hard stop and previously
incurred spend. Set a separate explicit pilot allowance before paid execution.
A provider alert or shared key does not prove equivalent project enforcement.
Keep credentials, private configuration, preference values, and live state out
of this public repository and its agent asset snapshots.

## Evidence and rollback

Record versions, artifact/commit references, actual checks, and outcome gaps.
Require a feature/rework cycle and PR repair cases, then observe the exercised
flows for at least 48 hours. Do not substitute uptime or a green asset inventory
for a live journey.

On a failed criterion, pause the affected target work and preserve evidence.
Reconcile external effects before a rollback. Obtain an explicit request before
resuming Paperclip, changing shared credentials, or deleting stored data.
Before an authorized Paperclip resume, restore its configured source checkout
to the preserved source branch/revision; this migration branch no longer
supplies its helpers. Do not switch a checkout with uncommitted work.
Original Hermes how-to material remains in the
[historical operations guide](history/hermes-operations.md); its runtime commands
are not supported by this branch.
