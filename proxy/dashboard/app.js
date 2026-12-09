// Reads /api/summary of this proxy every 5 seconds and fills the page,
// until the reader stops the automatic reload. It talks to no other host.
"use strict";

const num = new Intl.NumberFormat("en-US");
const clock = new Intl.DateTimeFormat(undefined, {
  month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", hourCycle: "h23", timeZoneName: "short",
});
let lastRead = null;

function n(x) { return num.format(x || 0); }
function count(x, one, many) { return `${n(x)} ${x === 1 ? one : many}`; }
function when(seconds) { return seconds ? clock.format(new Date(seconds * 1000)) : "-"; }

// The short form of a session id: the first 8 characters of a UUID, or the
// whole id of a fallback group.
function shortId(id) { return /^[0-9a-f]{8}-/i.test(id) ? id.slice(0, 8) : id; }

// A piece of text; alert marks it as needing action.
function part(text, alert) { return { text, alert: !!alert }; }

function el(tag, text, className) {
  const e = document.createElement(tag);
  if (text !== undefined) e.textContent = text;
  if (className) e.className = className;
  return e;
}

// An element whose pieces are joined by sep, with red only on the pieces
// that need action.
function pieces(tag, list, sep) {
  const e = el(tag);
  list.forEach((p, i) => {
    if (i) e.append(sep);
    e.append(p.alert ? el("span", p.text, "alert") : p.text);
  });
  return e;
}

// The short id, which opens to the full id.
function idDisclosure(id) {
  if (shortId(id) === id) return el("span", id, "id");
  const d = el("details");
  d.append(el("summary", shortId(id), "id"), el("span", id, "id"));
  return d;
}

function sourceText(s) {
  return s.forwarded ? `${s.provider}, ${s.model || "model not reported"}` : `${s.provider}, no request reached the provider`;
}

const STATUS_WORDS = { 400: "bad request", 401: "key refused", 403: "not allowed", 404: "not found",
  429: "rate limit", 500: "server error", 502: "bad gateway", 503: "unavailable", 504: "timeout", 529: "overloaded" };

function statusList(s) {
  return Object.keys(s.errors_by_status || {}).sort().map((k) => `${k} ×${s.errors_by_status[k]}`).join(", ");
}

function statusWords(s) {
  return Object.keys(s.errors_by_status || {}).sort()
    .map((k) => `${k}${STATUS_WORDS[k] ? ` (${STATUS_WORDS[k]})` : ""} ×${s.errors_by_status[k]}`).join(", ");
}

// What the agent or the user can do about the statuses that the provider sent.
function upstreamAdvice(s) {
  const codes = Object.keys(s.errors_by_status || {}).map(Number);
  if (codes.some((c) => c === 401 || c === 403)) return "Check the API key in the agent's environment.";
  if (codes.every((c) => c === 429)) return "The provider limited the rate of this key; the agent may wait and retry.";
  if (codes.every((c) => c >= 500)) return "The agent may retry; if the errors go on, check the provider's status page.";
  return "The agent shows the provider's message.";
}

// The requests that the proxy refused for their credential, by what they
// carried: the user does something different about each.
const CREDENTIAL_REFUSALS = [
  ["refused_sign_in", "a subscription sign-in"],
  ["refused_no_key", "no API key"],
  ["refused_other_credential", "a credential that is not an API key"],
];

function refusedText(x, carried) { return `${count(x, "request", "requests")} refused for carrying ${carried}`; }
function stoppedText(x) { return `${count(x, "request", "requests")} stopped by a budget`; }

// The credential refusals of a session or of the day, one piece per reason.
function refusedParts(s) {
  return CREDENTIAL_REFUSALS.filter(([f]) => s[f]).map(([f, carried]) => part(refusedText(s[f], carried), true));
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
};

function requestsParts(s) {
  const list = [part(`${n(s.requests)}: ${n(s.forwarded)} forwarded`)];
  if (s.refused_budget) list.push(part(stoppedText(s.refused_budget), true));
  list.push(...refusedParts(s));
  if (s.refused_request) list.push(part(`${n(s.refused_request)} refused as not supported`));
  return list;
}

function budgetParts(s, limit) {
  if (!limit) return [part("not set")];
  if (s.stopped_by === "session") return [part(`stopped ${when(s.stopped_at)}`, true), part(`limit ${n(limit)}`)];
  return [part(`${n(Math.max(limit - s.budget_used, 0))} left of ${n(limit)}`)];
}

function errorParts(s) {
  if (!s.upstream_errors) return [part("none")];
  return [part(statusList(s), true), part(`last ${when(s.error_at)}`)];
}

