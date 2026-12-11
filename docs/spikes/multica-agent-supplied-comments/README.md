# Multica patch: agent-supplied issue comments

This directory archives a tested candidate patch for [Multica](https://github.com/multica-ai/multica). It is not part of Ralph’s installer or deployed stack.

[multica.patch](multica.patch) modifies Multica source, tests, and documentation. It is distributed under the accompanying [Multica License](LICENSE) and [NOTICE](NOTICE), separate from Ralph’s MIT license.

## Apply and verify

The patch was tested against Multica commit
[`6a047394508dab39ffe106e902ead09eb4055238`](https://github.com/multica-ai/multica/commit/6a047394508dab39ffe106e902ead09eb4055238). The original local implementation commit was `b34de26912d3d45e11a6a2b0ac98d264564ac8bc`.

From a checkout of the Multica base revision, run:

```sh
git apply --check /path/to/multica.patch
git apply /path/to/multica.patch
```

The patch adds a dedicated `multica issue comment add-agent-supplied` command using a member session. It marks the comment as `agent_supplied`, returns the same comment ID on identical retries, and checks a reply’s parent revision and open thread in the same transaction as the write. A caller can also supply the issue revision. An older server fails closed; the command never falls back to the ordinary comment endpoint.

In an isolated PostgreSQL 17 test, the rebuilt CLI recorded one reply and returned its original ID on replay. It created no run, steering receipt, or wakeup receipt with owner-filtered and unfiltered waits armed. A direct owner reply still activated the approval wait. Tests also covered stale and foreign parents, concurrent thread resolution and wakeup registration, completion reconciliation, and servers without the endpoint.

- Passed: `make sqlc`, migrations against an empty database, `bash scripts/test-go.sh --race`, frontend typecheck, lint, visual-token checks, and focused comment UI tests.
- The broader frontend suite hit timeouts in the contrast and collaboration tests in different runs; the contrast test passed in isolation.

## Ralph integration and rollback

Ralph pins Multica v0.14.0 (`3d2dbf62ad2030b0617ce0db2ba1d88496f94e69`). This patch targets a later upstream revision. To adopt it, use an upstream release that includes the change or separately backport and verify it on the selected release. Test the schema and matching backend, frontend, and CLI together on a disposable database. Install the patched backend everywhere that can read or reconcile this history before enabling bridge writes. The bridge must still verify pending-question eligibility and treat `actor_source: "agent_supplied"` as distinct from direct member approval.

To roll back after use, disable bridge writes or block the dedicated endpoint while retaining the schema, receipts, and filtered readers. Migration 814 refuses removal while agent-supplied history or receipts exist. Reverting to older binaries requires restoring a compatible pre-upgrade backup and separately reconciling intervening changes.
