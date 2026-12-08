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
  (`.claude-plugin/`) and for Codex CLI (`.codex-plugin/`), each with its
  own setup and undo;
- the parts that both plugins use: the nginx configuration, the Ruby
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
  only what the agent itself is documented to send to a service of the
  user's choice (its telemetry, its hook events) and answers its hooks.
  The model traffic goes from the agent to the provider directly.

These rules hold in both tracks. A change that breaks one of them is not
merged:

- Never relay a subscription sign-in. A request without an API key, or
  with a subscription's OAuth token, is refused (401), and the
  subscription track never stands between the agent and the provider.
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
  name, refuse a cross-site `Origin`, send no CORS headers, and require a
  token for every control endpoint (an endpoint that changes state).
- Tell the user, during setup, what the setup changes and what it costs:
  with an API key set, the agent bills that key per token, also when a
  subscription is signed in.

### Names and brands

The kit's names (the repository, the plugins, the commands, the skills)
do not contain a provider's or an agent's marks: no "Claude", "Anthropic",
"GPT" or a model name in a name. The README and the plugin descriptions
state, in plain text and accurately, which agents the kit works with. A
change that names a provider's API or client checks the provider's
published terms and brand rules first, and its pull request lists the
pages that it read, with the date.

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
- A pull request is merged when all of these hold:
  1. the review is recorded on the pull request and no "must fix" item is
     open;
  2. CI passed on the head commit;
  3. the body quotes the local run of the checks (see "Build and test")
     on the head commit, or on a commit whose later changes the body
     names;
  4. it has no conflict with `main`;
  5. it discloses no secret and no unpublished vulnerability.
  The repository merges by squash: the commit on `main` takes the pull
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

The checks need a POSIX shell, `git` and `python3`. Checks that start the
proxy also need Docker with the Compose plugin; they never call a real
provider's API, and they use mock upstreams instead, so that a run costs
nothing.

On a machine that other agents share: start and stop only the containers
and processes that you started (by name or id, never with `pkill` or
`killall`), and do not restart Docker.
