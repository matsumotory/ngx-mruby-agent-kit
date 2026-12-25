// Tests of the dashboard's script (proxy/dashboard/app.js) in Node, with no
// browser and no package: a small stand-in for the DOM, a clock that the
// test moves, and a fetch that answers /api/summary from a fixture and
// counts the requests. Each case runs the real script on the elements of
// the real index.html.
//
//     node test/dashboard_test.js [DASHBOARD_DIR]
//
// test/run.sh runs it in the node image. No proxy, provider or agent is
// called.
"use strict";
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const DIR = process.argv[2] || path.join(__dirname, "..", "proxy", "dashboard");
const SCRIPT = fs.readFileSync(path.join(DIR, "app.js"), "utf8");
const PAGE = fs.readFileSync(path.join(DIR, "index.html"), "utf8");

const failures = [];
function check(cond, name, detail) {
  if (cond) console.log(`ok - ${name}`);
  else { console.log(`not ok - ${name}${detail === undefined ? "" : ` ${detail}`}`); failures.push(name); }
}

// --- A stand-in for the DOM: the parts that app.js uses.

class Node {
  constructor(tag) {
    this.tagName = tag.toUpperCase();
    this.children = [];
    this.parentNode = null;
    this.hidden = false;
    this.dataset = {};
    this.style = {};
    this.attributes = {};
    this.className = "";
    this.listeners = {};
    this.open = false;
    this.ownText = "";
  }
  get firstChild() { return this.children[0] || null; }
  get textContent() {
    return this.ownText + this.children.map((c) => (typeof c === "string" ? c : c.textContent)).join("");
  }
  set textContent(t) { this.clear(); this.ownText = String(t); }
  clear() {
    for (const c of this.children) if (typeof c !== "string") c.parentNode = null;
    this.children = [];
    this.ownText = "";
  }
  append(...xs) {
    for (const x of xs) {
      if (typeof x !== "string") {
        if (x.parentNode) x.parentNode.children = x.parentNode.children.filter((c) => c !== x);
        x.parentNode = this;
      }
      this.children.push(x);
    }
  }
  appendChild(x) { this.append(x); return x; }
  replaceChildren(...xs) { this.clear(); this.append(...xs); }
  setAttribute(k, v) { this.attributes[k] = String(v); }
  addEventListener(type, f) { (this.listeners[type] = this.listeners[type] || []).push(f); }
  dispatch(type) { for (const f of this.listeners[type] || []) f({ type, target: this }); }
  focus() { this.ownerDocument.activeElement = this; }
  // Every element below this one, in document order.
  all() {
    const out = [];
    for (const c of this.children) if (typeof c !== "string") out.push(c, ...c.all());
    return out;
  }
  // Whether this element is in the page (its root is the body).
  connected() {
    let e = this;
    while (e.parentNode) e = e.parentNode;
    return e === this.ownerDocument.body;
  }
}

function makePage(storage) {
  const doc = { title: "", activeElement: null, byId: {} };
  doc.body = new Node("body");
  doc.body.ownerDocument = doc;
  doc.activeElement = doc.body;
  doc.createElement = (tag) => { const e = new Node(tag); e.ownerDocument = doc; return e; };
  // The elements of index.html that have an id, under the body. Their
  // nesting is not needed: the script reaches them by id.
  for (const m of PAGE.matchAll(/<(\w+)\b([^>]*)\bid="([^"]+)"([^>]*)>/g)) {
    const e = doc.createElement(m[1]);
    e.id = m[3];
    e.hidden = /\bhidden\b/.test(m[2] + m[4]);
    const text = PAGE.slice(m.index + m[0].length).match(/^([^<]*)/)[1];
    if (text.trim()) e.ownText = text;
    doc.body.appendChild(e);
    doc.byId[e.id] = e;
  }
  doc.getElementById = (id) => doc.byId[id] || null;
  const store = new Map(Object.entries(storage || {}));
  const localStorage = {
    getItem: (k) => (store.has(k) ? store.get(k) : null),
    setItem: (k, v) => store.set(k, String(v)),
    removeItem: (k) => store.delete(k),
  };
  return { doc, store, localStorage };
}

// --- A clock that the test moves, with the timers of the script.

function makeClock(start) {
  const clock = { now: start, timers: [], seq: 0 };
  clock.setTimeout = (f, ms) => { const id = ++clock.seq; clock.timers.push({ id, at: clock.now + ms, f }); return id; };
  clock.setInterval = (f, ms) => {
    const id = ++clock.seq;
    const t = { id, at: clock.now + ms, f, every: ms };
    clock.timers.push(t);
    return id;
  };
  clock.clearTimeout = (id) => { clock.timers = clock.timers.filter((t) => t.id !== id); };
  return clock;
}

const settle = () => new Promise((r) => setImmediate(r));

