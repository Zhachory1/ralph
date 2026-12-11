# Target workflows

The importer configures native Multica records after owner sign-in.
The importer creates no task instances, recurring jobs, or external connections.
Separate code-only discovery setup prepares an unloaded host schedule.

Standard setup makes Caveman available for agent-only handoffs and Stop Slop
for human-facing output. Use normal prose for mixed audiences and approvals.
Ponytail applies to implementation, review, and engineering operations;
it does not relax required checks or write permissions.

The [public role map](../agents/skill-bindings.json) mirrors local bindings
whose bundled content matched and whose procedures fit Ralph's workflow.
Other library skills stay unassigned, including archived PR publishing,
automatic CI retries, council capture, and host-specific operating procedures.
The scheduled PR reviewer rechecks the current PR head and base but does not run
previews or execute candidate code. Its review stays tied to the revision it inspected.
An assignment supplies guidance, not permission to publish or start work.

The [ordered verification plan](plans/2026-12-02-multica-workflow-verification.md)
covers proposed PR review/maintenance schedules, existing feature routing,
functional feature/rework checks, and correspondence. Verify current feature
handlers before changing them; writing the plan activates no work.

## Feature delivery

Use one issue through `PRD -> Design Plan -> Implement -> Review -> Maintain`.
The importer configures handlers, forward transitions, and backward rework edges
using upstream Project Workflows. A successful run does not advance status by itself.
Custom status keys use the `ralph_` prefix.

| Stage | Brief | Typical source role |
| --- | --- | --- |
| PRD | [prd.md](../agents/stages/prd.md) | Product Owner and Technical Writer |
| Design Plan | [design-plan.md](../agents/stages/design-plan.md) | CTO or Software Engineer |
| Implement | [implement.md](../agents/stages/implement.md) | Software Engineer |
| Review | [review.md](../agents/stages/review.md) | Code Reviewer; scoped QA/security input |
| Maintain | [maintain.md](../agents/stages/maintain.md) | Software Engineer or DevOps Engineer |

