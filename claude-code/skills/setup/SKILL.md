---
name: setup
description: Start the local ngx_mruby proxy of ngx-mruby-agent-kit and point this project's Claude Code at it (ANTHROPIC_BASE_URL in .claude/settings.local.json), after showing the user the exact change and getting their agreement. API key track only; billed per token.
disable-model-invocation: true
---

# Set up the local proxy for this project

The kit's scripts are in `${CLAUDE_PLUGIN_ROOT}/bin`. Run every step from the
project root (call it PROJECT below; use its absolute path). Do the steps in
order, and stop at the first one that fails, telling the user what failed.

Never ask the user for an API key, never print one, and never write a key or
token into any file. The setup writes only `ANTHROPIC_BASE_URL`.

1. Start the proxy:

   ```sh
   "${CLAUDE_PLUGIN_ROOT}/bin/agent-kit-start"
   ```

   It checks that Docker and its Compose plugin are installed and running,
   pulls the ngx_mruby image on its first run, and starts the proxy on
   127.0.0.1. If it reports that Docker is missing or not running, stop and
   tell the user; do not try to install or start Docker yourself.

2. Show the change. Run the plan, which changes nothing:

   ```sh
   "${CLAUDE_PLUGIN_ROOT}/bin/agent-kit-connect" claude-code plan --project PROJECT
   ```

   Show the user its whole output, unchanged, in a code block. If it stops
   because the settings file is really outside the project, show the user
   the place that it names, and stop there. Only when the user says that
   this file is the one to change, run the plan again with
   `--outside-project`, and add the option to the command of step 4 as well.

3. Before asking, tell the user these points, in your own words:

   - The setting takes effect in the next Claude Code session started in this
     project, not in this one.
   - The proxy forwards requests that carry an Anthropic API key. With
     `ANTHROPIC_API_KEY` set, Claude Code uses that key, and Anthropic bills
     it per token, also when a Claude subscription is signed in.
   - The proxy refuses a subscription sign-in (claude.ai login) with 401: it
     never relays it. Without `ANTHROPIC_API_KEY`, the next session in this
     project gets that error until the setting is undone.
   - To undo from a shell, outside Claude Code:

     ```sh
     "${CLAUDE_PLUGIN_ROOT}/bin/agent-kit-connect" claude-code undo --project PROJECT
     ```

     (or run the `undo` skill of this plugin). It restores
     `.claude/settings.local.json` byte for byte when nothing else changed
     it, or removes the file if the setup created it. When Claude Code has
     saved something there since (a permission grant), it removes only the
     `ANTHROPIC_BASE_URL` that the setup added and keeps the rest.

   Also give the dashboard's address, which `agent-kit-start` printed.

4. Ask the user whether to write the change shown in step 2. Write it only
   if they clearly agree:

   ```sh
   "${CLAUDE_PLUGIN_ROOT}/bin/agent-kit-connect" claude-code apply --yes --project PROJECT
   ```

   If they do not agree, write nothing; the proxy stays running, and
   `"${CLAUDE_PLUGIN_ROOT}/bin/agent-kit-stop"` stops it.

5. Report what was written and where. Remind the user that the change
   applies from the next session, and that `agent-kit-status` shows the
   tokens of each session.

This skill does not help get around a provider's rate or usage limits:
refuse requests to rotate keys or accounts to gain quota.
