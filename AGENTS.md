# AGENTS.md

Instructions for AI coding agents, and a reference for people, who work on
this repository. A tool's own file (for example `CLAUDE.md`) may add
conventions of that tool, but it does not change the rules here.

## Two rules that come first

1. **Write from understanding, and check before you write.** Read the
   source of a fact (the code, a test, a provider's documentation, an
   earlier note) until you understand what it says, then write it in your
   own words. Do not reuse the phrasing of text that an earlier session or
   another model generated: its wording carries its mistakes into the new
   text. Before you state a fact or a state (a value, a behavior, whether
   something is done, who does it), check it against the code, the tests or
   a primary source as it is now. What you could not check, you mark as not
   checked.
2. **Decide by whether a change is right.** Accept or reject a proposal by
   its facts, its logic and its risks, whoever made it. Do not give "X
   said so" as a reason in a commit, a pull request, a review or a
   document; give the reason itself.

## What this repository is

`ngx-mruby-agent-kit` runs [ngx_mruby](https://github.com/matsumotory/ngx_mruby)
on the developer's own machine, next to a coding agent, so that the
developer can see and control what the agent does. It is the place for:

- the plugins that install the kit into an agent: for Claude Code
  (`.claude-plugin/`), for Codex CLI (`.codex-plugin/`) and for
  Antigravity CLI (`.antigravity-plugin/`, with its hook in `hooks.json` at
  the root, where that CLI reads a plugin's hooks), each with its own setup
  and undo;
- the parts that the plugins share: the nginx configuration, the Ruby
  handlers, the dashboard and the compose file, kept in one place so that
  they are not copied per agent.

What depends on one provider or one agent (reading the usage of its
stream, recognizing its credentials, editing its settings, its plugin
manifest) lives in a file or directory of its own and follows that
provider's or agent's changes.

ngx_mruby keeps the capabilities that the kit uses (the event filter, the
shared dictionary, the handlers) and their tests. When the kit needs a
capability that ngx_mruby does not have, the change goes to ngx_mruby with
its test, not into a workaround here. The design and the decisions behind
the kit are in
[the proposal in ngx_mruby](https://github.com/matsumotory/ngx_mruby/blob/next/docs/proposals/agent-kit.md).

## Two tracks, and what the kit never does

The kit has two tracks, kept apart, each within the providers' published
terms:

- **API key track.** ngx_mruby sits between the agent and the provider's
  API. The developer's own API key passes through unchanged; the kit reads
  the usage of each response and can stop a request (a budget answered
  with 429 and `retry-after`).
- **Subscription track.** ngx_mruby sits beside the agent. It receives
  what the agent itself is documented to send to a service of the user's
  choice (its telemetry and its hook events), answers its hooks, and may
  stand in front of remote MCP servers that authenticate with a token in
  a header. The model traffic goes from the agent to the provider
  directly.

Rules of the API key track:

- The proxy of the model requests forwards a request only when it carries
  an API key of the provider. A request without an API key, or with a
  subscription's OAuth token, is refused with 401 and does not reach the
  provider. The check rests on the marks of a sign-in that the agents
  send and their documentation names (an `oauth-` value in
  `anthropic-beta`, `chatgpt-account-id`); the prefix of a key or token
  only helps. The providers do not document the prefixes of their
  Developer API keys, and the forms change (Anthropic's Console issues
  keys starting with `sk-ant-api` and with `sk-ant-usr-`), so a prefix
  rule accepts every key form of a provider and refuses only the forms of
  sign-in tokens and of keys that cannot call a model.
- Tell the user, during setup, what the setup changes and what it costs:
  with an API key set, the agent bills that key per token, also when a
  subscription is signed in.

Rules of the subscription track:

- Never ask for, store or forward a subscription's token. The kit never
  stands between the agent and the provider in this track; the telemetry
  and hook endpoints receive requests without an API key by design.
- A hook endpoint answers quickly: the agent's hook gets a timeout of
  seconds, not the agents' default of minutes, and fails open (the tool
  runs) unless the user chooses to block.

Rules of both tracks. A change that breaks one of them is not merged:

- Never relay a subscription sign-in.
- Never store, log or display a key or a token, in the proxy's logs, the
  dashboard, the tests' output or an error message.
- Log no prompt, response or tool input by default. The dashboard shows
  what the kit records, and nothing else.
- Pass request and response bodies unchanged: prompt caching, the agent's
  own fields and the provider's response fields must arrive as they were
  sent.
- Do not help anyone get around a provider's rate or usage limits: no
  rotation of keys or accounts to gain quota, and no handler or skill that
  does so.
- Listen on 127.0.0.1 only. Refuse a request whose `Host` is not a local
  name, refuse a cross-site `Origin`, and send no CORS headers. Require a
  token for every control endpoint (one that changes state) and for the
  hook endpoint, whose answers decide whether a tool runs.
- Show the user what a setup changes before it writes anything, write only
  after the user agrees, and give a way to undo it.

### Names and brands

The kit's names (the repository, the plugins, the commands, the skills)
do not contain a provider's or an agent's marks: no "Claude", "Anthropic",
"GPT", "Gemini", "Antigravity", "Google" or a model name in a name. What the pages allow is to state facts
in plain text: Anthropic's legal and compliance page for Claude Code
allows saying accurately that a product runs Claude Code, and OpenAI's
brand page asks that a reference to a model be precise and accurate, and
Google's trademark guidelines ask that its marks not be part of another
product's name. So
the README and the plugin descriptions say, in plain body text and not in
a heading or a name, which agents the kit works with, and nothing more
than has been checked. A change that names a provider's API or client
checks the provider's published terms and brand rules first, and its
pull request lists the pages that it read, with the date.

## Branches and pull requests

- Never push to `main`. Every change goes through a pull request from a
  topic branch: `claude/<topic>` for Claude Code, `codex/<topic>` for
  Codex, `<tool>/<topic>` for another tool, any descriptive name for a
  person.
- A pull request says what it changes, why, and what was checked (the
  commands that were run, on which commit, with their results). A draft
  means that its author's work or checks are not finished; mark it ready
  when they are. Ready asks for review; it is not approval.
- Every pull request is reviewed by an agent or a person that did not
  write it. The reviewer posts the findings on the pull request, split into
  "must fix" (blocks the merge) and "should fix".
- The session or person that owns a pull request (its author, or one that
  took it over in a comment on it) merges it when all of these hold:
  1. the change is inside the agreed scope: the proposal in ngx_mruby, an
     issue of this repository, or a fix of a defect with its evidence;
  2. the review is recorded on the pull request and no "must fix" item is
     open;
  3. CI passed on the head commit;
  4. the body quotes the local run of the checks (see "Build and test")
     on the head commit, or on a commit whose later changes the body
     names;
  5. it has no conflict with `main`;
  6. it discloses no secret and no unpublished vulnerability.
  When a condition cannot be met, the owner of the pull request says on
  it which condition and why, and asks the repository's owner instead of
  merging. The repository merges by squash: the commit on `main` takes the pull
  request's title as its subject and its description as its body.
- Commit messages: the subject says what changed. The body says what
  changed, why, and what was checked. The pull request's description says
  the same, so that the squashed commit keeps it. Commits that a workflow
  makes by itself are outside this rule.
- No local paths of the author's machine, no private names and no
  credentials in commits, pull requests or files.

## Build and test

```sh
sh test/run.sh
```

runs every check of the repository, and CI runs the same command
(`.github/workflows/test.yml`). Run it before you mark a pull request
ready, and quote its last lines in the pull request. A check that cannot
run on your machine is named in the pull request with the reason; it is
not left to CI to find.

A test that writes an agent's settings (Claude Code's, Codex's, the
kit's state) points `HOME`, `CLAUDE_CONFIG_DIR`, `CODEX_HOME` and every
`XDG_*` directory at a temporary directory before it runs anything, and
stops when a path that it would write is outside that directory. The
environment of a session may name a real configuration directory (Claude
Code sets `CLAUDE_CONFIG_DIR` for its own configuration, for example), and
a test that only changes `HOME` then writes the machine's settings.

Tests make their credentials when they run. No file of the repository
holds a string that looks like a key or a token: not a test, not a
sample, not a document, and not as a dummy. A value in the form of a real
key sets off secret scanners, and a reader has to make sure that it is not
real. A test needs only values that it knows itself (it compares what it
sent with what reached the mock upstream, and looks for it in the logs,
the dashboard and the error messages), so values made at run time are
enough: `test/run.sh` makes the kit's tokens for each run and passes them
in the environment, a test stops without them, and each test makes the
providers' keys from random values. A test writes a prefix only where
`classify` in `proxy/providers/*.rb` decides the kind of a credential by
it (`sk-ant-`, `sk-ant-oat`, `sk-`, `eyJ` and the like), or where a case
is about one documented form of key (`sk-ant-usr-`, which the proxy must
accept like any `sk-ant-` key), and the random value follows it; it never
writes the body of a key. A document that shows where a key goes
describes it, as in `<your Gemini API key>`. `sh test/run.sh` fails when a
tracked file holds a value in the form of a provider's key or token, or
in the form that the tests make, a prefix followed by random hex
(`test/check_files.py`). The output of a run is public too (CI's log): a
check's name and its message never show a value made for the run. Each
test writes the values that it makes into the file that
`AGENT_KIT_TEST_VALUES` names, and `sh test/run.sh` fails when its output
holds one of them.

The checks need a POSIX shell, `git` and `python3`. Checks that start the
proxy also need Docker with the Compose plugin; they never call a real
provider's API, and they use mock upstreams instead, so that a run costs
nothing. The test of the dashboard's script (`test/dashboard_test.js`) runs
in the `node:22-slim` image with Docker, without a network.

On a machine that other agents share: start and stop only the containers
and processes that you started (by name or id, never with `pkill` or
`killall`), and do not restart Docker.
