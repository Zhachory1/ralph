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

## Handoff and closeout

1. **Send:** On the work issue, name the authoritative brief (link and revision
   when available), destination repository and expected delivery form (such as
   a pushed commit or PR), receiving agent or workflow role, and exact return
   issue and thread (issue ID plus parent comment ID, or explicitly top-level).
   For non-repo work, state the equivalent destination, form, and stable
   artifact identifier to return. Record the next status or saved wakeup.
2. **Receive:** Before starting, read the full authoritative brief and reconcile
   the handoff with the current issue and delivery instructions. If they conflict
   or required details are missing, confirm the intended delivery with the
   authorized owner before proceeding. An attachment on a child issue is not a
   substitute for an explicitly requested repo delivery.
3. **Close:** First verify that the intended recipient can retrieve the exact
   artifact at the stated destination. Read the remote ref/PR and head SHA, or
   read back the equivalent document revision, attachment, or published result.
   Then post one result or blocker in the named return thread, with the exact
   revision or PR link (or equivalent artifact ID), verification, and the next
   decision or action. Read back the comment in the named return thread and
   retain its ID with the artifact reference in the work issue's handoff brief.
   On a same-issue return, the posted comment itself is that record; don't post
   a second acknowledgement just to repeat its ID.

If either receipt is missing, do not advance or mark the handoff complete.
Report the blocker in the named return thread if reachable and keep the work
open. Reconcile uncertain writes by reading back before retrying. A local-only
artifact, a child-only comment when the return thread is elsewhere, and a
finished run do not satisfy closeout. Use the existing status handoff or one
authorized targeted notification when needed; don't add a mention or wakeup
that duplicates a dispatch. Keep all required owner approvals.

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
