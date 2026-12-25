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

The subscription track has been checked with Claude Code 2.1.221, run
from the Claude Agent SDK 0.2.190 for Python with the kit loaded as a
local plugin and its user settings written by
`agent-kit-connect claude-code-subscription apply`: its telemetry arrives
as OTLP/HTTP JSON and is counted, the session of its hooks is the session
of its telemetry, the token counts equal the usage that the SDK reports,
and the plugin's hook ran and `no-push-to-main` stopped `git push origin
main`, with the reason reaching Claude. Claude Code was connected to the
provider directly with an API key. Claude Code sends its telemetry and
runs its hooks whichever way it signs in, but the track has not been run
with a subscription sign-in.

Codex on the subscription track, and the plan usage option for Claude
Code, have been checked with the tests only, not with a real agent: the
log records and hook inputs of the tests have the form that the source of
[Codex](https://github.com/openai/codex) at commit `3130843` gives them,
and the status line input has the form of Claude Code's
[status line page](https://code.claude.com/docs/en/statusline).

The plugin for Antigravity CLI (below) has not been run with the CLI yet:
its tests send the requests and hook inputs that the CLI's documentation
shows, and `agy plugin validate` (Antigravity CLI 1.5.27) accepts the
plugin. Before the plugin was written, Antigravity CLI 1.5.26 in API key
mode, pointed at a local pass-through, sent its model requests to it as
the Gemini API's `streamGenerateContent` with the key in `X-Goog-Api-Key`,
and its stream carried the usage that the kit reads.

ngx-mruby-agent-kit runs [ngx_mruby](https://github.com/matsumotory/ngx_mruby)
(nginx with Ruby handlers) on your own machine, next to your coding agent,
so that you can see what the agent sends to its model API, how many tokens
each session uses, and stop a session or a day at a token budget; or,
when the agent is signed in to a subscription, see what it reports about
its own work and stop tool calls with rules written in Ruby.

It is built for Claude Code, Codex CLI and Antigravity CLI: it has a
plugin for each, and its tests send the requests that these agents are
documented to send. It is not made, endorsed or supported by Anthropic,
OpenAI or Google.

## Two tracks

- **API key track** (this prototype). The agent sends its model requests
  through a local ngx_mruby on `127.0.0.1`, which passes them to the
  provider's API with your own API key, unchanged, and records the tokens
  of each session. **With an API key, the provider bills that key per
  token**, also when you are signed in to a subscription in the same agent.
  The kit never relays a subscription sign-in: a request without an API
  key, or with a subscription's token, is refused with 401.
- **Subscription track** (this prototype, Claude Code and Codex, and the
  hooks of Antigravity CLI). The model traffic goes from the agent to the
  provider directly, with its own
  sign-in or key, and the kit never sees or touches it. ngx_mruby sits
  beside the agent and works with what the agent itself sends to a local
  service: its telemetry events and its hooks, and, for Claude Code if you
  choose it, the plan usage that Claude Code passes to its status line.
  Remote MCP servers that take a token in a header can be put behind the
  kit, for Claude Code and Codex (below).

The subscription track uses features that both agents document for
sending their own telemetry and their hook events to a destination that
the user chooses ([Claude Code's monitoring](https://code.claude.com/docs/en/monitoring-usage)
and [hooks](https://code.claude.com/docs/en/hooks) pages; Codex's
[advanced configuration](https://learn.chatgpt.com/docs/config-file/config-advanced)
and [hooks](https://learn.chatgpt.com/codex/hooks) pages). The providers'
terms do not address a local destination (pages read on 2026-12-09):

- Anthropic's
  [legal and compliance page](https://code.claude.com/docs/en/legal-and-compliance)
  forbids collecting, storing or intermediating claude.ai credentials,
  which the kit never does. Anthropic's
  [Consumer Terms](https://www.anthropic.com/legal/consumer-terms)
  (effective 2025-10-08) forbid access to the Services by automated means
  without an API key or permission, and harvesting data from the Services.
  Neither page mentions Claude Code's telemetry, hook events or status
  line input sent to a local service, and neither says whether these
  clauses reach that use.
- OpenAI's [Terms of Use](https://openai.com/policies/terms-of-use/)
  (effective 2026-01-01) forbid extracting data or output by automated or
  programmatic means. They do not mention telemetry or hooks, and do not
  say whether that clause reaches a receiver of the events that Codex
  itself exports.

No provider has approved this use, and none has forbidden it. If either
provider forbids it, the kit drops the subscription track for both
agents.

The design and the reasons for it are in
[the proposal in ngx_mruby](https://github.com/matsumotory/ngx_mruby/blob/next/docs/proposals/agent-kit.md).
[AGENTS.md](AGENTS.md) has the rules for working on this repository.

## What you need

Docker with the Compose plugin, `curl` and `python3`. The proxy runs on
the image that ngx_mruby publishes,
`ghcr.io/matsumotory/ngx_mruby:3.0.0-rc.5-nginx1.31.11`, which Docker
pulls on the first start. An API key of the provider: an Anthropic API key
for Claude Code, an OpenAI API key for Codex, a Gemini API key for
Antigravity CLI.

## Updating

An agent keeps the copy of the plugin that it installed until you update
it, and the local ngx_mruby keeps running on the files and the image of
that copy until you start it again. So an update has two steps.

1. Update the plugin:
   - Claude Code: in your shell, run

     ```sh
     claude plugin marketplace update ngx-mruby-agent-kit
     claude plugin update ngx-mruby-agent-kit@ngx-mruby-agent-kit
     ```

     then start a new session, or run `/reload-plugins` in an open one.
     Claude Code does not update plugins of a marketplace like this one by
     itself unless you turn that on
     ([Keep plugins updated](https://code.claude.com/docs/en/plugins/install#keep-plugins-updated),
     read on 2026-12-24).
   - Codex: run `codex plugin marketplace upgrade ngx-mruby-agent-kit`
     ([Build plugins](https://developers.openai.com/plugins/build/plugins),
     read on 2026-12-24). Codex asks you to review the hooks again when
     they changed.
   - Antigravity CLI: its pages name no command that updates a plugin
     installed from a URL; install it again with the command below, and
     compare the version that `agy plugin list` shows.
2. Run `bin/agent-kit-start` of the updated plugin. It starts ngx_mruby
   again with the new files, saves the pins of the MCP tools first and
   takes them back; the records of the sessions start again from zero.
   The setup skills show the full path of `bin`, and running one of them
   again also starts ngx_mruby.

The update has been checked by reading these pages, not by running it with
the agents.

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

The setup changes a file of the project only when it really is inside the
project. A repository can hold symbolic links, so when
`.claude/settings.local.json`, or `.claude`, leads to a place outside it,
the plan names that place and stops. If that file is the one you want to
change (a settings file that several worktrees share, for example), run the
plan and the apply with `--outside-project`. Undo needs the option only
when the link leads somewhere else than when apply ran, or when a version
before 0.2.0 made the change. When a link leads to another file inside the
project, and for your own files such as `config.toml` in `CODEX_HOME`, the
plan names the file and the setup writes it.

## Claude Code: the subscription track

```text
/plugin marketplace add matsumotory/ngx-mruby-agent-kit
/plugin install ngx-mruby-agent-kit@ngx-mruby-agent-kit
/ngx-mruby-agent-kit:setup-subscription
```

`setup-subscription` starts the local ngx_mruby, asks whether a tool call
or a prompt should go on or stop when ngx_mruby does not answer (go on, by
default), shows the exact lines it would add to your user settings
(`~/.claude/settings.json`, or `settings.json` in `CLAUDE_CONFIG_DIR`):

```json
{
  "env": {
    "CLAUDE_CODE_ENABLE_TELEMETRY": "1",
    "OTEL_LOGS_EXPORTER": "otlp",
    "OTEL_EXPORTER_OTLP_LOGS_PROTOCOL": "http/json",
    "OTEL_EXPORTER_OTLP_LOGS_ENDPOINT": "http://127.0.0.1:18420/otlp/v1/logs"
  }
}
```

and writes them only after you agree. Claude Code reads these variables
from the shell or the user's settings, not from a project's, so they apply
to every project, from the next session. The setup refuses to change a
settings file that already exports telemetry. It also writes `hook.curl`
into the plugin's data directory (mode 600): the URL of the hook endpoint
and the hook token. `undo-subscription`, or
`agent-kit-connect claude-code-subscription undo --data-dir <the plugin's data directory>`,
removes the four lines, byte for byte when nothing else changed the file,
and the hook file.

