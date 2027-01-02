# Design: Ralph Temporal control plane

- **Status:** Draft for owner review
- **Owner:** Zhach
- **Date:** 2027-01-01
- **PRD:** [Ralph as a durable, multi-workflow agent organization](2027-01-01-temporal-control-plane-prd.md)
- **Scope:** Ralph only. Ameli, SCUM, and the wider MOB shared layer are out of scope.

## 1. Decision

Ralph will use **Temporal** to own durable execution and **Tuff** as its only
human interface. OpenCode remains the worker runtime. A deterministic policy
service, separate from agent workers, owns every privileged credential and
executes an approved action only for the exact reviewed target.

A workflow plan is validated data. A planner can select a registered template
or compose a new plan, but it cannot invent tools, credentials, or authority.
The generic Temporal interpreter executes registered step types; it does not
execute generated workflow source code.

This design deliberately adds no message broker, no Ralph web UI, and no
custom workflow scheduler. Temporal supplies scheduling and durable state;
Tuff supplies the human board and decisions.

## 2. Why this shape

| Alternative | What it would provide | Why not choose it here |
| --- | --- | --- |
| Multica + Tuff approval bridge | Existing issue workflow plus an approval card | Multica still lets the design agent dispatch without checking the card. A prompt or extra caller is not an enforced boundary. |
| Tuff built-in runner only | Native task runs and approvals | Does not cover adaptive workflow composition, role handoffs, council fan-out, long waits, or all existing watches. |
| LangGraph + OpenCode | Durable graph checkpoints and human interrupts | Viable, but weaker fit for long-lived retries, timers, parallel child work, and multi-step external side effects than Temporal. It would also add a separate orchestration model. |
| Custom queue and dispatcher | Exact workflow shapes | Rebuilds leases, retries, timers, crash recovery, and long waits. This is the reliability surface we are trying to stop maintaining. |
| Temporal with an approval gate | Durable control plane and enforced authority | Chosen. It replaces the orchestration surface while preserving Tuff as the only human board. |

Temporal gives durability, not authorization. The policy boundary is still a
required part of this design.

## 3. Components and trust boundaries

```mermaid
flowchart LR
    H[Owner] <-->|Tasks, docs, chat, answers| T[Tuff]
    T <-->|MCP / API adapter| I[Ralph control service]

    subgraph Control[Trusted Ralph control plane]
        I --> W[Temporal workflows]
        W --> R[Worker dispatcher]
        W --> G[Policy gate]
        W --> S[Tuff sync and outbox]
    end

    R -->|Scoped assignment| O[OpenCode in isolated worker]
    O -->|Result and proposed action| R
    O -->|Allowed reads only| B[Capability broker]
    G -->|Approved action only| X[GitHub, deploy, spend, comms]
```

The diagram shows the authority boundary. OpenCode can do work in a sandbox
and propose an action, but cannot reach a privileged external system. The
policy gate is the only component holding those credentials.

Components:

- **Ralph control service:** receives verified work requests, selects or
  drafts plans, starts Temporal workflows, and serves the internal flight
  recorder. It has an API only on a private interface.
- **Temporal workflows:** deterministic orchestration for runs, steps,
  councils, approvals, and scheduled watches. They perform no direct network
  I/O.
- **Temporal activities and workers:** call Tuff, persistence, planning
  models, OpenCode, and the policy gate. Activities are retryable and
  idempotent at their named boundaries.
- **Agent runner worker:** prepares an isolated workspace and invokes one
  OpenCode assignment. It has model access and a short-lived capability for
  that assignment, not GitHub, deployment, database, or host credentials.
- **Capability broker:** the worker's narrow read/propose interface. It exposes
  assigned project context, allowed sources, artifact reads, and
  `propose_action`. It does not perform privileged actions.
- **Policy gate:** deterministic service with its own worker process and
  secret store. It asks Tuff for human decisions and executes approved
  external actions once.
- **Tuff adapter/outbox:** projects work state, documents, comments, and
  questions into Tuff and reads durable answers back. It is the only code that
  talks to Tuff on Ralph's behalf.
- **Control datastore:** stores plans, mappings, artifact references, action
  records, idempotency receipts, and the Tuff projection outbox. Temporal's
  PostgreSQL databases store workflow history and visibility; they are not
  used as a queryable application database.
- **Artifact store:** private content-addressed storage for inputs, outputs,
  diffs, and review findings. Tuff documents display reviewed versions; run
  logs and private host paths do not belong there.

The existing local Multica and Tuff containers are left alone during
development. Temporal, its PostgreSQL databases, control schema, queues, and
Tuff test workspace are separate.

