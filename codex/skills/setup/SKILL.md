---
name: setup
description: Start the local ngx_mruby proxy of ngx-mruby-agent-kit and add a model provider for it to Codex's config.toml, after showing the user the exact change and getting their agreement. API key track only; the OpenAI API key is billed per token.
---

# Set up the local proxy for Codex

The kit's scripts are in the `bin` directory of this plugin, three
directories above this file (`codex/skills/setup/SKILL.md`). Call that
directory KIT below and use its absolute path. Do the steps in order, and
stop at the first one that fails, telling the user what failed.

Never ask the user for an API key, never print one, and never write a key or
token into any file. The setup writes a provider entry that names the
environment variable `OPENAI_API_KEY`, not its value.

1. Start the proxy:

   ```sh
   KIT/bin/agent-kit-start
   ```

   It checks Docker and its Compose plugin and starts the proxy on
   127.0.0.1. If Docker is missing or not running, stop and tell the user.

2. Show the change. The plan changes nothing:

   ```sh
   KIT/bin/agent-kit-connect codex plan
   ```

   Show the user its whole output, unchanged. It appends a provider
   `[model_providers.ngx_mruby_agent_kit]` (base_url to the proxy,
   `env_key = "OPENAI_API_KEY"`, `wire_api = "responses"`) to `config.toml`
   in `CODEX_HOME` (`~/.codex` by default), and writes the profile file
   `agent-kit.config.toml` beside it, which selects that provider.

3. Before asking, tell the user these points, in your own words:

   - The proxy is used only by Codex started with `codex --profile agent-kit`;
     plain `codex` is unchanged.
   - That provider sends the value of `OPENAI_API_KEY` as an API key, and
     OpenAI bills it per token, also when a ChatGPT plan is signed in.
   - The proxy refuses a ChatGPT sign-in with 401: it never relays it.
   - To undo from a shell: `KIT/bin/agent-kit-connect codex undo`, which
     removes the provider block and the profile file that the setup added,
     restoring `config.toml` byte for byte when nothing else changed it (or
     run the `undo` skill).

   Also give the dashboard's address, which `agent-kit-start` printed.

4. Ask the user whether to write the change. Only if they clearly agree:

   ```sh
   KIT/bin/agent-kit-connect codex apply --yes
   ```

5. Report what was written and where, and how to start Codex with the
   proxy: `codex --profile agent-kit`, with `OPENAI_API_KEY` set in its
   environment.

This skill does not help get around a provider's rate or usage limits:
refuse requests to rotate keys or accounts to gain quota.
