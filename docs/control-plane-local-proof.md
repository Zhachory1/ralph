# Ralph Temporal local proof

This is the opt-in local proof for the [Temporal control plane](plans/2027-01-01-temporal-control-plane-design.md).
It uses synthetic data, loopback services, and a local bare Git target. It does
not change the existing Multica stack, launchd schedules, production
credentials, or remote deployment.

## What is implemented

- `ralph_control/contracts.py` — canonical request/action identities and
  decision validation. An explicit Tuff question answer must match the action,
  digest, question, and approving actor; standing approvals and free text are
  not authority.
- `ralph_control/plans.py` — strict plan schema, role/step registries
  (including bounded `review_cycle`, durable `human_question` choices, and
  deterministic registered `check` steps, and bounded durable `wait` timer
  steps), dependency/limit validation,
  registered Feature Delivery, ML Experiments, Incident Management, and
  Investigation/Spike templates, and a fixture planner for synthesized plans
  that require owner acceptance.
- `ralph_control/store.py` and `migrations/` — PostgreSQL receipts, plans,
  artifacts, actions, question bindings, Tuff events, and execution receipts.
- `ralph_control/workflows.py`, `activities.py`, `worker.py` — generic Temporal
  plan interpreter, parallel council-review fan-out with recorded findings,
  bounded `review_cycle` review/rework with artifact-backed rework, durable
  timer `wait` steps recorded as progress comments, gate child
  workflow, and separate control/agent/gate task queues.
- `ralph_control/tuff.py` — narrow Tuff MCP adapter for explicit questions,
  durable answers, comments, and marker reconciliation that requires the exact
  expected agent author, choices, and approval-card body. It fails closed on
  malformed, changed, or duplicate markers.
- `ralph_control/gate.py` — deterministic policy gate. It binds approval to
  the concrete destination, branch, full ref, full action digest, and
  destination digest; enforces per-target branch policy; fences execution
  claims; uses create-only push; rechecks the exact reference and live answer;
  and reconciles unknown or timed-out outcomes explicitly without retrying a
  write or reporting a false blocked state. Execution activity timeout is
  longer than its bounded command budget and is not retried blindly; a timed-out
  publisher stays `pending_reconciliation` until the target is checked, and an
  approved snapshot after timeout is treated as unknown rather than blocked.
- `ralph_control/agent_runner.py` — isolated Docker fixture worker with no host
  network, no privileged environment, read-only root, and only its fresh
  workspace mounted. Cancellation stops the actual named container, verifies
  absence through Docker (distinguishing absence from an unavailable daemon),
  and removes its workspace only when cleanup is confirmed; artifact creation
  checks cancellation too. This is a deterministic proof worker, not a live
  model call.
- `ralph_control/proof.py` — operator commands for bootstrap, submit, inspect,
  answer, and wait.

The shared-layer deployment repo holds the isolated Temporal/PostgreSQL
configuration (Temporal Server 1.33.0, PostgreSQL 17, loopback ports 7234 and
55432, separate `ralph_control` database and app role). The Tuff proof stack is
a separate synthetic project; do not point it at real work.

## Run the proof

Prerequisites: Python 3.11+ with the control dependencies, Docker, git, a
reachable synthetic Tuff HTTPS endpoint with its CA file, and the isolation
stack from the private shared-layer repo.

```sh
uv venv .venv --python 3.12
uv pip install --python .venv/bin/python -r ralph_control/requirements.txt

# Put local-only values in the private proof root (never in this repo).
# Required bootstrap variables:
#   RALPH_PROOF_ROOT, RALPH_TUFF_URL, RALPH_TUFF_CAFILE,
#   RALPH_TUFF_SETUP_TOKEN, RALPH_TUFF_OWNER_EMAIL,
#   RALPH_TUFF_OWNER_PASSWORD, RALPH_CONTROL_DATABASE_URL
.venv/bin/python -m ralph_control.proof bootstrap --root "$RALPH_PROOF_ROOT"
```

`bootstrap` claims/signs in the synthetic Tuff owner, creates a project, two
MCP agent identities, a task, the local bare target, and private worker env
files under `$RALPH_PROOF_ROOT/env/`. It also applies the control migration.
Do not commit `$RALPH_PROOF_ROOT` or its env files.

Start each worker in its own terminal, sourcing only that role's env file:

