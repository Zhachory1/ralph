# Local operations

Use the [setup guide](../compose/MULTICA.md) for the pinned local stack, native
owner login, and workspace import. Startup uses normal Compose/HTTP health checks.
The user waived the separate runtime-qualification and 48-hour observation program.

## Temporal local proof (opt-in)

The Temporal control plane is implemented as an isolated proof under
`ralph_control/`. It is not wired to the live Multica schedules, launchd jobs,
or remote Ralph deployment. Follow the [local proof guide](control-plane-local-proof.md)
for its separate PostgreSQL/Temporal stack, synthetic Tuff workspace, sandboxed
fixture worker, and gate checks. Do not enable it on a live workflow until the
[full-cutover checklist](plans/2027-01-01-temporal-control-plane-design.md)
and owner approval are complete.

## Optional shared memory

Use the [Hindsight guide](../compose/HINDSIGHT.md) to prepare, check, or stop
memory for a specific Ralph system. Confirm the endpoint and approved data and
spend scope before connecting an agent. Stopping Hindsight preserves memory
and does not affect intake jobs or Multica.

Decision handoffs use native Multica skill bindings, not a scheduler. Use
the [handoff setup](../compose/HINDSIGHT.md#enable-decision-handoffs) to
preview them. To stop the guidance, detach the two bindings without
deleting issue evidence or saved memories. Check authorization before any
CTO mention that would start another run.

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

The `style_skills` setup result reports how many standard roles have each
portable skill enabled. Rerun standard setup to add these defaults to an
existing matching installation. It keeps other assignments and disabled
bindings unchanged and stops if a same-named native skill differs.
The `bundled_skill_bindings` result shows enabled public defaults and disabled
overrides and same-named `portable_overrides` it did not replace or bind.
A fresh matching setup reports 124 enabled. Rerun standard setup
to apply missing bindings; it never removes other bindings or enables a
binding the owner disabled. Keep private skills and local role assignments
in your operator configuration.

The support role step creates only missing private Researcher, Writer, and
Chat Triage Agent records. It does not replace their customized instructions,
runtimes, or credentials, or schedule work for them.
Setup does not overwrite the scheduled Chat Message Triage Agent's brief.
If it differs, compare it with the new standard instructions and reconcile
it in Multica before rerunning setup. Preserve any owner customizations;
standard setup only reuses the exact standard brief.

```sh
python3 -c 'from bootstrap.ralph_integrations import instructions; print(instructions("chat_triage"))'
```

Before activating recurring work, verify the operator identity, provider
permissions, approved scope and stop controls. Setup prepares four unloaded
host jobs and does not create Gmail or Chat intake Autopilots. For Gmail and
Chat, run the pilot from the generated plist, not the development examples
in the setup guide. These checks must use the same pinned code, interpreter,
provider environment, and state as the scheduled job. Pause any legacy intake
for that scope before seeding.

When rolling out the review revision-refresh policy, update both the installed
review poller and the PR Review Agent brief and bound review skills. The poller
updates old revision instructions when it refreshes and redispatches an issue;
do not rerun a stale issue by hand just to refresh its saved SHA.

Before a pilot that will send a Chat reply, obtain owner authorization and set
`"chat_replies": true` in the `google` section of the owner-only setup JSON
before preparing the agents. On an existing install, reconcile them as below.
Verify both the Chat Message Triage Agent and Correspondence Agent have
`RALPH_CHAT_REPLIES=true` in their native custom environment and that their
account and spaces match the consent. This conveys policy; it does not
restrict the OAuth credential. With replies disabled, pilot triage only.

Set `SETUP_HOME` to the actual `--home` used for setup (the example shows the
default). Run once with `MODE=seed`, then repeat with `MODE=preview` and the
appropriate `CHANNEL` (`gmail` or `chat`). Use `MODE=apply` only when authorized
as described below.

```sh
SETUP_HOME="$HOME/.local/share/ralph-multica" CHANNEL=gmail MODE=seed python3 - <<'PY'
import os, plistlib, subprocess
from pathlib import Path

channel, mode = os.environ["CHANNEL"], os.environ["MODE"]
assert channel in ("gmail", "chat") and mode in ("seed", "preview", "apply")
path = Path(os.environ["SETUP_HOME"]) / "correspondence-config" / f"{channel}.plist"
job = plistlib.loads(path.read_bytes())
args = job["ProgramArguments"]
if args[5:8] == ["_run", channel, "--"]:
    args = args[8:]  # Only recurring scans update the status record.
assert job["Label"] == f"ai.ralph.{channel}-code-intake" and args[-1] == "--apply"
extra = {"seed": ["--seed"], "preview": [], "apply": ["--apply"]}[mode]
subprocess.run(args[:-1] + extra, cwd=job["WorkingDirectory"],
               env=job["EnvironmentVariables"], check=True)
PY
```

For a one-item check, use an approved test inbox or Chat account whose
eligible traffic you control. Seed after pausing the old intake, then label
one test email or send one test DM. Preview and confirm exactly one candidate
before running `--apply`. Prevent other eligible arrivals while testing:
preview does not reserve the batch, and an ordinary apply can admit up to
20 items. Verify the threaded Gmail draft or, with replies enabled, the
same-conversation Chat reply. With replies disabled, verify triage flagged
the actionable message without dispatching reply work or sending anything.
Use a new test message for a later reply-enabled pilot.

Before loading recurring jobs, get standing owner authorization for the
scope, paid runs, and actual provider writes. A one-item test does not
authorize unattended work. Gmail may create drafts, not send; Chat replies
need consent for the configured account and spaces.

To change or revoke consent on an existing install, stop the Chat timer and
reconcile already assigned runs before editing either native agent. Update
both agents' instructions and `RALPH_CHAT_REPLIES` to match the intended setup
and rerun setup to verify. Setup rejects differences rather than silently
changing native agents. Keep the credentials and intake checkpoints; changing
the reply setting does not require replay or reauthorization with Google.

## Check scheduled scans

Standard setup prints the command for the installed status tool:

```sh
"$HOME/.local/share/ralph-multica/bin/ralph" status
```

Use the matching path if you set `--home`. The command reads launchd and the
latest private record for each job. A successful scan with `candidates=0`
found nothing; `no recorded scan` means no summary exists yet. Ralph keeps
one record per job in `scan-status/`, with timestamps, an exit code, and
counts. A failed run also appends its time, exit code and error output,
joined onto one line, to a bounded, owner-only `scan-status/<job>.log`.
The intakes limit that output to the check that stopped them, or just an
exit code or error type, and leave out command output; a failure before
an intake starts, such as an import error, is logged as Python reports it.
Open Multica to check work that a scan admitted.

The status tool does not start scans. Setup keeps matching older plists
without adding the recorder to them. Do not overwrite an existing plist
or reseed an intake just to collect status.

### Load or unload a schedule

On macOS, load each verified job deliberately in the logged-in user's
launchd domain. Use the matching label and plist path:

| Job | Label | Plist relative to the setup home |
| --- | --- | --- |
| Review | `ai.ralph.pr-review-discovery` | `pr-review-discovery.plist` |
| Maintenance | `ai.ralph.pr-maintenance-discovery` | `pr-maintenance-discovery.plist` |
| Gmail | `ai.ralph.gmail-code-intake` | `correspondence-config/gmail.plist` |
| Chat | `ai.ralph.chat-code-intake` | `correspondence-config/chat.plist` |

```sh
launchctl enable "gui/$(id -u)/$LABEL"
launchctl bootstrap "gui/$(id -u)" "$PLIST_PATH"
launchctl print "gui/$(id -u)/$LABEL"
```

Stop admission with `launchctl bootout "gui/$(id -u)/$LABEL"`. Verify readback
before retrying an uncertain operation. These files are outside the login
auto-load directories; loading them does not install login items. If setup
reports that an existing role, launcher or plist differs, inspect that record
instead of replacing it or resetting any intake state.

## Start on boot and self-heal

The scan jobs above stay outside the login auto-load directories on purpose, so
something has to load them after a reboot. `bootstrap/ralph_startup.py` installs
the one deliberate login item for that, plus a keep-awake agent. Run it with
Python 3.10 or newer; that interpreter's directory goes on the agent's `PATH`.

```sh
python3 -m bootstrap.ralph_startup --repo "$PWD" --load
```

`--repo` must be the checkout the Compose stack was created from; a different
path changes the Compose project directory. Without `--load` it only writes
`~/.local/bin/ralph-startup` and two LaunchAgents, so you can review them.

- `com.zhach.ralph-startup` runs `ralph-startup` at login and every 10 minutes.
  It starts Colima if needed, runs Compose with `--no-recreate` (a changed
  Compose file or image pin is applied by hand, never by the watchdog), starts
  Hindsight only if its check fails, starts the Multica daemon if it is not
  running, and loads any of the four scan jobs that are not loaded. A loaded job
  runs once at load because each plist has `RunAtLoad`. The two PR jobs share a
  non-blocking lock, so if both load at once the second waits for its next
  interval. Runs never overlap, and the log is `~/.local/state/ralph-startup.log`.
- `com.zhach.ralph-caffeinate` keeps the host awake, since a sleeping host
  misses scan ticks.

To stop things on purpose, create `~/.local/state/ralph-startup.paused` to pause
the whole watchdog, and remove it to resume. To stop one scan job, boot it out
and disable it, because the watchdog skips only disabled jobs:

```sh
launchctl bootout "gui/$(id -u)/$LABEL"
launchctl disable "gui/$(id -u)/$LABEL"
```

Re-enable with `launchctl enable` and the next tick loads it. The watchdog never
runs `launchctl enable`, so a job you have not verified is only loaded if it was
never disabled; verify Gmail and Chat intake before the first install.

State lives in the Postgres and Hindsight volumes and the scan-state directories,
and the containers use `unless-stopped`, so a reboot loses none of it. A run that
was in flight when the host went down depends on Multica's own recovery; check it
with the recovery rules below rather than assuming it resumed. Launch agents run
only after a login, so a host with FileVault or no auto-login waits at the login
screen after a reboot.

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
directories. A scan that finds the lock held by the other flow waits up to ten
minutes, then stops without changing anything; the next interval retries. A pending write belongs to its recorded flow; the other flow stops
without consuming it.

Keep the shared lock and uncertain-write intent outside Git. After an unknown
write, wait for in-flight requests to settle and reconcile native identity,
fingerprint and run evidence. An empty read is not permission to resend.
An update saved before dispatch can resume only if its native marker, owner,
run history, and fresh provider evidence still match and there is no active
run or saved wait. If its pull request has since been merged, a full applied
scan discards that update without dispatching and continues; a preview or a
targeted `--pr` run leaves it in place. A closed but unmerged pull request
still blocks, because a reopen at the same head would otherwise read as
already handled. Once dispatch may have started, reconcile the run rather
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
PR ownership requires a managed admission marker, a native `source-key`, or
a linked PR. A URL in an advice request is not ownership. Before resuming
intake, confirm older intended owners have an explicit link or ownership record.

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

## Roll out and verify handoff instructions

New core agents receive the shared handoff instructions on import. For an
existing workspace, get owner approval, then merge the new section from
[`agents/PRINCIPLES.md`](../agents/PRINCIPLES.md#handoff-and-closeout) into the
stored instructions of each affected core agent. Preserve role-specific edits
and read back the instructions. The importer rejects differing existing
instructions rather than overwriting them; rerunning setup alone does not
roll out this change. To roll it back, remove the section from the affected
agents, preserving other edits and saved receipts.

For an authorized test, use a synthetic brief with an explicit destination and
return thread. Verify that the agent advances only after the exact artifact is
retrievable and the comment ID is visible in the designated thread. Repeat with
the artifact missing and with a retrievable artifact but no confirmed return
comment: in each case the outgoing agent should report the blocker and leave
the transition unwritten. Import tests establish instruction delivery only;
Multica does not reject a status write for missing receipts.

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
