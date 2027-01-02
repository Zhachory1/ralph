# Implementation plan: Ralph Temporal local proof

- **Status:** Ready for implementation
- **Owner:** Zhach
- **Date:** 2027-01-01
- **PRD:** [Ralph as a durable, multi-workflow agent organization](2027-01-01-temporal-control-plane-prd.md)
- **Design:** [Ralph Temporal control plane](2027-01-01-temporal-control-plane-design.md)
- **Delivery boundary:** One local proof on this Mac. No remote Ralph changes,
  production credentials, real external writes, or Multica retirement.

## Outcome

One Tuff-originated work request enters Ralph, receives a validated
Temporal-backed plan, invokes a sandboxed worker, and reaches one gated
action. The action does not run until an explicit Tuff answer matches the
exact target and revision. Replaying a decision, restarting a worker, or
losing a response does not repeat the action.

This proves the control-plane seam first. It does not claim that every Ralph
workflow, role prompt, real deployment target, or full cutover is complete.

## Scope and ownership

- **Ralph repo:** control application, plan/policy models, Temporal
  workflows and workers, Tuff adapter, gate, sandbox runner, tests, and
  operator documentation under `ralph_control/`, `evals/`, and `docs/`.
- **Private shared-layer repo:** isolated local Temporal/PostgreSQL deployment
  definition and pinned images under `infra/temporal/`.
- **Existing local stacks:** leave `ralph-multica-*` and `mob-tuff-pilot-*`
  unchanged. The proof uses separate containers, database, ports, and a
  synthetic Tuff workspace. No real GitHub write or deployment action.
- **Public repo hygiene:** no instance URLs, owner emails, tokens, database
  passwords, host paths, or live identifiers. Examples use obvious
  placeholders.

## Design cuts for this proof

Keep the real boundaries but omit breadth that does not test the seam:

- Implement one template plan and one synthesized-plan validation path using
  registered mock-safe steps; do not port every existing Ralph workflow now.
- Run an OpenCode-compatible isolated worker command. Use a deterministic
  fixture worker for repeatable tests; a live model-backed run is separate
  and not required to prove authorization, durability, or plan validation.
- Use a local bare Git repository as the privileged target. It exercises the
  same action contract as a feature-branch push without touching GitHub.
- Use a synthetic Tuff owner and real Tuff MCP question/answer flow. Mobile
  push requires a reachable HTTPS deployment and remains a deployment check.
- No Temporal UI, no new message bus, no custom web app, no worker fleet
  autoscaling. Use one control worker, one agent worker, one gate process, and
  one local Temporal Server with PostgreSQL.

## Task graph

### Task 1 — Isolated services and state bootstrap

**What:** Add a pinned, loopback-only Temporal and PostgreSQL Compose project
for the proof, plus a `ralph_control` schema migration. Include health checks,
separate databases and roles for Temporal and Ralph control state, and
idempotent startup. The private infra README states how to start and stop it
without touching other projects.

**Acceptance:** `docker compose config --quiet` passes; Temporal health is
reachable on a dedicated loopback port; the control schema applies to a fresh
database and reapplication is safe. A second run leaves existing state alone.

**Validation:** Compose validation; service health; migration command and
schema assertions against real PostgreSQL.

### Task 2 — Plan, role, and action contracts

**What:** Add pure standard-library modules under `ralph_control/` for:

- canonical work requests and deterministic workflow IDs;
- the plan schema, validation, dependency ordering, limits, template registry,
  selector, and synthesized-plan status;
- role templates and allowed capability declarations;
- canonical action descriptors, digests, policy classes, decision validation,
  and idempotency keys.

A plan may use only registered steps/roles and cannot raise ceilings or remove
gates. A synthesized plan must be accepted before a non-read-only step.
Canonical actions cannot be modified after proposal without a new action ID.

**Acceptance:** Valid known-template and valid synthesized plans pass. Unknown
steps/roles, cycles, missing dependencies, denied capabilities, excessive
limits, missing gates, malformed or over-broad action updates, and denied or
stale decisions are rejected deterministically.

**Validation:** Offline unit tests written before each behavior change;
focused `python3 -m unittest` pass.

### Task 3 — Durable control store and Temporal workflow

