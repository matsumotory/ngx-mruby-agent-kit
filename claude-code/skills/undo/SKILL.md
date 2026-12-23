---
name: undo
description: Undo the setup of ngx-mruby-agent-kit for this project - remove the ANTHROPIC_BASE_URL that setup added to .claude/settings.local.json, restoring the file byte for byte when nothing else changed it - and optionally stop the local proxy.
disable-model-invocation: true
---

# Undo the setup for this project

Run from the project root (PROJECT, its absolute path):

```sh
"${CLAUDE_PLUGIN_ROOT}/bin/agent-kit-connect" claude-code undo --project PROJECT
```

- When nothing changed the file after the setup, it restores
  `.claude/settings.local.json` as it was before, byte for byte, or removes
  it (and the `.claude` directory) if the setup created them. With no
  earlier setup, it says there is nothing to undo.
- When something else changed the file after the setup (Claude Code saves
  permission grants there), it removes only the `ANTHROPIC_BASE_URL` that
  the setup added and keeps the other changes.
- When `ANTHROPIC_BASE_URL` itself was changed after the setup, it refuses
  and changes nothing. Show the user its message. Only if the user then
  asks to discard every change made since the setup, run it again with
  `--force`, which puts back the copy kept before the setup.
- When a symbolic link now leads out of the project to another file than
  the setup wrote, it refuses and changes nothing. Show the user the place
  that it names; add `--outside-project` only if the user says that this
  file is the one to change.

Tell the user that the next Claude Code session in this project talks to
the provider directly again; this session keeps the setting it started
with.

Then ask whether to stop the proxy as well. If yes:

```sh
"${CLAUDE_PLUGIN_ROOT}/bin/agent-kit-stop"
```

Stopping it removes the records of the sessions. Other projects that use
the proxy lose it too.