```sh
set -a; . "$RALPH_PROOF_ROOT/env/control.env"; set +a
.venv/bin/python -m ralph_control.worker --role control

set -a; . "$RALPH_PROOF_ROOT/env/agent.env"; set +a
.venv/bin/python -m ralph_control.worker --role agent

set -a; . "$RALPH_PROOF_ROOT/env/gate.env"; set +a
.venv/bin/python -m ralph_control.worker --role gate
```

The control and gate processes each get the local control PostgreSQL DSN,
separate Tuff identities, and separate environment files. Only the gate gets the
privileged target map; the control worker cannot publish. The agent worker has
neither database nor Tuff nor gate-target configuration. Process separation and
queue names alone are not treated as an authorization boundary; the Docker
sandbox has no host network, secret, or target mount, and the gate is the only
component that can write the target.

Before the first submission, complete the mandatory gateway and OpenCode
worker setup in the next sections. All registered templates and synthesized
plans now include a `review_cycle`, and fixture council mode rejects that
review; the fixture worker remains for deterministic runner and gate tests, not
end-to-end submissions.

## Model gateway boundary

`ralph_control/model_gateway.py` is the OpenRouter proxy for OpenCode workers.
The gateway process holds the provider key, accepts only a worker's short-lived
gateway token, enforces an explicit model allowlist, persists a durable request
budget, and replaces the token with the provider key upstream. The worker never
receives the OpenRouter credential.

For worker runs the gateway must be a named Docker container. OpenCode workers
require `RALPH_WORKER_NETWORK` to name a confined internal Docker network and
`RALPH_GATEWAY_CONTAINER` to name its sole endpoint (the gateway container);
the ordinary Docker bridge and any network with another endpoint are refused.
The gateway process must bind inside the container to `0.0.0.0`; the default
`127.0.0.1` only works for a host process and is unreachable from the worker.
The gateway container also needs a second, non-internal network for upstream
OpenRouter egress.

From the repository root, create the networks and start the gateway container:

```sh
set -eu
NET=ralph-worker-proof
GW=ralph-gateway-proof
EGRESS=ralph-gateway-egress
MODEL="provider/model-id"   # replace with the exact allowed provider/model ID
docker network inspect "$NET" >/dev/null 2>&1 || docker network create --internal "$NET"
docker network inspect "$EGRESS" >/dev/null 2>&1 || docker network create "$EGRESS"
mkdir -p "$RALPH_PROOF_ROOT/gateway-state"
# Private files (mode 600, never in Git):
#   $RALPH_PROOF_ROOT/gateway-state/openrouter-key  (provider key)
#   $RALPH_PROOF_ROOT/gateway-state/worker-token    (created below)
#   $RALPH_PROOF_ROOT/gateway-state/usage.json      (created by gateway)
WORKER_TOKEN_FILE="$RALPH_PROOF_ROOT/gateway-state/worker-token"
if [ ! -s "$WORKER_TOKEN_FILE" ]; then
  (umask 077; openssl rand -hex 24 > "$WORKER_TOKEN_FILE")
fi
WORKER_TOKEN="$(cat "$WORKER_TOKEN_FILE")"
# Explicit replacement: remove only a present container and stop on any
# failure. The token file is reused so retries keep the same token.
if docker container inspect "$GW" >/dev/null 2>&1; then
  docker rm -f "$GW"
fi
docker run -d --name "$GW" --network "$EGRESS" \
  --read-only --tmpfs /tmp --user "$(id -u):$(id -g)" \
  --mount "type=bind,src=$PWD,dst=/app,readonly" \
  --mount "type=bind,src=$RALPH_PROOF_ROOT/gateway-state/openrouter-key,dst=/run/secrets/openrouter-key,readonly" \
  --mount "type=bind,src=$RALPH_PROOF_ROOT/gateway-state,dst=/state" \
  --workdir /app \
  --env RALPH_GATEWAY_HOST=0.0.0.0 \
  --env RALPH_GATEWAY_PORT=8788 \
  --env RALPH_OPENROUTER_API_KEY_FILE=/run/secrets/openrouter-key \
  --env RALPH_GATEWAY_TOKEN="$WORKER_TOKEN" \
  --env RALPH_GATEWAY_ALLOWED_MODELS="$MODEL" \
  --env RALPH_GATEWAY_USAGE_FILE=/state/usage.json \
  --env RALPH_GATEWAY_MAX_REQUESTS=20 \
  python:3.12-slim python -m ralph_control.model_gateway
docker network connect "$NET" "$GW"
# Probe from the worker network: a valid token reaches model validation (403);
# a stale/wrong token returns 401 and stops setup before the worker switches.
docker run --rm -i --network "$NET" --env RALPH_GATEWAY_TOKEN="$WORKER_TOKEN" \
  python:3.12-slim python - <<'PY'
import json, os, urllib.error, urllib.request
request = urllib.request.Request(
    "http://ralph-gateway-proof:8788/api/v1/chat/completions",
    data=json.dumps({"model": "__token_probe__", "messages": []}).encode(),
    headers={"Authorization": "Bearer " + os.environ["RALPH_GATEWAY_TOKEN"],
             "Content-Type": "application/json"},
    method="POST",
)
try:
    with urllib.request.urlopen(request, timeout=5) as response:
        raise SystemExit(f"unexpected HTTP {response.status}")
except urllib.error.HTTPError as error:
    if error.code != 403:
        raise SystemExit(f"gateway token probe failed with HTTP {error.code}")
    print("gateway token accepted")
PY
```

