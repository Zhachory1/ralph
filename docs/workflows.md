# Workflows

> **v4 clean slate:** The workflows below describe the previous implementation.
> The Paperclip platform is described in
> [compose/PAPERCLIP.md](../compose/PAPERCLIP.md). Native assigned-PR review
> and PR-maintenance helpers are local prelaunch implementations, not verified
> live workflows.

Each workflow: entry, exit, owners, and how it fails. Where the parts run is in [infrastructure.md](infrastructure.md).

## Native feature delivery PR1

An assigned expert advances one explicitly enrolled root. Each worker has a
flat native task with a read-back initial plan and dependency edges. The root
advances on child completion; `done` opens a dependency, not an evidence gate.
Only succeeded producer runs supply evidence. If the child is already done
while its verified producer is still running, the root yields to a bounded
native recheck without admitting the next stage.
PRD and Council-reviewed design decisions are Director-only confirmations of
the exact current native revision. Changed pins require requalification.
Council and code review each allow one correction; another adverse result
holds. The builder owns tests and is the only PR writer. Review evidence must
match the actual PR head and remote base, with independent native provenance.

PR1 ends on hold even when the evidence is green. No merge receipt is issued,
so launch-packet approval and verified SRE/maintenance handoff cannot be
admitted. The protected executor and live qualification are separate work.

## Direct PR workers (prelaunch)

