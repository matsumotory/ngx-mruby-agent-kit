---
name: setup-mcp
description: Put a remote MCP server that Claude Code reaches over HTTP with a token in a header behind the local ngx_mruby of ngx-mruby-agent-kit, which stops calls outside an allow-list, stops a tool whose description changed, and counts the calls. Shows the exact change and makes it only after the user agrees. No header value is read or copied.
disable-model-invocation: true
---

# Put an MCP server behind the kit

The kit's scripts are in `${CLAUDE_PLUGIN_ROOT}/bin`. Do the steps in
order, and stop at the first one that fails, telling the user what failed.

Never ask the user for a token, never print one, and never read aloud
`.mcp.json`, `~/.claude.json`, `kit.env` or the kit's `servers.json`: they
hold tokens, keys or URLs with keys. Use only the output of the commands
below, which leaves them out.

1. Ask the user which server (its name in Claude Code) and, if they want
   one, which tools may run (an allow-list; every tool when there is
   none). `claude mcp list` shows the names, but it connects to every
   server; prefer to ask.

2. Start the local ngx_mruby:

   ```sh
   "${CLAUDE_PLUGIN_ROOT}/bin/agent-kit-start"
   ```

   If Docker is missing or not running, stop and tell the user; do not
   install or start Docker yourself.

3. Show the change. The plan changes nothing:

   ```sh
   "${CLAUDE_PLUGIN_ROOT}/bin/agent-kit-mcp" connect claude-code NAME plan --project "$PWD" [--allow tool1,tool2]
   ```

   Show the user its whole output, unchanged, in a code block. If it
   refuses the server (no header token, so it may sign in with OAuth; not
   an HTTP server; a URL with a variable; a name that more than one scope
   defines, of which Claude Code uses only one), tell the user why, in your
   own words, and stop. If it stops because `.mcp.json` is really outside the
   project, show the user the place that it names; only when the user says
   that this file is the one to change, run the plan again with
   `--outside-project`, and add the option to `apply` as well.

4. Before asking, tell the user these points, in your own words:

   - For a server of the project's `.mcp.json`, only the server's URL
     changes, to the kit's address; its headers stay, and Claude Code
     sends them to the kit, which passes them on and never stores or shows
     them. For a server of `~/.claude.json` (local or user scope), the kit
     does not write that file, because Claude Code rewrites it while it
     runs: the user runs the two printed commands, putting their own
     header values where the placeholders are.
   - The kit stops a call of a tool outside the allow-list; it pins the
     description and input schema of each tool when it first reads them,
     and stops a tool whose description or schema changes until the user
     accepts the change (`agent-kit-mcp diff`, which prints the `accept`
     command for that change); it stops the tools that it could not pin,
     and every call to the server after a list that the agent got and the
     kit could not read (such as one over 1 MB), until the user reconnects
     the server and runs `agent-kit-mcp clear NAME`, unless the user
     chooses `--allow-unpinned`.
   - It counts the calls per server, tool and day; it keeps no argument,
     result or token.
   - A server that asks for an OAuth sign-in is not relayed.
   - To undo: the `undo-mcp` skill, or from a shell
     `"${CLAUDE_PLUGIN_ROOT}/bin/agent-kit-mcp" connect claude-code NAME undo --project "$PWD"`.

5. Ask whether to make the change. Only if the user clearly agrees:

   ```sh
   "${CLAUDE_PLUGIN_ROOT}/bin/agent-kit-mcp" connect claude-code NAME apply --yes --project "$PWD" [--allow tool1,tool2]
   "${CLAUDE_PLUGIN_ROOT}/bin/agent-kit-start"
   ```

   The second command loads the registration.

6. Report what changed and where. For `.mcp.json`, tell the user to
   reconnect the server (`/mcp`, then Reconnect) or to start a new
   session. For `~/.claude.json`, give them the printed commands to run in
   their own shell, as printed (a local-scope server's commands start with
   `cd` into the project); do not run them yourself, because they need the
   user's header values. Give the dashboard's address, which
   `agent-kit-start` printed.
