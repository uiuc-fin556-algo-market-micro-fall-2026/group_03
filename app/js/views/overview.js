// Overview (phase 5c, mockup v2-overview): driver cards, belief curves per target, odds so far.
import { effectDomain } from "../charts.js";
import { add, h } from "../dom.js";
import { effect, interval, points, probDigits, prob, resolvedLabel, statusText, targetLabel } from "../format.js";
import { axisLabels } from "../scrubber.js";
import { beliefSvg, curveAxis, driverClass, oddsSvg, oddsWidth, sparkSvg } from "../svg.js";

export async function render(root, ctx) {
  const q = { run: ctx.run.run_id, as_of: ctx.asOf };
  const base = `/scenarios/${ctx.scenarioId}`;
  const [drivers, forecasts] = await Promise.all([
    ctx.get(`${base}/drivers`, { ...q, series_from: ctx.start }, { signal: ctx.signal }),
    ctx.get(`${base}/forecasts`, q, { signal: ctx.signal }),
  ]);
  add(root, 
    h("div", { class: "view-head" }, h("h1", {}, "Overview"),
      h("p", {}, "Market odds are the input. The forecasts below re-weight the conditional estimates by those odds, so they move every time you scrub or press play.")),
    h("div", { class: "grid cols-3" }, drivers.drivers.map((d, i) => driverCard(d, i))),
    h("div", { class: "grid cols-2", style: { marginTop: "16px" } },
      effectCard(forecasts.forecasts, ctx),
      oddsCard(drivers.drivers, ctx, drivers.events)),
  );
}

export function driverCard(d, i) {
  const rec = d.venues.find((v) => v.of_record) || d.venues[0] || {};
  const ch = points(rec.change_7d);
  return h("section", { class: ["card", "driver-card", driverClass(i)], dataset: { contract: d.driver.contract_id } },
    h("div", { class: "driver-top" },
      h("div", { class: "driver-title" }, h("span", { class: "swatch" }), d.outcome_label || d.driver.title),
      h("span", { class: "driver-id" }, d.driver.contract_id)),
    rec.resolution
      ? h("div", { class: "big-prob resolved" }, resolvedLabel(rec.resolution))
      : h("div", { class: "big-prob", "aria-label": `probability ${prob(d.probability_of_record)}` },
        d.probability_of_record === null || d.probability_of_record === undefined
          ? h("span", { class: "null-text" }, "no quote yet")
          : [probDigits(d.probability_of_record), h("small", {}, "%")]),
    h("div", { class: "venues" },
      d.venues.map((v) => h("span", {}, `${v.venue} `, v.p === undefined ? h("span", { class: "muted" }, "not open") : prob(v.p))),
      ch ? h("span", { class: ["change", `dir-${ch.dir}`] }, ch.arrow, ` ${ch.text} 7d`) : h("span", { class: "muted" }, "7-day change: not enough history")),
    sparkSvg(rec.series || [], driverClass(i)),
  );
}

function name(t, ctx) {
  const target = ctx.scenario && ctx.scenario.targets.find((x) => x.id === t);
  return (target && target.metadata && target.metadata.name) || "";
}

export function effectCard(list, ctx) {
  const domain = effectDomain(list);
  const rows = list.map((f) => effectRow(f, ctx, domain));
  return h("section", { class: "card" },
    h("div", { class: "card-head stacked" }, h("h2", {}, "Expected effect by the day after the result"),
      h("span", { class: "small muted" }, `${Math.round(((list.find((f) => f.ci_level) || {}).ci_level || 0.8) * 100)}% interval`)),
    h("div", { class: "effect-rows" },
      h("span", {}), curveAxis(domain), h("span", {}),
      rows.flat()),
  );
}

function effectRow(f, ctx, domain) {
  const label = targetLabel(f.target_id);
  const open = () => ctx.nav("graph", { target: label });
  const est = f.status === "estimated";
  return [
    h("div", { class: "effect-name effect-row-link", onclick: open, dataset: { version: String(f.version), createdAt: f.created_at } },
      h("b", {}, label), h("span", {}, name(f.target_id, ctx))),
    h("div", { class: "effect-row-link", onclick: open }, beliefSvg(f, { domain })),
    h("div", { class: "effect-value", dataset: { forecast: f.forecast_id, version: String(f.version), createdAt: f.created_at } },
      est ? [h("span", { class: ["num", f.mean < 0 ? "neg" : "pos"] }, effect(f.mean)), h("span", { class: "range" }, interval(f.ci_low, f.ci_high))]
        : h("span", { class: "null-text" }, statusText(f.status, f.held_estimates))),
  ];
}

export function oddsCard(drivers, ctx, events = []) {
  return h("section", { class: "card" },
    h("div", { class: "card-head stacked" }, h("h2", {}, "Odds so far"),
      h("div", { class: "legend" },
        drivers.map((d, i) => h("span", { class: driverClass(i) }, h("i"), d.outcome_label || d.driver.contract_id)),
        h("span", {}, h("i", { class: "move" }), "market move"),
        h("span", {}, h("i", { class: "dashed" }), "confounded window (excluded)"),
        events.length ? h("span", {}, h("i", { class: "dotted" }), "news the run handled") : null)),
    oddsSvg(drivers, { start: ctx.start, end: ctx.end, asOf: ctx.asOf, labels: axisLabels(ctx.start, ctx.end), events,
      width: oddsWidth(typeof window !== "undefined" ? window.innerWidth : undefined) }),
  );
}

