// Reads /api/summary of this proxy every 5 seconds, unless the reader
// stops it, and fills the page. It talks to no other host.
"use strict";

const INTERVAL = 5000;
// The values are old when no new values came for twice the interval.
const OLD_AFTER = 2 * INTERVAL;
// The records of each list of stopped tool calls that the page shows, and
// how many of the newest records /api/summary returns per list (RECENT_DENIALS
// of proxy/hooks.rb, RECENT_STOPS of proxy/mcp.rb). Older records are not in
// /api/summary.
const RECORDS = 10;
const KEPT = 20;
const RELOAD_KEY = "ngx-mruby-agent-kit.reload";

const num = new Intl.NumberFormat("en-US");
const clock = new Intl.DateTimeFormat(undefined, {
  month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", hourCycle: "h23", timeZoneName: "short",
});
const clockSeconds = new Intl.DateTimeFormat(undefined, {
  month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23",
  timeZoneName: "short",
});

function n(x) { return num.format(x || 0); }
function count(x, one, many) { return `${n(x)} ${x === 1 ? one : many}`; }
function when(seconds) { return seconds ? clock.format(new Date(seconds * 1000)) : "not recorded"; }

// The short form of a session id: the first 8 characters of a UUID, or the
// whole id of a fallback group.
function shortId(id) { return /^[0-9a-f]{8}-/i.test(id) ? id.slice(0, 8) : id; }

function el(tag, text, className) {
  const e = document.createElement(tag);
  if (text !== undefined) e.textContent = text;
  if (className) e.className = className;
  return e;
}

// An element of text pieces joined by sep.
function pieces(tag, list, sep) {
  const e = el(tag, list.join(sep));
  return e;
}

// The page is drawn again at each reading. A <details> that the reader
// opened stays open, and the one whose summary has the keyboard focus gets
// it back, so that a reading neither closes what the reader opened nor
// sends the focus back to the top of the page. Each <details> has a key:
// the list it is in and the session it belongs to.
const openKeys = new Set();
let disclosures = new Map();

function disclosure(key, summary, ...body) {
  const d = el("details");
  d.dataset.key = key;
  d.open = openKeys.has(key);
  d.addEventListener("toggle", () => { if (d.open) openKeys.add(key); else openKeys.delete(key); });
  d.append(summary, ...body);
  disclosures.set(key, d);
  return d;
}

// The key of the <details> whose summary has the focus, or null.
function focusedKey() {
  const a = document.activeElement;
  return a && a.tagName === "SUMMARY" && a.parentNode && a.parentNode.dataset ? a.parentNode.dataset.key || null : null;
}

function restoreFocus(key) {
  const d = key && disclosures.get(key);
  if (d && d.firstChild && document.activeElement !== d.firstChild) d.firstChild.focus();
}

// The short id, which opens to the full id.
function idDisclosure(id, place) {
  if (shortId(id) === id) return el("span", id, "id");
  return disclosure(`${place}:${id}`, el("summary", shortId(id), "id"), el("span", id, "id"));
}

// A row header: the first cell of a row names the row.
function rowHead(...children) {
  const th = el("th");
  th.scope = "row";
  th.append(...children);
  return th;
}

// A list of names and values, for a narrow screen.
function figures(pairs) {
  const dl = el("dl", undefined, "figures");
  for (const [k, v] of pairs) dl.append(el("dt", k), typeof v === "string" ? el("dd", v) : v);
  return dl;
}

function sourceText(s) {
  return s.forwarded ? `${s.provider}, ${s.model || "model not reported"}` : `${s.provider}, no request reached the provider`;
}

const STATUS_WORDS = { 400: "bad request", 401: "key refused", 403: "not allowed", 404: "not found",
  429: "rate limit", 500: "server error", 502: "bad gateway", 503: "unavailable", 504: "timeout", 529: "overloaded" };

function statusList(s) {
  return Object.keys(s.errors_by_status || {}).sort().map((k) => `${k}\u00a0×${s.errors_by_status[k]}`).join(", ");
}

function statusWords(s) {
  return Object.keys(s.errors_by_status || {}).sort()
    .map((k) => `${k}${STATUS_WORDS[k] ? ` (${STATUS_WORDS[k]})` : ""}\u00a0×${s.errors_by_status[k]}`).join(", ");
}

// A status below 500 may not clear by itself: besides a refused key (401,
// 403), the providers answer a used-up credit balance or a spend limit with
// 400, 402 or 429, which the kit cannot tell from a passing rate limit,
// because it records the status only. Only 5xx (and 529, overloaded) may
// clear when the agent retries.
function needsAction(s) { return Object.keys(s.errors_by_status || {}).some((c) => Number(c) < 500); }

// What the agent or the user can do about the statuses that the provider sent.
function upstreamAdvice(s) {
  const codes = Object.keys(s.errors_by_status || {}).map(Number);
  if (codes.some((c) => c === 401 || c === 403)) return "Check the API key in the agent's environment.";
  if (codes.some((c) => c === 400 || c === 402 || c === 429)) {
    return "A 429 is a rate limit, which passes, or a spend limit or used-up credits, which do not; a 400 or 402 may " +
      "also be a spend limit or billing. The agent shows the provider's message. If the errors go on, check the key's " +
      "usage, limits and billing in the provider's console; retrying does not restore a spent limit.";
  }
  if (codes.every((c) => c >= 500)) return "The agent may retry; if the errors go on, check the provider's status page.";
  return "The agent shows the provider's message.";
}

// The requests that the proxy refused for their credential, by what they
// carried: the user does something different about each.
const CREDENTIAL_REFUSALS = [
  ["refused_sign_in", "a subscription sign-in"],
  ["refused_no_key", "no API key"],
  ["refused_other_credential", "a credential that the proxy does not forward"],
];

function refusedText(x, carried) { return `${count(x, "request", "requests")} refused for carrying ${carried}`; }
function stoppedText(x) { return `${count(x, "request", "requests")} stopped by a budget`; }

// The credential refusals of a session or of the day, one piece per reason.
function refusedParts(s) {
  return CREDENTIAL_REFUSALS.filter(([f]) => s[f]).map(([f, carried]) => refusedText(s[f], carried));
}

// What happened and what to do next, for each reason of a refusal, by the
// provider of the session's path.
const REFUSAL_ADVICE = {
  anthropic: {
    refused_sign_in: "The proxy never relays a sign-in. To send this agent's requests through the proxy, set " +
      "ANTHROPIC_API_KEY (billed per token), approve the key when Claude Code asks (or turn on \"Use custom API key\" " +
      "in /config), then start a new session. To use the subscription instead, run /ngx-mruby-agent-kit:undo.",
    refused_no_key: "Set ANTHROPIC_API_KEY (billed per token), then start a new session.",
    refused_other_credential: "The proxy forwards only an Anthropic API key, not an Admin API key, another " +
      "provider's key or two different keys. Put an API key from the Claude Console in ANTHROPIC_API_KEY, then " +
      "start a new session.",
  },
  openai: {
    refused_sign_in: "The proxy never relays a sign-in. Set OPENAI_API_KEY (billed per token) and start Codex with " +
      "--profile agent-kit, whose provider sends that key; a provider with requires_openai_auth = true sends the " +
      "sign-in instead.",
    refused_no_key: "Set OPENAI_API_KEY (billed per token) and start Codex with --profile agent-kit.",
    refused_other_credential: "The proxy forwards only an OpenAI API key, not an Admin API key or another " +
      "provider's key. Put an OpenAI API key in OPENAI_API_KEY and start Codex with --profile agent-kit.",
  },
  gemini: {
    refused_sign_in: "The proxy never relays a sign-in or another bearer token. To send Antigravity CLI's requests " +
      "through the proxy, set \"modelProvider\": \"gemini\" in its settings (its setup skill writes it) and " +
      "GEMINI_API_KEY (billed per token); to use the Google sign-in instead, unset GOOGLE_GEMINI_BASE_URL.",
    refused_no_key: "Set GEMINI_API_KEY (billed per token) in the shell that starts Antigravity CLI, with " +
      "\"modelProvider\": \"gemini\" in its settings.",
    refused_other_credential: "The proxy forwards only a Gemini API key in the X-Goog-Api-Key header, with no " +
      "other credential: not a key in the URL's query, a second credential header or another provider's key. " +
      "Antigravity CLI sends GEMINI_API_KEY in that header.",
  },
};

