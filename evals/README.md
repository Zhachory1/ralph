# Offline migration checks

```sh
python3 -m unittest discover -s evals -p 'test_*.py'
```

The checks verify that the Paperclip runtime/setup is absent, retained source
assets match their inventory, the role roster omits live configuration, and
reference entry prompts cannot autoload as `AGENTS.md`. Additional tests
exercise private configuration, native Compose rendering, and CLI import/reuse.
They never start containers, OpenCode, agents, or provider requests.

`fixtures/chat-triage.json` supplies synthetic cases for a separately authorized
native Chat Triage Agent check. Give the model the inputs without the
`expected_*` fields, then compare its native JSON result comment with the
expectations. These cases are not part of the offline suite and do not prove
live Chat intake, dispatch or delivery.

The old `test_paperclip_*.py` and Paperclip database Compose suite were removed
with the implementation they tested. They are available on the parent branch.
This is removal of the obsolete platform, not a claim that those tests pass
against Multica.

The user waived a separate runtime-qualification program. Use the normal service
health checks in [the setup guide](../compose/MULTICA.md) after startup.
Feature/PR outcomes and Gmail sends must still be reported truthfully.
