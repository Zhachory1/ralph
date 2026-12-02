# Infrastructure

The target uses Multica's upstream web/API/database services and its daemon to
execute OpenCode on an approved always-on host. This repository supplies agent
assets and migration guidance; it supplies no active runtime or Compose stack.

```mermaid
flowchart LR
    Board[Multica issue and workflow] --> Daemon[Upstream daemon]
    Daemon --> Runtime[OpenCode]
    Assets[Reviewed prompts and skills] --> Runtime
    Runtime --> Repo[Authorized repository worktree]
    Repo --> Evidence[Artifact and check evidence]
    Evidence --> Board
```

The handler saves evidence and updates the issue status to hand off. Credentials,
runtime registration, spend enforcement, and global pause behavior require
qualification on the selected versions; this diagram claims none of them work yet.

- Setup prerequisites: [Multica preparation](../compose/MULTICA.md).
- Proposed handoffs: [workflows](workflows.md).
- Limits, rollback, and runtime checks: [operations](operations.md).
- Decision and acceptance evidence: [migration report](paperclip-to-multica-migration.md).
- Prior Hermes infrastructure: [historical reference](history/hermes-infrastructure.md).

The removed Paperclip database, gateway policies, adapter environment, and task
locks are not inherited security controls in Multica. Re-establish required
boundaries through the target's actual permissions and provider/repository controls.