function requestsParts(s) {
  const list = [`${n(s.requests)}: ${n(s.forwarded)} forwarded`];
  if (s.refused_budget) list.push(stoppedText(s.refused_budget));
  list.push(...refusedParts(s));
  if (s.refused_request) list.push(`${n(s.refused_request)} refused as not supported`);
  return list;
}

function budgetParts(s, limit) {
  if (!limit) return ["not set"];
  if (s.stopped_by === "session") return [`stopped ${when(s.stopped_at)}`, `limit ${n(limit)}`];
  return [`${n(Math.max(limit - s.budget_used, 0))} left of ${n(limit)}`];
}

function errorParts(s) {
  if (!s.upstream_errors) return ["none"];
  return [statusList(s), `last ${when(s.error_at)}`];
}

// What to do about a session that its budget stopped. A row without a
// session id (<provider>-without-session) counts every request of the
// provider that names no session: every request of Antigravity CLI to the
// Gemini API, since that API has no session header. A new session of the
// agent counts there too, so starting one does not help.
function sessionBudgetAdvice(s) {
  const raise = "raise AGENT_KIT_BUDGET_SESSION_TOKENS in kit.env and run agent-kit-start";
  if (!/-without-session$/.test(s.id)) return `Start a new session, or ${raise}.`;
  const who = s.provider === "gemini" ? "every request of Antigravity CLI to the Gemini API, from all its sessions"
    : `every request to ${s.provider} that names no session`;
  return `This row counts ${who}, so a new session counts here too and stays stopped. To go on, ${raise}, ` +
    "or clear the counters with agent-kit-status --reset.";
}

// --- Needs attention ---
//
// The recent stopped calls of a list, grouped by what the reader would act
// on (key(c)): one group per key, with how many calls and the newest. When
// the list that /api/summary returned is full and all of it is recent, older
// stops may be missing from it, so the count is "at least".
function recentGroups(list, key) {
  const hourAgo = Date.now() / 1000 - 3600;
  const recent = list.filter((c) => c.at >= hourAgo);
  const atLeast = list.length >= KEPT && recent.length === list.length;
  const groups = new Map();
  for (const c of newest(recent)) {
    const k = key(c);
    const g = groups.get(k);
    if (g) g.n += 1; else groups.set(k, { c, n: 1 });
  }
  return [...groups.values()].map((g) => ({ ...g, atLeast }));
}

function callsText(g) {
  if (g.n === 1 && !g.atLeast) return `a call of the tool ${g.c.tool} at ${when(g.c.at)}`;
  return `${g.atLeast ? "at least " : ""}${n(g.n)} calls of the tool ${g.c.tool} in the last hour, the last at ${when(g.c.at)}`;
}

//
// An item is { level, at, session, what, todo }. "error": something is
// stopped or broken, and stays so until the user acts. "warning": it may
// clear by itself, or the kit did what it was set to do and the user checks
// it. Errors come first; within a level, the states without a time (they
// hold now) and then the newest first.

function item(level, what, todo, at, session) { return { level, what, todo, at: at || null, session: session || null }; }

function attention(summary, sessions) {
  const items = [];
  const b = summary.budgets;
  if (b.day_tokens && b.day_used >= b.day_tokens) {
    items.push(item("error", `The day budget stopped every session: ${n(b.day_used)} of ${n(b.day_tokens)} tokens used.`,
      `It starts again at ${when(b.day_resets_at)}; to go on now, raise AGENT_KIT_BUDGET_DAY_TOKENS in kit.env and run agent-kit-start.`));
  }
  for (const s of sessions) {
    if (s.stopped_by === "session") {
      items.push(item("error", `was stopped by its session budget at ${when(s.stopped_at)}: ${n(s.budget_used)} tokens used of ` +
        `${n(b.session_tokens)}; ${stoppedText(s.refused_budget)} since.`, sessionBudgetAdvice(s), s.stopped_at, s));
    }
    if (s.upstream_errors) {
      items.push(item(needsAction(s) ? "error" : "warning",
        `got errors from ${s.provider}: ${statusWords(s)}, the last at ${when(s.error_at)}.`, upstreamAdvice(s), s.error_at, s));
    }
    for (const [f, carried] of CREDENTIAL_REFUSALS) {
      if (!s[f]) continue;
      const advice = (REFUSAL_ADVICE[s.provider] || REFUSAL_ADVICE.anthropic)[f];
      items.push(item("error", `had ${refusedText(s[f], carried)}.`, advice, null, s));
    }
  }
  return items;
}

function sortAttention(items) {
  const rank = (i) => (i.level === "error" ? 0 : 1);
  const timed = (i) => (i.at === null ? 0 : 1);
  return items.map((x, i) => [x, i]).sort(([a, i], [b, j]) => rank(a) - rank(b) || timed(a) - timed(b)
    || (b.at || 0) - (a.at || 0) || i - j).map(([x]) => x);
}

const LEVEL_WORDS = { error: "Error:", warning: "Warning:" };

function renderAttention(items) {
  const list = document.getElementById("attention-list");
  list.replaceChildren();
  for (const x of items) {
    const li = el("li");
    const what = el("p", undefined, "what");
    what.append(el("strong", LEVEL_WORDS[x.level], `state ${x.level}`), " ");
    const s = x.session;
    if (s && s.provider) what.append("Session ", el("span", shortId(s.id), "id"), ` (${sourceText(s)}) `, x.what);
    else if (s && s.agent) what.append("Session ", el("span", shortId(s.id), "id"), ` (${agentName(s)}): `, x.what);
    else if (s) what.append("Session ", el("span", shortId(s.id), "id"), ": ", x.what);
    else what.append(x.what);
    li.append(what, el("p", x.todo, "todo"));
    list.appendChild(li);
  }
  document.getElementById("attention").hidden = items.length === 0;
}

// --- Today: at most four figures on the page, each with what it is compared to ---
//
// Each track shows two figures that have a limit or a threshold (its tokens,
// and its requests or its estimated cost); the other counts of the day follow
// in one line of text under them.

// The span of the day that the counts of every track cover: the proxy, the
// telemetry and the MCP servers all count a day in UTC.
function dayRange(b) { return `${when(b.day_starts_at)} to ${when(b.day_resets_at)}`; }

// One figure: its value, what it counts, and what it is compared to, with a
// bar from 0 to a limit when there is one, directly under that comparison.
// The bar repeats a value that the text gives, so screen readers skip it.
function figure(value, name, against, used, limit) {
  const li = el("li", undefined, "figure");
  const cmp = el("span", undefined, "figure-against");
  cmp.appendChild(el("span", against));
  if (limit) {
    const bar = el("span", undefined, "bar");
    bar.setAttribute("aria-hidden", "true");
    const fill = el("span");
    fill.style.width = `${Math.min(used / limit, 1) * 100}%`;
    bar.appendChild(fill);
    cmp.appendChild(bar);
  }
  li.append(el("span", value, "figure-value"), el("span", name, "figure-name"), cmp);
  return li;
}

