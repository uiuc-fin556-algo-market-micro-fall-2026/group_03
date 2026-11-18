// What-if matrix (phase 5c, mockup v2-matrix): outcome x target cells on a blue (+) / red (−) scale,
// "no detectable effect" as words on grey; a click opens the cell's lineage.
import { divergingFill } from "../charts.js";
import { add, h, mount } from "../dom.js";
import { effect, statusText, targetLabel } from "../format.js";
import { cellPanel } from "../panels/lineage.js";
import { buildHash } from "../router.js";

const SCALE = 0.05; // the colour scale's end, matching the legend (±5%)

function shortOutcome(o) {
  return o.label.replace(/^not: /, "not ");
}

export async function render(root, ctx) {
  const m = await ctx.get(`/scenarios/${ctx.scenarioId}/matrix`, { run: ctx.run.run_id, as_of: ctx.asOf }, { signal: ctx.signal });
  const byKey = Object.fromEntries(m.cells.map((c) => [`${c.outcome_id}|${c.target_id}`, c]));
  const panel = h("aside", { class: "card panel", "aria-live": "polite" },
    h("p", { class: "muted" }, "Click any cell to see why: the claims, the market evidence and the checks behind it."));
  const selected = ctx.params.cell;
  const buttons = [];
  const open = async (cell, outcome, btn) => {
    for (const b of buttons) b.setAttribute("aria-pressed", "false");
    btn.setAttribute("aria-pressed", "true");
    mount(panel, h("p", { class: "muted" }, "Loading…"));
    try {
      mount(panel, await cellPanel(cell, outcome, ctx));
    } catch (e) {
      if (e.name !== "AbortError") mount(panel, h("p", { class: "error" }, e.message));
    }
  };
  const table = h("table", { class: "matrix" },
    h("thead", {}, h("tr", {}, h("th"), m.targets.map((t) => h("th", { scope: "col" }, targetLabel(t).replace(/^SYN_/, ""))))),
    h("tbody", {}, m.outcomes.map((o) => h("tr", {},
      h("th", { class: "row", scope: "row" }, shortOutcome(o)),
      m.targets.map((t) => {
        const c = byKey[`${o.id}|${t}`];
        if (!c) return h("td");
        const est = c.status === "estimated";
        const btn = h("button", {
          class: ["cell", est ? null : "null"], type: "button", "aria-pressed": "false",
          style: { background: divergingFill(c, SCALE) },
          "aria-label": `${targetLabel(t)} if ${o.label}: ${est ? effect(c.mean) : statusText(c.status, c.held)}`,
          dataset: { cell: `${o.id}|${t}` },
        }, est ? [h("span", { class: "num" }, effect(c.mean)), h("span", { class: "sd" }, `±${(c.sd * 100).toFixed(1)}`)]
          : statusText(c.status, c.held).toLowerCase());
        btn.addEventListener("click", () => {
          open(c, o, btn);
          const params = { ...ctx.params, run: ctx.run.run_id, as_of: ctx.asOf, cell: `${o.id}|${t}` };
          history.replaceState(null, "", buildHash("matrix", params));
        });
        buttons.push(btn);
        if (selected === `${o.id}|${t}`) queueMicrotask(() => open(c, o, btn));
        return h("td", {}, btn);
      })))));
  add(root, 
    h("div", { class: "view-head view-head-row" },
      h("div", {}, h("h1", {}, "What-if matrix"),
        h("p", {}, "Each cell answers: if this outcome happens, how does this target move? Blank evidence is never shown as zero; it reads “no detectable effect”. Click any cell to see why.")),
      h("div", { class: "scale-legend", "aria-label": "colour scale from −5% to +5%" }, effect(-SCALE, 0), h("span", { class: "bar" }), effect(SCALE, 0))),
    h("div", { class: "grid cols-2" }, h("div", { class: "card matrix-wrap" }, table), panel),
  );
}
