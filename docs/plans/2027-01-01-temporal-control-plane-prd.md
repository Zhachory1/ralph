# PRD: Ralph as a durable, multi-workflow agent organization

- **Status:** Draft for owner approval
- **Owner:** Zhach
- **Last updated:** 2027-01-01
- **Related architecture:** MOB (`Zhachory1/agent-stack`, private)
- **Supersedes:** the paused Ralph–Tuff Multica approval pilot

## Problem

Ralph should accept general work requests, choose a workflow the organization
already knows, or assemble a suitable one on the spot. That work can involve
project managers, engineers, SREs, finance and operations roles, writers, and
councils of specialized reviewers. Today, Ralph's live orchestration is tied
to Multica. Multica can run agents and track issues, but it cannot enforce the
approval boundary Ralph needs when Tuff is the human-facing board.

Tuff's built-in runner does not cover Ralph's full use cases: adaptive
workflows, role handoffs, parallel councils, recurring watches, and long waits
for human decisions. Replacing one task runner with another would recreate the
same limitation. We need one execution control plane underneath all of Ralph's
workflows, with Tuff as the single place where people see and approve work.

## Why this matters

- A request that does not match a predefined pipeline should still get a
  sensible, bounded plan rather than being forced into a feature template or
  handled manually.
- Long work must survive crashes, restarts, slow approvals, and failed workers
  without losing context or repeating external actions.
- More autonomy is useful only if workers cannot exceed the authority the
  owner granted. Approval must be enforced by the system, not by instructions
  inside an agent prompt.
- Maintaining two orchestration models and two sets of schedules creates
  duplicate triggers, unclear ownership, and operational burden.

## Target user and baseline

**Primary user:** Zhach, acting as the sole accountable owner and operator.
**Secondary consumers:** the worker roles and future agent organizations that
need a stable work and decision boundary.

Today Ralph runs locally on Multica and OpenCode, with separate PR watchers and
intake jobs; another Ralph deployment is doing production work on a server.
The local environment may be changed and tested without affecting that remote
deployment. Tuff has been exercised locally for revision-bound MCP approvals,
but it is not yet Ralph's board or execution surface.

## Goals

| Goal | What success looks like |
| --- | --- |
| One generic work intake | A verified request can enter Ralph from Tuff without the owner deciding which orchestrator or project workflow handles it. |
| Select or compose a workflow | Ralph chooses a versioned template or produces a validated plan from approved steps, roles, and policies. The choice and plan are visible in Tuff. |
| Durable execution | Work survives restarts, lost responses, delayed human decisions, and worker failures without losing state or duplicating side effects. |
| Specialist organization | Ralph dispatches bounded work to the right roles and councils, including parallel review and synthesis, and collects their artifacts. |
| One human surface | Tasks, documents, chat, run summaries, and approvals live in Tuff. There is no second human-facing board. |
| Enforced authority | Workers cannot push, merge, deploy, spend, or perform another privileged action until the policy boundary authorizes that exact action. |
| Bounded cost and blast radius | Every run has explicit limits, stop controls, escalation paths, and an auditable record of work and decisions. |

## Non-goals

- Running Ralph's workflows on Tuff's built-in runner or retaining Multica as
  a permanent second orchestrator.
- A mixed-orchestrator transition or per-workflow rollout. Ralph moves to its
  Temporal control plane in one full cutover after memory, documents,
  workflows, and versioned configuration are ready.
- Replacing Tuff's board, docs, chat, or approval UX with a Ralph UI.
- Letting a generated workflow execute arbitrary code, invent tools, grant
  credentials, or remove required approval gates.
- Rewriting Ralph's existing prompts, role knowledge, and stage workflows from
  scratch. They are inputs to the new control plane where they still fit.
- Bringing Ameli, SCUM, or other MOB organizations into Ralph's runtime in this
  release. Shared contracts may be designed for future use.
- Autonomous production merges or deployments without the applicable human
  decision. Approval graduation may be considered separately.
- Changing the remote Ralph deployment before local acceptance and explicit
  rollout approval.

## Constraints and settled direction

- **Temporal is Ralph's execution control plane.** Durable workflow state,
  scheduling, retries, timers, parallel child work, and waiting for decisions
  belong there.
- **OpenCode remains the worker runtime** unless a concrete worker need cannot
  be met by it.
- **Tuff is the sole human-facing board and approval surface.** Tuff can
  collect a decision; Ralph's policy boundary enforces it.
- **Execution truth and human truth have separate owners.** Temporal owns what
  is running, what ran, and what happens next. Tuff owns the visible work item,
  documents, conversation, and the owner's recorded decision.
- **A workflow is data, not generated code.** Adaptive planning produces a
  bounded plan using known step types, role templates, and policies.
- **Authority cannot be composed.** A new plan inherits fixed organizational
  controls; the planner cannot add a privileged tool or waive a gate.

## Primary outcome and success criteria

