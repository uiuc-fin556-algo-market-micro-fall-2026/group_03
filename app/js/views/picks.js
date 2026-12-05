// Pick the winners (session 5d): choose Yes / No / market odds per driver contract; every target's
// expected effect with its 80% interval and belief shape updates on each click, next to the market
// odds (dashed). A click on a target shows which picks drive it and links to its evidence graph.
// All numbers come from GET /scenarios/{id}/what-if (the replay's forecaster, nothing stored).
import { ApiError } from "../api.js";
import { effectDomain } from "../charts.js";
import { add, h, mount } from "../dom.js";
import { effect, interval, prob, statusText, targetLabel } from "../format.js";
import { buildHash } from "../router.js";
import { debounce } from "../state.js";
import { beliefSvg, curveAxis, driverClass } from "../svg.js";
import {
  MARKET,
  buttonWords,
  changeView,
  choice,
  dropConflicts,
  droppedText,
  horizonText,
  outcomeWords,
  parsePicks,
  notExposedText,
  pickRows,
  restsOnText,
  splitDrivers,
  serializePicks,
  setPick,
  unpicked,
} from "../whatif.js";

const OPTIONS = [["yes", "Yes"], [MARKET, "Market odds"], ["no", "No"]];
const options = (d) => {
  const w = buttonWords(d);
  return OPTIONS.map(([v, label]) => [v, v === "yes" ? w.yes : v === "no" ? w.no : label]);
};
let scopedOpen = true; // kept across re-renders

function targetName(id, ctx) {
  const t = ctx.scenario && ctx.scenario.targets.find((x) => x.id === id);
  return (t && t.metadata && t.metadata.name) || "";
}

/** The what-if read; the API drops a pick that a result published by this time contradicts
 * (on_resolved=drop) and says which, so scrubbing past a result never fails a request. */
async function load(ctx, picks, signal) {
  const q = { run: ctx.run.run_id, as_of: ctx.asOf, on_resolved: "drop" };
  const url = `/scenarios/${ctx.scenarioId}/what-if`;
  const data = await ctx.get(url, { ...q, picks: serializePicks(picks, ctx.driverIds || []) }, { signal });
  const fixed = dropConflicts(picks, data.drivers); // the same picks the API left out
  return { data, picks: fixed.picks, dropped: fixed.dropped };
}

