# Target workflows

These are proposed native-Multica workflows. No agents, triggers, or external
connections have been activated by this branch.

## Feature delivery

Use one issue through `PRD -> Design Plan -> Implement -> Review -> Maintain`.
Configure handlers, forward transitions, and backward rework edges using upstream
Project Workflows. A successful run does not advance status by itself.

| Stage | Brief | Typical source role |
| --- | --- | --- |
| PRD | [prd.md](../agents/stages/prd.md) | Product Owner and Technical Writer |
| Design Plan | [design-plan.md](../agents/stages/design-plan.md) | CTO or Software Engineer |
| Implement | [implement.md](../agents/stages/implement.md) | Software Engineer |
| Review | [review.md](../agents/stages/review.md) | Code Reviewer; scoped QA/security input |
| Maintain | [maintain.md](../agents/stages/maintain.md) | Software Engineer or DevOps Engineer |

Save the exact artifact revision and next action on the same issue before a status
move. Return rejected work to its owning stage. Use an actual saved Issue Wakeup
for external waits; a comment about future work is not a continuation.
Keep existing required human product/design/merge gates until the owner adopts
a replacement policy. Do not add manager acceptance for ordinary in-scope handoffs.

## PR loops

One review scan and one maintenance scan run every 15 minutes after qualification.
The target cron is `*/15 * * * *` in UTC, not an enabled schedule in this checkout.
Keep one writer per PR, bind checks/reviews to the exact head, and deduplicate
repeated triggers. Native GitHub PR visibility does not authorize publication.
Keep substantive maintenance on the existing issue and use bounded wakeups there.

## Chat and email

Qualify only selected chat channels. Gmail remains integration work: keep the
existing Desktop OAuth client, private runtime preferences, and same-day timing
from `reply soon` label application in `America/New_York`.
Draft validation precedes explicitly enabled autonomous sending; the final
behavior must not require per-email approval.

The [report](paperclip-to-multica-migration.md) defines the full acceptance cases.
Original [feature prompt sources](../agents/reference/feature-delivery/) and
[Hermes workflows](history/hermes-workflows.md) remain reference material only.
