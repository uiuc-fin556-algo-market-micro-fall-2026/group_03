// Evidence graph (phase 5c, mockup v2-evidence-graph): for one target, sources -> claims and market
// evidence -> "if each outcome happens" estimates -> forecast, joined by drawn lines. Rejected claims
// are red with dashed links. Click any box for its quote in the source, its checks, or the forecast's
// arithmetic. The graph and the arithmetic are computed by the API; this view only draws them.
import { linkPath } from "../charts.js";
import { add, clear, h, highlighted, mount, s } from "../dom.js";
import { day, effect, interval, statusText, targetLabel } from "../format.js";
import { estimateBlock } from "../panels/lineage.js";

const COLUMNS = ["Sources", "Claims and market evidence", "If each outcome happens", "Forecast"];

function nodeBody(n) {
  const d = n.details || {};
  if (n.kind === "source") {
    return [h("span", { class: "caps" }, [d.source_type, d.published_at ? day(d.published_at) : null].filter(Boolean).join(" · ") || "source"),
      h("b", {}, n.label), d.source_url ? h("div", { class: "claim-url" }, d.source_url) : null,
      n.status ? h("div", { class: "rejected-note" }, n.status) : null];
  }
  if (n.kind === "claim") {
    const head = d.refused ? "refused claim" : `${(n.ref || "").replace(/^clm_/, "")} · confidence ${d.confidence !== undefined ? d.confidence.toFixed(2) : "—"}`;
    return [h("span", { class: "caps" }, head), d.quoted_span ? `“${d.quoted_span}”` : n.label,
      n.rejected ? h("div", { class: "rejected-note" }, d.refused ? `Refused: ${d.reason}` : `Rejected: ${(d.rejected_because || []).join("; ")}`) : null];
  }
  if (n.kind === "market_evidence") {
    return [h("span", { class: "caps" }, `market evidence · ${d.contract_id}`),
      d.beta !== undefined ? h("div", { class: "num" }, `β ${d.beta.toFixed(3)}${d.se !== undefined ? `  se ${d.se.toFixed(3)}` : ""}`) : null,
      h("div", { class: "small ink2" }, `${n.status.replace(/_/g, " ")} · ${d.n_windows} windows · ${d.excluded_windows} confounded excluded${d.used ? "" : " · not used"}`)];
  }
  if (n.kind === "outcome_estimate") {
    return [h("span", { class: "caps" }, n.label),
      n.status === "estimated"
        ? h("span", { class: ["num", d.mean < 0 ? "neg" : "pos"] }, h("b", {}, effect(d.mean)), h("span", { class: "muted small" }, ` ±${(d.sd * 100).toFixed(1)}`))
        : h("span", { class: "null-text" }, statusText(n.status, d.held))];
  }
  return [h("span", { class: "caps" }, `forecast · ${n.ref ? n.ref.split("@")[1] : ""}`),
    n.status === "estimated"
      ? [h("div", { class: ["big", d.mean < 0 ? "neg" : "pos"] }, effect(d.mean)), h("div", { class: "num muted small" }, `${Math.round(d.ci_level * 100)}% ${interval(d.ci_low, d.ci_high)}`)]
      : h("span", { class: "null-text" }, statusText(n.status, d.held_estimates)),
    h("p", { class: "small ink2" }, "Each outcome's effect, weighted by its odds. Computed in code.")];
}

function arithmeticTable(a) {
  const rows = a.drivers.flatMap((d) => d.terms.map((t) => h("tr", {},
    h("td", { class: "mono" }, d.contract_id), h("td", {}, t.outcome_id),
    h("td", { class: "num" }, t.probability.toFixed(3)),
    h("td", { class: "num" }, t.cell_mean !== undefined ? effect(t.cell_mean, 2) : h("span", { class: "null-text" }, t.note)),
    h("td", { class: "num" }, t.product !== undefined ? effect(t.product, 2) : "—"))));
  return h("div", {},
    h("table", { class: "table" },
      h("thead", {}, h("tr", {}, ["Driver", "Outcome", "p (used)", "Effect if it happens", "p × effect"].map((x) => h("th", { class: "caps" }, x)))),
      h("tbody", {}, rows)),
    h("p", { class: "small", style: { marginTop: "10px" } },
      a.analytic_mean !== undefined ? [h("b", {}, `Sum ${effect(a.analytic_mean, 2)}`), ` · forecast mean ${effect(a.forecast_mean, 2)} (${a.method}) · `] : null,
      h("span", { class: "muted" }, a.note)));
}

