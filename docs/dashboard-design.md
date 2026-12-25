# Design of the dashboard

The dashboard (`proxy/dashboard/`) is one page on `127.0.0.1` that a
developer opens next to a coding agent. It shows four sources on the
same page:

- the model requests that went through the local proxy (the API key
  track), from Claude Code, Codex and Antigravity CLI: tokens per session,
  budgets, refused credentials;
- what Claude Code and Codex themselves report to the kit (the
  subscription track): their telemetry events (Claude Code's
  `api_request`, `tool_result`, `tool_decision`; Codex's
  `websocket_request`, `api_request`, `sse_event`, `turn_cost`,
  `tool_result`), the plan usage that Claude Code passes to its status
  line when the user chose that option, and the tool calls that the kit's
  rules stopped through their hooks;
- what Antigravity CLI's `PreToolUse` hook reports to the kit: the tool
  calls per session and tool, and the calls that the rules stopped. The
  CLI documents no telemetry export, so this source has no tokens or cost;
- the remote MCP servers behind the kit: the calls that went through it
  per server and tool, the calls that it stopped, and the state of the
  pinned tool descriptions.

This file records the sources that the design rests on, the principles
that the page follows and those it does not, and the layout that follows
from them. A change of the page's structure (a new section, another way of
grouping or marking) starts here.

## What the reader does

The reader is the developer who runs the agent. They open the page:

