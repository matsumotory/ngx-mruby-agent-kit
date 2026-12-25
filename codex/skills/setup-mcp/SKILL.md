---
name: setup-mcp
description: Put a remote MCP server that Codex reaches over Streamable HTTP with a token in a header behind the local ngx_mruby of ngx-mruby-agent-kit, which stops calls outside an allow-list, stops a tool whose description changed, and counts the calls. Changes only the url of the server in config.toml, after showing the change and getting the user's agreement.
---

# Put an MCP server behind the kit

The kit's scripts are in the `bin` directory of this plugin, three
directories above this file (`codex/skills/setup-mcp/SKILL.md`). Call that
directory KIT below and use its absolute path. Do the steps in order, and
stop at the first one that fails, telling the user what failed.

Never ask the user for a token, never print one, and never read aloud
`config.toml`, `kit.env` or the kit's `servers.json`: they may hold tokens
or URLs with keys. Use only the output of the commands below.

1. Ask the user which server (its name under `[mcp_servers]`) and, if they
   want one, which tools may run (an allow-list; every tool when there is
   none).

2. Start the local ngx_mruby: `KIT/bin/agent-kit-start`. If Docker is
   missing or not running, stop and tell the user.

3. Show the change. The plan changes nothing:

   ```sh
   KIT/bin/agent-kit-mcp connect codex NAME plan [--allow tool1,tool2]
   ```

   Show the user its whole output, unchanged. If it refuses the server
   (no header token, so it may sign in with OAuth; not a table of its own;
   a URL with a variable; a server that a project's `.codex/config.toml`
   defines, which Codex reads before the user's file and the kit does not
   change), tell the user why and stop.

4. Before asking, tell the user these points, in your own words:

   - Only the `url` line of `[mcp_servers.NAME]` in `config.toml` changes,
     to the kit's address. The server's token settings stay; Codex sends
     the token to the kit, which passes it on and never stores or shows it.
   - The kit stops a call of a tool outside the allow-list; it pins the
     description and input schema of each tool when it first reads them,
     and stops a tool whose description or schema changes until the user
     accepts the change (`KIT/bin/agent-kit-mcp diff`, which prints the
     `accept` command for that change); it stops the tools that it could
     not pin, and every call to the server after a list that Codex got and
     the kit could not read, until the user reconnects the server and runs
     `KIT/bin/agent-kit-mcp clear NAME`, unless the user chooses
     `--allow-unpinned`. To keep a tool out of the model's context, Codex
     has `enabled_tools` and `disabled_tools` for the server.
   - It counts the calls per server, tool and day; it keeps no argument,
     result or token. A server that asks for an OAuth sign-in is not
     relayed.
   - To undo: the `undo-mcp` skill, or `KIT/bin/agent-kit-mcp connect codex NAME undo`,
     which puts the URL back, byte for byte when nothing else changed the
     file.

5. Only if the user clearly agrees:

   ```sh
   KIT/bin/agent-kit-mcp connect codex NAME apply --yes [--allow tool1,tool2]
   KIT/bin/agent-kit-start
   ```

6. Report what changed, that Codex uses the kit for the server from its
   next start, and the dashboard's address that `agent-kit-start` printed.