async function details(n, graph, ctx) {
  const d = n.details || {};
  if (n.kind === "forecast") return graph.arithmetic ? arithmeticTable(graph.arithmetic) : h("p", { class: "muted" }, "No forecast yet.");
  if (n.kind === "market_evidence") {
    const rows = [
      ["Status", n.status.replace(/_/g, " ")],
      ["Used in this forecast", d.used ? "yes" : "no (only passed, accepted evidence is combined)"],
      ["\u03b2 per 100 pts", d.beta !== undefined ? `${d.beta.toFixed(3)}${d.se !== undefined ? ` (se ${d.se.toFixed(3)})` : ""}` : null],
      ["Windows", `${d.n_windows} used \u00b7 ${d.excluded_windows} confounded excluded`],
      ["Placebo p", d.placebo_p !== undefined ? `${d.placebo_p.toFixed(2)} (${d.placebo_n} windows)` : null],
      ["Move", `${d.move_pts.toFixed(1)} pts on ${d.venue}`],
      ["Note", d.note || null],
    ].filter(([, v]) => v !== null);
    return h("dl", { class: "kv" }, rows.map(([k, v]) => [h("dt", {}, k), h("dd", {}, v)]));
  }
  if (n.kind === "outcome_estimate") {
    const ls = await Promise.all((d.estimate_ids || []).map((id) =>
      ctx.get(`/estimates/${encodeURIComponent(id)}/lineage`, { run: ctx.run.run_id, as_of: ctx.asOf }).catch(() => null)));
    return h("div", { class: "lineage" }, ls.filter(Boolean).map((l) => estimateBlock(l, ctx)));
  }
  const sourceId = n.kind === "source" ? n.ref : null;
  const claimSource = n.kind === "claim" ? graph.edges.find((e) => e.target === n.id && e.kind === "quotes") : null;
  const sid = sourceId || (claimSource ? claimSource.source.replace(/^src:/, "") : null);
  if (!sid || sid.startsWith("mev_")) return h("p", { class: "small" }, d.quoted_span || n.label);
  const src = await ctx.get(`/sources/${encodeURIComponent(sid)}`, { run: ctx.run.run_id, as_of: ctx.asOf }).catch(() => null);
  if (!src) return h("p", { class: "rejected-note" }, `${sid} is not visible at this time.`);
  const span = n.kind === "claim" ? (src.claims.find((c) => c.claim_id === n.ref) || {}).span : null;
  return h("div", {}, h("p", { class: "caps" }, `${src.source_type} · ${day(src.published_at)} · ${src.source_url}`),
    h("h3", { style: { margin: "6px 0 10px" } }, src.title),
    h("div", { class: "quote" }, highlighted(src.text, span)),
    n.kind === "claim" && n.rejected ? h("p", { class: "rejected-note", style: { marginTop: "8px" } }, (d.rejected_because || [d.reason]).join("; ")) : null);
}

/** 7c v3: the drivers that apply to this target only, with why (the scenario's exposure fact),
 * their odds, both cells and the analysts' reasoning. */
export function scopedCard(list, ctx) {
  if (!list || !list.length) return null;
  const est = (e) => h("li", { class: "scoped-est" },
    h("div", { class: "small" },
      h("b", {}, e.status === "estimated" ? effect(e.mean) : statusText(e.status)),
      e.status === "estimated" && e.sd !== undefined ? h("span", { class: "muted" }, ` ±${(e.sd * 100).toFixed(1)}`) : null,
      h("span", { class: "muted" }, ` · ${e.method}${e.created_by ? ` · ${e.created_by}` : ""}`)),
    e.rationale ? h("p", { class: "small" }, e.rationale) : h("p", { class: "small muted" }, "No reasoning recorded."));
  return h("section", { class: "card scoped-drivers", style: { marginBottom: "16px" } },
    h("h2", {}, `Scoped drivers for ${targetLabel(ctx.target)} (${list.length})`),
    h("p", { class: "small muted" }, "Drivers that apply to some targets only. This target has a term for each because of the exposure below (from the scenario's driver scopes, reviewed before the run); targets outside a driver's scope have none."),
    list.map((d) => h("article", { class: "scoped-driver", dataset: { contract: d.contract_id } },
      h("div", { class: "driver-top" }, h("b", {}, d.title), h("span", { class: "driver-id" }, d.contract_id),
        d.probability !== undefined ? h("span", { class: "small muted" }, ` · yes at ${(d.probability * 100).toFixed(0)}% in the forecast`) : null),
      h("p", { class: "small" }, h("span", { class: "caps" }, "Exposure "), d.exposure_fact || h("span", { class: "muted" }, "not in the scenario file")),
      h("div", { class: "grid cols-2" }, d.cells.map((c) => h("div", { class: "scoped-cell" },
        h("div", {}, h("span", { class: "caps" }, `if ${c.label}`), " ",
          c.status === "estimated" ? h("b", { class: ["num", c.mean < 0 ? "neg" : "pos"] }, effect(c.mean)) : h("span", { class: "null-text" }, statusText(c.status))),
        c.estimates.length ? h("details", {}, h("summary", { class: "small" }, `The AI's reasoning (${c.estimates.length})`), h("ul", {}, c.estimates.map(est)))
          : h("p", { class: "small muted" }, "No estimate in this cell."))))))); 
}

