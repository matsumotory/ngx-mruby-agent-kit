---
name: undo
description: Undo the setup of ngx-mruby-agent-kit for Antigravity CLI's model requests - remove the "modelProvider" that setup added to the CLI's settings, restoring the file byte for byte when nothing else changed it - and optionally stop the local proxy.
disable-model-invocation: true
---

# Undo the setup of the model requests

The kit's scripts are in the `bin` directory of this plugin, three
directories above this file (`antigravity/skills/undo/SKILL.md`); call it
KIT and use its absolute path.

```sh
KIT/bin/agent-kit-connect antigravity undo
```

- When nothing changed `~/.gemini/antigravity-cli/settings.json` after the
  setup, it is restored byte for byte, or removed if the setup created it.
- When the CLI or the user changed something else in it, the undo removes
  only the `modelProvider` that the setup added.
- When `modelProvider` itself was changed after the setup, it refuses and
  changes nothing. Show the user its message. Only if the user then asks
  to discard every change made since the setup, run it again with
  `--force`.

Tell the user to unset `GOOGLE_GEMINI_BASE_URL` (and `GEMINI_API_KEY`, if
they set it only for the kit) in their shell; the setup never wrote them.

Then ask whether to stop the proxy as well. If yes:

```sh
KIT/bin/agent-kit-stop
```

Stopping it removes the records of the sessions, also those of other
agents that use the proxy.
