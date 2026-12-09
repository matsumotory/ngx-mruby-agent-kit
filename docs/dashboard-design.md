# Design of the dashboard

The dashboard (`proxy/dashboard/`) is one page on `127.0.0.1` that a
developer opens next to a coding agent. It shows three sources on the
same page:

- the model requests that went through the local proxy (the API key
  track): tokens per session, budgets, refused credentials;
- what Claude Code and Codex themselves report to the kit (the
  subscription track): their telemetry events (Claude Code's
  `api_request`, `tool_result`, `tool_decision`; Codex's `websocket_request`, `api_request`,
  `sse_event`, `turn_cost`, `tool_result`), the plan usage that Claude
  Code passes to its status line when the user chose that option, and the
  tool calls that the kit's rules stopped through their hooks;
- the remote MCP servers behind the kit: the calls that went through it
  per server and tool, the calls that it stopped, and the state of the
  pinned tool descriptions.

This file records the sources that the design rests on, the principles
that the page follows and those it does not, and the layout that follows
from them. A change of the page's structure (a new section, another way of
grouping or marking) starts here.

## What the reader does

The reader is the developer who runs the agent. They open the page:

1. to learn whether something stops or fails the agent now, and what to
   do about it (a budget used up, a provider's error, a refused
   credential, a prompt stopped at the day's threshold or at the plan
   usage, a tool call
   stopped by a rule, an MCP tool whose description changed, an MCP server
   that asks for OAuth, an MCP server whose list of tools the kit could not
   read, a full store of pinned descriptions, an MCP tool call that the
   kit stopped);
2. to see what today's work used: requests, tokens, and for the
   subscription track the estimated cost and, for Claude Code, the used
   share of the plan's windows;
3. to compare sessions and projects: which used the most, with which
   models, which tools ran and how long they took, how long the first
   token took.

The page answers 1 first, then 2, then 3. A reader who finds nothing in
1 reads on; a reader who finds something acts on it without reading on.

## Sources read on 2026-12-09

Primary sources:

