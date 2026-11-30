# Operations and onboarding

> **v4 clean slate:** Use [compose/PAPERCLIP.md](../compose/PAPERCLIP.md) for
> the current platform setup and recovery. The procedures below describe the
> previous implementation.

## Native feature delivery PR1

Local implementation only; do not point live routines at it. After separate
setup authorization, use one enrolled root and a private copy of
[`feature-delivery.example.json`](../compose/feature-delivery.example.json).
Verify the Director can view the root, each role can read its pinned evidence,
and each actor is restricted to its own task and repository permissions.
Pin the enrolled root's `goal` document revision in the private configuration.

- The owning expert invokes `python3 -m bootstrap.paperclip_feature advance
  --config <private-config>` on the root or on native child, approval or
  `issue_monitor_due` wakes.
  `waiting_for_child` leaves the root for the Paperclip child-completion wake;
  `waiting_for_result` means the child is done but its verified producer is
  still running. Leave the root `in_progress` and yield to the saved native
  monitor. It rechecks at one-minute intervals, at most three times per root
  and within fifteen minutes of scheduling the wait. A held or exhausted
  recheck needs operator review; do not reset the count or replace a monitor.
  `in_review` means the adapter saved and bound the exact confirmation.
- The assigned worker invokes the same module with `begin` before work, and
  `record` with the result JSON on stdin before completing its own task. Read
  document inputs by exact revision. The root must remain `in_progress` under
  the configured expert, but does not need an active expert checkout while the
  child runs. A cancelled dependency, held root or stale pin is a hold, not
  permission to rewrite plans, edges, or human decisions. Do not retry a refused
  transition with a different actor.
- Recover an ambiguous create by replaying the same root invocation and key.
  On `hold`, preserve all evidence and record the owning native blocker; do
  not promote a replacement writer. The adapter starts no external polling
  chain and does not change existing monitor bounds. No command can merge or
  launch; approval alone does not replace a verified merge receipt.

