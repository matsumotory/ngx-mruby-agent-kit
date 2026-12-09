---
name: setup-subscription
description: Start the local ngx_mruby of ngx-mruby-agent-kit and have Claude Code send it its own telemetry (OTEL_* variables in the user's ~/.claude/settings.json) and its tool and prompt hooks, and, if the user chooses, the plan usage from its status line, after showing the user the exact change and getting their agreement. The model traffic stays between Claude Code and Anthropic; no key or sign-in is involved.
disable-model-invocation: true
---

# Set up the subscription track

The kit's scripts are in `${CLAUDE_PLUGIN_ROOT}/bin`, and the plugin's
data directory is `${CLAUDE_PLUGIN_DATA}`. Do the steps in order, and stop
at the first one that fails, telling the user what failed.

Never ask the user for an API key or for their sign-in, never print a key
or a token, and never read `hook.curl` or `kit.env` aloud: they hold the
kit's hook token.

1. Start the local ngx_mruby:

   ```sh
   "${CLAUDE_PLUGIN_ROOT}/bin/agent-kit-start"
   ```

   It checks that Docker and its Compose plugin are installed and running,
   pulls the ngx_mruby image on its first run, adds the hook token and the
   settings of this track to `kit.env` when they are missing, and starts
   ngx_mruby on 127.0.0.1. If Docker is missing or not running, stop and
   tell the user; do not install or start Docker yourself.

2. Ask the user two questions before the plan:

   - When the local ngx_mruby does not answer a hook within 3 seconds,
     should the tool call or the prompt go on (the default, recommended:
     the agent keeps working when the kit is stopped), or be stopped? Use
     `--block-on-failure` below only if they choose to stop.
   - Should the kit also receive the plan usage, so that a prompt can be
     warned or stopped at a used share of the plan's five-hour or seven-day
     window? Claude Code passes these values only to its status line
     command, so this option changes `statusLine` in the user's settings:
     the kit's command runs the status line command that is there now (if
     any) and keeps its output. The values exist only for Pro, Max and
     Ultra subscribers, and only after a session's first response. Off by
     default. Use `--plan-usage` below only if they choose it.

3. Show the change. Run the plan, which changes nothing:

   ```sh
   "${CLAUDE_PLUGIN_ROOT}/bin/agent-kit-connect" claude-code-subscription plan --data-dir "${CLAUDE_PLUGIN_DATA}"
   ```

   (with `--block-on-failure` and `--plan-usage` as the user chose). Show
   the user its whole output, unchanged, in a code block.

4. Before asking, tell the user these points, in your own words:

   - The lines go to the user's settings (`~/.claude/settings.json`, or
     `settings.json` in `CLAUDE_CONFIG_DIR`), because Claude Code reads its
     telemetry variables only from there or from the shell, not from a
     project. They apply to every project, from the next session.
   - Claude Code then sends its telemetry events to the local ngx_mruby:
     requests, models, tokens, the estimated cost at list price, tools and
     their times. The kit keeps counts of them; it does not keep the email,
     account ids, prompts or tool input that the events or hooks may carry.
   - The plugin's hooks are already installed with the plugin; until this
     setup writes `hook.curl`, they do nothing. After it, each tool call
     and each prompt asks the local ngx_mruby first: a rule may stop a tool
     call (by default, only `git push` to main or master), and the day's
     thresholds in `kit.env` may warn or stop a prompt (none by default).
   - The rules only stop calls; Claude Code's own permission settings and
     prompts stay in force.
   - With the plan usage option: the plan shows the `statusLine` that the
     setup writes; the status line command that is there now becomes its
     argument, and the plan does not show that command. On each update,
     the kit's command sends the session id and the used percentage and
     reset time of the two windows, nothing else. If the plan prints notes
     on a project's `statusLine`, `disableAllHooks`, managed settings or
     workspace trust, tell the user that in those cases Claude Code does
     not run the status line of the user's settings, so the kit receives
     no plan usage there. The status line shows what it showed before; without a status line before, Claude Code shows an
     empty status line row and hides some footer hints. The thresholds are
     `AGENT_KIT_PLAN_WARN_PERCENT` and `AGENT_KIT_PLAN_STOP_PERCENT` in
     `kit.env` (none by default). Before uninstalling the plugin, run the
     undo, because the status line command lives in the plugin's data
     directory.
   - To undo: run the `undo-subscription` skill, or from a shell
     `"${CLAUDE_PLUGIN_ROOT}/bin/agent-kit-connect" claude-code-subscription undo --data-dir "${CLAUDE_PLUGIN_DATA}"`.
     It removes only these variables (and puts `statusLine` back as it
     was), and restores the file byte for byte when nothing else changed
     it.

   Also give the dashboard's address, which `agent-kit-start` printed.

5. Ask the user whether to write the change shown in step 3. Write it only
   if they clearly agree:

   ```sh
   "${CLAUDE_PLUGIN_ROOT}/bin/agent-kit-connect" claude-code-subscription apply --yes --data-dir "${CLAUDE_PLUGIN_DATA}"
   ```

   (with `--block-on-failure` and `--plan-usage` as the user chose). If
   they do not agree, write nothing. The plan usage option can also be
   added later, by running steps 3 and 5 with `--plan-usage` on a track
   that is set up.

6. Report what was written and where, that the telemetry starts with the
   next session, and that the rules and thresholds are set in `kit.env` of
   the kit's state directory and in the rule files of its `rules`
   directory (README.md has the format), followed by `agent-kit-start`.

This skill does not help get around a provider's rate or usage limits.