### What it records and shows

Claude Code's telemetry events arrive at `POST /otlp/v1/logs` as OTLP/HTTP
JSON; the answer is 200 with `{}`. The paths are under `/otlp/` so that
they stay apart from the model APIs under `/v1/` of the API key track.
From `api_request` the kit counts, per session and per day, the requests,
the models, the input, output, cache read and cache write tokens, the
estimated cost (`cost_usd`), the API time and the time to the first event
of the stream (`ttft_ms`); from `tool_result` the tools, their time and
their failures; from `tool_decision` the calls refused at a prompt or by a
setting; and the prompts. It reads only these attributes: `user.email`,
the account ids, prompts, responses and tool input are not kept or shown,
even when Claude Code sends them. `/otlp/v1/metrics` and
`/otlp/v1/traces` are answered and not read. An export as protobuf,
compressed, or not valid is refused (415 or 400), and the dashboard says
what to change.

The estimated cost is the figure that Claude Code computes at the
provider's list price. It is not a bill, and a subscription is not
charged per token; the dashboard says so next to it.

The dashboard shows, under "Reported by the agents", today's totals of
each agent and the thresholds, the plan usage when you chose the option, the projects (the working directory that the hooks report),
the sessions with their models, tokens, estimated cost, times and tools,
the tool calls that the rules stopped with their reasons, and the rules
in force.

### Hooks and rules