function renderDay(summary) {
  const d = summary.day;
  const b = summary.budgets;
  document.getElementById("today-h").textContent = `Today, ${dayRange(b)}`;
  const budget = b.day_tokens ? `${n(Math.max(b.day_tokens - b.day_used, 0))} left of the day budget of ${n(b.day_tokens)}`
    : "No day budget is set.";
  document.getElementById("day").replaceChildren(
    figure(n(d.total_tokens), "tokens", budget, b.day_used, b.day_tokens),
    figure(n(d.requests), d.requests === 1 ? "request" : "requests",
      `${n(d.forwarded)} forwarded, ${n(Math.max(d.requests - d.forwarded, 0))} not forwarded`),
  );
  const line = [];
  const refused = [];
  if (d.refused_budget) refused.push(stoppedText(d.refused_budget));
  refused.push(...refusedParts(d));
  if (d.refused_request) refused.push(`${n(d.refused_request)} refused as not supported`);
  if (refused.length) line.push(`Not forwarded: ${refused.join(", ")}.`);
  line.push(d.upstream_errors ? `Answered with an error by the providers: ${n(d.upstream_errors)} of the ${n(d.forwarded)} ` +
    "forwarded requests." : `No error from the providers, of the ${n(d.forwarded)} forwarded requests.`);
  document.getElementById("day-more").textContent = line.join(" ");
}

function renderTable(sessions, limit) {
  const rows = document.getElementById("rows");
  rows.replaceChildren();
  for (const s of sessions) {
    const tr = el("tr");
    tr.append(
      rowHead(idDisclosure(s.id, "rows"), el("div", sourceText(s), "muted")), el("td", n(s.total_tokens), "num"),
      el("td", n(s.input_tokens), "num"), el("td", n(s.output_tokens), "num"),
      el("td", n(s.cache_read_tokens), "num"), el("td", n(s.cache_write_tokens), "num"),
      pieces("td", budgetParts(s, limit), ", "), pieces("td", requestsParts(s), ", "), pieces("td", errorParts(s), ", "),
      el("td", when(s.last)),
    );
    rows.appendChild(tr);
  }
}

// Narrow screens: one line per session first, then the counters of each.
function renderCards(sessions, limit) {
  const brief = document.getElementById("brief-list");
  const cards = document.getElementById("cards");
  brief.replaceChildren();
  cards.replaceChildren();
  for (const s of sessions) {
    const line = [`${n(s.total_tokens)} tokens`];
    if (limit) line.push(s.stopped_by === "session" ? `budget: stopped ${when(s.stopped_at)}`
      : `budget ${n(Math.max(limit - s.budget_used, 0))} left`);
    line.push(...refusedParts(s));
    if (s.upstream_errors) line.push(`errors ${statusList(s)}`);
    const item = el("li");
    const head = el("p");
    head.append(el("span", shortId(s.id), "id"), el("span", ` · ${sourceText(s)}`, "muted"));
    item.append(head, pieces("p", line, " · "));
    brief.appendChild(item);

    const li = el("li");
    li.append(idDisclosure(s.id, "cards"), el("p", sourceText(s), "muted"));
    li.appendChild(figures([["Tokens", n(s.total_tokens)], ["Input", n(s.input_tokens)], ["Output", n(s.output_tokens)],
      ["Cache read", n(s.cache_read_tokens)], ["Cache write", n(s.cache_write_tokens)],
      ["Requests", requestsParts(s).join(", ")], ["Session budget", budgetParts(s, limit).join(", ")],
      ["Provider errors", errorParts(s).join(", ")], ["Last request", when(s.last)]]));
    cards.appendChild(li);
  }
}

// --- What the agents report to the kit (the subscription track) ---

const AGENTS = { "claude-code": "Claude Code", codex: "Codex" };
function agentName(x) { return AGENTS[x.agent] || AGENTS["claude-code"]; }

const usd = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD", minimumFractionDigits: 3,
  maximumFractionDigits: 3 });
// An estimated cost in millionths of a US dollar.
function cost(micros) { return usd.format((micros || 0) / 1e6); }
// A duration in milliseconds.
function ms(x) {
  x = x || 0;
  if (x < 1000) return `${n(x)} ms`;
  if (x < 60000) return `${(x / 1000).toFixed(1)} s`;
  return `${Math.floor(x / 60000)} min ${Math.round((x % 60000) / 1000)} s`;
}

// The project of a session: the working directory that its hooks
// reported, or the repository name of its telemetry.
function project(s) { return s.project || (s.repo ? `repository ${s.repo}` : "not reported"); }

// The estimated cost of a session: the figure, and what it covers. Codex
// sends the cost of a turn only when it knows it: a Codex session says how
// many priced turns its figure covers, or that it has none.
function costParts(s) {
  if (s.agent !== "codex") return [cost(s.cost_micros), null];
  return s.cost_turns ? [cost(s.cost_micros), `for ${count(s.cost_turns, "priced turn", "priced turns")}`] : ["not reported", null];
}

// The estimated cost of a project: the sum of its sessions, and what the
// sum covers or leaves out. A project of Codex sessions without a priced
// turn has no cost to show, not $0.
function projectCostParts(g) {
  if (!g.priced) return ["not reported", null];
  const notes = [];
  if (g.codexTurns) notes.push(`with ${count(g.codexTurns, "priced turn", "priced turns")} of Codex`);
  if (g.codexUnpriced) notes.push(`without ${count(g.codexUnpriced, "Codex session", "Codex sessions")} not reported`);
  return [cost(g.cost), notes.length ? notes.join("; ") : null];
}

// A cost with what it covers under it, in words that wrap: a cell of a
// table (right-aligned, as numbers are) or the value of a narrow list.
function costCell(tag, [value, note]) {
  const e = el(tag, value, tag === "td" ? "num" : undefined);
  if (note) e.append(el("div", note, "muted cost-note"));
  return e;
}

function modelsText(s) {
  const names = Object.keys(s.models || {}).sort((a, b) => s.models[b] - s.models[a]);
  return names.length ? names.map((m) => `${m}\u00a0×${s.models[m]}`).join(", ") : "not reported";
}

// The API time of a session, and the requests that it covers. Codex logs
// no duration of a model call over the Responses WebSocket, so a session
// that used only the WebSocket has none, and one that also sent requests
// over HTTP has the time of those only (api_timed counts the requests
// whose time is in api_ms).
function apiTimeParts(s) {
  if (!s.api_timed) return ["not reported", null];
  return [n(s.api_ms), s.api_timed < s.requests ? `for ${n(s.api_timed)} of ${count(s.requests, "request", "requests")}` : null];
}

// The first token times of a session, in milliseconds as the column says.
function ttftText(s) { return s.ttft_n ? `${n(Math.round(s.ttft_ms_sum / s.ttft_n))} / ${n(s.ttft_max)}` : "not reported"; }

// What rejected a tool call, by the source of Claude Code's tool_decision
// event (its monitoring page, "Tool decision event").
const REJECTED_BY = [
  ["rej_user_reject", "refused by you at a prompt"],
  ["rej_user_abort", "left at a prompt without an answer"],
  ["rej_config", "refused by Claude Code's settings or permission mode"],
  ["rej_other_hook", "refused by another hook"],
  ["rej_other", "refused for another reason"],
];

// The tools of a session, most runs first: one line each.
function toolLines(s) {
  const ul = el("ul", undefined, "tools");
  for (const t of s.tools_by_name || []) {
    const line = [`${t.name}: ${count(t.n, "run", "runs")}, ${ms(t.ms)}`];
    if (t.fail) line.push(`${n(t.fail)} failed`);
    // Rejections by their source in Claude Code's telemetry. A call that a
    // rule of the kit stopped is counted once, as stopped by a rule; the
    // summary leaves it out of rej_other_hook.
    if (t.denied) line.push(`${n(t.denied)} stopped by a rule of the kit`);
    for (const [f, words] of REJECTED_BY) if (t[f]) line.push(`${n(t[f])} ${words}`);
    ul.appendChild(pieces("li", line, ", "));
  }
  return ul;
}

