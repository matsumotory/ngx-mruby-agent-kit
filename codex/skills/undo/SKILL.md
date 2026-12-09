---
name: undo
description: Undo the Codex setup of ngx-mruby-agent-kit - remove the provider block that setup appended to config.toml and the agent-kit profile file - and optionally stop the local proxy.
---

# Undo the Codex setup

The kit's scripts are in the `bin` directory of this plugin, three
directories above this file (`codex/skills/undo/SKILL.md`); call it KIT.

```sh
KIT/bin/agent-kit-connect codex undo
```

- It removes the block `[model_providers.ngx_mruby_agent_kit]` that the
  setup appended to `config.toml` in `CODEX_HOME`, and keeps what Codex
  saved there since (trusted projects); when nothing else changed the
  file, it is byte for byte what it was before. It removes the profile file
  `agent-kit.config.toml` (or restores it, if it existed before).
- It checks both files first. When the appended block or the profile file
  was itself edited, it refuses and changes neither file. Show the user its
  message, and run it again with `--force` only if the user asks to
  discard every change made since the setup. When the subscription track
  is set up too, `--force` undoes both setups, back to the copy of
  `config.toml` kept before the first of them, and removes the hook file
  of the subscription track; tell the user so before running it.

Then ask whether to stop the proxy as well (`KIT/bin/agent-kit-stop`).
Stopping it removes the records of the sessions.
