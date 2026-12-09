---
name: setup-hooks
description: Start the local ngx_mruby of ngx-mruby-agent-kit and connect this plugin's PreToolUse hook to it, so that the kit's rules written in Ruby can stop Antigravity CLI's tool calls and the dashboard records them, after showing the user the change and getting their agreement. The CLI's settings and its sign-in are not changed.
disable-model-invocation: true
---

# Set up the tool rules and the record of tool calls

The kit's scripts are in the `bin` directory of this plugin, three
directories above this file (`antigravity/skills/setup-hooks/SKILL.md`);
call it KIT and use its absolute path. Do the steps in order, and stop at
the first one that fails, telling the user what failed.

Never ask the user for an API key or for their sign-in, never print a key
or a token, and never read `hook.curl` or `kit.env` aloud: they hold the
kit's hook token.

1. Check the version: run `agy --version`. The hook needs Antigravity CLI
   1.5.27 or later. With an earlier version, stop and tell the user: before
   1.5.27 the CLI let a call that a hook denied run anyway, on a tool
   without static permission resources.

2. Start the local ngx_mruby:

   ```sh
   KIT/bin/agent-kit-start
   ```

   If Docker is missing or not running, stop and tell the user; do not
   install or start Docker yourself.

3. Ask the user one question before the plan: when the local ngx_mruby
   does not answer the hook within 3 seconds, should the tool call go on
   (the default, recommended: the agent keeps working when the kit is
   stopped), or be stopped? Use `--block-on-failure` below only if they
   choose to stop.

4. Show the change. The plan changes nothing:

   ```sh
   KIT/bin/agent-kit-connect antigravity-hooks plan
   ```

   (with `--block-on-failure` if the user chose it). Show the user its
   whole output, unchanged, in a code block.

5. Before asking, tell the user these points, in your own words:

   - The plugin's hook is installed with the plugin; until this setup
     writes `hook.curl`, it lets every call go on. After it, each tool call
     asks the local ngx_mruby first, and a rule may stop it (by default,
     only `git push` to main or master in `run_command`). The kit records
     the calls per session and tool, and keeps no command, file or other
     input of a tool.
   - The rules only stop calls; the CLI's own permission settings and
     prompts stay in force.
   - A stop of the kit on `run_command` (the tool that `no-push-to-main`
     reads) blocks the call, also in an interactive session: the CLI's
     hooks page defines a deny as a hard block, and `run_command` has a
     permission resource (`command(...)`). Only on a tool without static
     permission resources is a stop, in an interactive session, a prompt
     for a one-time approval that the user can accept; in a headless
     (`-p`) or autonomous run, the call is denied (the CLI's CHANGELOG,
     1.5.27).
   - The CLI exports no telemetry, so the dashboard shows no tokens or cost
     for these sessions; the `setup` skill sends the model requests through
     the proxy with a Gemini API key, for that.
   - To undo: run the `undo-hooks` skill, or
     `KIT/bin/agent-kit-connect antigravity-hooks undo`.

   Also give the dashboard's address, which `agent-kit-start` printed.

6. Ask the user whether to write the change. Only if they clearly agree:

   ```sh
   KIT/bin/agent-kit-connect antigravity-hooks apply --yes
   ```

   (with `--block-on-failure` if the user chose it).

7. Report what was written and where, and that the rules are set in
   `kit.env` of the kit's state directory and in the rule files of its
   `rules` directory (README.md has the format), followed by
   `agent-kit-start`.

This skill does not help get around a provider's rate or usage limits.