## 4. Work request and workflow model

### Intake

An accepted request becomes one `WorkRequest` with:

- source (`tuff`, later an approved adapter), authenticated requester,
  idempotency key, and source reference;
- objective, constraints, attachments, and a Tuff work-item reference;
- a canonical `run_id` and Temporal workflow ID derived from the request receipt.

A direct Tuff request is accepted only from the verified owner identity. An
external event must pass its adapter's allowlist and authentication before it
can create work. It never becomes an instruction merely by mentioning Ralph.
Duplicate source events map to the same receipt and workflow; a new event for
an existing work item is a new request linked to it, not an unbounded rerun.

### Plans and templates

A plan is an immutable, versioned document conforming to a typed schema. It
identifies the objective, selected template or `synthesized` origin, inputs,
roles, steps, dependencies, artifact types, budgets, and gates.

The plan schema has these concepts:

- **Step kind:** the plan vocabulary is intentionally small and generic:
  - `agent_task` — one bounded role assignment (research, implementation,
    writing, triage, maintenance, or similar). Read-only versus write comes
    from the role capability; the step produces an artifact or findings.
  - `review` — parallel independent read-only reviewers inspect an artifact or
    plan and return findings. It supports bounded rework up to `max_rounds`;
    separate council and review-cycle kinds are not needed.
  - `check` — a deterministic registered verification or tool run without a
    model, such as tests, lint, schema validation, target-ref verification, or
    a health probe. Only registered check kinds are allowed.
  - `wait` — a durable timer, signal, or external-condition wait with a
    bounded timeout, such as CI, deploy status, a PR event, or a timed
    follow-up. It makes no model call.
  - `human_question` — a durable Tuff decision or clarification block with
    explicit choices and a recommendation. The answer is bound to the exact
    question and plan version.
  - `policy_action` — a privileged side effect bound to an exact target and
    revision, with policy class, Tuff approval, one gate execution, and
    reconciliation. Only registered action kinds are allowed.
- **Role template:** a versioned job description, inputs, output contract,
  capability grants, runtime/model tier, and limits. Roles include project
  management, engineering, SRE, finance, operations, writing, and review.
- **Dependency graph and control edges:** an acyclic step graph with explicit
  input artifact bindings. Independent ready steps may run concurrently.
  Conditional edges (`when`) select branches only from recorded outcomes,
  answers, or check results. Bounded fan-out/map runs a step over an explicit
  list artifact with `max_concurrency` and a deterministic join. The `review`
  bound is the only bounded repeat loop; there are no unbounded cycles,
  runtime-generated edges, or model-written workflow code.
- **Artifact bindings:** step outputs are immutable artifacts, not a separate
  step kind. Each step declares which upstream outputs it consumes.
- **Policy binding:** each potentially privileged action declares an action
  kind and policy class. The gate expands that class; the plan cannot narrow
  or waive it.
- **Limits:** maximum duration, parallel workers, attempts per step, model
  spend/tokens, review rounds, and fan-out concurrency. Limits can be reduced
  by a plan or owner but never exceed the organizational ceiling.

Step kinds do not map to domain workflows. Feature Delivery, ML Experiments,
Incident Management, Investigation/Spike, PR review, PR maintenance, chat
triage, and correspondence are templates or plans assembled from these
primitives; domain operations belong to roles, registered check kinds, and
registered policy action kinds.

The **template registry** holds versioned Feature Delivery, ML Experiments,
Incident Management, Investigation/Spike, and other defined workflows. A
template supplies defaults and mandatory gates but may be parameterized by
the request.

The **selector** first applies deterministic routing rules and template
matching. If no template fits, a planner activity drafts a plan using only
the six registered step kinds, registered check/action kinds, and role
templates. The validator rejects unknown step kinds, check kinds, action
kinds, cycles, invalid conditional edges or fan-out, undeclared capabilities,
missing review chains before policy actions, excessive limits, or invalid
artifact bindings before anything starts.

A template plan may start from the owner's authenticated request, subject to
its stage gates. A synthesized plan is posted to Tuff first. Read-only
research may begin under the approved budget, but no write, spending, or
external action starts until the owner accepts the plan. Accepting a plan
version does not approve its future policy actions.

### Plan revision

A running workflow pins a plan ID and version. Changing an objective, step,
role, or limit creates a new plan version and records the transition. In-flight
approval questions bound to the old version become stale. The owner can
abandon a revision, approve a new plan, or continue a compatible step that has
not yet started. A worker's output cannot silently rewrite the plan.

## 5. Temporal execution model

### Workflow shapes

