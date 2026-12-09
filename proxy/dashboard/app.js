// Reads /api/summary of this proxy every 5 seconds and fills the page.
// It talks to no other host.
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
  ["refused_other_credential", "a credential that the proxy does not forward"],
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
        `${n(b.session_tokens)}; ${stoppedText(s.refused_budget)} since. ${sessionBudgetAdvice(s)}`]);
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

// --- What Claude Code reports to the kit (the subscription track) ---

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

function modelsText(s) {
  const names = Object.keys(s.models || {}).sort((a, b) => s.models[b] - s.models[a]);
  return names.length ? names.map((m) => `${m} ×${s.models[m]}`).join(", ") : "-";
}

function ttftText(s) { return s.ttft_n ? `${ms(Math.round(s.ttft_ms_sum / s.ttft_n))} / ${ms(s.ttft_max)}` : "-"; }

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
  if (!(s.tools_by_name || []).length) { td.textContent = "-"; return td; }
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
    refused_protobuf: "arrived as protobuf and was not read. Set OTEL_EXPORTER_OTLP_LOGS_PROTOCOL=http/json in " +
      "~/.claude/settings.json (the setup-subscription skill writes it), then start a new session.",
    refused_compressed: "arrived compressed and was not read. Export without compression, then start a new session.",
    refused_invalid: "was not an OTLP/HTTP JSON export of logs and was not read. Check the OTEL_* variables of " +
      "Claude Code.",
  };
  for (const [k, text] of Object.entries(fixes)) {
    const r = (t.refused || {})[k];
    if (r) items.push([null, `Claude Code's telemetry ${text} (${count(r.count, "time", "times")}, the last at ${when(r.at)})`]);
  }
  for (const e of t.rule_load_errors || []) {
    items.push([null, `A rule file or setting was not loaded: ${e}. Fix it, then run agent-kit-start.`]);
  }
  if (!t.hook_endpoint && t.sessions.length) {
    items.push([null, "The hook endpoint is off: kit.env has no AGENT_KIT_HOOK_TOKEN, so no rule or threshold " +
      "applies. Run agent-kit-start, which adds it, then the setup-subscription skill."]);
  }
  if (t.day.prompts_stopped) {
    items.push([null, `The day's stop threshold stopped ${count(t.day.prompts_stopped, "prompt", "prompts")} of ` +
      "Claude Code today. It starts again at midnight UTC; to go on now, raise or clear AGENT_KIT_DAY_STOP_TOKENS " +
      "or AGENT_KIT_DAY_STOP_COST_USD in kit.env and run agent-kit-start."]);
  }
  const hourAgo = Date.now() / 1000 - 3600;
  for (const c of t.stopped_calls || []) {
    if (c.at < hourAgo) continue;
    items.push([{ id: c.session }, `: the rule ${c.rule} stopped a call of the tool ${c.tool} at ${when(c.at)}. ` +
      "Claude was told the reason; if the call was right, change the rule or make the change yourself."]);
  }
  return items;
}

function thresholdText(t) {
  const th = t.thresholds;
  const d = t.day;
  const parts = [];
  if (th.warn_tokens) parts.push(`warning at ${n(th.warn_tokens)} tokens`);
  if (th.warn_cost_micros) parts.push(`warning at ${cost(th.warn_cost_micros)} estimated`);
  if (th.stop_tokens) parts.push(`stop at ${n(th.stop_tokens)} tokens`);
  if (th.stop_cost_micros) parts.push(`stop at ${cost(th.stop_cost_micros)} estimated`);
  if (!parts.length) return "No threshold of the day is set for the prompts.";
  let text = `Thresholds of the day for the prompts: ${parts.join(", ")}.`;
  if (d.warned) text += ` ${count(d.warned, "warning", "warnings")} given.`;
  return text;
}

function renderTelDay(t) {
  const d = t.day;
  const p = document.getElementById("tel-day");
  p.replaceChildren(`${count(d.prompts, "prompt", "prompts")}, ${count(d.requests, "model request", "model requests")}, ` +
    `${n(d.total_tokens)} tokens, an estimated ${cost(d.cost_micros)} at list price; ${count(d.tools, "tool run", "tool runs")}`);
  if (d.denied) p.append(", ", el("span", `${count(d.denied, "tool call", "tool calls")} stopped by the rules`, "alert"));
  if (d.prompts_stopped) p.append(", ", el("span", `${count(d.prompts_stopped, "prompt", "prompts")} stopped`, "alert"));
  if (d.api_errors) p.append(`, ${count(d.api_errors, "API error", "API errors")}`);
  p.append(". ", thresholdText(t));
}