The non-internal `$EGRESS` network gives the gateway upstream connectivity
(`https://openrouter.ai/api/v1/chat/completions` by default). The internal
`$NET` network gives workers only the gateway endpoint; workers cannot egress
elsewhere. The gateway is not published on host ports. For a direct host-only
test, `.venv/bin/python -m ralph_control.model_gateway` still works on
`127.0.0.1`, but OpenCode worker runs will reject it because it is not the sole
container on an internal network.

The gateway filters the forwarded body to an explicit chat-completion field
allowlist (stripping OpenRouter routing/fallback fields) and persists a durable
request budget in the usage file. No `.git` directory is mounted into the
worker: only a validated `RESULT.md` is copied into a host-owned trusted
repository before the host commits and bundles it.

`ralph_control/opencode_runner.py` adds the real worker path. With
`RALPH_WORKER_MODE=opencode`, an agent activity runs pinned
`ghcr.io/anomalyco/opencode:2.4.5` in a temporary container with a generated
OpenCode config pointing only at the gateway, edits `RESULT.md`, creates a Git
commit/bundle, and returns the normal artifact contract. Set
`RALPH_OPENCODE_MODEL` and the gateway token/URL in the agent environment; the
provider key stays only in the host gateway.

Locally verified with a real OpenRouter-backed `openai/gpt-5.4-mini` completion:
the worker edited `RESULT.md` to `# Local Temporal OpenCode proof.`, returned
commit `c8eba0665580d44fbf41a49525c8e23356f908aa`, and the generated artifact
bundle was fetched and inspected. The temporary exported key, gateway token,
process, and test artifacts were deleted after the test; the stored OpenCode
credential was not changed.

## Mandatory OpenCode worker setup

Fixture mode is deliberately rejected for artifact-backed council reviews and
for any review in a publish-bound plan, so all four registered templates now
require the OpenCode worker path for their review or review_cycle steps. The
fixture worker remains for deterministic runner and gate tests. Do not weaken
that rejection; configure the real worker instead:

1. Start the gateway container, its `$EGRESS` network, and the internal
   `$NET` network from the section above. The gateway image mounts this
   repository at `/app`, binds `0.0.0.0:8788`, and is connected to `$NET` as
   `ralph-gateway-proof`. Only the gateway container receives the provider key.
