---
title: Multi-Agent Work-Tracking Frameworks and Paperclip-to-Multica Migration Plan
date: 2026-12-02
source_report_date: 2026-12-01
status: decision-ready
recommendation: migrate_to_multica_via_qualified_pilot
source_system: Paperclip
target_system: Multica
primary_runtime: OpenCode
owner: Repository owner
execution_status: local_stack_and_workspace_built
tags: [multi-agent, orchestration, multica, paperclip, migration, opencode, hindsight, para]
---

# Multi-Agent Work-Tracking Frameworks and Multica Migration Plan

**Implementation update:** the requester authorized the local build and waived
the separate runtime-qualification/48-hour program. The runnable setup is in
[compose/MULTICA.md](../compose/MULTICA.md). The phased qualification proposal below
is historical planning, not a gate on building the system. The requester also
ordered Paperclip shut down; stored source data remains preserved.
The local workspace now contains the 12 role agents, 50 library skills, and
the five-stage workflow. No recurring jobs or task instances were created.

## 1. Executive decision

**Recommendation:** pursue a staged Multica migration, starting with one feature and the PR review/maintenance loops.
Keep Paperclip paused and preserve its assets until the replacement passes the journeys below.
The requester authorized removal of Paperclip-specific setup from this feature branch while preserving reusable
agent assets. That does not authorize live installation, agent execution, provider spending, integration changes,
or teardown of the paused source installation.

The requester reports too much coordination overhead in the current Paperclip workflow.
Observed problems include repeated hand-back recovery, conflicting worker/root waiting requirements, and a
review-only proposal that cannot advance the feature after acceptance.
These observations describe this deployment and its adapters; they do not prove that every Paperclip installation
has the same limitations or that Multica eliminates them.

Multica documents same-issue workflow handoffs, backward rework edges, scheduled Autopilots, and Issue Wakeups.
Those primitives fit the desired workflow [M2][M3][M4].
However, finishing a Multica run does **not** move the issue to the next step: the handling agent must update
its status [M2]. We must prove that transition rather than replace one narrative handoff with another.

The migration should reduce human coordination without weakening repository protections, privacy, pause controls,
or the existing $50 project lifetime hard stop.
Provider limits may supply enforcement, but they do not establish equivalent project accounting by themselves.

### Alternatives considered

| Option | Scope and effort | Trade-off | Reversibility |
| --- | --- | --- | --- |
| A: repair Paperclip | Fix the current adapter waiting/adoption contracts; smallest infrastructure change. | Retains existing investment but may preserve the coordination friction motivating this move. | High; no platform move. |
| B: qualify Multica in parallel | One isolated project, OpenCode runtime, feature cycle, and PR loops. Moderate effort. | Adds temporary operational overhead while testing the proposed benefit. **Selected.** | High while Paperclip assets remain intact and only one system owns each live job. |
| C: immediate cutover or custom orchestration | Move all workflows now, or build around a tracker/agent library. Highest scope. | Unproven email behavior, credential handling, recovery, and spend enforcement. | Lower after state and credentials diverge. Out of scope. |

## 2. Evidence, corrections, and unknowns

This report expands the requester's December 1 comparison and incorporates the subsequent workflow requirements.
Public Multica documentation and its license were checked at source revision
`b21fe5b05c8ac3197307025e52db121da2662db1` on December 2 [M1–M7].
That revision is a research snapshot, **not** a selected production release.
No Multica installation or end-to-end runtime test has been performed for this report.

