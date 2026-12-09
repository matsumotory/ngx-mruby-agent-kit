// Runs proxy/dashboard/app.js in Node, on a small stand-in for the DOM,
// with test/dashboard/summary.json as the answer of /api/summary, and
// checks what the page says about the subscription track: the estimated
// cost of Codex's sessions and projects, the plan usage against its
// thresholds, the stopped calls in "Needs attention", and each agent's day
// against the thresholds of the day. It needs Node only, no browser.
"use strict";
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const ROOT = path.dirname(__dirname);
let fails = 0;
function check(cond, name, detail) {
  if (cond) console.log(`ok - ${name}`);
  else { fails += 1; console.log(`not ok - ${name}${detail === undefined ? "" : ` (${detail})`}`); }
}

// The elements that the page uses: children, text, class, hidden.
class Node {
  constructor(tag) { this.tag = tag; this.children = []; this.className = ""; this.hidden = false; this.open = false; this.classList = { add() {}, remove() {} }; }
  set textContent(t) { this.children = [String(t)]; }
  get textContent() { return this.children.map((c) => (typeof c === "string" ? c : c.textContent)).join(""); }
  append(...xs) { for (const x of xs) this.children.push(x); }
  appendChild(x) { this.children.push(x); return x; }
  replaceChildren(...xs) { this.children = xs.slice(); }
  addEventListener() {}
  all(tag) {
    const out = [];
    for (const c of this.children) {
      if (typeof c === "string") continue;
      if (c.tag === tag) out.push(c);
      out.push(...c.all(tag));
    }
    return out;
  }
}
const byId = new Map();
const document = {
  createElement: (tag) => new Node(tag),
  getElementById: (id) => { if (!byId.has(id)) byId.set(id, new Node("div")); return byId.get(id); },
  querySelectorAll: () => [],
};

// The fixture's times, moved so that its "now" is the time of this run.
const fixture = JSON.parse(fs.readFileSync(path.join(__dirname, "dashboard", "summary.json"), "utf8"));
const shift = Math.floor(Date.now() / 1000) - fixture.now;
(function move(o) {
  for (const [k, v] of Object.entries(o)) {
    if (v && typeof v === "object") move(v);
    else if (typeof v === "number" && /(^|_)(at|last|resets_at|starts_at)$|^last$/.test(k)) o[k] = v + shift;
  }
})(fixture);

const context = vm.createContext({
  document, Intl, Date, Math, Object, Number, JSON, Set, Map, console,
  fetch: async () => ({ ok: true, json: async () => fixture }),
  setInterval: () => 1, clearInterval: () => {},
});
vm.runInContext(fs.readFileSync(path.join(ROOT, "proxy", "dashboard", "app.js"), "utf8"), context);

setImmediate(() => {
  const text = (id) => document.getElementById(id).textContent;
  // A cell's text, with the note under a figure after " / ".
  const cellText = (td) => td.children.map((c) => (typeof c === "string" ? c : (c.className.includes("cost-note") ? ` / ${c.textContent}` : c.textContent))).join("");
  const rows = (id) => document.getElementById(id).all("tr").map((tr) => tr.children.map(cellText));

  // The estimated cost: a Codex project without a priced turn is not $0.
  const projects = rows("tel-project-rows");
  const other = projects.find((r) => r[0] === "/work/other");
  check(other && other[4] === "not reported", "a project of Codex sessions without a priced turn shows not reported, not $0",
    JSON.stringify(other));
  const app = projects.find((r) => r[0] === "/work/app");
  check(app && app[4] === "$1.246 / with 2 priced turns of Codex",
    "a project's cost says how many Codex turns its sum covers", JSON.stringify(app));
  const cardText = document.getElementById("tel-project-cards").textContent;
  check(cardText.includes("not reported") && cardText.includes("with 2 priced turns of Codex") && !cardText.includes("$0.000"),
    "the narrow project cards show the same", cardText);
  const sessions = rows("tel-rows");
  check(sessions.some((r) => r[4] === "$0.012 / for 2 priced turns") && sessions.some((r) => r[4] === "not reported"),
    "a Codex session's cost says how many turns it covers, or not reported", JSON.stringify(sessions.map((r) => r[4])));

  // The plan usage: the row compares the value with its threshold, and
  // does not say that a warning was given.
  const plan = rows("tel-plan-rows");
  const five = plan.find((r) => r[0] === "five-hour window");
  check(five && five[2] === "warning at 80%, stop at 95%: at or above the warning threshold",
    "a window above the warning threshold says where it stands", JSON.stringify(five));
  check(!document.getElementById("tel-plan").textContent.includes("given"), "the plan usage does not say that a warning was given");

  // Needs attention: one item for the calls that the rules stopped in the
  // last hour, however many there were.
  const items = document.getElementById("attention-list").all("li").map((li) => li.textContent);
  const stoppedItems = items.filter((t) => /stopped .*tool call/.test(t) || /stopped a call/.test(t));
  check(stoppedItems.length === 1 && stoppedItems[0].includes("12 tool calls in the last hour")
    && stoppedItems[0].includes("Claude Code 6, Codex 6"),
  "the calls that the rules stopped in the last hour are one item of Needs attention", JSON.stringify(stoppedItems));
  check(rows("tel-stopped-rows").length === 10, "the stopped calls below show the 10 newest");

  // The day: each agent's values against the thresholds, in its own line.
  const day = text("tel-day");
  check(day.includes("Claude Code: ") && day.includes("812,345 tokens, at or past the warning at 500,000, " +
    "187,655 left before the stop at 1,000,000"), "Claude Code's day is shown against the token thresholds", day);
  check(day.includes("$1.234 estimated, $3.766 left before the stop at $5.000"),
    "Claude Code's day is shown against the cost threshold", day);
  check(day.includes("401,230 tokens, 98,770 below the warning at 500,000, 598,770 left before the stop at 1,000,000")
    && day.includes("no estimated cost reported, so the cost thresholds do not apply yet"),
  "Codex's day is shown against the thresholds apart", day);

  console.log(`dashboard_test: ${fails} failure(s)`);
  process.exit(fails ? 1 : 0);
});
