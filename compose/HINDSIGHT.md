# Optional memory for one Ralph system

Hindsight gives all agents in a memory-enabled Ralph system durable shared
project memory. Each setup home owns a separate Docker project, data volume,
and credentials. Reading is the default. Trusted agents can also save memories
without per-write approval. Normal Ralph setup does not start memory or import
anything. The Multica issue and repository remain the sources of truth.

## Set up memory on the Ralph host

Run from the Ralph checkout after preparing the normal stack. Use the same
`--home` on every command below if your Ralph setup uses a custom home.

```sh
python3 -m bootstrap.hindsight_setup prepare
```

Run `prepare` from an operator-controlled checkout you have verified. It
copies the Compose recipe and gateway code into the private Ralph setup home.
Docker runs those installed copies; edits to an agent's checkout cannot
change the gateway on restart. Keep that home unwritable by agent runtimes.

The command also creates owner-only `hindsight.json` in the Ralph setup home
and prints the MCP URL, not the keys. Rerunning it keeps existing credentials
and volume identity and refuses to replace changed installed code. The JSON
file contains separate reader, writer, and internal API keys.
For a separate system on the same Docker host, use a
different setup home and choose a free loopback port at preparation, for
example `--port 8889`. **Do not copy `hindsight.json` to a new system.**

Setup uses local embeddings by default, with language-model calls disabled.
To use OpenAI embeddings, run `prepare --embeddings openai` before the store's
first start. Supply `OPENAI_API_KEY` from your secret store before `start`.
OpenAI mode sends stored text and search queries to OpenAI for embeddings and
can incur charges. The key does not enable language-model calls. Do not change
embedding providers on a store with existing vectors without a migration.

```sh
python3 -m bootstrap.hindsight_setup start
python3 -m bootstrap.hindsight_setup check
```

The first start binds this Ralph system to one local Docker engine. Use that
engine for later commands; the helper refuses a different one. It verifies
the memory and gateway containers before making auth probes inside them.
Only the MCP gateway publishes a loopback port. Hindsight's native API and
admin key stay inside the memory stack. The check also confirms that the
reader credential cannot call `retain`.
If startup verification fails, it attempts to stop that memory project on
the same engine. The setup publishes no admin UI.

## Give the Ralph agents access

Add the following server to the OpenCode configuration shared by the agents
of this Ralph system, not to a global config that spans different systems.
For example, place it in the dedicated Ralph workspace root inherited by
its projects. Use the endpoint printed by `prepare`. Set
`RALPH_MEMORY_ACCESS_TOKEN` in that runtime's private environment to the
system's `reader_token`. This is the default for every agent using that
runtime. Do not put a key or an environment dump in the project file or a prompt.

```jsonc
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "servers": {
      "ralph-memory": {
        "type": "remote",
        "url": "http://127.0.0.1:8888/mcp/ralph/",
        "oauth": false,
        "protocol": "legacy",
        "headers": { "Authorization": "Bearer {env:RALPH_MEMORY_ACCESS_TOKEN}" }
      }
    }
  }
}
```

Check the connection with `opencode mcp list`. From another computer in the
**same** Ralph system, use an owner-approved private tunnel to this host's
loopback endpoint and the same system's reader key. Do not expose the gateway
to the LAN or internet or give a key to an unrelated Ralph system.

Give only trusted agent runtimes the `writer_token` instead. It allows
`retain` and `sync_retain`, as well as `recall`. Writers can add source-linked
decisions and verified fixes without asking on each write. Neither role can
replace an existing document, delete memories, configure banks, or use
another bank. Native tool discovery may list write tools to readers; the
gateway rejects those calls.

Keep the setup home, Docker access, and writer environment out of readers'
reach. If readers have shell access as the same OS user as the owner or a
writer, environment variables and owner-only files are not an isolation
boundary; use a separate runtime account, sandbox, or host for readers.
Do not distribute the internal `token` to agents.

## Enable decision handoffs

Get the Ralph workspace ID with `multica --profile ralph workspace list`.
Preview the roles and the number of pending imports and bindings before applying:

```sh
python3 -m bootstrap.hindsight_handoffs --workspace <workspace-id>
python3 -m bootstrap.hindsight_handoffs --workspace <workspace-id> --apply
```

The command registers two skills through the local owner's Multica profile.
It binds candidate reporting to Correspondence, Chat triage, and PR Maintenance,
and verification and retention to the CTO, DevOps Engineer, and the existing
Writer when present. It preserves other skill assignments and refuses to
overwrite changed skills or reenable disabled bindings. It does not create a
replacement Writer or treat the Technical Writer as that agent.

A binding is guidance, not permission to write or start another agent.
Keep intake readers read-only. Give the writer key to the named writers only
after their runtime is isolated from reader agents. See the [workflow](../docs/workflows.md#decision-handoffs-and-memory)
for which facts to retain and how to route restricted evidence.

## Pilot and stop

Ask a trusted writer to retain one non-sensitive decision with its source
link. Ask an ordinary reader to recall it and cite the source. For a
second-system check, run `check` separately for each setup home. Do not send
one system's real key to the other, even to test that it fails. Do not store
correspondence, secrets, private material, or transcripts as part of this pilot.

```sh
python3 -m bootstrap.hindsight_setup stop
```

Stop leaves the data volume and credentials intact. Back up the volume and
its owner-only configuration together; removing a volume deletes the memory.
Detach the MCP entry when an agent no longer needs access.
