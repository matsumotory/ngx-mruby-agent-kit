---
name: undo-subscription
description: Undo the subscription track of ngx-mruby-agent-kit - remove the telemetry variables and the status line of the plan usage that its setup added to the user's ~/.claude/settings.json, restoring the file byte for byte when nothing else changed it, and the hook file and the status line command of the plugin's data directory - and optionally stop the local ngx_mruby.
disable-model-invocation: true
---

# Undo the subscription track

```sh
"${CLAUDE_PLUGIN_ROOT}/bin/agent-kit-connect" claude-code-subscription undo --data-dir "${CLAUDE_PLUGIN_DATA}"
```

- When nothing changed the user's `settings.json` after the setup, it is
  restored byte for byte, or removed (with the directory) if the setup
  created it. When Claude Code saved something there since, only the four
  telemetry variables of the setup are removed, and `statusLine` is put
  back as it was before the plan usage option (or removed, if there was
  none).
- When one of those variables, or the `statusLine` that the setup wrote,
  was changed after the setup, it refuses and changes nothing. Show the user its message. Only if the user then asks to
  discard every change made since the setup, run it again with `--force`.
- It removes `hook.curl`, `hook-block-on-failure` and the status line
  command `statusline` from the plugin's data directory, so the plugin's
  hooks do nothing again.

Tell the user that the next Claude Code session no longer sends its
telemetry to the kit. Then ask whether to stop the local ngx_mruby. If yes:

```sh
"${CLAUDE_PLUGIN_ROOT}/bin/agent-kit-stop"
```

Stopping it removes the records, and the API key track of any project that
uses it stops working too.
