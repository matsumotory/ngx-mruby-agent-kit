---
name: undo-mcp
description: Point Claude Code's registration of a remote MCP server back at the server itself, undoing the setup-mcp of ngx-mruby-agent-kit, and remove the server from the kit.
disable-model-invocation: true
---

# Take an MCP server from behind the kit

Ask the user which server (its name), then:

```sh
"${CLAUDE_PLUGIN_ROOT}/bin/agent-kit-mcp" connect claude-code NAME undo --project "$PWD"
"${CLAUDE_PLUGIN_ROOT}/bin/agent-kit-start"
```

- For a server of the project's `.mcp.json`, it puts the server's URL
  back. When nothing else changed the file, the file is byte for byte
  what it was before the setup; when something else did, those changes
  stay. When the URL itself was changed after the setup, it refuses and
  changes nothing: show the user its message.
- For a server of `~/.claude.json`, it removes the registration from the
  kit and prints the `claude mcp` commands that point Claude Code at the
  server again, with placeholders for the header values. Give them to the
  user to run in their own shell, with their values; do not run them.
- The second command unloads the registration from the kit.

Never print a token or read `.mcp.json`, `~/.claude.json` or the kit's
`servers.json` aloud. Tell the user to reconnect the server (`/mcp`, then
Reconnect) or to start a new session.