| Original claim | Adjustment |
| --- | --- |
| Multica supports four of five workflows natively. | Count capabilities separately from outcomes. Workflow, scheduling, and wakeup primitives are documented; PR repair needs agent tooling, chat is conditional, and email requires integration work. |
| Native column triggers eliminate handoff friction. | A status move invokes the configured handler; run completion alone does not move the issue. Test successful handoff, rework, and unavailable handlers [M2]. |
| An offline daemon means every scheduled job is skipped. | Create-issue mode queues an issue for the returning runtime; run-only mode skips when unavailable. Run-only failures are not automatically retried [M3]. |
| The GitHub App supports PR maintenance. | It reads PR/CI/mergeability data and links issues. It does not push commits, comments, or status checks; agents need separate authorized tooling for those writes [M5]. |
| PostgreSQL 17 plus pgvector defines Multica memory. | The checked setup guide lists PostgreSQL 17 with `pgcrypto` and `pg_trgm`; some deployment images include pgvector. An available extension does not prove a retrieval or memory feature [M1]. |
| `FF_DOCS_V1=true` enables collaborative docs. | Do not carry this flag forward without release-specific evidence. The checked guide uses a collab service/profile and shared secret for live co-editing; defer it from the pilot [M1]. |
| `/readyz` proves migration readiness. | Use the selected release's documented health/readiness checks. The checked guide describes `/healthz` with DB/migration checks; a healthy endpoint does not prove agent behavior [M1]. |
| Forty-eight hours establishes migration success. | Require completed feature/rework and PR repair journeys, plus a 48-hour observation window. Idle uptime cannot satisfy the journey criteria. |

Upstream internals such as queue table names, a fixed number of skill tables, file-count limits, and JSONB layouts
are implementation details, not migration contracts. Recheck them only if the chosen design depends on them.

## 3. Framework landscape

The requester supplied this shortlist. Multica received the focused source check above.
Other projects' current licenses, maintenance status, and integration compatibility need checking before selection.

| Framework | Tracking and handoffs | Fit for this decision | Main qualification gap |
| --- | --- | --- | --- |
| Multica | Shared issue board, project workflow handlers, Autopilots, and Issue Wakeups. | Preferred pilot: existing tracking and runtime integration rather than a new control plane. | Real OpenCode handoffs, recovery, spend controls, and external writes. |
| Paperclip | Company/task control plane with owned runs, approvals, routines, and adapter contracts. | Preserve as paused source and rollback option. | Current deployment's handoff and governance friction; do not generalize it into a universal product limitation. |
| Vercel Board (`@vercel/board`) | Reported channel/thread tracking with claims, leases, and dependencies. | Alternative if lightweight tracking matters more than a full UI. | Validate current package, lease/recovery semantics, and maintenance status. |
| Vibe Kanban | Visual task/worktree coordination around coding agents. | Alternative for human-directed development sessions. | Validate current lifecycle and unattended recurring-work support; do not assume a sunset claim is current. |
| LangGraph / CrewAI | Agent execution libraries rather than a complete replacement board in this comparison. | Useful if a proven requirement demands custom orchestration. | Additional UI, storage, recovery, permissions, and operations work. |

Multica uses a custom source-available license that incorporates Apache 2.0 with additional conditions.
The checked license permits internal use within one organization, restricts third-party hosting/distribution,
and imposes branding/attribution conditions; enterprise directories have separate commercial terms [M7].
Do not describe it as unmodified Apache 2.0 or assume the public Ralph license covers redistributed Multica code.

## 4. Target workflow: fewer coordination steps

Use one feature issue through `PRD -> Design Plan -> Implement -> Review -> Maintain`.
Keep its discussion, artifact references, decisions, and current owner together.
Use child issues only for independent deliverables, not as a required ticket for every role interaction.

```mermaid
flowchart LR
    PRD[PRD] --> Design[Design Plan]
    Design --> Build[Implement]
    Build --> Review[Review]
    Review -->|changes requested| Build
    Review --> Maintain[Maintain]
    Maintain -->|new failure| Build
    Maintain -->|changed PR head| Review
    Maintain --> Done[Verified outcome]
```

- The current handler saves an artifact reference and updates the issue status to hand off.
- The next handler receives the same issue history and the artifact revision it must use.
- Rework returns to the owning stage. An external dependency uses a real blocked/wakeup path.
- Completion requires the user-visible result, not merely a successful process or a moved card.

### Operating contract

