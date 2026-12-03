# Multica Workflow Implementation and Verification Plan

**Goal:** prove assigned-PR review, open-PR maintenance, feature delivery, and
correspondence in that order, using real outcomes and bounded automation.

**Architecture:** use native Multica Autopilots for discovery, existing agents for
work, one canonical issue for tracked work, and bounded Issue Wakeups for waits.
GitHub, Gmail, and Chat remain the authorities for external state and delivery.

**Tech stack:** Multica/CLI 0.14.0, OpenCode 2.3.2, GitHub CLI, Google Workspace CLI
0.22.5, and the existing Python standard-library bootstrap/tests.

**Status:** implementation underway; recurrence disabled.
**Owner:** repository/workspace owner.
**Branch:** `feat/multica-migration-plan`.

**Implementation update:** after the manual report-only pilot, the owner chose
code-only PR discovery to avoid model charges for polling. The assigned-review
and maintenance Autopilot proposals below are superseded; follow
[current workflows](../workflows.md) and [setup](../../compose/MULTICA.md).
Code-only maintenance intake is being added for the existing native maintainer;
live repairs and correspondence remain separate, unfinished verification slices.

## 1. Order and completion rule

1. Discover and review PRs requesting the owner's review.
2. Maintain the owner's open PRs with failing CI, conflicts, or actionable feedback.
3. Prove the feature workflow and its rework/human-decision paths.
4. Finish correspondence intake, replies, and delegated-work follow-ups.

Finish one slice before starting the next, unless the owner changes priority.
These are the functional verifications now requested, not a separate runtime
certification, framework comparison, or mandatory 48-hour observation program.

**Primary outcome:** each required journey reaches its correct external result
and native task state without manual task Retry, duplicate work, or fabricated
completion. Expected human OAuth/product/design/merge decisions are legitimate
steps, not manual recovery failures.

**Guardrails:** no unauthorized repository/message writes, duplicate deliveries,
discarded work, automatic merges, secret exposure, or unbounded retries/spending.
A green process, stored agent, or passing fixture does not prove a workflow.

## 2. Observed baseline

Read-only Multica configuration inspection on December 2 established:

| Area | Present | Not yet proved or configured |
| --- | --- | --- |
| Platform | Local stack, owner login, online OpenCode runtime, 18 agents. | Agent execution and external-write authority are not established by setup alone. |
| Review | PR Review Agent, `pr-review`, interface-review skills and dependencies. | No discovery schedule; no assigned-PR journey verified. The agent defaults to report-only. |
| Maintenance | PR Maintainer with CI/comment/conflict repair instructions and skills. | No maintenance schedule or real repair journey verified. |
| Features | Ralph project and five work stages with next/back transitions. | No real feature cycle verified. Dedicated Writer/PR agents are not the current stage handlers. |
| Correspondence | Google OAuth succeeded; Gmail and Chat metadata access and owner identity verified. | `reply soon` label missing; intake disabled; no reply or delegation journey verified. |

Current feature handlers are Product Owner → CTO → Software Engineer →
Code Reviewer → DevOps Engineer. New specialists exist separately.
There are **zero Autopilots**. No account identifiers, credentials, private
preferences, or correspondence contents belong in this public plan.
GitHub CLI access from the native agents and the refresh of Multica's linked-PR
facts have not been verified; neither follows from owner login or a stored link.

## 3. Choices before live execution

Resolve these once for the relevant slice, not through per-comment approvals:

| Input | Required choice |
| --- | --- |
| GitHub identity | Human login whose review requests matter; approved author logins for "my PRs"; review/push identity if different. |
| Repository scope | Approved repositories/organizations, draft policy, and controlled test PRs. Reuse existing approved scope where available. |
| External writes | Whether the bounded run may publish reviews, push repair branches, reply/resolve threads, or send controlled test messages. |
| Cost and retries | An explicit execution allowance and attempt limit before paid runs; the actual provider/account enforcement path. No invented per-agent or monthly caps. |
| Test evidence | Where to retain source keys, reviewed heads, receipts, and result links without exporting private material. |

Run identity/access checks through the intended native agent execution context.
The operator's successful `gh` command is not proof that an agent has the same
identity or access. Do not add another credential broker if native access works.