- **`RalphRunWorkflow`:** one per accepted request. It records the request,
  obtains and validates the plan, waits for plan acceptance when needed,
  coordinates ready steps, handles cancellation, and produces the final Tuff
  summary. It contains a small generic scheduler/interpreter, not one
  generated workflow definition per request.
- **Step child workflows:** each registered step kind has its own versioned
  child workflow. `agent_task` steps run scoped assignments; `review` steps
  fan out parallel read-only reviewers and optionally rework within the
  declared bound; `check` steps run registered deterministic checks; `wait`
  steps use durable timers/signals/condition polling; `human_question` steps
  create one bound Tuff question and wait; `policy_action` steps invoke the
  gate. Artifacts are outputs and bindings, not a step kind.
- **Graph scheduler:** ready independent nodes run concurrently, conditional
  edges are evaluated only against recorded results, and bounded fan-out/map
  enforces concurrency and deterministic joins. The planner cannot generate
  edges, code, or step kinds at runtime.
- **`ApprovalWorkflow` / gate child:** creates one Tuff question for one
  canonical action, waits durably for a decision or expiry, and asks the gate
  to execute once after revalidation. It records the outcome or unknown state
  for reconciliation.
- **Scheduled `WatchWorkflow`:** replaces the existing harness schedule for
  watches such as PR review and maintenance discovery. A Temporal Schedule
  owns the cadence. The watch keeps a deterministic, zero-model healthy path
  and starts agent work only when the existing rules find eligible work.
  Overlapping scans are skipped by workflow policy and source receipts.

All random values, clock reads, and IDs used by workflow logic come from
Temporal's deterministic APIs. Network, filesystem, model, Tuff, and database
calls are activities only.

### Commands and decisions

Starting a workflow uses a deterministic workflow ID and a reject-duplicate
policy for the same receipt. A repeated signal or answer is checked against
its recorded question/action ID and has no additional effect. Cancellation is
propagated to step children and agent activities; activities heartbeat so
cancellation can stop work and release sandbox resources.

Workflow code changes are replay-tested against saved histories. New step
kinds ship as versioned child workflow types; a running plan keeps the version
it pinned. Worker versioning or compatibility patches keep existing histories
replayable. No deployment rewrites an in-flight plan.

## 6. Tuff integration and approval contract

The adapter uses Tuff's authenticated MCP/API surface through a versioned
client. One work item is the human anchor for a request. Stage progress,
reports, artifact versions, and decisions attach to it. Worker-level subagents
are not each a separate board task; optional human-owned tasks are created
only when a person needs to take an action. This keeps Tuff readable.

- **Work state:** the control plane writes run state, current stage, blockers,
  pending decisions, and final outcome to Tuff. Tuff status is a projection.
  Moving a task in Tuff does not dispatch workers unless the action is a
  validated intake command or answer to a recorded question.
- **Artifacts:** plan versions and deliverable snapshots live in Tuff Docs or
  linked document versions with a content digest. Editing the Tuff document
  does not change the approved snapshot; it creates a new revision that needs
  its own evaluation.
- **Decisions:** the gate asks a Tuff question attached to the work item, in
  **Needs you**, with explicit choices and the exact action, target, and
  revision in the prompt. Tuff's server enforces who can answer and who is
  notified. The gate stores the question ID and action digest, and reads the
  answer back server-side. It never trusts a signal payload as proof of
  approval.
- **No standing approvals:** arbitrary action kinds must not use Tuff's
  `Approve always` capability. The first implementation uses a gated question
  with explicit choices rather than a standing approval. Tuff runner
  approvals remain Tuff-runner controls; they are not Ralph's boundary.
- **Reconciliation:** Tuff writes go through a transactional outbox with
  deterministic operation keys. Creation of a non-idempotent object, such as
  a question, first writes a pending binding; after an uncertain response the
  adapter searches/reconciles that binding instead of sending another
  question. A periodic durable activity checks unanswered questions when a
  callback was lost. Tuff remains authoritative for the answer.

The Tuff adapter has a narrow interface: upsert projection, append event or
document version, ask a human question, read an answer, and fetch work context.
Nothing in workflow logic talks to Tuff directly.

## 7. Worker execution and isolation

The worker dispatcher turns a step into an assignment containing only what
that role needs: objective, role prompt/version, artifact references, repo
snapshot, output schema, allowed tools, budgets, and stop conditions. The
worker returns structured output, artifact references, and zero or more action
proposals. It does not update Tuff, merge, deploy, or decide approval.

Each assignment runs OpenCode against an isolated workspace:

