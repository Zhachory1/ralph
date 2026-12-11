# Working in this repository

Ralph preserves portable agent guidance and prepares native Multica workflows.
Runtime-agnostic workflow sources remain upstream in
[autopraxis](https://github.com/Zhachory1/autopraxis); private configuration belongs
in the owner's private overlay. Read the [README](README.md) before changing anything.

## What belongs here, and what doesn't

This branch builds a **native-Multica setup** and preserves reusable agent
content. It no longer ships the Paperclip setup. Read
`docs/paperclip-to-multica-migration.md` and `agents/README.md` for current scope.
Use `compose/MULTICA.md` for the actual setup and authentication steps.

| Belongs here | Belongs elsewhere |
| --- | --- |
| Portable prompts, skills, principles, and stage briefs | Secrets, private preferences, and live environment/configuration |
| Asset inventories and offline checks | Employer-specific doc standards and internal MCP endpoints |
| Pinned native-Multica setup and one-time import tooling | A new custom dispatcher or Paperclip compatibility service |
| Clearly labeled historical source material | Anything naming a private company system |

The retained `profiles/`, `skills/`, and `agents/reference/` trees are source
material, not installed runtime configuration. Do not execute archived heartbeat,
checkout, default-branch write, publishing, or memory-storage instructions.
Apply current repository/user permissions when adapting them. Register target
stage briefs and skills through the native importer for an authorized workspace.

## Shared principles

Use [agents/PRINCIPLES.md](agents/PRINCIPLES.md) as the active portable principles
and engineering guidance. It identifies what carries forward from the original
[principles](profiles/PRINCIPLES.md) and [standards](profiles/STANDARDS.md).
Those originals remain historical source, including their retired installer,
board, storage, and default-branch-write assumptions; do not execute those
procedures. No installer injects them in this branch. Current repository/user
permissions and approval requirements take precedence over reference text.

## Hard rules

- **Nothing private, internal, or employer-specific in this repository.** No internal hostnames, service names, document-standard names, MCP endpoints, ticket IDs, or incident-process detail. This repository is public. Layer 3 exists precisely so that material has somewhere else to live.
- **No secrets, tokens, or credentials**, including in examples, tests, and fixtures. Examples use obvious placeholders.
- **Invariants are enforced in permissions, not prose.** A `SKILL.md`, reference prompt, or workflow label does not enforce a safety property. Qualify the actual token scope, runtime permission, provider limit, or repository protection before claiming enforcement.
- **Agents may comment, review, and approve agent-authored work, but may not merge without explicit human instruction.** An approving review, green checks, or an agent request is not merge authorization. PRD, design, and launch human approval gates remain separate.
- **Pin image versions.** Never `latest`, anywhere.

## Conventions

- **Deliver Ralph changes through a pull request targeting `main`.** A pushed
  branch is an intermediate artifact. If no GitHub checks apply to the pushed
  commit, open the PR after the applicable local checks pass. If GitHub checks
  do apply, verify they are green before opening. Merge through the PR after
  the required checks and reviews pass and the human explicitly authorizes
  the merge.
- **Ralph PRs do not require an automated review before merge.** Address any
  feedback that was posted, resolve all review threads, and honor any required
  approvals and checks.
- **One concern per PR**, preferably under 400 changed lines. Don't split an indivisible working slice to hit the number.
- **Create directories when the first real file lands in them.** The README's layout is a proposal; empty placeholder trees are scaffolding to match a diagram.
- **Reach for the existing thing first.** Reuse before adding a helper; the standard library before a dependency; an installed dependency before a new one.
- **Prefer deletion.** The design calls for reviewing the profile split once a year and asking, for each boundary, whether it still protects something or only adds handoffs. Apply that to code too.
- **Don't add error handling for conditions that can't happen.** Validate at system boundaries; trust internal code.
- **Comments explain why, not what.** Default to none.

## Changes to behavior need a failing test first

Run `python3 -m unittest discover -s evals -p 'test_*.py'` for offline asset,
setup, and import checks. Use normal Compose and HTTP health checks for startup.
The user explicitly waived a separate runtime-qualification program; do not
require certification or an observation period before building. Claim an actual
provider/workflow outcome only when it has occurred.

Never weaken or skip a test to make code pass. If a test looks wrong, say so rather than working around it.

## Verify before you build on it

Use the pinned native CLI help and release source for API/configuration contracts,
then run the affected normal checks. Do not invent platform behavior or claim a
provider/workflow outcome from an offline fixture. This is ordinary implementation
verification, not a separate runtime-qualification gate.

## If you are an agent working here

- The request is the issue or card brief you were given. Stop when its acceptance criteria are met.
- Record every inference you made that your brief didn't state, one line each, under **Assumptions** in your PR. "None" is valid and should be rare.
- Out-of-scope problems you notice go under **Other observations**, one line each. Report them; don't fix them.
- If you can't finish without broader changes, stop and say what's needed and why. Don't proceed on an assumption you can't defend.

Before changing infrastructure or a workflow, read [docs/infrastructure.md](docs/infrastructure.md), [docs/workflows.md](docs/workflows.md) and [docs/operations.md](docs/operations.md), and update them in the same pull request when behavior changes. The user requested Paperclip shutdown; do not restart it or delete its stored data without a separate request.
