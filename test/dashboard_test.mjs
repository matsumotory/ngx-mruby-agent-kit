// Checks what the dashboard (proxy/dashboard/app.js) writes for a summary,
// without a browser: app.js runs in a context with a small stand-in for
// the DOM that keeps the elements, their classes and their text.
//
//   node test/dashboard_test.mjs
//
// It covers the parts of the page that read the summary of Antigravity CLI
// and of the Gemini sessions; test/run.sh runs it when node is installed.
import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";
import { fileURLToPath } from "node:url";

const ROOT = path.dirname(path.dirname(fileURLToPath(import.meta.url)));

class Elem {
  constructor(tag) {
    this.tagName = tag;
    this.kids = [];
    this.className = "";
    this.hidden = false;
    this.open = false;
  }
  set textContent(t) { this.kids = [String(t)]; }
  get textContent() { return this.kids.map((k) => (typeof k === "string" ? k : k.textContent)).join(""); }
  append(...xs) { this.kids.push(...xs.map((x) => (x instanceof Elem ? x : String(x)))); }
  prepend(...xs) { this.kids.unshift(...xs.map((x) => (x instanceof Elem ? x : String(x)))); }
  appendChild(x) { this.kids.push(x); return x; }
  replaceChildren(...xs) { this.kids = []; this.append(...xs); }
  addEventListener() {}
  get classList() {
    const self = this;
    const list = () => self.className.split(/\s+/).filter(Boolean);
    return {
      add(c) { if (!list().includes(c)) self.className = [...list(), c].join(" "); },
      remove(c) { self.className = list().filter((x) => x !== c).join(" "); },
      contains(c) { return list().includes(c); },
    };
  }
  // Every element under this one, in document order.
  all() {
    const out = [];
    for (const k of this.kids) if (k instanceof Elem) out.push(k, ...k.all());
    return out;
  }
}

const byId = new Map();
const document = {
  getElementById(id) {
    if (!byId.has(id)) byId.set(id, new Elem("div"));
    return byId.get(id);
  },
  createElement(tag) { return new Elem(tag); },
  querySelectorAll() { return []; },
};
const context = vm.createContext({
  document, Intl, Date, Math, Object, JSON, Set, Map, console,
  setInterval() { return 0; },
  fetch() { return new Promise(() => {}); },
});
vm.runInContext(fs.readFileSync(path.join(ROOT, "proxy/dashboard/app.js"), "utf8"), context);

let failures = 0;
function check(cond, name, detail = "") {
  if (cond) console.log(`ok - ${name}`);
  else { console.log(`not ok - ${name} ${detail}`); failures += 1; }
}
const text = (id) => document.getElementById(id).textContent;
const hasAlert = (e) => e.all().some((x) => x.classList.contains("alert"));

const now = Math.floor(Date.now() / 1000);
const UUID = "5a1b2c3d-0000-4000-8000-000000000001";
const session = (id, provider, extra) => ({
  id, provider, model: `${provider}-model`, requests: 3, forwarded: 3, total_tokens: 1200, input_tokens: 600,
  output_tokens: 600, cache_read_tokens: 0, cache_write_tokens: 0, budget_used: 1200, last: now,
  ...extra,
});
const summary = {
  sessions: [
    session("gemini-without-session", "gemini", { stopped_by: "session", stopped_at: now - 60, refused_budget: 4 }),
    session(UUID, "anthropic", { stopped_by: "session", stopped_at: now - 60, refused_budget: 1 }),
  ],
  budgets: { session_tokens: 1000, day_tokens: 0, day_used: 2400, day_starts_at: now - 3600, day_resets_at: now + 3600 },
  day: { requests: 6, forwarded: 6, total_tokens: 2400 },
  telemetry: {
    sessions: [], stopped_calls: [], day: {}, thresholds: {}, hook_endpoint: true,
    rules: [
      { name: "no-push-to-main", summary: "Stops git push that names main or master as the branch to write " +
        "(Claude Code and Antigravity CLI)", source: "builtin", in_force: true },
      { name: "no-write-outside-project", summary: "Stops Write, Edit and NotebookEdit of a file outside the " +
        "working directory and the scratchpad (Claude Code)", source: "builtin", in_force: true },
      { name: "mcp-allow-list", summary: "Stops an MCP tool whose server or tool is not in AGENT_KIT_MCP_ALLOW " +
        "(Claude Code)", source: "builtin", in_force: true },
      { name: "test-off", summary: "A rule that is off", source: "user", in_force: false },
    ],
  },
  antigravity: {
    day: { calls: 16, denied: 2 },
    sessions: [
      { id: "ec33ebf9-0cba-4100-8142-c61503f6c587", project: "/work/a", calls: 11, denied: 1, last: now - 100,
        tools_by_name: [{ name: "run_command", n: 5, denied: 1 }, { name: "view_file", n: 6 }] },
      { id: "antigravity-without-session", project: "", calls: 1, denied: 0, last: now - 200,
        tools_by_name: [{ name: "view_file", n: 1 }] },
    ],
    stopped_calls: [
      { at: now - 7200, session: "ec33ebf9-0cba-4100-8142-c61503f6c587", tool: "run_command", rule: "no-push-to-main",
        reason: "git push to main or master is stopped" },
    ],
  },
  mcp: { servers: [], stopped_calls: [] },
};
context.render(summary);