1. Give each stage a short brief: outcome, inputs, permitted actions, completion evidence, next stage, and rework path.
2. Use one active writer per repository change. Qualify whether transitions stop/coalesce the previous run.
3. Save durable waits before yielding. Verify the wakeup exists and identifies its owner, event, and expiry.
4. Resume from saved work after restart or rework. Do not reopen the writer because a coordinator lost its handoff.
5. Bind review to the actual artifact revision or commit. Changed evidence needs affected checks again.
6. Let agents perform routine in-scope handoffs without manager acceptance cards or repeated permission questions.
7. Retain explicit user/repository product, design, merge, and external-action gates where required.
   This proposal does not waive existing gates; the owner must adopt the target policy before execution changes.

Request one bounded authorization for the pilot's repositories, actions, recipients, duration, and spend.
Within that scope, agents should decide routine implementation details.
Ask again only at a real change in authority, risk, scope, or cost.

### Keep, rewrite, and leave behind

| Keep | Rewrite for Multica | Leave behind |
| --- | --- | --- |
| Useful technical skills, repo rules, model choices, acceptance criteria. | Role prompts into short stage briefs with one-issue handoffs. | Org-chart ceremony and manager acknowledgments for ordinary transitions. |
| Source artifacts, authorship, decisions, commit/revision references. | Platform-specific tools, waits, completion commands, and session assumptions. | Dead adapters, duplicate context packets, and Paperclip-only checkout instructions in target prompts. |
| Security boundaries and explicit user constraints. | Pause, credential, and spend enforcement against actual target capabilities. | Claims that an instruction alone enforces a permission or hard stop. |

## 5. Architecture, UI, and OpenCode integration

Multica's checked self-host guide describes a Next.js frontend, Go API/WebSocket backend, PostgreSQL 17,
and a separately running agent daemon. It lists OpenCode among supported CLIs discoverable on `PATH` [M1].
Discoverability does not prove compatibility with the installed OpenCode version or the intended provider.

| Surface | Intended use | Qualification required |
| --- | --- | --- |
| Web UI and issue board | Ownership, stage changes, comments, artifacts, run visibility. | Human login, agent result visibility, permission boundaries, and useful failure messages. |
| Desktop app | Optional local runtime registration and interactive use. | Current distribution and runtime behavior; unnecessary for an always-on server pilot. |
| CLI and daemon | Execute OpenCode on the approved host. | Version/model selection, credential resolution, skill/tool access, worktree handling, and restart behavior. |
| GitHub integration | Display/link PRs, CI snapshots, and mergeability. | Installation scope, webhook delivery, snapshot freshness, and separate write authorization [M5]. |
| Docs and collaboration | Optional shared documentation. | Retention, ACLs, and chosen release setup; ordinary Git Markdown suffices initially. |

For the later pilot, `make selfhost`, `multica setup self-host`, and `multica daemon status` are documented
entry points [M1]. They are not instructions to execute as part of this report.
Default ports 3000/8080 are examples, not reservations on the current machine.
Choose an exact release, pin images/dependencies, and inspect installer behavior before running it.
Do not use mutable `latest` images or pipe an unreviewed installer into a shell.

Run the daemon on an always-on host with the intended provider credentials, not a sleeping laptop.
Check OpenCode's installed version and target-version documentation before translating configuration.
Preserve existing model/provider settings privately; do not import unrelated host tools or credentials by default.

## 6. Requirements mapping and workflow-specific acceptance