export async function render(root, ctx) {
  const targets = ((ctx.scenario && ctx.scenario.targets) || []).map((t) => t.target_id);
  const target = ctx.params.target && targets.includes(ctx.params.target) ? ctx.params.target : targets[0];
  const head = h("div", { class: "view-head" }, h("h1", {}, "Evidence graph"),
    h("p", {}, "Every forecast traces back to exact quotes and price data. Follow the lines from a source to the number it supports; click any box for details."));
  const chips = h("div", { class: "chips", role: "group", "aria-label": "Target" }, targets.map((t) =>
    h("button", { class: "chip", type: "button", "aria-pressed": String(t === target), onclick: () => ctx.nav("graph", { target: t }) },
      t.replace(/^SYN_/, ""))));
  if (!target) {
    add(root, head, h("p", { class: "card empty" }, "This run has no targets."));
    return;
  }
  const graph = await ctx.get(`/scenarios/${ctx.scenarioId}/targets/${encodeURIComponent(target)}/graph`,
    { run: ctx.run.run_id, as_of: ctx.asOf }, { signal: ctx.signal });
  const panel = h("section", { class: "card", style: { marginTop: "16px" }, "aria-live": "polite" },
    h("p", { class: "muted" }, "Click a box to see its quote, document or checks."));
  const boxes = {};
  const buttons = [];
  const cols = COLUMNS.map((title, i) => h("div", { class: "graph-col" }, h("div", { class: "caps" }, title),
    graph.nodes.filter((n) => n.column === i).map((n) => {
      const b = h("button", { class: ["node", n.kind === "forecast" ? "forecast" : null, n.rejected ? "rejected" : null], type: "button",
        "aria-pressed": "false", dataset: { node: n.id } }, nodeBody(n));
      b.addEventListener("click", async () => {
        for (const x of buttons) x.setAttribute("aria-pressed", "false");
        b.setAttribute("aria-pressed", "true");
        mount(panel, h("p", { class: "muted" }, "Loading…"));
        mount(panel, await details(n, graph, ctx));
      });
      buttons.push(b);
      boxes[n.id] = b;
      return b;
    })));
  const links = s("svg", { class: "graph-links", "aria-hidden": "true" });
  const grid = h("div", { class: "graph" }, links, cols);
  const draw = () => {
    if (!grid.isConnected) return;
    const box = grid.getBoundingClientRect();
    clear(links);
    for (const e of graph.edges) {
      const a = boxes[e.source];
      const b = boxes[e.target];
      if (!a || !b) continue;
      const ra = a.getBoundingClientRect();
      const rb = b.getBoundingClientRect();
      add(links, s("path", { class: [e.kind, e.rejected ? "rejected" : null],
        d: linkPath(ra.right - box.left, ra.top + ra.height / 2 - box.top, rb.left - box.left, rb.top + rb.height / 2 - box.top) }));
    }
  };
  requestAnimationFrame(draw);
  if (window.ResizeObserver) new ResizeObserver(() => requestAnimationFrame(draw)).observe(grid);
  add(root, head, chips, scopedCard(graph.scoped_drivers, { ...ctx, target: graph.target_id }), h("section", { class: "card" }, grid), panel,
    h("p", { class: "small muted", style: { marginTop: "8px" } }, `${targetLabel(graph.target_id)} at ${day(ctx.asOf)}: ${graph.nodes.length} boxes, ${graph.edges.length} links.`));
}