**Primary outcome:** Ralph handles a representative set of requests spanning
Feature Delivery, ML Experiments, Incident Management, Investigation/Spike,
existing PR watches, and at least one unfamiliar request. Each request is
routed or planned, executed through the right roles, and brought to its next
human decision or deliverable without manual orchestration or an unapproved
external action.

Launch measures:

- **Correct routing and valid plans:** Every accepted request has a recorded
  routing decision and one validated plan. Synthesized plans use only
  registered steps, roles, and tools.
- **Authority:** Zero unapproved pushes, merges, deployments, spending, or
  external messages. Every privileged action can be traced to a decision that
  names the exact artifact or revision acted on.
- **Recovery:** Repeated delivery, worker death, control-plane restart, and a
  decision arriving after a long delay produce one logical outcome, not
  duplicate actions.
- **Usefulness:** At least 80% of approval requests are approved rather than
  rejected, with low edit distance for routine action types. Track this by
  action type; do not average away a noisy category.
- **Cost and operation:** Every run respects its configured limits. After
  cutover, routine maintenance stays below one hour per week.
- **Visible control:** For any active run, the owner can see the selected
  workflow, current step, responsible role, pending gates, artifacts, spend,
  and a plain-language reason the run is waiting or stopped.

Measure from Temporal histories, the policy gate's audit record, Tuff
decisions, worker run artifacts, and inference cost records. Fault-recovery
claims require deliberate failure tests, not only happy-path runs.

## Key features

### 1. Generic work intake

Ralph accepts a work request from a verified owner in Tuff or from an
approved event adapter. It records or refuses every request with a stated
reason, acknowledges accepted work in Tuff, then routes it. Raw external
content is not automatically a command. An owner request in Tuff carries the
authenticated human identity; an external message or feed must be promoted
through an explicit policy before it can start work.

### 2. Workflow library and adaptive planner

Versioned workflow templates cover recurring kinds of work, including Feature
Delivery (PRD through deployment), ML Experiments, Incident Management, and
Investigation/Spike. Each declares stages, dependencies, role templates,
artifacts, acceptance evidence, defaults, and mandatory approval points.

For work that does not fit, Ralph composes a plan from approved building
blocks. The plan appears in Tuff with its proposed steps, roles, expected
outputs, limits, and gates. Read-only investigation may begin within budget
while the plan is reviewed; any write, spending, or external action waits for
the owner's approval of the plan. A plan is revisioned; changing its scope or
gates requires the applicable review.

### 3. Worker roles and councils

Role templates define a specific job, required inputs, allowed outputs, tools
or capabilities, runtime, model tier, limits, and completion evidence. Roles
include project management, engineering, SRE, finance, operations, writing,
and review. Only add a role when it has distinct responsibilities or evidence.

A stage can fan out to a council of specialized subagents for artifact, code,
security, or operational review. Each returns structured findings with
evidence. A synthesis step records consensus and dissent. Councils inform a
stage; they do not grant authority or replace an owner decision.

### 4. Durable orchestration

A run is a durable workflow with explicit steps, dependencies, parallel work,
timeouts, and child work. Workers receive a scoped assignment, not the whole
organization's credentials. Retries are bounded and distinguish a retryable
execution failure from a rejected decision or a permanently invalid action.
Changing a plan, cancelling work, or resuming after an outage produces an
explicit state transition.

Recurring work continues to exist as scheduled workflows where appropriate.
Existing PR review and maintenance discovery preserve their cadence and
zero-model healthy path. A schedule has one owner; enabling its replacement
must remove the old trigger in the same change.

### 5. Tuff as the human surface

Tuff carries the canonical work item, documents, comments, chat steering, and
approval cards. A worker's status report appears on the work item. Detailed
execution history may be linked from Tuff without copying the whole run log
there. Tuff updates are idempotent and reconciled after an outage.

An approval request states what will happen, the exact target or revision,
why it is needed, and what will happen if denied. Approval, denial, expiry,
cancellation, replacement, and out-of-band changes are recorded. The owner
can pause or cancel active Ralph work from Tuff; cancellation never pretends
that an already completed external action did not happen.

### 6. Policy gate and least privilege

The control plane, not the worker, holds privileged access. Ordinary workers
and council reviewers cannot push to protected branches, merge, deploy,
change production configuration, spend money, send external messages, or
delete protected data. They produce changes and proposals inside an isolated
workspace.

The decision to perform a constrained action is evaluated against fixed
policy and, when required, a verified human decision from Tuff. The decision
must match the action type, target, and exact revision or artifact. A later
edit invalidates the approval. Execution happens once even if the result
message is delayed. Every attempt and outcome is auditable.

### 7. Limits, observability, and safe stops

Every plan declares limits for time, concurrency, model usage or spend,
retries, and any sensitive data boundary. Approaching a limit is visible in
Tuff; reaching a hard limit pauses work before the next dispatch. Repeated
worker failure, an unavailable model, a rejected gate, or an authority
mismatch leaves the run blocked with a concrete reason and next action rather
than looping.

## Key flows