function toolsCell(s) {
  const td = el("td");
  if (!(s.tools_by_name || []).length) { td.textContent = "none"; return td; }
  const head = [`${count(s.tools, "run", "runs")}, ${ms(s.tool_ms)}`];
  if (s.denied) head.push(`${n(s.denied)} stopped`);
  td.appendChild(disclosure(`tools:${s.id}`, pieces("summary", head, ", "), toolLines(s)));
  return td;
}

function telAttention(t, b) {
  const items = [];
  const fixes = {
    refused_protobuf: ["arrived as protobuf and was not read", "For Claude Code, set " +
      "OTEL_EXPORTER_OTLP_LOGS_PROTOCOL=http/json in ~/.claude/settings.json; for Codex, protocol = \"json\" in the " +
      "exporter of [otel] in config.toml (the setup-subscription skills write them). Then start a new session."],
    refused_compressed: ["arrived compressed and was not read", "Export without compression, then start a new session."],
    refused_invalid: ["was not an OTLP/HTTP JSON export of logs and was not read", "Check the OTEL_* variables of " +
      "Claude Code, or [otel] of Codex's config.toml."],
  };
  for (const [k, [text, todo]] of Object.entries(fixes)) {
    const r = (t.refused || {})[k];
    if (r) items.push(item("error", `An agent's telemetry ${text} (${count(r.count, "time", "times")}, the last at ${when(r.at)}).`, todo, r.at));
  }
  for (const e of t.rule_load_errors || []) {
    items.push(item("error", `A rule file or setting was not loaded: ${e}.`, "Fix it, then run agent-kit-start."));
  }
  if (!t.hook_endpoint && t.sessions.length) {
    items.push(item("error", "The hook endpoint is off: kit.env has no AGENT_KIT_HOOK_TOKEN, so no rule or threshold applies.",
      "Run agent-kit-start, which adds it, then the setup-subscription skill."));
  }
  for (const [day, who] of [[t.day, "Claude Code"], [t.codex_day, "Codex"]]) {
    if (!day || !day.prompts_stopped) continue;
    items.push(item("error", `The day's stop threshold stopped ${count(day.prompts_stopped, "prompt", "prompts")} of ` +
      `${who} today.`, `It starts again at ${when(b.day_resets_at)}; to go on now, ` +
      "raise or clear AGENT_KIT_DAY_STOP_TOKENS or AGENT_KIT_DAY_STOP_COST_USD in kit.env and run agent-kit-start."));
  }
  const planStop = (t.thresholds || {}).plan_stop_percent;
  for (const w of t.plan_usage || []) {
    if (!planStop || w.used_percentage < planStop) continue;
    items.push(item("error", `The ${windowName(w)} of Claude Code's plan is ${pct(w.used_percentage)} used, at or above ` +
      `the stop threshold of ${planStop}%, so the kit stops each prompt of Claude Code until the window resets at ` +
      `${when(w.resets_at)}.`, "To go on now, raise or clear AGENT_KIT_PLAN_STOP_PERCENT in kit.env and run agent-kit-start."));
  }
  items.push(...unjudgedItems([[t.day, "Claude Code"], [t.codex_day, "Codex"]]));
  for (const g of recentGroups(t.stopped_calls || [], (c) => `${c.session}\n${c.rule}\n${c.tool}`)) {
    const who = agentName(g.c);
    items.push(item("warning", `the rule ${g.c.rule} stopped ${callsText(g)}.`,
      `${who} was told the reason; if the call was right, change the rule or make the change yourself.`, g.c.at,
      { id: g.c.session, agent: g.c.agent || "claude-code" }));
  }
  return items;
}

// The tool calls that a rule could not judge, because the kit could not
// read the part of their input that the rule looks at (JSON can hold values
// that it cannot read): one item for each agent's day, while the last one is
// recent.
function unjudgedItems(days) {
  const hourAgo = Date.now() / 1000 - 3600;
  return days.filter(([d]) => d && d.input_unjudged && d.input_unjudged_at >= hourAgo).map(([d, who]) =>
    item("warning", `The rules could not judge ${count(d.input_unjudged, "tool call", "tool calls")} of ${who} today, the last ` +
      `at ${when(d.input_unjudged_at)}: the kit could not read the part of the input that a rule looks at.`,
    "Check what the agent ran. Such a call goes on under the agent's own permissions, or stops if you chose at setup to " +
      "stop calls when the kit does not answer.", d.input_unjudged_at));
}

// The calls of a day whose input the kit could not read whole, as a
// sentence, or nothing.
function unreadText(d) {
  return d.input_unread ? ` The kit could not read the whole input of ${count(d.input_unread, "tool call", "tool calls")}.` : "";
}

// A value of an agent's day against a warning and a stop threshold: how far
// it is from each, which the page computes from the summary.
function againstText(value, warn, stop, show) {
  const list = [];
  if (stop) list.push(value >= stop ? `at or past the stop at ${show(stop)}` : `${show(stop - value)} left before the stop at ${show(stop)}`);
  if (warn) list.push(value >= warn ? `at or past the warning at ${show(warn)}` : `${show(warn - value)} below the warning at ${show(warn)}`);
  return list.length ? list.join("; ") : "No threshold of the day is set.";
}

// The agents that reported something today: Claude Code, also when nothing
// is reported (the track is set up), and Codex when it reported.
function telDays(t) {
  const used = (d) => d && (d.prompts || d.requests || d.responses || d.tools || d.denied);
  const list = [];
  if (used(t.day) || !used(t.codex_day)) list.push(["Claude Code", t.day, false]);
  if (used(t.codex_day)) list.push(["Codex", t.codex_day, true]);
  return list;
}

function renderTelDay(t, b) {
  const th = t.thresholds;
  const days = telDays(t);
  const both = days.length > 1;
  document.getElementById("tel-today-h").textContent = `Today, ${dayRange(b)}`;
  const shown = [];
  for (const [who, d, codex] of days) {
    const of = both || codex ? ` of ${who}` : "";
    shown.push(figure(n(d.total_tokens), `tokens${of}`, againstText(d.total_tokens, th.warn_tokens, th.stop_tokens, n),
      d.total_tokens, th.stop_tokens));
    // The cost that the thresholds compare: Claude Code's at list price,
    // Codex's for the turns that it priced.
    if (codex && !d.cost_turns) {
      shown.push(figure("not reported", `estimated cost${of}`, th.warn_cost_micros || th.stop_cost_micros
        ? "Codex reported no cost of a turn today, so the cost thresholds do not apply yet." : "No threshold of the day is set."));
    } else {
      const v = d.threshold_cost_micros !== undefined ? d.threshold_cost_micros : d.cost_micros;
      shown.push(figure(cost(v), codex ? `estimated${of}, for ${count(d.cost_turns, "priced turn", "priced turns")}`
        : `estimated at list price${of}`, againstText(v, th.warn_cost_micros, th.stop_cost_micros, cost), v, th.stop_cost_micros));
    }
  }
  document.getElementById("tel-day").replaceChildren(...shown);
  const lines = [];
  for (const [who, d] of days) {
    const prompts = [count(d.requests, "model request", "model requests")];
    if (d.api_errors) prompts.push(count(d.api_errors, "API error", "API errors"));
    if (d.prompts_stopped) prompts.push(`${count(d.prompts_stopped, "prompt", "prompts")} stopped at the day's threshold`);
    if (d.plan_stopped) prompts.push(`${count(d.plan_stopped, "prompt", "prompts")} stopped at the plan usage`);
    if (d.warned || d.plan_warned) prompts.push(`${count((d.warned || 0) + (d.plan_warned || 0), "warning", "warnings")} given`);
    lines.push(el("p", `${both ? `${who}: ` : ""}${count(d.prompts, "prompt", "prompts")}: ${prompts.join(", ")}. ` +
      `${count(d.tools, "tool run", "tool runs")}; ` +
      (d.denied ? `${count(d.denied, "tool call", "tool calls")} stopped by the rules.` : "no tool call stopped by the rules.") +
      unreadText(d)));
  }
  if (both) lines.push(el("p", "Each agent's day is compared with the thresholds apart, before each of its prompts."));
  document.getElementById("tel-day-more").replaceChildren(...lines);
}

