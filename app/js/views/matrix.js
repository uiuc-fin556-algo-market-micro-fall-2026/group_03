// What-if matrix (phase 5c, mockup v2-matrix): outcome x target cells on a blue (+) / red (−) scale,
// "no detectable effect" as words on grey; a click opens the cell's lineage.
// 7c v3: drivers that apply to some targets only sit in their own collapsible section below the
// every-target drivers; a target outside a driver's scope shows a grey "not exposed" mark.
import { divergingFill } from "../charts.js";
import { add, h, mount } from "../dom.js";
import { effect, statusText, targetLabel } from "../format.js";
import { cellPanel } from "../panels/lineage.js";
import { buildHash } from "../router.js";
import { applies, contractOf, exposedTargets, groupOutcomes, notExposedText, scopeSummary } from "../scopes.js";

const SCALE = 0.05; // the colour scale's end, matching the legend (±5%)

// Kept across re-renders (scrubbing re-renders the view).
const view = { scopedOpen: true, onlyExposed: false };

function shortOutcome(o) {
  return o.label.replace(/^not: /, "not ");
}

export async function render(root, ctx) {
  const m = await ctx.get(`/scenarios/${ctx.scenarioId}/matrix`, { run: ctx.run.run_id, as_of: ctx.asOf }, { signal: ctx.signal });
  const byKey = Object.fromEntries(m.cells.map((c) => [`${c.outcome_id}|${c.target_id}`, c]));
  const scopes = m.scopes || null;
  const groups = groupOutcomes(m.outcomes, scopes);
  const panel = h("aside", { class: "card panel", "aria-live": "polite" },
    h("p", { class: "muted" }, "Click any cell to see why: the claims, the market evidence and the checks behind it."));
  const selected = ctx.params.cell;
  const wrap = h("div", { class: "card matrix-wrap" });
  let buttons = [];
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

  const cellTd = (o, t) => {
    const c = byKey[`${o.id}|${t}`];
    const cid = contractOf(o);
    if (!c) {
      if (scopes && !applies(cid, t, scopes)) {
        const tip = notExposedText(cid, scopes);
        return h("td", {}, h("span", { class: "cell na", title: tip, "aria-label": `${targetLabel(t)}: ${tip}` }, "not exposed"));
      }
      return h("td", {}, h("span", { class: "cell empty", "aria-label": `${targetLabel(t)} if ${o.label}: no cell yet` }, "—"));
    }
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
  };

  const draw = () => {
    buttons = [];
    const targets = scopes && view.onlyExposed ? exposedTargets(m.targets, scopes) : m.targets;
    const row = (o) => h("tr", { dataset: { outcome: o.id } },
      h("th", { class: "row", scope: "row" }, shortOutcome(o)),
      targets.map((t) => cellTd(o, t)));
    const scopedHead = scopes && groups.scoped.length
      ? h("tbody", { class: "matrix-section" }, h("tr", {}, h("th", { class: "section", scope: "rowgroup", colspan: String(targets.length + 1) },
        h("button", {
          class: "section-toggle", type: "button", "aria-expanded": String(view.scopedOpen), "aria-controls": "matrix-scoped",
          onclick: () => { view.scopedOpen = !view.scopedOpen; draw(); },
        }, `${view.scopedOpen ? "▾" : "▸"} Drivers that apply to some targets only`),
        h("span", { class: "small muted" }, ` ${scopeSummary(scopes)} · grey: not exposed `),
        h("label", { class: "small" },
          h("input", { type: "checkbox", checked: view.onlyExposed, onchange: (e) => { view.onlyExposed = e.target.checked; draw(); } }),
          " only the targets they apply to"))))
      : null;
    mount(wrap, h("table", { class: "matrix" },
      h("thead", {}, h("tr", {}, h("th"), targets.map((t) => h("th", { scope: "col" }, targetLabel(t).replace(/^SYN_/, ""))))),
      h("tbody", {}, groups.core.map(row)),
      scopedHead,
      scopedHead ? h("tbody", { id: "matrix-scoped", hidden: !view.scopedOpen }, groups.scoped.map(row)) : null));
  };
  draw();

  add(root,
    h("div", { class: "view-head view-head-row" },
      h("div", {}, h("h1", {}, "What-if matrix"),
        h("p", {}, "Each cell answers: if this outcome happens, how does this target move? Blank evidence is never shown as zero; it reads “no detectable effect”. Click any cell to see why.")),
      h("div", { class: "scale-legend", "aria-label": "colour scale from −5% to +5%" }, effect(-SCALE, 0), h("span", { class: "bar" }), effect(SCALE, 0))),
    h("div", { class: "grid cols-2" }, wrap, panel),
  );
}
