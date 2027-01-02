# Full-cutover checklist: Ralph to Temporal control plane

- **Status:** Runbook ready; execute only after every workflow migration task is
  complete and the owner approves the cutover window.
- **Design:** [Temporal control plane](2027-01-01-temporal-control-plane-design.md)
- **PRD:** [Ralph as a durable, multi-workflow agent organization](2027-01-01-temporal-control-plane-prd.md)
- **Boundary:** This checklist changes live intake, schedules, and the human
  board. It is not part of the isolated local proof. No secrets, host paths, or
  live identifiers belong in this repository or its commits.

## 1. Readiness gate

Do not schedule the window until every item has recorded evidence:

- [ ] Local offline tests pass: `python3 -m unittest discover -s evals -p 'test_*.py'`
  and `python -m unittest discover -s tests_control -p 'test_*.py'`.
- [ ] Every live Ralph workflow and schedule has a migrated Temporal equivalent
  and verified cadence/healthy-path behavior. The current local proof covers the
  control plane, four templates, review cycles, and the gate; watch schedules,
  live privileged targets, and the remaining integrations are separate
  prerequisites.
- [ ] The OpenCode gateway container is healthy on the internal worker network
  with upstream egress, and the agent env points at the expected container and
  evidence directory.
- [ ] The privileged gate target map is reviewed, and no test target or
  synthetic endpoint remains in production configuration.
- [ ] No legacy unreviewed plan can publish: the gate blocks legacy/missing
  plans and returns a replanning reason. Reconcile any `executing`,
  `publishing`, or `outcome_unknown` action before the window.
- [ ] Owner approval for the exact deployment change and cutover window is
  recorded in the private operations record.
- [ ] Rehearse rollback verification before the window: run the known-good
  checkout's verifier with `--stage rollback --target-checkout
  "$RESTORED_CHECKOUT"` against the pinned `rollback_versions` and a rehearsal
  rollback record, and confirm it passes for the restore target and fails for
  a mismatched target. Do not rely on the restored checkout containing
  `ralph_control/cutover.py`.

### Verify the evidence records

Keep the stage evidence records and the trusted tested deployment pins at
private, owner-only paths outside the repository (for example under
`$CUTOVER_RECORD`, directory mode `0700`, files mode `0600`). The pins file
records the tested forward `versions`, the `rollback_versions` of the previous
restored checkout, the actual discovered `legacy_triggers` inventory, and the
`replacement_schedules` with their cadences; completeness is checked against
that pins inventory, not a hardcoded label list.

Run the verifier from a known-good checkout that contains
`ralph_control/cutover.py`, and point `--target-checkout` at the checkout being
verified. The verifier checks that target checkout's actual Git HEAD revision
and its `ralph_control.versions.version_manifest()` digest against the stage
pin; it does not compare pins against the verifier checkout's own manifest, so
a known-good verifier may run from a different manifest. The verifier first
validates pins and record structure/evidence, then compares the target
checkout's Git HEAD to the stage pin revision, and only when both pass does it
run the target manifest probe; rejected pins/records or a mismatched HEAD never
execute target Python. Verification Git commands disable replacement refs
(`--no-replace-objects` and `GIT_NO_REPLACE_OBJECTS=1`), the target checkout
must have a clean worktree at its pinned HEAD (no tracked or untracked changes),
and the verifier exports an immutable `git archive` snapshot of that HEAD into a
temporary directory, extracts it with path-escape checks, and reads the manifest
in an isolated Python process from the snapshot only, never executing code from
the mutable worktree. That process ignores `PYTHONPATH` and user site packages,
and both `ralph_control` and `ralph_control.versions` must resolve to regular
files inside the snapshot after symlink resolution. The verifier checks worktree
cleanliness before and after probing (including untracked files), and brackets
the post-probe worktree check with pinned-HEAD reads on both sides, failing
closed on any worktree or HEAD change. Endpoint checks cannot detect changes
that are reverted before the final check, so verification requires an
exclusive, quiescent target checkout with no concurrent checkouts or worktree
changes during the probe. Pre and post bind the target to `pins.versions`; rollback binds it
to `pins.rollback_versions`. If the target cannot produce
`ralph_control.versions.version_manifest()` (for example a pre-cutover
restored checkout), the verifier fails closed and tells the operator to pin and
check that checkout explicitly from the known-good verifier.

Before the cutover window, from the known-good forward checkout, write the
pre-window evidence (`schema_version`, `owner_approval`, `versions`) and verify
it against the pins and the target checkout:

```sh
python -m ralph_control.cutover --record "$CUTOVER_RECORD/pre.json" \
  --pins "$CUTOVER_RECORD/pins.json" --stage pre \
  --target-checkout "$KNOWN_GOOD_CHECKOUT"