The [local replacement](../compose/PAPERCLIP.md#direct-pr-workers-prelaunch)
routes Python intake directly to a reviewer or maintainer, without expert or
publisher model tasks. Each flow uses one agent task per PR. The maintainer
fixes, tests and pushes; normal PR review checks the new head. There is no
maintenance reviewer child or dependency graph. Freshness, authorization, native
receipts and human-controlled merges remain required. Controlled native review,
repair, re-review and no-loop polling passed on unmerged
[#351](https://github.com/Zhachory1/ralph/pull/351). Production routines remain
paused pending launch approval. Retain the older helpers below for saved records;
their fresh-admission CLI paths are retired.
Direct reviewers submit JSON to the trusted helper without writing a workspace
file. The owning run and pinned review result are still verified before publication.

Inactive reviewers and maintainers can resume on the same task within a bounded
budget. Once a review intent exists, recovery can only read back the exact
receipt. A base change can move an unused per-head reservation to a new
attempt only after the original task is cancelled and verified to have no live
run or send intent.

## PR maintenance (prelaunch)

Approved by [product brief #41](https://github.com/Zhachory1/docs/pull/41) and
[design #42](https://github.com/Zhachory1/docs/pull/42); no native qualification
or launch has occurred. A code-only poll checks open PRs by actual configured
author login and numeric ID, records each PR in one unassigned native ledger
issue, and starts bounded expert → writer → (material-only) independent review
steps. Clean, already-handled and pending-only checks do not start an LLM job.
See [as-built behavior and gates](../compose/PAPERCLIP.md#pr-maintenance-prelaunch).

Discovery supplies new PR references. Saved per-PR jobs continue through direct
PR reads if discovery fails, and one PR's read or dispatch failure does not stop
other jobs. If the initial snapshot metadata is malformed, the poll reports the
affected PR without reading its reviews or checks. Malformed review comments
also hold only the affected PR. Durable claims and tasks survive interrupted
polls and are reused.
`poll --active-only` advances saved active jobs without discovery or new admission.

The writer diagnoses and tests in a separate checkout, merges the actual base,
and records a prepared result. Material changes require review of the exact
attached commit/tree/base before checked push, replies and thread resolution.
The independent reviewer inspects that candidate without executing PR tests or
supplying passed-check evidence; the writer and CI retain those responsibilities.
For a first push, the helper uses the approved local candidate and fresh remote
head/base pins. GitHub cannot compare an unpublished candidate. Post-push
readback and uncertain-outcome reconciliation still require remote confirmation.
Direct maintenance records local push preparation refusals as `not_sent`.
Direct review can retire an inactive stale attempt and transfer its per-head
claim only when there is no send intent or the helper verified that no POST began.
When publication remains uncertain, the owner yields to a bounded native monitor
and reruns the helper on wake. It reads the retained intent without resending;
exhausted bounds return to the ordinary owner-hold path.
If the final PR check already sees the candidate as head, the helper only
checks for a receipt; it does not push.
One clarification and one review correction are allowed. A blocker closes write
admission, and the owning step asks one human-only native question from its own
run. The checker cannot ask it on another task's behalf. A retained held step
without a question uses the existing interaction API through its live owner.
The answer settles the old
job, never executes its text or resumes its budget. Unknown writes require
readback, not retries. A fresh expert receives the verified human decision.
No merge, rebase or force-push is permitted.

## Native assigned PR review (prelaunch)

The [approved design](https://github.com/Zhachory1/docs/pull/39) targets native
routine discovery, expert/reviewer delegation and pinned code review.
The current helpers dispatch native expert/reviewer tasks, validate the
completed result and submit one classified APPROVE/COMMENT summary through
the existing gateway. Author policy gates content access; exact head/base
and eligibility are checked again before a unique send reservation.
Discovery itself is a Python-only process. It closes its own scan on complete
or partial outcomes without waiting for downstream reviews.
Durable dispatch/review conflicts get an idempotent operator followup; transient
read errors do not start another agent.
Reviewers do not execute PR tests or repository scripts. CI owns PR test results;
existing CI evidence is optional review context, not a review admission gate.
Paperclip owns write deduplication. The publisher uses its native write receipt
and GitHub readback, not an administrative audit query, to report delivery.
Exact readback is checked against the current publisher, PR pin and reviewer
result revision even when the gateway acknowledgement was lost.
The Director replaced pending/inline reviews with one submitted summary.
Routine wiring remains paused and unqualified; see the
[current status](../compose/PAPERCLIP.md#assigned-pr-reviews-prelaunch).
Do not enable rendered requests without launch approval or treat passing
fixtures as live delivery. Uncertain sends retain their native intents rather
than retrying blindly.
The sections below retain the historical Hermes flows.

![Ralph System: intake, plan, work, review, deliver](diagrams/system-flow.svg)

## Feature: PRD → design → plan → build

**Entry:** a request to the orchestrator (WebUI, Chat, or a card on `ralph`). **Exit:** merged code PRs. **Owners:** orchestrator (classifies, opens/closes the tracker item, hands off), feature-workflow (mode, the whole PRD/design/plan/build graph), author (documents), reviewer (agent review), builder (code), owner (approval gates).

```mermaid
sequenceDiagram
    actor Owner
    participant O as Orchestrator
    participant FW as feature-workflow
    participant A as Author
    participant N as Notifier
    participant B as Builder
    O->>O: classify, open work_id in the tracker
    O->>FW: one card: the request, work_id
    FW->>FW: pick mode (lite/default/deep)
    FW->>A: PRD card (skipped in lite mode)
    A->>Owner: PRD-only PR in docs repo, card blocked
    Owner-->>N: comments + dd-changes, or merge
    N->>A: changes: feedback on card, resume same author
    N->>FW: merge: completes "Approve PRD" gate
    FW->>A: design card
    A->>Owner: design-only PR, card blocked
    Owner-->>N: merge
    N->>FW: completes "Approve design" gate
    FW->>A: plan card
    A->>Owner: implementation-plan PR, card blocked
    Owner-->>N: merge
    N->>FW: completes "Approve plan" gate
    FW->>B: decompose: one build card per planned PR, as written
    FW->>O: one card: work_id, outcome, summary (when done, or when it needs a human)
    O->>O: outcome done: close work_id, Chat reply; otherwise Feedback + a blocked Decide card (unblock resumes, archive drops)
```

- The author grounds the PRD in current code, tools and decisions first. PRD, design and implementation plan are separate pull requests.
- The plan lists each PR: goal, design section, `<planned_files>`, dependencies, size under 400 lines, test plan, and the build order. Decompose copies it onto build cards without re-splitting.
- `Approve PRD:`, `Approve design:` and `Approve plan:` cards have no assignee. They open only when the owner **merges** the document PR; an agent review or an open approval does not.
- The notifier enumerates active boards for approval gates, alerts and the daily digest. It keeps separate sent-once state per board; if enumeration fails, it uses a cached board list or skips the whole pass rather than guessing.
- `dd-changes` on a document PR returns it to the same author with the feedback; the label is removed once acted on.
- Before planning or writing, agents search the knowledge index for prior PRDs, designs, decisions and memories, and cite what they used (see [Knowledge](#knowledge-search-and-memories)).
- feature-workflow picks its own mode from the request -- the orchestrator only classifies that this is a feature at all, it never decides how many gates that feature runs.
- The orchestrator never watches feature-workflow's inner graph. feature-workflow's reporting card has no parents, so a failed or blocked run can still report; the orchestrator closes the tracker item only on `outcome: done`, and otherwise sets it to `Feedback` and blocks for the owner.

**Failure modes:**
- *A gate card is parked in Hermes `triage`* after a repeated block: the notifier releases it (only cards parked for that reason).
- *Handoff interrupted:* the next poll redoes it.
- *Hermes `active_pr` guard:* the notifier unassigns and reassigns the author so the guard lifts.
- *An old review on a previous commit:* never counts as a decision.
- *feature-workflow's reporting card never arrives:* feature-workflow itself crashed before reporting. Its sub-graph is still visible on the board, and its own handoff card shows the failure, the same as any other stalled card.

## PR review

**Entry:** a PR in an allowlisted repo assigned to the review account. **Exit:** one review posted per head commit. **Owners:** `discover-reviews` (discovery, handoff), review-workflow (staging, mode, the lens and synthesis graph), lenses, review-synthesis, `publish-review` (the GitHub write).

```mermaid
sequenceDiagram
    participant G as GitHub
    participant DR as discover-reviews
    participant RW as review-workflow
    participant H as Hermes board (lenses)
    participant PR as publish-review
    G->>DR: assigned open PRs
    DR->>DR: skip heads already reviewed or on the board
    DR->>RW: one card: repo, pr, shas, checkout, work-root
    RW->>RW: stage evidence, pick mode (lite/default/deep)
    RW->>H: lens cards + synthesis card
    H->>H: lenses run, then synthesis
    PR->>G: publish the synthesis verdict at that head
```

- New review graphs are created and published on `lenses`. Older graphs stay on the legacy `queues` board; drain and publish them before cutting over. No cards move between boards.
- One review per head SHA, no round cap; one review graph per PR at a time.
- The per-pass cap (10) counts only new handoffs. Published or finally refused cards are recorded and not re-checked.
- review-workflow picks its own mode from the diff -- `discover-reviews` only discovers and hands off, it never decides how deep a review goes.
- Lenses and synthesis read only the staged evidence (`/workspaces/review-work`, read-only).
- No tracker item: review runs in the hundreds, and each already has its own visible record, the PR itself.

**Failure modes:**
- *Discovery misses a just-opened PR:* GitHub search lag. The next pass finds it; `run-review-loop --once` forces one.
- *Card fails on a restart:* each card has 3 attempts.
- *review-workflow's own handoff card fails or is dropped:* `discover-reviews`'s own idempotency key (`<op_id>-intake`) makes re-sending it on the next pass a no-op if it already landed, a real retry if it did not.

## PR maintenance

**Entry:** feedback on a PR authored by `RALPH_MAINTAIN_LOGIN`. **Exit:** pushed fix with threads resolved, or a hold for the owner. **Owner:** maintainer.

- New maintenance cards are created on `maintain`; older rounds remain on `queues` and are not moved. Drain old rounds before cutting over.
- Feedback is a `CHANGES_REQUESTED` review, an unresolved thread (human or bot), or a failing check at the current head. A COMMENTED summary alone is not feedback.
- One round per PR at a time. The maintainer pushes, replies in and resolves each thread it fixed, and posts one summary only if it pushed.
- **Circuit breaker:** after 3 rounds with the same review feedback and only CI changing, the next round is held (blocked) and one Chat alert goes out.

**Failure modes:**
- *CI it cannot see:* builder and maintainer have a Buildkite token where configured.
- *Agent-instruction files:* edits are allowed only where `RALPH_ALLOW_AGENT_FILE_EDITS=1`.

## Chat loop

**Entry:** a message in an allowed Chat space. **Exit:** an acknowledgement and a final reply in the same thread, or one reply. **Owners:** the `chat-sender` sidecar (intake producer, then the reply loop), chat-maintainer, orchestrator, `tracker-sync` (the step between the acknowledgement and the reply: records the item before the acknowledgement, settles pending or closed items once per scan before any reply goes out).

```mermaid
sequenceDiagram
    actor User
    participant P as chat-sender: producer (60 s)
    participant CM as chat-maintainer
    participant O as orchestrator
    participant R as chat-sender: reply loop (60 s)
    User->>P: message
    P->>CM: staged thread evidence, intake card
    alt accepted
        CM->>R: route + ack text
        R->>User: acknowledgement
        CM->>O: request card
        O->>CM: final card with results
        CM->>R: send text
        R->>User: final reply (split if over 4,000 chars)
    else cannot do / needs clarification
        CM->>R: reply text
        R->>User: reply
    end
```

- Chat intake goes on `intake`, while routed work stays on `ralph`; the board distinguishes the acknowledgement from the final reply. Email intake also goes on `intake`. Intake cards created before the move stay on the legacy `queues` board and are still answered there.
- The destination always comes from the staged intake, never from model text. Ralph's own messages carry a `client-ralph-*` id and are skipped at intake.
- Both halves run as one compose service (`chat-sender`, `COMPOSE_PROFILES=chat`), the Chat token in its own volume the agent's container never mounts (dd-chat.md Sec4.1, D5). Before the owner's cutover (`docs/operations.md`), the overlay `chat_inbox.py` cron job and the host LaunchAgent `chat-reply` do the same two jobs instead.
- Builder card workers can call `list_spaces` through a fixed read-only sidecar command to resolve space IDs; they cannot read messages or send Chat through this tool. A missing sidecar or token returns an error, not an empty list.

**Failure mode:** *no reply arrives.* Check `docker logs <instance>-chat-sender-1` for refusals (or, before the cutover, the LaunchAgent log `~/Library/Logs/ralph-chat-reply-<instance>.err.log`).

## Daily Chat digest

The overlay job `work-chat-digest` (Hermes cron, weekdays 08:30 New York) summarizes Chat and posts to the webhook, split into several messages if long. State prevents a second send the same day.

## Sandbox cleanup

`bootstrap/cleanup-sandboxes`, run by review-loop at most hourly:
- Deletes a card checkout (`workspace/t_<id>`) once its card is done or archived and it has been idle an hour.
- Deletes other workspace folders idle a day, only when the profile has no card in flight.
- Deletes WebUI chat uploads (`.webui-attachments/<session>`) idle a week.
- Clears package caches when a profile's sandbox home passes 5 GB.
- If any board cannot be read, it deletes nothing.

`bootstrap/reap-sandboxes`, also run by review-loop at most hourly, removes sandbox *containers* that Hermes left behind (`container_persistent: false` does not always remove them at volume). A container is removed only if it belongs to this instance (its `/workspace` mount is under `RALPH_SANDBOX_ROOT`), every process in it is `docker-init` or `sleep`, and it has been idle for the grace period. Any read failure keeps the container. A removal that fails is reported and makes the pass fail, so the next poll retries it.

## Knowledge: search and memories

**Entry:** any card or WebUI chat on a profile with the knowledge tools. **Exit:** an answer that cites documents, and maybe one memory note. **Owners:** the knowledge service, `refresh-knowledge`, every searching profile.

- **Search:** `query` with typed searches (`lex` keywords, `vec` meaning) and `rerank: false` over `docs` and `ralph`, about a second; `get` / `multi_get` read a hit in full. Re-ranking is the exception (minutes on CPU). A plain-text `query` is never used: it runs query expansion.
- **Write:** at completion, a lasting finding becomes one file, `memory/<kind>/<date>-<slug>-<card>.md`, written with a single `gh api -X PUT contents` on the docs repo's default branch. With `RALPH_DOCS_PUBLIC=1`, a note that would name people, employers, spaces, private repositories, message content or secrets is not written; the completion says why.
- **Refresh:** review-loop runs `refresh-knowledge` at most hourly. It fast-forwards the checkout, runs `qmd update` and `qmd embed`, and writes `status.json`. A new memory is searchable within the hour.

**Failure modes:**
- *Fetch, update or embed fails:* the previous index keeps answering; `status.json` records the error, and the next hour retries.
- *The docs repo requires PRs on its default branch:* the memory write gets 409 and the card blocks with the reason.
- *Service off or down:* profiles fall back to reading the docs repo through `gh`.

## Librarian

**Entry:** a card the review loop creates once a week on `intake`, assigned to `ralph-librarian`. **Exit:** a pull request on the docs repo reporting one pass, or a card completed with nothing to report. **Owners:** the weekly-card block in `run-review-loop`, `ralph-librarian`.

- One pass, from a fresh checkout that is truth for every decision; the knowledge index only proposes candidates, because it can run up to an hour behind.
- Promotes a document from `in review` to `approved` once its newest `prs:` entry has merged and none is still open (`draft` is never promoted). Fills the memory front matter it can derive (`kind` from the folder, `date` and `source` from the file name or first commit, `profile` from that commit's author when it maps to a `ralph-*` profile) and nothing else; what it cannot derive goes in the pull request body. Merges duplicate notes and marks superseded ones, only when a pair passes three gates (same `kind`, a shared concrete anchor, one sentence true of both with no "and"), at most five of each per run. Archives a `projects/` folder only when every document in it is `approved` or `superseded` and every issue those documents name is closed (a folder whose documents name no issue is never archived, and is listed in the pull request body instead). Rewrites path links to anything moved, and regenerates folder indexes, leaving the repository's root `README.md` and any `README.md` that carries an `id` or `status` alone.
- One commit per requirement group, then one pull request — or none, if the pass changed nothing.

**Failure modes:**
- *Two runs would overlap:* an open pull request with a `librarian/` head, or a librarian card that is neither done nor archived, skips the weekly card; the run checks the pull request again for itself. A guard that cannot be read skips the poll and the next one retries. The card's per-week idempotency key stops a repeat poll creating a second card, but it is not an atomic lock, so two loops polling in the same instant can rarely both create one; the run's own pull-request check (step 1) is the second line.
- *A cap bites:* merged pairs, supersede marks, or changed lines. The run stops between steps, never inside one, lists what it deferred in the pull request body, and next week's run picks it up.
- *Nothing to change:* an empty diff opens no pull request; the card completes saying so.