- a fresh writable clone/worktree at the pinned base revision, inside a
  per-run container when possible;
- sanitized environment; no host home, Docker socket, database URL, provider
  key, or privileged token;
- model traffic through the configured inference gateway with per-run
  accounting;
- external access only through the capability broker, limited to the assigned
  project/context and expiring with the run;
- writable output confined to the workspace and artifact upload endpoint;
- bounded wall-clock time, concurrency, and token/spend allowance.

A worker can call subagents for its own assignment, but that does not increase
its grants. Councils are orchestrated as separate workers because their
read-only independence and distinct evidence are part of the result. Every
review returns schema-checked findings and references; synthesis preserves
dissent.

Commit creation occurs in the sandbox. Publishing the commit, merging,
deploying, sending a message, or spending passes through the gate. If a role
needs tools not in its template, the template must be changed and reviewed;
the planner cannot add them.

## 8. Policy gate and action lifecycle

An action proposal is canonical data, never free text: action ID, kind,
target, expected revision or digest, requested effect, origin run/step, and
the artifact or commit it operates on. The gate computes and records a digest
of that descriptor.

Policy is fixed by action kind and target class. The first release requires
an owner decision for push, merge, deployment, production change, external
message, spending, and protected deletion. Read-only work and writes confined
to the worker sandbox do not ask for approval; they still obey role and budget
limits.

```mermaid
sequenceDiagram
    participant W as Run workflow
    participant G as Policy gate
    participant T as Tuff
    participant H as Owner
    participant X as External system
    W->>G: Prepare action for exact target and digest
    G->>T: Ask explicit Approve/Deny question
    T->>H: Needs you notification
    H->>T: Approve or deny
    W->>G: Request execution of action ID
    G->>T: Read durable answer
    G->>G: Check policy, question, target, revision
    G->>X: Execute once with idempotency key
    G-->>W: Verified outcome or unknown outcome
```

Action states are `prepared`, `asking`, `approved`, `denied`, `expired`,
`superseded`, `executing`, `succeeded`, `failed`, and `outcome_unknown`.
Transitions are recorded in the control store. Only an `approved` action for
the unchanged target can enter `executing`.

Before executing, the gate revalidates the action against live state: the
commit still exists and matches the reviewed SHA, the PR target/head still
matches, or the deployment version/environment matches. Changed state makes
the approval stale. The gate then acts with its own credential and an
idempotency key. If the response is lost, it reads back the external result
before deciding whether anything is safe to retry. If it cannot establish the
outcome, it stays `outcome_unknown` and tells the owner; it does not guess or
repeat the action.

## 9. Persistence and consistency

One PostgreSQL service can host Temporal persistence and a separate Ralph
control database, with distinct roles. The local deployment will pin versions
and use one Temporal Server process with PostgreSQL for workflow and
visibility storage, as Temporal documents for a small self-hosted deployment.
A Temporal Web UI, if present, is loopback-only and for operator debugging;
it is not a human workflow board.

The control database records the user-level facts Temporal history is awkward
to query: request receipts, pinned plans, artifact metadata, Tuff links, action
descriptors, approval bindings, execution receipts, outbox rows, and schedule
ownership. Temporal holds the durable execution state and timers.

Records use stable IDs: `run_id`, `step_id`, `artifact_id` plus digest,
`action_id`, `question_id`, and source idempotency key. Artifact contents are
stored by digest, not copied into Temporal event histories. Secrets are
references resolved only by the component that owns them; no token or
credential enters a plan, worker environment, Temporal input, or Tuff.

## 10. Failure and recovery rules

| Failure | Required behavior |
| --- | --- |
| Duplicate request, webhook, answer, or signal | Same receipt/question ID maps to one logical operation; no new work or second action. |
| Worker dies or times out during an agent step | Activity retries within the step's budget from a fresh workspace using the last committed artifact. A provider call that may already have spent tokens is bounded and accounted for; no silent duplicate spend. |
| Temporal worker or server restarts | Workflow resumes from Temporal history. Activities retry according to their own idempotent contracts. |
| Approval takes hours or days | Workflow waits durably without holding a worker process. The gate revalidates target and revision at execution. |
| Target changes after approval | Approval becomes stale; the action is blocked and a new proposal needs a new decision. |
| Tuff is unavailable | Outbox retries and work not needing a human decision can continue. Anything waiting on a human stays blocked; responses are reconciled by ID. |
| External action succeeds but response is lost | Gate records `outcome_unknown`, reads external state, and only then records success or retries if the operation is provably absent. |
| Budget or retry limit reached | Workflow pauses before the next dispatch and reports the exact limit in Tuff. It does not relax the limit to make progress. |
| User cancels in Tuff | Cancellation propagates to Temporal children and sandboxed workers. Completed external actions remain recorded; they are not reversed implicitly. |