// The plan usage of Claude Code, from its status line: each window with
// where it stands against the thresholds. The kit acts only when a prompt
// is submitted (a warning once per session and window, or a stop), so a
// row says where the share stands, not that a warning was given.
const WINDOWS = { five_hour: "five-hour window", seven_day: "seven-day window" };
function windowName(w) { return WINDOWS[w.window] || `${w.window} window`; }
function pct(x) { return `${Number(x.toFixed(2))}%`; }

function planAgainst(w, th) {
  const list = [];
  if (th.plan_stop_percent) {
    list.push(w.used_percentage >= th.plan_stop_percent ? `at or above the stop at ${th.plan_stop_percent}%`
      : `${pct(th.plan_stop_percent - w.used_percentage)} below the stop at ${th.plan_stop_percent}%`);
  }
  if (th.plan_warn_percent) {
    list.push(w.used_percentage >= th.plan_warn_percent ? `at or above the warning at ${th.plan_warn_percent}%`
      : `${pct(th.plan_warn_percent - w.used_percentage)} below the warning at ${th.plan_warn_percent}%`);
  }
  return list.length ? list.join("; ") : "no threshold set";
}

function renderTelPlan(t) {
  const list = (t.plan_usage || []).slice().sort((a, b) => (a.window > b.window ? 1 : -1));
  const rows = document.getElementById("tel-plan-rows");
  const cards = document.getElementById("tel-plan-cards");
  rows.replaceChildren();
  cards.replaceChildren();
  const th = t.thresholds;
  for (const w of list) {
    const tr = el("tr");
    tr.append(rowHead(windowName(w)), el("td", pct(w.used_percentage), "num"), el("td", planAgainst(w, th)),
      el("td", when(w.resets_at), "nowrap"));
    rows.appendChild(tr);
    const li = el("li");
    li.append(el("p", windowName(w)), figures([["Used", pct(w.used_percentage)], ["Against", planAgainst(w, th)],
      ["Resets at", when(w.resets_at)]]));
    cards.appendChild(li);
  }
  const last = Math.max(0, ...list.map((w) => w.reported_at || 0));
  document.getElementById("tel-plan-note").textContent = list.length
    ? `The share of each window that Claude Code passed to its status line, last at ${when(last)}. The kit compares a ` +
      "window until it resets; kit.env sets the thresholds (AGENT_KIT_PLAN_WARN_PERCENT, AGENT_KIT_PLAN_STOP_PERCENT)."
    : "";
  document.getElementById("tel-plan").hidden = list.length === 0;
}

function renderTelProjects(sessions) {
  const groups = new Map();
  for (const s of sessions) {
    const k = project(s);
    const g = groups.get(k) || { name: k, sessions: 0, requests: 0, tokens: 0, cost: 0, denied: 0, priced: 0,
      codexTurns: 0, codexUnpriced: 0 };
    g.sessions += 1; g.requests += s.requests; g.tokens += s.total_tokens; g.cost += s.cost_micros; g.denied += s.denied;
    if (s.agent !== "codex") g.priced += 1;
    else if (s.cost_turns) { g.priced += 1; g.codexTurns += s.cost_turns; } else g.codexUnpriced += 1;
    groups.set(k, g);
  }
  const list = [...groups.values()].sort((a, b) => b.cost - a.cost || b.tokens - a.tokens);
  const rows = document.getElementById("tel-project-rows");
  const cards = document.getElementById("tel-project-cards");
  rows.replaceChildren();
  cards.replaceChildren();
  for (const g of list) {
    const tr = el("tr");
    tr.append(rowHead(el("span", g.name, "id")), el("td", n(g.sessions), "num"), el("td", n(g.requests), "num"),
      el("td", n(g.tokens), "num"), costCell("td", projectCostParts(g)), el("td", n(g.denied), "num"));
    rows.appendChild(tr);
    const li = el("li");
    li.append(el("p", g.name, "id"), figures([["Sessions", n(g.sessions)], ["Requests", n(g.requests)],
      ["Tokens", n(g.tokens)], ["Est. cost", costCell("dd", projectCostParts(g))], ["Stopped calls", n(g.denied)]]));
    cards.appendChild(li);
  }
}

function renderTelSessions(sessions) {
  const rows = document.getElementById("tel-rows");
  const cards = document.getElementById("tel-cards");
  rows.replaceChildren();
  cards.replaceChildren();
  for (const s of sessions) {
    const tr = el("tr");
    tr.append(rowHead(idDisclosure(s.id, "tel-rows"), el("div", agentName(s), "muted"), el("div", project(s), "muted id")),
      el("td", modelsText(s)), el("td", n(s.requests), "num"), el("td", n(s.total_tokens), "num"), costCell("td", costParts(s)),
      costCell("td", apiTimeParts(s)), el("td", ttftText(s), "num"), toolsCell(s), el("td", when(s.last)));
    rows.appendChild(tr);

    const li = el("li");
    li.append(idDisclosure(s.id, "tel-cards"), el("p", agentName(s), "muted"), el("p", project(s), "muted id"));
    const tools = el("dd");
    if ((s.tools_by_name || []).length) tools.appendChild(toolLines(s)); else tools.textContent = "none";
    li.appendChild(figures([["Requests", n(s.requests)], ["Tokens", n(s.total_tokens)], ["Est. cost", costCell("dd", costParts(s))],
      ["API time (ms)", costCell("dd", apiTimeParts(s))], ["First token avg (ms)", s.ttft_n ? n(Math.round(s.ttft_ms_sum / s.ttft_n)) : "not reported"],
      ["First token max (ms)", s.ttft_n ? n(s.ttft_max) : "not reported"], ["Models", modelsText(s)], ["Tools", tools],
      ["Last event", when(s.last)]]));
    cards.appendChild(li);
  }
}

// A list of records: the newest first, and at most RECORDS of them.
function newest(list) { return list.slice().sort((a, b) => b.at - a.at || (b.seq || 0) - (a.seq || 0)); }

// /api/summary returns at most the KEPT newest records of a list, so the
// number of records it returned is not how many calls were stopped (the
// counts of the day say that).
function moreText(id, shown, all) {
  const p = document.getElementById(id);
  p.hidden = all <= shown;
  p.textContent = `The ${n(shown)} newest of the ${n(all)} records that /api/summary returns are listed. It returns ` +
    `the ${n(KEPT)} newest at most; older stopped calls are not in it.`;
}

function renderTelStopped(all) {
  const calls = newest(all).slice(0, RECORDS);
  const rows = document.getElementById("tel-stopped-rows");
  const cards = document.getElementById("tel-stopped-cards");
  rows.replaceChildren();
  cards.replaceChildren();
  for (const c of calls) {
    const tr = el("tr");
    const sess = el("td");
    sess.append(el("span", shortId(c.session), "id nowrap"), el("div", agentName(c), "muted"));
    tr.append(rowHead(when(c.at)), sess,
      el("td", c.tool, "id nowrap"), el("td", c.rule, "id nowrap"), el("td", c.reason));
    tr.firstChild.className = "nowrap";
    rows.appendChild(tr);
    const li = el("li");
    const head = el("p");
    head.append(`${when(c.at)} · `, el("span", c.rule, "id"), " stopped ", el("span", c.tool, "id"),
      ` in ${agentName(c)} session `, el("span", shortId(c.session), "id"));
    li.append(head, el("p", c.reason, "muted"));
    cards.appendChild(li);
  }
  moreText("tel-stopped-more", calls.length, all.length);
  document.getElementById("tel-stopped").hidden = all.length === 0;
}

