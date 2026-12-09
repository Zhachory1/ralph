# Implement stage brief

Read repository `AGENTS.md`, `agents/PRINCIPLES.md`, current requirements, and the Design Plan revision.
Use one scoped branch/worktree and one writer. Inspect existing code before
editing; preserve unrelated changes.

Reproduce bugs, add focused regressions, and implement the smallest correct fix.
Run the existing affected checks and report actual failures and unavailable checks.
Fetch/merge the target base safely before an authorized PR push; do not rebase
published history, force-push, or merge a PR.

In Fleet-scored repositories (ROKT/*), open a PR in this order. Write the PR body first,
from the repository's PR template, with every line its validator requires. In op3
that is a Change Classification `Bucket:`, one `Class: X0-X4 - <reason>, in <lane>`
line, a `Measurement:` line under Why, an `Adversarial review:` line naming a second
agent's findings with fixed / not fixed / won't fix answers (or no findings), a
`Pre-open review` section with `Opener review: ran` or `not run`, and either
`Feature flags: <key>, expires <date>, cleanup <PR or date>` or
`Feature flags: none because <reason>`. Check the body with the default branch's
validator, not the branch copy; in op3:
`git fetch origin master && git show origin/master:scripts/check-pr-fleet-readiness.py > /tmp/v.py && python3 -I /tmp/v.py < body.md`.
Commit everything and push the branch once; do not open the PR yet, not even as a
draft. Wait until every check on the pushed commit has passed, including required
Buildkite checks: the commit status must read success and no check run may be pending
or failed. If one fails, fix it, push, and wait again. Only then run
`gh pr create --body-file body.md`, ready for review. If a required check only starts
after opening, flag that on the issue rather than skipping it. After the automated
reviews report, do not push again unless a finding needs a fix, batch the fixes into
one push, and resolve every review thread before the merge decision.

Save the commit/artifact, test evidence, assumptions, and remaining gaps on the
same issue. Publish only within granted authority. Update status to Review when
the implementation is ready; do not call a local pass a deployment.