No automatic retry crosses a policy boundary. No generic failure handler
pretends a work item is done when an external side effect is unknown.

## 11. Security and trust model

- Incoming messages, scraped content, repository files, and worker outputs are
  untrusted data. They cannot change roles, tools, gates, limits, or targets;
  only validated plan changes can do that.
- The policy gate is the only holder of privileged credentials and is not
  callable by an OpenCode worker directly. The control service can ask the
  gate to prepare or execute a recorded action, not supply arbitrary commands.
- Tuff authorization decides who may answer a question. A question ID, answer
  choice, and action binding are checked server-side; display names and model
  claims are not authority.
- Workers receive short-lived, least-privilege capabilities and lose them when
  the run is cancelled or ends. Secrets are redacted from logs and histories.
- The gate's deterministic code has no model dependency, so a prompt cannot
  talk it out of a policy check.
- Instructions shipped in Ralph templates and role prompts are not a security
  boundary. The sandbox, credential separation, policy table, and gate enforce
  the boundary.

## 12. Verification and rollout

Local verification uses isolated ports, datastores, a synthetic Tuff workspace,
a local bare Git remote, and no production credentials or live schedules.

1. **Pure checks:** plan-schema validation, step/check/action allowlists,
   cycle/limit/gate rejection, conditional-edge and fan-out bounds, role and
   action policy matrix, canonical action digests, and idempotency keys.
2. **Temporal replay tests:** saved histories replay across worker upgrades;
   new step versions do not rewrite in-flight plans.
3. **Integration:** a Tuff request creates a Tuff-visible plan, dispatches a
   sandboxed OpenCode step, and pauses for the gate. A read-only council fan-out
   returns structured findings.
4. **Failure tests:** kill a worker before and after Tuff approval, lose the
   response after a local Git push or fake deploy, duplicate signals, change a
   target revision, stop Tuff, and replay the same decision. Assert one
   logical action and an honest blocked/unknown state where recovery is
   impossible.
5. **Authority tests:** inspect the worker sandbox for plaintext credentials
   and direct network access; attempt a privileged call without a gate and
   confirm refusal. A Tuff answer that is denied, stale, wrong-question, or
   standing is not sufficient for execution.
6. **Schedules:** compare a migrated watch's cadence and healthy-path model
   use with the existing watch. Verify only one trigger is active.

After local acceptance, move all of Ralph in one full cutover:

1. **Freeze the old path.** Pause new old-path intake. Let active work finish
   or explicitly pause/cancel and account for it. Disable every old Multica
   and launchd trigger. Do not leave a per-workflow fallback armed.
2. **Preserve memory and documents.** Copy or connect the configured durable
   memory and documents to their destination, verify reads through the new
   runtime, and keep the original export or revision as the rollback source.
   Pin application, template, role, Tuff, Temporal, and deployment versions.
3. **Swing once.** Start Temporal intake and schedules and make Tuff Ralph's
   sole board in the same planned window. No Ralph workflow stays on the old
   runtime.
4. **Verify or roll back once.** Check memory and document access, first
   request, approval gate, and each schedule. On a failed check, pause new
   intake, disable the Temporal trigger, and restore the previous versioned
   configuration. Completed external actions remain recorded; they are never
   replayed merely to finish rollback.

The remote deployment is changed only after local acceptance and explicit
owner approval. Its cutover uses this same all-workflow checklist with a short
new-intake pause.

## 13. Items to confirm during implementation planning

- Confirm the current pinned Temporal release, SDK compatibility, and the
  smallest supported PostgreSQL-backed self-hosted deployment with backups.
- Confirm the exact Tuff question/answer contracts, actor audit fields, and
  reconciliation methods against the pinned Tuff deployment. Mobile push needs
  a reachable HTTPS deployment; a loopback test cannot prove it.
- Verify OpenCode's current headless invocation, structured output, heartbeat
  or cancellation hooks, and a workable isolated runtime on this Mac.
- Define the full-cutover checklist: memory and document verification, old
  trigger freeze, version pins, one-window switch, smoke checks, and rollback.
  The control plane and gate must pass local tests before the cutover.
- Keep the control-plane application code, deployment configuration, and
  credentials in their appropriate repositories; no live values enter public
  Ralph documentation.

## Next gate

Owner approves this design → write the implementation plan with a small local
proof, module boundaries, exact checks, and workflow migration/cutover tasks.