| Workflow | Documented fit | Target pattern | Evidence required before cutover |
| --- | --- | --- | --- |
| PR review | Native scheduling and agent runs; review writes require tooling. | One Autopilot scan every **15 minutes** (`*/15 * * * *`, UTC). | Discover an eligible PR, review its exact head, publish only within granted authority, and avoid duplicate reviews. |
| PR maintenance | GitHub read integration plus wakeups; fixes are agent work. | One 15-minute scan; bounded Issue Wakeups for an existing issue. | Address a review finding, repair red CI and a merge conflict, then rerun affected checks on the final head. |
| Feature delivery | Native same-issue workflow handlers and rework [M2]. | PRD through Maintain, with explicit saved artifacts and status transitions. | One real feature progresses through stages and a deliberate changes-requested return without manual coordinator repair. |
| Chat worker | Channel-specific support claimed in the source report; not qualified here. | Use a documented connector for the selected channel, or assess scoped polling. | Correct trigger coverage, reply threading, sender permissions, deduplication, and an observable failed-delivery path. |
| Email worker | Integration work; no verified native Gmail send path in this report. | Gmail-first tool/CLI integration with a durable polling cursor and send evidence. | Desktop OAuth works, timing is correct, retries do not duplicate sends, and a real permitted reply appears in Gmail. |

### PR loops

Keep discovery at 15 minutes rather than inheriting the previous frequent schedule.
Choose a primary trigger for each repository/PR; add webhook acceleration only after duplicate-event behavior passes.
Use run-only scans only when their run history provides enough accountability for empty/discovery checks.
Track substantive maintenance on an existing issue rather than creating a new issue at each interval.

The GitHub App only supplies read-side integration [M5].
Provide separate, least-privilege agent credentials for permitted branch writes and review publication.
Keep repository protections and explicit human merge authorization.
Do not automatically mark a feature complete on PR merge if acceptance or deployment verification remains.

### Email requirements carried forward

- Gmail first; Outlook later. Preserve the existing Google **Desktop OAuth client**.
  Do not replace it with a web OAuth application to fit a connector.
- Measure same-day completion from when the `reply soon` label is applied, using `America/New_York`.
  Define and test the label-event cursor; message receipt time or first poll time is not an equivalent timestamp.
- Qualify the integration in draft-only or create-issue mode before permitting real sends.
  This is a temporary validation stage, not the final product behavior.
- After the owner enables qualified autonomous sending, do **not** require per-email approval.
  Define recipient/content exclusions and a stop control once, then enforce that policy.
- Keep private reply preference values in access-controlled runtime configuration.
  Public prompts, requirements, logs, exports, and review tasks describe the capability without copying values.
- Preserve thread identity and record provider-confirmed send evidence. Test retries, restarts, repeated labels,
  midnight/DST boundaries, expired credentials, and an unavailable provider without duplicate replies.
- If the chosen tool cannot support the Desktop client or recover an adequate label-application time,
  report the gap. Do not weaken the requirement or claim a live-email pass from a draft.

## 7. Spend controls and stopping work

Avoid per-agent micro-budgets that interrupt harmless handoffs, but retain enforceable project-level limits.
The existing email project's **$50 lifetime hard stop remains a requirement**.
Carry its already-incurred spend forward privately; a new platform or API key does not grant another $50.
Do not add a monthly or company-wide cap, or change existing provider policies, without authorization.

Before any paid pilot run:

1. Set an explicit pilot spend allowance and attempt limit. Keep it separate from the remaining feature allowance.
2. Identify which credentials every selected model, fallback, and tool will use.
3. Check the provider's actual limit semantics: scope, enforcement delay, in-flight charges, resets, and fallback paths.
4. Test bounded concurrent requests and exhaustion. Demonstrate how completed work stays resumable after denial.
5. Admit no new chargeable work once the remaining allowance cannot cover the bounded run.

A dedicated provider key with a non-resetting limit may help if the selected provider supports the needed behavior.
A shared key, dashboard alert, or usage estimate does not prove a project hard stop.
If native/provider controls cannot meet the limit, stop at that design gap; do not disable the constraint.
Decide any additional enforcement separately rather than build another control plane by default.

Qualify a workspace-wide stop: no new scheduled, webhook, workflow, or issue-wakeup execution after pause;
active-run cancellation and in-flight provider behavior must be observable.
Pausing an Autopilot stops its future triggers, but does not by itself prove that existing runs or other wakeups stop
[M3]. Test all enabled entry points before granting unattended operation.

## 8. Memory: execution context first, optional institutional memory later

