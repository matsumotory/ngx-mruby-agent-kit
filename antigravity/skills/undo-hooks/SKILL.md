---
name: undo-hooks
description: Disconnect this plugin's PreToolUse hook from the local ngx_mruby of ngx-mruby-agent-kit (remove hook.curl), so that the hook lets every tool call go on, and optionally stop the local ngx_mruby.
disable-model-invocation: true
---

# Undo the setup of the tool rules

The kit's scripts are in the `bin` directory of this plugin, three
directories above this file (`antigravity/skills/undo-hooks/SKILL.md`);
call it KIT and use its absolute path.

```sh
KIT/bin/agent-kit-connect antigravity-hooks undo
```

It removes `hook.curl` and `hook-block-on-failure` from the directory
`antigravity` of the kit's state directory. The hook stays installed with
the plugin and lets every call go on; to remove it, uninstall or disable
the plugin (`agy plugin disable ngx-mruby-agent-kit`).

Then ask whether to stop the local ngx_mruby as well. If yes:

```sh
KIT/bin/agent-kit-stop
```

Stopping it removes the records of the sessions, also those of other
agents that use it.