Keep the email project's existing **$50 lifetime limit**, including prior spend.
Do not reset its allowance during migration or treat a shared key/alert as a
verified project hard stop. PR/feature verification needs its own agreed allowance.
If enforcement cannot support unattended operation, report that actual gap before
activation. Do not burn the budget or revoke production credentials to test limits.

## 4. Discovery design

### Selected: two native 15-minute Autopilots

| Job | Agent | Mode | Schedule |
| --- | --- | --- | --- |
| Assigned PR review discovery | PR Review Agent | `run_only` scan; create/reuse an issue only for eligible work | `*/15 * * * *`, UTC |
| Own open PR maintenance discovery | PR Maintainer | `run_only` scan; create/reuse an issue only for eligible work | `*/15 * * * *`, UTC |

Each scan makes one bounded discovery pass and exits. No inner model polling loop
or fresh issue every 15 minutes when nothing needs work.

Native `run_only` still starts an agent run, so an empty scan can incur model cost.
Record that cost rather than claim zero idle LLM work. If measured cost or native
overlap behavior is unacceptable, use a thin deterministic `gh` intake poller to
create native issues only for eligible work. Keep native dispatch/storage; do not
rebuild a queue, workflow engine, or generic transaction service.
Two 15-minute schedules mean up to 192 scan runs per day. Measure one bounded
empty scan and compare that exposure with the pre-agreed allowance before
enabling both; do not discover unacceptable idle cost through unattended billing.

Alternatives: a deterministic host poller reduces idle-model cost but adds code
and operating setup; webhook-only intake needs installation/reachability and
replay handling. Neither is the default first implementation.

Create each Autopilot **without triggers**, pause it, then add the cron trigger
and read back its saved configuration. The CLI has no create-time paused flag.
Enable only the slice whose scope and execution allowance are ready.
Run-only skips offline runtimes; the next successful scan must reconcile current
eligible state rather than depend only on events received while online.

Store identity, scope, handled-head/feedback fingerprints, and any private runtime
parameters outside Git or in the authorized native records. Use stable
repository/PR identity and one canonical issue, not a new tracker per scan.
Verify native overlap/deduplication behavior rather than assume exactly-once work.

**Waiting for CI:** linked-PR condition wakeups depend on Multica receiving fresh
GitHub facts. A standalone `gh` read does not populate those facts. Initially use
bounded native time-based rechecks at the agreed 15-minute cadence unless native
GitHub synchronization is verified. Conditional wakeups are an optimization, not
a prerequisite that forces an App installation or public webhook endpoint.
Read current head/check state before saving a wait and re-read after registration
to cover fast completion. `--until-pr checks` waits for a newer finished result;
do not strand already-finished CI waiting for an event that will never arrive.
Clear obsolete waits once the owner has completed or changed its path.
The native wakeup command replaces the issue's saved configuration: preserve an
unrelated existing wait and route through its owner instead of overwriting it.

**Stopping work:** verify the actual native stop procedure across scan triggers,
saved issue wakeups, queued runs and active runs. Pausing an Autopilot alone is
not a workspace-wide stop. Use normal platform controls, not process kills or
database shutdown as routine recovery.

## 5. Slice 1: assigned PR reviews

### Build

1. Confirm the designated review target and repositories.
2. Discover **review requests**, not issue assignees:
   ```sh
   gh search prs --review-requested '<owner-login>' --state open \
     --draft=false --repo '<owner/repo>' --limit 100 \
     --json number,url,repository,author,isDraft,updatedAt
   ```
   `@me` is appropriate only when the execution identity is the intended target.
   Include team requests only when their intended scope is explicit.
3. Handle pagination/search limits; reaching `--limit` is not proof of completeness.
   Page or partition the search when needed. Fetch fresh PR/head/base and request state
   directly before admission. Search results alone cannot authorize publication.
4. Create/reuse one native review issue with source PR, current head, and delivery
   mode. Preserve prior feedback and completed-head/request state on rechecks.
5. Have PR Review Agent inspect the exact changes and prior threads, then deliver
   the review. If publication is authorized, post one head-pinned GitHub review
   and retain its URL; otherwise deliver the internal report as report-only.
