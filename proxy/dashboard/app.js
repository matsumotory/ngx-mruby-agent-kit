// Reads /api/summary of this proxy every 5 seconds and fills the page.
// It talks to no other host.
"use strict";

const fmt = new Intl.NumberFormat("en-US");

// Each cell carries the label of its column, which a narrow screen shows
// beside the value instead of the table's header row.
const LABELS = ["Session", "API", "Model", "Requests", "Refused", "Errors", "Input", "Output",
  "Cache read", "Cache write", "Last request"];

function cell(text, className) {
  const td = document.createElement("td");
  td.textContent = text;
  if (className) td.className = className;
  return td;
}

function labelled(cells) {
  cells.forEach((td, i) => td.setAttribute("data-label", LABELS[i]));
  return cells;
}

function when(seconds) {
  if (!seconds) return "-";
  const d = new Date(seconds * 1000);
  return d.toLocaleString();
}

function render(s) {
  const day = s.day;
  const used = s.budgets.day_used;
  const parts = [
    `${fmt.format(day.requests)} requests`,
    `${fmt.format(day.input_tokens)} input`,
    `${fmt.format(day.output_tokens)} output`,
    `${fmt.format(day.cache_read_tokens)} cache read`,
    `${fmt.format(day.cache_write_tokens)} cache write tokens`,
  ];
  const dayEl = document.getElementById("day");
  dayEl.textContent = `${day.date}: ${parts.join(", ")}.`;
  if (s.budgets.day_tokens) {
    const b = document.createElement("span");
    b.textContent = ` Budget of the day: ${fmt.format(used)} of ${fmt.format(s.budgets.day_tokens)} tokens.`;
    if (used >= s.budgets.day_tokens) b.className = "over";
    dayEl.appendChild(b);
  }

  const rows = document.getElementById("rows");
  rows.replaceChildren();
  for (const r of s.sessions) {
    const tr = document.createElement("tr");
    tr.append(...labelled([
      cell(r.id, "id"), cell(r.provider || "-"), cell(r.model || "-"),
      cell(fmt.format(r.requests), "num"), cell(fmt.format(r.refused), "num"), cell(fmt.format(r.errors), "num"),
      cell(fmt.format(r.input_tokens), "num"), cell(fmt.format(r.output_tokens), "num"),
      cell(fmt.format(r.cache_read_tokens), "num"), cell(fmt.format(r.cache_write_tokens), "num"),
      cell(when(r.last_seen)),
    ]));
    rows.appendChild(tr);
  }
  const notes = [];
  if (s.sessions.length === 0) notes.push("No request yet.");
  if (s.budgets.session_tokens) notes.push(`Budget of each session: ${fmt.format(s.budgets.session_tokens)} tokens.`);
  if (s.truncated) notes.push("Only the most recent sessions are listed.");
  notes.push("Refused: requests that the proxy answered itself (no API key, a subscription sign-in, a budget).");
  document.getElementById("note").textContent = notes.join(" ");
}

async function refresh() {
  try {
    const res = await fetch("/api/summary", { cache: "no-store" });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    render(await res.json());
  } catch (e) {
    document.getElementById("day").textContent = `Could not read /api/summary: ${e.message}`;
  }
}

refresh();
setInterval(refresh, 5000);