function renderTelRules(t) {
  const list = document.getElementById("tel-rule-list");
  list.replaceChildren();
  for (const r of t.rules || []) {
    const li = el("li");
    const from = r.source === "builtin" ? "built in" : "your rules directory";
    li.append(el("span", r.name, "id"), `: ${r.summary} (${from}; ${r.in_force ? "in force" : "off"})`);
    list.appendChild(li);
  }
  const p = el("li", "The summary of a built-in rule names the agents whose calls it checks. Rules only stop calls; " +
    "the agent's own permission settings and prompts stay in force. kit.env names the built-in rules in force " +
    "(AGENT_KIT_RULES).", "muted");
  list.appendChild(p);
}

// Returns true when the track has something to show.
function renderTelemetry(t, b) {
  const sessions = t.sessions.slice().sort((a, b) => b.cost_micros - a.cost_micros || b.total_tokens - a.total_tokens
    || b.last - a.last);
  const any = sessions.length > 0 || t.stopped_calls.length > 0 || (t.plan_usage || []).length > 0;
  document.getElementById("tel").hidden = !any;
  if (!any) return false;
  renderTelDay(t, b);
  renderTelPlan(t);
  renderTelProjects(sessions);
  renderTelSessions(sessions);
  renderTelStopped(t.stopped_calls);
  renderTelRules(t);
  return true;
}

// --- What Antigravity CLI's hook reports to the kit ---
//
// The CLI documents no telemetry export, so this section has no tokens or
// cost and no figure of "Today": its counts of the day are one line of text,
// and the four figures of the page stay those of the two tracks above.

function agAttention(a) {
  return unjudgedItems([[a.day, "Antigravity CLI"]]).concat(
    recentGroups(a.stopped_calls || [], (c) => `${c.session}\n${c.rule}\n${c.tool}`).map((g) =>
      item("warning", `the rule ${g.c.rule} stopped ${callsText(g)} (Antigravity CLI).`,
        "The agent was told the reason; if the call was right, change the rule or make the change yourself.", g.c.at,
        { id: g.c.session })));
}

// The tools of a session, most calls first: one line each.
function agToolLines(s) {
  const ul = el("ul", undefined, "tools");
  for (const t of (s.tools_by_name || []).slice().sort((x, y) => y.n - x.n || x.name.localeCompare(y.name))) {
    const line = [`${t.name}: ${count(t.n, "call", "calls")}`];
    if (t.denied) line.push(`${n(t.denied)} stopped by a rule of the kit`);
    ul.appendChild(pieces("li", line, ", "));
  }
  return ul;
}

function agToolsCell(s) {
  const td = el("td");
  if (!(s.tools_by_name || []).length) { td.textContent = "none"; return td; }
  td.appendChild(disclosure(`ag-tools:${s.id}`, el("summary", count(s.tools_by_name.length, "tool", "tools")), agToolLines(s)));
  return td;
}

function renderAgDay(a, b) {
  const d = a.day;
  document.getElementById("ag-today-h").textContent = `Today, ${dayRange(b)}`;
  document.getElementById("ag-day").textContent = `${count(d.calls, "tool call", "tool calls")}; ` +
    (d.denied ? `${count(d.denied, "tool call", "tool calls")} stopped by the rules.` : "no tool call stopped by the rules.") +
    unreadText(d);
}

// The rules in force, each with its summary, which names the agents whose
// calls a built-in rule checks: not every rule checks Antigravity CLI's
// calls (mcp-allow-list and no-write-outside-project read Claude Code's
// tool names only), and a rule of the rules directory decides for itself.
function renderAgRules(t) {
  const list = document.getElementById("ag-rule-list");
  list.replaceChildren();
  const inForce = ((t && t.rules) || []).filter((r) => r.in_force);
  for (const r of inForce) {
    const from = r.source === "builtin" ? "built in" : "your rules directory";
    const li = el("li");
    li.append(el("span", r.name, "id"), `: ${r.summary || "no summary"} (${from})`);
    list.appendChild(li);
  }
  if (!inForce.length) list.appendChild(el("li", "No rule is in force; every call goes on."));
  list.appendChild(el("li", "The summary of a built-in rule names the agents whose calls it checks. Rules only stop " +
    "calls; the CLI's own permission settings and prompts stay in force.", "muted"));
}

function renderAgSessions(sessions) {
  const rows = document.getElementById("ag-rows");
  const cards = document.getElementById("ag-cards");
  rows.replaceChildren();
  cards.replaceChildren();
  for (const s of sessions) {
    const where = s.project || "project not reported";
    const tr = el("tr");
    tr.append(rowHead(idDisclosure(s.id, "ag-rows"), el("div", where, "muted id")), el("td", n(s.calls), "num"),
      el("td", n(s.denied), "num"), agToolsCell(s), el("td", when(s.last)));
    rows.appendChild(tr);

    const li = el("li");
    li.append(idDisclosure(s.id, "ag-cards"), el("p", where, "muted id"));
    const tools = el("dd");
    if ((s.tools_by_name || []).length) tools.appendChild(agToolLines(s)); else tools.textContent = "none";
    li.appendChild(figures([["Tool calls", n(s.calls)], ["Stopped by a rule", n(s.denied)], ["Tools", tools],
      ["Last call", when(s.last)]]));
    cards.appendChild(li);
  }
}

function renderAgStopped(all) {
  const calls = newest(all).slice(0, RECORDS);
  const rows = document.getElementById("ag-stopped-rows");
  const cards = document.getElementById("ag-stopped-cards");
  rows.replaceChildren();
  cards.replaceChildren();
  for (const c of calls) {
    const tr = el("tr");
    tr.append(rowHead(when(c.at)), el("td", shortId(c.session), "id nowrap"),
      el("td", c.tool, "id nowrap"), el("td", c.rule, "id nowrap"), el("td", c.reason));
    tr.firstChild.className = "nowrap";
    rows.appendChild(tr);
    const li = el("li");
    const head = el("p");
    head.append(`${when(c.at)} · `, el("span", c.rule, "id"), " stopped ", el("span", c.tool, "id"),
      " in session ", el("span", shortId(c.session), "id"));
    li.append(head, el("p", c.reason, "muted"));
    cards.appendChild(li);
  }
  moreText("ag-stopped-more", calls.length, all.length);
  document.getElementById("ag-stopped").hidden = all.length === 0;
}

// Returns true when Antigravity CLI's hook has reported a call.
function renderAntigravity(a, t, b) {
  const any = !!a && (a.sessions.length > 0 || a.stopped_calls.length > 0);
  document.getElementById("ag").hidden = !any;
  if (!any) return false;
  const sessions = a.sessions.slice().sort((x, y) => y.calls - x.calls || y.last - x.last);
  renderAgDay(a, b);
  renderAgSessions(sessions);
  renderAgStopped(a.stopped_calls);
  renderAgRules(t);
  return true;
}

// --- The remote MCP servers behind the kit ---

// What a stop of the kit means, by its kind.
const STOP_WORDS = {
  not_allowed: "not in the allow-list",
  changed: "description changed",
  not_pinned: "not pinned",
};

// The allowed tools: their names, or words when every tool (or none) is.
function allowedText(s) {
  if (!s.allow) return ["every tool", ""];
  if (!s.allow.length) return ["none", ""];
  return [s.allow.join(", "), "id"];
}

// A tool's name as one word of a shell command, quoted when it needs it.
function shellWord(s) {
  return /^[A-Za-z0-9._/:@+=,-]+$/.test(s) ? s : `'${s.split("'").join("'\\''")}'`;
}

// The state of the tool descriptions of a server, in words.
function descriptionParts(s) {
  if (s.oauth) return ["asks for an OAuth sign-in: not relayed"];
  const list = [`${n(s.pinned)} pinned`];
  if (s.changed.length) list.push(`${s.changed.map((c) => c.tool).join(", ")} changed: stopped until accepted`);
  if (s.odd_names) list.push(`${n(s.odd_names.count)} not pinned: control characters in the name`);
  if (s.unread) {
    list.push(`a list not read (${s.unread.why})`);
    list.push(s.allow_unpinned ? "calls run without a check of their descriptions (allowed for this server)"
      : `every call stopped until agent-kit-mcp clear ${s.name}`);
  } else if (s.allow_unpinned) {
    list.push("tools that are not pinned run");
  }
  return list;
}