| Source | What was taken from it |
|---|---|
| W3C, [Web Content Accessibility Guidelines (WCAG) 2.2](https://www.w3.org/TR/WCAG22/), success criteria 1.3.1 Info and Relationships, 1.4.1 Use of Color, 1.4.3 Contrast (Minimum), 1.4.10 Reflow, 1.4.11 Non-text Contrast, 2.4.7 Focus Visible | Color is never the only mark of what needs action; tables carry their structure in markup; text contrast of 4.5:1; one-dimensional scrolling at 320 CSS pixels |
| GOV.UK Design System, [Table](https://design-system.service.gov.uk/components/table/) | Tables are for comparing rows; numbers right-aligned when compared in columns; captions and headers with `scope`; less data per table, split into several tables when large; no table for layout |
| U.S. Web Design System, [Data visualizations](https://designsystem.digital.gov/components/data-visualizations/) | A chart comes with a data table and a plain sentence that states its message; nothing may need hovering to be understood; units in column headers |
| Stephen Few, "Practical Rules for Using Color in Charts", Perceptual Edge, *Visual Business Intelligence Newsletter*, February 2008 ([PDF](https://www.perceptualedge.com/articles/visual_business_intelligence/rules_for_using_color.pdf)) | Rule 3: color only for a particular goal; rule 4: a different color only for a difference of meaning; rule 5: soft colors for most information, a strong color for what needs attention; rule 7: non-data parts just visible enough; rule 8: no red with green |

Tools of the same kind (a developer runs them on their own machine to see
an agent's usage or traffic):

| Tool | Read | Role and reading order | Taken |
|---|---|---|---|
| Claude Code's `/usage` ([Manage costs effectively](https://code.claude.com/docs/en/costs)) | 2026-12-09 | Session totals first (estimated cost, API time, wall time), then usage by model with tokens by kind and cost per model. It calls the figure "Estimated cost" and says that it is computed locally at list price and is not a bill; for subscribers, it says the session cost is not relevant to billing | The words: "estimated cost at list price, not a bill"; tokens by kind next to the model |
| Claude Code's telemetry ([Monitoring](https://code.claude.com/docs/en/monitoring-usage)) | 2026-12-09 | Defines the fields that the page shows: `cost_usd` as "Estimated cost in USD", `ttft_ms` as the time until the first event of the stream, `duration_ms` of a request and of a tool | The definitions of the figures, in the page's notes |
| [ccusage](https://github.com/ryoppippi/ccusage) (README) | 2026-12-09 | A command-line report of Claude Code's local logs, by day first, then by week, month, session and 5-hour block; a project grouping on request; the models of a row listed in the row; cache read and cache write tokens apart; prices from a published price file | Day first, then session and project; models listed in the row of a session |
| [anthropics/claude-code-monitoring-guide](https://github.com/anthropics/claude-code-monitoring-guide) (README) | 2026-12-09 | Groups the telemetry by cost, tokens, productivity and team. The README does not describe the order of its panels; the Grafana files were not read | Cost and tokens per session and per model as the first groups |

Not read: the Grafana dashboards of the monitoring guide, and books whose
text was not at hand. Nothing here rests on them.

## Principles adopted

1. **What needs action comes first, in words, with what to do.** The
   section "Needs attention" stays first and lists, for both tracks, each
   thing that stops or fails the agent with its next step (Few, rule 5;
   the reading task above). The tool calls that the rules stopped in the
   last hour are one item there, with their number per agent and the time
   of the last; each call is a row of its own list, which shows the 10
   newest.
2. **Red only for the words that need action, never as the only mark.**
   The words themselves say "stopped" or "refused"; red is added to them
   (WCAG 1.4.1; Few, rules 3 to 5). No other color carries meaning. No red
   next to green (Few, rule 8): there is no green.
3. **Tables to compare sessions and projects; numbers right-aligned in
   tabular figures, units in the headers.** (GOV.UK Table; USWDS.) Each
   table has headers with `scope` (WCAG 1.3.1). A table of the subscription
   track does not repeat the columns of the API key track: they measure
   different things (what passed the proxy, what the agent reported), so
   each track has its own tables under its own heading.
4. **Several small tables rather than one wide table.** Sessions, projects,
   tools of a session and stopped calls are separate (GOV.UK: less data per
   table). The tools of a session open from the session's row
   (`<details>`), so that the sessions table stays narrow.
5. **The estimated cost is named as such where it appears.** The column
   header says "Est. cost (not a bill)", and the note under the tables says
   where each agent's figure comes from: the provider's list price that
   Claude Code computed (Claude Code's `/usage` page), or the cost of a
   turn that Codex reports when it knows it (`codex.turn_cost`). Neither
   is a bill or what a subscription is charged. A Codex session without a
   priced turn says "not reported", not $0, and one with priced turns says
   under its figure how many turns the figure covers. A project's figure is
   the sum of its sessions, with what the sum covers or leaves out under it
   (the priced turns of Codex, the Codex sessions without one); a project
   of Codex sessions without a priced turn says "not reported".
6. **Non-data parts just visible enough.** Rules between rows in the line
   color, headers in the muted color, no backgrounds (Few, rule 7).
7. **Narrow screens reflow to one column without horizontal scrolling.**
   Below 1280px, each table gives way to one block per row with the
   figures in a two-column list, as the API key track already does (WCAG
   1.4.10).
8. **Text, not hover.** Every figure is in the text of the page; nothing
   appears only on hover (USWDS). The full id of a session opens from its
   short form with `<details>`, which a keyboard reaches. A cell without a
   value says so in words ("none", "not reported"), not with a dash, which
   a screen reader may skip and an agent may read as 0.
9. **The reader can stop the automatic reload.** A button under the status
   line stops and starts the reading of `/api/summary` every 5 seconds,
   and the status line says which is in force (WCAG 2.2.2). A change of a
   value is not shown by motion or color; what needs action is listed in
   words under "Needs attention".
10. **A threshold is shown with what it is compared to.** The plan usage
   lists each window with its used share, the thresholds of the prompts
   and its reset time in one row, and says whether the share is at or
   above a threshold; it does not say that a warning was given, because
   the kit warns only when a prompt is submitted. Only the words about the
   stop threshold are in red. Each agent's line of the day ends with its
   tokens and its estimated cost against the thresholds of the day: how
   far below each threshold it is, or that it is at or past it, which the
   page computes from the summary. The same values are in `/api/summary`
   as JSON, which the note names.

The page also keeps the principles at the top of `style.css`, which the
sources above do not contradict: two text sizes (the page title, and the
rest), system fonts, no frame around a part, the reading order from the
order of the sections and the space between them, and red only for the
words that need action.

## Principles not adopted

- **Charts.** A chart needs a data table beside it to be accessible
  (USWDS), and the reader's tasks compare a few dozen rows, which a sorted
  table answers. A chart of the day's use over time may come later, with
  its table.
- **Cards, nested boxes, a vertical bar on the left of a part, decorative
  color, colored backgrounds per section.** None marks a difference of
  meaning (Few, rule 4), and frames compete with the data (Few, rule 7).
- **Color per model or per tool.** A different color would mean a
  difference that the reader must decode (Few, rule 4); the name is
  written instead.
- **A third text size for section headings.** The headings of the two
  tracks are set in the body size and bold, as the existing sections are;
  the space before them and their order make them headings.

## Layout

In order, each section shown only when it has something to show:

1. Title, one line of status (what the page shows, when it was read, and
   whether the automatic reload is in force), and the button that stops or
   starts it.
2. Needs attention (both tracks).
3. **Requests through the proxy (API key track)**: today, then the
   sessions, as before.
4. **Reported by the agents (telemetry and hooks)**:
   - today, one line per agent (Claude Code, Codex): prompts, requests,
     tokens, estimated cost, tool runs and stops, and its tokens and
     estimated cost against the day's thresholds of the prompts, which each
     agent's day meets apart;
   - plan usage of Claude Code, when the status line option sends it: each
     window with its used share, the thresholds and its reset time;
   - projects: sessions, requests, tokens and estimated cost per project;
   - sessions of both agents: agent, project, models, requests, tokens,
     estimated cost, API time, first-token time (average and longest),
     tools run, tool calls stopped, last event; each row opens to its tools
     (count, total time, failures, refusals);
   - tool calls stopped by the rules, the 10 newest: when, session and its
     agent, tool, rule, reason;
   - the rules in force, with where each comes from.
5. **MCP servers behind the kit**:
   - servers: where each relays to (the scheme and host of its URL only,
     since a path or a query may hold a key), the allowed tools, the state
     of the pins (how many, which changed, a list that could not be read,
     OAuth), and today's requests, calls, stopped calls and errors;
   - tool calls of the day per server and tool: calls, stopped calls with
     their reasons, errors, total and longest time, last call;
   - tool calls stopped by the kit: when, server, tool, and the reason that
     the agent got, after the words "stopped" and the kind of stop, in red
     at both widths.
6. The notes: what the figures are and what the kit does not keep.

A section of a track that has no data is hidden; when no source has
data, one paragraph says how to set up each. The section of the MCP
servers is shown when a server is registered. It uses the same kinds of
display as the others (tables of a few columns that reflow on a narrow
screen, the reasons in words, red only on what stops calls), so it adds
no principle to those above.