export async function render(root, ctx) {
  let state = await load(ctx, parsePicks(ctx.params.picks), ctx.signal);
  let openTarget = ctx.params.target || null;
  let inflight = null;
  const driversEl = h("div", { class: "pick-drivers-wrap" });
  const barEl = h("section", { class: "card pick-bar" });
  const resultsEl = h("section", { class: "card pick-results", "aria-live": "polite" });
  const horizon = horizonText(state.data.horizon_days);

  const remember = () => ctx.replaceParams({
    picks: serializePicks(state.picks, state.data.drivers.map((d) => d.contract_id)),
    target: openTarget,
  });

  const refresh = debounce(async () => {
    if (inflight) inflight.abort();
    inflight = new AbortController();
    const mine = inflight;
    ctx.signal.addEventListener("abort", () => mine.abort(), { once: true });
    try {
      state = await load(ctx, state.picks, mine.signal);
      remember();
      draw();
    } catch (e) {
      if (e.name === "AbortError") return;
      mount(resultsEl, h("p", { class: "error" }, e instanceof ApiError ? e.detail : e.message));
    } finally {
      if (inflight === mine) resultsEl.removeAttribute("aria-busy");
    }
  }, 120);

  const pick = (contractId, value) => {
    state = { ...state, picks: setPick(state.picks, contractId, value), dropped: [] };
    remember();
    drawDrivers(); // the control answers at once; the numbers follow
    resultsEl.setAttribute("aria-busy", "true");
    refresh();
  };

  function drawDrivers() {
    const { core, scoped } = splitDrivers(state.data.drivers);
    const cards = (xs) => h("div", { class: "grid cols-3 pick-drivers" }, xs.map(({ d, index }) => card(d, index)));
    mount(driversEl, cards(core),
      scoped.length ? h("section", { class: "pick-scoped" },
        h("button", {
          class: "section-toggle", type: "button", "aria-expanded": String(scopedOpen),
          onclick: () => { scopedOpen = !scopedOpen; drawDrivers(); },
        }, `${scopedOpen ? "▾" : "▸"} Drivers that apply to some targets only (${scoped.length})`),
        h("span", { class: "small muted" }, " A pick here moves only the targets listed on its card."),
        scopedOpen ? cards(scoped) : null) : null);
  }

  function card(d, i) {
    const c = choice({ ...d, picked: state.picks[d.contract_id] });
    const title = outcomeWords(d) ? d.title : d.label || d.title; // the words go on their own line
    return h("section", { class: ["card", "pick-card", driverClass(i)], dataset: { contract: d.contract_id } },
      h("div", { class: "driver-top" },
        h("div", { class: "driver-title" }, h("span", { class: "swatch" }), title),
        h("span", { class: "driver-id" }, d.contract_id)),
      h("div", { class: "pick-odds" },
        c.locked ? h("span", { class: "pill good" }, c.note)
          : d.p === undefined ? h("span", { class: "null-text" }, "no quote yet")
            : [h("span", { class: "muted" }, "Market odds "), h("b", { class: "num" }, prob(d.p))]),
      outcomeWords(d) ? h("div", { class: "small ink2" }, `Yes: ${outcomeWords(d).yes} · No: ${outcomeWords(d).no}`) : null,
      d.scope ? h("div", { class: "small ink2 pick-scope" },
        d.scope.length ? `Applies to: ${d.scope.map(targetLabel).join(", ")}` : "Applies to no target: a pick here moves nothing") : null,
      h("div", { class: "seg", role: "radiogroup", "aria-label": `${title}: your pick` },
        options(d).map(([value, label]) => h("button", {
          type: "button", role: "radio", class: ["seg-btn", value === MARKET ? "market" : value],
          "aria-checked": String(c.value === value), disabled: c.locked,
          dataset: { value },
          onclick: () => { if (!c.locked && c.value !== value) pick(d.contract_id, value); },
        }, label))));
  }

  function drawBar() {
    const n = Object.keys(state.picks).length;
    const others = unpicked(state.data.drivers.map((d) => ({ ...d, picked: state.picks[d.contract_id] })));
    mount(barEl,
      h("div", { class: "pick-bar-text" },
        h("b", {}, n ? `${n} pick${n === 1 ? "" : "s"}` : "No picks yet: everything at market odds"),
        h("span", { class: "small ink2" },
          others.length && n
            ? `Not picked, so at market odds: ${others.map((d) => `${d.label || d.title} ${prob(d.p)}`).join(", ")}. `
            : "",
          "Contracts you don't pick keep their market odds; they are not adjusted for any correlation with your picks.")),
      state.dropped.length
        ? h("span", { class: "pill warn", role: "status" },
          droppedText(state.dropped))
        : null,
      h("button", { class: "btn", type: "button", disabled: !n, onclick: () => {
        state = { ...state, picks: {}, dropped: [] };
        remember();
        drawDrivers();
        resultsEl.setAttribute("aria-busy", "true");
        refresh();
      } }, "Reset to market odds"));
  }

  function detail(t) {
    const label = targetLabel(t.target_id);
    const rows = pickRows(t, state.data.drivers);
    const graph = buildHash("graph", { target: label, run: ctx.run.run_id, as_of: ctx.asOf });
    return h("div", { class: "pick-detail", id: `pick-detail-${label}` },
      rows.length
        ? h("table", { class: "table pick-table" },
          h("thead", {}, h("tr", {}, ["Pick", "Effect if it happens", "Share of the change"].map((x) => h("th", { class: "caps" }, x)))),
          h("tbody", {}, rows.map((r) => h("tr", { class: driverClass(r.index) },
            h("td", {}, h("span", { class: "swatch" }), ` ${r.title}: `, h("b", {}, r.picked)),
            h("td", {}, r.cellNull ? h("span", { class: "null-text" }, r.cell) : h("span", { class: "num" }, r.cell)),
            h("td", {}, r.shift ? h("span", { class: ["num", r.shiftSign] }, r.shift) : h("span", { class: "muted" }, "none"))))))
        : h("p", { class: "muted small" }, "Pick an outcome above to see which picks drive this company."),
      rows.length ? h("p", { class: "muted small" },
        "Each share is exact arithmetic on the cells' averages; the change above comes from the Monte Carlo draws, so the two can differ a little.") : null,
      h("a", { class: "btn", href: graph }, "Open the evidence graph →"));
  }

  function drawResults() {
    const targets = state.data.targets;
    const domain = effectDomain(targets.flatMap((t) => [t.picked, t.market]));
    const level = Math.round((targets.map((t) => t.picked.ci_level).find(Boolean) || 0.8) * 100);
    const rows = targets.map((t) => {
      const label = targetLabel(t.target_id);
      const open = openTarget === label;
      const est = t.picked.status === "estimated";
      const ch = changeView(t);
      const toggle = () => {
        openTarget = open ? null : label;
        remember();
        drawResults();
      };
      return h("div", { class: ["pick-row", open ? "open" : null], dataset: { target: label } },
        h("button", {
          class: "pick-row-main", type: "button", "aria-expanded": String(open),
          "aria-controls": `pick-detail-${label}`, onclick: toggle,
        },
          h("span", { class: "effect-name" }, h("b", {}, label), h("span", {}, targetName(t.target_id, ctx))),
          h("span", { class: "pick-curve" }, beliefSvg(t.picked, { domain, then: t.market })),
          h("span", { class: "effect-value" },
            est ? [h("span", { class: ["num", t.picked.mean < 0 ? "neg" : "pos"] }, effect(t.picked.mean)),
              h("span", { class: "range" }, interval(t.picked.ci_low, t.picked.ci_high))]
              : h("span", { class: "null-text" }, statusText(t.picked.status))),
          h("span", { class: "pick-change" },
            ch.kind === "none" ? h("span", { class: "muted small" }, notExposedText(t) || "at market odds")
              : ch.kind === "null" ? h("span", { class: "pill neutral" }, "no detectable effect")
                : h("span", { class: ["pill", ch.kind === "down" ? "bad" : "info"] },
                  `${ch.kind === "up" ? "▲ " : ch.kind === "down" ? "▼ " : ""}${ch.text}`),
            ch.kind === "none" || ch.kind === "null" ? null : h("span", { class: "rests" }, restsOnText(t.rests_on)))),
        open ? detail(t) : null);
    });
    mount(resultsEl,
      h("div", { class: "card-head stacked" }, h("h2", {}, `Expected effect ${horizon}`),
        h("div", { class: "legend" },
          h("span", {}, h("i", { class: "solid" }), "your picks"),
          h("span", {}, h("i", { class: "dashed" }), "market odds"),
          h("span", {}, `${level}% interval`))),
      h("div", { class: "pick-head", "aria-hidden": "true" },
        h("span", { class: "caps" }, "Company"), curveAxis(domain), h("span", { class: "caps right" }, "With your picks"),
        h("span", { class: "caps right" }, "vs market odds")),
      rows);
  }

  function draw() {
    drawDrivers();
    drawBar();
    drawResults();
  }

  draw();
  add(root,
    h("div", { class: "view-head" }, h("h1", {}, "Pick the winners"),
      h("p", {}, `Choose how each contract resolves, or leave it at the market odds. Every company's expected effect ${horizon} updates as you pick. Click a company to see which picks drive it.`)),
    driversEl, barEl, resultsEl);
}