function renderTelProjects(sessions) {
  const groups = new Map();
  for (const s of sessions) {
    const k = project(s);
    const g = groups.get(k) || { name: k, sessions: 0, requests: 0, tokens: 0, cost: 0, denied: 0 };
    g.sessions += 1; g.requests += s.requests; g.tokens += s.total_tokens; g.cost += s.cost_micros; g.denied += s.denied;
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
      el("td", n(g.tokens), "num"), el("td", cost(g.cost), "num"),
      el("td", n(g.denied), g.denied ? "num alert" : "num"));
    rows.appendChild(tr);
    const li = el("li");
    li.append(el("p", g.name, "id"));
    const dl = el("dl");
    for (const [k, v] of [["Sessions", n(g.sessions)], ["Requests", n(g.requests)], ["Tokens", n(g.tokens)],
      ["Est. cost", cost(g.cost)], ["Stopped calls", n(g.denied)]]) dl.append(el("dt", k), el("dd", v, "num"));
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
    first.append(idDisclosure(s.id), el("div", project(s), "muted id"));
    tr.append(first, el("td", modelsText(s)), el("td", n(s.requests), "num"), el("td", n(s.total_tokens), "num"),
      el("td", cost(s.cost_micros), "num"), el("td", ms(s.api_ms), "num"), el("td", ttftText(s), "num"),
      toolsCell(s), el("td", when(s.last)));
    rows.appendChild(tr);

    const li = el("li");
    li.append(idDisclosure(s.id), el("p", project(s), "muted id"));
    const dl = el("dl");
    for (const [k, v] of [["Requests", n(s.requests)], ["Tokens", n(s.total_tokens)], ["Est. cost", cost(s.cost_micros)],
      ["API time", ms(s.api_ms)], ["First token, avg / max", ttftText(s)]]) dl.append(el("dt", k), el("dd", v, "num"));
    dl.append(el("dt", "Models"), el("dd", modelsText(s)));
    const tools = el("dd");
    if ((s.tools_by_name || []).length) tools.appendChild(toolLines(s)); else tools.textContent = "-";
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
  for (const c of calls) {
    const tr = el("tr");
    tr.append(el("td", when(c.at), "nowrap"), el("td", shortId(c.session), "id nowrap"),
      el("td", c.tool, "id nowrap"), el("td", c.rule, "id nowrap"), el("td", c.reason));
    rows.appendChild(tr);
    const li = el("li");
    const head = el("p");
    head.append(`${when(c.at)} · `, el("span", c.rule, "id"), " stopped ", el("span", c.tool, "id"),
      " in session ", el("span", shortId(c.session), "id"));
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
  const p = el("li", "Rules only stop calls; Claude Code's own permission settings and prompts stay in force. " +
    "kit.env names the built-in rules in force (AGENT_KIT_RULES).", "muted");
  list.appendChild(p);
}

// Returns true when the track has something to show.
function renderTelemetry(t) {
  const sessions = t.sessions.slice().sort((a, b) => b.cost_micros - a.cost_micros || b.total_tokens - a.total_tokens
    || b.last - a.last);
  const any = sessions.length > 0 || t.stopped_calls.length > 0;
  document.getElementById("tel").hidden = !any;
  if (!any) return false;
  renderTelDay(t);
  renderTelProjects(sessions);
  renderTelSessions(sessions);
  renderTelStopped(t.stopped_calls);
  renderTelRules(t);
  return true;
}

// --- What Antigravity CLI's hook reports to the kit ---

function agAttention(a) {
  const items = [];
  const hourAgo = Date.now() / 1000 - 3600;
  for (const c of a.stopped_calls || []) {
    if (c.at < hourAgo) continue;
    items.push([{ id: c.session }, `: the rule ${c.rule} stopped a call of the tool ${c.tool} of Antigravity CLI at ` +
      `${when(c.at)}. The agent was told the reason. If the call was right, change the rule or make the change ` +
      "yourself."]);
  }
  return items;
}

function agToolLines(s) {
  const ul = el("ul", undefined, "tools");
  for (const t of s.tools_by_name || []) {
    const line = [part(`${t.name}: ${count(t.n, "call", "calls")}`)];
    if (t.denied) line.push(part(`${n(t.denied)} stopped by a rule of the kit`, true));
    ul.appendChild(pieces("li", line, ", "));
  }
  return ul;
}

// The sessions whose list of tools is open, kept across the redraws.
const agOpenTools = new Set();

function agToolsCell(s) {
  const td = el("td");
  if (!(s.tools_by_name || []).length) { td.textContent = "-"; return td; }
  const d = el("details");
  d.open = agOpenTools.has(s.id);
  d.addEventListener("toggle", () => { if (d.open) agOpenTools.add(s.id); else agOpenTools.delete(s.id); });
  d.append(el("summary", count(s.tools_by_name.length, "tool", "tools")), agToolLines(s));
  td.appendChild(d);
  return td;
}

function renderAgDay(a) {
  const p = document.getElementById("ag-day");
  p.replaceChildren(`${count(a.day.calls, "tool call", "tool calls")}`);
  if (a.day.denied) p.append(", ", el("span", `${count(a.day.denied, "call", "calls")} stopped by the rules`, "alert"));
  else p.append(", none stopped by the rules");
  p.append(".");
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
    const tr = el("tr");
    const first = el("td");
    first.append(idDisclosure(s.id), el("div", s.project || "project not reported", "muted id"));
    tr.append(first, el("td", n(s.calls), "num"), el("td", n(s.denied), s.denied ? "num alert" : "num"), agToolsCell(s),
      el("td", when(s.last)));
    rows.appendChild(tr);

    const li = el("li");
    li.append(idDisclosure(s.id), el("p", s.project || "project not reported", "muted id"));
    // The counts in a grid of fixed columns, so that they line up from card
    // to card; the tools and the time, whose width varies, under it.
    const figures = el("dl", undefined, "figures");
    figures.append(el("dt", "Tool calls"), el("dd", n(s.calls), "num"));
    figures.append(el("dt", "Stopped by a rule"), el("dd", n(s.denied), s.denied ? "num alert" : "num"));
    const rest = el("dl", undefined, "stacked");
    const tools = el("dd");
    if ((s.tools_by_name || []).length) tools.appendChild(agToolLines(s)); else tools.textContent = "-";
    rest.append(el("dt", "Tools"), tools, el("dt", "Last call"), el("dd", when(s.last)));
    li.append(figures, rest);
    cards.appendChild(li);
  }
}

