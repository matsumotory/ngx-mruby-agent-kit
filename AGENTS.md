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

## What the documents hold

Keep four kinds of documents: what the kit does now (with the rules and
steps for using it and working on it), proposals, finished proposals, and
the results and sources of evaluations. Write the present behavior and the
reason for it in a sentence or two. Leave out how the work went, what
something was before, and the numbers of pull requests and issues; commits
and pull requests keep those.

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
- A pull request is merged, with a merge commit (`gh pr merge --merge`),
  when all of these hold:
  1. the change is inside the agreed scope: the proposal in ngx_mruby, an
     issue of this repository, or a fix of a defect with its evidence;
  2. the review is recorded on the pull request and no "must fix" item is
     open;
  3. CI passed on the head commit;
  4. the body quotes the local run of the checks (see "Build and test")
     on the head commit, or on a commit whose later changes the body
     names;
  5. it has no conflict with `main`;
  6. it discloses no secret and no unpublished vulnerability, and its
     commits, title and description hold nothing that "What public
     records hold" leaves out.
  When a condition cannot be met, the pull request says which condition
  and why, and the repository's owner is asked instead of merging. The
  merge commit takes the pull request's title as its subject and its
  description as its body.
- Squash and rebase are not used. A squash makes one commit of the branch:
  `main` then shows the change as if it had been written at once, and
  `git log` does not have the reasons of its steps, their order, or what
  was tried and dropped. A rebase gives the commits new hashes, so the
  head that was reviewed and checked is not in the history of `main`. To
  read `main` by pull request, or in a script, use
  `git log --first-parent`. To search for the commit that broke something
  without stopping at a step that was never checked by itself, start with
  `git bisect start --first-parent`. `git revert -m 1 <merge commit>`
  takes back a whole pull request; to merge that branch again later,
  revert that revert first.
- A pull request that changes what the plugins install raises `version`,
  in the form X.Y.Z, in the three manifests (`.claude-plugin/plugin.json`,
  `.codex-plugin/plugin.json` and `.antigravity-plugin/plugin.json`), to
  the same number. What they install is `bin/`, `proxy/`, `scripts/`,
  `claude-code/`, `codex/`, `antigravity/`, `hooks.json`, `compose.yaml`
  and the manifests; documents, tests and workflows need no new version.
  Raise the last number for a fix, and the middle one when the pull
  request changes something that a user set up, calls or reads (a setting,
  a command, a rule, an answer of the proxy). An agent keeps the copy that
  it installed until the version changes, so without a new one a fix does
  not reach who has the plugin already. `test/check_version.py` fails when
  it is missing.
- A pull request contains changes for only one purpose. Write the purpose
  as one sentence that says for whom something changes, and how. A change
  that works without the rest and is useful on its own goes into its own
  pull request, even when it touches the same part of the dashboard or was
  found in the same inspection. Each improvement gets its own pull request
  too, whose body describes the effect that was expected and the result
  that was observed when it ran. Code, the tests that check it and the
  documentation that explains it go into the same pull request, and so do
  changes that do not work apart and fixes for problems that the pull
  request itself caused. The number of lines does not decide this, and the
  number of pull requests is not a goal. A review first checks that the
  pull request has only one purpose. Give each commit one reason, and
  commit when something works and when an attempt fails.
- Commits and pull requests record what was done, in the order it was
  done. For an approach that was tried and dropped, the body says what was
  tried, what happened and why it was dropped. Changes and fixes go on top
  as new commits. Once something is committed, do not tidy it up with an
  amend, a rebase, a reset or a force push, not even before the push. The
  only reason to rewrite history is content that must not be seen outside,
  such as a secret, or anything else that "What public records hold"
  leaves out. Discuss with the repository's owner first whether it is right
  to do so, and do not describe the removed content in public.
- Commit messages: the subject says what changed. The body says what
  changed, why, and what was checked. The pull request's description says
  the same, so that the merge commit keeps it for the whole change. Commits
  that a workflow makes by itself are outside this rule.
- Commits, pull requests and files hold only what "What public records
  hold" allows.

## What public records hold

This repository is public. The files it tracks, its commit messages, the
titles, descriptions and comments of its pull requests and issues, and
CI's logs are published, and copies of them remain after an edit or a
deletion.

- They hold the content of the development: what changed, why it is
  right, and how it was checked (the commands and their results). That is
  what a reader needs to judge a change or to repeat a check; who did the
  work, and where, is not.