1. to learn whether something stops or fails the agent now, and what to do
   about it (a budget used up, a provider's error, a refused credential, a
   prompt stopped at the day's threshold or at the plan usage, a tool call
   of Claude Code, Codex or Antigravity CLI stopped by a rule, one that a
   rule could not judge, an MCP tool whose description changed, an MCP
   server that asks for OAuth, an MCP server whose list of tools the kit
   could not read, a full store of pinned descriptions, a response of an MCP
   server that the kit did not pass on, an MCP tool call that the kit
   stopped);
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
| W3C, [Web Content Accessibility Guidelines (WCAG) 2.2](https://www.w3.org/TR/WCAG22/), success criteria 1.3.1 Info and Relationships, 1.4.1 Use of Color, 1.4.3 Contrast (Minimum), 1.4.10 Reflow, 1.4.11 Non-text Contrast, 2.4.7 Focus Visible | Color is never the only mark of what needs action; tables carry their structure in markup; text contrast of 4.5:1; one-dimensional scrolling at 320 CSS pixels; a bar that shows a share has a 3:1 edge |
| WCAG 2.2, success criterion [2.2.2 Pause, Stop, Hide](https://www.w3.org/TR/WCAG22/#pause-stop-hide) (Level A) | Information that updates by itself, starts automatically and is shown next to other content needs a way to pause, stop or hide it, or to set how often it updates. The five-second condition belongs to moving, blinking and scrolling content, not to auto-updating information, so a page that reads its values every 5 seconds needs the control |
| WCAG 2.2, success criterion [2.4.3 Focus Order](https://www.w3.org/TR/WCAG22/#focus-order) | The focus moves in an order that keeps the meaning and the operation of the page: a redraw of the values does not send the focus back to the top |
| WCAG 2.2, success criteria [4.1.3 Status Messages](https://www.w3.org/TR/WCAG22/#status-messages) and [2.4.2 Page Titled](https://www.w3.org/TR/WCAG22/#page-titled) | A status message reaches a screen reader through its role, without taking the focus; the title of the page says what the page is |
| Claude API, [Errors](https://platform.claude.com/docs/en/api/errors) | A spend limit that the organization set is answered with 400; billing with 402; a 429 is a rate limit or the tier's monthly spend cap, and the spend-cap 429 keeps failing until access resumes |
| OpenAI API, [Error codes](https://developers.openai.com/api/docs/guides/error-codes) | A 429 is a rate limit, or a used-up credit balance, a spend limit or a usage limit; retrying does not restore access after the latter |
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

Research on what a reader notices on a screen. These papers were taken
from published summaries of them, and their bibliographic data were
checked against Crossref on 2026-12-09; their full text was not read, so
the page uses only their main findings:

| Paper | Finding used |
|---|---|
| Simons, D. J., & Rensink, R. A. (2005). Change blindness: past, present, and future. *Trends in Cognitive Sciences*, 9(1). [doi:10.1016/j.tics.2004.11.006](https://doi.org/10.1016/j.tics.2004.11.006); Rensink, R. A., O'Regan, J. K., & Clark, J. J. (1997). To see or not to see. *Psychological Science*, 8(5). [doi:10.1111/j.1467-9280.1997.tb00427.x](https://doi.org/10.1111/j.1467-9280.1997.tb00427.x) | A change that happens together with a redraw of the screen, or slowly, is often missed even when it is large; noticing it takes attention. A value rewritten in place does not tell the reader that it changed |
| Bartram, L., Ware, C., & Calvert, T. (2003). Moticons: detection, distraction and task. *International Journal of Human-Computer Studies*, 58(5). [doi:10.1016/S1071-5819(03)00021-1](https://doi.org/10.1016/S1071-5819(03)00021-1) | Motion is noticed at the edge of the field of view far better than color, and it distracts from the reader's main task |
| Bailey, B. P., & Konstan, J. A. (2006). On the need for attention-aware systems. *Computers in Human Behavior*, 22(4). [doi:10.1016/j.chb.2005.12.009](https://doi.org/10.1016/j.chb.2005.12.009) | Interrupting a task makes it take longer and adds errors. The page sits next to the reader's work with an agent |
| Treisman, A., & Gelade, G. (1980). A feature-integration theory of attention. *Cognitive Psychology*, 12(1). [doi:10.1016/0010-0285(80)90005-5](https://doi.org/10.1016/0010-0285(80)90005-5); Haroz, S., & Whitney, D. (2012). How capacity limits of attention influence information visualization effectiveness. *IEEE TVCG*, 18(12). [doi:10.1109/TVCG.2012.233](https://doi.org/10.1109/TVCG.2012.233) | One item that differs by a single feature is found fast; the more items carry the feature, the weaker that guidance. Fewer red words make each one quicker to find |
| Luck, S. J., & Vogel, E. K. (1997). The capacity of visual working memory for features and conjunctions. *Nature*, 390. [doi:10.1038/36846](https://doi.org/10.1038/36846) | About four items are held at once; the figures to see at a glance stay at four or fewer |
| Cleveland, W. S., & McGill, R. (1984). Graphical perception. *JASA*, 79(387). [doi:10.1080/01621459.1984.10478080](https://doi.org/10.1080/01621459.1984.10478080) | Position and length along a common scale are read more accurately than angle and area: a share of a limit is a bar from 0, not a gauge or a ring |
| Vessey, I. (1991). Cognitive fit. *Decision Sciences*, 22(2). [doi:10.1111/j.1540-5915.1991.tb00344.x](https://doi.org/10.1111/j.1540-5915.1991.tb00344.x) | Tables suit looking up exact values; charts suit trends |
| Granka, L. A., Joachims, T., & Gay, G. (2004). Eye-tracking analysis of user behavior in WWW search. *SIGIR 2004*. [doi:10.1145/1008992.1009079](https://doi.org/10.1145/1008992.1009079) | The first items of a list are looked at most: the newest records come first |

Not read: the Grafana dashboards of the monitoring guide, and books whose
text was not at hand. Nothing here rests on them.

## Principles adopted

1. **What needs action comes first, in words, with what to do.** The
   section "Needs attention" stays first and lists, for both tracks, each
   thing that stops or fails the agent (Few, rule 5; the reading task
   above). Each item starts with a state word, then says what happened and,
   on its own line, what to do. "Error:" means that something is stopped
   or broken and stays so until the reader acts (a budget used up, a
   refused credential, a changed MCP tool description, telemetry that was
   not read, a provider's error with a status below 500). A provider's 4xx
   is an error because the providers answer a used-up credit balance or a
   spend limit with 400, 402 or 429 (Claude API and OpenAI API error
   pages), which does not pass when the agent retries, and the kit records
   only the status, so it cannot tell such a 429 from a passing rate limit;
   the item names both causes and where to look. "Warning:" means that it
   may clear by itself (a provider's 5xx or 529, which the agent may
   retry), or that the kit did what it was set to do and the reader checks
   it (a tool call that a rule or the allow-list stopped), or that the kit
   could not do it (a tool call that a rule could not judge, because the kit
   could not read the part of the input that the rule looks at). Errors come
   first; within a state, first the items without a time, which hold now
   (a file that was not loaded, a refused credential), then the others
   newest first. A window of Claude Code's plan at or above the stop
   threshold is an error, with its reset time. A stopped tool call is
   listed only when it is recent (the
   last hour), and the recent stops of one rule and tool in one session
   (with the session's agent)
   (for MCP: of one server, tool and reason) are one item with their count
   and the time of the newest, so that the count of items is a count of
   things to act on and repeated stops do not fill the first screen. When
   the list that `/api/summary` returned is full and all of it is recent,
   the count says "at least". Older stops stay in their own list. The calls
   that a rule could not judge are one item per agent's day, for an hour
   after the last one: the kit keeps no list of them, only their count.
2. **Red only on the word "Error:", never as the only mark.** The word is
   the mark; red is added to it in "Needs attention" and in the line under
   the title, and nowhere else (WCAG 1.4.1; Few, rules 3 to 5). "Warning:"
   is bold in the text color: the two states are told apart by their
   words, and a second state color would be one more colored thing to
   search (Treisman and Gelade; Haroz and Whitney). The figures, the
   tables and the records carry no color: what in them needs action is in
   "Needs attention" already, in words. No red next to green (Few, rule 8):
   there is no green.
3. **Tables to compare sessions and projects; numbers right-aligned in
   tabular figures, units in the headers.** (GOV.UK Table; USWDS.) Each
   table has headers with `scope` (WCAG 1.3.1). A column of times has one
   unit, milliseconds, named in its header ("API time (ms)"), so that equal
   places of the digits line up; a unit in each cell that changes from row
   to row ("900 ms" above "1.4 s") would put a smaller number further left. A table of the subscription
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
   short form with `<details>`, which a keyboard reaches. Each reading
   draws the rows again; a `<details>` that the reader opened stays open,
   and the summary that had the keyboard focus gets it back, so that a
   reading neither closes what the reader opened nor sends the focus to the
   top of the page every 5 seconds (WCAG 2.4.3).
9. **The time of the values under the title, and a control that stops the
   automatic reload.** The line under the title says when the values were
   read and that they are read again every 5 seconds. When no new values
   came for twice that interval (10 seconds), it adds "old: no new values
   since then"; a reading that hangs is given up after 15 seconds and the
   line then says that the proxy does not answer. Under the line, a button
   stops the automatic reload and resumes it (WCAG 2.2.2). While it is
   stopped, the line says so and a second button, "Read now", reads the
   values once. Both are buttons, so a keyboard reaches and presses them,
   and their state is in their words. The choice is kept in the browser's
   local storage for this page, so a reload of the page keeps it; the page
   reads the values once when it opens, also while the reload is stopped.
10. **Changes said in words, not motion.** A changed value is rewritten in
    place, with no flash, no movement and no change of color (Simons and
    Rensink; Bartram, Ware and Calvert; Bailey and Konstan). What the
    reader must notice is said: the count of the items that need attention
    opens the line under the title and the page's title, which a reader on
    another tab sees, and sits in a region with `role="status"` (WCAG
    4.1.3), whose words change only when the count, the state of the
    reload or the proxy's answer changes, so that a screen reader does not
    speak every 5 seconds. When the proxy does not answer, the figures keep
    their color and the line says from when they are.
11. **At most four figures on the page to see at a glance, each with what
    it is compared to.** About four items are held at once (Luck and
    Vogel), and the reader looks at the figures of both tracks on one page,
    so each track shows two: the API key track its tokens against the day
    budget and its requests against how many were forwarded; the telemetry
    its tokens and its estimated cost against the day's thresholds for the
    prompts, for each agent that reported today, since each agent's day
    meets the thresholds apart. With both agents, the telemetry shows four
    figures, each named with its agent; a page with the API key track and
    both agents in use shows six. Each comparison says how far the value
    is from each threshold, or that it is at or past it, which the page
    computes from the summary. A Codex day without a priced turn shows its
    cost as "not reported", and says that the cost thresholds do not apply
    yet. The plan usage of Claude Code is a table of its two windows: the
    used share, where it stands against the thresholds of the prompts, and
    the reset time. The row does not say that a warning was given, because
    the kit warns only when a prompt is submitted. The other counts of the day (the requests that were not
    forwarded by reason, the provider errors of the forwarded requests, the
    prompts with their model requests, API errors and warnings, the tool
    runs, the calls that the rules stopped and, when there are any, those
    whose input the kit could not read whole) follow in one line of text
    under the figures. Antigravity CLI's hook gives counts of tool calls only, with no limit or
    threshold to compare them with, so its day is one line of text and adds
    no figure. A figure that has a limit has a bar from 0 to the
    limit directly under its comparison, in the same block, so that a long
    comparison next to it does not move the bar away from its figure; the
    bar repeats a value that the text gives, so it is hidden from screen
    readers (Cleveland and McGill; WCAG 1.4.11 for its edge). Each "Today"
    heading names the span of the day, which is a day in UTC for the proxy,
    the telemetry, Antigravity CLI's hook and the MCP servers alike, in the
    reader's time zone; the MCP headings name the same span.
12. **Records newest first, ten at most.** The tool calls that the rules or
    the kit stopped are listed newest first, and the page shows the ten
    newest (Granka, Joachims and Gay). `/api/summary` returns at most the 20
    newest records of each list (the telemetry and the hook of Antigravity
    CLI keep more, the MCP relay keeps a ring of 20), so the number it
    returned is not how many calls were stopped; the counts of the day say
    that. When the page leaves records out, a line says how many of the
    records that `/api/summary` returned are listed, that it returns the 20
    newest at most, and that older stopped calls are not in it.
13. **An empty cell says why in words.** A cell with no value says "none",
    "not reported" or "not recorded" instead of a dash, which a screen
    reader may skip and a program may read as zero. The first cell of each
    row is a row header (`th scope="row"`, WCAG 1.3.1).
14. **The same values as JSON.** The notes end with a link to
    `/api/summary`, which has every value of the page and the 20 newest
    records of each list of stopped tool calls, of which the page lists 10,
    for a program or an agent that reads them.
15. **On a narrow screen, the values of every list start at one edge.**
    The lists of names and values that replace the tables below 1280px
    give their names one width (11.5rem, 9.5rem below 560px, where the
    longest names, "First token avg (ms)" and "First token max (ms)", still
    fit on one line), so the values of the server list, the tool lists and
    the session lists start at the same place. A count and its unit ("claude-test ×20", "529 ×1")
    do not break apart.

The page also keeps the principles at the top of `style.css`, which the
sources above do not contradict: two text sizes (the page title with the
figures of "Today", and the rest), system fonts, no frame around a part,
the reading order from the order of the sections and the space between
them, and red only on the word "Error:".

### What these principles changed on the page

| Principle | Before | Now |
|---|---|---|
| 9 (WCAG 2.2.2) | The page read its values every 5 seconds with no way to stop it | A button stops and resumes the reload, "Read now" reads once, and the choice survives a reload of the page |
| 9 | The time of the values followed a sentence about the page | The time opens the line under the title, and the line says "old" after 10 seconds without new values |
| 10 | Nothing said how many items need attention; the figures turned grey when the proxy did not answer | The count opens the line under the title, the page's title and a status region; the figures keep their color, and the line says from when they are |
| 1, 2 | An item of "Needs attention" was one sentence without a state word; red marked words in the day's line, the tables, the counts of stopped calls and the records | Each item starts with "Error:" (red) or "Warning:" (bold), with what to do on its own line; errors first, then the newest; no other red |
| 1 | A provider's 401 or 403 was marked, its other statuses were not told apart; each stopped tool call of the last hour was its own item | A provider's status below 500 is an error, with advice that names spend limits and billing; a 5xx is a warning. Recent stops of one rule and tool (or server, tool and reason) are one item with their count |
| 3 | The time columns gave each cell its own unit ("900 ms", "1.4 s", "1 min 24 s") | One unit per column, milliseconds, named in the header |
| 8 | Each reading closed an opened session id and sent the keyboard focus to the top of the page | An opened `<details>` stays open and the focused summary keeps the focus |
| 11 | "Today" was one or two sentences full of figures | Two figures per track, four on the page, each with what it is compared to and a bar from 0 to a limit under its comparison; the other counts of the day in one line under them; each "Today" names the span of its day |
| 12 | The stopped tool calls of the telemetry were listed as the API gave them, up to 20 | The ten newest of each list, with a line that says how many of the records that `/api/summary` returned are listed and that it returns the 20 newest at most |
| 13 | Empty cells held "-"; the first cell of a row was a data cell | Empty cells say "none", "not reported" or "not recorded"; the first cell is a row header |
| 14 | The page did not say where its values are as JSON | The notes link to `/api/summary` |
| 15 | On a narrow screen, each list sized its names to its own longest name, so the values started at a different place in each list | One width for the names of every list; the values start at one edge |
| 1 (reading order) | On a narrow screen, the one-line list of sessions came before today's figures | Today's figures come first, then the sessions |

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
- **Tables of six columns at most.** The tables appear from 1280px only,
  where the columns of a session fit on one line, and the reader compares
  sessions row by row; splitting a session over two tables would make the
  reader match the rows of two tables. Below 1280px the lists of names and
  values take their place.
- **On a narrow screen, each name above its value.** It would also put the
  values on one edge, but it doubles the height of each block; with one
  width for the names, a session's figures stay within about one screen at
  402px.
- **A link to the start page from the title.** The dashboard is the only
  page that the kit serves, so there is no other page to go back to.

## Layout

In order, each section shown only when it has something to show:

1. Title; the line under it: how many items need attention, when the
   values were read and how often they are read again (or that the
   automatic reload is stopped); the buttons that stop and resume the
   reload and read once; what the page shows.
2. Needs attention (both tracks).
3. **Requests through the proxy (API key track)**: today, with the span
   of the day (tokens against the day budget, and requests against how
   many were forwarded; under them, the requests that were not forwarded
   by reason and the provider errors), then the sessions; on a narrow
   screen, one line per session, then the figures of each.
4. **Reported by the agents (telemetry and hooks)**:
   - today, with the span of the day: for each agent that reported today
     (Claude Code, Codex), tokens and estimated cost against the day's
     thresholds for the prompts; under them, one line per agent with the
     prompts and their model requests and API errors, and the tool runs
     with the calls that the rules stopped and, when there are any, those
     whose input the kit could not read whole;
   - plan usage of Claude Code, when the status line option sends it: each
     window with its used share, where it stands against the thresholds,
     and its reset time;
   - projects: sessions, requests, tokens and estimated cost per project;
   - sessions of both agents: agent, project, models, requests, tokens,
     estimated cost, API
     time and first-token time (average and longest) in milliseconds, tools run, tool calls
     stopped, last event; each row opens to its tools (count, total time,
     failures, refusals);
   - tool calls stopped by the rules, the ten newest: when, session and
     its agent, tool, rule, reason;
   - the rules in force, with where each comes from.
5. **Reported by Antigravity CLI (hooks)**:
   - today, with the span of the day: one line, the tool calls, the calls
     that the rules stopped and, when there are any, those whose input the
     kit could not read whole. It has no figure: the hook gives no
     tokens or cost and the day has no limit or threshold for its calls to
     be compared with, and the page keeps four figures (principle 11). Why
     the section has no tokens is in "About the figures";
   - sessions: the short id with the project under it, tool calls, calls
     stopped by a rule, the tools (each with its calls and stopped calls,
     opening from the row; "none" when the hook reported none) and the
     last call; most tool calls first. On a narrow screen, one list of
     names and values per session, as the other sessions;
   - tool calls stopped by the rules, the ten newest: when, session, tool,
     rule, and the reason that the agent got, as Claude Code's list; the
     recent stops are in "Needs attention" as warnings;
   - the rules in force, each with its summary. Not every rule checks both
     agents: `mcp-allow-list` and `no-write-outside-project` do not know
     the tool names of Antigravity CLI, and a rule of the rules directory decides for
     itself; the summary of a built-in rule names the agents it checks.
   It has its own tables and does not share those of Claude Code: the
   counts come from a hook, not from telemetry, and the two agents name
   their tools differently.
6. **MCP servers behind the kit**:
   - servers: where each relays to (the scheme and host of its URL only,
     since a path or a query may hold a key), the allowed tools, the state
     of the pins (how many, which changed, how many tools are not pinned
     for their name, a list that could not be read, OAuth), and today's requests, calls, stopped calls and errors, with
     the span of the day in the heading;
   - tool calls of the day per server and tool: calls, stopped calls with
     their reasons, errors, total and longest time in milliseconds, last
     call;
   - tool calls stopped by the kit, the ten newest: when, server, tool,
     and the reason that the agent got, after the words "stopped" and the
     kind of stop.
7. About the figures: what the figures are, what the kit does not keep,
   and the link to the same values as JSON.

A section of a track that has no data is hidden; when no source has
data, one paragraph says how to set up each. The section of the MCP
servers is shown when a server is registered. It uses the same kinds of
display as the others (tables that reflow on a narrow screen, the reasons
in words), so it adds no principle to those above.