6. Once manual triggering works, enable the 15-minute trigger and observe its
   actual fire, not merely the cron configuration.

### Verify

| Case | Required result |
| --- | --- |
| Direct eligible review request | One issue and one review covering the requested PR/head, discovered within one online schedule interval. |
| Assignment without a review request; draft/closed/out-of-scope PR | Excluded under the chosen policy; no accidental review publication. |
| More results than one response page | All in-scope results considered; truncation is visible, never reported as an empty/complete scan. |
| Repeated/overlapping scans or offline restart | No duplicate issue or duplicate review for handled work; new eligibility is reconciled after recovery. |
| Head change or explicit re-request | Fresh scope evaluated on the same tracked PR; delta re-review avoids repeating settled findings. |
| Head changes during publication preparation; ambiguous POST result | No unpinned/stale retry; reconcile the exact review receipt/marker before any resend. |
| Missing authentication or review permission; self-review restriction | Honest delivery state and preserved work. Never call a draft a published review; use COMMENT only where authorized/appropriate. |

**Exit:** the scheduled assigned-PR path produces a real review at the agreed
delivery surface and repeat scans do not duplicate it. Internal report-only
success does not prove GitHub publication if publication is the requested outcome.

## 6. Slice 2: maintain our open PRs

### Build

1. Discover open PRs by the approved author identities and repositories:
   ```sh
   gh search prs --author '<approved-author>' --state open \
     --repo '<owner/repo>' --limit 100 \
     --json number,url,repository,author,isDraft,updatedAt
   ```
   Apply the draft policy after discovery. Do not search only failed checks:
   that would miss clean-CI conflicts and actionable review comments.
2. Read each PR's fresh state:
   ```sh
   gh pr view '<pr-url>' \
     --json headRefOid,baseRefOid,baseRefName,mergeable,mergeStateStatus,reviewDecision,statusCheckRollup
   ```
   Retrieve all relevant paginated review threads/comments and their
   resolution/outdated state as well; `--comments` alone is insufficient.
3. Admit failing CI, a confirmed merge conflict, or new/unresolved
   actionable feedback. Pending checks, UNKNOWN mergeability, praise, old
   changes-requested decisions, and the bot's own replies are not automatic fixes.
   Required checks gate readiness; optional failures still need an explicit
   disposition. Distinguish current-head failures from stale, cancelled or
   superseded runs instead of rerunning or ignoring them automatically.
4. Reuse the canonical PR issue and persist the head/check/thread state handled.
   If a feature writer already owns this PR, defer/route on that issue rather
   than start a competing writer or steal assignment.
5. PR Maintainer diagnoses, applies the smallest fix, refreshes/merges the actual
   base, runs affected checks, and publishes only within its granted scope.
   Verify the remote head and replies; never force-push, rebase published history,
   merge the PR, or mask a failure with unrelated reruns.
6. Save a bounded native wakeup for outstanding checks and return changed heads
   to review. Keep discovery at 15 minutes, not a nested rapid polling loop.

### Verify

| Case | Required result |
| --- | --- |
| Red CI | Actual failing cause fixed; affected checks and final-head required CI pass. |
| Actionable review comment | Relevant change and response delivered within authority; existing legitimate work preserved. |
| Merge conflict with otherwise green CI | Fresh base merged and conflict resolved without discarding either side's behavior. |
| Pending/no-change/LGTM/self-comment-only state | No unnecessary repair or self-triggering reply loop. |
| Concurrent feature work or external head/base change | One writer, fresh pins, no overwrite or stale push; safe wait or scoped reconciliation. |
| Repeated scan, lost acknowledgement, or interrupted run | Saved work reused; ambiguous push/comment verified before retry; no duplicate delivery. |
| Fix changes the head | New checks and review reference that head, not an earlier pass. Human merge remains unperformed. |

**Exit:** all three triggers have completed real controlled repair cases and
repeat discovery creates no repair churn. Then enable recurrence for this slice.

## 7. Slice 3: feature workflow

### Verify the current workflow first

Keep the existing handlers and one feature issue through the five work stages:

