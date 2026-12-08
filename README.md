# ngx-mruby-agent-kit

**Early prototype.** Interfaces, file layout and settings will change, and
nothing here is released yet.

ngx-mruby-agent-kit runs [ngx_mruby](https://github.com/matsumotory/ngx_mruby)
(nginx with Ruby handlers) on your own machine, next to your coding agent,
so that you can see what the agent sends to its model API, what each
session uses, and stop it at a budget. The agent can extend the proxy by
writing Ruby handlers.

It works with Claude Code and with Codex CLI. It is not made, endorsed or
supported by Anthropic or OpenAI.

## Two tracks

- **API key track** (being built first). The agent sends its model
  requests through a local ngx_mruby on `127.0.0.1`, which passes them to
  the provider's API with your own API key, unchanged, and records the
  tokens of each session. **With an API key, the provider bills that key
  per token**, also when you are signed in to a subscription in the same
  agent. The kit never relays a subscription sign-in: a request without an
  API key is refused.
- **Subscription track** (planned). For agents signed in to a Claude or
  ChatGPT plan, the model traffic goes to the provider directly; ngx_mruby
  sits beside the agent and works only with what the agent itself sends to
  a local service: its telemetry and its hook events.

The design and the reasons for it are in
[the proposal in ngx_mruby](https://github.com/matsumotory/ngx_mruby/blob/next/docs/proposals/agent-kit.md).
[AGENTS.md](AGENTS.md) has the rules for working on this repository.

## License

MIT, see [LICENSE](LICENSE).