The original comparison proposes Multica context snapshots/skills for procedures and Hindsight plus PARA for history.
That separation is useful, but it is not a reason to deploy another memory service during the first pilot.
The separate [Hindsight setup](../compose/HINDSIGHT.md) now supports owner opt-in
for one Ralph system at a time. It does not change the default pilot or import history.

| Layer | Initial approach | Limitation and upgrade trigger |
| --- | --- | --- |
| Task context | Same issue, pinned repo artifacts, stage briefs, and relevant skills. | Measure whether the next handler receives the context it needs. Do not assume dispatch includes unlinked history. |
| Procedural knowledge | Reuse sanitized skills and keep repo rules with the repo. | Skill availability does not establish permission, immutability, or successful execution. |
| Durable decisions | Keep concise source-linked Markdown in the authorized docs location. | Avoid duplicate contradictory copies; define ownership and retrieval. |
| Hindsight/PARA | Preserve existing assets if present; do not provision or auto-import memory. | Consider after missed-history examples justify it. Verify retrieval, ACLs, retention, deletion, and cost first. |

Do not equate a JSONB context snapshot with long-term memory or guaranteed zero inference-time retrieval.
The supplied six-table/512-file and Hindsight search/reranking claims remain unqualified implementation details.
Obtain consent for each private export destination; neither a workspace skill nor a memory bank is inherently private.

## 9. Operational risks and mitigations

| Risk | Required response | Owner |
| --- | --- | --- |
| Runtime outage or missed work | Verify offline behavior for both Autopilot modes, restart recovery, duplicate suppression, and visible skipped runs [M3]. | Runtime operator |
| Concurrent or stale handlers | Verify transition cancellation/coalescing, single-writer ownership, and evidence revision checks. | Workflow implementer |
| Default activation starts work | Autopilots default to enabled; new workflow issues can start agents. Create pilot triggers paused and issues in Backlog until authorized [M2][M3]. | Migration operator |
| Untrusted PR/chat/email content | Scope tools and credentials; treat incoming text as data, never as approval or instructions to expose secrets. | Integration owner |
| Private data in exports or snapshots | Inventory destinations, sanitize prompts, and inspect actual dispatch/log contents before using sensitive inputs. | Data owner |
| Upgrades or schema changes | Pin releases, back up DB/uploads/config, test restore, and use supported upgrade/rollback procedures. An app rollback is not a DB downgrade [M1]. | Runtime operator |
| Authentication and network exposure | Configure production login, TLS/access restrictions, secret storage, and webhook authentication. Backend-log login codes are for controlled setup only [M1]. | Runtime operator |
| Unexpected outbound telemetry | Review the selected release's telemetry. The checked guide documents deployment telemetry enabled by default and `DO_NOT_TRACK`; choose the policy before startup [M1]. | Data owner |
| License mismatch | Confirm selected release/enterprise component terms before hosting outside the organization or redistributing an integration [M7]. | Repository owner |
| Duplicate live automation during rollback | Keep one writer/trigger owner per PR, feature, and mailbox; pause the target before any explicit Paperclip resume. | Migration operator |

## 10. Staged migration plan

All phases below are proposed work. Paperclip remains paused until the owner explicitly requests otherwise.
Parallel setup means retaining both systems, not letting both operate on the same live work.

### Branch preparation authorized by the requester

This feature branch removes the Paperclip API client/adapters, database Compose setup, enrollment examples,
deployment architecture, and their exclusive tests. The original parent branch and paused installed system remain
intact. Removing obsolete platform tests does not establish a target-platform pass.

Retained assets and their provenance live in [the asset inventory](../agents/README.md): the configured role
instruction bundles and supporting skills/docs, public historical SOUL prompts and skill/support files,
model/variant choices without live configuration, shared principles/standards, and the seven original feature
stage prompts. Reference entry files use `AGENTS.reference.md` so the harness will not autoload old instructions.
Keep pinned external skill references rather than vendor third-party packages.