**What:** Add the PostgreSQL repository for receipts, pinned plans, Tuff
links, actions, approval bindings, artifacts, outbox events, and execution
receipts. Add Temporal activities and workflows for a generic run:
record request, select/validate plan, wait for synthesized-plan acceptance,
execute an agent step, prepare a gated action, wait for a decision, execute
once, and record outcome. Use deterministic IDs and reject duplicate request
or workflow start.

**Acceptance:** One accepted request creates one workflow and one plan.
Temporal can resume after a worker restart. Starting the same receipt again
is rejected/no-op. Step state and receipts are queryable in PostgreSQL.
Workflow code is deterministic; all I/O is in activities.

**Validation:** Temporal Python SDK tests plus a real local Temporal/Postgres
run; replay check for a saved history; duplicate-start test; worker restart
test.

### Task 4 — Tuff adapter and explicit question contract

**What:** Add a Tuff MCP/API client through a narrow adapter. It can project a
work item/comment into the synthetic workspace, create an explicit choice
question tied to one action, read the durable answer, and reconcile an
uncertain question creation using a pending binding. It records the question
ID, expected choices, and action digest. It never treats `Approve always` or a
signal payload as approval; it uses an explicit question in **Needs you**.

**Acceptance:** A Tuff task displays the plan/progress summary and one exact
approval question. The adapter reads an owner answer with the right question
and choice. Wrong question, wrong choice, free text, agent attempt, stale
revision, or standing approval is rejected. A timeout after question creation
does not create a second question.

**Validation:** Adapter unit tests plus a real local synthetic Tuff workspace.
HTTPS/mobile push is explicitly not proven by a loopback run.

### Task 5 — Agent sandbox, capability boundary, and policy gate

**What:** Add an agent activity that prepares an ephemeral workspace and runs
the configured worker command with sanitized environment, bounded time and
output, no host secrets, and expired-on-finish capability. Return structured
artifact references and proposed actions only. Add a separate policy gate
process that owns the privileged local Git credential/remote path. It asks
Tuff for approval, revalidates exact commit/revision, and publishes the branch
once. Record verified success or `outcome_unknown`; reconcile the bare remote
before any retry.

**Acceptance:** The worker cannot modify the bare target without an approved
action or read privileged credentials/configuration. Approved push occurs once.
Denied, stale, wrong-question, and missing answers produce no change.
Lost-response and worker-kill scenarios either prove absence and retry safely
or stop honestly as unknown. The gate has no model dependency.

**Validation:** Authority tests, process-kill tests, local bare Git state
checks, and Tuff answer tests.

### Task 6 — Operator proof, checks, and review

**What:** Add a single reproducible local proof command and document exact
environment variables, startup/stop, state locations, test commands, and
limitations in `docs/operations.md` and a proof note. Run the project checks,
audit the diff for scope and secrets, address review blockers, then push the
implementation branch. Do not make a remote cutover.

**Acceptance:** The documented proof reaches one successful gated local action
after Tuff approval and one rejected path without an action. Tests pass from a
fresh checkout with synthetic values. No changes to existing Multica schedules
or remote services. The implementation remains opt-in and does not modify
Ralph's current production paths.

**Validation:** Focused unit and integration commands; Temporal replay;
process/authority tests; `git diff --check`; review; git status/push.

## Loop controls and stop conditions

- Use one implementation branch and keep the proof in one reviewable vertical
  slice. If the diff exposes a design mismatch that adds a new trust boundary,
  required service, or provider dependency, pause and revise the design rather
  than hiding it in the patch.
- If a check fails three times for the same cause, stop editing and diagnose
  the shared root cause before another attempt.
- Stop and report a blocker if Tuff cannot produce a server-authorized,
  revision-bound answer in the synthetic workspace, or if the gate cannot be
  isolated from the agent worker without host credentials. Do not substitute a
  mock authority check for that seam.
- Do not use paid model calls, live GitHub writes/merges, production
  credentials, or deployment commands as proof shortcuts.
- After implementation, review actual changed files and tests against this
  plan. Preserve the local-only boundary until the owner approves a remote
  cutover.

## Verification summary

Required before push:

```sh
python3 -m unittest discover -s evals -p 'test_*.py'   # existing offline checks
python3 -m unittest discover -s evals -p 'test_control_*.py'  # new pure checks
# project-specific Temporal/worker/integration checks, recorded exactly
sh infra/temporal/compose.sh config                      # private infra repo
git diff --check
```

Live local service checks and any unavailable checks must be reported as
such. Passing fixtures alone is not proof of the Tuff/gate seam.
