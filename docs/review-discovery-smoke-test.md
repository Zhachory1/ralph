# Assigned-review smoke-test fixture

This documentation-only change is a controlled input for PR review discovery.
It changes no runtime code, dependencies, credentials, or configuration.
The test PR is not intended to merge.

## Expected observations

- Discovery selects a direct review request, not a PR assignee.
- Review evidence identifies the exact PR head that was inspected.
- Repeated discovery reuses tracked work rather than creating duplicate reviews.
- Report-only delivery produces an internal report, not a GitHub review.

## Limits

Creating this fixture does not prove discovery, review delivery, deduplication,
or scheduled execution. Those outcomes need separate live evidence within an
authorized execution allowance.
