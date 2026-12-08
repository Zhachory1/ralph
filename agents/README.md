# Agent asset archive

These files are reference material, not an active agent configuration. They
grant no tools, credentials, permissions, budgets, or authority, and must not
be installed or run automatically.

`profiles/` and `skills/` preserve public role prompts and source-owned skills
from commit `bbfaab5b4c42eb15885a955d8363352ad291886d`. The skill archive
includes supporting files and scripts; `skills/third-party.yaml` retains pins,
not downloaded third-party packages. The existing principles and standards
remain unchanged; the skills README adds an archive warning.

`reference/configured/` preserves 12 configured role bundles with their
supporting docs and skills. Each original `AGENTS.md` is named
`AGENTS.reference.md` here to prevent instruction autoload. `assets.json`
records original relative paths and hashes. The original Paperclip API,
heartbeat and tool instructions are inert references, not portable Multica
commands. They require review and adaptation before any use. References to
skills not included in these bundles remain unresolved; no packages are fetched.

Most configured bundle files match templates in
`@yesterday-ai/paperclip-plugin-company-wizard` 0.1.17-ralph.1; its MIT
notice is retained in `reference/configured/LICENSE`. The generated role
instructions and two modified heartbeat files do not exactly match that
package. Their provenance is the configured bundle, not an asserted upstream
authorship or license. Do not assume all third-party rights are resolved.
Review those differences before any publication or redistribution; this task
keeps the new branch local.

`roster.json` records model and variant choices for the 12 roles. Two
deterministic process checkers are retired and have no model. Model IDs and
variants are historical choices, not verified Multica availability or runtime
qualification. This archive is not an export of the complete live setup.

The briefs in `stages/` are the target workflow's stage guidance, separate
from these historical role references.
The optional [memory handoff skills](../compose/HINDSIGHT.md#enable-decision-handoffs)
in `memory/` are native Multica assets, separate from the historical inventory.
The three self-contained [style skills](style/) in `style/` are Ralph's portable
versions. Standard setup binds them by purpose without loading a host plugin
or fetching the upstream projects listed in the historical archive.
[`skill-bindings.json`](skill-bindings.json) records 124 defaults from the
portable subset of local assignments, including 20 new self-contained briefs
in [`portable/`](portable/). Standard setup checks archived skills against
the public inventory and preserves local versions of the new skills.
Researcher, Writer, and the manual Chat Triage Agent use active role briefs;
local-only agents and the legacy Gmail Intake Agent are not part of the preset.
Use [PRINCIPLES.md](PRINCIPLES.md) for the active portable guidance; the original
shared files remain historical sources, not runtime or storage procedures.

`reference/feature-delivery/` retains the seven earlier stage prompts from
the feature branch without content changes. `assets.json` covers 414 retained
files: 180 public historical files, 226 configured bundle files, seven feature
prompts, and the configured templates' upstream notice.

Run `python3 -m unittest discover -s evals -p 'test_*.py'` for offline inventory
and reference checks. Passing does not establish target runtime permissions
or compatibility.
