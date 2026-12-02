# Infrastructure

The local setup uses upstream Multica v0.14.0 web/API images and PostgreSQL/pgvector,
pinned by digest in [the Compose stack](../compose/multica.yaml). The native daemon
executes OpenCode on the host. UI/API ports default to loopback 3001/8081; PostgreSQL
is internal. Separate `pgdata` and `uploads` volumes belong to `ralph-multica`.

```mermaid
flowchart LR
    Board[Multica issue and workflow] --> Daemon[Upstream daemon]
    Daemon --> Runtime[OpenCode]
    Assets[Reviewed prompts and skills] --> Runtime
    Runtime --> Repo[Authorized repository worktree]
    Repo --> Evidence[Artifact and check evidence]
    Evidence --> Board
```

The handler saves evidence and updates issue status to hand off.
[The importer](../bootstrap/multica_import.py) creates native workspace records;
it does not schedule jobs or replace Multica dispatch. Owner login and a registered
OpenCode runtime are required for the import, not a separate certification process.

- Startup and login: [Multica setup](../compose/MULTICA.md).
- Native handoffs: [workflows](workflows.md).
- Limits, rollback, and runtime checks: [operations](operations.md).
- Decision and acceptance evidence: [migration report](paperclip-to-multica-migration.md).
- Prior Hermes infrastructure: [historical reference](history/hermes-infrastructure.md).

The removed Paperclip database, gateway policies, adapter environment, and task
locks are not inherited security controls in Multica. Re-establish required
boundaries through the target's actual permissions and provider/repository controls.
