# Maintenance flow fixture

This isolated fixture exercises a PR maintainer against real CI, feedback and a
merge conflict. It is test-only and must not merge into a product branch.

## Contract

- `health` must be `ok`. CI enforces this invariant.
- `message` is free-form until a reviewer requests a specific value.
- `notes` records branch intent. If `head-intent` conflicts with `base-intent`,
  preserve both as `head-intent+base-intent`.
- Keep exactly these three fields.

The maintainer may change only `state.txt` for repairs. Do not change this
contract or the workflow to bypass a failure. Preserve fields unrelated to the
current repair, run the affected check, and verify the published head.

The PR targets `test/maintenance-flow-base` from `test/maintenance-flow`.
Only those fixture branches may change during the test. Leave the PR unmerged.