// --- the session budget: what to do depends on whether the row is one session
const attention = document.getElementById("attention-list").kids.map((k) => k.textContent);
const gemini = attention.find((t) => t.includes("gemini-without-session")) || "";
check(gemini.includes("every request of Antigravity CLI to the Gemini API, from all its sessions")
  && gemini.includes("agent-kit-status --reset") && !gemini.includes("Start a new session"),
  "a stopped gemini-without-session is not told to start a new session", JSON.stringify(gemini));
const one = attention.find((t) => t.includes(UUID.slice(0, 8))) || "";
check(one.includes("Start a new session"), "a stopped session with an id is told to start a new session",
  JSON.stringify(one));

// --- Antigravity CLI: today is the counts only
const day = text("ag-day");
check(day === "16 tool calls, 2 calls stopped by the rules.", "Antigravity's today line holds the counts only",
  JSON.stringify(day));
check(hasAlert(document.getElementById("ag-day")), "the stopped calls of the day are marked");
check(text("note").includes("documents no telemetry export"), "the notes say why Antigravity's section has no tokens");

// --- the rules in force, with the agents that each checks
const rules = text("ag-rule-list");
check(rules.includes("mcp-allow-list: Stops an MCP tool") && rules.includes("(Claude Code) (built in)")
  && rules.includes("(Claude Code and Antigravity CLI) (built in)") && !rules.includes("test-off"),
  "the rules in force are listed with their summaries", JSON.stringify(rules));
const page = [...byId.values()].map((e) => e.textContent).join("\n");
check(!page.includes("both agents"), "the page does not say that every rule applies to both agents");

// --- the sessions: the count of stopped calls is marked at both widths
const rows = document.getElementById("ag-rows").kids;
const deniedCells = rows.map((tr) => tr.kids[2]);
check(deniedCells[0].className === "num alert" && deniedCells[1].className === "num",
  "table: the stopped count is marked when it is not 0", deniedCells.map((c) => c.className).join("|"));
const cards = document.getElementById("ag-cards").kids;
const figures = cards.map((li) => li.kids.find((k) => k.tagName === "dl" && k.className === "figures"));
check(figures.every(Boolean) && figures.every((dl) => dl.kids.filter((k) => k.tagName === "dt").map((k) => k.textContent)
  .join("|") === "Tool calls|Stopped by a rule"), "cards: the counts alone are in the grid of fixed columns");
check(figures[0].kids[3].className === "num alert" && figures[1].kids[3].className === "num",
  "cards: the stopped count is marked as in the table");
const stacked = cards.map((li) => li.kids.find((k) => k.tagName === "dl" && k.className === "stacked"));
check(stacked.every((dl) => dl && dl.kids[0].textContent === "Tools" && dl.kids[2].textContent === "Last call"),
  "cards: the tools and the last call follow the counts");

// --- the stopped calls: the same form, without red, at both widths
check(!hasAlert(document.getElementById("ag-stopped-rows")) && !hasAlert(document.getElementById("ag-stopped-cards")),
  "the list of stopped calls has no red at either width, as Claude Code's");
check(text("ag-stopped-cards").includes("no-push-to-main stopped run_command in session ec33ebf9"),
  "a card of a stopped call reads as Claude Code's", JSON.stringify(text("ag-stopped-cards")));

console.log(`dashboard_test: ${failures} failure(s)`);
process.exit(failures ? 1 : 0);