function mcpAttention(m) {
  const items = [];
  for (const e of m.load_errors || []) {
    items.push(item("error", `An MCP server of servers.json was not loaded: ${e}.`,
      "Fix it with agent-kit-mcp, then run agent-kit-start."));
  }
  if (m.pins_full) {
    items.push(item("error", `The kit's memory for pinned tool descriptions was full at ${when(m.pins_full.at)}, so it stops ` +
      "every call to each server whose list it could not record.", "Free it with agent-kit-mcp forget <server> for a " +
      "server that you no longer use (or agent-kit-mcp remove <server>, then agent-kit-start); then reconnect each " +
      "stopped server in the agent and run agent-kit-mcp clear <server>.", m.pins_full.at));
  }
  for (const s of m.servers) {
    if (s.oauth) {
      items.push(item("error", `The MCP server ${s.name} asked for an OAuth sign-in at ${when(s.oauth.at)}. The kit does not ` +
        "relay an OAuth token, so it relays nothing to this server.", "Point the agent at the server directly " +
        `(agent-kit-mcp connect claude-code ${s.name} undo, or codex), or remove it with agent-kit-mcp remove ${s.name}. ` +
        "If the server also takes a token in a header and refused yours, renew the token, then run " +
        `agent-kit-mcp forget ${s.name}.`, s.oauth.at));
    }
    for (const c of s.changed) {
      items.push(item("error", `The MCP server ${s.name} changed the description or the input schema of ${c.tool} at ` +
        `${when(c.at)}, so the kit stops its calls.`, `See the change with agent-kit-mcp diff ${s.name} ` +
        `${shellWord(c.tool)}, which prints the command that accepts it if you trust it.`, c.at));
    }
    if (s.unread && !s.allow_unpinned) {
      items.push(item("error", `The MCP server ${s.name} sent a list of tools that the kit could not read (${s.unread.why}) at ` +
        `${when(s.unread.at)}. A session of the agent may hold its descriptions, so the kit stops every call to this ` +
        "server.", `Reconnect the server in every session that uses it, then run agent-kit-mcp clear ${s.name}; or, to ` +
        `let the calls run without that check, run agent-kit-mcp set ${s.name} --allow-unpinned, then agent-kit-start.`,
      s.unread.at));
    }
  }
  for (const s of m.servers.filter((x) => x.kept_back && x.kept_back.at >= Date.now() / 1000 - 3600)) {
    items.push(item("warning", `The kit did not pass on a response of the MCP server ${s.name} at ${when(s.kept_back.at)}: the ` +
      `server ${s.kept_back.why}.`, "The agent got an error with this reason. Check the URL that the kit has for the server, " +
      `which agent-kit-mcp url ${s.name} prints.`, s.kept_back.at));
  }
  const unread = new Set(m.servers.filter((s) => s.unread && !s.allow_unpinned).map((s) => s.name));
  // A change and a list that could not be read have an item of their own.
  const stops = (m.stopped_calls || []).filter((c) => c.kind !== "changed" && !(c.kind === "not_pinned" && unread.has(c.server)));
  for (const g of recentGroups(stops, (c) => `${c.server}\n${c.tool}\n${c.kind}`)) {
    const c = g.c;
    const next = c.kind === "not_allowed"
      ? `If the call was needed, add the tool to the allow-list: agent-kit-mcp set ${c.server} --allow-more ` +
        `${shellWord(c.tool)}, then agent-kit-start.`
      : "Reconnect the server in the agent so that it lists its tools again; or let tools that are not pinned run: " +
        `agent-kit-mcp set ${c.server} --allow-unpinned, then agent-kit-start.`;
    items.push(item("warning", `The kit stopped ${callsText(g)} on the MCP server ${c.server}: ` +
      `${STOP_WORDS[c.kind] || c.kind}.`, next, c.at));
  }
  return items;
}

// Why the kit stopped the calls of a tool: each reason with its count.
function stopReasons(t) {
  const list = Object.keys(STOP_WORDS).filter((k) => t[k]).map((k) => `${STOP_WORDS[k]}\u00a0×${n(t[k])}`);
  return list.length ? list.join(", ") : "none";
}

function renderMcpServers(m) {
  const rows = document.getElementById("mcp-rows");
  const cards = document.getElementById("mcp-cards");
  rows.replaceChildren();
  cards.replaceChildren();
  for (const s of m.servers) {
    const t = s.today;
    const [allowed, allowedClass] = allowedText(s);
    const tr = el("tr");
    tr.append(rowHead(el("span", s.name, "id"), el("div", s.where, "muted id")), el("td", allowed, allowedClass),
      pieces("td", descriptionParts(s), ", "),
      el("td", n(t.requests), "num"), el("td", n(t.calls), "num"),
      el("td", n(t.stopped), "num"), el("td", n(t.errors), "num"), el("td", when(s.last)));
    rows.appendChild(tr);

    const li = el("li");
    li.append(el("p", s.name, "id"), el("p", s.where, "muted id"));
    li.appendChild(figures([["Allowed tools", el("dd", allowed, allowedClass)],
      ["Descriptions", descriptionParts(s).join(", ")], ["Requests today", n(t.requests)], ["Calls today", n(t.calls)],
      ["Stopped today", n(t.stopped)], ["Errors today", n(t.errors)], ["Last request", when(s.last)]]));
    cards.appendChild(li);
  }
}

function renderMcpTools(m) {
  const list = m.tools.slice().sort((a, b) => a.server.localeCompare(b.server) || b.n - a.n || a.tool.localeCompare(b.tool));
  const rows = document.getElementById("mcp-tool-rows");
  const cards = document.getElementById("mcp-tool-cards");
  rows.replaceChildren();
  cards.replaceChildren();
  for (const t of list) {
    const tr = el("tr");
    tr.append(rowHead(el("span", t.server, "id")), el("td", t.tool, "id"), el("td", n(t.n), "num"),
      el("td", n(t.stopped), "num"), el("td", stopReasons(t)), el("td", n(t.errors), "num"),
      el("td", n(t.ms), "num"), el("td", n(t.max), "num"), el("td", when(t.last)));
    rows.appendChild(tr);
    const li = el("li");
    const head = el("p");
    head.append(el("span", t.tool, "id"), el("span", ` · ${t.server}`, "muted"));
    const pairs = [["Calls", n(t.n)], ["Stopped", n(t.stopped)]];
    if (t.stopped) pairs.push(["Why stopped", stopReasons(t)]);
    pairs.push(["Errors", n(t.errors)], ["Total time (ms)", n(t.ms)], ["Longest (ms)", n(t.max)], ["Last call", when(t.last)]);
    li.append(head, figures(pairs));
    cards.appendChild(li);
  }
  document.getElementById("mcp-tools").hidden = list.length === 0;
}

function renderMcpStopped(all) {
  const calls = newest(all).slice(0, RECORDS);
  const rows = document.getElementById("mcp-stopped-rows");
  const cards = document.getElementById("mcp-stopped-cards");
  rows.replaceChildren();
  cards.replaceChildren();
  for (const c of calls) {
    const tr = el("tr");
    const why = `stopped, ${STOP_WORDS[c.kind] || c.kind}`;
    tr.append(rowHead(when(c.at)), el("td", c.server, "id nowrap"), el("td", c.tool, "id"),
      pieces("td", [why, c.reason], ": "));
    tr.firstChild.className = "nowrap";
    rows.appendChild(tr);
    const li = el("li");
    const head = el("p");
    head.append(`${when(c.at)} · `, el("span", c.tool, "id"), " on ", el("span", c.server, "id"), `: ${why}`);
    li.append(head, el("p", c.reason, "muted"));
    cards.appendChild(li);
  }
  moreText("mcp-stopped-more", calls.length, all.length);
  document.getElementById("mcp-stopped").hidden = all.length === 0;
}