- They never hold these three kinds of information:
  1. Secrets: keys, tokens, passwords, private keys, and values in their
     form, real or made up, in tests and samples too. Tests make their
     credentials when they run, and documents describe where a key goes
     (the paragraph on credentials under "Build and test"). A prefix
     alone, as the documents and the proxy's code name it (`sk-ant-api`,
     `sk-ant-usr-`, `sk-ant-oat`), is not a value and may be written.
  2. The developer's environment: absolute paths of the machine where the
     work was done (those that start with `~/` included), user and host
     names, internal addresses, the machine and the tools used for the
     work ("on my Mac", "in Docker Desktop"), and the time zone. A result
     names the conditions that it depends on instead: the CPU
     architecture, the OS or container image, and the versions ("in an
     ubuntu:24.04 container on linux/arm64"). What the kit reads and
     writes on a user's machine is the product, and its documents and
     pull requests describe it: the files where an agent keeps its
     settings (`~/.codex/config.toml`), the fields that an agent's hook
     sends, and how to run the kit or a check on each OS.
  3. Information about people: e-mail addresses, quotes of conversations,
     who said or decided something, how the work was divided among those
     who did it (sessions, agents, take-overs, who continues), the keys,
     credits and billing used for the work, and the names of projects that
     are not public. A decision is written as what was decided and why
     (rule 2 of "Two rules that come first"). A procedure may name the
     role that acts (the repository's owner is asked when a merge
     condition cannot be met), but the role is not the reason why the
     rule is right. The sessions of the agents
     that the kit watches, their subagents, and the providers' billing are
     the product, and are described as such.
- `test/check_public_text.py` checks the lines that a pull request adds,
  its commit messages, and its title and description against these rules,
  and prints the place and the kind of each finding, never the text that
  matched. Its author runs it before marking the pull request ready (the
  command is under "Build and test"); the `public-text` workflow runs it
  on every pull request that is ready for review, and again when the
  title or the description is edited. A finding is fixed by rewriting the
  line in a new commit, except for what only a commit holds (the next
  item): no marker or setting turns a finding off. The check finds the
  forms of these kinds of information, not every case of them: what it does
  not report is still left out.
- The check reads the lines that the head adds since the merge base, and,
  of every commit of the branch, merges included, the message and the lines
  that the commit adds, because the merge commit takes all of them to
  `main`. Of a merge it reads the lines that no parent has. A line that one
  commit adds and a later one removes, and a line of a commit's message, are
  printed with the commit, and no new commit takes them away. A secret there
  fails the check: revoke it first, then ask the repository's owner what to
  do with the commit, without quoting the value. A line of another kind
  there does not fail it, because a check that stayed red would ask for a
  rewrite of the branch: name the commit in the pull request, without
  quoting the line, and ask the owner before the merge, as for every
  condition of the merge that cannot be met (the sixth one here). Run the
  check before the first push, when nothing is public yet. Commits are
  rewritten only with the permission of the repository's owner.

A possible vulnerability is reported and fixed in private
([SECURITY.md](SECURITY.md)): nothing of it goes into an issue, a pull
request, a commit message or a test's name before its advisory is published.
`SECURITY.md` and `SECURITY.ja.md` say the same; a change of one changes the
other in the same pull request.

## Build and test

```sh
sh test/run.sh
python3 -I test/check_public_text.py origin/main HEAD --body-file <file with the description>
```

The first runs every check of the files of the repository, and CI's
`test` workflow runs the same command (`.github/workflows/test.yml`). The
second checks what the pull request publishes ("What public records
hold"): run it after committing, with the description of the pull request
in a file, and with the title as well (`--title-file`) when it is written
in a file; the `public-text` workflow runs it with the title and the
description of the pull request (`.github/workflows/public-text.yml`). Run
both before you mark a pull request ready, and quote their last lines in
the pull request. The last line of the second, on stderr, says what it
read, so that the quote shows whether the title and the description were
checked: `check_public_text: no findings (added lines: 412, lines of the
commits: 430, commit messages: 3, title: read, description: read)`. A
check that cannot run on your machine is named in the pull request with
the reason; it is not left to CI to find.

A test that writes an agent's settings (Claude Code's, Codex's, the
kit's state) points `HOME`, `CLAUDE_CONFIG_DIR`, `CODEX_HOME` and every
`XDG_*` directory at a temporary directory before it runs anything, and
stops when a path that it would write is outside that directory. The
environment of a session may name a real configuration directory (Claude
Code sets `CLAUDE_CONFIG_DIR` for its own configuration, for example), and
a test that only changes `HOME` then writes the machine's settings.

The check of the plugins' version compares the last commit with
`origin/main`: fetch it first, and commit before you run. Where the base
has another name, name it in `AGENT_KIT_TEST_BASE`.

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