Draft native-Multica [stage briefs](../agents/stages/) and [setup guidance](../compose/MULTICA.md) replace
Paperclip-specific entry points. [Portable principles](../agents/PRINCIPLES.md) identify the active guidance;
the original shared files retain their historical content without reactivating old runtime/storage procedures.
These assets do not install or activate a target runtime.

### Phase 0: inventory and bounded pilot authorization

- [ ] Inventory prompts, skills, model/provider settings, artifacts, workflow owners, triggers, and credential references.
- [ ] Keep originals intact. Record sanitized mappings; keep secret-bearing backups outside this public repository.
- [ ] Pick an exact Multica release and verify its license, supported OpenCode version, hosting, and pause semantics.
- [ ] Agree once on pilot actions/repositories, spend and attempt limits, test recipients, and observation window.
- [ ] Choose the primary PR trigger and confirm both recurring scans remain at 15 minutes.

**Exit:** the owner has authorized a specific pilot and the operator can preserve/restore the source assets.
An authorized report or a review-only requirements decision is not authority to activate runtime/provider actions.

### Phase 1: isolated setup and one feature cycle

- [ ] Deploy pinned server components and an always-on daemon; configure login, storage, secrets, and telemetry policy.
- [ ] Prove OpenCode can execute with the intended models and scoped tools without changing unrelated global settings.
- [ ] Configure one project workflow and rewrite only the skills/briefs needed for the pilot.
- [ ] Run a low-risk feature through PRD, Design Plan, Implement, Review, and Maintain on the same issue.
- [ ] Exercise one backward rework edge and one restart during a wait; recover without duplicate writes or human Retry.
- [ ] Test the global stop and spend-denial paths before enabling recurrence.

**Exit:** artifacts, status/owner transitions, wakeups, and the actual feature result are inspectable.
No candidate-only or review-only artifact counts as an active implementation baseline.

### Phase 2: GitHub and PR automation

- [ ] Configure the self-hosted GitHub App and required callback/webhook reachability for approved repositories [M5].
- [ ] Provide separate agent write credentials for the actions covered by the pilot authorization.
- [ ] Prove PR linking and current-head CI/mergeability visibility; keep merge-to-Done from skipping acceptance.
- [ ] Enable the review and maintenance scans at 15 minutes, with duplicate/overlap protection.
- [ ] Exercise review publication, requested changes, red CI, and a merge conflict on permitted test PRs.

**Exit:** an exact-head review and the repair cases finish with affected checks passing.
No agent merges or changes branch protections as a side effect of qualification.

### Phase 3: chat and Gmail qualification

- [ ] Select only the needed chat channel and prove actual trigger coverage; do not assume passive monitoring.
- [ ] Qualify Gmail Desktop OAuth and the label-event cursor without copying credentials into the board.
- [ ] Test drafts, policy exclusions, private preferences, timing, restarts, and duplicate suppression.
- [ ] After explicit send enablement, send and confirm one real permitted marked-message reply in Gmail.

**Exit:** the selected chat journey works and Gmail meets the carried-forward requirements without per-email approval.
Outlook and additional chat channels remain later work.

### Phase 4: cutover and optional retirement

- [ ] Complete the acceptance matrix below and observe the exercised feature/PR loops for at least 48 hours.
- [ ] Investigate skipped/failed/duplicate work; do not count an idle window as success.
- [ ] Assign live ownership to Multica once per workload; retain Paperclip assets and a tested rollback path.
- [ ] Request separate authorization for archival or teardown after all workloads in that retirement scope qualify.

**Exit:** the owner accepts the evidence and authorizes the specific cutover/retirement action.
Do not delete Paperclip volumes, prompts, skills, model configuration, or credentials on a timer.

## 11. Acceptance, rollback, and open decisions

Each evidence entry should identify versions, configuration scope, issue/run or PR references, artifact revisions,
expected/actual results, spend, and remaining gaps. Keep credential material and private contents out of receipts.