```mermaid
flowchart TD
    U[Owner submits a request in Tuff] --> I[Intake records request]
    I --> C{Known workflow or new plan?}
    C -->|Template| P[Validated versioned plan]
    C -->|Adaptive| D[Draft plan from approved building blocks]
    D --> G[Owner reviews plan before non-read-only work]
    G --> P
    P --> W[Durable execution dispatches scoped workers]
    W --> R[Councils review artifacts in parallel]
    R --> Q{Privileged action or decision?}
    Q -->|No| W
    Q -->|Yes| A[Tuff Needs you approval]
    A -->|Approved exact revision| X[Policy gate performs action once]
    A -->|Denied or stale| B[Blocked or return for rework]
    X --> W
```

The diagram separates planning, work, advice, and authority. A worker or
council can propose an outcome but cannot cross the policy gate into a
privileged action.

### Representative journeys

1. **Feature delivery:** A feature request selects the Feature Delivery
   template. Product, design, implementation, review, council, and deployment
   stages produce their artifacts and stop at the required owner decisions.
   A push, merge, or deploy happens only through the gate.
2. **Incident:** An alert opens or attaches to an incident run. Triage and
   mitigation are time-bounded. Diagnostics may run automatically; changing
   production, rolling back, or notifying people follows the incident policy.
   The post-incident record includes decisions, timeline, and follow-ups.
3. **Investigation/Spike:** An uncertain request runs read-only investigation
   under a budget, consults relevant specialists, and produces a recommendation
   and evidence. Follow-up implementation is a separately approved transition.
4. **New workflow:** An unfamiliar request produces a plan with known steps and
   roles. The owner sees what is automatic, what needs approval, and what it
   will cost before authorizing execution.
5. **Failure and recovery:** A worker dies during a step or the owner approves
   after a long delay. The workflow resumes or compensates without duplicate
   work. A changed artifact invalidates the old approval.

## Rollout and cutover

1. **Local proof:** Build and test on this Mac in an isolated setup. Do not
   modify the remote deployment, production credentials, or existing live
   schedules by accident.
2. **Cutover readiness:** Every Ralph workflow is available in the Temporal
   path. The configured memory and documents are copied or connected and
   verified readable from their destination. Role, template, application, and
   deployment versions are pinned. Active work is drained or explicitly
   paused, and no old trigger remains armed for the cutover window.
3. **One full cutover:** Disable all old Ralph intake and schedules, start
   Temporal intake and schedules, and make Tuff Ralph's sole board in one
   coordinated operation. Every Ralph workflow moves together; there is no
   mixed operation where some workflows remain on Multica.
4. **Post-cutover verification:** Confirm memory and document access, task
   visibility, schedule cadence, one active trigger per schedule, and the first
   accepted request through the normal gates. Multica is retired.
5. **Remote rollout:** Only after local acceptance and explicit owner approval
   for the deployment change. The remote move uses the same full-cutover
   checklist, with a short period in which new intake is paused.

If cutover fails, pause new intake and disable the Temporal trigger before
restoring the previous configuration. Memory and document originals remain
available as the rollback source. Already queued or running work is drained or
accounted for, and completed external actions are not silently repeated.

## Risks and tradeoffs

- **Adaptive workflows can spiral.** Bound step count, fan-out, retries,
  duration, and cost; require human review for new plans before privileged
  work; make limits part of the plan.
- **Temporal adds infrastructure.** Operate one lean pinned deployment and
  keep heavy maintenance out of the default path. The durability and recovery
  benefit must exceed its operational cost.
- **Two truths can drift.** Tuff and Temporal have distinct ownership. Define
  one-way reconciliation and idempotent updates; never let either side's
  absence of a record mean the other did not act.
- **Councils can become role-play.** Use them where independent review reduces
  real risk. Structured evidence, bounded findings, and targeted specialists
  matter more than persona count.
- **Workers may escape through credentials or the host.** Isolation and
  delegated credentials are launch requirements, not prompt conventions.
- **Untrusted input can attempt to steer agents.** Treat messages, web pages,
  and worker outputs as data. Only the plan/policy layer can change authority.
- **A full cutover has a wider failure radius.** Preserve memory and documents
  as verifiable rollback sources, pin versions, quiesce old intake, and test
  the whole switch locally before making it on the remote deployment.

## Open questions for the design

- What are the mandatory approval classes and the default limits per workflow?
- Which Tuff API/MCP operations are supported by a stable adapter contract,
  and how are decision delivery and reconciliation handled?
- How is the policy gate isolated from workers, and how are credentials
  released or actions executed without handing them to a worker?
- What deployment shape for Temporal and its datastore gives sufficient
  durability on the local host with acceptable upkeep?
- How much execution detail should be visible in Tuff, and what links back to
  the audit record?
- Which existing Ralph prompts and workflow stages transfer unchanged, and
  which need adaptation to scoped roles and explicit gates?

## Next gate

Owner approves this PRD → write the design document covering the Temporal
workflow model, worker isolation, Tuff adapter, policy gate, migration
boundary, and verification strategy → implementation plan → local proof.
