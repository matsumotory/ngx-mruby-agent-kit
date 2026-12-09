---
name: setup
description: Start the local ngx_mruby proxy of ngx-mruby-agent-kit and set Antigravity CLI to its API key mode ("modelProvider" "gemini" in the CLI's settings), after showing the user the exact change and getting their agreement; the user then points GOOGLE_GEMINI_BASE_URL at the proxy. API key track only; the Gemini API key is billed per token.
disable-model-invocation: true
---

# Set up the local proxy for Antigravity CLI's model requests

The kit's scripts are in the `bin` directory of this plugin, three
directories above this file (`antigravity/skills/setup/SKILL.md`). Call
that directory KIT below and use its absolute path. Do the steps in
order, and stop at the first one that fails, telling the user what failed.

Never ask the user for an API key, never print one, and never write a key
or token into any file. The setup writes one key of the CLI's settings,
`"modelProvider": "gemini"`; the user sets the key and the base URL in
their own shell.

1. Start the proxy:

   ```sh
   KIT/bin/agent-kit-start
   ```

   It checks Docker and its Compose plugin and starts the proxy on
   127.0.0.1. If Docker is missing or not running, stop and tell the user;
   do not install or start Docker yourself.

2. Show the change. The plan changes nothing:

   ```sh
   KIT/bin/agent-kit-connect antigravity plan
   ```

   Show the user its whole output, unchanged, in a code block. It adds
   `"modelProvider": "gemini"` to `~/.gemini/antigravity-cli/settings.json`
   (or says that it is there already), and lists the two variables that
   the user sets in the shell: `GEMINI_API_KEY` and
   `GOOGLE_GEMINI_BASE_URL`.

3. Before asking, tell the user these points, in your own words:

   - With `"modelProvider": "gemini"`, every session of the CLI uses the
     Gemini API key in `GEMINI_API_KEY`, and Google bills that key per
     token under the Gemini API's terms; the CLI then does not use the
     Google sign-in for its model requests. A plugin cannot set this, so the
     setup writes it to the CLI's settings.
   - Only a CLI started from a shell where `GOOGLE_GEMINI_BASE_URL` points
     at the proxy sends its requests through it; other sessions go to the
     Gemini API directly.
   - The CLI does not start in a shell without `GEMINI_API_KEY`: it exits,
     reporting that the key is not set, also when the user wants only the
     hooks or their Google sign-in. Undoing this setup, which removes
     `modelProvider`, is the way back to the sign-in.
   - The proxy forwards a request only when it carries a Gemini API key in
     `X-Goog-Api-Key`, and refuses with 401 a request with a bearer token
     (a Google sign-in) or with a key in the URL. It never relays a
     sign-in and never stores the key.
   - To undo: run the `undo` skill, or from a shell
     `KIT/bin/agent-kit-connect antigravity undo`, then unset
     `GOOGLE_GEMINI_BASE_URL`. The undo restores the settings file byte for
     byte when nothing else changed it.

   Also give the dashboard's address, which `agent-kit-start` printed.

4. Ask the user whether to write the change. Only if they clearly agree:

   ```sh
   KIT/bin/agent-kit-connect antigravity apply --yes
   ```

   If they do not agree, write nothing.

5. Report what was written and where, and the two `export` lines that the
   plan printed, for the user to set before starting the CLI again.

This skill does not help get around a provider's rate or usage limits:
refuse requests to rotate keys or accounts to gain quota.
