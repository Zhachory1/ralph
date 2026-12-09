# Maintain stage brief

Read repository `AGENTS.md`, `agents/PRINCIPLES.md`, and the current PR/feature state. Operate only on
authorized work; do not discover or admit unrelated jobs from this issue.

Address actual review findings, failing CI, and merge conflicts on the existing
branch. Keep one writer; merge the fresh target base without rewriting history.
Run affected checks and confirm the final remote head after an authorized push.
Reconcile uncertain writes before retrying. Never merge or bypass branch protections.

After an automated review reports, do not push again unless a finding needs a fix:
skip nits and optional suggestions, and batch every needed fix into one push. A push
after the review needs a fresh automated review before merge. With publication
authority, resolve every review thread that is addressed or needs no change so none
is left unresolved at the merge decision.

After a fix or conflict resolution changes the PR head, save the new head and
check evidence, then update status to Review. An earlier review cannot approve
the changed revision.

Use the existing issue and a bounded saved native wakeup for remaining external
checks. Recurring review/maintenance discovery belongs to the two 15-minute
Autopilots after qualification, not an inner rapid polling loop.
When acceptance passes on the reviewed revision and required human merge/launch
decisions are fulfilled, record the evidence and move the issue to the workflow's
configured Done status. Otherwise retain the actual wait or blocker and its
continuation; keep unresolved provider or human decisions visible.
