# Offline migration checks

```sh
python3 -m unittest discover -s evals -p 'test_*.py'
```

The checks verify that the Paperclip runtime/setup is absent, retained source
assets match their inventory, the role roster omits live configuration, and
reference entry prompts cannot autoload as `AGENTS.md`.
They never start Docker, OpenCode, agents, or provider requests.

The old `test_paperclip_*.py` and Paperclip database Compose suite were removed
with the implementation they tested. They are available on the parent branch.
This is removal of the obsolete platform, not a claim that those tests pass
against Multica.

Live Multica feature/PR, recovery, pause, spend, and Gmail acceptance remain
unperformed. Follow the [migration report](../docs/paperclip-to-multica-migration.md)
when those runs receive authorization.