Follow the [shared handoff and closeout instructions](../agents/PRINCIPLES.md#handoff-and-closeout)
before moving status. For a same-issue stage handoff, name that issue and its
specific return thread (or explicitly nominate a top-level result). For a
delegated child, name the originating return thread. Verify the artifact at its
agreed destination, then verify and record the handback comment ID. A status
move is the dispatch; don't also mention the handler to start another run.
Return rejected work to its owning stage with the blocking evidence.
Use an actual saved Issue Wakeup for external waits; a comment about future
work is not a continuation.
Keep existing required human product/design/merge gates until the owner adopts
a replacement policy. Do not add manager acceptance for ordinary in-scope handoffs.

The [local MCP bridge](../compose/MULTICA.md#connect-local-agents-to-ralph-over-mcp)
can file a CTO advice request or start a new Ralph issue in PRD. It returns the
issue reference immediately after acceptance. The local caller can check status
and recent agent reports later; it does not wait for an agent to finish.
MCP submissions do not constitute owner approval, skip workflow stages, or
grant PR, publishing, or deployment authority.

## PR loops

The review and maintenance discovery cadence is every 15 minutes.
[Code-only assigned-review setup](../compose/MULTICA.md#code-only-assigned-review-discovery)
and [maintenance setup](../compose/MULTICA.md#code-only-pr-maintenance-discovery)
prepare unloaded 900-second launchd intervals. The historical model-driven
review Autopilot stays paused with its cron trigger disabled.
Keep one writer per PR, bind checks/reviews to the exact head, and deduplicate
repeated triggers. Native GitHub PR visibility does not authorize publication.
Keep substantive maintenance on the existing issue and use bounded wakeups there.

The poller selects open, non-draft PRs updated in the last seven days that
have a review request for the configured account (or, with `signal: assigned`,
that are assigned to it), within explicit author/repository scope. It skips a
head the account has already reviewed or commented on. The per-PR review cap
can be disabled independently of the cooldown. The poller makes no model calls.
It reuses canonical native issues and assigns new standalone work to PR Review Agent, not the feature
Review handler. Admitted reviews still use a model; report-only delivery
prohibits GitHub posts as task policy, not as a read-only credential boundary.
The intake SHAs are snapshots. While the same request or assignment remains
valid, a moved head or base calls for a refreshed review, not a blocked issue.
The worker rechecks both SHAs before delivery and never publishes a stale verdict.

Maintenance selects the configured author's open PRs in explicit repositories.
It detects current-head CI failures, confirmed conflicts and new potentially
actionable feedback. Pending/unknown or superseded CI and acknowledgement/self
replies do not start repairs. Ambiguous new feedback can receive one model
assessment per version; admission is not proof that a comment needs a fix.
Admitted feedback versions survive head changes, preventing repair/reply loops.
The existing PR Maintainer performs repairs, not the poller. Foreign owners,
feature issues and saved waits are deferred rather than stolen or duplicated.

One configured host serializes both scans with a shared file lock and intent.
Native records retain source identity and admitted evidence; replay is a no-op.
An uncertain write stops further admissions until native evidence reconciles it.
This is not a multi-host exactly-once guarantee or a token permission boundary.
Do not run the old Autopilot and host poller together.
MCP calls `request_review` and `maintain_pr` use this same intake for
one explicit PR. They do not create GitHub review requests, change permission
scope or publishing policy, or take ownership from another flow.

A review or maintenance job that ends blocked on something that is not code
(a decision, permission, hold, or infrastructure outside the repository)
creates one `Notify owner: <PR URL>` issue for the Correspondence Agent, which
sends the owner a plain-text Chat message in their one-member bot DM, with no
prefix or label. That path does not depend on `RALPH_CHAT_REPLIES`. Gmail stays
draft-only.

The PR Review Agent reviews a small, clear change directly. A larger or riskier
one is reviewed through lens subagents (`generalist-swe` and `red-team` always,
plus architecture, reliability, performance, data or ML lenses by content, at
most 5). The lenses are read-only and never post; the agent verifies their
blocking findings, merges them and publishes one review. A lens that fails does
not block the review. This multiplies model use on those PRs.

PRs in Fleet-scored repositories (ROKT/*) are opened body first: write the PR body from
the repo's template and check it with the default branch's validator, push the branch
once, wait until every check on the pushed commit is green, and only then open the PR
(ready for review, never a draft). After the automated review reports, push again only
for a finding that needs a fix, batched into one push, and resolve every review thread
before the merge decision. The Implement stage, the Maintain stage and the PR Maintainer
follow this; the Fleet Cup scores it.

Use [scan status](operations.md#check-scheduled-scans) to check the pollers.
Use Multica issue and run history to verify the work they admit.

These standalone PR issues track finite jobs, not the lifetime of the PR.
A review job is Done after its authorized review/report and handled receipt
are delivered and verified. A maintenance job is Done after the requested work
is published and verified, or a verified no-action assessment, with no remaining
repair or CI wait. Neither waits for owner acceptance, code approval or PR merge.
Required independent review of a changed PR head remains separate from closing
the repair job. The agent writes Done and reads it back before claiming completion.
Unchanged evidence remains a no-op. New evidence can start another run on the
same idle Done issue without an operator reopening it. Intake does not change
the issue status or dispatch cancelled issues. Before dispatching an eligible
existing issue, intake updates the legacy revision check, adds missing completion
instructions, and preserves other prose. Feature workflow approval and merge gates are unchanged.

## Chat and email

[Code-only Chat intake](../compose/MULTICA.md#code-only-chat-intake) finds new
human DMs and actual owner mentions in selected group spaces. It excludes
self-authored messages, bots, `@all`, and plain acknowledgements without reply
context. An empty scan starts no model. Other eligible messages go to the
lightweight Chat Message Triage Agent. It starts Correspondence work only when
the message needs a response or escalation. New DMs use the account activation
cutoff to preserve their first eligible message without replaying history.
Triage distinguishes no reply, a routine reply Ralph can handle, an owner
decision, and larger work. Only routine replies use the configured reply path.
Owner decisions and larger requests stay on the existing issue for approval.
The separately named Chat Triage Agent handles manually assigned messages;
it does not receive scanner admissions or send replies.
In spaces or sessions that support thread replies, keep threaded replies in the
original thread. For an ordinary human DM, reply with plain text in the same DM
even if the source includes `thread.name`; omit `thread` and `messageReplyOption`.
Standard setup provisions the per-message triage role. Pause the old model-driven
Chat intake before switching to the code-only route on an existing installation.
Both triage and correspondence check the native reply setting. Without explicit
owner opt-in, triage can flag eligible messages for the owner but does not
dispatch replies.

[Code-only Gmail intake](../compose/MULTICA.md#code-only-gmail-intake) reads
new `reply soon` label additions from Gmail History and rechecks that the
label still applies. An empty scan uses no model. Eligible messages have one
native draft job per source; the owner sends the resulting threaded draft.
Correspondence owns that draft. The standard preset does not create a separate
Gmail Intake Agent.
Do not infer when a label was applied from the original message date or claim
same-day timing from a history cursor alone.

## Decision handoffs and memory

Agents in a [memory-enabled Ralph system](../compose/HINDSIGHT.md) can recall
shared decisions and verified fixes. The optional decision handoff skills
separate reporting a candidate from retaining a fact:

1. Correspondence flags Gmail decisions, Chat triage flags Chat decisions,
   and PR Maintenance flags decisions from assigned PR evidence. Each marks
   its existing issue. Include a short claim, its status, authority if known,
   impact, and the exact source revision or comment. Correspondence does not
   file a second candidate when drafting a Chat reply. Do not copy raw
   messages or turn routine repairs into handoffs.
2. The CTO verifies decisions that affect other tasks or a shared plan. Check
   that the sender had authority, that the source is current, and that the
   proposed note is shareable. A report does not start or confirm CTO work.
   Use an already authorized run or let the owner route it.
3. The CTO, DevOps Engineer, and Writer can use an isolated writer runtime
   to retain source-linked facts within their approved areas. If the sender
   cannot be verified, the note is not shareable, or write access is absent,
   leave the candidate on the issue. Shared memory does not approve a merge,
   authorize an outbound message, or replace the source artifact.

The [report](paperclip-to-multica-migration.md) defines the full acceptance cases.

Original [feature prompt sources](../agents/reference/feature-delivery/) and
[Hermes workflows](history/hermes-workflows.md) remain reference material only.