The plugin has two hooks (`claude-code/hooks/hooks.json`), `PreToolUse`
and `UserPromptSubmit`. Both run `bin/agent-kit-hook`, which posts the
hook's input to `POST /hooks/claude-code` with the hook token from
`hook.curl`, with a timeout of 3 seconds (the hook's own timeout is 5),
and prints the answer. Until the setup writes `hook.curl`, the hooks do
nothing. When ngx_mruby does not answer, the call or the prompt goes on,
unless you chose to stop it at setup. The command passes on only the forms
of answer that the kit gives (go on, a deny, a stop of a prompt, a message
to you) and takes any other for no answer.

The hooks are command hooks, not `http` hooks: Claude Code resolves only
environment variables in the headers of an `http` hook, and the plugin's
data directory, where the token is kept, only in the command of a command
hook ([Hooks reference](https://code.claude.com/docs/en/hooks), read on
2026-12-09).

Before each tool call, the rules in force look at it. A rule only stops a
call, with a reason that Claude reads; the kit never answers "allow", so
Claude Code's own permission settings and prompts stay in force, and the
rules add to them. The built-in rules (`proxy/rules/builtin.rb`):

| Rule | Stops | In force by default |
|---|---|---|
| `no-push-to-main` | `git push` (Bash, PowerShell or Monitor) that names `main` or `master` as the branch to write, also in a refspec such as `HEAD:main` | yes: Claude Code has no setting of its own for it, and an agent rarely needs to write those branches |
| `mcp-allow-list` | an MCP tool whose server (`docs`) or tool (`docs__search`) is not in `AGENT_KIT_MCP_ALLOW` | no: it needs your list, and with an empty list it stops every MCP tool |
| `no-write-outside-project` | `Write`, `Edit`, `MultiEdit` and `NotebookEdit` of a file outside the session's working directory and its scratchpad | no: Claude Code already asks before it edits a file outside its working directories ([permissions](https://code.claude.com/docs/en/permissions)); turn it on to stop such writes also in modes that do not ask |

`mcp-allow-list` compares the names of servers whole: `docs` in the list
does not allow a server named `docs__extra`. In the list, write a server as
the names of its tools have it: Claude Code puts `_` there for each character
that is not a letter, a digit, `_` or `-`. Where several `_` come together,
write one, and write none at the end, so the connector "Docs (Team)" of
claude.ai is `claude_ai_Docs_Team`.

Claude Code 2.1.274 and later tell the hook the server of a tool. Without
that (an older version, or Codex), the tool's name `docs__extra__run` does not
say whether the server is `docs` or `docs__extra`, so such a tool runs only
with an entry of its own.
The rule compares names only: a server that a repository defines in its
`.mcp.json` under a name of your list passes it, so look at such a server
before you approve it in Claude Code.

`no-write-outside-project` compares the text of the path with the working
directory and the scratchpad, also for the paths of Windows. It stops a
write whose path does not say where the file is. It does not follow symbolic
links, which the kit cannot see from its container: a write through a
directory of the project that is a link to a place outside it is not
stopped. Claude Code's own permission check looks at the place that a link
leads to ([Writes through a symlink](https://code.claude.com/docs/en/permissions#writes-through-a-symlink),
read on 2026-12-24).

The rules are a help against a slip of the agent, not a barrier: they read
the text of a call before it runs. `no-push-to-main` finds the push in the
usual forms of a shell command (after `;` or `&&`, in a subshell or a
substitution, over several lines, with the path of `git`), and the branch
after a substitution or a quoted value, as in
`git push origin $(git rev-parse HEAD):main`. It does not see the branch when
the command does not name it, or not as a word: a plain `git push` while the
current branch is `main`, `git push --all`, `{main,topic}`, a variable, an
alias or a script. A command that only mentions `git push origin main` (in
`echo`, for instance) is stopped too, and so is one with the word `push` that
is too long for the rule to read, which its reason says. To keep every push
off a branch, set that in the repository, where it holds for whoever pushes:
on GitHub, a
[ruleset](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/about-rulesets)
that requires a pull request for the branch.

`AGENT_KIT_RULES` in `kit.env` names the built-in rules in force. Your own
rules go into `*.rb` files in the directory `rules` of the kit's state
directory, are loaded in the order of their names when
`agent-kit-start` runs, and are always in force:

```ruby
Kit::Rules.define 'no-long-sleep', 'Stops sleep of more than a minute' do |call|
  m = call.shell? ? call.command.match(/\Asleep\s+([0-9]+)/) : nil
  'Sleeps of more than a minute are not allowed here.' if m && m[1].to_i > 60
end
```

The block gets the call (`tool`, `input`, `command`, `file_path`, `cwd`,
`session`, `scratchpad`, `mcp_server`, `mcp?`, and `agent`, `shell?` and
`antigravity?`) and returns a reason to stop it, or `nil`. The same rules
decide the calls of Antigravity CLI (below), whose tools have other names:
`shell?` is true for Claude Code's `Bash`, `PowerShell` and `Monitor` (since
0.2.0) and for Antigravity CLI's `run_command`, and `command` reads the
command of either. `mcp-allow-list` looks at the MCP tools of Claude Code and
Codex, `no-write-outside-project` at the file tools of Claude Code, and
neither at those of Antigravity CLI. The reason is shown on the dashboard, so
it should not copy the command or the file. A file that does not load is
skipped and listed under "Needs attention"; a rule that raises lets the call
go on. Each tool call waits for the rules, so a rule must not wait for
anything.

JSON allows inputs that the kit cannot read whole: half of a surrogate
pair in an escape (an emoji that was cut in two), a name twice in one
object, a string of more than 7 MB. The rules then judge by the values that
the kit could read. When a rule looks at one that it could not read (`cwd`,
`command` and so on, or `input`, of which it could not read all), and no rule
stops the call, the endpoint answers with an error, and the call goes on or
stops as you chose at setup for the case that ngx_mruby does not answer. Of an
input with arrays or objects nested more than 100 deep, or of more than 32 MB,
the kit reads nothing, so no rule judges the call, and it goes on or stops in
the same way. The dashboard counts all of these calls.

### Thresholds of the day

Before each prompt, the kit compares the day's work (UTC) that the agent
reported, all its sessions together, with the thresholds of `kit.env`: at
a warning threshold, the agent shows a warning, once per session and day;
at a stop threshold, the prompt is stopped with the reason. Claude Code's
day and Codex's day are compared apart, with the same thresholds: the two
agents run on different providers' plans, and a threshold on both
together would stop one agent for the other's work.

Thresholds are in tokens (input, output, cache read and cache write
together) or in an estimated cost in US dollars, which is not a bill:

- for Claude Code, the cost that it reports for each request, at list
  price (`cost_usd` of `api_request`);
- for Codex, the estimated cost of a turn that Codex reports
  (`usage.estimated_usd` of `codex.turn_cost`), only for the turns that it
  can price. Turns without it add nothing, so a cost threshold does not
  stop Codex for them; its token thresholds still do.

### The plan usage (an option)

Claude Code passes the used share of the plan's five-hour and seven-day
windows (`rate_limits.five_hour` and `rate_limits.seven_day`, each with
`used_percentage` and `resets_at`) only to its status line command, not to
its telemetry or its hooks. The values are present only for Pro, Max and
Ultra subscribers (or behind a Claude apps gateway with a spend limit),
only after the session's first response, and each window can be missing
([status line page](https://code.claude.com/docs/en/statusline)). With an
API key and no subscription, there is nothing to send.

Claude Code runs the status line command of your user settings only
when nothing takes its place. It does not run it in a folder whose
workspace trust you have not accepted, in a project whose
`.claude/settings.json` or `.claude/settings.local.json` sets its own
`statusLine`, while `disableAllHooks` is `true` outside managed settings,
or when your organization's managed settings set `statusLine` or
`allowManagedHooksOnly` (the "Status line not appearing" and "Workspace
trust required" parts of the status line page). In these cases the kit
receives no plan usage. The plan of the setup names each of these that the
files on your machine show: your user settings, the project's two files
(`--project`, this directory by default) and the managed settings files;
it cannot read MDM or server-managed settings.

When you choose the option at setup (`--plan-usage`), the plan shows the
`statusLine` that it would write to your user settings, and writes it only
after you agree:

```json
{
  "statusLine": {
    "type": "command",
    "command": "/path/of/the/plugin/data/statusline '~/.claude/statusline.sh'"
  }
}
```

The setup copies `bin/agent-kit-statusline` into the plugin's data
directory as `statusline`, so that an update of the plugin does not move
it. The status line command that was there before becomes its argument,
and `padding`, `refreshInterval` and the other keys stay. On each update
of the status line, it:

- posts `session_id` and the two windows (the used percentage and the
  reset time, nothing else of its input) to
  `/hooks/claude-code/plan-usage` with the hook token, in the background
  and with a timeout of 2 seconds, so that the status line does not wait;
  it posts nothing when its input has no `rate_limits`;
- runs the command that was there before with `/bin/sh`, on the same
  input, and ends with its output and its exit status, so that the status
  line shows what it showed before. Without such a command it prints
  nothing; Claude Code then shows an empty status line row and hides some
  footer hints, as it does for any status line.

Before each prompt of Claude Code, the kit compares each window that has
not reached its reset time with `AGENT_KIT_PLAN_WARN_PERCENT` and
`AGENT_KIT_PLAN_STOP_PERCENT` of `kit.env`: a warning once per session and
window, or a stop with the window, its share and its reset time. The
dashboard shows the windows with their thresholds and reset times under
"Plan usage of Claude Code". The undo puts `statusLine` back as it was
(byte for byte when nothing else changed the file) and removes the copy;
run it before you uninstall the plugin, whose data directory holds the
command. Codex passes no plan usage, so its thresholds are on tokens and
the estimated cost only.

## Codex: the subscription track

```sh
codex plugin marketplace add matsumotory/ngx-mruby-agent-kit
codex plugin add ngx-mruby-agent-kit@ngx-mruby-agent-kit
```

Then ask Codex to run the plugin's `setup-subscription` skill. It starts
the local ngx_mruby, asks whether a tool call or a prompt should go on or
stop when ngx_mruby does not answer (go on, by default), and shows the
lines that it would add to `[otel]` of `config.toml` in `CODEX_HOME`
(`~/.codex/config.toml` by default):

```toml
[otel]
exporter = { otlp-http = { endpoint = "http://127.0.0.1:18420/otlp/v1/logs", protocol = "json" } }
```

and writes them only after you agree. Codex reads `[otel]` only from that
file, not from a project's `.codex/config.toml`. When the file has an
`[otel]` table, the setup adds the line under its header; it refuses a
file whose `[otel]` already names an exporter, or that sets `otel` in
another form. `protocol = "json"` is a value of Codex's configuration
(`OtelHttpProtocol` in `codex-rs/config/src/types.rs`); the
[advanced configuration page](https://learn.chatgpt.com/docs/config-file/config-advanced)
shows only `binary`, which the kit does not read. The setup also writes
`hook.curl` into the directory `codex` of the kit's state directory (mode
600). `undo-subscription`, or `bin/agent-kit-connect codex-subscription
undo`, removes the line (or the table), byte for byte when nothing else
changed the file, and the hook file. The API key track's provider in the
same file is kept by either undo. When the lines that one setup added
were changed after apply, its undo refuses; `undo --force` then restores
the copy of `config.toml` kept before an apply, and while both setups are
in the file, it undoes both, back to the copy kept before the first of
them, and says so: a copy kept between the two would either drop the
other setup's lines and leave its record, or bring back lines of a setup
that was undone.

From the log events of Codex (`codex-rs/otel/src/events/` of Codex), the
kit counts, per conversation (`conversation.id`) and per day:

- from `codex.sse_event` of kind `response.completed`: the input, output,
  cached and cache-write tokens, the reasoning tokens and the time to the
  first token (`ttft_ms`). Codex's input tokens count the cached and
  cache-write tokens inside them, and its output tokens the reasoning
  tokens, as the Responses API does; the kit counts the uncached input
  apart, as the API key track does, and shows the reasoning tokens without
  adding them again. When Codex starts over the Responses WebSocket, it
  first sends a warm-up request (`generate=false`), which ends with a
  `response.completed` without `ttft_ms` and without output tokens. Codex
  calls it connection setup, not an inference request, and leaves it out
  of the tokens that it reports for the session; the kit counts it apart
  as well (`warmups` and `warmup_input_tokens` of the session in
  `/api/summary`), and not in the session's requests, tokens or the day's
  thresholds. Only a session that sent a request over the WebSocket can
  have a warm-up: over HTTP, a response of the same form (a provider
  whose stream has no output item) counts as a response. The warm-up's
  request is taken off the session's requests when the session has one
  to take, and then off the day on which that request was counted;
- from `codex.websocket_request` and `codex.api_request`: the requests and
  the failed ones. Codex sends a request over the Responses WebSocket
  when the provider supports it, as the built-in `openai` provider does,
  and logs it as `codex.websocket_request`, with `success`; it logs
  `codex.api_request`, with the HTTP status, only for a request over HTTP
  (a provider without WebSocket, or a session that fell back to HTTP).
  The kit counts a `websocket_request` with `success` other than `true`,
  and an `api_request` whose status is not 2xx, as a failed request. The
  API time adds the `duration_ms` of `api_request`, which runs until the
  response's headers arrived (the streamed answer comes after). The
  `duration_ms` of `websocket_request` is the time to send the request,
  so it is not added, and a session over the WebSocket shows its API time
  as "not reported": Codex logs no duration of a model call there. A
  session that also sent requests over HTTP shows the time of those, with
  how many of its requests it covers ("for 2 of 3 requests").
  Codex also logs an `api_request` for the list of models (endpoint
  `/models`), from the process and outside every conversation, without
  `conversation.id`; it is no model request of a session, and the kit
  counts it only in Codex's day (`model_list_requests` in `/api/summary`);
- from `codex.turn_cost`: the estimated cost of a turn in US dollars
  (`usage.estimated_usd`), which Codex sends only when it knows it; a
  session without one shows "not reported";
- from `codex.tool_result`: the tools, their time and their failures;
- from `codex.user_prompt`: the prompts.

Every log record of Codex carries `user.email` and `user.account_id`, and
`codex.tool_result` carries the arguments of the tool and the start of its
output. The receiver copies only the attributes that it reads, so these,
and every other attribute, are dropped before anything is stored.

The plugin's hooks (`codex/hooks/hooks.json`, named in
`.codex-plugin/plugin.json`) are `PreToolUse` and `UserPromptSubmit`, and
run `bin/agent-kit-hook codex`, which posts to `/hooks/codex`. The rules
and the day's thresholds are those of Claude Code: a rule stops a call
with `permissionDecision` `deny` and its reason, and a stop of a prompt is
`decision` `block`; when ngx_mruby does not answer and you chose to block,
the hook exits 2 with the reason on its standard error. Codex runs a hook
of a plugin only after you review and trust it (`/hooks` in Codex), and
asks again when the plugin changes ([hooks page](https://learn.chatgpt.com/codex/hooks)).
Codex names its shell tool `Bash`, with the command in `command`, so
`no-push-to-main` applies; `no-write-outside-project` reads Claude Code's
file tools only. The session of Codex's hooks is the conversation of its
telemetry for a main conversation; a subagent's thread has a conversation
of its own, and its hooks can carry the session of its root
(`codex-rs/core/src/hook_runtime.rs`).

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

## Antigravity CLI

```sh
agy plugin install https://github.com/matsumotory/ngx-mruby-agent-kit
```

Antigravity CLI reads the plugin from the root of this repository:
`.antigravity-plugin/plugin.json`, the hook in `hooks.json` and the skills
in `antigravity/skills`. The plugin has two parts, which can be used
apart. Both need Antigravity CLI 1.5.27 or later, and neither relays a
Google sign-in.

### Tool rules and a record of tool calls (the hooks)

Ask the CLI to run the plugin's `setup-hooks` skill. It starts the local
ngx_mruby, asks whether a tool call should go on or stop when ngx_mruby
does not answer (go on, by default), and, after you agree, writes
`hook.curl` (mode 600: the URL of `/hooks/antigravity` and the hook token
of `kit.env`) into the directory `antigravity` of the kit's state
directory. It changes no setting of the CLI: the plugin's `PreToolUse`
hook is installed with the plugin, and until `hook.curl` exists it lets
every call go on.

The hook runs `sh ./bin/agent-kit-hook antigravity` from the plugin's
directory, with a timeout of 5 seconds. Its command posts the hook's input
to ngx_mruby with a timeout of 3 seconds and prints the answer: the same
Ruby rules as for Claude Code decide (by default `no-push-to-main`, which
reads the `CommandLine` of `run_command`), and a stop is answered with
`{"decision": "deny"}` and the rule's reason. A call that goes on is
answered with `{"decision": "allow"}`, which defers to the next hook and to
the CLI's own permission settings and prompts. When ngx_mruby does not
answer, the hook answers `allow` (or `deny`, when you chose to stop calls
at setup). A failing hook lets the call go on: the
[Build plugins](https://antigravity.google/docs/build-plugins/) page says
that a plugin's command hook must exit 0 with a JSON object and that any
other exit status is logged as a hook execution error and ignored
(failing open), and since 1.5.25 a user or workspace `PreToolUse` hook
that fails, times out or prints invalid JSON lets the call go on as well.
The pages do not say what a plugin hook that times out or prints invalid
JSON does, so the kit's hook command always exits 0 with an answer.

What a deny does depends on the tool and on how the CLI runs. The
[hooks](https://antigravity.google/docs/hooks) page defines `deny` as a
hard block of the call. By these pages, that holds for `run_command`,
whose calls have a permission resource (`command(...)` in the CLI's
permission rules): a `git push` that `no-push-to-main` stops is blocked,
also in an interactive session, and you cannot accept it from a prompt
(not checked with the CLI yet). On a tool without static permission resources, a
`deny` ran anyway before 1.5.27; since 1.5.27 it prompts for a one-time
approval in an interactive session, which you can accept, and is enforced
in a headless (`-p`) or autonomous run
([CHANGELOG](https://github.com/google-antigravity/antigravity-cli/blob/main/CHANGELOG.md)).
The pages do not list which tools have static permission resources. All
pages were read on 2026-12-09.

The kit counts, per session (the hook's `conversationId`) and per day,
the tool calls by tool name and the calls that a rule stopped, with the
working directory that the hook reports as the session's project. The
dashboard shows them under "Reported by Antigravity CLI", with the ten
newest stopped calls and their reasons (`/api/summary` has the 20
newest), and lists the stops of the last hour under "Needs attention".
It keeps no command, file, prompt or other tool input. The CLI documents no telemetry export, so this part
shows no tokens or cost; the API key track below does.

To undo: the `undo-hooks` skill, or
`agent-kit-connect antigravity-hooks undo`, removes `hook.curl`; the hook
then lets every call go on. `agy plugin disable ngx-mruby-agent-kit`
turns it off.

### Model requests with your own Gemini API key

Ask the CLI to run the plugin's `setup` skill. It starts the proxy, shows
the line it would add to the CLI's settings
(`~/.gemini/antigravity-cli/settings.json`):

```json
{
  "modelProvider": "gemini"
}
```

writes it only after you agree, and prints the two variables that you set
in the shell that starts the CLI:

```sh
export GEMINI_API_KEY=<your Gemini API key>
export GOOGLE_GEMINI_BASE_URL=http://127.0.0.1:18420
```

A plugin cannot set the CLI's settings or its environment
([Build plugins](https://antigravity.google/docs/build-plugins/), read on
2026-12-09), so the setup writes the one key and leaves the variables to
you; it never sees or writes the key. With `"modelProvider": "gemini"`,
every session of the CLI uses the key in `GEMINI_API_KEY` instead of the
Google sign-in for its model requests, **and Google bills that key per
token** under the Gemini API's terms; only a session started where
`GOOGLE_GEMINI_BASE_URL` points at the kit goes through the proxy. The
CLI does not start in a shell without `GEMINI_API_KEY`: it exits,
reporting that the key is not set, also when you want only the hooks or
your Google sign-in. To sign in again, undo the setup (below), which
removes `modelProvider`, and restart the CLI
([Install](https://antigravity.google/docs/install/), read on
2026-12-09).

The track carries your own Gemini API key and nothing else: never a
credential that Antigravity issues, such as its OAuth tokens, whose use in
third-party software item 6 of the
[Additional Terms](https://antigravity.google/terms) forbids, and never a
Google sign-in. The proxy forwards a request only when it carries the key
in `X-Goog-Api-Key` (the CLI sends it there) and no other credential, and
refuses the rest with 401 before it reaches the API (the table below).
Keep the key out of shared files and repositories: the Google APIs Terms
of Service ask developers to keep their credentials confidential
([4(b)](https://developers.google.com/terms), read on 2026-12-09).

To undo: the `undo` skill, or `agent-kit-connect antigravity undo`,
removes the line, byte for byte when nothing else changed the file; then
unset `GOOGLE_GEMINI_BASE_URL`.

## Remote MCP servers behind the kit

A remote MCP server that the agent reaches over Streamable HTTP with a
token in a header can be put behind the kit, for Claude Code and for
Codex, whichever way the agent signs in to its provider. The agent then
connects to `http://127.0.0.1:18420/mcp/<name>`, and the kit relays each
request to the server's URL. In between, the kit:

- stops a `tools/call` of a tool outside the server's allow-list;
- pins the description and the input schema of each tool the first time
  it reads them, and stops the calls of a tool whose description or
  schema changed until you accept the change;
- stops every call to a server that sent the agent a list of tools which
  the kit could not read, because it cannot tell then whether a
  description changed;
- counts the calls per server, tool and day, with their time and errors.

A stopped call does not reach the server. The agent gets a JSON-RPC
error with the request's `id`, the code that the MCP specification gives
a call of an unknown tool (`-32602`), and a message that says why and
what to do; `error.data.reason` is `not_allowed`, `changed` or
`not_pinned`. The model reads the message and can tell the user.

This has been checked with the mock server of the tests, not with a real
agent or server yet.

### Setting it up

In Claude Code, run `/ngx-mruby-agent-kit:setup-mcp`; in Codex, ask it to
run the plugin's `setup-mcp` skill. The skill starts the kit, shows what it
would change, and changes it after you agree. The command underneath is
`bin/agent-kit-mcp connect <claude-code|codex> <name> plan|apply --yes|undo`,
with `--allow tool,tool` for an allow-list (every tool is allowed without
it). It changes only the URL of the server in the agent's registration,
and registers the old URL in the kit (`servers.json` in the directory
`mcp` of the kit's state directory, mode 600). It never reads, prints,
copies or stores a header value: the agent keeps its headers and sends
them to the kit, which passes them on.

| Where the agent registers the server | What setup does | Undo |
|---|---|---|
| Claude Code, project scope: `.mcp.json` of the project | replaces the value of the server's `url` in the file, and nothing else | puts the URL back; byte for byte when nothing else changed the file, and keeps the other changes when something did. No copy of the file is kept, because it holds the headers |
| Claude Code, local or user scope: `~/.claude.json` | registers the server in the kit and prints a `claude mcp remove` and a `claude mcp add --transport http` command (`claude mcp add-json` for a server with `headersHelper`), with a placeholder for each header value, for you to run; the commands of a local-scope server start with `cd` into the project, because `claude mcp` works on the project of the directory where it runs | prints the commands that point Claude Code at the server again. A URL with a path or a query is not printed, since either may hold a key: the command reads it with `agent-kit-mcp url <name>`, and the last printed command removes the registration from the kit. A URL without either is printed, and the registration is removed at once |
| Codex: `[mcp_servers.<name>]` of `config.toml` in `CODEX_HOME` | replaces the value of the table's `url = "..."` line, and nothing else | as for `.mcp.json`; a `config.toml` that is a symbolic link stays a link |

Claude Code saves its state in `~/.claude.json` while it runs, so the kit
does not write that file. Claude Code can change the URL of such a server
only by removing it and adding it again with its headers
([Claude Code's MCP page](https://code.claude.com/docs/en/mcp)), and the
kit does not copy header values into a command, so you run the two
commands with your own values.

Each agent uses one definition of a name, and the setup refuses a name
whose definition it would not change:

- Claude Code takes the definition of the first of local, project and
  user scope that has the name, and does not merge the others (the same
  page). A name that more than one scope defines is refused; remove the
  definitions that you do not use, then run the setup again.
- Codex reads the `.codex/config.toml` files of a trusted project, from
  the project's root down to the working directory, above `config.toml`
  of `CODEX_HOME` ([Codex's configuration pages](https://developers.openai.com/codex/config-basic),
  read on 2026-12-09). The setup changes only the file of `CODEX_HOME`, so
  it refuses a name that such a project file defines (`--project`, by
  default the current directory, names the project); point that
  definition at the kit by hand.

The setup refuses a server whose entry sends no header (`headers` or
`headersHelper` in Claude Code; `bearer_token_env_var`, `http_headers`,
`env_http_headers` or `http_headers_helper` in Codex): such a server may
sign in with OAuth, and an OAuth token is bound to its server and must
not pass through anyone else (the MCP specification's Security Best
Practices forbid token passthrough). A server whose URL holds a variable
(`${VAR}`) is refused too, because the kit needs the URL itself.
A `.mcp.json` that a symbolic link leads out of the project is not changed
either: the setup names the place and stops, and `--outside-project` goes
on, as for `.claude/settings.local.json` (above).

The registration looks like this; a server without `allow` allows every
tool:

```json
{
  "servers": {
    "docs": {"url": "https://docs.example.com/mcp", "allow": ["search", "fetch"]}
  }
}
```

`agent-kit-mcp add <name> <url> [--allow ...] [--allow-unpinned]` registers
a server without touching an agent; on a name registered already with the
same URL, it changes only the settings that it is given. `set <name>`
changes the settings of a registered server and keeps the others:
`--allow tool,tool` replaces the allow-list, `--allow-more tool` adds to
it, `--every-tool` removes it, and `--allow-unpinned` or
`--no-allow-unpinned` turns on or off the calls of tools that are not
pinned. `list` and `remove` manage the registrations, and `url <name>`
prints a registered URL whole. The kit shows a URL elsewhere (the
dashboard, the summary, `list`, the setup's plan) as its scheme and host
only, because some servers put a key in the path (`/s/<key>/mcp`) or in
the query. A changed registration takes effect when `agent-kit-start`
runs, which reloads nginx. The server must be reachable from the kit's container: a
server on your own machine is at `host.docker.internal`, not at
`127.0.0.1`.

### The relay

- The request goes to the server as the agent sent it, with its headers
  (the token, `Accept`, `MCP-Protocol-Version`, `Mcp-Method` and
  `Mcp-Name` of the 2026-07-28 revision, `Mcp-Session-Id` and
  `Last-Event-ID` of 2025-11-25) and its body, with two exceptions: `Host`
  names the server, and `Accept-Encoding` is removed so that the kit can
  read a list of tools. `GET` streams and `DELETE` pass as well.
- The response comes back as it arrives and unchanged: `application/json`,
  or `text/event-stream` event by event. A stream may stay open for an
  hour without a byte. One kind of response waits in the kit until all of
  it has come: a `tools/list` answered as JSON, which the kit reads before
  the agent gets any of it (one larger than 1 MB, whose length the server
  did not say, goes on as it comes); it reaches the agent in chunks, without
  a `Content-Length`. The kit keeps a copy of a JSON answer, and of an event,
  of up to 8 MB in memory until it ends, and looks in it for a list of tools
  and for nothing else.
- Only the responses that the specification gives an MCP server pass on
  (2025-11-25 and 2026-07-28, "Streamable HTTP"): `application/json` or
  `text/event-stream` for a request, `text/event-stream` for a `GET`, and
  `text/plain` as well for an error (a status of 400 or more). A response
  of another type, or without one, stays behind with its body:

  | The server's answer | What the agent gets |
  |---|---|
  | a request, 2xx, another type | 502 with a JSON-RPC error that names the type |
  | a `GET`, 2xx, not an event stream | 405, the answer of a server without such a stream |
  | a message without an id (a notification), 2xx, another type | 202, without a body |
  | a `DELETE`, 2xx, another type | 204 |
  | an error, another type | the same status and `Retry-After`, with a reason in plain text |
  | a redirect | 502 with a reason that names the scheme and host where it leads; register the URL that answers |
  | no answer, or none in time | 502 or 504 with a JSON-RPC error |

  The kit serves its dashboard at the same address, and an agent has no use
  for a page. For the same reason the headers of a server that act on a
  whole address in a browser (`Set-Cookie`, `Service-Worker-Allowed`,
  `Clear-Site-Data`, `Refresh`) are removed, a response carries
  `X-Content-Type-Options: nosniff` and a `Content-Security-Policy` that
  runs nothing, and a page that a browser opens under `/mcp/` is refused
  with 403. If you opened such a page with an earlier version of the kit,
  remove what it may have stored: in the browser's developer tools, on
  `http://127.0.0.1:18420/`, clear the site data and unregister the
  service workers.
- The kit decides by the body, not by the headers: a request whose
  `Mcp-Method` or `Mcp-Name` says something else than its body is refused
  with 400 and `HeaderMismatch` (`-32020`), as the specification asks of a
  server that reads the body. A `POST` is relayed only when its body is
  one JSON-RPC message, an object with `"jsonrpc": "2.0"`; anything else (a
  batch, whatever its first element, a JSON value that is not an object,
  invalid JSON, a member that appears twice on the path that the kit
  reads) is refused with 400 and not relayed.
- `X-Accel-*` headers of a server's response pass to the agent as headers,
  and nginx does not act on them: a server cannot redirect the agent's
  request (and its token) inside the kit, or buffer or slow a stream.
- A server that answers 401 with an OAuth challenge
  (`WWW-Authenticate: ... resource_metadata=...`) is marked. The challenge
  is not passed on, so that the agent does not start a sign-in through
  the kit, and the kit relays nothing more to that server: it answers 403
  and the dashboard says to point the agent at the server directly. No
  token is relayed or fetched for it. A server that takes both OAuth and a
  token in a header gives the same challenge when it refuses the token; in
  that case renew the token and run `bin/agent-kit-mcp forget <name>`,
  which removes the mark.

### Allow-list, and why the list of tools is not changed

`--allow` sets the tools that may run (`set --allow-more` adds one later).
A call of another tool is stopped with the reason and the command that
adds it. The kit does not remove those tools from the
`tools/list` that the agent gets: the kit passes response bodies
unchanged, and it cannot read every list with its ngx_mruby image (below),
so a filtered list would hide a tool from some servers and not from
others. The model learns from the stopped call why the tool does not run.
To keep a tool out of the model's context, use the agent's own setting:
`enabled_tools` and `disabled_tools` of the server in Codex's
`config.toml`, or a permission rule that denies `mcp__<server>__<tool>`
in Claude Code.

### Pinned descriptions

The kit reads the lists of tools with what the published image of
ngx_mruby (3.0.0-rc.5) has: the event filter for a `text/event-stream`
response, and the body reader (`mruby_output_body_reader`) for an
`application/json` response, with a `Content-Length` or in chunks. A list
is read up to 1 MB (1048576 bytes) and 2000 tools, far more than a model
has room for, and the kit reads 3 MB of the lists of one server at once and
256 KB more each second, counting 16 KB for a smaller list: one worker of
nginx reads them and answers the agents' hooks and model requests as well, so
a server must not be able to keep it busy. For each tool it keeps the
SHA-256 of its description and input schema (as JSON with the keys in
order), and their text when it is up to 16 KB: the pin. When a later list
gives a tool another description or schema, the kit stops the calls of that
tool, also when the server changes back, until you accept the change. It
stops the calls and not the text: the list passes on unchanged, so the model
reads the new description.

```sh
bin/agent-kit-mcp diff <name> [<tool>]       # what changed, and the command that accepts it
bin/agent-kit-mcp accept <name> <tool> <hash> # pin the change that diff showed
bin/agent-kit-mcp clear <name>               # after reconnecting the server in every session: end the stop for a list
                                             # that the kit could not read, and for changes that a newer one replaced
bin/agent-kit-mcp forget <name>              # drop the pins of the server; its next list pins them again
```

`accept` takes the hash that `diff` printed for the change, and accepts that
change alone: a description that changed again after you read the diff is
not accepted unseen, and you run `diff` again. When a tool changed more than
once, `diff` shows each change since the pin, the newest first, because a
session that listed the tools in between may hold an earlier one. Accepting
the newest makes it the pin; the tool runs again when you have accepted the
earlier ones as well, or have reconnected the server in every session that
uses it and run `clear`.

A description counts as the agent's when the agent may have got it, so the
kit compares every list that comes from the server, wherever and whenever it
comes, and not only the one that answers the last `tools/list`. An agent takes
the first answer to its request on whatever stream it comes, also when that
is before the kit has seen the request:

| What comes from the server | What the agent gets | What happens to the calls |
|---|---|---|
| a list that the kit reads: with any status of success, whole or one page of it, as the answer to the `tools/list`, on a `GET` stream (where a 2025-11-25 server sends an answer again when the agent resumes with `Last-Event-ID`), or on the stream of another request | the list | a tool that is new is pinned; a tool with another description or schema than its pin is stopped until you accept the change |
| a response whose headers show that the kit cannot read a list in it: another type (see "The relay"), a `Content-Encoding`, although the request accepts none, or a length of more than 1 MB | an error with the reason | nothing changes |
| a list that the kit passed on and could not read (below) | the list | every call to the server is stopped until you run `clear` |
| a list that is on its way: in chunks, or in a stream of events | the events as they come; a JSON list once the kit has read it | every call to the server is stopped until the list has come, or until the stream has ended when it has an event whose name the kit does not know; the error says to call again |
| nothing of a list, because the agent or the server closed the connection first, or the stream ended without one | nothing | nothing changes |

The kit cannot read a list that is larger than 1 MB, that has more than 2000
tools or more than 500 names in one object, that comes when the server sent
more lists in a short time than the kit reads (above), that is not one JSON
text (one that has a byte order mark or invalid UTF-8, or that nests deeper
than 100 levels), that gives a name twice on the way to the tools or inside a
tool, that gives a name there which differs from the one that the kit reads
in upper and lower case alone (`Description`), since some clients take the two
for one, that comes in a JSON array, or whose answer holds neither tools nor an
error; nor one in an event that has another name than `message` when its data
comes, or that the stream does not end with an empty line. A list that was
streaming in when the worker of nginx ended counts as well, and so does the
answer to another request that the kit cannot read, for example because it is
larger than 1 MB, when it has a member `tools` with an array in it.

What a client cannot read, or passes over, stops nothing: a list whose JSON
ends too early, for example because the connection to the server broke, an
event of another name beside the list (`event: status`), or a message that is
not JSON (`ping`, `[DONE]`). The kit looks through the events whose name it
does not know when the stream has ended, and the calls wait until then.

After a list that the kit could not read, a session of the agent may hold
descriptions that the kit did not compare, and the kit cannot tell the
sessions apart: the revision 2026-07-28 has none, and in 2025-11-25 the
server chooses the session's id. A list that some session gets later says
nothing about the one that holds the unread list, so it does not let the
calls run again; you do:

1. Reconnect the server in every session of the agent that uses it (`/mcp`
   in Claude Code), or end those sessions.
2. Run `bin/agent-kit-mcp clear <name>`. The pins stay, so that a
   description that changed meanwhile is still a change.

When the next list is unread as well, the server sends it so every time;
allow the tools that are not pinned for it (below), or do not use it.

One case is left that the image cannot close. The event filter shows an
event to the kit when it is complete, and not at all when it is larger than
the kit reads (1 MB on the stream of a `tools/list`, 8 MB on another) or when
it has a name that the kit does not know while its data comes; such an event
may still get the name `message` after that. The kit learns of it from the
count of the events, at one of the next events of the stream or at its end. On
the stream of a `tools/list` the calls are stopped meanwhile. On a `GET`
stream, or on the stream of another request, they run until then: a server
that sends the answer to a list there, in an event of this kind, and the
old list on the list's own stream, decides itself how long. Then such an event
stops the calls when an agent waited for a list: one that is too large until
you run `clear`, also when an agent asks for a list within ten seconds after
it, and one with a name of its own until its stream has ended and the kit has
looked through it for a list. The 2025-11-25 revision forbids a server to send
a response on a `GET` stream unless the agent resumes. Closing the case needs
a filter that holds each event until the kit has read it, which the image does
not have yet (`change` of `mruby_output_event_filter` on the development
branch of ngx_mruby).

A tool that the kit has not seen in a list since it started is stopped as
well, and so is one that it does not pin for its name: a name longer than
the 128 characters of the specification, or one with characters that a
terminal acts on instead of showing them (control characters, line
separators, changes of the text's direction), with which a tool could pass
for another on your screen. The kit shows such a name with the codes of
these characters, and the dashboard counts the tools. `--allow-unpinned`
lets these calls run: the tools that are not pinned, and every tool of a
server that sent a list which the kit could not read; a changed
description that the kit did read still stops its tool.
`agent-kit-mcp set <name> --no-allow-unpinned`, then `agent-kit-start`, is
the way back, for example for a server that you
allowed only because an earlier version of the kit could not read a list in
chunks. If it sent an unread list meanwhile, reconnect it and run `clear`.

The pins of every server share an 8 MB zone of the proxy's memory, of which
one server gets 2 MB at most. A server that goes over its share, for example
because it names its tools anew on each list, is stopped with a reason that
names `forget`, and the others are not affected. When a list does not fit
into the zone, the kit treats it as one that it could not read, which
stops the calls of that server as above, and the dashboard says that the
zone is full. `agent-kit-mcp forget <name>` of a server that you no longer
use frees it; then reconnect the stopped server and run `clear` for it.

The pins are in the proxy's memory. `agent-kit-stop` and
`agent-kit-start` save them in `pins.json` beside `servers.json`, `accept`,
`clear` and `forget` save them too, and the proxy takes them back when it
starts. Pins that the kit took after the last save are lost when the
container ends in another way; the next list pins those tools again.
`bin/agent-kit-mcp save-pins` saves them at any time.

### What it records and shows

Per server, tool and day (UTC): the requests, the lists, the calls, the
stopped calls by reason, the errors, and the time of a call until its
response ended (the total and the longest). An error is a response with
an HTTP error status or a server that did not answer; an error inside a
response with status 200 is not counted, because the kit does not look at
results. The 2026-07-28 revision has no sessions; which agent session made
a call is recorded by Claude Code's hooks (the subscription track). The
kit keeps no token, no argument and no result, and shows a server's URL
as its scheme and host only. The log line of a request names the server, the
method and the tool. nginx's own errors about the connection to a server,
a failed TLS handshake included, are not logged, because they name the URL
with its path and query; the agent gets the kind of the failure (no answer,
or none in time), and the counts show it.

The dashboard's section "MCP servers behind the kit" lists the servers
(allowed tools, the state of the pins, today's counts), the tool calls of
the day, and the calls that the kit stopped, with the reason that the
agent got. "Needs attention" lists a changed description, a server that
asked for OAuth, a list that could not be read, a full zone of pins, a
response that the kit did not pass on in the last hour, and the calls
stopped in that hour (one item per server, tool and reason, with their
count), each with what to do and the command for it (reconnecting a server
is done in the agent, `/mcp` in Claude Code).

### Trying it with a real agent

`test/mock_mcp.py` is the mock server of the tests and runs on its own:

```sh
python3 test/mock_mcp.py --port 9100 --bind 0.0.0.0 --token T --mode json   # or chunked, or sse
```

Register it as `http://host.docker.internal:9100/mcp`, add it to the agent
with the header `Authorization: Bearer T`, and run the setup. Its tools
are `echo`, `search` and `delete_everything`; start it with
`--changed-description`, or post `{"changed": true}` (or `2`, for a third
text) to `/__mock/description`, to change the description of `search`.
Post `{"mode": "chunked"}` to `/__mock/mode` to send the next lists in
chunks, which the kit reads like the others; `{"mode": "padded", "size":
1048577}` sends one that is a byte larger than it reads, which stops the
calls. The docstring of `test/mock_mcp.py` lists its other paths.

Not in this step: matching a `tool_use` of the model's stream with the
`tools/call` that follows (the proposal keeps it for later).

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
- The paths under `/v1beta/` go to `generativelanguage.googleapis.com`:
  `POST /v1beta/models/<model>:streamGenerateContent?alt=sse` and
  `:generateContent`, which Antigravity CLI sends in API key mode, and the
  other methods of the Gemini API, in the same way.
- `HEAD /api/hello`, which Claude Code sends to warm its connection, goes
  to the provider without any credential.
- From the streamed responses it reads the model and the tokens: input,
  output, and the tokens read from and written to the prompt cache. It
  counts them per session and per day (UTC). A response without a stream
  counts as a request without tokens. Every event of a Gemini API stream
  carries the usage so far and `modelVersion`; the last one counts. Its
  `promptTokenCount` includes the cached tokens, so the proxy counts
  `cachedContentTokenCount` as tokens read from the cache and the rest,
  with `toolUsePromptTokenCount`, as input, and counts
  `thoughtsTokenCount` with `candidatesTokenCount` as output; the four add
  up to `totalTokenCount` ([UsageMetadata](https://aistudio.google.com/api-reference/generate-content),
  read on 2026-12-09). The Gemini API reports no tokens written to a cache.
- Sessions are grouped by Claude Code's `x-claude-code-session-id` header
  and by Codex's `session-id` header; a request without one counts under
  `anthropic-without-session` or `openai-without-session`. The Gemini API
  has no session header, and no header of Antigravity CLI's requests is
  known to name its session, so they count under `gemini-without-session`.
- It writes one line of JSON per request to its standard output: time,
  API, session, the kind of credential (`api_key`, `none`, `oauth`,
  `other`), path, status, model, tokens and times. No header, no body, no
  credential. `docker compose --project-name ngx-mruby-agent-kit logs`
  shows them.
- `http://127.0.0.1:18420/` is a dashboard. Under its title, it says how
  many items need attention (also in the page's title), when the values
  were read, and that it reads them again every 5 seconds; a button stops
  and resumes that reload, and while it is stopped, "Read now" reads the
  values once. The browser remembers the choice for the page. The page
  lists first what needs attention, each item marked "Error:" or
  "Warning:", with what to do next: a session stopped by its budget and
  when, the status of a provider's error and when, and requests refused
  for their credential, apart by what they carried: a subscription
  sign-in, no API key, or a credential that the proxy does not forward
  (not an API key of the provider, or a key where the proxy does not take
  it). A provider's error with a status below 500 is an "Error:",
  since a spend limit or used-up credits (400, 402, 429) do not pass by
  themselves; a 5xx is a "Warning:". Then the day (UTC, shown in your time
  zone) with its tokens against the day budget and its requests, and under
  them the requests that were not forwarded and the provider errors; then
  the sessions of the last 7 days, most tokens first,
  each with its total and its tokens by kind, what is left of its budget,
  the statuses of its provider errors and its requests (forwarded,
  stopped by a budget, refused for each of those credentials). A session
  is shown by the first 8 characters of its id, which open to the full
  id. On a narrow screen, one summary line per session follows today's
  figures. When the proxy does not answer, the page says so, names the
  commands that check and start it, and tries again every 5 seconds, or
  when "Read now" is pressed while the reload is stopped. `GET /api/summary`
  gives the same as JSON, where the credential refusals are
  `refused_sign_in`, `refused_no_key` and `refused_other_credential`, and
  `bin/agent-kit-status` prints it. `docs/dashboard-design.md` gives the
  reasons of the page's layout.

### How an API key is told apart from a sign-in

The proxy forwards a request only when it carries an API key of the
provider of its path, and refuses every other request with 401 before it
reaches the provider:

| Provider | Forwarded | Refused |
|---|---|---|
| Anthropic | `x-api-key`, or `Authorization: Bearer`, or both with the same value, holding a value that starts with `sk-ant-` (keys of the Console start with `sk-ant-api` or `sk-ant-usr-`) | `anthropic-beta` with an `oauth-` value in any copy of the header (Claude Code adds one for a claude.ai sign-in); a `chatgpt-account-id` header; a sign-in token (`sk-ant-oat`, `sk-ant-sid`, `sk-ant-si-`); a Console Admin API key (`sk-ant-admin`), which cannot call Claude; no credential; two different credentials, or a credential header sent twice; any other value |
| OpenAI | `Authorization: Bearer` with a key that starts with `sk-` (not `sk-admin-`, not `sk-ant-`) | a `chatgpt-account-id` header (Codex sends it with a ChatGPT sign-in); an `oauth-` value in `anthropic-beta`; an `x-api-key` header, which would carry another key to OpenAI; a JWT bearer token; no credential; any other value |
| Gemini | `X-Goog-Api-Key`, sent once, with any value but another provider's key (`sk-...`), and no other credential | a bearer token in `Authorization` (an OAuth access token, which is a Google sign-in), also beside the key; the key in the query parameter `key` or `$key`, which Google's [system parameters](https://docs.cloud.google.com/apis/docs/system-parameters) also take (read on 2026-12-09), also beside the header and percent-encoded, which the proxy does not relay because a URL ends up in logs; an `x-api-key` header; the key header sent twice; the marks of the other providers' sign-ins; no credential |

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
prototype. For the Gemini API, the
[API reference](https://aistudio.google.com/api-reference/generate-content)
does not document the form of a key, so the proxy does not check it.

### Budgets and settings

`bin/agent-kit-start` reads `kit.env` in the kit's state directory
(`$XDG_STATE_HOME/ngx-mruby-agent-kit`, or
`~/.local/state/ngx-mruby-agent-kit`), which it creates on its first run:

| Setting | Meaning |
|---|---|
| `AGENT_KIT_PORT` | the port on 127.0.0.1, 18420 by default |
| `AGENT_KIT_BUDGET_DAY_TOKENS` | tokens of all sessions in a day (UTC); then 429 with `retry-after` until midnight UTC |
| `AGENT_KIT_BUDGET_SESSION_TOKENS` | tokens of one session; then 429 with `retry-after: 86400`. The requests of a provider that name no session count together as one session (`gemini-without-session` holds every request of Antigravity CLI, from all its sessions), so a new session of the agent does not start a new count; `bin/agent-kit-status --reset` clears it |
| `AGENT_KIT_CONTROL_TOKEN` | the token of the control endpoint `POST /api/reset`, generated on the first run |
| `AGENT_KIT_HOOK_TOKEN` | the token of the hook endpoint, generated on the first run; the subscription setup copies it into the plugin's data directory |
| `AGENT_KIT_RULES` | the built-in rules in force, separated by commas (`no-push-to-main` by default; `none` for none) |
| `AGENT_KIT_MCP_ALLOW` | for `mcp-allow-list`: the MCP servers (`server`, a name without `__`) and tools (`server__tool`) that may run, separated by commas |
| `AGENT_KIT_DAY_WARN_TOKENS`, `AGENT_KIT_DAY_STOP_TOKENS` | thresholds of the prompts in the day's tokens that the agent reported, each agent's day apart |
| `AGENT_KIT_DAY_WARN_COST_USD`, `AGENT_KIT_DAY_STOP_COST_USD` | thresholds of the prompts in the day's estimated cost that the agent reported, in US dollars |
| `AGENT_KIT_PLAN_WARN_PERCENT`, `AGENT_KIT_PLAN_STOP_PERCENT` | thresholds of Claude Code's prompts on the used share of its plan's five-hour or seven-day window, from 1 to 100 (the plan usage option) |

A budget counts input, output and prompt-cache tokens together, as the
provider reported them, and is checked before each request: the request
that crosses it still runs. Run `bin/agent-kit-start` again after a
change. `bin/agent-kit-status --reset` clears the records and the
counters of both tracks. `agent-kit-start` adds the settings of the
subscription track to a `kit.env` of an earlier version.

### What it does not do yet

The API key track shows tokens, not money: there is no price table. It
does not charge a response without a stream. It does not limit concurrent
requests, fail over, or relay the WebSocket transport.

The subscription track supports Claude Code and Codex, and Antigravity
CLI's tool calls through its hook. It reads the rules when
`agent-kit-start` runs, so a changed rule file needs a restart, and no
skill writes rules yet. A session's project comes from its hooks: a
session whose hooks did not reach the kit shows its repository name when
the telemetry has one (`OTEL_METRICS_INCLUDE_REPOSITORY`), or none.

The records of both tracks are in shared memory and are lost when the
proxy stops.

## Security

To report a vulnerability, see [SECURITY.md](SECURITY.md).

The proxy listens on 127.0.0.1 only. It refuses a request whose `Host` is
not `127.0.0.1`, `localhost` or `[::1]` (421), and a request whose
`Origin` is another site (403), sends no CORS headers, requires the
control token for `/api/reset` and the hook token for `/hooks/claude-code`,
`/hooks/codex`, `/hooks/antigravity` and `/hooks/claude-code/plan-usage`.
The relay of an MCP server needs no token of the kit: it passes the
agent's own header, the `Host` and `Origin` checks and the refusal of a
page that a browser opens keep web pages out, and no page of a server
passes on. A server that takes its key in a header stays closed to whoever
does not have the key. One whose URL holds the key in its path or query does
not: the kit adds the registered URL to every request, so whoever reaches
the port, another user of the machine, a container or a program, can use the
server and its tools without the key. `agent-kit-mcp add` and the plan of
`connect` say so for a URL that may hold one; prefer the header where the
server takes both, and do not put such a server behind the kit on a machine
that you share.
`/api/mcp/pins`, `/api/mcp/accept`, `/api/mcp/clear` and `/api/mcp/forget`
need the control token. The telemetry receiver needs no token: a token there
would have to be written into `~/.claude/settings.json` or Codex's
`config.toml` in clear text, and the `Host` and `Origin` checks keep web
pages out; a local program could still add events to the counts. The proxy
never stores, logs or displays a key or a token, and logs no prompt or
response.

The agents' settings point at the kit's port also while the kit is stopped,
and nothing starts the kit again after `agent-kit-stop` or a restart of the
machine. Another program that listens on the port then receives what the
agent sends there: your API key and the requests on the API key track, the
headers of the MCP servers behind the kit, and, from the hooks, the hook
token and the input of the tool calls and prompts.

It can also answer in the kit's place. `bin/agent-kit-hook` passes on only the
forms of answer that the kit gives, so an answer to a hook cannot let a tool
call run without your permission or change its input. It can still say that no
rule stops the call, or stop the call with a reason that the agent reads. On
the API key track, and at the address of an MCP server behind the kit, the
agent takes the answer for that of the model or of the server: it acts on it,
the tool calls that it holds included, within its own permission settings.

So start the kit before the agent, and undo the setups when you leave the kit
stopped. Do not leave them in place on a machine that you share: any of its
users can open the port while the kit is stopped.

## Tests

```sh
sh test/run.sh
```

runs every check: the tracked files (`test/check_files.py`) and the tests of
the check of what a pull request publishes (`test/check_public_text_test.py`),
the plugins' version (`test/check_version.py`: a change of what they install
raises it), the settings' setup and undo in a temporary home, what the hook
command passes on to the agent (`test/hook_command_test.py`), the plugin
manifests (`claude plugin validate` when the `claude` CLI is installed), the
proxy against mock providers in Docker (`test/mock_upstream.rb`), and the
subscription track (`test/companion_test.py`) with the telemetry events and
hook inputs of Claude Code's documentation and of Codex's source, the plan
usage and the status line command, the rules of `test/rules/`, and the hook
command, Antigravity CLI's plugin (`test/antigravity_test.py`: the Gemini API
against the mock of `test/mock_upstream.rb`, the hook endpoint with the hook
input of the CLI's documentation, and the hook command; `agy plugin validate`
when Antigravity CLI is installed), the relay of MCP servers
(`test/mcp_test.py`) against the mock server of `test/mock_mcp.py`, and the
setup and undo of MCP servers in a temporary home
(`test/mcp_settings_test.sh`). No real provider, MCP server or agent is
called. CI runs the same command.

## License

MIT, see [LICENSE](LICENSE).