// Moves the clock forward by ms, firing the timers that fall due, in order,
// and letting the promises of each settle.
async function advance(clock, ms) {
  const end = clock.now + ms;
  for (;;) {
    clock.timers.sort((a, b) => a.at - b.at || a.id - b.id);
    const t = clock.timers[0];
    if (!t || t.at > end) break;
    clock.now = t.at;
    if (t.every) t.at += t.every; else clock.timers.shift();
    t.f();
    for (let i = 0; i < 5; i++) await settle();
  }
  clock.now = end;
  for (let i = 0; i < 5; i++) await settle();
}

// --- The fixture of /api/summary, with times relative to now (seconds).

function summary(now, over) {
  const day0 = now - (now % 86400);
  const s = {
    generated_at: now,
    budgets: { day_tokens: 100000, day_used: 1348, day_starts_at: day0, day_resets_at: day0 + 86400, session_tokens: 1000 },
    day: { date: "d", total_tokens: 1348, requests: 9, forwarded: 6, refused_budget: 1, refused_no_key: 1,
      refused_sign_in: 1, upstream_errors: 2 },
    truncated: false,
    sessions: [
      { id: "6f1c2d3e-aaaa-bbbb-cccc-1234567890ab", provider: "anthropic", forwarded: 3, model: "claude-test",
        total_tokens: 1004, input_tokens: 40, output_tokens: 7, cache_read_tokens: 917, cache_write_tokens: 40,
        requests: 5, budget_used: 1004, upstream_errors: 1, errors_by_status: { 429: 1 }, error_at: now - 100,
        last: now - 120 },
      { id: "sess-two", provider: "openai", forwarded: 3, model: "gpt-test", total_tokens: 344, input_tokens: 7,
        output_tokens: 4, cache_read_tokens: 333, cache_write_tokens: 0, requests: 4, budget_used: 344,
        upstream_errors: 1, errors_by_status: { 529: 1 }, error_at: now - 300, last: now - 60 },
    ],
    telemetry: {
      truncated: false, hook_endpoint: true, rule_load_errors: [], refused: {},
      day: { date: "d", prompts: 12, requests: 30, total_tokens: 52340, cost_micros: 412345, tools: 41, denied: 15,
        prompts_stopped: 0, api_errors: 1, warned: 1 },
      thresholds: { warn_tokens: 5000, warn_cost_micros: 0, stop_tokens: 0, stop_cost_micros: 500000 },
      rules: [{ name: "no-push-to-main", summary: "stops a git push to main", source: "builtin", in_force: true }],
      sessions: [
        { id: "0b9a8c7d-1111-2222-3333-444455556666", project: "/w/app", models: { "claude-test": 20 }, requests: 24,
          total_tokens: 41000, cost_micros: 333000, api_ms: 84000, api_timed: 24, ttft_n: 24, ttft_ms_sum: 24000, ttft_max: 2400,
          tools: 30, tool_ms: 12500, denied: 2, last: now - 30,
          tools_by_name: [{ name: "Bash", n: 20, ms: 9000, denied: 2 }, { name: "Read", n: 10, ms: 900 }] },
      ],
      // 15 stops of one rule and tool in one session, 5 in the last hour.
      stopped_calls: Array.from({ length: 15 }, (_, i) => ({
        at: now - 400 - i * 700, session: "0b9a8c7d-1111-2222-3333-444455556666", tool: "Bash",
        rule: "no-push-to-main", reason: `reason ${i}`,
      })),
    },
    mcp: {
      pins_full: null, load_errors: [],
      servers: [{ name: "docs", where: "https://docs.example", allow: null, allow_unpinned: false, pinned: 4,
        changed: [], oauth: null, unread: null,
        today: { requests: 14, lists: 2, calls: 9, errors: 0, stopped: 12 }, last: now - 50 }],
      tools: [{ server: "docs", tool: "search_docs", n: 7, ms: 1400, max: 900, errors: 0, stopped: 12, last: now - 50,
        not_allowed: 12, changed: 0, not_pinned: 0 }],
      // 12 stops, newest last in the list as the ring may hold them.
      stopped_calls: Array.from({ length: 12 }, (_, i) => ({
        at: now - 5000 + i * 10, server: "docs", tool: "search_docs", kind: "not_allowed",
        reason: `not allowed ${i}`, seq: i,
      })),
    },
  };
  return over ? over(s) : s;
}

// Runs the script on a new page. answer(path) gives what /api/summary
// returns: an object, a number (an HTTP status), or "hang".
function load({ storage, answer }) {
  const clock = makeClock(Date.UTC(2026, 11, 9, 3, 0, 0));
  const page = makePage(storage);
  const env = { requests: 0, answer };
  class FakeDate extends Date {
    constructor(...a) { if (a.length) super(...a); else super(clock.now); }
    static now() { return clock.now; }
  }
  const fetch = (url, opts) => {
    env.requests += 1;
    return Promise.resolve().then(() => {
      const a = env.answer(url);
      if (a === "hang") {
        return new Promise((_, reject) => {
          opts.signal.addEventListener("abort", () => reject(new Error("aborted")));
        });
      }
      if (typeof a === "number") return { ok: false, status: a, json: () => Promise.resolve({}) };
      return { ok: true, status: 200, json: () => Promise.resolve(a) };
    });
  };
  const context = {
    document: page.doc, localStorage: page.localStorage, fetch, Date: FakeDate, Intl, Math, Number, Object,
    Array, Set, Map, String, JSON, Promise, Error, AbortController,
    setTimeout: clock.setTimeout, clearTimeout: clock.clearTimeout, setInterval: clock.setInterval,
    clearInterval: clock.clearTimeout, console,
  };
  vm.createContext(context);
  vm.runInContext(SCRIPT, context, { filename: "app.js" });
  return { clock, page, env, doc: page.doc, el: (id) => page.doc.getElementById(id) };
}

