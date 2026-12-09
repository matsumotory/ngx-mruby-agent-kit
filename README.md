# ngx-mruby-agent-kit

**Early prototype.** Interfaces, file layout and settings will change, and
nothing here is released yet. The tests run against mock providers. Against
the providers' real APIs, the API key track has been checked as follows:

- Codex CLI 0.174.0 with an OpenAI API key, started with
  `codex --profile agent-kit` (the profile that
  `agent-kit-connect codex apply --yes` writes): its responses reach it
  unchanged, and the proxy records its `session-id`, the model and the
  tokens.
- Claude Code 2.1.221 with an Anthropic API key, run from the Claude Agent
  SDK 0.2.190 for Python: its responses reach it unchanged, the proxy
  records its `x-claude-code-session-id`, and the input, output and
  prompt-cache write tokens that the proxy reads from the stream equal the
  usage that the SDK reports.
- A plain streamed call of the Messages API reaches the caller unchanged
  and is recorded.
- A request with a mark of a subscription sign-in (an `oauth-` value in
  `anthropic-beta`, a key that starts with `sk-ant-oat`, or a
  `chatgpt-account-id` header) is refused with 401 and is not sent to the
  provider.

ngx-mruby-agent-kit runs [ngx_mruby](https://github.com/matsumotory/ngx_mruby)
(nginx with Ruby handlers) on your own machine, next to your coding agent,
so that you can see what the agent sends to its model API, how many tokens
each session uses, and stop a session or a day at a token budget.

It is built for Claude Code and Codex CLI: it has a plugin for each, and
its tests send the requests that these agents are documented to send. It
is not made, endorsed or supported by Anthropic or OpenAI.

## Two tracks

- **API key track** (this prototype). The agent sends its model requests
  through a local ngx_mruby on `127.0.0.1`, which passes them to the
  provider's API with your own API key, unchanged, and records the tokens
  of each session. **With an API key, the provider bills that key per
  token**, also when you are signed in to a subscription in the same agent.
  The kit never relays a subscription sign-in: a request without an API
  key, or with a subscription's token, is refused with 401.
- **Subscription track** (planned). For agents signed in to a Claude or
  ChatGPT plan, the model traffic goes to the provider directly; ngx_mruby
  sits beside the agent and works with what the agent itself sends to a
  local service (its telemetry and its hook events), and with remote MCP
  servers that authenticate with a token in a header.

The design and the reasons for it are in
[the proposal in ngx_mruby](https://github.com/matsumotory/ngx_mruby/blob/next/docs/proposals/agent-kit.md).
[AGENTS.md](AGENTS.md) has the rules for working on this repository.

## What you need

Docker with the Compose plugin, `curl` and `python3`. The proxy runs on
the image that ngx_mruby publishes,
`ghcr.io/matsumotory/ngx_mruby:3.0.0-beta.1-nginx1.31.10`, which Docker
pulls on the first start. An API key of the provider: an Anthropic API key
for Claude Code, an OpenAI API key for Codex.

## Claude Code

```text
/plugin marketplace add matsumotory/ngx-mruby-agent-kit
/plugin install ngx-mruby-agent-kit@ngx-mruby-agent-kit
/ngx-mruby-agent-kit:setup
```

`setup` starts the proxy, shows the exact lines it would add to the
project's `.claude/settings.local.json`:

```json
{
  "env": {
    "ANTHROPIC_BASE_URL": "http://127.0.0.1:18420"
  }
}
```

and writes them only after you agree. The setting takes effect in the next
Claude Code session of that project. Claude Code then needs
`ANTHROPIC_API_KEY` in its environment: the kit never writes a key. To
undo, run `/ngx-mruby-agent-kit:undo`, or, from a shell, the command
`agent-kit-connect claude-code undo --project <project>` from the plugin's
`bin` directory, which `setup` shows with its full path. Undo removes the
line that setup added and keeps what Claude Code saved in the file since
(such as permission grants); when nothing else changed the file, it is
byte for byte what it was, or removed if setup created it.

## Codex CLI

```sh
codex plugin marketplace add matsumotory/ngx-mruby-agent-kit
codex plugin add ngx-mruby-agent-kit@ngx-mruby-agent-kit
```

Then ask Codex to run the plugin's `setup` skill. It starts the proxy and,
after you agree, appends a provider to `config.toml` in `CODEX_HOME`
(`~/.codex/config.toml` by default):

```toml
[model_providers.ngx_mruby_agent_kit]
name = "ngx-mruby-agent-kit local proxy"
base_url = "http://127.0.0.1:18420/v1"
env_key = "OPENAI_API_KEY"
wire_api = "responses"
```

and writes the profile file `agent-kit.config.toml` beside it, which
selects that provider. `codex --profile agent-kit` then sends its requests
through the proxy with the key in `OPENAI_API_KEY`; plain `codex` is
unchanged. The `undo` skill, or `bin/agent-kit-connect codex undo`,
removes the appended block and the profile file, and keeps what Codex
saved in `config.toml` since (such as trusted projects); when nothing else
changed it, `config.toml` is byte for byte what it was. A `config.toml`
that is a symbolic link stays a link.

## What the proxy does

- `POST /v1/messages` (with Claude Code's `?beta=true`),
  `/v1/messages/count_tokens` and the other paths under `/v1/messages` go
  to `api.anthropic.com`; `POST /v1/responses` and the paths under it go to
  `api.openai.com`; `GET /v1/models` goes to the provider whose API key the
  request carries. The request's headers and body reach the provider as
  the agent sent them, with two exceptions: `Host` names the provider, and
  `Accept-Encoding` is removed so that the proxy can read the usage of the
  stream (the stream reaches the agent uncompressed). The response is
  passed on as it arrives, unchanged, except that CORS headers are removed.
- `HEAD /api/hello`, which Claude Code sends to warm its connection, goes
  to the provider without any credential.
- From the streamed responses it reads the model and the tokens: input,
  output, and the tokens read from and written to the prompt cache. It
  counts them per session and per day (UTC). A response without a stream
  counts as a request without tokens.
- Sessions are grouped by Claude Code's `x-claude-code-session-id` header
  and by Codex's `session-id` header; a request without one counts under
  `anthropic-without-session` or `openai-without-session`.
- It writes one line of JSON per request to its standard output: time,
  API, session, the kind of credential (`api_key`, `none`, `oauth`,
  `other`), path, status, model, tokens and times. No header, no body, no
  credential. `docker compose --project-name ngx-mruby-agent-kit logs`
  shows them.
- `http://127.0.0.1:18420/` is a dashboard. It lists first what needs
  attention, with what to do next: a session stopped by its budget and
  when, the status of a provider's error and when, and requests refused
  for their credential, apart by what they carried: a subscription
  sign-in, no API key, or a credential that is not an API key of the
  provider. Then today's totals against the day budget, and the sessions
  of the last 7 days, most tokens first, each with its total and its
  tokens by kind, what is left of its budget, the statuses of its provider
  errors and its requests (forwarded, stopped by a budget, refused for
  each of those credentials). A session is shown by the first 8
  characters of its id, which open to the full id. On a narrow screen, one
  summary line per session follows "Needs attention". When the proxy does
  not answer, the page says so, names the commands that check and start
  it, and keeps trying. `GET /api/summary` gives the same as JSON, where
  the credential refusals are `refused_sign_in`, `refused_no_key` and
  `refused_other_credential`, and `bin/agent-kit-status` prints it.

### How an API key is told apart from a sign-in

The proxy forwards a request only when it carries an API key of the
provider of its path, and refuses every other request with 401 before it
reaches the provider:

| Provider | Forwarded | Refused |
|---|---|---|
| Anthropic | `x-api-key`, or `Authorization: Bearer`, or both with the same value, holding a value that starts with `sk-ant-` (keys of the Console start with `sk-ant-api` or `sk-ant-usr-`) | `anthropic-beta` with an `oauth-` value in any copy of the header (Claude Code adds one for a claude.ai sign-in); a `chatgpt-account-id` header; a sign-in token (`sk-ant-oat`, `sk-ant-sid`, `sk-ant-si-`); a Console Admin API key (`sk-ant-admin`), which cannot call Claude; no credential; two different credentials, or a credential header sent twice; any other value |
| OpenAI | `Authorization: Bearer` with a key that starts with `sk-` (not `sk-admin-`, not `sk-ant-`) | a `chatgpt-account-id` header (Codex sends it with a ChatGPT sign-in); an `oauth-` value in `anthropic-beta`; an `x-api-key` header, which would carry another key to OpenAI; a JWT bearer token; no credential; any other value |

Sources: the [Claude Code gateway compatibility guide](https://code.claude.com/docs/en/llm-gateway-protocol)
(the OAuth capability in `anthropic-beta`, the credential headers and
`x-claude-code-session-id`), Anthropic's
[Developer API keys](https://platform.claude.com/docs/en/manage-claude/api-keys)
(a key goes in `x-api-key` or `Authorization: Bearer`), and the source of
[Codex](https://github.com/openai/codex) at tag `rust-v0.174.0`
(`codex-rs/codex-api/src/requests/headers.rs` sends `session-id` and
`thread-id`; `codex-rs/model-provider/src/auth.rs` sends
`chatgpt-account-id` with a ChatGPT sign-in). The providers' pages do not
document the prefixes of Developer API keys (Anthropic shows them as
`sk-ant-...`; its [Admin API keys](https://platform.claude.com/docs/en/manage-claude/admin-api-keys)
page documents `sk-ant-admin01-` for a Console Admin API key), so the
refusal rests on the marks of a sign-in, and a prefix only helps. The
forms of the sign-in tokens are those that the Claude Code 2.1.221
executable handles as such; the Codex source names `sk-proj-` and
`sk-svcacct-` keys. Credentials of other kinds that the providers accept,
such as Anthropic's workload identity tokens, are refused by this
prototype.

### Budgets and settings

`bin/agent-kit-start` reads `kit.env` in the kit's state directory
(`$XDG_STATE_HOME/ngx-mruby-agent-kit`, or
`~/.local/state/ngx-mruby-agent-kit`), which it creates on its first run:

| Setting | Meaning |
|---|---|
| `AGENT_KIT_PORT` | the port on 127.0.0.1, 18420 by default |
| `AGENT_KIT_BUDGET_DAY_TOKENS` | tokens of all sessions in a day (UTC); then 429 with `retry-after` until midnight UTC |
| `AGENT_KIT_BUDGET_SESSION_TOKENS` | tokens of one session; then 429 with `retry-after: 86400` |
| `AGENT_KIT_CONTROL_TOKEN` | the token of the control endpoint `POST /api/reset`, generated on the first run |

A budget counts input, output and prompt-cache tokens together, as the
provider reported them, and is checked before each request: the request
that crosses it still runs. Run `bin/agent-kit-start` again after a
change. `bin/agent-kit-status --reset` clears the records and the
counters.

### What it does not do yet

It shows tokens, not money: there is no price table. It does not charge a
response without a stream. It does not limit concurrent requests, fail
over, or relay the WebSocket transport. The records are in shared memory
and are lost when the proxy stops.

## Security

The proxy listens on 127.0.0.1 only. It refuses a request whose `Host` is
not `127.0.0.1`, `localhost` or `[::1]` (421), and a request whose
`Origin` is another site (403), sends no CORS headers, and requires the
control token for `/api/reset`. It never stores, logs or displays a key or
a token, and logs no prompt or response.

## Tests

```sh
sh test/run.sh
```

runs every check: the settings' setup and undo in a temporary home, the
plugin manifests (`claude plugin validate` when the `claude` CLI is
installed), and the proxy against mock providers in Docker
(`test/mock_upstream.rb`). No real provider is called. CI runs the same
command.

## License

MIT, see [LICENSE](LICENSE).