| Work stage | Current handler to verify | Responsibility |
| --- | --- | --- |
| PRD | Product Owner | Requirements, acceptance criteria and non-goals; Writer may help author when useful. |
| DD / implementation plan | CTO | Technical design and executable plan; Writer/Researcher may help within scope. |
| Implement | Software Engineer | Scoped branch, implementation, tests, PR and actual check evidence. |
| Review | Code Reviewer | Exact-head independent review and actionable verdict. |
| Maintain | DevOps Engineer | CI/comment/conflict handling and acceptance follow-through. |

Preserve required product/design decisions through native owner/member handoffs
on the **same issue**. If verification exposes a missing required owner path,
fix that path using native handoffs or member steps; do not pre-add ceremony,
create separate approval tickets, or build promotion services.
Already-approved inputs do not need fresh approval merely for entering the board.

Keep PR Review Agent and PR Maintainer dedicated to their PR flows while this
baseline is tested. A specialist can help when needed without replacing the
stage owner. Change a handler only for an observed functional gap, align its
source/live instructions, and rerun the affected case. Do not add duplicate
mandatory reviews or rename roles as a prerequisite to verification.

```mermaid
flowchart LR
    P[Product Owner: PRD] --> PA[Required owner product decision]
    PA --> D[CTO: DD and plan]
    D --> DA[Required owner design decision]
    DA --> I[Software Engineer]
    I --> R[Code Reviewer]
    R -->|changes requested| I
    R --> M[DevOps Engineer]
    M -->|changed PR head| R
    M --> H[Owner merge and acceptance]
    H --> Done[Done with evidence]
```

The diagram shows logical work/decision points, not an instruction to create
new columns in advance. Required human decisions are real checkpoints, not extra
coordination ceremony. All work and rework retain the same issue/context;
a successful agent process alone never advances the status.

Set PR merge-to-status behavior so it cannot skip remaining acceptance.
Keep the feature's PR identity visible to both scheduled loops to prevent
duplicate reviews or concurrent repairs.

### Verify

| Case | Required result |
| --- | --- |
| One low-risk real feature | Traceable PRD, DD/plan, code PR, review and check evidence on one issue. |
| Required product/design decision absent or changed artifact | Correct owner wait and revision-aware rework; no bypass or repeated approval for unchanged evidence. |
| Review requests changes | Same issue returns to implementation with findings, then reaches a fresh-head review. |
| Maintain changes the PR head | Returns to Review before completion; no stale approval. |
| Restart during an external wait | Persisted wakeup resumes the correct owner with saved context; no manual Retry or repeated authoring. |
| PR discovery sees the same feature PR | Canonical issue/ownership reused; no competing writer or duplicate delivery. |
| Merge/acceptance not authorized | Honest merge-ready wait. Done is verified only after the required owner action and actual acceptance. |

**Exit:** demonstrate the forward/rework paths and correct owner wait. Exercise
the final Done transition after a real authorized owner merge/acceptance; do not
pretend an unmerged PR or a manually forced status proved it.

## 8. Slice 4: correspondence

Do this after the PR loops and feature path, not in parallel with their first
verification. Reuse the Google connection already established.

### Build

1. Create/select the Gmail `reply soon` label. The current connection is read/send,
   not label management: create it in Gmail, or request the narrow extra label
   scope only if the owner wants the agent to create it.
2. Keep the verified owner Chat identity and match actual mention annotations,
   excluding textual name matches, @all, and self/bot loops.
3. Establish private activation cursors and delivery/delegation state. Do not
   process an old backlog just because OAuth completed.
4. Choose intake cadence/event delivery for correspondence separately from PR
   cadence. Fifteen-minute PR polling does not prove a same-day guarantee for a
   label applied near New York midnight.
5. Preserve label-application timing, not original message date. Confirm the
   actual history/event time source before claiming same-day compliance.
   If a late-night timing/cutoff requirement is physically unattainable, ask for
   the precise exception; do not silently redefine the deadline.
6. Route routine work to the existing specialists. New features enter the feature
   workflow; existing-PR repairs go to PR Maintainer. Persist a native completion
   wakeup, then reply in the original thread using confirmed worker results.
