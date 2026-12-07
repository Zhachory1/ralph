# Local operations

Use the [setup guide](../compose/MULTICA.md) for the pinned local stack, native
owner login, and workspace import. Startup uses normal Compose/HTTP health checks.
The user waived the separate runtime-qualification and 48-hour observation program.

## Retired Paperclip installation

The user requested shutdown: the server and database are stopped, and the
dedicated HTTPS route is disabled. Source branches, credentials, and the database
volume remain intact. Do not restart or delete them without a new request.
The Multica stack has independent volumes and credentials.

When enabling unattended work, preserve stopping controls for workflow
handoffs, Autopilots, Issue Wakeups, and webhook-triggered work.
Inspect active-run and in-flight provider behavior. Pausing an Autopilot alone
does not establish a workspace-wide stop.

## Standard setup and activation

Use [standard setup](../compose/MULTICA.md#standard-setup) after signing in to
the host CLIs. All integrations are part of setup; lack of OAuth or a valid
scope file is a setup blocker, not a choice to skip an integration.

Before activating recurring or paid work, verify the actual operator identity,
provider permissions, repository/space scope, spend limit and stop controls.
The installation itself loads neither PR job and adds no Autopilot triggers.
For Gmail and Chat, capture fresh provider checkpoints at activation: the
Gmail profile's current history cursor and the Chat account's current cutoff.
Never replay a backlog or move the cursor past ambiguous delivery to make a
run pass. Verify one bounded native intake and real delivery through the
intended account before enabling unattended operation. A profile's credentials,
a paused role and a prepared checkpoint are not delivery evidence.

If setup stops halfway through preparing correspondence, use the native
workspace to reconcile the exact record before rerunning:

- For a failed pause, inspect the reported ID with `multica autopilot get
  <id> --output json`. After confirming it is the newly prepared Ralph pilot,
  has no triggers, and its checkpoint is still disabled, use
  `multica autopilot update <id> --status paused`. Verify the readback. Do not
  pause, reconfigure, or reset an unrelated or intentionally activated pilot.
- For a checkpoint failure, read the specific reported issue and key with
  `multica issue metadata get <id> --key <key> --output json`. If the record
  is the newly created, unassigned Ralph checkpoint and the key is confirmed
  absent, seed just that key with `issue metadata set <id> --key <key>
  --type string --value '{"version":1,"status":"DISABLED","initialized":false}'`.
  Read it back before rerunning. Never replace a value that exists or may
  already have an activation cursor. If the outcome is uncertain, stop.

Use the same CLI profile and workspace as the setup command for these checks.

## Code-only discovery controls

The [assigned-review](../compose/MULTICA.md#code-only-assigned-review-discovery)
and [maintenance](../compose/MULTICA.md#code-only-pr-maintenance-discovery) setups
prepare private code copies and unloaded launchd jobs. They never load or enable
a schedule. Keep the historical review Autopilot paused/disabled.
Only one host/installation may admit work for this scope.
The host must be online: launchd interval ticks missed during sleep do not queue
catch-up scans. Each subsequent scan reconciles current eligible state.

Both jobs use the same `pr-review-state` directory: its legacy name now covers
both PR intake flows. Do not split their lock/intent across independent state
directories. A pending write belongs to its recorded flow; the other flow stops
without consuming it.

Keep the shared lock and uncertain-write intent outside Git. After an unknown
write, wait for in-flight requests to settle and reconcile native identity,
fingerprint and run evidence. An empty read is not permission to resend.
An update saved before dispatch can resume only if its native marker, owner,
run history, and fresh provider evidence still match and there is no active
run or saved wait. Once dispatch may have started, reconcile the run rather
than resending. Do not delete an unresolved intent to force another admission.

Unloading host discovery stops new admissions, not review workers already
queued or running. Use native issue run/cancel controls for those workers.
Confirm an unattended paid-review/repair allowance before automatic admission;
the completed manual pilot's allowance does not authorize unlimited recurrence.
Maintenance publication needs separate task or standing authority. `publish=false`
forbids pushes, GitHub replies and thread resolution as task policy; it does not
replace credential permissions. PR merging remains a human action.

Dedicated PR Review and PR Maintain jobs close after verified delivery or
completed maintenance, without another owner-acceptance or PR-merge gate.
Report-only and `publish=false` restrictions still apply: an unperformed required
write, ambiguous outcome, unresolved repair or pending/unknown CI is not Done.
Save the evidence, update the native job to Done, and verify the persisted status.
Status read-back and dispatch are not one atomic operation; a concurrent UI
change after the read remains possible. Do not claim a server-side status lock.
Do not confuse that job status with approval or merging of the underlying PR.
Neither poller writes status when dispatching new evidence to an idle Done
issue. The worker checks current assignment and cancellation before acting.
Cancelled issues do not dispatch; receipt replay must not create work.

The Chat Triage `run_only` Autopilot is paused and has zero
triggers; this does not mean automatic DM intake or live Chat replies. Native
settings enforce GPT-5.4 mini and one concurrent triage run, but no-send behavior
is task policy, not a read-only OAuth boundary. Do not infer a hard cost limit or
exactly-once processing. Synthetic classifier checks do not establish real DM
intake or provider outcomes. Keep existing email requirements, test allowances,
and the $50 lifetime hard stop unchanged.
Chat checkpoints use JSON text in a string-valued issue metadata key. Decode the
bare string returned by `metadata get`; there is no `value` response wrapper.
Read-only and empty-batch-only probes leave the whole checkpoint unchanged and
dispatch no response work, even when the scan finds nothing actionable.
The issue's complete metadata map is limited to 8 KB. Keep checkpoints bounded,
retain completed evidence in native issue/run records, and stop rather than
discard uncertain work or reset state.

## Local MCP submissions

The MCP bridge verifies the configured owner ID against the signed-in CLI
profile. Do not switch that profile's sign-in while it is serving requests:
identity verification and dispatch are separate native calls. The tool
allowlist is not a sandbox for other programs running as that user. Use a
trusted checkout, approved workspace profile, and owner-only state directory
outside Git. Do not install it inside a Multica-managed agent run. Never put
credentials or private content in the client config or
send them in a tool request. Check the destination and spend authority before
allowing submissions.

Reuse the original request UUID for a retry. If the bridge reports an
unconfirmed write, search the configured workspace for the request UUID in the
issue title and use that native issue if it exists. An empty search alone is
not proof that the write failed. Do not delete the receipt database or change
the UUID to force a retry. Stop new submissions by removing `--enable-writes`
or disabling the client connection; already accepted work remains in Multica.
Single-PR intake uses the existing shared PR state and deduplicates by provider
evidence, not by a submission UUID. If it stops unexpectedly, reconcile the
native issue and shared intake intent before retrying. A target call must not
process or clear a pending intent for another PR.

## Code-only correspondence intake

Switch one channel at a time. Pause its old model-driven intake, verify no
outstanding writes or competing workers, and capture a fresh checkpoint. Do not
enable both paths for the same account. Keep the private cursor and receipt
state outside Git and share it across invocations of that channel. An expired
Gmail cursor or ambiguous native write is a blocker; do not delete state,
backfill older mail, or assume an empty lookup proves nothing was created.
Correspondence admissions require a workspace whose only member is the
configured owner. Keep it restricted after admission as well: a private agent
does not make the issue private, and membership can change between checks.

Verify one authorized native draft or Chat handoff and its original thread
before leaving new schedules unattended. The pollers do not send. A missing
configured group, incomplete provider response, or uncertain native dispatch
does not advance the Chat checkpoint. Stop the scheduler to stop new
admissions; that does not cancel assigned work.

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

## Checks and rollback

Record versions, artifact/commit references, actual checks, and outcome gaps.
Do not substitute uptime or an offline importer test for a completed feature,
PR repair, or email send. Those workflow outcomes remain separate from building
and starting the system; they are not prerequisites for local setup.

On a failed criterion, pause the affected target work and preserve evidence.
Reconcile external effects before a rollback. Obtain an explicit request before
resuming Paperclip, changing shared credentials, or deleting stored data.
Before an authorized Paperclip resume, restore its configured source checkout
to the preserved source branch/revision; this migration branch no longer
supplies its helpers. Do not switch a checkout with uncommitted work.
Original Hermes how-to material remains in the
[historical operations guide](history/hermes-operations.md); its runtime commands
are not supported by this branch.