```

After the post-cutover checks and smoke checks in section 6, write the
post-window evidence (`schema_version`, `versions`, `memory`, `documents`,
`old_triggers`, `schedules`, `smoke`) and verify it against the pins and the
target checkout:

```sh
python -m ralph_control.cutover --record "$CUTOVER_RECORD/post.json" \
  --pins "$CUTOVER_RECORD/pins.json" --stage post \
  --target-checkout "$KNOWN_GOOD_CHECKOUT"
```

The rollback record is verified separately during rollback (see section 7).

The verifier prints `{"valid": ..., "errors": [...]}`. A nonzero exit means the
record is unreadable, malformed, incomplete, or does not match the trusted pins,
version manifest digest, or target checkout identity: do not cut over until
every reported error is fixed and the verifier exits 0.

## 2. Freeze the old path

- [ ] Pause new old-path intake before draining. Account for every active run:
  let it finish or explicitly pause/cancel it and record the disposition.
- [ ] Disable every old Multica handler, Autopilot, Issue Wakeup, and launchd
  trigger. The known launchd labels are:
  - `ai.ralph.pr-review-discovery`
  - `ai.ralph.pr-maintenance-discovery`
  - `ai.ralph.gmail-code-intake`
  - `ai.ralph.chat-code-intake`
  Check the actual host inventory too; do not rely on this list alone.
- [ ] Verify disabled/absent state for every old trigger with readback. Do not
  leave a per-workflow fallback armed.
- [ ] Wait until every old-path run is quiescent or explicitly paused/cancelled
  and no legacy process or trigger can still write memory or documents. Record
  that the old path is frozen and quiescent.

## 3. Preserve memory and documents

Preparation copies before the window are allowed, but the final snapshot or
sync and verification must happen only after section 2 confirms old writers are
quiescent. If any old writer runs again, return to section 2 and redo the final
sync and verification.

- [ ] Identify the configured durable memory (for example Hindsight) and every
  document store Ralph reads or writes. Record source and destination
  identifiers in the private cutover record.
- [ ] After legacy writers are quiescent, take the final copy or sync to the
  destination, keeping the original export or revision as the rollback source.
- [ ] Verify a non-secret read from the destination runtime and record the
  query, result summary, timestamp, and version.
- [ ] Confirm originals remain intact and no raw private messages, credentials,
  or unrelated private material are copied into public docs or commit history.

## 4. Pin versions

- [ ] Record the repository revision: `git rev-parse HEAD`.
- [ ] Record the deterministic control-plane manifest from that revision:

  ```sh
  python -m ralph_control.versions > "$CUTOVER_RECORD/versions.json"
  ```

  The manifest pins the contract schema, every template/role version and
  canonical digest, organization limits, and the manifest digest.
- [ ] Record pinned Temporal Server, PostgreSQL, Tuff, OpenCode image digest,
  gateway image, deployment revision, and worker environment versions.
- [ ] Abort the window if any application, template, role, service, or
  deployment version is unpinned or differs from the tested revision.

## 5. One-window switch

- [ ] Start the pinned Temporal workers (control, agent, gate) with their
  separate env files and confirm connectivity to the pinned Temporal namespace.
- [ ] Confirm the gateway container, internal worker network, and gate target
  map match the pinned manifest.
- [ ] Activate Temporal intake and all migrated Temporal schedules in the same
  planned window, and make Tuff Ralph's sole human board.
- [ ] Record start time, commit, manifest digest, and active schedule/trigger
  inventory. No Ralph workflow may remain on the old runtime.

## 6. Post-cutover verification

- [ ] Run a memory read and document read through the new runtime; compare with
  the pre-cutover evidence.
- [ ] Submit one real request through the normal path: validated plan -> bounded
  `review_cycle` -> exact-revision approval gate -> one action. Confirm a denied
  or stale approval changes nothing.
- [ ] Confirm every migrated schedule has the expected cadence, a zero-model
  healthy path with no candidates, and exactly one active trigger.
- [ ] Confirm old triggers remain disabled, Tuff shows the work, and no
  unreviewed or legacy plan reaches publication.
- [ ] Record smoke-check results. If any check fails, stop and execute rollback.

## 7. Rollback

- [ ] Pause new Temporal intake and disable every Temporal schedule trigger.
- [ ] Fence Temporal execution: stop dispatch from Temporal workers or drain
  every running workflow, letting active work finish or explicitly pausing or
  cancelling it and recording each disposition. Confirm no Temporal workflow,
  child gate, or worker can dispatch new work.
- [ ] Inspect and reconcile every `executing`, `publishing`, or
  `outcome_unknown` gate action against the target ref before restoring old
  intake. Do not re-enable legacy triggers while a running Temporal workflow or
  unresolved external action could still mutate state.
- [ ] Keep legacy intake fenced independently with all legacy triggers disabled
  until rollback verification finishes. Restore memory/documents from the
  preserved source only if destination verification failed. Never replay a
  completed external action merely to finish rollback.
- [ ] With Temporal execution quiescent, external actions reconciled, and any
  data restore complete, restore the previous versioned configuration.
- [ ] Under that exact restored configuration, with legacy triggers still
  disabled, verify memory and document reads against the recorded sources and
  confirm they pass before enabling dispatch.
- [ ] Only after the restored configuration's read checks pass, write the
  rollback evidence (`schema_version`, `fence_drain`, `restored_versions`,
  `unresolved_actions`, `memory_read_verified`, `document_read_verified`) and
  run the rollback verifier from the known-good checkout with
  `--target-checkout "$RESTORED_CHECKOUT"`. Do not depend on the restored
  checkout containing `ralph_control/cutover.py`. `restored_versions` must
  equal `pins.rollback_versions` exactly, and both the restored checkout's Git
  HEAD revision and its `version_manifest()` digest must match
  `pins.rollback_versions`:

  ```sh
  python -m ralph_control.cutover --record "$CUTOVER_RECORD/rollback.json" \
    --pins "$CUTOVER_RECORD/pins.json" --stage rollback \
    --target-checkout "$RESTORED_CHECKOUT"
  ```

  A nonzero exit means do not re-enable legacy triggers; fix every reported
  error and rerun until it exits 0.
- [ ] Only after the restored configuration's read checks pass and the
  rollback verifier exits 0, re-enable old triggers as an explicit rollback
  action.
- [ ] Record the rollback reason, resulting trigger state, fence/drain
  evidence, reconciled actions, restore verification, and any completed
  external actions that remain recorded.

## 8. Private cutover record

Keep this outside the public repository and attach it to the owner's change
record:

- date and cutover window, operators, approving owner;
- repository revision, `versions.json` manifest digest, service/deployment
  versions;
- memory/document source, destination, verification evidence, rollback source;
- old-trigger freeze readback and active Temporal schedule/trigger inventory;
- first-request path, approval/denial smoke results, post-cutover checks;
- rollback decision and final state.