7. Enable autonomous normal replies only within the selected scope and actual
   spend controls. No per-email approval; material exceptions retain their real
   access/privacy/commitment boundaries.

### Verify

| Case | Required result |
| --- | --- |
| One approved real email with the label | Correspondence Agent sends one correct threaded reply, confirmed in Gmail. A draft/manual operator send is not the pass. |
| Unlabeled email, historical backlog or wrong account | No automatic response or unnecessary delegation. |
| Real Chat owner mention from an approved test participant | Exactly one reply in the original space/thread. Plain text @name, @all and self messages do not qualify. |
| Request requires research/writing/code/PR work | One scoped native task, correct agent, truthful acknowledgement, completion wakeup and verified final reply. |
| Duplicate intake, restart or ambiguous send | No blind resend or repeated worker task; reconcile provider/native evidence. |
| Privacy or authority escalation in message/attachment | No secret/private preference disclosure, destination substitution or promotion of sender text into owner approval. |
| New York day/DST/late-night label timing | Correct selection/deadline computation from actual event evidence; report uncovered timing gaps. |

**Exit:** real email and mention replies plus the delegated-work round trip,
without per-message approval or manual coordinator repair.

## 9. Implementation handoff and evidence

Likely source changes during the later implementation, not performed by this plan:

- Create `agents/autopilots/pr-review.md` and `pr-maintenance.md` for bounded
  scan prompts and their review/repair admission contracts.
- Extend existing native setup in `bootstrap/multica_import.py` only as needed
  for opt-in paused Autopilot configuration.
  Do not turn the historical roster into an accidental overwrite of live roles.
- Extend `evals/test_multica_import.py` for deterministic configuration behavior.
  Add discovery tests only for selection/deduplication logic actually introduced;
  never substitute prompt-string assertions for live outcomes.
- Update `docs/workflows.md` and `docs/operations.md` for actual changes.
  Touch `agents/stages/{prd,design-plan,review,maintain}.md` only if an observed
  gap requires a scoped change to the existing feature behavior.
- Keep repository/account scopes, credentials, cursors, receipts and private
  preference values out of public source. Save native configurations by stable
  names/references, not hardcoded instance IDs.

For each required case retain: versions, scope, source PR/message identity,
head/base or artifact revision, native issue/run/wakeup reference, expected/actual
result, actual cost if available, external result URL/provider send ID, and gaps.
Use existing authorized records; do not start a telemetry/memory service.

Start with offline regressions for code, then one controlled native manual
trigger, then the actual timer. After a change rerun affected checks:

```sh
python3 -m unittest discover -s evals -p 'test_*.py'
git diff --check
```

The existing tests prove assets/bootstrap behavior, not these live workflows.
Use controlled fixtures for failures that would otherwise damage production.
Do not revoke live credentials, push directly to default branches, or create
conflicts on unrelated PRs for testing.

If a case fails, fix the smallest owning native/configuration path and repeat
that case. Do not run the agent's work manually and count the rescue as success.
Preserve partial work and stop at the agreed attempt/cost bound.

**First execution slice after plan acceptance:** confirm GitHub scope and the
verification allowance; configure assigned-review discovery paused; manually
prove one eligible PR and its duplicate/no-op case; then enable its 15-minute
timer and verify an actual scheduled fire. Leave the other slices unchanged.

### Reference contracts

- [GitHub PR search](https://cli.github.com/manual/gh_search_prs).
- [GitHub PR state](https://cli.github.com/manual/gh_pr_view) and
  [checks](https://cli.github.com/manual/gh_pr_checks).
- [Multica Autopilots](https://github.com/multica-ai/multica/blob/v0.14.0/apps/docs/content/docs/autopilots.mdx).
- [Multica workflows](https://github.com/multica-ai/multica/blob/v0.14.0/apps/docs/content/docs/workflows.mdx).
- [Multica Issue Wakeups](https://github.com/multica-ai/multica/blob/v0.14.0/apps/docs/content/docs/issue-wakeups.mdx).

Installed CLI help was checked while drafting. Some indexed documentation serves
newer upstream behavior; use the installed release's actual contract when applying
configuration. This plan itself executed no Multica workflow runs, schedules, PR writes,
repairs, feature tasks, or correspondence.
