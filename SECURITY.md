# Security policy

[日本語](SECURITY.ja.md)

## Supported versions

The kit is an early prototype with one line of development. Fixes go to
`main`, with a new version of the plugins; an older version gets none. Update
the plugin and run `agent-kit-start` again ([Updating](README.md#updating)).

## Scope

The kit runs on your machine, beside your agent. It trusts you, what you
write in `kit.env` and in your rule files, and the agents that you installed.
It does not trust the content of a repository that you open, what an MCP
server sends, a web page in your browser, or another user of the machine who
does not have the kit's tokens.

In scope are, for example, defects by which:

- a key or a token is stored, logged, shown, or sent to another place than
  the provider or the server that it is for;
- the sign-in of a subscription is passed on to a provider;
- a setup or its undo changes a file that the plan did not name;
- the answer to a hook lets a tool call run without the agent's own
  permission check, or changes its input;
- a web page reads or changes what the kit holds;
- a changed description of an MCP tool passes in a case for which README.md
  says that the kit stops the calls.

Not in scope are:

- a form of a command or a path that a rule does not see. The rules are a
  help against a slip of the agent, not a barrier
  ([Hooks and rules](README.md#hooks-and-rules)); an issue about such a form
  is welcome;
- the limits that README.md names ([Security](README.md#security)), such as
  another program on the port while the kit is stopped;
- what your own rule files do, and programs that run as your own user, which
  can read your files.

If you are not sure whether a defect is in scope, report it privately.

A defect of ngx_mruby itself goes to
[its security policy](https://github.com/matsumotory/ngx_mruby/security/policy),
one of nginx, mruby or an agent to its own project.

## Reporting a vulnerability

Please do **not** report a vulnerability through a public issue or pull
request.

Report it with GitHub's private vulnerability reporting: open the
repository's **Security** tab and click **Report a vulnerability**
(<https://github.com/matsumotory/ngx-mruby-agent-kit/security/advisories/new>).

If that form is not available to you, open a public issue that only asks for
a private contact channel. Do not include any details of the problem in it.

## What to include

- The version of the plugin (`version` in its `plugin.json`) or the commit,
  the agent with its version, the OS and the version of Docker
- The settings and files involved, **without your keys, tokens and header
  values**
- Steps to reproduce, and the expected and the actual behavior
- The impact as you understand it, and the conditions that it needs
- Whether others know of the problem already, and how you would like to be
  credited

## What to expect

The kit is maintained by volunteers, so there is no guaranteed response time.
We will acknowledge your report, keep you informed in the advisory, and may
ask for more details. If you have not heard back after two weeks, please post
a reminder in the same advisory.

## Coordinated disclosure

- The fix is prepared in private, in the advisory's temporary private fork,
  and released with a new version of the plugins.
- The advisory is published when that version is on `main`, with a CVE where
  appropriate. Reporters are credited unless they prefer otherwise.
- Please keep the problem confidential until the advisory is published, or
  until we have agreed on a date with you.
