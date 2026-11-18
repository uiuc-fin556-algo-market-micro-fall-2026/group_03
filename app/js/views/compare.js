// Compare two dates (phase 5c, mockup v2-compare): a second date against the scrubber's; odds then ->
// now; per target the belief curve then (dashed) and now (filled), the change, and why it changed
// (the changelog between the dates). Two ordinary as_of reads; no new math.
import { effectDomain } from "../charts.js";
import { compareRows, oddsChange, whyChanged } from "../compare.js";
import { add, h } from "../dom.js";
import { day, dayTime, effect, isoZ, prob, resolvedLabel, signedPoints, statusText, targetLabel } from "../format.js";
import { debounce } from "../state.js";
import { beliefSvg, driverClass } from "../svg.js";
import { floorToStep, timeScale } from "../scrubber.js";

const DAY = 86_400_000;

function defaultFrom(ctx) {
  const a = new Date(ctx.start).getTime();
  const b = new Date(ctx.asOf).getTime();
  const month = b - 30 * DAY;
  return isoZ(new Date(month > a ? month : a + (b - a) / 2));
}

function value(f) {
  if (!f) return h("span", { class: "muted" }, "no forecast");
  if (f.status === "estimated") return h("span", { class: "num" }, effect(f.mean));
  return h("span", { class: "null-text" }, statusText(f.status, f.held_estimates));
}

function badge(row) {
  if (row.delta === null) {
    return h("span", { class: "pill info" }, row.change === "status" ? "status changed" : "no change");
  }
  const cls = row.change === "same" ? "info" : row.delta < 0 ? "bad" : "info";
  const arrow = row.change === "up" ? "▲ " : row.change === "down" ? "▼ " : "";
  return h("span", { class: ["pill", cls] }, `${arrow}${effect(Math.abs(row.delta)).replace(/^[+−±]/, "")}`);
}

export async function render(root, ctx) {
  const now = ctx.asOf;
  let from = ctx.params.from || defaultFrom(ctx);
  if (new Date(from) > new Date(now)) from = defaultFrom(ctx);
  const run = ctx.run.run_id;
  const base = `/scenarios/${ctx.scenarioId}`;
  const opt = { signal: ctx.signal };
  const [fThen, fNow, dThen, dNow, chg] = await Promise.all([
    ctx.get(`${base}/forecasts`, { run, as_of: from }, opt),
    ctx.get(`${base}/forecasts`, { run, as_of: now }, opt),
    ctx.get(`${base}/drivers`, { run, as_of: from, series_from: from }, opt),
    ctx.get(`${base}/drivers`, { run, as_of: now, series_from: now }, opt),
    ctx.get(`${base}/changelog`, { run, as_of: now, from, to: now }, opt),
  ]);
  const rows = compareRows(fThen.forecasts, fNow.forecasts);
  const domain = effectDomain([...fThen.forecasts, ...fNow.forecasts]);
  const odds = oddsChange(dThen.drivers, dNow.drivers);
  const scale = timeScale(ctx.start, now > ctx.start ? now : ctx.end);
  const go = debounce((t) => ctx.nav("compare", { from: isoZ(t) }), 220);
  // a short run needs the hour, or both pills read the same day
  const short = new Date(ctx.end).getTime() - new Date(ctx.start).getTime() < 3 * DAY;
  const when = (t) => (short ? dayTime(t, false) : day(t));
  const label = h("span", { class: "date-pill" }, when(from));
  const slider = h("input", {
    type: "range", min: "0", max: "1000", value: String(Math.round(scale.toFrac(from) * 1000)),
    "aria-label": "The earlier date to compare with",
    oninput: (e) => {
      const t = floorToStep(scale.fromFrac(Number(e.target.value) / 1000), ctx.start, ctx.stepMs);
      label.textContent = when(t);
      go(t);
    },
  });
  add(root, 
    h("div", { class: "view-head" }, h("h1", {}, "Compare two dates"),
      h("p", {}, "What did the system believe then, what does it believe now, and why did it change? Both sides only use what was known at their own date.")),
    h("section", { class: "card compare-bar" }, label, slider, h("span", { class: "muted" }, "→"),
      h("span", { class: "date-pill now" }, `${when(now)} (scrubber)`)),
    h("div", { class: "grid cols-3", style: { marginTop: "16px" } }, odds.map((o, i) =>
      h("section", { class: ["card", "odds-change", driverClass(i)] },
        h("span", { class: "swatch" }), h("b", {}, o.label),
        h("span", { class: "muted small" }, o.then === null ? "—" : prob(o.then)), h("span", { class: "muted" }, "→"),
        h("span", { class: ["now", o.resolved ? "resolved" : null] }, o.resolved ? resolvedLabel(o.resolved) : o.now === null ? "—" : prob(o.now)),
        o.delta === null ? null : h("span", { class: "pill info" }, signedPoints(o.delta))))),
    h("section", { class: "card table-scroll", style: { marginTop: "16px" } },
      h("table", { class: "table compare-table" },
        h("thead", {}, h("tr", {}, ["Target", "Belief shape: dashed = then, filled = now", "Then", "Now", "Why it changed"]
          .map((x) => h("th", { class: "caps" }, x)))),
        h("tbody", {}, rows.map((r) => h("tr", { dataset: { target: r.target } },
          h("td", { class: "mono" }, targetLabel(r.target)),
          h("td", { class: "curve" }, beliefSvg(r.now || { status: "pending" }, { domain, height: 34, then: r.then })),
          h("td", {}, value(r.then)),
          h("td", {}, value(r.now), h("div", {}, badge(r))),
          h("td", { class: "small ink2" }, whyChanged(chg.entries, r.target, day))))))),
  );
}
