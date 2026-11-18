// Setup (phase 5c, mockup v2-scenario; renamed from "Scenario" in 5d because it shows the scenario's
// configuration): question, drivers, trigger rules and budget, targets with mechanisms, discovery
// counts. Status today comes from the forecasts at the scrubber's time.
import { add, h } from "../dom.js";
import { dayTime, effect, resolvedLabel, statusText, targetLabel } from "../format.js";

const DUR = (iso) => {
  const m = /^P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?$/.exec(iso || "");
  if (!m) return iso || "";
  const [, d, hh, mm, ss] = m.map((x) => (x === undefined ? 0 : Number(x)));
  const parts = [];
  if (d) parts.push(`${d} d`);
  if (hh) parts.push(`${hh} h`);
  if (mm) parts.push(`${mm} min`);
  if (ss) parts.push(`${ss} s`);
  return parts.join(" ") || "0";
};

export async function render(root, ctx) {
  const q = { run: ctx.run.run_id, as_of: ctx.asOf };
  const [sc, fc, dr] = await Promise.all([
    ctx.get(`/scenarios/${ctx.scenarioId}`, q, { signal: ctx.signal }),
    ctx.get(`/scenarios/${ctx.scenarioId}/forecasts`, q, { signal: ctx.signal }),
    ctx.get(`/scenarios/${ctx.scenarioId}/drivers`, { ...q, series_from: ctx.asOf }, { signal: ctx.signal }).catch(() => null),
  ]);
  // phase 5e: when each result was published (known at as_of), next to its scheduled time
  const published = Object.fromEntries(((dr && dr.drivers) || []).map((d) => {
    const rec = d.venues.find((v) => v.of_record) || {};
    return [d.driver.contract_id, rec.resolved_at ? { at: rec.resolved_at, value: rec.resolution } : null];
  }));
  const byTarget = Object.fromEntries(fc.forecasts.map((f) => [f.target_id, f]));
  const s = sc.scenario;
  const rules = s.trigger_rules;
  const budget = s.budget;
  const disc = sc.discovery;
  add(root, 
    h("div", { class: "view-head" }, h("h1", {}, "Setup"),
      h("p", {}, "The only thing a person writes. Everything else, from the data to the research plan, the system works out. A new use case is a new scenario, not new code.")),
    h("section", { class: "card" }, h("div", { class: "caps" }, "Research question"), h("p", { class: "question" }, s.question)),
    h("div", { class: "grid cols-2", style: { marginTop: "16px" } },
      h("section", { class: "card table-scroll" },
        h("div", { class: "card-head" }, h("h2", {}, "Driver markets"), h("span", { class: "small muted" }, `${sc.drivers.length} contracts`)),
        h("table", { class: "table" },
          h("thead", {}, h("tr", {}, ["Contract", "Question", "Venue of record", "Scheduled to resolve", "Result published"].map((x) => h("th", { class: "caps" }, x)))),
          h("tbody", {}, sc.drivers.map((d) => {
            const p = published[d.contract_id];
            return h("tr", {},
              h("td", { class: "mono" }, d.contract_id), h("td", {}, d.title), h("td", {}, d.venue),
              h("td", { class: "mono nowrap" }, dayTime(d.resolves_at, false)),
              h("td", { class: "nowrap" }, p ? [h("span", { class: "mono" }, dayTime(p.at, false)), ` · ${resolvedLabel(p.value)}`]
                : h("span", { class: "muted" }, "not yet")));
          }))),
        h("p", { class: "small muted", style: { marginTop: "8px" } },
          "The scheduled time is when a contract is set to resolve. The forecast treats a result as known only from when its venue of record publishes it, which can be later.")),
      h("section", { class: "card" },
        h("div", { class: "card-head" }, h("h2", {}, "Trigger rules and budget"), h("span", { class: "small muted" }, "open questions §16.2–3")),
        h("dl", { class: "kv" }, [
          ["Min. move", `${rules.min_move_pts.toFixed(1)} pts`],
          ["Window", DUR(rules.window)],
          ["Debounce", DUR(rules.debounce)],
          ["Liquidity floor", String(rules.liquidity_floor)],
          ["Heartbeat", DUR(rules.heartbeat)],
          ["Budget / event", `${budget.per_event.toLocaleString("en-US")} tokens`],
          ["Budget / day", `${budget.per_day.toLocaleString("en-US")} tokens`],
          ["LLM calls / run", budget.max_llm_calls_per_run.toLocaleString("en-US")],
        ].map(([k, v]) => [h("dt", {}, k), h("dd", {}, v)])))),
    h("section", { class: "card table-scroll", style: { marginTop: "16px" } },
      h("div", { class: "card-head" }, h("h2", {}, "Targets"),
        disc ? h("span", { class: "small muted" }, `Target discovery: ${disc.checked} candidates checked · ${disc.kept} kept · ${disc.dropped} dropped`)
          : h("span", { class: "small muted" }, "Targets set in the scenario (no discovery)")),
      h("table", { class: "table" },
        h("thead", {}, h("tr", {}, ["Ticker", "Name", "Mechanism", "Status at this time"].map((x) => h("th", { class: "caps" }, x)))),
        h("tbody", {}, sc.targets.map((t) => {
          const md = t.metadata || {};
          const d = md.discovery || {};
          const f = byTarget[t.id];
          return h("tr", {},
            h("td", { class: "mono" }, t.ticker || targetLabel(t.id)),
            h("td", {}, md.name || ""),
            h("td", { class: "ink2" }, d.mechanism || (md.attributes && md.attributes.mechanism) || "—",
              d.status === "dropped" ? h("span", { class: "muted" }, ` (dropped: ${d.reason})`) : null),
            h("td", {}, !f ? h("span", { class: "muted" }, "no forecast yet")
              : f.status === "estimated" ? h("span", { class: ["num", f.mean < 0 ? "neg" : "pos"] }, effect(f.mean))
                : h("span", { class: "null-text" }, statusText(f.status, f.held_estimates))));
        })))),
  );
}
