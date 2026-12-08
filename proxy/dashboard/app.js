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

// What an error status of a provider means, and what to do about it.
function upstreamAdvice(status) {
  if (status === 401 || status === 403) return "The provider refused the API key: check the key in the agent's environment";
  if (status === 429) return "The provider's rate limit for this key: the agent waits and retries";
  if (status === 529 || status === 503) return "The provider is overloaded: the agent retries; if it goes on, check the provider's status page";
  if (status >= 500) return "An error of the provider or of the connection to it: the agent retries; if it goes on, check the provider's status page";
  return "The provider refused the request: the agent shows the provider's message";
}

function keyVariable(provider) {
  return provider === "openai" ? "OPENAI_API_KEY (and start Codex with --profile agent-kit)" : "ANTHROPIC_API_KEY";
}

function el(tag, text, className) {
  const e = document.createElement(tag);
  if (text !== undefined) e.textContent = text;
  if (className) e.className = className;
  return e;
}

function budgetText(s, limit) {
  if (!limit) return "not set";
  let t = `${n(s.budget_used)} of ${n(limit)}`;
  if (s.stopped_by === "session") t += `, stopped ${when(s.stopped_at)}`;
  return t;
}

function errorsText(s) {
  if (!s.upstream_errors) return "none";
  return `${n(s.upstream_errors)}, last ${s.error_status} at ${when(s.error_at)}`;
}

function requestsText(s) {
  const parts = [`${n(s.forwarded)} forwarded`];
  if (s.refused_budget) parts.push(`${n(s.refused_budget)} stopped by a budget`);
  if (s.refused_credential) parts.push(`${n(s.refused_credential)} refused, no API key`);
  if (s.refused_request) parts.push(`${n(s.refused_request)} refused, not supported`);
  return `${n(s.requests)}: ${parts.join(", ")}`;
}

function kindsText(s) {
  return `${n(s.input_tokens)} input, ${n(s.output_tokens)} output, ${n(s.cache_read_tokens)} cache read, ` +
    `${n(s.cache_write_tokens)} cache write`;
}

function sourceText(s) {
  return s.forwarded ? `${s.provider}, ${s.model || "model not reported"}` : `${s.provider}, no request reached the provider`;
}

// One item per thing that stops or fails the agent, with what to do next.
function attention(summary) {
  const items = [];
  const b = summary.budgets;
  if (b.day_tokens && b.day_used >= b.day_tokens) {
    items.push(`Every session is stopped by the day budget: ${n(b.day_used)} of ${n(b.day_tokens)} tokens today. ` +
      `It starts again at ${when(b.day_resets_at)}; to go on now, raise AGENT_KIT_BUDGET_DAY_TOKENS in kit.env and run agent-kit-start.`);
  }
  for (const s of summary.sessions) {
    if (s.stopped_by === "session") {
      items.push([s.id, ` was stopped by its session budget at ${when(s.stopped_at)} (${n(s.budget_used)} of ${n(b.session_tokens)} tokens; ` +
        `${count(s.refused_budget, "request", "requests")} refused since). Start a new session, or raise AGENT_KIT_BUDGET_SESSION_TOKENS in kit.env and run agent-kit-start.`]);
    }
    if (s.upstream_errors) {
      items.push([s.id, `: ${s.provider} answered ${s.error_status} at ${when(s.error_at)} (${count(s.upstream_errors, "error", "errors")}). ` +
        `${upstreamAdvice(s.error_status)}.`]);
    }
    if (s.refused_credential) {
      items.push([s.id, `: ${count(s.refused_credential, "request", "requests")} refused for want of an API key of ${s.provider} ` +
        `(no key, or a subscription sign-in, which the proxy never relays). Set ${keyVariable(s.provider)} and start a new session.`]);
    }
  }
  return items;
}

function renderAttention(items) {
  const list = document.getElementById("attention-list");
  list.replaceChildren();
  for (const item of items) {
    const li = el("li");
    if (Array.isArray(item)) {
      li.append("Session ", el("span", item[0], "id"), item[1]);
    } else {
      li.textContent = item;
    }
    list.appendChild(li);
  }
  document.getElementById("attention").hidden = items.length === 0;
}

