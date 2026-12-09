# No MCP servers

`bin/agent-kit-start` mounts the directory `mcp` of the kit's state
directory in place of this one, with `servers.json` (the MCP servers behind
the kit, which `bin/agent-kit-mcp` writes) and `pins.json` (their saved
pins). This directory is used only when the proxy is started some other
way, and registers no server.