2. Append these private values once to `$RALPH_PROOF_ROOT/env/agent.env`
   (mode 600, never in Git). Set `MODEL` to the exact same model ID used for
   `RALPH_GATEWAY_ALLOWED_MODELS` above; the token is read from the private
   file written during gateway startup:

   ```sh
   MODEL="provider/model-id"   # replace with the exact gateway allowlist ID
   WORKER_TOKEN="$(cat "$RALPH_PROOF_ROOT/gateway-state/worker-token")"
   umask 077
   cat >> "$RALPH_PROOF_ROOT/env/agent.env" <<EOF
   RALPH_WORKER_MODE=opencode
   RALPH_OPENCODE_IMAGE=ghcr.io/anomalyco/opencode:2.4.5
   RALPH_OPENCODE_MODEL=$MODEL
   RALPH_GATEWAY_URL="http://ralph-gateway-proof:8788/api/v1"
   RALPH_GATEWAY_TOKEN=$WORKER_TOKEN
   RALPH_WORKER_NETWORK=ralph-worker-proof
   RALPH_GATEWAY_CONTAINER=ralph-gateway-proof
   RALPH_EVIDENCE_DIR="$RALPH_PROOF_ROOT/evidence"
   EOF
   ```

   The appended entries override the bootstrap defaults when the file is
   sourced; append them only once to avoid duplicates. To rotate the worker
   token later, pause new worker jobs and preserve the previous gateway
   configuration and token privately before removing anything:

   ```sh
   set -eu
   ENV_BACKUP="$RALPH_PROOF_ROOT/env/agent.env.previous"
   TOKEN_BACKUP="$RALPH_PROOF_ROOT/gateway-state/worker-token.previous"
   if [ -e "$ENV_BACKUP" ] || [ -e "$TOKEN_BACKUP" ]; then
     echo "existing rotation backups present; verify or remove them explicitly" >&2
     exit 1
   fi
   umask 077
   if ! cp -p "$RALPH_PROOF_ROOT/env/agent.env" "$ENV_BACKUP" \
      || ! cp -p "$RALPH_PROOF_ROOT/gateway-state/worker-token" "$TOKEN_BACKUP" \
      || ! chmod 600 "$ENV_BACKUP" "$TOKEN_BACKUP" \
      || ! cmp -s "$RALPH_PROOF_ROOT/env/agent.env" "$ENV_BACKUP" \
      || ! cmp -s "$RALPH_PROOF_ROOT/gateway-state/worker-token" "$TOKEN_BACKUP"; then
     echo "backup verification failed; do not delete the live token" >&2
     exit 1
   fi
   echo "rotation backups verified; keep them until rotation and worker verification finish"
   ```

   Both backups must exist and match the live files before deleting
   `$RALPH_PROOF_ROOT/gateway-state/worker-token`. Never overwrite an existing
   backup pair on retry; inspect it first and remove it only when deliberately
   starting a fresh rotation. Record the previous `MODEL`/allowlist values from
   the saved env file. Remove `$RALPH_PROOF_ROOT/gateway-state/worker-token`,
   rerun the gateway container setup, and wait for the probe to print
   `gateway token accepted`. If replacement, network attach, or the probe
   fails, restore the old token from `$TOKEN_BACKUP` and rerun the gateway
   setup with the previous gateway parameters, then wait for the probe to
   accept the old token again before resuming worker jobs; leave `agent.env`
   on the previous values.

   Only after the new token probe succeeds, update the `RALPH_GATEWAY_TOKEN`
   and `RALPH_OPENCODE_MODEL` lines in `agent.env`, restart the agent worker,
   and verify work resumes. If that restart or post-switch worker verification
   fails, stop the agent worker, restore `agent.env` from `$ENV_BACKUP`, restore
   the token from `$TOKEN_BACKUP`, rerun the gateway setup with the previous
   gateway parameters, wait for the old-token probe to succeed, then restart
   and verify the old worker before resuming jobs. Never switch `agent.env`
   while an old gateway container may still be serving the previous token, and
   remove the `.previous` copies only after the rotation and worker
   verification succeed.

3. For Investigation/Spike, stage only approved, non-secret project or
   evidence files in `$RALPH_PROOF_ROOT/evidence/` before submitting. The
   researcher runs read-only: `/inputs` is mounted read-only, its workspace is
   read-only except for `RESULT.md`, and an empty evidence directory is
   rejected. Never stage credentials or unrelated private material.
4. Restart the agent worker after updating its environment so it loads the new
   `RALPH_WORKER_MODE`, gateway, network, and evidence settings:

   ```sh
   set -a; . "$RALPH_PROOF_ROOT/env/agent.env"; set +a
   .venv/bin/python -m ralph_control.worker --role agent
   ```

   Keep the control and gate workers running from their own env files. Submit
   only after the restarted agent worker is connected to Temporal.