// Returns true when a server is registered.
function renderMcp(m, b) {
  const any = !!m && m.servers.length > 0;
  document.getElementById("mcp").hidden = !any;
  if (!any) return false;
  document.getElementById("mcp-servers-h").textContent = `Servers, with the counts of today, ${dayRange(b)}`;
  document.getElementById("mcp-tools-h").textContent = `Tool calls of today, ${dayRange(b)}, by server, most calls first`;
  renderMcpServers(m);
  renderMcpTools(m);
  renderMcpStopped(m.stopped_calls || []);
  return true;
}

// Returns the number of items that need attention.
function render(summary) {
  const focused = focusedKey();
  disclosures = new Map();
  const sessions = summary.sessions.slice().sort((a, b) => b.total_tokens - a.total_tokens || b.last - a.last);
  const limit = summary.budgets.session_tokens;
  const t = summary.telemetry;
  const m = summary.mcp;
  const a = summary.antigravity;
  const b = summary.budgets;
  const items = sortAttention(attention(summary, sessions).concat(t ? telAttention(t, b) : [], a ? agAttention(a) : [],
    m ? mcpAttention(m) : []));
  renderAttention(items);
  renderDay(summary);
  renderTable(sessions, limit);
  renderCards(sessions, limit);
  const none = sessions.length === 0;
  const proxyUsed = !none || summary.day.requests > 0;
  const telUsed = t ? renderTelemetry(t, b) : false;
  const agUsed = renderAntigravity(a, t, b);
  const mcpUsed = renderMcp(m, b);
  document.getElementById("empty").hidden = proxyUsed || telUsed || agUsed || mcpUsed;
  ["sessions", "brief", "details"].forEach((id) => { document.getElementById(id).hidden = none; });
  ["proxy-h", "today"].forEach((id) => { document.getElementById(id).hidden = !proxyUsed; });
  const notes = [];
  if (summary.truncated || (t && t.truncated) || (a && a.truncated)) {
    notes.push("Only the 50 most recent sessions of each track are listed.");
  }
  notes.push("Tokens are input, output, cache read and cache write tokens together, as the providers reported them " +
    "in their streams. Times are in your time zone. The proxy keeps no prompt, response or credential.");
  if (telUsed) {
    notes.push("Under \"Reported by the agents\", the figures come from each agent's own telemetry. The estimated " +
      "cost is not a bill, and a subscription is not charged per token: for Claude Code, it is the figure that Claude " +
      "Code computes at the provider's list price (cost_usd); for Codex, the cost of a turn that Codex reports when " +
      "it knows it (usage.estimated_usd of codex.turn_cost), \"not reported\" otherwise. Codex's reasoning tokens " +
      "are inside its output tokens. The first token time is each agent's ttft_ms. The kit keeps counts, the project " +
      "directory that the hooks report, and for a stopped call its rule and reason; it keeps no email, account id, " +
      "prompt, tool input, tool argument or tool output.");
  }
  if (agUsed) {
    notes.push("Under \"Reported by Antigravity CLI\", the counts come from the CLI's PreToolUse hook: each call " +
      "that asked the kit, by tool, and the calls that a rule stopped. The CLI documents no telemetry export, so " +
      "that section has no tokens or cost; its model requests appear under the API key track when they go through " +
      "the proxy with a Gemini API key. The kit keeps the project directory that the hook reports and, for a " +
      "stopped call, its rule and reason; it keeps no command, file, prompt or other tool input.");
  }
  if (mcpUsed) {
    notes.push("Under \"MCP servers behind the kit\", the kit counts the requests and the tool calls per server, tool " +
      "and day (UTC), and their time until the response ended. Errors are responses with an HTTP error and servers " +
      "that did not answer; an error inside a response with status 200 is not counted, because the kit does not read " +
      "the results. The kit keeps no token, argument or result.");
  }
  document.getElementById("note").textContent = notes.join(" ");
  restoreFocus(focused);
  return items.length;
}

// --- Reading the values, the automatic reload, and the line under the title ---

// The state that the line under the title says: when the values were read,
// whether the last reading failed, how many items need attention, and
// whether the page reads again by itself.
const state = { read: null, failed: false, items: null, auto: true };
let timer = null;
let reading = false;

function loadAuto() {
  try { return localStorage.getItem(RELOAD_KEY) !== "off"; } catch (e) { return true; }
}

function saveAuto(on) {
  try { if (on) localStorage.removeItem(RELOAD_KEY); else localStorage.setItem(RELOAD_KEY, "off"); } catch (e) { /* kept for this page only */ }
}

// Sets the text of an element only when it changes, so that a live region
// speaks only when its words change.
function setText(e, text) { if (e.textContent !== text) e.textContent = text; }

function drawStatus() {
  const live = document.getElementById("live");
  const time = document.getElementById("time");
  const stopped = state.auto ? "" : " Automatic reload is stopped.";
  const read = state.read ? clockSeconds.format(new Date(state.read)) : null;
  if (state.failed) {
    if (live.dataset.words !== `failed${stopped}`) {
      live.dataset.words = `failed${stopped}`;
      live.replaceChildren(el("strong", "Error:", "state error"), ` The proxy does not answer.${stopped}`);
    }
    setText(time, "Check it with agent-kit-status, and start it with agent-kit-start. " +
      (state.auto ? "This page tries again every 5 seconds" : "Read now tries again") +
      (read ? `; the figures below are from ${read}.` : "."));
    document.title = "Proxy does not answer — ngx-mruby-agent-kit";
  } else if (state.items === null) {
    setText(live, "Reading the values…");
    setText(time, "");
  } else {
    const words = state.items ? `${count(state.items, "item needs", "items need")} attention.` : "Nothing needs attention.";
    if (live.dataset.words !== words + stopped) {
      live.dataset.words = words + stopped;
      live.textContent = words + stopped;
    }
    const old = state.auto && Date.now() - state.read > OLD_AFTER;
    setText(time, `Values read at ${read}${old ? " (old: no new values since then)" : ""}` +
      (state.auto ? "; read again every 5 seconds." : "; read again when you choose Read now or Resume automatic reload."));
    document.title = state.items ? `${count(state.items, "item needs", "items need")} attention — ngx-mruby-agent-kit`
      : "ngx-mruby-agent-kit";
  }
  setText(document.getElementById("reload"), state.auto ? "Stop automatic reload" : "Resume automatic reload");
  document.getElementById("read-now").hidden = state.auto;
}

function schedule() {
  clearTimeout(timer);
  timer = state.auto ? setTimeout(refresh, INTERVAL) : null;
}

async function refresh() {
  if (reading) return;
  reading = true;
  const abort = new AbortController();
  // A reading that hangs makes the values old first, then counts as failed.
  const limit = setTimeout(() => abort.abort(), OLD_AFTER + INTERVAL);
  try {
    const res = await fetch("/api/summary", { cache: "no-store", signal: abort.signal });
    if (!res.ok) throw new Error(`status ${res.status}`);
    state.items = render(await res.json());
    state.read = Date.now();
    state.failed = false;
  } catch (e) {
    state.failed = true;
  } finally {
    clearTimeout(limit);
    reading = false;
    drawStatus();
    schedule();
  }
}

document.getElementById("reload").addEventListener("click", () => {
  state.auto = !state.auto;
  saveAuto(state.auto);
  drawStatus();
  if (state.auto) refresh(); else schedule();
});
document.getElementById("read-now").addEventListener("click", () => { refresh(); });

state.auto = loadAuto();
drawStatus();
refresh();
// The word "old" appears when no new values came for twice the interval,
// also while a reading hangs.
setInterval(drawStatus, 1000);
