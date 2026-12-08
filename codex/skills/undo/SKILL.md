---
name: undo
description: Undo the Codex setup of ngx-mruby-agent-kit - restore config.toml byte for byte and remove the agent-kit profile file - and optionally stop the local proxy.
---

# Undo the Codex setup

The kit's scripts are in the `bin` directory of this plugin, three
directories above this file (`codex/skills/undo/SKILL.md`); call it KIT.

```sh
KIT/bin/agent-kit-connect codex undo
```

- It restores `config.toml` in `CODEX_HOME` as it was before the setup,
  byte for byte, and removes the profile file `agent-kit.config.toml` (or
  restores it, if it existed before).
- If a file was edited after the setup, it refuses and changes nothing.
  Show the user its message, and run it again with `--force` only if the
  user asks to discard those edits.

Then ask whether to stop the proxy as well (`KIT/bin/agent-kit-stop`).
Stopping it removes the records of the sessions.
