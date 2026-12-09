---
name: setup-subscription
description: Start the local ngx_mruby of ngx-mruby-agent-kit and have Codex send it its own telemetry (an otlp-http log exporter in [otel] of config.toml), and turn on the plugin's tool and prompt hooks, after showing the user the exact change and getting their agreement. The model traffic stays between Codex and OpenAI; no key or sign-in is involved.
---

# Set up the subscription track for Codex

The kit's scripts are in the `bin` directory of this plugin, three
directories above this file (`codex/skills/setup-subscription/SKILL.md`).
Call that directory KIT below and use its absolute path. Do the steps in
order, and stop at the first one that fails, telling the user what failed.

Never ask the user for an API key or for their sign-in, never print a key
or a token, and never read `hook.curl` or `kit.env` aloud: they hold the
kit's hook token.

1. Start the local ngx_mruby:

   ```sh
   KIT/bin/agent-kit-start
   ```

   It checks that Docker and its Compose plugin are installed and running,
   adds the hook token and the settings of this track to `kit.env` when
   they are missing, and starts ngx_mruby on 127.0.0.1. If Docker is
   missing or not running, stop and tell the user; do not install or start
   Docker yourself.

2. Ask the user one question before the plan: when the local ngx_mruby
   does not answer a hook within 3 seconds, should the tool call or the
   prompt go on (the default, recommended: the agent keeps working when
   the kit is stopped), or be stopped? Use `--block-on-failure` below only
   if they choose to stop.

3. Show the change. Run the plan, which changes nothing:

   ```sh
   KIT/bin/agent-kit-connect codex-subscription plan
   ```

   (with `--block-on-failure` if the user chose it). Show the user its
   whole output, unchanged, in a code block.

4. Before asking, tell the user these points, in your own words:

   - The line goes to `[otel]` of `config.toml` in `CODEX_HOME`
     (`~/.codex` by default), because Codex reads `[otel]` only there, not
     from a project's `.codex/config.toml`. It applies to every project,
     from the next start of Codex.
   - Codex then sends its log events to the local ngx_mruby: model
     requests, tokens, the time to the first token, tools and their times,
     and the estimated cost of a turn when Codex knows it. The kit keeps
     counts of them; it drops the email, the account id, prompts and the
     arguments and output of tools that the events carry, before it stores
     anything.
   - The plugin's hooks are installed with the plugin. Codex runs a hook of
     a plugin only after the user has reviewed and trusted it (`/hooks` in
     Codex), and asks again when the plugin changes. Until this setup
     writes `hook.curl`, the hooks do nothing. After it, each tool call and
     each prompt asks the local ngx_mruby first: a rule may stop a tool call
     (by default, only `git push` to main or master), and the day's
     thresholds in `kit.env` may warn or stop a prompt (none by default).
   - The rules only stop calls; Codex's own approval and sandbox settings
     stay in force.
   - To undo: run the `undo-subscription` skill, or from a shell
     `KIT/bin/agent-kit-connect codex-subscription undo`. It removes only
     the line (or the `[otel]` table) that the setup added, and restores
     `config.toml` byte for byte when nothing else changed it.

   Also give the dashboard's address, which `agent-kit-start` printed.

5. Ask the user whether to write the change shown in step 3. Write it only
   if they clearly agree:

   ```sh
   KIT/bin/agent-kit-connect codex-subscription apply --yes
   ```

   (with `--block-on-failure` if the user chose it). If they do not agree,
   write nothing.

6. Report what was written and where, that the telemetry starts with the
   next start of Codex, that the hooks run once the user trusts them in
   `/hooks`, and that the rules and thresholds are set in `kit.env` of the
   kit's state directory and in the rule files of its `rules` directory
   (README.md has the format), followed by `agent-kit-start`.

This skill does not help get around a provider's rate or usage limits.
