// Render every view against a running server (phase 5c smoke test). Usage:
//   node tests/app/smoke/views.mjs http://localhost:PORT
// Fails (exit 1) if a view throws, or its text shows "NaN", "undefined", "null" or "[object",
// or a null forecast or cell is shown as a number. Prints a JSON summary.
import "./dom_shim.mjs";

const base = process.argv[2];
const realFetch = globalThis.fetch;
globalThis.fetch = (url, init) => realFetch(new URL(url, base), init);

const { get } = await import("../../../app/js/api.js");
const { createStore } = await import("../../../app/js/state.js");
const { timeScale } = await import("../../../app/js/scrubber.js");
const { h } = await import("../../../app/js/dom.js");
const VIEWS = ["overview", "matrix", "picks", "compare", "graph", "evidence", "reasoning", "changelog", "setup", "present"];

const problems = [];
const summary = {};
const BAD = /\bNaN\b|\bundefined\b|(?<!Honest )\bnull\b|\[object /; // "Honest null" is a gate name

const list = (await get("/scenarios")).scenarios;
const run = list[0].runs[0];
const start = run.start;
const end = run.end;
const clock = run.run_clock;
const scenario = await get(`/scenarios/${run.scenario_id}`, { run: run.run_id });
const mid = new Date((new Date(start).getTime() + new Date(clock).getTime()) / 2).toISOString().replace(/\.\d+Z$/, "Z");
const early = new Date(new Date(start).getTime() + 3600_000).toISOString().replace(/\.\d+Z$/, "Z");

function ctxFor(asOf, params = {}) {
  return {
    run, scenarioId: run.scenario_id, start, end, clock, stepMs: 3_600_000, scale: timeScale(start, end),
    scenario, status: null, ticks: [], get, send: async () => ({}), nav: () => {}, asOf, params,
    signal: new AbortController().signal, setAsOf: () => {}, replaceParams: () => {}, store: createStore({ view: "x", asOf, params }),
    startPlayback: () => {}, stopPlayback: () => {},
  };
}

async function check(view, asOf, params = {}) {
  const mod = await import(`../../../app/js/views/${view}.js`);
  const root = h("div");
  const label = `${view}@${asOf}${params.target ? `:${params.target}` : ""}`;
  try {
    await mod.render(root, ctxFor(asOf, params));
  } catch (e) {
    problems.push(`${label}: threw ${e && e.stack ? e.stack.split("\n").slice(0, 3).join(" | ") : e}`);
    return null;
  }
  const text = root.textContent;
  if (BAD.test(text)) problems.push(`${label}: text shows ${text.match(BAD)[0]}: …${text.slice(Math.max(0, text.search(BAD) - 60), text.search(BAD) + 30)}…`);
  if (!text.trim()) problems.push(`${label}: rendered nothing`);
  summary[label] = text.length;
  return root;
}

for (const asOf of [early, mid, clock]) {
  for (const view of VIEWS) await check(view, asOf);
}

// null is a result: the overview names the null forecasts, the matrix names null cells.
const ov = await check("overview", clock);
const fc = (await get(`/scenarios/${run.scenario_id}/forecasts`, { run: run.run_id })).forecasts;
const nulls = fc.filter((f) => f.status === "no_detectable_effect").length;
if (ov) {
  const shown = ov.findAll((e) => e.attributes.class === "null-text" && e.textContent === "No detectable effect").length;
  if (shown < nulls) problems.push(`overview: ${nulls} null forecasts but ${shown} "No detectable effect" labels`);
}

// clicks: a matrix cell opens its lineage; graph boxes open their details (incl. the arithmetic).
const mx = await check("matrix", clock);
if (mx) {
  const cell = mx.findAll((e) => e.tagName === "BUTTON" && e.dataset.cell)[0];
  await cell.dispatch("click");
  const panel = mx.findAll((e) => e.tagName === "ASIDE")[0];
  // the panel fetches the lineage: wait for it (up to 5 s) rather than a fixed delay, which
  // flaked under load (the panel still read "Loading…")
  for (let waited = 0; panel && /Loading…/.test(panel.textContent) && waited < 5000; waited += 25) {
    await new Promise((r) => setTimeout(r, 25));
  }
  const t = panel ? panel.textContent : "";
  if (!/Verifier gates|No review|Supporting claims/.test(t)) problems.push(`matrix click: panel shows "${t.slice(0, 120)}"`);
  if (BAD.test(t)) problems.push(`matrix panel: shows ${t.match(BAD)[0]}`);
}
for (const target of scenario.targets.map((x) => x.target_id)) {
  const g = await check("graph", clock, { target });
  if (!g) continue;
  for (const b of g.findAll((e) => e.tagName === "BUTTON" && e.dataset.node)) {
    await b.dispatch("click");
  }
  await new Promise((r) => setTimeout(r, 50));
  const t = g.textContent;
  if (BAD.test(t)) problems.push(`graph ${target} after clicks: shows ${t.match(BAD)[0]}`);
}

console.log(JSON.stringify({ problems, rendered: Object.keys(summary).length }, null, 1));
process.exit(problems.length ? 1 : 0);
