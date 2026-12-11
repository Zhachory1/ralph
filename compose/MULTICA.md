# Local Multica

The stack uses upstream Multica **v0.14.0** images and PostgreSQL/pgvector,
all pinned by digest. It has separate volumes and a separate Compose project
from the retired Paperclip installation. No source build or custom dispatcher
is required.

## Standard setup

The standard macOS install includes all five components: local MCP, PR review,
PR maintenance, Gmail, and Google Chat. Multica's three containers stay in
Compose; Multica's daemon and OpenCode run on the host. No GitHub App is needed.

1. Install the host prerequisites in [Start](#start) and
   [Connect the native CLI and OpenCode](#connect-the-native-cli-and-opencode).
   The full preset also needs `gh`, `gws` v0.22.5, `uv`, and a Python 3.10+
   runtime for the MCP bridge. Configure your approved model connection in
   OpenCode before starting agent work.
   Start the stack there or pass `--start-stack` below. Finish the native
   owner sign-in, select/create the workspace, and start the host daemon.
2. Copy [the setup example](ralph-setup.example.json) to an owner-only file
   outside Git. Use absolute paths to the two private scope files described
   under PR review and maintenance below. Sign in to `gh` as the configured
   publisher. Keep review `report-only` and maintenance `publish=false` unless
   you authorize publication.
3. Authenticate the installed `gws` separately for the approved Gmail and Chat
   profiles, using the existing Desktop OAuth client where applicable. Set
   their config directories and the verified owner email and Chat user resource
   in the setup file. In Gmail, create `reply soon` if it is missing. List only
   the Chat spaces you want checked for owner mentions; an empty list means
   incoming one-to-one DMs only. Chat needs an existing joined space or
   accepted DM to verify the account's Chat user ID. Setup reads membership
   metadata, not messages. Setup
   picks the verifying space from your recent spaces, which can change between
   runs and make a rerun report a difference; set `google.identity_space` to a
   joined space or accepted DM (for example the one saved in `chat.json`) to pin it. Set `google.chat_replies` to `true` only if you
   authorize replies to eligible messages for this account and space scope.
   Omitted or `false` means triage can flag messages but cannot authorize a reply.
4. Run the setup command from the source checkout:

   ```sh
   python3 -m bootstrap.ralph_setup --config /absolute/private/path/setup.json
   ```

   Rerun after resolving a reported blocker. Setup resolves the configured
   workspace and its online OpenCode runtime, imports native project assets,
   prepares both PR schedules and their shared lock, prepares code-only Gmail
   and Chat jobs plus their native workers, and installs a private MCP launcher.
   It also creates missing Researcher, Writer, and manual Chat Triage Agent
   roles while keeping existing private roles unchanged. Gmail Intake Agent
   is not needed: the code-only scanner routes Gmail to Correspondence.
   A fresh standard workspace has 19 agents and 73 library skills. Optional
   Hindsight handoff skills are installed separately.
   Setup binds the [portable style skills](../agents/style/) to standard
   roles: Caveman for internal handoffs, Stop Slop for human-facing writing,
   and Ponytail for implementation and review roles. No host plugins needed.
   It also applies the [public role-to-skill map](../agents/skill-bindings.json).
   The map uses role keys and bundled skill names, not live workspace IDs.
   Setup verifies bundled content and adds 20 self-contained
   [portable skills](../agents/portable/) without changing assignments outside
   the map or replacing a same-named local portable skill.
   Setup prints a `job_status` command that checks all four schedules without
   starting work. See [scan status](../docs/operations.md#check-scheduled-scans).
   Change into the specific local coding project where you want Ralph before
   running the printed `opencode mcp add` command. Do not pass `--global`.
   If that project already has a `ralph` MCP entry, compare it instead of
   overwriting it. The launcher reads status by default. After
   authorizing paid submissions, pass `--enable-writes` to that launcher in
   the client config. An ambiguous runtime needs `runtime_name`
   in the private setup file; setup does not guess.

This prepares every component. It loads no timers and starts no paid work.
Gmail is draft-only. Follow
[activation and recovery](../docs/operations.md#standard-setup-and-activation)
before enabling anything. Fresh-install preparation and live replies are
different checks. Other platforms need scheduling support before they can run
the complete preset.

[Hindsight memory](HINDSIGHT.md) is a separate opt-in setup. It does not
change the default Multica services or connect agents automatically.

For first-time Google sign-in, keep the Desktop OAuth client files in their
private credential locations. With `gws` v0.22.5, select each configured
directory and request only the scopes for that channel:

```sh
GOOGLE_WORKSPACE_CLI_CONFIG_DIR=/absolute/private/gws-gmail \
  gws auth login --scopes https://www.googleapis.com/auth/gmail.readonly,https://www.googleapis.com/auth/gmail.compose
GOOGLE_WORKSPACE_CLI_CONFIG_DIR=/absolute/private/gws-chat \
  gws auth login --scopes https://www.googleapis.com/auth/chat.spaces.readonly,https://www.googleapis.com/auth/chat.memberships.readonly,https://www.googleapis.com/auth/chat.messages.readonly,https://www.googleapis.com/auth/chat.messages.create
```

Use an account and scopes your workplace allows. Google's compose scope also
permits sending; Ralph's Gmail worker uses it only to create drafts.

Run `gws` with `HOME`, `USER` and `LOGNAME` set, as setup and the scans do. `gws`
derives the key for its encrypted credentials from them, and it deletes a profile
it cannot decrypt, so a command started with `env -i` wipes the sign-in. Agent
briefs say to clear only the Google overrides.

## Start

Prerequisites: Docker Compose, Python 3, and the native Multica v0.14.0 CLI.

```sh
python3 -m bootstrap.multica_setup
docker compose --env-file "$HOME/.local/share/ralph-multica/stack.env" \
  -f compose/multica.yaml up -d --wait --wait-timeout 240
```

Open **http://localhost:3001**. The API listens on **http://localhost:8081**.
Both bind to loopback; PostgreSQL has no host port. The default ports avoid
services already using 3000/8080 on the setup host.

The initializer creates `stack.env` with random secrets and mode `0600` in an
owner-only directory outside Git. It reuses only an owner-only regular file
and never follows a `stack.env` symlink. Edit its port values before
startup if needed; do not change the database password for an existing volume
without following PostgreSQL's password-change procedure.

The backend uses production authentication and disables deployment telemetry.
No fixed development login code or model-provider key is configured.
Without an email provider, upstream writes sign-in codes to backend logs:

```sh
docker compose --env-file "$HOME/.local/share/ralph-multica/stack.env" \
  -f compose/multica.yaml logs --tail 30 backend
```

Treat those codes as credentials. Do not paste logs into issues or commit them.

## Optional: reach the UI over HTTPS through a tunnel or proxy

By default everything is loopback-only. To open the UI through a tunnel or
reverse proxy, publish the web port (3001) under an HTTPS hostname. The web
container proxies the API, so port 8081 stays private. Put the proxy's own
access control in front: anyone who reaches the UI can queue agents that run as
the owner on the host.

Add the public origin to `stack.env` (scheme and host only, no path or trailing
slash) and recreate the backend:

```sh
echo 'MULTICA_PUBLIC_URL=https://multica.example.com' >> "$HOME/.local/share/ralph-multica/stack.env"
docker compose --env-file "$HOME/.local/share/ralph-multica/stack.env" \
  -f compose/multica.yaml up -d backend
```

It becomes `FRONTEND_ORIGIN` and `MULTICA_APP_URL` and is added to
`CORS_ALLOWED_ORIGINS`; the localhost origins stay allowed. Unset, nothing changes
and the containers are not recreated. The native CLI profile and the host daemon
keep their `localhost` URLs.

Without an email provider, sign-in codes appear only in the backend log, so remote
sign-in needs the owner to read them there. To have codes emailed instead, add
`RESEND_API_KEY` and `RESEND_FROM_EMAIL` (a sender on a domain verified in Resend)
to `stack.env`, which stays owner-only, and recreate the backend. A send-only key is
enough. With the key unset the backend keeps logging the codes.

To reach Hindsight from another machine, publish its gateway port the same way.
Every request already needs the reader or writer bearer token; see
[Hindsight memory](HINDSIGHT.md).

## Connect the native CLI and OpenCode

This setup installed the official, checksum-verified macOS ARM64 CLI at
`$HOME/.local/share/ralph-multica/bin/multica`. For another host, use the matching
[v0.14.0 release archive and checksums](https://github.com/multica-ai/multica/releases/tag/v0.14.0).
No installer script is downloaded or executed by this repository.

For a **new** local profile only, choose an unused profile name. The commands
below use `ralph`; substitute the same name in the setup configuration:

```sh
export PATH="$HOME/.local/share/ralph-multica/bin:$PATH"
MULTICA="$HOME/.local/share/ralph-multica/bin/multica"
"$MULTICA" --profile ralph config set server_url http://localhost:8081
"$MULTICA" --profile ralph config set app_url http://localhost:3001
"$MULTICA" --profile ralph config set disable_auto_update true
"$MULTICA" --profile ralph config set workspaces_root "$HOME/.local/share/ralph-multica/workspaces"
"$MULTICA" --profile ralph login
"$MULTICA" --profile ralph daemon start
```

For an **existing** profile, inspect it without changing it:

```sh
MULTICA="$HOME/.local/share/ralph-multica/bin/multica"
"$MULTICA" --profile ralph config show
"$MULTICA" --profile ralph auth status
"$MULTICA" --profile ralph daemon status --output json
```

Keep configuration output private. If its server, workspace owner, or runtime
differs from the intended setup, stop and resolve it or choose a new profile.
Do not run the new-profile configuration commands over an existing profile.

Finish any new browser sign-in as the workspace owner. The daemon detects OpenCode
from the host's `PATH`; keep the Multica CLI on that path for child-agent tools.
The daemon does not need a separate runtime certification step.
Create/select the workspace, then list the native workspace and OpenCode runtime:

```sh
"$MULTICA" --profile ralph workspace list --output json
"$MULTICA" --profile ralph runtime list --output json
python3 -m bootstrap.multica_import --cli "$MULTICA" --profile ralph \
  --workspace <workspace-id> --runtime <opencode-runtime-id>
```

The standalone importer creates/reuses 12 role agents, a project named **Ralph**,
the five-stage feature workflow, and 50 workspace skills with their support files.
It uses portable principles and role SOUL text, not archived Paperclip heartbeat
or checkout instructions. Historical model/effort choices come from the roster.
It reports conflicts rather than overwriting an existing human configuration.

The standalone importer only populates the library. Use standard setup to
apply the role defaults. No issues, paid
agent runs, or recurring Autopilots are created. PR discovery's intended cadence
remains 15 minutes; provider credentials, repository scope, and spend bounds
must exist before enabling that work.

## Connect local agents to Ralph over MCP

The stdio bridge uses the existing signed-in Multica CLI. It does not
need a GitHub App or expose a server port. Install `uv` and use Python 3.10 or
newer for this bridge; the normal Ralph offline suite does not require the MCP
SDK.

After the workspace setup above, find the Ralph project and the Chief Technology
Officer agent in Multica. Use their IDs, the workspace ID, and the authorized
owner account's user ID in your **local** client configuration. Get the owner's
`id` from `multica --profile ralph user profile get --output json`.
For OpenCode, run this from the project that should have
access (replace the placeholder paths and IDs):

```sh
mkdir -p -m 700 "$HOME/.local/share/ralph-mcp"
opencode mcp add ralph -- /absolute/path/to/uv run --script \
  /absolute/path/to/ralph/bootstrap/ralph_mcp.py \
  --cli "$HOME/.local/share/ralph-multica/bin/multica" --profile ralph \
  --workspace WORKSPACE_UUID --project RALPH_PROJECT_UUID --cto-agent CTO_AGENT_UUID \
  --owner-user OWNER_USER_UUID \
  --state-dir "$HOME/.local/share/ralph-mcp" --enable-writes
```

For other MCP clients, use the same executable and arguments as a local stdio
server. Keep the resulting configuration out of public Git. With
`--enable-writes`, a call to `ask_cto` or `submit_work` may start a paid native
run. Omit the flag if the client should only read receipts already saved in that
state directory. Do not make the bridge available to clients or repositories
you do not trust with that workspace profile.

Example tool calls:

- `ask_cto`: `{ "request_id": "<fresh-uuid>", "question": "Which of these two designs is simpler to operate?" }`
- `submit_work`: `{ "request_id": "<fresh-uuid>", "title": "Document rollback", "description": "Propose a short rollback section for the approved repository." }`
- `get_work`: `{ "issue_id": "<returned-issue-uuid>" }`

Use the **same** request UUID when retrying the same submission, and share the
same private state directory between clients for that deployment. A receipt
means Multica accepted the issue, not that the run started or finished.

To enable single-PR tools, also pass `--pr-runtime OPENCODE_RUNTIME_UUID` and
`--pr-state-dir /absolute/path/to/pr-review-state`. Use **the same state
directory as both PR pollers**, not the MCP receipt directory. Add
`--review-config /absolute/path/to/assigned-review.json` for `request_review`
and/or `--maintenance-config /absolute/path/to/pr-maintenance.json` for
`maintain_pr`. Use the private configuration files described below.
The shared directory and lock must already exist. On a fresh setup, initialize
them with a normal poller preview (omit `--apply`) before using these tools.

Both tools take `pr_url`, for example
`{"pr_url":"https://github.com/example/project/pull/42"}`. They check only that PR.
`request_review` requires an existing GitHub request for the configured reviewer;
it does not create one. `maintain_pr` admits only new eligible CI, conflict, or
feedback evidence. Neither bypasses scope, publishing policy, or canonical
ownership: a PR already owned by another flow defers rather than being reassigned.
Use `get_work` with the returned `issue_id` when intake finds an owned native job.
These calls can start paid work but do not load a schedule.

## Code-only assigned-review discovery

This separate setup requires an existing **PR Review Agent** on the selected
OpenCode runtime. It does not rerun the workspace import or start an LLM scan.
Save the following shape in an owner-only JSON file outside Git, replacing the
placeholder identities and repositories with the approved scope:

```json
{
  "review_target": "reviewer",
  "publisher_login": "publisher",
  "publisher_id": 42,
  "authors": ["author"],
  "all_authors": false,
  "repositories": ["owner/repo"],
  "all_repositories": false,
  "delivery": "report-only"
}
```

`publisher_id` is the stable numeric GitHub account ID. Each scope list must be
nonempty unless its corresponding `all_*` is explicitly true and the list is
empty. A repository entry is `owner/repo`, or `owner/*` for every repository of
one organization, which is searched with a single `org:` query. `delivery` accepts
`report-only` or explicitly authorized `post`.
All keys above are required. Two optional keys are also accepted:
`signal` (`review-requested`, the default, or `assigned` to select PRs assigned to
`review_target`) and `max_age_days` (default 7; `0` turns the recency filter off).
`max_reviews_per_pr` (default 3) blocks new heads once the account reaches that
many reviews on a PR. `review_cooldown_minutes` (default 30) delays a new-head
review until that many minutes after the last review. Set either to `0` to
disable that limit. PRs authored by `review_target` or `publisher_login` are
never reviewed.
Only PRs updated within that window are searched. A PR whose current head the
`review_target` account has already reviewed on GitHub is skipped, as is a PR where
that account already left an inline comment on the head or a conversation comment
after the head commit, and any head listed in an optional owner-only `reviewed-heads.json` in the state directory: a
JSON array of `owner/repo#number@<first 8 or all 40 head SHA characters>` strings,
for reviews recorded somewhere other than GitHub. Unknown keys are rejected.

Use mode `0600` for this file. The poller verifies the configured GitHub publisher
identity, pages candidates and native records, and fails closed on incomplete or
ambiguous evidence. It creates no new queue; Multica owns admitted issues/runs.

```sh
python3 -m bootstrap.pr_review_poll --cli "$MULTICA" --profile ralph \
  --workspace <workspace-id> --runtime <opencode-runtime-id> \
  --config "$HOME/.local/share/ralph-multica/assigned-review.json" \
  --state-dir "$HOME/.local/share/ralph-multica/pr-review-state"
```

The default is preview. Add `--apply` only when native review admission is
authorized. Scanning uses no model; a new or changed eligible PR can start a paid
review worker. Native issue descriptions use stdin rather than process arguments.

Prepare the unloaded macOS schedule:

```sh
python3 -m bootstrap.pr_review_schedule --cli "$MULTICA" --profile ralph \
  --workspace <workspace-id> --runtime <opencode-runtime-id> \
  --config "$HOME/.local/share/ralph-multica/assigned-review.json"
```

This copies the standalone poller to the private home and prepares
`pr-review-discovery.plist` there, outside `Library/LaunchAgents`. The job uses
`StartInterval=900`, `RunAtLoad=false` and `Disabled=true`; setup never calls
`launchctl`. The cadence is a 15-minute interval, not a UTC calendar cron.
Matching setup files are reused; differing files require explicit reconciliation.
Do not load it until scope and unattended paid-review authority are ready.
Keep the historical model-driven Autopilot paused and its trigger disabled.
Setup rejects Git and launchd auto-load directories and configures no persistent
output logs. Any logging destination needs its own retention and file-permission choice.

The file lock protects one configured host only. Preserve uncertain-write state
until native records prove what committed; do not clear it to force a retry.
Follow the [verification plan](../docs/plans/2026-12-02-multica-workflow-verification.md#5-slice-1-assigned-pr-reviews)
and [operating controls](../docs/operations.md#code-only-discovery-controls).

## Code-only PR maintenance discovery

This reuses the existing **PR Maintainer** and the same native admission
safeguards. It does not restore the retired Paperclip adapter or repair code.
Save an owner-only (`0600`) file outside Git with exactly these keys:

```json
{
  "author_login": "author",
  "author_id": 17,
  "publisher_login": "publisher",
  "publisher_id": 42,
  "repositories": ["owner/repo"],
  "include_drafts": false,
  "publish": false
}
```

Author and publisher IDs are stable numeric GitHub IDs. Repository scope must be
explicit and nonempty; `owner/*` selects every repository of that organization. `publish=false` permits no push, GitHub reply or thread
resolution; changing it requires the corresponding owner authorization.

```sh
python3 -m bootstrap.pr_maintenance_poll --cli "$MULTICA" --profile ralph \
  --workspace <workspace-id> --runtime <opencode-runtime-id> \
  --config "$HOME/.local/share/ralph-multica/pr-maintenance.json" \
  --state-dir "$HOME/.local/share/ralph-multica/pr-review-state"
```

Preview is the default; `--apply` permits native task admission. The code checks
current-head CI, confirmed conflicts and complete feedback pages. New ambiguous
feedback may need one paid assessment, but empty/repeated discovery has no model
call. Admitted feedback versions remain recorded across head changes.

Prepare the unloaded job with the existing setup command:

```sh
python3 -m bootstrap.pr_review_schedule --flow maintenance \
  --cli "$MULTICA" --profile ralph \
  --workspace <workspace-id> --runtime <opencode-runtime-id> \
  --config "$HOME/.local/share/ralph-multica/pr-maintenance.json"
```

This installs `bin/pr-maintenance-poll.py` plus its importable review-utility
companion and prepares `pr-maintenance-discovery.plist`. The review launcher
remains standalone. Both jobs use the shared `pr-review-state` lock/intent and
remain unloaded, disabled, and set to 900 seconds. Do not activate either path
without its actual scope, paid-work allowance and publication authority.
Never merge a PR automatically or restart the shut-down Paperclip runtime.

## Code-only Gmail intake

This host command uses the existing Gmail OAuth profile. It starts native work
only for newly observed `reply soon` label additions. The worker prepares a
threaded draft; Ralph has no send authority on this path. Use a workspace
with only the configured owner as a member, because draft tasks contain private
message references. Keep the existing
[Gmail draft worker brief](../agents/stages/gmail-draft.md) on the configured
Correspondence Agent. Set its private `RALPH_GMAIL_CONFIG_DIR` and
`RALPH_GMAIL_OWNER_EMAIL` to match this intake. The provider profile must be
able to read messages and create drafts. Google's compose scope can also authorize sends; the
draft-only rule is task policy, not a provider permission boundary.

Keep the configuration in an owner-only absolute file outside Git:

```json
{
  "workspace_id": "WORKSPACE_UUID",
  "owner_user_id": "OWNER_USER_UUID",
  "worker_agent_id": "DRAFT_WORKER_UUID",
  "owner_email": "owner@example.invalid",
  "google_config_dir": "/absolute/private/path/gws-gmail",
  "label_id": "Label_EXAMPLE"
}
```

Use an independent private state directory for this account and channel. Before
cutover, pause the old Gmail intake and reconcile any outstanding jobs. Seed
from the current mailbox cursor without scanning old mail, then preview:

```sh
python3 -m bootstrap.gmail_intake --cli "$MULTICA" --profile ralph \
  --config /absolute/private/path/gmail-intake.json \
  --state-dir "$HOME/.local/share/ralph-multica/gmail-intake-state" --seed

python3 -m bootstrap.gmail_intake --cli "$MULTICA" --profile ralph \
  --config /absolute/private/path/gmail-intake.json \
  --state-dir "$HOME/.local/share/ralph-multica/gmail-intake-state"
```

Only an authorized run with `--apply` can advance state and start paid draft
work. A preview does neither. After verifying the path, schedule that
explicit command on the host at the intended cadence. Do not run it alongside
the old model-driven Gmail intake. See [intake recovery](../docs/operations.md#code-only-correspondence-intake)
before retrying an uncertain result.

## Code-only Chat intake

Use the approved Chat OAuth profile with space, membership, and message read
access. No Gmail scope is needed. As with Gmail, use a workspace whose only
member is the configured owner. Configure a private **Chat Message Triage
Agent** on a lightweight model with the
[single-message brief](../agents/stages/chat-message-triage.md). Give it the
same private Chat account and space scope as the intake. It only routes
messages that warrant a reply to the existing Correspondence Agent when the
owner has set `RALPH_CHAT_REPLIES=true` in both agents' native environments.
Use the [activation guide](../docs/operations.md#standard-setup-and-activation)
to verify that setting before enabling replies.

Keep the configuration in an owner-only absolute file outside Git:

```json
{
  "workspace_id": "WORKSPACE_UUID",
  "owner_user_id": "OWNER_USER_UUID",
  "worker_agent_id": "CHAT_TRIAGE_AGENT_UUID",
  "owner_email": "owner@example.invalid",
  "google_config_dir": "/absolute/private/path/gws-chat",
  "owner_chat_user": "users/123456789",
  "identity_space": "spaces/example-joined-space",
  "selected_spaces": []
}
```

Use an existing joined space or accepted DM to verify the configured Chat
user ID on every scan. An empty `selected_spaces` list means human DMs only;
entries add real owner mentions from those group spaces. Set
`"all_group_mentions": true` (setup: `google.chat_all_group_mentions`) to accept
real owner mentions from every joined group space instead. Only an `@`-mention
of the owner qualifies; `@all` and team mentions do not. Quiet spaces are
skipped using their last-active time, so a scan lists only spaces with new activity.

Set `"notify_space": "spaces/..."` (setup: `google.chat_notify_space`) to have an
`--apply` scan post one message to that space for each triage issue that needs
the owner: an owner decision, a larger-work candidate, an unclear verdict, or
triage that has not finished after 30 minutes. A message lists the issue
identifier, the reason and a link to the source message, never message text.
Each issue is announced once per reason, tracked in `notified.json` beside the
scan state. Use a space only the owner can read. Keep Chat state
separate from Gmail state.

Pause the old model-driven Chat intake and reconcile existing work before
seeding. This seed checks membership metadata and does not list messages:

```sh
python3 -m bootstrap.chat_intake --cli "$MULTICA" --profile ralph \
  --config /absolute/private/path/chat-intake.json \
  --state-dir "$HOME/.local/share/ralph-multica/chat-intake-state" --seed
```

Omit `--seed` to preview. Add `--apply` only for an authorized run or schedule;
preview starts no native work and does not advance the cursor. The scanner
leaves a one-minute settling window before the newest messages. Do not run
the old Chat Autopilot and new intake for the same scope at once.

## Normal checks and stopping

```sh
python3 -m unittest discover -s evals -p 'test_*.py'
curl --fail http://localhost:8081/healthz
curl --fail --output /dev/null http://localhost:3001
```

These are ordinary checks, not a separate 48-hour qualification program.
Authenticated workspace setup still needs a real owner login.

To stop this stack without deleting stored data:

```sh
"$MULTICA" --profile ralph daemon stop
docker compose --env-file "$HOME/.local/share/ralph-multica/stack.env" \
  -f compose/multica.yaml stop
```

Do not use `down -v`. Paperclip's server/database and former HTTPS route have
been shut down separately; these commands do not restart or manage them.
