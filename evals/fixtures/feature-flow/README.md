# Feature workflow fixture

This test-only base prepares real CI for a native feature-workflow pilot.
`test/feature-flow` targets `test/feature-flow-base`. Keep the fixture PR
unmerged unless the owner explicitly authorizes its merge and acceptance.
Do not write production, default, or migration branches.

The base contains no implementation of the proposed source-summary command.
The native engineer owns `bootstrap/asset_summary.py`,
`evals/test_asset_summary.py`, and the feature changes to the root `README.md`.
The `feature-fixture` check runs the real offline suite and CLI on the exact
PR head. Do not weaken the check, skip tests, or replace missing setup with
invented success. The workflow uses a pinned checkout action and a read-only
token without persisted checkout credentials. It runs only for the same-repo
`test/feature-flow` head, and its whitespace check covers the committed PR
range.

## Controlled rework

The approved pilot design calls for one explicit, low-risk documentation
acceptance gap on the first reviewable feature head: the README describes the
command and source-only counts but initially omits its failure behavior.
The implementation must disclose that known fixture gap rather than claim all
acceptance criteria are met. The independent reviewer checks the actual diff
against the requirements and owns its verdict. If changes are requested, the
engineer completes the missing explanation and obtains fresh-head review.
Do not manufacture findings or provider review events.

After the corrected head is reviewed and its writer has finished, the fixture
base writer may change the root README heading from `## Local checks` to
`## Offline checks`. The feature branch changes that same heading to
`## Source asset summary and local checks`, producing a real fixture-only
conflict. Maintenance merges the fresh base, preserves both intents as
`## Source asset summary and offline checks`, validates, and returns the changed
head to independent review. Apply this stimulus only once.

Keep native board identifiers, account addresses, private preferences and
credentials out of public files, commit messages and PR text. Native issue
linking does not require a public board key.
