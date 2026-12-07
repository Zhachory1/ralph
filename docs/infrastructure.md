# Infrastructure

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
[The importer](../bootstrap/multica_import.py) creates native workspace records;
it creates no schedules. Assigned-review and maintenance discovery use
standard-library host pollers and native Multica issue admission, not LLM scans
or a replacement dispatcher. Separate setup prepares unloaded 15-minute launchd
jobs. Both flows share one local admission lock and uncertain-write guard.
The lock does not cover operator status changes. Intake does not write issue
status when updating an existing job, including when new evidence dispatches
work on an idle Done issue.
Owner login and a registered OpenCode runtime remain required.

The [standard setup](../compose/MULTICA.md#standard-setup) keeps dedicated PR
and correspondence roles separate from the feature workflow. It prepares
unloaded PR jobs and paused, triggerless Gmail and Chat Autopilots; it does not
create another queue or claim a provider spending limit.

The [local MCP bridge](../compose/MULTICA.md#connect-local-agents-to-ralph-over-mcp)
is a stdio process started by the client. It uses the existing Multica CLI and
can run one-PR intake with the same state directory as both pollers. It has no
listener, scheduler, or task queue; its private SQLite file holds submission
receipts, not task bodies.

The native Chat Triage Agent uses GPT-5.4 mini; it triages selected Google Chat
sources before the Correspondence Agent. Standard setup provisions these roles
without changing the core importer or overwriting existing role configuration.
The `run_only` Autopilot is paused with zero
triggers. Existing Google credential scopes do not change. Checkpoint metadata
belongs on an existing native control/verification issue, not in public Git.
Read-only probes leave that checkpoint unchanged under the
[triage task policy](../agents/autopilots/chat-triage.md#admission-and-checkpoints).

- Startup and login: [Multica setup](../compose/MULTICA.md).
- Native handoffs: [workflows](workflows.md).
- Limits, rollback, and runtime checks: [operations](operations.md).
- Decision and acceptance evidence: [migration report](paperclip-to-multica-migration.md).
- Prior Hermes infrastructure: [historical reference](history/hermes-infrastructure.md).

The removed Paperclip database, gateway policies, adapter environment, and task
locks are not inherited security controls in Multica. Re-establish required
boundaries through the target's actual permissions and provider/repository controls.