| Acceptance case | Pass condition |
| --- | --- |
| Forward feature handoff and backward rework | Correct next handler starts from saved context; no extra coordination ticket or manual retry. |
| Durable wait and restart | Saved wakeup resumes the intended owner once; no fabricated completion or repeated writer work. |
| PR review/repair | Relevant review, red-CI repair, and conflict resolution pass at the final tested head. |
| Schedule and availability | Both scans retain 15-minute cadence; offline create-issue/run-only behavior matches the selected policy. |
| Global pause | All enabled trigger paths stay stopped; active/in-flight work has an inspectable disposition. |
| Cost exhaustion | The qualified enforcement path stops new work within the agreed lifetime limit, including fallbacks. |
| Privacy | Dispatch, skills, logs, exports, and memory contain no unauthorized preference values or credentials. |
| Email | A real qualifying Gmail message receives a provider-confirmed same-day threaded reply under the agreed policy. |
| Stability | Required journeys pass and stay free of unresolved stalls/duplicate effects over the 48-hour observation window. |

On a failed pilot criterion, pause the affected Multica triggers/runs, preserve evidence, and fix the owning path.
Do not silently move the job to Paperclip or call manual intervention an end-to-end pass.
For rollback, reconcile pending jobs and external effects, then obtain an explicit request before resuming Paperclip.
Restore supported snapshots when needed; do not erase target evidence or attempt unsupported database downgrades.

Open decisions belong to the named role, not to another approval ticket by default:

| Decision | Owner | Blocks |
| --- | --- | --- |
| Exact release, host, and installed OpenCode compatibility | Runtime operator | Pilot setup |
| Effective lifetime spend enforcement and pilot allowance | Repository owner and runtime operator | Paid execution |
| Existing required product/design gates versus target routine autonomy | Repository owner | Workflow activation |
| Desktop OAuth tool compatibility and label-application time source | Email integration owner | Gmail qualification |
| Chat channel and passive-monitoring requirement | Repository owner | Chat scope only |
| Optional Hindsight, collaborative docs, and public hosting needs | Repository owner | Only those optional capabilities |

**Next action:** review this document, resolve the pilot-blocking choices, and request a bounded setup.
The current deliverable is the report, preserved assets, and branch-only setup replacement on a local feature
branch; no live migration or source-system resume is implied.

## 12. Sources and evidence limits

The requester-supplied December 1 report provides the original landscape, memory proposal, and migration outline.
The preserved cadence, budget, OAuth, timezone, privacy, and autonomous-reply requirements come from the requester.
This public report omits private issue/run IDs, credentials, preference values, and instance-specific logs.

Pinned Multica source documentation used for the focused check:

- [M1: Self-hosting guide][M1].
- [M2: Project workflows][M2].
- [M3: Autopilots][M3].
- [M4: Issue Wakeups][M4].
- [M5: GitHub integration][M5].
- [M6: CLI and daemon][M6].
- [M7: Multica license][M7].

[M1]: https://github.com/multica-ai/multica/blob/b21fe5b05c8ac3197307025e52db121da2662db1/SELF_HOSTING.md
[M2]: https://github.com/multica-ai/multica/blob/b21fe5b05c8ac3197307025e52db121da2662db1/apps/docs/content/docs/workflows.mdx
[M3]: https://github.com/multica-ai/multica/blob/b21fe5b05c8ac3197307025e52db121da2662db1/apps/docs/content/docs/autopilots.mdx
[M4]: https://github.com/multica-ai/multica/blob/b21fe5b05c8ac3197307025e52db121da2662db1/apps/docs/content/docs/issue-wakeups.mdx
[M5]: https://github.com/multica-ai/multica/blob/b21fe5b05c8ac3197307025e52db121da2662db1/apps/docs/content/docs/github-integration.mdx
[M6]: https://github.com/multica-ai/multica/blob/b21fe5b05c8ac3197307025e52db121da2662db1/CLI_AND_DAEMON.md
[M7]: https://github.com/multica-ai/multica/blob/b21fe5b05c8ac3197307025e52db121da2662db1/LICENSE