function renderDay(summary) {
  const d = summary.day;
  const b = summary.budgets;
  document.getElementById("today-h").textContent = `Today (${d.date}, UTC)`;
  const parts = [
    `${n(d.total_tokens)} tokens in ${n(d.requests)} requests: ${n(d.forwarded)} forwarded, ` +
      `${n(d.refused_budget)} stopped by a budget, ${n(d.refused_credential)} refused for want of an API key; ` +
      `the providers answered ${n(d.upstream_errors)} with an error.`,
  ];
  if (b.day_tokens) {
    parts.push(`Day budget: ${n(b.day_used)} of ${n(b.day_tokens)} tokens; it starts again at ${when(b.day_resets_at)}.`);
  } else {
    parts.push("No day budget is set.");
  }
  document.getElementById("day").textContent = parts.join(" ");
}

function renderTable(sessions, limit) {
  const rows = document.getElementById("rows");
  rows.replaceChildren();
  for (const s of sessions) {
    const tr = el("tr");
    const first = el("td");
    first.append(el("div", s.id, "id"), el("div", sourceText(s), "muted"));
    tr.append(
      first, el("td", n(s.total_tokens), "num"),
      el("td", budgetText(s, limit), s.stopped_by === "session" ? "alert" : ""),
      el("td", errorsText(s), s.upstream_errors ? "alert" : ""),
      el("td", requestsText(s)), el("td", kindsText(s)), el("td", when(s.last)),
    );
    rows.appendChild(tr);
  }
}

function briefText(s, limit) {
  const parts = [`${n(s.total_tokens)} tokens`];
  if (limit) parts.push(s.stopped_by === "session" ? `stopped by its budget ${when(s.stopped_at)}` : `budget ${n(s.budget_used)} of ${n(limit)}`);
  parts.push(s.upstream_errors ? `${count(s.upstream_errors, "error", "errors")}, last ${s.error_status}` : "no errors");
  return parts.join(" · ");
}

// Narrow screens: one line per session first, then the counters of each.
function renderCards(sessions, limit) {
  const brief = document.getElementById("brief-list");
  const cards = document.getElementById("cards");
  brief.replaceChildren();
  cards.replaceChildren();
  for (const s of sessions) {
    const alert = s.stopped_by === "session" || s.upstream_errors;
    const item = el("li");
    item.append(el("p", s.id, "id"), el("p", briefText(s, limit), alert ? "alert" : ""));
    brief.appendChild(item);

    const li = el("li");
    li.append(el("p", s.id, "id"), el("p", sourceText(s), "muted"));
    const dl = el("dl");
    const details = [
      ["Requests", requestsText(s)],
      ["Input", n(s.input_tokens)], ["Output", n(s.output_tokens)],
      ["Cache read", n(s.cache_read_tokens)], ["Cache write", n(s.cache_write_tokens)],
      ["Last request", when(s.last)],
    ];
    for (const [k, v] of details) dl.append(el("dt", k), el("dd", v));
    li.appendChild(dl);
    cards.appendChild(li);
  }
}

function render(summary) {
  const sessions = summary.sessions.slice().sort((a, b) => b.total_tokens - a.total_tokens || b.last - a.last);
  const limit = summary.budgets.session_tokens;
  renderAttention(attention(summary));
  renderDay(summary);
  renderTable(sessions, limit);
  renderCards(sessions, limit);
  document.getElementById("empty").hidden = sessions.length > 0;
  document.getElementById("table").hidden = sessions.length === 0;
  document.getElementById("brief").hidden = sessions.length === 0;
  document.getElementById("details").hidden = sessions.length === 0;
  const notes = [];
  if (summary.truncated) notes.push("Only the 50 most recent sessions are listed.");
  notes.push("Tokens are input, output and prompt-cache tokens together, as the providers reported them in their streams; " +
    "the proxy keeps no prompt, response or credential.");
  document.getElementById("note").textContent = notes.join(" ");
}

async function refresh() {
  const status = document.getElementById("status");
  const sections = document.querySelectorAll("section");
  try {
    const res = await fetch("/api/summary", { cache: "no-store" });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    render(await res.json());
    lastRead = Date.now() / 1000;
    status.className = "muted";
    status.textContent = `Model requests that went through the local proxy. Updated ${when(lastRead)}; it reads again every 5 seconds.`;
    sections.forEach((s) => s.classList.remove("stale"));
  } catch (e) {
    status.className = "alert";
    status.textContent = lastRead
      ? `Not updated since ${when(lastRead)}: the proxy did not answer (${e.message}). The figures below are from that time.`
      : `The proxy did not answer (${e.message}). Start it with agent-kit-start.`;
    sections.forEach((s) => s.classList.add("stale"));
  }
}

refresh();
setInterval(refresh, 5000);
