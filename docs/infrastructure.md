# Infrastructure

The live local setup currently uses Multica below. The approved replacement
control plane is a Temporal-backed Ralph with Tuff as the human surface; its
isolated local proof and limitations are documented in the
[local proof guide](control-plane-local-proof.md). No live path has been cut
over.

The local setup uses upstream Multica v0.14.0 web/API images and PostgreSQL/pgvector,
pinned by digest in [the Compose stack](../compose/multica.yaml). The native daemon
executes OpenCode on the host. UI/API ports default to loopback 3001/8081; PostgreSQL
is internal. Separate `pgdata` and `uploads` volumes belong to `ralph-multica`.

```mermaid
flowchart LR
    Intake[Code-only GitHub intake] --> Board
    Board[Multica issue and workflow] --> Daemon[Upstream daemon]
    Daemon --> Runtime[OpenCode]
    Assets[Reviewed prompts and skills] --> Runtime
    Runtime --> Repo[Authorized repository worktree]
    Repo --> Evidence[Artifact and check evidence]
    Evidence --> Board
```

The handler saves evidence and updates issue status to hand off.
The shared handoff instructions reach the core roles through the importer's
agent `instructions` field. Multica 0.14 workflow steps configure the handler,
instructions, and next/back routes. The native issue update checks workflow
membership and routing but does not verify repository artifacts or a return
comment before persisting the status and dispatching the next handler.
The two-receipt check is the outgoing agent's responsibility before the status
write or terminal result; a direct status edit can bypass it.
[The importer](../bootstrap/multica_import.py) creates native workspace records;
it creates no schedules. Assigned-review and maintenance discovery use
standard-library host pollers and native Multica issue admission, not LLM scans
or a replacement dispatcher. Separate setup prepares unloaded 15-minute launchd
jobs. Both flows share one local admission lock and uncertain-write guard.
The lock does not cover operator status changes. Intake does not write issue
status when updating an existing job, including when new evidence dispatches
work on an idle Done issue.
Review intake stores a head/base snapshot for discovery and deduplication.
The review worker verifies the live revision separately without changing the
admission record or expanding its publication permissions.
Owner login and a registered OpenCode runtime remain required.

The [standard setup](../compose/MULTICA.md#standard-setup) keeps dedicated PR
and correspondence roles separate from the feature workflow.
It imports and binds three portable style skills through Multica. The host
does not need OpenCode plugins or a separate skill download.
Standard setup also binds reviewed archive skills using
[`agents/skill-bindings.json`](../agents/skill-bindings.json). The library
import uses the public asset inventory and ignores untracked local files.
The same map registers 20 portable skill briefs. Researcher, Writer, and
manual Chat Triage are private support roles without recurring triggers.

The code-only Gmail and Chat scans run on the host using `gws` with independent
private cursor and receipt state. They add no containers and do not start
recurring jobs by themselves. Only eligible new sources create native draft
or message-triage work.
Gmail intake goes to Correspondence, not a model-based Gmail Intake Agent.

The [local MCP bridge](../compose/MULTICA.md#connect-local-agents-to-ralph-over-mcp)
is a stdio process started by the client. It uses the existing Multica CLI and
can run one-PR intake with the same state directory as both pollers. It has no
listener, scheduler, or task queue; its private SQLite file holds submission
receipts, not task bodies.

The lightweight Chat Message Triage Agent runs only for an admitted message.
Standard setup provisions it and the Correspondence Agent without overwriting
existing role configuration. It prepares four unloaded host jobs and does not
create or activate model-driven intake Autopilots. The native Chat agents get
the reply policy from the owner-only setup config; the setting does not change
Google OAuth permissions.

The standard installer keeps one owner-only scan summary per launchd job.
The local `ralph status` command reads those summaries and the scheduler;
it needs no provider credentials or additional service.

[Optional Hindsight](../compose/HINDSIGHT.md) runs in a separate Docker
project for each Ralph setup home. A loopback MCP gateway separates reader
and writer keys. The native API and data volume stay inside that project;
Hindsight does not share Multica storage or start with Multica.
Optional decision handoffs attach two skills to existing native agents.
They add no task dispatcher, paid trigger, or credential provisioning.

- Startup and login: [Multica setup](../compose/MULTICA.md).
- Native handoffs: [workflows](workflows.md).
- Limits, rollback, and runtime checks: [operations](operations.md).
- Decision and acceptance evidence: [migration report](paperclip-to-multica-migration.md).
- Prior Hermes infrastructure: [historical reference](history/hermes-infrastructure.md).

The removed Paperclip database, gateway policies, adapter environment, and task
locks are not inherited security controls in Multica. Re-establish required
boundaries through the target's actual permissions and provider/repository controls.