// One item per thing that stops or fails the agent, with what to do next.
function attention(summary, sessions) {
  const items = [];
  const b = summary.budgets;
  if (b.day_tokens && b.day_used >= b.day_tokens) {
    items.push([null, `The day budget stopped every session: ${n(b.day_used)} of ${n(b.day_tokens)} tokens used. ` +
      `It starts again at ${when(b.day_resets_at)}; to go on now, raise AGENT_KIT_BUDGET_DAY_TOKENS in kit.env and run agent-kit-start.`]);
  }
  for (const s of sessions) {
    if (s.stopped_by === "session") {
      items.push([s, `was stopped by its session budget at ${when(s.stopped_at)}: ${n(s.budget_used)} tokens used of ` +
        `${n(b.session_tokens)}; ${stoppedText(s.refused_budget)} since. Start a new session, or raise ` +
        "AGENT_KIT_BUDGET_SESSION_TOKENS in kit.env and run agent-kit-start."]);
    }
    if (s.upstream_errors) {
      items.push([s, `got errors from ${s.provider}: ${statusWords(s)}, the last at ${when(s.error_at)}. ${upstreamAdvice(s)}`]);
    }
    for (const [f, carried] of CREDENTIAL_REFUSALS) {
      if (!s[f]) continue;
      const advice = (REFUSAL_ADVICE[s.provider] || REFUSAL_ADVICE.anthropic)[f];
      items.push([s, `had ${refusedText(s[f], carried)}. ${advice}`]);
    }
  }
  return items;
}

function renderAttention(items) {
  const list = document.getElementById("attention-list");
  list.replaceChildren();
  for (const [s, text] of items) {
    const li = el("li");
    if (s && s.provider) li.append("Session ", el("span", shortId(s.id), "id"), ` (${sourceText(s)}) `, text);
    else if (s) li.append("Session ", el("span", shortId(s.id), "id"), text);
    else li.textContent = text;
    list.appendChild(li);
  }
  document.getElementById("attention").hidden = items.length === 0;
}

function renderDay(summary) {
  const d = summary.day;
  const b = summary.budgets;
  document.getElementById("today-h").textContent = `Today, ${when(b.day_starts_at)} to ${when(b.day_resets_at)}`;
  const p = document.getElementById("day");
  p.replaceChildren(`${n(d.total_tokens)} tokens in ${n(d.requests)} requests: ${n(d.forwarded)} forwarded`);
  if (d.refused_budget) p.append(", ", el("span", stoppedText(d.refused_budget), "alert"));
  for (const r of refusedParts(d)) p.append(", ", el("span", r.text, "alert"));
  p.append("; ");
  if (d.upstream_errors) p.append("the providers answered ", el("span", count(d.upstream_errors, "request", "requests"), "alert"), " with an error. ");
  else p.append("no error from the providers. ");
  if (b.day_tokens) {
    const left = Math.max(b.day_tokens - b.day_used, 0);
    p.append("Day budget: ", el("span", `${n(left)} left of ${n(b.day_tokens)}`, left === 0 ? "alert" : ""), " tokens.");
  } else {
    p.append("No day budget is set.");
  }
}