The [direct PR workers](../compose/PAPERCLIP.md#direct-pr-workers-prelaunch)
passed controlled native qualification, not a production cutover. Their renderers are
offline-only; install profiles and change native routing only with setup
authorization. Keep legacy tasks and write intents intact. If a new process
checker can list GitHub tools but calls fail, check both its tool-profile binding
and the connection's installed targets. Do not retry by borrowing an operator
identity or adding permissions.
Direct maintenance uses only its original maintainer task for preparation and
checked publication. Normal PR review handles eligible new heads separately;
there is no maintenance-specific reviewer or dependency list to manage.
Use `poll --target owner/repo#number` to constrain an operator run to one PR,
including saved maintenance jobs. Without it, normal intake retains its full
configured author/repository scope. Legacy fresh discovery/delegation and fresh
maintenance polling are retired; use their recovery-only commands for saved
records and never reset an uncertain write to make a new send.
If a poll reports that an owner needs operator recovery, inspect the original
task and retained ledger records. For a saved review intent, use `begin` in an
authorized owning run to check for verified `not_sent` evidence or read back the
exact receipt; do not clear the send claim or retry the POST. Open-PR discovery
does not find closed PRs: use direct review
`poll --target owner/repo#number` from the authorized checker to reconcile a
saved intent on a closed PR. If a reviewer still asks for a result path, check
that the installed helper and generated profile are from the same revision.
Use the quoted stdin command returned by `begin`, even if an older saved plan
mentions a file. Do not edit the saved plan or re-enable file edits.

For native assigned-PR reviews, `routine` only prints process-checker configuration,
paused routine and disabled trigger requests. Use a dedicated checker identity,
not a shared CTO. Pause and finish old requests before changing that identity;
retain the ledger and send documents. The other helper actions require a real
owning Paperclip run;
they are not manual operator substitutes for the normal expert/reviewer path.
Do not apply or enable requests before native qualification and launch approval.
For an uncertain send, keep its native intent and reconcile GitHub state; never
force another POST by deleting the ledger or changing its key. Pausing the
routine stops future intake, not accepted writes from active tasks.
Resume publication with normal `publish` and the original native operation key.
Paperclip deduplicates the write; the helper confirms GitHub readback using its
native receipt, without requiring administrative audit permissions.
If review history is not qualified, `publish` can reconcile an exact readback
but cannot reserve or replay a write. If it returns `submitted_stale`, the
linked review exists but does not complete the current task.
Do not run PR tests as a reviewer or require test-command evidence to record a
review. Authors and CI own execution; reviewers may read existing CI results.
See [current status](../compose/PAPERCLIP.md#assigned-pr-reviews-prelaunch).
The procedures below remain historical.

The PR-maintenance renderer is offline-only. Do not apply its paused routine or
enable its disabled trigger: #339 is open and native qualification, setup and
launch remain paused. Configured author login/account ID must identify the
actual PR author; publisher identity is separate. Use only the owning native
run and managed GitHub launcher for non-rendering actions. On an unknown
effect, preserve its intent and reconcile with readback; do not reset or resend.
For a structured `waiting` result, the owning actor yields this execution with
monitor continuation, then reruns `finish` on wake. The monitor allows three
checks within the original fifteen-minute timeout. Exhaustion or inability to
schedule requires the ordinary owner hold; do not replace an unrelated monitor
or migrate existing human-held tasks.
An unpublished candidate needs no pre-push GitHub comparison: the helper checks
its local Git evidence and current PR pins, then confirms publication by readback.
If the final check already sees the candidate, missing readback does not trigger a push.
Local preparation refusals (including an existing executable pre-push hook)
and a verified rejection by the managed hook prove no update was sent.
Without that proof, preserve the unknown outcome for readback; do not resend.
If an older held step has no question, resume its owning actor only to submit the
helper's rendered request through Paperclip's interaction API. This does not admit
fixes or publication. The owning actor leaves the pending question in `in_review`.
If card creation succeeds before that transition, use the existing card and the
native completion/API path; do not recreate it or overwrite a newer human hold.
The checker cannot create or answer that human-only question on the owner's behalf.
On a partial poll, inspect its individual jobs and errors: other PRs may have
advanced. Discovery errors do not discard saved requests. Keep their ledger
claims and task identities so the next poll can resume without duplicates.
Use `poll --active-only` in the owning native run to advance accepted jobs without new intake.
Pausing future intake does not quiesce admitted jobs. See
[PR maintenance status and boundaries](../compose/PAPERCLIP.md#pr-maintenance-prelaunch).

How to stand Ralph up, change it safely, and recover it. Components are described in [infrastructure.md](infrastructure.md) and flows in [workflows.md](workflows.md).

## A new instance from zero

1. `cd compose && cp .env.example .env.<name>`. Set `RALPH_INSTANCE`, ports, `RALPH_WORKSPACES`, an absolute `RALPH_SANDBOX_ROOT`, the GitHub tokens and logins, and the model provider.
2. `../bootstrap/secrets --env .env.<name>` fills generated secrets into that file.
3. `RALPH_ENV_FILE=.env.<name> docker compose --env-file .env.<name> up -d`. This runs `init` (profiles, boards, configs), then the services.
4. Sign in to the model provider if it uses a browser flow, from the repository root: `RALPH_ENV_FILE=.env.<name> ./bootstrap/login`.
5. Allowlist repositories (`RALPH_REVIEW_ALLOW`, `RALPH_MAINTAIN_ALLOW`) and the docs repo (`RALPH_DOCS_REPO`). Keep `COMPOSE_PROFILES=knowledge` for local search; the first `init` downloads ~1 GB of models and indexes the docs repo.
6. Check, from `compose/`: `RALPH_ENV_FILE=.env.<name> docker compose --env-file .env.<name> ps`, then a dispatched card that runs `gh api user` from the terminal, then `../bootstrap/knowledge-status <instance>`.

## Changing things safely

- **Profile or install change:** merge, then re-run `init` for every instance. Verify a SOUL or config hash against `main` ([infrastructure.md](infrastructure.md#is-what-is-live-what-is-on-main)). Setting `container_persistent: false` affects new sessions; containers started under the old persistent setting remain until separately removed when idle. Workspace files remain in the host-mounted `/workspace`; files and caches under `/root` do not survive session cleanup.
- **Pinned third-party skills:** `init` alone mounts `skills/` writable to install the commits in `skills/third-party.yaml` into gitignored checkout paths. Hermes and Chat keep read-only mounts. A fetch failure warns but does not stop `init`; run `bootstrap/install-third-party-skills --check` from the repository root, then re-run `init` when the upstream is reachable.
- **New profile:** only for a new permission, resource or lifecycle boundary. Add `profiles/<name>/{SOUL.md,config.yaml}`; decide its toolsets and whether it may use the boards; add it to the README table.
- **New credential:** put it in the instance `.env`, write it into only the profiles that need it in `bootstrap/install`, and forward it by name. Never pass it on a command line. Record a decision under `docs/decisions/` if it widens access.
- **New scheduled job:** a private job goes in the overlay with a `job.env`; a one-off can be created from the WebUI Crons panel.

## Pause, stop, resume

| Situation | Command |
|---|---|
| Halt new work, keep in-flight | `docker exec <instance>-hermes-1 hermes pause --reason "..."` (stops Kanban and cron dispatch) |
| Resume | `docker exec <instance>-hermes-1 hermes resume` |
| An agent is doing damage | `./bootstrap/stop` (pause, kill workers, revoke credentials, draft open agent PRs). Rehearse with `--drill`. |

## Recovering stuck cards

List what is stuck and why. Use the card's actual board: `ralph` for feature work, `intake` for Chat, email and the librarian, `queues` for older cards, `lenses` for new reviews, or `maintain` for new maintenance:

```bash
docker exec -u hermes <instance>-hermes-1 hermes kanban boards list
docker exec -u hermes <instance>-hermes-1 hermes kanban --board <board> list --status blocked --json
docker exec -u hermes <instance>-hermes-1 hermes kanban --board <board> show <id> --json   # read the last blocked / gave_up event
```

| Reason | Action |
|---|---|
| `stale_lock` / `gave_up` after a restart | `unblock <id>`, then `assign <id> <profile>` |
| A human decision is needed (policy, approval) | Decide, comment the decision on the card, then unblock it or archive it |
| Card in `triage` | The notifier releases parked doc gates. For others, release with care (see Hermes `specify_triage_task`); do not use `kanban specify`, which rewrites the card with a model. |
| `respawn_guarded: active_pr` | `assign <id> none`, then `assign <id> <owner>` |
| The PR moved on or merged | `archive <id>`; the next pass rebuilds from the current head |
| Blocked with a `tracker-record` reason | See [Tracker sync](#tracker-sync-chat-requests-and-the-work-tracker) below |

## Reading logs

| What | Where |
|---|---|
| Review discovery, publish, maintenance, cleanup | `docker logs <instance>-review-loop-1` |
| Approvals, gate alerts, digest | `docker logs <instance>-notifier-1` |
| Chat sidecar (producer + reply loop) | `docker logs <instance>-chat-sender-1` (before the cutover below: `~/Library/Logs/ralph-chat-reply-<instance>.{log,err.log}`) |
| A card's run | `docker exec -u hermes <instance>-hermes-1 hermes kanban --board <board> show <id> --json` |
| Disk | `colima ssh -- df -h /` and `du -sh compose/workspaces*/sandboxes` |
| Knowledge index | `bootstrap/knowledge-status <instance>` (the `RALPH_INSTANCE`, e.g. `ralph-personal`): collections, counts, models, last refresh (`status.json`) |

## Notifier board state

`run-notifier` enumerates active boards on every pass, including `default` and any test board that is not archived. It caches the last valid board list at `/var/lib/ralph/notifier-boards.json`. A failed read uses that cache; with no valid list, it skips the whole pass and retries later. Alerts use `notifier-state-<board>.json`; digests use `digest-sent-<board>`, both in the notifier-state volume.

On the first cutover run, the notifier preserves older sent-once history: the old `queues` state and digest are misleadingly suffixed `-ralph`, while `ralph` uses bare filenames. It stages the old `queues` files first, then moves the bare files to their per-board names under a lock. The `.notifier-board-migration/ready.json` and `done` markers let a restart finish an interrupted migration. If a target already exists, a marker is invalid, or an old bare file reappears after completion, the notifier logs `board state unavailable` and skips approvals, alerts and digests. Stop the notifier and inspect its state volume before attempting recovery; do not delete or overwrite the files to make the error disappear.

## Builder Chat space listing

After the `chat-sender` sidecar is running with its token, re-run `init` to grant builder card workers the read-only `list_spaces` MCP tool. It returns bounded space IDs, display names and types; neither Chat credentials nor message content reach the worker. If the sidecar is stopped or has no token, the tool reports an error. The private digest job has its own credential path and does not enable this tool by itself.

## Chat sidecar cutover (owner-only)

Not this card's job -- not any build card's job. None of these is a pull request, and nothing schedules them; do them by hand, in order, once chat PR 8 has merged.

1. **Start the sidecar first (`docker compose --profile chat up -d chat-sender`).** The token copy in step 3 `docker exec`s into this container, so it has to be running. With no token it is idle: it reads nothing, sends nothing and alerts nothing, and says so once in `docker logs <instance>-chat-sender-1`.
2. **Stop the private overlay's `chat_inbox.py` intake cron job.** The sidecar's producer replaces it; two producers would stage the same messages twice. Intake is paused from here until step 3 lands.
3. **Copy today's Chat token into the sidecar's volume (D8).** Not a browser step, not a second OAuth grant: `bootstrap/chat-creds-copy --instance-env .env.<name>` re-encrypts the token you already have (`~/.config/gws-cli/chat_token.json.enc`) for the `chat-sender` container's own pinned identity and writes it into that container's `chat-creds` volume over `docker exec`/`docker cp`. Your host token is untouched; a second copy now exists that can post as you until you revoke the grant in your Google account. Within one interval the sidecar starts.
4. **Check that the sidecar sends, then retire the LaunchAgent.** Send yourself a message in a pilot space, confirm `docker logs <instance>-chat-sender-1` shows the scan picking it up and a reply posted in that thread, and only then unload the host `chat-reply` LaunchAgent. Until then both run; the markers live in the shared `chat-inbox` directory and every part is sent with a fixed id, so the Chat API drops a repeat. **Rollback:** the reverse, in reverse order.
5. **Bring skipped threads back, when you want them (no deadline).** `bootstrap/chat-producer`'s cutover guard prints `guarded <op> <thread>` and stages nothing for a thread Ralph already answered under the overlay's own operation ids; `--allow-unseen-history` lifts it at the cost of at most one duplicate acknowledgement per thread.
6. **Set the send switch.** `CHAT_SEND` (`compose/.env.example`) defaults **on**, so replies keep going out after the cutover. Set it to `0`/`off` as a stop button and recreate the sidecar to apply it (`docker compose --profile chat up -d chat-sender`): the container reads it when it is created, so editing `.env` alone changes nothing in a running one. The host LaunchAgent, by contrast, re-reads its instance file every scan. See `docs/workflows.md`'s Chat loop.
7. **Run one threaded reply in a space of your own before the first real send.** The code asks the Chat API for `REPLY_MESSAGE_OR_FAIL`, not for proof that a thread id captured minutes earlier is still the right one; the token holds no delete scope.
8. **Pick the pilot spaces (`CHAT_ROUTE_SPACES`) knowing Ralph reads every human message in them.** Every one is an operation, an intake card and one model run.

## Knowledge index

| Situation | Action |
|---|---|
| `status.json` says `ok: false` | Read `error`. The previous index still answers. A fetch failure is usually the token or the network; the next hourly refresh retries. Force one: `docker exec -e GH_TOKEN <instance>-knowledge-1 /ralph/bootstrap/refresh-knowledge`. |
| New text is found by keywords but not by meaning | Embedding failed or is pending: `docker exec <instance>-knowledge-1 qmd embed`. |
| Index corrupt or models changed | Rebuild from the checkout: `docker exec <instance>-knowledge-1 sh -c 'rm -f "$INDEX_PATH"'`, then re-run `init`. |
| Container restarting | `docker inspect <instance>-knowledge-1 -f '{{.State.OOMKilled}}'`; a re-ranked query needs more than 2 GB. |
| A memory write is rejected (409) | The docs repo's default branch requires pull requests; memories are written directly by design. Allow the write or turn the rule off. |
| Turn it off | Remove `knowledge` from `COMPOSE_PROFILES`, stop the container, re-run `init`: the MCP block and index step go away. |

## Librarian

| Situation | Action |
|---|---|
| Force a run now | Clear the stamp inside the review-loop container, then poll once: `docker exec <instance>-review-loop-1 rm -f /workspaces/review-work/.librarian-stamp`, then `docker exec <instance>-review-loop-1 /ralph/bootstrap/run-review-loop --once`. `/workspaces/review-work` is the container path; on the host the same folder is under `RALPH_WORKSPACES` (`compose/workspaces/review-work` by default), so removing the file there also works. `--once` alone does nothing while the stamp is under seven days old. Needs `RALPH_DOCS_REPO` set, no open pull request with a `librarian/` head, and no `ralph-librarian` card in any state other than done or archived (that includes ready, running, blocked, triage and review). Each card carries a per-ISO-week idempotency key, so if a librarian card already exists this week, even a finished one, the poll normally returns it and starts nothing. To run again in the same week, archive that card first, but only if it is done. Never archive a ready, running, blocked, triage or review card: the guard stops waiting on an archived card, so a second run could start while the first is still working. Let an active card finish first. Then: `docker exec <instance>-hermes-1 hermes kanban --board intake archive <card-id>` (`--board queues` for a card made before the move to `intake`). |
| A librarian pull request or card is open | Blocks the next weekly card. `run-review-loop` skips creation while a `librarian/*` head is open (it reads every open pull request) or a `ralph-librarian` card is neither done nor archived, and the run checks the pull request again for itself. If either check cannot be read, it skips that poll and retries on the next. Each card carries a per-week idempotency key, which stops a repeat poll creating a second card. It is not an atomic lock: Hermes checks the key and then creates the card as two steps, so two loops polling in the same instant can in rare cases both create one. If you see two librarian cards, archive the one that is not running and let the other finish. Every blocker has to clear: merge or close the open librarian pull request, and let any librarian card that is neither done nor archived finish (archive only a done card; archiving an active one lifts the guard and can start a second run). One cleared with the other still open does not let the next card through. |
| After the profile and `install` changes merge | Re-run `init` on every instance once the image is pulled, so `ralph-librarian` exists there. No build pull request or card does this; it is an owner-only step. |

## Tracker sync (chat requests and the work tracker)

`bootstrap/tracker-sync` (called by `chat-reply`, never scheduled on its own) records
a chat request in the work tracker before its acknowledgement goes out, and settles
pending and closed items once per scan, after every reply for that scan is already
sent. With no key file it prints "tracker not configured" and exits 0: the
requester-facing path runs unchanged, and nothing below applies.

- **Key file:** `RALPH_TRACKER_CREDS`, in the `tracker-creds` volume, mode `0600` --
  the base URL, the account's per-user API key, the project identifier, and the
  thread-key custom field id.
- **The `tracker-sync` container:** the `chat-sender` sidecar calls it with
  `docker exec` into `<instance>-tracker-sync-1`, which exists only when
  `COMPOSE_PROFILES` includes `tracker`. Until you start it, a failed `docker exec`
  ("no such container", "is not running") is treated as the tracker not being
  configured: `--record` and `--settle` are skipped and the acknowledgement goes out
  as it does today. `docker logs <instance>-chat-sender-1` says so on each skipped
  `--record`. After you create the key file, start the container
  (`docker compose --profile tracker up -d tracker-sync`) or nothing is recorded.
- **One-time setup, by hand, on the tracker instance (not an API call):** create
  Ralph's own account with access to the project, generate its per-user API key,
  create the thread-key custom field, and create (or map onto stock statuses)
  `Waiting on requester` and `Duplicate`.
- **`.alerted-tracker-record`** (in `<chat-inbox>/<operation>/`): a `--record`
  failure repeated five scans in a row and blocked that operation's intake card.
  The acknowledgement never went out.
- **`.alerted-tracker-settle`** (in `<chat-inbox>/<operation>/`): a `--settle` pass
  failed for that operation. No card is blocked -- by the time `--settle` runs, the
  reply it is settling is already sent -- so this is alert-only, and
  `notifier/poller.py` is the backstop if the alert itself is missed.
- **Clearing a card blocked with a `tracker-record` reason:** fix the tracker, or
  rename the `RALPH_TRACKER_CREDS` key file to make `tracker-sync` inert again;
  delete `.alerted-tracker-record` and `.tracker-record-failures` from
  `<chat-inbox>/<operation>/`; then unblock the intake card. Nothing here is urgent:
  the request is already an orchestrator card, so what is missing is the
  acknowledgement, not the work.

## Glossary

| Term | Meaning |
|---|---|
| **Card** | A Kanban task assigned to one profile, with a completion condition. |
| **Board** | `ralph` for feature work; `intake` for Chat/email intake and the librarian; `queues` for older cards (legacy, no new cards); `lenses` for new review graphs; `maintain` for new PR maintenance rounds. Existing cards are never moved. |
| **Gate** | A blocked card waiting on the owner. A doc gate opens on merge or `dd-changes`; an `Approve PRD:` / `Approve design:` / `Approve plan:` card opens only on merge. |
| **Lens** | One review perspective (generalist, reliability, MVP, security); review-synthesis combines them. |
| **Round** | One maintenance pass on a PR's current feedback. |
| **operation_id** | The stable id tying a review, maintenance round or chat request to its cards. |
| **Overlay** | The private checkout holding work-specific skills and jobs. |
| **Sandbox** | The per-profile Docker container every agent command runs in. |
| **Knowledge** | The per-instance QMD index over the docs repo and Ralph's `docs/`, searched through MCP. |
| **Memory** | A note an agent wrote under `memory/` in the docs repo: a decision, root cause, convention, rejected approach or report. |
| **Repo cache** | Full clones under `/workspaces/repo-cache`, refreshed by review discovery and borrowed by checkouts. |
