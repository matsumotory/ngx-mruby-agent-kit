---
name: undo-subscription
description: Undo the subscription track of ngx-mruby-agent-kit for Codex - remove the log exporter that its setup added to [otel] of config.toml, restoring the file byte for byte when nothing else changed it, and the hook file of the kit's state directory - and optionally stop the local ngx_mruby.
---

# Undo the subscription track for Codex

The kit's scripts are in the `bin` directory of this plugin, three
directories above this file (`codex/skills/undo-subscription/SKILL.md`);
call it KIT.

```sh
KIT/bin/agent-kit-connect codex-subscription undo
```

- When nothing changed `config.toml` after the setup, it is restored byte
  for byte. When Codex or the user changed something else in it since,
  only the line (or the `[otel]` table) that the setup added is removed,
  and the other changes stay. The API key track's provider, when it is set
  up too, stays.
- When the added line was itself edited, or lines were added under the
  `[otel]` table that the setup appended, it refuses and changes nothing.
  Show the user its message. Only if the user then asks to discard every
  change made since the setup, run it again with `--force`. When the API
  key track is set up too, `--force` undoes both setups, back to the copy
  of `config.toml` kept before the first of them, and removes the profile
  file `agent-kit.config.toml`; tell the user so before running it.
- It removes `hook.curl` (and `hook-block-on-failure`) from the directory
  `codex` of the kit's state directory, so the plugin's hooks do nothing
  again.

Tell the user that Codex no longer sends its telemetry to the kit from its
next start. Then ask whether to stop the local ngx_mruby. If yes:

```sh
KIT/bin/agent-kit-stop
```

Stopping it removes the records, and the API key track stops working too.