For the publishing templates, the review_cycle reviewers receive the implement
commit extracted from its verified bundle at `/review/implement/` read-only.
Blocking findings trigger a bounded rework assignment with the prior revision
mounted read-only at `/prior/implement/`; unresolved blocking findings halt the
gate, and publication consumes only the terminal review_cycle result. Missing or
tampered artifacts fail before publication. For Investigation/Spike, the
researcher reads staged evidence at `/inputs` and writes only findings to
`RESULT.md`; its review council inspects that evidence artifact at
`/review/implement/`. The OpenCode-backed template path is covered by control
tests for artifact mounts, read-only role mounts, evidence staging, fixture
rejection, bounded review cycles, and template ordering; a separate paid live
model run is still required before claiming live template execution.

## Submit and approve a run

After the gateway and restarted OpenCode agent worker are ready, submit a
template plan and answer its question in Tuff:

```sh
.venv/bin/python -m ralph_control.proof submit --root "$RALPH_PROOF_ROOT" \
  --category feature-delivery --objective "Local proof: change the proof artifact"
# use the printed workflow_id
.venv/bin/python -m ralph_control.proof questions --root "$RALPH_PROOF_ROOT" --workflow-id "$WORKFLOW"
.venv/bin/python -m ralph_control.proof answer --root "$RALPH_PROOF_ROOT" \
  --question-id "$QUESTION" --choice approve
.venv/bin/python -m ralph_control.proof inspect --root "$RALPH_PROOF_ROOT" --workflow-id "$WORKFLOW"
.venv/bin/python -m ralph_control.proof wait --root "$RALPH_PROOF_ROOT" --workflow-id "$WORKFLOW"
```

Other templates use the same command with `--category ml-experiment`,
`--category incident-management`, or `--category investigation-spike`.
Use `--category unknown` for a synthesized plan. It first asks an explicit
plan-acceptance question; after approval it runs the worker and asks a separate
exact action question. Deny either question to verify no side effect.

## Checks run locally

From the repository root:

```sh
python3 -m unittest discover -s evals -p 'test_*.py'          # existing offline checks
.venv/bin/python -m unittest discover -s tests_control -p 'test_*.py'
git diff --check
```

The control suite uses a real local bare Git repository and a live Docker
fixture-worker check when Docker is available. The local service proof also
exercised real Temporal 1.33.0, PostgreSQL 17, Tuff 1.14.0 MCP, and a separate
isolated sandbox; it is not an automated service qualification.

## Proof evidence and limits

Locally verified outcomes:

- One approved Feature Delivery action published one commit. Replaying the same
  action left one publish and one receipt.
- A denied question left the target branch absent and the action `denied`.
- A synthesized plan required and received explicit plan acceptance (card showing
  plan version, digest, roles, per-step objectives and dependencies, effects,
  and limits), then a separate exact action approval and published once.
- All three worker processes were stopped while a workflow waited for an
  approval. The owner answered while they were down; after restart the same
  workflow completed with one action and one receipt.
- A request receipt stranded before Temporal start was resumed with the same
  deterministic workflow ID and completed.
- A duplicate request receipt was a no-op and starting the same Temporal
  workflow ID again was rejected.
- A saved Temporal history replayed through the SDK Replayer.
- Local gate tests cover concrete destination/ref display and branch policy,
  changed targets after approval, tampered artifacts, standing/free-text
  answers, uncertain question creation, denied actions, unknown-outcome
  reconciliation, late-prepare and late-failure fencing, competing write-boundary
  refs, and Tuff author/choice/card-body checks. The plan-card test checks
  per-step objectives, dependencies, roles, effects, and limits. The Docker
  cancellation test verifies a real container is removed. The lost-response
  gate regression uses a fake store; a live timed-out push after a real write
  was not exercised.

Not proved here:

- **OpenCode/model execution:** the proof worker is a deterministic isolated
  fixture. Wiring a live OpenCode assignment and its model spend is still
  required before claiming live agent execution.
- **Mobile push:** the loopback Tuff stack has no phone reachability. Test HTTPS
  and a real push on the eventual deployment.
- **Full Ralph workflow coverage:** one Feature Delivery template, synthesized
  plans, a parallel fixture council step, and one publish action are proved.
  Live specialist agents, all existing stages, skills, schedules, and other
  templates still need porting.
- **Remote cutover:** no remote deployment, real GitHub/merge/deploy action,
  Multica retirement, or full-cutover memory/document verification was done.
- **Hostile worker:** Docker command tests verify no target network/secret mount,
  but this is a proof boundary, not a security certification.
