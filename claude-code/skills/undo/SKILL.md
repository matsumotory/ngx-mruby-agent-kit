---
name: undo
description: Undo the setup of ngx-mruby-agent-kit for this project - restore .claude/settings.local.json byte for byte as it was before the setup - and optionally stop the local proxy.
disable-model-invocation: true
---

# Undo the setup for this project

Run from the project root (PROJECT, its absolute path):

```sh
"${CLAUDE_PLUGIN_ROOT}/bin/agent-kit-connect" claude-code undo --project PROJECT
```

- It restores `.claude/settings.local.json` as it was before the setup, byte
  for byte, or removes it (and the `.claude` directory) if the setup created
  them. With no earlier setup, it says there is nothing to undo.
- If the file was edited after the setup, it refuses and changes nothing, so
  that the user's later edits are not lost. Show the user its message. Only
  if the user then asks to discard those edits, run it again with
  `--force`.

Tell the user that the next Claude Code session in this project talks to
the provider directly again; this session keeps the setting it started
with.

Then ask whether to stop the proxy as well. If yes:

```sh
"${CLAUDE_PLUGIN_ROOT}/bin/agent-kit-stop"
```

Stopping it removes the records of the sessions. Other projects that use
the proxy lose it too.