function renderTable(sessions, limit) {
  const rows = document.getElementById("rows");
  rows.replaceChildren();
  for (const s of sessions) {
    const tr = el("tr");
    const first = el("td");
    first.append(idDisclosure(s.id), el("div", sourceText(s), "muted"));
    const cell = (list) => { const td = pieces("td", list, ", "); return td; };
    tr.append(
      first, el("td", n(s.total_tokens), "num"),
      el("td", n(s.input_tokens), "num"), el("td", n(s.output_tokens), "num"),
      el("td", n(s.cache_read_tokens), "num"), el("td", n(s.cache_write_tokens), "num"),
      cell(budgetParts(s, limit)), cell(requestsParts(s)), cell(errorParts(s)), el("td", when(s.last)),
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
    const line = [part(`${n(s.total_tokens)} tokens`)];
    if (limit) line.push(...(s.stopped_by === "session" ? [part(`budget: stopped ${when(s.stopped_at)}`, true)]
      : [part(`budget ${n(Math.max(limit - s.budget_used, 0))} left`)]));
    line.push(...refusedParts(s));
    if (s.upstream_errors) line.push(part(`errors ${statusList(s)}`, true));
    const item = el("li");
    const head = el("p");
    head.append(el("span", shortId(s.id), "id"), el("span", ` · ${sourceText(s)}`, "muted"));
    item.append(head, pieces("p", line, " · "));
    brief.appendChild(item);

    const li = el("li");
    li.append(idDisclosure(s.id), el("p", sourceText(s), "muted"));
    const dl = el("dl");
    const figures = [["Tokens", s.total_tokens], ["Input", s.input_tokens], ["Output", s.output_tokens],
      ["Cache read", s.cache_read_tokens], ["Cache write", s.cache_write_tokens]];
    for (const [k, v] of figures) dl.append(el("dt", k), el("dd", n(v), "num"));
    dl.append(el("dt", "Requests"), pieces("dd", requestsParts(s), ", "));
    dl.append(el("dt", "Session budget"), pieces("dd", budgetParts(s, limit), ", "));
    dl.append(el("dt", "Provider errors"), pieces("dd", errorParts(s), ", "));
    dl.append(el("dt", "Last request"), el("dd", when(s.last)));
    li.appendChild(dl);
    cards.appendChild(li);
  }
}

// --- What the agents report to the kit (the subscription track) ---

const AGENTS = { "claude-code": "Claude Code", codex: "Codex" };
function agentName(s) { return AGENTS[s.agent] || AGENTS["claude-code"]; }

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

// The estimated cost of a session. Codex sends the cost of a turn only
// when it knows it: a Codex session says how many turns its sum covers, or
// that it has none.
function costParts(s) {
  if (s.agent !== "codex") return [cost(s.cost_micros), null];
  return s.cost_turns ? [cost(s.cost_micros), `for ${count(s.cost_turns, "priced turn", "priced turns")}`] : ["not reported", null];
}

// The estimated cost of a project: the sum of its sessions, with what the
// sum leaves out. A project of Codex sessions without a priced turn has
// no cost to show, not $0.
function projectCostParts(g) {
  if (!g.priced) return ["not reported", null];
  const left = [];
  if (g.codexTurns) left.push(`with ${count(g.codexTurns, "priced turn", "priced turns")} of Codex`);
  if (g.codexUnpriced) left.push(`without ${count(g.codexUnpriced, "Codex session", "Codex sessions")} not reported`);
  return [cost(g.cost), left.length ? left.join("; ") : null];
}

// A cost in a cell of numbers: the figure, and under it, in words that
// may wrap, what the figure covers.
function costCell(tag, [value, note]) {
  const e = el(tag, value, "num");
  if (note) e.append(el("div", note, "muted cost-note"));
  return e;
}

function modelsText(s) {
  const names = Object.keys(s.models || {}).sort((a, b) => s.models[b] - s.models[a]);
  return names.length ? names.map((m) => `${m} ×${s.models[m]}`).join(", ") : "not reported";
}

function ttftText(s) { return s.ttft_n ? `${ms(Math.round(s.ttft_ms_sum / s.ttft_n))} / ${ms(s.ttft_max)}` : "not reported"; }

// The tools of a session, most runs first: one line each.
function toolLines(s) {
  const ul = el("ul", undefined, "tools");
  for (const t of s.tools_by_name || []) {
    const line = [part(`${t.name}: ${count(t.n, "run", "runs")}, ${ms(t.ms)}`)];
    if (t.fail) line.push(part(`${n(t.fail)} failed`));
    // Rejections by their source in Claude Code's telemetry. A call that a
    // rule of the kit stopped is counted once, as stopped by a rule; the
    // summary leaves it out of rej_other_hook.
    if (t.denied) line.push(part(`${n(t.denied)} stopped by a rule of the kit`, true));
    for (const [f, words] of REJECTED_BY) if (t[f]) line.push(part(`${n(t[f])} ${words}`));
    ul.appendChild(pieces("li", line, ", "));
  }
  return ul;
}

// What rejected a tool call, by the source of Claude Code's tool_decision
// event (its monitoring page, "Tool decision event").
const REJECTED_BY = [
  ["rej_user_reject", "refused by you at a prompt"],
  ["rej_user_abort", "left at a prompt without an answer"],
  ["rej_config", "refused by Claude Code's settings or permission mode"],
  ["rej_other_hook", "refused by another hook"],
  ["rej_other", "refused for another reason"],
];

// The sessions whose list of tools is open: the page is drawn again every
// 5 seconds, and an open list stays open.
const openTools = new Set();

function toolsCell(s) {
  const td = el("td");
  if (!(s.tools_by_name || []).length) { td.textContent = "none"; return td; }
  const d = el("details");
  d.open = openTools.has(s.id);
  d.addEventListener("toggle", () => { if (d.open) openTools.add(s.id); else openTools.delete(s.id); });
  const head = [part(`${count(s.tools, "run", "runs")}, ${ms(s.tool_ms)}`)];
  if (s.denied) head.push(part(`${n(s.denied)} stopped`, true));
  d.append(pieces("summary", head, ", "), toolLines(s));
  td.appendChild(d);
  return td;
}

function telAttention(t) {
  const items = [];
  const fixes = {
    refused_protobuf: "arrived as protobuf and was not read. For Claude Code, set " +
      "OTEL_EXPORTER_OTLP_LOGS_PROTOCOL=http/json in ~/.claude/settings.json; for Codex, protocol = \"json\" in the " +
      "exporter of [otel] in config.toml (the setup-subscription skills write them). Then start a new session.",
    refused_compressed: "arrived compressed and was not read. Export without compression, then start a new session.",
    refused_invalid: "was not an OTLP/HTTP JSON export of logs and was not read. Check the OTEL_* variables of " +
      "Claude Code, or [otel] of Codex's config.toml.",
  };
  for (const [k, text] of Object.entries(fixes)) {
    const r = (t.refused || {})[k];
    if (r) items.push([null, `An agent's telemetry ${text} (${count(r.count, "time", "times")}, the last at ${when(r.at)})`]);
  }
  for (const e of t.rule_load_errors || []) {
    items.push([null, `A rule file or setting was not loaded: ${e}. Fix it, then run agent-kit-start.`]);
  }
  if (!t.hook_endpoint && t.sessions.length) {
    items.push([null, "The hook endpoint is off: kit.env has no AGENT_KIT_HOOK_TOKEN, so no rule or threshold " +
      "applies. Run agent-kit-start, which adds it, then the setup-subscription skill."]);
  }
  for (const [day, who] of [[t.day, "Claude Code"], [t.codex_day, "Codex"]]) {
    if (!day || !day.prompts_stopped) continue;
    items.push([null, `The day's stop threshold stopped ${count(day.prompts_stopped, "prompt", "prompts")} of ` +
      `${who} today. It starts again at midnight UTC; to go on now, raise or clear AGENT_KIT_DAY_STOP_TOKENS ` +
      "or AGENT_KIT_DAY_STOP_COST_USD in kit.env and run agent-kit-start."]);
  }
  const stop = t.thresholds.plan_stop_percent;
  for (const w of t.plan_usage || []) {
    if (!stop || w.used_percentage < stop) continue;
    items.push([null, `The ${WINDOWS[w.window] || w.window} window of Claude Code's plan is ${pct(w.used_percentage)} ` +
      `used, at or above the stop threshold of ${stop}%, so the kit stops Claude Code's prompts until it resets at ` +
      `${when(w.resets_at)}. To go on now, raise or clear AGENT_KIT_PLAN_STOP_PERCENT in kit.env and run agent-kit-start.`]);
  }
  // The calls that the rules stopped in the last hour, as one item: each
  // call is a row of "Tool calls stopped by the rules" below.
  const hourAgo = Date.now() / 1000 - 3600;
  const recent = (t.stopped_calls || []).filter((c) => c.at >= hourAgo);
  if (recent.length) {
    const by = {};
    for (const c of recent) { const who = AGENTS[c.agent] || AGENTS["claude-code"]; by[who] = (by[who] || 0) + 1; }
    const whose = Object.keys(by).map((who) => `${who} ${n(by[who])}`).join(", ");
    const last = Math.max(...recent.map((c) => c.at));
    items.push([null, `The rules stopped ${count(recent.length, "tool call", "tool calls")} in the last hour ` +
      `(${whose}), the last at ${when(last)}. Each agent was told the reason; the calls are under "Tool calls stopped ` +
      "by the rules\" below. If a call was right, change the rule or make the change yourself."]);
  }
  return items;
}

function thresholdText(t) {
  const th = t.thresholds;
  if (!(th.warn_tokens || th.warn_cost_micros || th.stop_tokens || th.stop_cost_micros)) {
    return "No threshold of the day is set for the prompts.";
  }
  return "Each agent's day is compared with the thresholds of the day apart, before each of its prompts.";
}

// One value of an agent's day against a warning and a stop threshold: how
// far it is from each, which the kit computes from its own counts.
function againstText(value, warn, stop, fmt) {
  const parts = [];
  if (warn) {
    parts.push(value >= warn ? `at or past the warning at ${fmt(warn)}` : `${fmt(warn - value)} below the warning at ${fmt(warn)}`);
  }
  if (stop) {
    parts.push(value >= stop ? `at or past the stop at ${fmt(stop)}` : `${fmt(stop - value)} left before the stop at ${fmt(stop)}`);
  }
  return parts.join(", ");
}

// An agent's day against the thresholds, or null when none is set.
function dayAgainst(d, th, codex) {
  const parts = [];
  if (th.warn_tokens || th.stop_tokens) {
    parts.push(`${n(d.total_tokens)} tokens, ${againstText(d.total_tokens, th.warn_tokens, th.stop_tokens, n)}`);
  }
  if (th.warn_cost_micros || th.stop_cost_micros) {
    parts.push(codex && !d.cost_turns ? "no estimated cost reported, so the cost thresholds do not apply yet"
      : `${cost(d.threshold_cost_micros)} estimated, ` +
        `${againstText(d.threshold_cost_micros, th.warn_cost_micros, th.stop_cost_micros, cost)}`);
  }
  return parts.length ? `Against the thresholds: ${parts.join("; ")}.` : null;
}

// One paragraph per agent that reported something today, with its values
// against the thresholds.
function dayLine(who, d, priced, th, codex) {
  const p = el("p");
  p.append(`${who}: ${count(d.prompts, "prompt", "prompts")}, ${count(d.requests, "model request", "model requests")}, ` +
    `${n(d.total_tokens)} tokens, ${priced}; ${count(d.tools, "tool run", "tool runs")}`);
  if (d.denied) p.append(", ", el("span", `${count(d.denied, "tool call", "tool calls")} stopped by the rules`, "alert"));
  if (d.prompts_stopped) p.append(", ", el("span", `${count(d.prompts_stopped, "prompt", "prompts")} stopped`, "alert"));
  if (d.plan_stopped) p.append(", ", el("span", `${count(d.plan_stopped, "prompt", "prompts")} stopped at the plan usage`, "alert"));
  if (d.api_errors) p.append(`, ${count(d.api_errors, "API error", "API errors")}`);
  if (d.warned || d.plan_warned) p.append(`, ${count((d.warned || 0) + (d.plan_warned || 0), "warning", "warnings")} given`);
  p.append(".");
  const against = dayAgainst(d, th, codex);
  if (against) p.append(" ", against);
  return p;
}

function renderTelDay(t) {
  const box = document.getElementById("tel-day");
  box.replaceChildren();
  const c = t.day;
  const x = t.codex_day;
  const used = (d) => d && (d.prompts || d.requests || d.responses || d.tools || d.denied);
  const th = t.thresholds;
  if (used(c) || !used(x)) box.append(dayLine("Claude Code", c, `an estimated ${cost(c.cost_micros)} at list price`, th, false));
  if (used(x)) {
    box.append(dayLine("Codex", x, x.cost_turns ? `an estimated ${cost(x.cost_micros)} for ${count(x.cost_turns, "turn", "turns")} ` +
      "that Codex priced" : "no estimated cost reported yet", th, true));
  }
  box.append(el("p", thresholdText(t)));
}

// The plan usage of Claude Code, from its status line: each window with
// the thresholds that it is compared to.
const WINDOWS = { five_hour: "five-hour", seven_day: "seven-day" };
function pct(x) { return `${Number(x.toFixed(2))}%`; }

// Where a window stands against its thresholds. The kit acts only when a
// prompt is submitted (a warning once per session and window, or a stop),
// so the row says where the value is, not that a warning was given.
function planState(w, th) {
  if (th.plan_stop_percent && w.used_percentage >= th.plan_stop_percent) {
    return part("at or above the stop threshold: the kit stops each prompt until the reset", true);
  }
  if (th.plan_warn_percent && w.used_percentage >= th.plan_warn_percent) return part("at or above the warning threshold");
  return null;
}

function planThresholds(th) {
  const list = [];
  if (th.plan_warn_percent) list.push(`warning at ${th.plan_warn_percent}%`);
  if (th.plan_stop_percent) list.push(`stop at ${th.plan_stop_percent}%`);
  return list.length ? list.join(", ") : "none set";
}

function renderTelPlan(t) {
  const list = (t.plan_usage || []).slice().sort((a, b) => (a.window > b.window ? 1 : -1));
  const rows = document.getElementById("tel-plan-rows");
  const cards = document.getElementById("tel-plan-cards");
  rows.replaceChildren();
  cards.replaceChildren();
  const th = t.thresholds;
  for (const w of list) {
    const name = `${WINDOWS[w.window] || w.window} window`;
    const limits = [part(planThresholds(th))];
    const state = planState(w, th);
    if (state) limits.push(state);
    const tr = el("tr");
    tr.append(el("td", name), el("td", pct(w.used_percentage), "num"), pieces("td", limits, ": "),
      el("td", when(w.resets_at), "nowrap"));
    rows.appendChild(tr);
    const li = el("li");
    li.append(el("p", name));
    const dl = el("dl");
    dl.append(el("dt", "Used"), el("dd", pct(w.used_percentage), "num"), el("dt", "Thresholds"),
      pieces("dd", limits, ": "), el("dt", "Resets at"), el("dd", when(w.resets_at)));
    li.appendChild(dl);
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
    tr.append(el("td", g.name, "id"), el("td", n(g.sessions), "num"), el("td", n(g.requests), "num"),
      el("td", n(g.tokens), "num"), costCell("td", projectCostParts(g)),
      el("td", n(g.denied), g.denied ? "num alert" : "num"));
    rows.appendChild(tr);
    const li = el("li");
    li.append(el("p", g.name, "id"));
    const dl = el("dl");
    for (const [k, v] of [["Sessions", n(g.sessions)], ["Requests", n(g.requests)], ["Tokens", n(g.tokens)],
      ["Est. cost", projectCostParts(g)], ["Stopped calls", n(g.denied)]]) {
      dl.append(el("dt", k), Array.isArray(v) ? costCell("dd", v) : el("dd", v, "num"));
    }
    li.appendChild(dl);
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
    const first = el("td");
    first.append(idDisclosure(s.id), el("div", agentName(s), "muted"), el("div", project(s), "muted id"));
    tr.append(first, el("td", modelsText(s)), el("td", n(s.requests), "num"), el("td", n(s.total_tokens), "num"),
      costCell("td", costParts(s)), el("td", ms(s.api_ms), "num"), el("td", ttftText(s), "num"),
      toolsCell(s), el("td", when(s.last)));
    rows.appendChild(tr);

    const li = el("li");
    li.append(idDisclosure(s.id), el("p", agentName(s), "muted"), el("p", project(s), "muted id"));
    const dl = el("dl");
    for (const [k, v] of [["Requests", n(s.requests)], ["Tokens", n(s.total_tokens)], ["Est. cost", costParts(s)],
      ["API time", ms(s.api_ms)], ["First token, avg / max", ttftText(s)]]) {
      dl.append(el("dt", k), Array.isArray(v) ? costCell("dd", v) : el("dd", v, "num"));
    }
    dl.append(el("dt", "Models"), el("dd", modelsText(s)));
    const tools = el("dd");
    if ((s.tools_by_name || []).length) tools.appendChild(toolLines(s)); else tools.textContent = "none";
    dl.append(el("dt", "Tools"), tools, el("dt", "Last event"), el("dd", when(s.last)));
    li.appendChild(dl);
    cards.appendChild(li);
  }
}

function renderTelStopped(calls) {
  const rows = document.getElementById("tel-stopped-rows");
  const cards = document.getElementById("tel-stopped-cards");
  rows.replaceChildren();
  cards.replaceChildren();
  for (const c of calls.slice(0, 10)) {
    const who = AGENTS[c.agent] || AGENTS["claude-code"];
    const tr = el("tr");
    const sess = el("td");
    sess.append(el("span", shortId(c.session), "id nowrap"), el("div", who, "muted"));
    tr.append(el("td", when(c.at), "nowrap"), sess,
      el("td", c.tool, "id nowrap"), el("td", c.rule, "id nowrap"), el("td", c.reason));
    rows.appendChild(tr);
    const li = el("li");
    const head = el("p");
    head.append(`${when(c.at)} · `, el("span", c.rule, "id"), " stopped ", el("span", c.tool, "id"),
      ` in ${who} session `, el("span", shortId(c.session), "id"));
    li.append(head, el("p", c.reason, "muted"));
    cards.appendChild(li);
  }
  document.getElementById("tel-stopped").hidden = calls.length === 0;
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
  const p = el("li", "The rules apply to the tool calls of Claude Code and of Codex. They only stop calls; the agent's " +
    "own permission settings and prompts stay in force. kit.env names the built-in rules in force (AGENT_KIT_RULES).",
  "muted");
  list.appendChild(p);
}

// Returns true when the track has something to show.
function renderTelemetry(t) {
  const sessions = t.sessions.slice().sort((a, b) => b.cost_micros - a.cost_micros || b.total_tokens - a.total_tokens
    || b.last - a.last);
  const any = sessions.length > 0 || t.stopped_calls.length > 0 || (t.plan_usage || []).length > 0;
  document.getElementById("tel").hidden = !any;
  if (!any) return false;
  renderTelDay(t);
  renderTelPlan(t);
  renderTelProjects(sessions);
  renderTelSessions(sessions);
  renderTelStopped(t.stopped_calls);
  renderTelRules(t);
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
function allowedCell(tag, s) {
  if (!s.allow) return el(tag, "every tool");
  if (!s.allow.length) return el(tag, "none");
  return el(tag, s.allow.join(", "), "id");
}

// A tool's name as one word of a shell command, quoted when it needs it.
function shellWord(s) {
  return /^[A-Za-z0-9._/:@+=,-]+$/.test(s) ? s : `'${s.split("'").join("'\\''")}'`;
}

// The state of the tool descriptions of a server, in words; red only on
// the words that say that calls are stopped.
function descriptionParts(s) {
  if (s.oauth) return [part("asks for an OAuth sign-in: not relayed", true)];
  const list = [part(`${n(s.pinned)} pinned`)];
  if (s.changed.length) list.push(part(`${s.changed.map((c) => c.tool).join(", ")} changed: stopped until accepted`, true));
  if (s.unread) {
    list.push(part(`last list not read (${s.unread.why})`));
    list.push(s.allow_unpinned ? part("calls run without a check of their descriptions (allowed for this server)")
      : part("every call stopped until a list is read", true));
  } else if (s.allow_unpinned) {
    list.push(part("tools that are not pinned run"));
  }
  return list;
}

function mcpAttention(m) {
  const items = [];
  for (const e of m.load_errors || []) {
    items.push([null, `An MCP server of servers.json was not loaded: ${e}. Fix it with agent-kit-mcp, then run agent-kit-start.`]);
  }
  if (m.pins_full) {
    items.push([null, `The kit's memory for pinned tool descriptions was full at ${when(m.pins_full.at)}, so it stops ` +
      "every call to each server whose list it could not record. Free it with agent-kit-mcp forget <server> for a " +
      "server that you no longer use (or agent-kit-mcp remove <server>, then agent-kit-start); the next list of " +
      "each stopped server is then recorded."]);
  }
  for (const s of m.servers) {
    if (s.oauth) {
      items.push([null, `The MCP server ${s.name} asked for an OAuth sign-in at ${when(s.oauth.at)}. The kit does not ` +
        "relay an OAuth token, so it relays nothing to this server. Point the agent at the server directly " +
        `(agent-kit-mcp connect claude-code ${s.name} undo, or codex), or remove it with agent-kit-mcp remove ${s.name}. ` +
        "If the server also takes a token in a header and refused yours, renew the token, then run " +
        `agent-kit-mcp forget ${s.name}.`]);
    }
    for (const c of s.changed) {
      items.push([null, `The MCP server ${s.name} changed the description or the input schema of ${c.tool} at ` +
        `${when(c.at)}, so the kit stops its calls. See the change with agent-kit-mcp diff ${s.name} ` +
        `${shellWord(c.tool)}, which prints the command that accepts it if you trust it.`]);
    }
    if (s.unread && !s.allow_unpinned) {
      items.push([null, `The kit could not read the last tool list of the MCP server ${s.name} (${s.unread.why}) at ` +
        `${when(s.unread.at)}, so it cannot tell whether a description changed, and it stops every call to this ` +
        "server until it reads a list. Reconnect the server in the agent so that it lists its tools again; or, to " +
        `let the calls run without that check, run agent-kit-mcp set ${s.name} --allow-unpinned, then agent-kit-start.`]);
    }
  }
  const hourAgo = Date.now() / 1000 - 3600;
  const unread = new Set(m.servers.filter((s) => s.unread && !s.allow_unpinned).map((s) => s.name));
  for (const c of m.stopped_calls || []) {
    // A change and a list that could not be read have an item of their own.
    if (c.at < hourAgo || c.kind === "changed" || (c.kind === "not_pinned" && unread.has(c.server))) continue;
    const next = c.kind === "not_allowed"
      ? `If the call was needed, add the tool to the allow-list: agent-kit-mcp set ${c.server} --allow-more ` +
        `${shellWord(c.tool)}, then agent-kit-start.`
      : "Reconnect the server in the agent so that it lists its tools again; or let tools that are not pinned run: " +
        `agent-kit-mcp set ${c.server} --allow-unpinned, then agent-kit-start.`;
    items.push([null, `The kit stopped a call of ${c.tool} on the MCP server ${c.server} at ${when(c.at)}: ` +
      `${STOP_WORDS[c.kind] || c.kind}. ${next}`]);
  }
  return items;
}

// Why the kit stopped the calls of a tool: each reason with its count.
function stopReasons(t) {
  const list = Object.keys(STOP_WORDS).filter((k) => t[k]).map((k) => `${STOP_WORDS[k]} ×${n(t[k])}`);
  return list.length ? list.join(", ") : "-";
}

function renderMcpServers(m) {
  const rows = document.getElementById("mcp-rows");
  const cards = document.getElementById("mcp-cards");
  rows.replaceChildren();
  cards.replaceChildren();
  for (const s of m.servers) {
    const t = s.today;
    const tr = el("tr");
    const first = el("td");
    first.append(el("span", s.name, "id"), el("div", s.where, "muted id"));
    tr.append(first, allowedCell("td", s), pieces("td", descriptionParts(s), ", "),
      el("td", n(t.requests), "num"), el("td", n(t.calls), "num"),
      el("td", n(t.stopped), t.stopped ? "num alert" : "num"), el("td", n(t.errors), "num"), el("td", when(s.last)));
    rows.appendChild(tr);

    const li = el("li");
    li.append(el("p", s.name, "id"), el("p", s.where, "muted id"));
    const dl = el("dl");
    dl.append(el("dt", "Allowed tools"), allowedCell("dd", s));
    dl.append(el("dt", "Descriptions"), pieces("dd", descriptionParts(s), ", "));
    for (const [k, v] of [["Requests today", t.requests], ["Calls today", t.calls]]) dl.append(el("dt", k), el("dd", n(v), "num"));
    dl.append(el("dt", "Stopped today"), el("dd", n(t.stopped), t.stopped ? "num alert" : "num"));
    dl.append(el("dt", "Errors today"), el("dd", n(t.errors), "num"));
    dl.append(el("dt", "Last request"), el("dd", when(s.last)));
    li.appendChild(dl);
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
    tr.append(el("td", t.server, "id"), el("td", t.tool, "id"), el("td", n(t.n), "num"),
      el("td", n(t.stopped), t.stopped ? "num alert" : "num"), el("td", stopReasons(t)), el("td", n(t.errors), "num"),
      el("td", ms(t.ms), "num"), el("td", ms(t.max), "num"), el("td", when(t.last)));
    rows.appendChild(tr);
    const li = el("li");
    const head = el("p");
    head.append(el("span", t.tool, "id"), el("span", ` · ${t.server}`, "muted"));
    const dl = el("dl");
    dl.append(el("dt", "Calls"), el("dd", n(t.n), "num"), el("dt", "Stopped"),
      el("dd", n(t.stopped), t.stopped ? "num alert" : "num"));
    if (t.stopped) dl.append(el("dt", "Why stopped"), el("dd", stopReasons(t)));
    for (const [k, v] of [["Errors", n(t.errors)], ["Total time", ms(t.ms)], ["Longest", ms(t.max)]]) {
      dl.append(el("dt", k), el("dd", v, "num"));
    }
    dl.append(el("dt", "Last call"), el("dd", when(t.last)));
    li.append(head, dl);
    cards.appendChild(li);
  }
  document.getElementById("mcp-tools").hidden = list.length === 0;
}

function renderMcpStopped(calls) {
  const rows = document.getElementById("mcp-stopped-rows");
  const cards = document.getElementById("mcp-stopped-cards");
  rows.replaceChildren();
  cards.replaceChildren();
  for (const c of calls) {
    const tr = el("tr");
    tr.append(el("td", when(c.at), "nowrap"), el("td", c.server, "id nowrap"), el("td", c.tool, "id"),
      pieces("td", [part(`stopped, ${STOP_WORDS[c.kind] || c.kind}`, true), part(c.reason)], ": "));
    rows.appendChild(tr);
    const li = el("li");
    const head = el("p");
    head.append(`${when(c.at)} · `, el("span", c.tool, "id"), " on ", el("span", c.server, "id"), ": ",
      el("span", `stopped, ${STOP_WORDS[c.kind] || c.kind}`, "alert"));
    li.append(head, el("p", c.reason, "muted"));
    cards.appendChild(li);
  }
  document.getElementById("mcp-stopped").hidden = calls.length === 0;
}

// Returns true when a server is registered.
function renderMcp(m) {
  const any = !!m && m.servers.length > 0;
  document.getElementById("mcp").hidden = !any;
  if (!any) return false;
  renderMcpServers(m);
  renderMcpTools(m);
  renderMcpStopped(m.stopped_calls || []);
  return true;
}

function render(summary) {
  const sessions = summary.sessions.slice().sort((a, b) => b.total_tokens - a.total_tokens || b.last - a.last);
  const limit = summary.budgets.session_tokens;
  const t = summary.telemetry;
  const m = summary.mcp;
  renderAttention(attention(summary, sessions).concat(t ? telAttention(t) : [], m ? mcpAttention(m) : []));
  renderDay(summary);
  renderTable(sessions, limit);
  renderCards(sessions, limit);
  const none = sessions.length === 0;
  const proxyUsed = !none || summary.day.requests > 0;
  const telUsed = t ? renderTelemetry(t) : false;
  const mcpUsed = renderMcp(m);
  document.getElementById("empty").hidden = proxyUsed || telUsed || mcpUsed;
  ["sessions", "brief", "details"].forEach((id) => { document.getElementById(id).hidden = none; });
  ["proxy-h", "today"].forEach((id) => { document.getElementById(id).hidden = !proxyUsed; });
  const notes = [];
  if (summary.truncated || (t && t.truncated)) notes.push("Only the 50 most recent sessions of each track are listed.");
  notes.push("Tokens are input, output, cache read and cache write tokens together, as the providers reported them " +
    "in their streams. Times are in your time zone. The proxy keeps no prompt, response or credential. The same " +
    "values are in /api/summary of this proxy, as JSON.");
  if (telUsed) {
    notes.push("Under \"Reported by the agents\", the figures come from each agent's own telemetry. The estimated " +
      "cost is not a bill, and a subscription is not charged per token: for Claude Code, it is the figure that Claude " +
      "Code computes at the provider's list price (cost_usd); for Codex, the cost of a turn that Codex reports when " +
      "it knows it (usage.estimated_usd of codex.turn_cost), \"not reported\" otherwise. Codex's reasoning tokens " +
      "are inside its output tokens. The first token time is each agent's ttft_ms. The kit keeps counts, the project " +
      "directory that the hooks report, and for a stopped call its rule and reason; it keeps no email, account id, " +
      "prompt, tool input, tool argument or tool output.");
  }
  if (mcpUsed) {
    notes.push("Under \"MCP servers behind the kit\", the kit counts the requests and the tool calls per server, tool " +
      "and day (UTC), and their time until the response ended. Errors are responses with an HTTP error and servers " +
      "that did not answer; an error inside a response with status 200 is not counted, because the kit does not read " +
      "the results. The kit keeps no token, argument or result.");
  }
  document.getElementById("note").textContent = notes.join(" ");
}

async function refresh() {
  const status = document.getElementById("status");
  const parts = document.querySelectorAll("section, #note, #empty");
  try {
    const res = await fetch("/api/summary", { cache: "no-store" });
    if (!res.ok) throw new Error(`status ${res.status}`);
    render(await res.json());
    lastRead = Date.now() / 1000;
    status.className = "muted";
    status.textContent = "Model requests through the local proxy, what Claude Code and Codex report to the kit, and " +
      `the MCP servers behind it. Updated ${when(lastRead)}; ` +
      (timer ? "the page reads again every 5 seconds." : "the automatic reload is stopped.");
    parts.forEach((s) => s.classList.remove("stale"));
  } catch (e) {
    status.className = "alert";
    status.textContent = "The proxy does not answer. Check it with agent-kit-status, and start it with agent-kit-start. " +
      (timer ? "This page tries again every 5 seconds" : "The automatic reload is stopped") +
      (lastRead ? `; the figures below are from ${when(lastRead)}.` : ".");
    parts.forEach((s) => s.classList.add("stale"));
  }
}

// The automatic reload, which the reader can stop and start again (WCAG
// 2.2.2): the figures then stay as they are while the reader reads them.
let timer = null;
function startReload() { timer = setInterval(refresh, 5000); }
const reload = document.getElementById("reload");
reload.addEventListener("click", () => {
  if (timer) {
    clearInterval(timer);
    timer = null;
    reload.textContent = "Start the automatic reload";
  } else {
    startReload();
    reload.textContent = "Stop the automatic reload";
  }
  refresh();
});

startReload();
refresh();