const fixture = (p) => p.clock && summary(Math.floor(p.clock.now / 1000));

(async () => {
  // --- The automatic reload, its control and the saved choice (WCAG 2.2.2)
  {
    const p = load({ answer: () => fixture(p) });
    await advance(p.clock, 0);
    check(p.env.requests === 1, "the page reads the values once when it opens", p.env.requests);
    await advance(p.clock, 5000);
    check(p.env.requests === 2, "it reads them again after 5 seconds", p.env.requests);
    check(p.el("reload").textContent === "Stop automatic reload" && p.el("read-now").hidden,
      "the button under the title says that it stops the reload; Read now is hidden while the reload runs");
    p.el("reload").dispatch("click");
    await advance(p.clock, 30000);
    check(p.env.requests === 2, "after Stop automatic reload, no request in 30 seconds", p.env.requests);
    check(p.el("reload").textContent === "Resume automatic reload" && !p.el("read-now").hidden,
      "the button then says Resume automatic reload, and Read now is shown");
    check(p.el("live").textContent.includes("Automatic reload is stopped."), "the status region says that the reload is stopped",
      p.el("live").textContent);
    check(p.el("time").textContent.includes("read again when you choose Read now"), "the line says how the values are read again",
      p.el("time").textContent);
    check(!p.el("time").textContent.includes("old"), "values are not called old while the reload is stopped");
    check(p.page.store.get("ngx-mruby-agent-kit.reload") === "off", "the choice is saved in the local storage");
    p.el("read-now").dispatch("click");
    await advance(p.clock, 0);
    check(p.env.requests === 3, "Read now reads once", p.env.requests);
    await advance(p.clock, 20000);
    check(p.env.requests === 3, "and the reload stays stopped after it", p.env.requests);
    p.el("reload").dispatch("click");
    await advance(p.clock, 0);
    check(p.env.requests === 4, "Resume automatic reload reads at once", p.env.requests);
    await advance(p.clock, 10000);
    check(p.env.requests === 6, "and every 5 seconds after it", p.env.requests);
    check(!p.page.store.has("ngx-mruby-agent-kit.reload"), "resuming removes the saved choice");
  }
  {
    const p = load({ storage: { "ngx-mruby-agent-kit.reload": "off" }, answer: () => fixture(p) });
    await advance(p.clock, 30000);
    check(p.env.requests === 1, "with the choice saved, a new page reads once and then waits for the reader", p.env.requests);
    check(p.el("reload").textContent === "Resume automatic reload", "and its button says Resume automatic reload");
  }

  // --- The line under the title, the page title and the status region
  {
    const p = load({ answer: () => fixture(p) });
    await advance(p.clock, 0);
    const items = p.el("attention-list").children;
    const live = p.el("live").textContent;
    const m = live.match(/^(\d+) items need attention\./);
    check(m && Number(m[1]) === items.length, "the status region says how many items need attention", live);
    check(p.doc.title === `${items.length} items need attention — ngx-mruby-agent-kit`, "and so does the page title", p.doc.title);
    check(/^Values read at .+; read again every 5 seconds\.$/.test(p.el("time").textContent), "the line says when the values were read",
      p.el("time").textContent);
    // The values are old when no new values came for twice the interval.
    p.env.answer = () => "hang";
    await advance(p.clock, 11000);
    check(p.el("time").textContent.includes("(old: no new values since then)"), "values are called old after 10 seconds without new ones",
      p.el("time").textContent);
    await advance(p.clock, 15000);
    check(p.el("live").textContent.startsWith("Error: The proxy does not answer."), "a reading that hangs counts as failed",
      p.el("live").textContent);
    p.env.answer = () => 502;
    await advance(p.clock, 5000);
    check(p.doc.title.startsWith("Proxy does not answer") && p.el("time").textContent.includes("tries again every 5 seconds"),
      "when the proxy answers 502, the title and the line say so");
    p.el("reload").dispatch("click");
    check(p.el("time").textContent.includes("Read now tries again"), "with the reload stopped, the line says that Read now tries again",
      p.el("time").textContent);
  }

  // --- Needs attention: state words, the provider errors, grouped stops
  {
    const p = load({ answer: () => fixture(p) });
    await advance(p.clock, 0);
    const texts = p.el("attention-list").children.map((li) => li.textContent);
    check(texts.every((t) => t.startsWith("Error: ") || t.startsWith("Warning: ")), "every item starts with Error: or Warning:");
    const firstWarning = texts.findIndex((t) => t.startsWith("Warning: "));
    check(firstWarning > 0 && texts.slice(firstWarning).every((t) => t.startsWith("Warning: ")), "errors come before warnings");
    check(texts.some((t) => t.startsWith("Error: ") && t.includes("429 (rate limit)") && t.includes("spend limit")),
      "a 429 of the provider is an error, with advice that names spend limits", texts.find((t) => t.includes("429")));
    check(texts.some((t) => t.startsWith("Warning: ") && t.includes("529 (overloaded)")), "a 529 of the provider is a warning");
    const red = p.el("attention-list").all().filter((e) => /\bstate\b/.test(e.className));
    check(red.every((e) => e.className === `state ${e.textContent === "Error:" ? "error" : "warning"}`),
      "the state class follows the state word");
    const stops = texts.filter((t) => t.includes("stopped") && t.includes("Bash"));
    check(stops.length === 1 && stops[0].includes("stopped 5 calls of the tool Bash in the last hour"),
      "recent stops of one rule and tool in one session are one item with their count", JSON.stringify(stops));
    const mcp = texts.filter((t) => t.includes("search_docs"));
    check(mcp.length === 0, "MCP stops older than an hour are not items");
  }
  {
    // The calls whose input the kit could not read in full are counted in
    // the line of the day, and those that a rule could not judge are an item
    // for an hour.
    const p = load({ answer: () => summary(Math.floor(p.clock.now / 1000), (s) => {
      Object.assign(s.telemetry.day, { input_unread: 3, input_unjudged: 2, input_unjudged_at: s.generated_at - 120 });
      s.antigravity = { truncated: false, day: { date: "d", calls: 21, denied: 0, input_unread: 1, input_unjudged: 1,
        input_unjudged_at: s.generated_at - 4000 }, sessions: [{ id: "a", project: null, calls: 21, denied: 0,
        first: s.generated_at - 5000, last: s.generated_at - 60, tools_by_name: [] }], stopped_calls: [] };
      return s;
    }) });
    await advance(p.clock, 0);
    const texts = p.el("attention-list").children.map((li) => li.textContent).filter((t) => t.includes("could not judge"));
    check(texts.length === 1 && texts[0].startsWith("Warning: ") && texts[0].includes("2 tool calls of Claude Code"),
      "calls that a rule could not judge are one item for an hour, with their count and agent", JSON.stringify(texts));
    check(p.el("tel-day-more").textContent.includes("could not read the whole input of 3 tool calls"),
      "the line of the day counts the calls whose input the kit could not read in full", p.el("tel-day-more").textContent);
    check(p.el("ag-day").textContent.includes("could not read the whole input of 1 tool call."),
      "and so does the line of Antigravity CLI's day", p.el("ag-day").textContent);
  }
  {
    const p = load({ answer: () => fixture(p) });
    await advance(p.clock, 0);
    check(!p.el("tel-day-more").textContent.includes("could not read"), "without such a call, the line of the day does not mention them",
      p.el("tel-day-more").textContent);
  }
  {
    // The list of stops is full (20) and all of it is recent: older stops may
    // be missing from it, so the count is "at least".
    const p = load({ answer: () => summary(Math.floor(p.clock.now / 1000), (s) => {
      s.mcp.stopped_calls = Array.from({ length: 20 }, (_, i) => ({ at: s.generated_at - 100 - i, server: "docs",
        tool: "search_docs", kind: "not_allowed", reason: "r", seq: i }));
      return s;
    }) });
    await advance(p.clock, 0);
    const texts = p.el("attention-list").children.map((li) => li.textContent).filter((t) => t.includes("search_docs"));
    check(texts.length === 1 && texts[0].includes("stopped at least 20 calls of the tool search_docs"),
      "a full list of recent stops is counted as at least its length", JSON.stringify(texts));
  }

  {
    // A list of tools that the kit could not read: what the user does next.
    const p = load({ answer: () => summary(Math.floor(p.clock.now / 1000), (s) => {
      s.mcp.servers[0].unread = { at: s.generated_at - 60, why: "an event larger than the kit reads" };
      return s;
    }) });
    await advance(p.clock, 0);
    const texts = p.el("attention-list").children.map((li) => li.textContent).filter((t) => t.includes("could not read"));
    check(texts.length === 1 && texts[0].startsWith("Error: ") && texts[0].includes("an event larger than the kit reads")
      && texts[0].includes("agent-kit-mcp clear docs") && texts[0].includes("every session"),
      "a list that the kit could not read is an error that names the command that ends the stop", JSON.stringify(texts));
    check(!p.el("mcp-rows").children[0].textContent.includes("control characters"), "no word of names without control characters");
    check(p.el("mcp-rows").children[0].textContent.includes("every call stopped until agent-kit-mcp clear docs"),
      "the server's row says until when its calls are stopped", p.el("mcp-rows").children[0].textContent);
  }

  for (const [age, items] of [[60, 1], [3700, 0]]) {
    const p = load({ answer: () => summary(Math.floor(p.clock.now / 1000), (s) => {
      s.mcp.servers[0].kept_back = { at: s.generated_at - age, why: "answered 200 with text/html instead of JSON" };
      return s;
    }) });
    await advance(p.clock, 0);
    const texts = p.el("attention-list").children.map((li) => li.textContent).filter((t) => t.includes("text/html"));
    check(texts.length === items && texts.every((t) => t.startsWith("Warning: ") && t.includes("agent-kit-mcp url docs")),
      items ? "a response that the kit did not pass on in the last hour is a warning with its reason"
        : "one that is older than an hour is not", JSON.stringify(texts));
  }
  {
    const p = load({ answer: () => summary(Math.floor(p.clock.now / 1000), (s) => {
      s.mcp.servers[0].odd_names = { at: s.generated_at - 60, count: 2 };
      return s;
    }) });
    await advance(p.clock, 0);
    check(p.el("mcp-rows").children[0].textContent.includes("2 not pinned: control characters in the name"),
      "the server's row counts the tools that are not pinned for their name", p.el("mcp-rows").children[0].textContent);
  }

  // --- Records: newest first, ten at most, and what /api/summary has
  {
    const p = load({ answer: () => fixture(p) });
    await advance(p.clock, 0);
    const tel = p.el("tel-stopped-rows").children;
    check(tel.length === 10 && p.el("tel-stopped-cards").children.length === 10, "ten of the 15 stopped tool calls are listed", tel.length);
    check(tel[0].children[4].textContent === "reason 0" && tel[9].children[4].textContent === "reason 9", "newest first");
    const more = p.el("tel-stopped-more");
    check(!more.hidden && more.textContent === "The 10 newest of the 15 records that /api/summary returns are listed. It returns " +
      "the 20 newest at most; older stopped calls are not in it.", "the line over the list says what /api/summary has", more.textContent);
    const mcp = p.el("mcp-stopped-rows").children;
    check(mcp.length === 10 && mcp[0].textContent.includes("not allowed 11") && mcp[9].textContent.includes("not allowed 2"),
      "ten of the 12 MCP stops, newest first");
    check(!/them all|leaves out/.test(PAGE), "the page does not say that /api/summary has every record");
  }

  // --- Today: two figures per track; the time of the day; the time columns
  {
    const p = load({ answer: () => fixture(p) });
    await advance(p.clock, 0);
    check(p.el("day").children.length === 2 && p.el("tel-day").children.length === 2, "two figures per track, four on the page");
    check(p.el("day-more").textContent.includes("1 request stopped by a budget") &&
      p.el("day-more").textContent.includes("2 of the 6 forwarded"), "the other counts of the day are in the line under the figures",
    p.el("day-more").textContent);
    check(p.el("tel-day-more").textContent.includes("41 tool runs; 15 tool calls stopped by the rules."),
      "the telemetry's other counts too", p.el("tel-day-more").textContent);
    const bar = p.el("day").children[0].all().find((e) => e.className === "bar");
    check(bar && bar.parentNode.className === "figure-against" && bar.attributes["aria-hidden"] === "true",
      "the bar of a limit sits in the comparison of its own figure, hidden from screen readers");
    const h = p.el("today-h").textContent;
    check(/^Today, .+ to .+$/.test(h) && p.el("tel-today-h").textContent === h, "both tracks name the span of their day", h);
    check(p.el("mcp-tools-h").textContent.includes(h.replace(/^Today, /, "")), "and so does the MCP section");
    const cells = p.el("tel-rows").children[0].children;
    check(cells[5].textContent === "84,000" && cells[6].textContent === "1,000 / 2,400", "time columns hold milliseconds",
      `${cells[5].textContent} ${cells[6].textContent}`);
    check(/API time \(ms\)/.test(PAGE) && /First token \(ms\)/.test(PAGE) && /Total time \(ms\)/.test(PAGE) && /Longest \(ms\)/.test(PAGE),
      "the headers of the time columns name the unit");
  }

  // --- Antigravity CLI: the counts of its hook, the stops of its rules, and
  // a row of the Gemini API without a session
  {
    const UUID = "5a1b2c3d-0000-4000-8000-000000000001";
    const AG = "ec33ebf9-0cba-4100-8142-c61503f6c587";
    const p = load({ answer: () => summary(Math.floor(p.clock.now / 1000), (s) => {
      const now = s.generated_at;
      const row = (id, provider, extra) => ({ id, provider, model: `${provider}-model`, requests: 3, forwarded: 3,
        total_tokens: 1200, input_tokens: 600, output_tokens: 600, cache_read_tokens: 0, cache_write_tokens: 0,
        budget_used: 1200, last: now, ...extra });
      s.sessions.push(row("gemini-without-session", "gemini", { stopped_by: "session", stopped_at: now - 60, refused_budget: 4 }),
        row(UUID, "anthropic", { stopped_by: "session", stopped_at: now - 60, refused_budget: 1 }));
      s.telemetry.rules = [
        { name: "no-push-to-main", summary: "Stops git push that names main or master as the branch to write " +
          "(Claude Code, Codex and Antigravity CLI)", source: "builtin", in_force: true },
        { name: "no-write-outside-project", summary: "Stops Write, Edit and NotebookEdit of a file outside the " +
          "working directory and the scratchpad (Claude Code)", source: "builtin", in_force: true },
        { name: "mcp-allow-list", summary: "Stops an MCP tool whose server or tool is not in AGENT_KIT_MCP_ALLOW " +
          "(Claude Code)", source: "builtin", in_force: true },
        { name: "test-off", summary: "A rule that is off", source: "user", in_force: false },
      ];
      s.antigravity = {
        truncated: false, day: { date: "d", calls: 21, denied: 12 },
        sessions: [
          { id: AG, project: "/work/a", calls: 20, denied: 12, first: now - 4000, last: now - 100,
            tools_by_name: [{ name: "run_command", n: 14, denied: 12 }, { name: "view_file", n: 6 }] },
          { id: "antigravity-without-session", project: null, calls: 1, denied: 0, first: now - 200, last: now - 200,
            tools_by_name: [] },
        ],
        // 12 stops of one rule and tool in one session, 6 in the last hour.
        stopped_calls: Array.from({ length: 12 }, (_, i) => ({ at: now - 100 - i * 600, session: AG, tool: "run_command",
          rule: "no-push-to-main", reason: `reason ${i}` })),
      };
      return s;
    }) });
    await advance(p.clock, 0);
    const texts = p.el("attention-list").children.map((li) => li.textContent);
    const gemini = texts.find((t) => t.includes("gemini-without-session")) || "";
    check(gemini.startsWith("Error: ") && gemini.includes("every request of Antigravity CLI to the Gemini API, from all its sessions")
      && gemini.includes("agent-kit-status --reset") && !gemini.includes("Start a new session"),
    "a stopped gemini-without-session is an error that does not say to start a new session", JSON.stringify(gemini));
    const one = texts.find((t) => t.includes(UUID.slice(0, 8))) || "";
    check(one.startsWith("Error: ") && one.includes("Start a new session"), "a stopped session with an id is told to start a new one",
      JSON.stringify(one));
    const ag = texts.filter((t) => t.includes("run_command"));
    check(ag.length === 1 && ag[0].startsWith("Warning: ") &&
      ag[0].includes("the rule no-push-to-main stopped 6 calls of the tool run_command in the last hour") &&
      ag[0].includes("(Antigravity CLI)"), "recent stops of Antigravity CLI are one warning with their count", JSON.stringify(ag));

    check(p.el("ag-day").textContent === "21 tool calls; 12 tool calls stopped by the rules." && p.el("ag-day").children.length === 0,
      "Antigravity CLI's day is one line of counts, not a figure", JSON.stringify(p.el("ag-day").textContent));
    check(p.el("day").children.length + p.el("tel-day").children.length === 4, "the page keeps four figures");
    check(p.el("ag-today-h").textContent === p.el("today-h").textContent, "Antigravity CLI's day names the same span");
    check(p.el("note").textContent.includes("documents no telemetry export"), "the notes say why that section has no tokens");

    const rules = p.el("ag-rule-list").textContent;
    check(rules.includes("mcp-allow-list: Stops an MCP tool") && rules.includes("(Claude Code) (built in)")
      && rules.includes("(Claude Code, Codex and Antigravity CLI) (built in)") && !rules.includes("test-off"),
    "the rules in force are listed with the agents that each checks", JSON.stringify(rules));
    check(!p.doc.body.textContent.includes("both agents"), "the page does not say that every rule applies to both agents");

    const marked = ["ag-day", "ag-rows", "ag-cards", "ag-stopped-rows", "ag-stopped-cards"]
      .flatMap((id) => p.el(id).all()).filter((e) => /\b(state|alert)\b/.test(e.className));
    check(marked.length === 0, "the section marks nothing in color: only the state words of Needs attention are");
    const rows = p.el("ag-rows").children;
    check(rows.length === 2 && rows[0].children[0].tagName === "TH" && rows[1].children[3].textContent === "none",
      "a row is named by its session, and an empty list of tools says none");
    const labels = p.el("ag-cards").children.map((li) => li.all().filter((e) => e.tagName === "DT").map((e) => e.textContent).join("|"));
    check(labels.every((l) => l === "Tool calls|Stopped by a rule|Tools|Last call") &&
      p.el("ag-cards").children[0].all().some((e) => e.tagName === "DL" && e.className === "figures"),
    "a card is one list of names and values, as the other cards", JSON.stringify(labels));

    const stopped = p.el("ag-stopped-rows").children;
    check(stopped.length === 10 && p.el("ag-stopped-cards").children.length === 10, "ten of the 12 stopped calls are listed",
      stopped.length);
    check(stopped[0].children[4].textContent === "reason 0" && stopped[9].children[4].textContent === "reason 9", "newest first");
    check(!p.el("ag-stopped-more").hidden && p.el("ag-stopped-more").textContent.startsWith("The 10 newest of the 12 records"),
      "the line over the list says what /api/summary has", p.el("ag-stopped-more").textContent);
    check(p.el("ag-stopped-cards").textContent.includes("no-push-to-main stopped run_command in session ec33ebf9"),
      "a card of a stopped call reads as Claude Code's", JSON.stringify(p.el("ag-stopped-cards").children[0].textContent));
  }

  // --- Codex beside Claude Code, and the plan usage of Claude Code
  {
    const codexFixture = (now) => summary(now, (s) => {
      const t = s.telemetry;
      t.thresholds = { warn_tokens: 500000, stop_tokens: 1000000, warn_cost_micros: 0, stop_cost_micros: 5000000,
        plan_warn_percent: 80, plan_stop_percent: 95 };
      t.day = { ...t.day, total_tokens: 812345, cost_micros: 1234000, threshold_cost_micros: 1234000 };
      t.codex_day = { date: "d", prompts: 5, requests: 9, responses: 9, total_tokens: 401230, cost_micros: 0,
        threshold_cost_micros: 0, cost_turns: 0, tools: 12, denied: 6, prompts_stopped: 0, api_errors: 0, warned: 0 };
      const codexSession = (id, project, more) => ({ id, agent: "codex", project, models: { "gpt-test": 3 }, requests: 3,
        total_tokens: 300000, cost_micros: 0, cost_turns: 0, api_ms: 0, api_timed: 0, ttft_n: 0, ttft_ms_sum: 0, ttft_max: 0, tools: 2,
        tool_ms: 50, denied: 0, last: now - 40, tools_by_name: [], ...more });
      t.sessions.push(codexSession("019b0000-0000-7000-8000-00000000c0de", "/w/other", {}),
        codexSession("019b0000-0000-7000-8000-00000000c0df", "/w/app", { cost_micros: 12346, cost_turns: 2,
          api_ms: 1800, api_timed: 2 }));
      // 12 stops of one rule and tool, alternating between a Claude Code
      // session and a Codex session, all in the last hour.
      t.stopped_calls = Array.from({ length: 12 }, (_, i) => ({
        at: now - 60 * (i + 1), agent: i % 2 ? "codex" : "claude-code", tool: "Bash", rule: "no-push-to-main",
        session: i % 2 ? "019b0000-0000-7000-8000-00000000c0de" : "0b9a8c7d-1111-2222-3333-444455556666", reason: `r ${i}`,
      }));
      t.plan_usage = [
        { window: "five_hour", used_percentage: 82.5, resets_at: now + 7200, reported_at: now - 30 },
        { window: "seven_day", used_percentage: 41, resets_at: now + 3 * 86400, reported_at: now - 30 },
      ];
      return s;
    });
    const p = load({ answer: () => codexFixture(Math.floor(p.clock.now / 1000)) });
    await advance(p.clock, 0);
    // A cost cell: the figure, and what it covers under it.
    const costOf = (cell) => [cell.ownText, ...cell.children.filter((c) => typeof c !== "string").map((c) => c.textContent)];
    const projects = Object.fromEntries(p.el("tel-project-rows").children.map((tr) => [tr.children[0].textContent, tr.children[4]]));
    check(JSON.stringify(costOf(projects["/w/other"])) === '["not reported"]',
      "a project of Codex sessions without a priced turn shows not reported, not $0", JSON.stringify(costOf(projects["/w/other"])));
    check(JSON.stringify(costOf(projects["/w/app"])) === '["$0.345","with 2 priced turns of Codex"]',
      "a project's cost says how many Codex turns it covers", JSON.stringify(costOf(projects["/w/app"])));
    check(!p.el("tel-project-cards").textContent.includes("$0.000"), "the narrow list of projects does not show $0 either");
    const sessionCosts = p.el("tel-rows").children.map((tr) => JSON.stringify(costOf(tr.children[4])));
    check(sessionCosts.includes('["$0.012","for 2 priced turns"]') && sessionCosts.includes('["not reported"]'),
      "a Codex session's cost says how many priced turns it covers, or not reported", sessionCosts.join(" "));
    check(p.el("tel-rows").children.some((tr) => tr.children[0].textContent.includes("Codex")), "a session names its agent");
    const codexRow = p.el("tel-rows").children.find((tr) => tr.children[0].textContent.includes("c0de"));
    check(codexRow && codexRow.children[5].textContent === "not reported",
      "a Codex session without a timed request shows its API time as not reported, not 0", codexRow && codexRow.children[5].textContent);
    const mixed = p.el("tel-rows").children.find((tr) => tr.children[0].textContent.includes("c0df"));
    check(mixed && JSON.stringify(costOf(mixed.children[5])) === '["1,800","for 2 of 3 requests"]',
      "the API time of a session that timed some of its requests says how many it covers",
      mixed && JSON.stringify(costOf(mixed.children[5])));
    const mixedCard = p.el("tel-cards").children.find((li) => li.textContent.includes("c0df"));
    check(mixedCard && mixedCard.textContent.includes("1,800for 2 of 3 requests"),
      "and so does the narrow list", mixedCard && mixedCard.textContent);
    const claudeRow = p.el("tel-rows").children.find((tr) => !tr.children[0].textContent.includes("Codex"));
    check(claudeRow && JSON.stringify(costOf(claudeRow.children[5])) === '["84,000"]',
      "a session whose requests are all timed shows the time alone", claudeRow && JSON.stringify(costOf(claudeRow.children[5])));

    const five = p.el("tel-plan-rows").children.find((tr) => tr.children[0].textContent === "five-hour window");
    check(five && five.children[1].textContent === "82.5%" && five.children[2].textContent ===
      "12.5% below the stop at 95%; at or above the warning at 80%",
    "a window says where its share stands against the thresholds", five && five.children[2].textContent);
    check(!p.el("tel-plan").hidden && !p.el("tel-plan").textContent.includes("given") &&
      !p.el("tel-plan-cards").textContent.includes("given"), "the plan usage does not say that a warning was given");

    const texts = p.el("attention-list").children.map((li) => li.textContent);
    const stops = texts.filter((t) => t.includes("no-push-to-main"));
    check(stops.length === 2 && stops.some((t) => t.includes("(Codex)") && t.includes("6 calls of the tool Bash")) &&
      stops.some((t) => t.includes("(Claude Code)") && t.includes("6 calls of the tool Bash")),
    "12 recent stops of one rule in two sessions are two items, each naming its agent", JSON.stringify(stops));

    const figs = p.el("tel-day").children.map((f) => f.textContent);
    check(figs.length === 4, "two figures per agent that reported today", figs.length);
    check(figs[0].includes("812,345tokens of Claude Code187,655 left before the stop at 1,000,000; at or past the warning at 500,000"),
      "Claude Code's tokens are shown with how far they are from each threshold", figs[0]);
    check(figs[1].includes("$1.234estimated at list price of Claude Code$3.766 left before the stop at $5.000"),
      "Claude Code's cost too", figs[1]);
    check(figs[2].includes("401,230tokens of Codex598,770 left before the stop at 1,000,000; 98,770 below the warning at 500,000"),
      "Codex's tokens are compared with the thresholds apart", figs[2]);
    check(figs[3].startsWith("not reportedestimated cost of Codex") && figs[3].includes("do not apply yet"),
      "Codex's cost without a priced turn is not reported, and its cost thresholds do not apply", figs[3]);
    const more = p.el("tel-day-more").textContent;
    check(more.includes("Claude Code: 12 prompts") && more.includes("Codex: 5 prompts"), "the other counts of each agent's day",
      more);
  }
  {
    // A window at or above the stop threshold is an error of Needs attention.
    const p = load({ answer: () => summary(Math.floor(p.clock.now / 1000), (s) => {
      s.telemetry.thresholds = { ...s.telemetry.thresholds, plan_warn_percent: 80, plan_stop_percent: 95 };
      s.telemetry.plan_usage = [{ window: "five_hour", used_percentage: 97, resets_at: s.generated_at + 600,
        reported_at: s.generated_at - 5 }];
      return s;
    }) });
    await advance(p.clock, 0);
    const texts = p.el("attention-list").children.map((li) => li.textContent);
    check(texts.some((t) => t.startsWith("Error: The five-hour window of Claude Code's plan is 97% used")),
      "a window at the stop threshold is an error with what to do", JSON.stringify(texts.filter((t) => t.includes("plan"))));
  }

  // --- A reading keeps what the reader opened and where the focus was
  {
    const p = load({ answer: () => fixture(p) });
    await advance(p.clock, 0);
    const find = (key) => p.doc.body.all().find((e) => e.tagName === "DETAILS" && e.dataset.key === key && e.connected());
    const key = "rows:6f1c2d3e-aaaa-bbbb-cccc-1234567890ab";
    const d = find(key);
    d.open = true;
    d.dispatch("toggle");
    d.firstChild.focus();
    const tools = find("tools:0b9a8c7d-1111-2222-3333-444455556666");
    tools.open = true;
    tools.dispatch("toggle");
    await advance(p.clock, 5000);
    const d2 = find(key);
    check(p.env.requests === 2 && d2 !== d, "the next reading draws the rows again");
    check(d2.open, "an id that the reader opened stays open");
    check(p.doc.activeElement === d2.firstChild, "the focus returns to the same summary", p.doc.activeElement.tagName);
    check(find("tools:0b9a8c7d-1111-2222-3333-444455556666").open, "an open list of tools stays open");
  }

  console.log(`dashboard_test: ${failures.length} failure(s)`);
  process.exit(failures.length ? 1 : 0);
})().catch((e) => { console.log(`not ok - the test ran: ${e.stack}`); process.exit(1); });
