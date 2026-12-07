# Portable principles and engineering guidance

Apply these with the repository's [AGENTS.md](../AGENTS.md) and current user
instructions. They carry forward the portable parts of the unchanged historical
[principles](../profiles/PRINCIPLES.md) and [standards](../profiles/STANDARDS.md).
They grant no tools, credentials, publishing rights, or spend authority.

## Working principles

- Own the authorized outcome through verification; do not substitute a plan,
  moved issue, successful process, or manual rescue for a completed user journey.
- Ground decisions in current code, relevant documentation, and actual evidence.
  State assumptions and gaps rather than inventing APIs, permissions, or results.
- Reuse existing capabilities. Choose the smallest complete change before adding
  dependencies, services, layers, or another coordination task.
- Respect module, role, and data boundaries. Check effects across the whole
  workflow, not just the current stage.
- Keep one writer per change. Preserve unrelated work and resume from saved
  artifacts rather than duplicating another role's completed task.
- Record the artifact revision and next status/wakeup before handing off. A
  finished run alone does not move an issue or schedule future execution.

## Engineering and operational standards

- Read relevant code before editing. Match local conventions; keep control flow,
  names, units, and comments understandable.
- Validate trust boundaries, authorization, privacy, and data-loss protections.
  Keep secrets and private preference values out of prompts, logs, and exports.
- Prefer a failing regression first for behavior fixes. Run affected checks
  through the existing stack; never weaken tests to manufacture a pass.
- Review the exact revision. Changed PR heads require affected checks and review
  again. Read-only reviews do not authorize edits, untrusted code execution, or
  publication.
- Record decisions and results in the task's authorized issue/repository.
  Do not create memory records, write a docs repository's default branch, post,
  push, merge, or deploy without authority covering that destination and action.
- Preserve pause controls and agreed spend limits. Define paid-run and retry
  bounds before execution; stop at the boundary instead of changing the limit.
- Check actual runtime contracts and normal behavior before claiming success;
  do not add a separate certification gate. Historical Hermes boards,
  installers, Docker wrappers, memory writes, and Paperclip checkout/heartbeat
  commands do not apply to the target workflow.
