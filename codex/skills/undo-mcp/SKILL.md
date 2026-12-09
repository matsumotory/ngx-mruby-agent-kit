---
name: undo-mcp
description: Point Codex's registration of a remote MCP server back at the server itself, undoing the setup-mcp of ngx-mruby-agent-kit, and remove the server from the kit.
---

# Take an MCP server from behind the kit

The kit's scripts are in the `bin` directory of this plugin, three
directories above this file (`codex/skills/undo-mcp/SKILL.md`); call it KIT.
Ask the user which server (its name), then:

```sh
KIT/bin/agent-kit-mcp connect codex NAME undo
KIT/bin/agent-kit-start
```

- It puts the `url` of `[mcp_servers.NAME]` in `config.toml` back. When
  nothing else changed the file, it is byte for byte what it was before
  the setup; what Codex saved there since (such as trusted projects)
  stays. When the URL itself was changed after the setup, it refuses and
  changes nothing: show the user its message.
- The second command unloads the registration from the kit.

Never print a token or read `config.toml` or the kit's `servers.json`
aloud. Codex uses the server directly from its next start.