function renderAgStopped(calls) {
  const rows = document.getElementById("ag-stopped-rows");
  const cards = document.getElementById("ag-stopped-cards");
  rows.replaceChildren();
  cards.replaceChildren();
  for (const c of calls) {
    const tr = el("tr");
    tr.append(el("td", when(c.at), "nowrap"), el("td", shortId(c.session), "id nowrap"),
      el("td", c.tool, "id nowrap"), el("td", c.rule, "id nowrap"), el("td", c.reason));
    rows.appendChild(tr);
    const li = el("li");
    const head = el("p");
    head.append(`${when(c.at)} · `, el("span", c.rule, "id"), " stopped ", el("span", c.tool, "id"),
      " in session ", el("span", shortId(c.session), "id"));
    li.append(head, el("p", c.reason, "muted"));
    cards.appendChild(li);
  }
  document.getElementById("ag-stopped").hidden = calls.length === 0;
}

// Returns true when Antigravity CLI's hook has reported a call.
function renderAntigravity(a, t) {
  const any = !!a && (a.sessions.length > 0 || a.stopped_calls.length > 0);
  document.getElementById("ag").hidden = !any;
  if (!any) return false;
  const sessions = a.sessions.slice().sort((x, y) => y.calls - x.calls || y.last - x.last);
  renderAgDay(a);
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
  const a = summary.antigravity;
  renderAttention(attention(summary, sessions).concat(t ? telAttention(t) : [], a ? agAttention(a) : [],
    m ? mcpAttention(m) : []));
  renderDay(summary);
  renderTable(sessions, limit);
  renderCards(sessions, limit);
  const none = sessions.length === 0;
  const proxyUsed = !none || summary.day.requests > 0;
  const telUsed = t ? renderTelemetry(t) : false;
  const agUsed = renderAntigravity(a, t);
  const mcpUsed = renderMcp(m);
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
    notes.push("Under \"Reported by Claude Code\", the figures come from Claude Code's own telemetry. The estimated " +
      "cost is the figure that Claude Code computes at the provider's list price (cost_usd): it is not a bill, and a " +
      "subscription is not charged per token. The first token time is Claude Code's ttft_ms. The kit keeps counts, " +
      "the project directory that the hooks report, and for a stopped call its rule and reason; it keeps no email, " +
      "account id, prompt or tool input.");
  }
  if (agUsed) {
    notes.push("Under \"Reported by Antigravity CLI\", the figures come from the CLI's PreToolUse hook: each call " +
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
  notes.push("The same figures are in /api/summary as JSON.");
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
    status.textContent = "Model requests through the local proxy, what Claude Code and Antigravity CLI report to the " +
      "kit, and the MCP servers behind it. " +
      `Updated ${when(lastRead)}; the page reads again every 5 seconds.`;
    parts.forEach((s) => s.classList.remove("stale"));
  } catch (e) {
    status.className = "alert";
    status.textContent = "The proxy does not answer. Check it with agent-kit-status, and start it with agent-kit-start. " +
      "This page tries again every 5 seconds" + (lastRead ? `; the figures below are from ${when(lastRead)}.` : ".");
    parts.forEach((s) => s.classList.add("stale"));
  }
}

refresh();
setInterval(refresh, 5000);
