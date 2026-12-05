// The app shell (phase 5c): left rail, sticky top bar with replay controls and the time scrubber,
// one view at a time chosen by the URL hash. Every view reads only the API, with the scrubber's
// as_of: nothing from after that time can appear.

import { errorText, get, send } from "./api.js";
import { clear, h, mount } from "./dom.js";
import { dayTime, day, isoZ, prob, timelineCount } from "./format.js";
import { icon } from "./icons.js";
import { openEscalations } from "./operator.js";
import { buildHash, parseHash, pickRun } from "./router.js";
import {
  axisLabels,
  floorToStep,
  labelText,
  nextTick,
  playbackTimes,
  prevTick,
  snap,
  resultMarks,
  stepMsOf,
  ticksFrom,
  timeScale,
} from "./scrubber.js";
import { createStore, debounce } from "./state.js";

const VIEWS = {
  overview: { label: "Overview", icon: "overview", load: () => import("./views/overview.js") },
  matrix: { label: "What-if matrix", icon: "matrix", load: () => import("./views/matrix.js") },
  picks: { label: "Pick the winners", icon: "picks", load: () => import("./views/picks.js") },
  compare: { label: "Compare dates", icon: "compare", load: () => import("./views/compare.js") },
  graph: { label: "Evidence graph", icon: "graph", load: () => import("./views/graph.js") },
  evidence: { label: "Evidence", icon: "evidence", load: () => import("./views/evidence.js"), count: "claims" },
  reasoning: { label: "AI reasoning", icon: "reasoning", load: () => import("./views/reasoning.js"), count: "events" },
  changelog: { label: "Changelog", icon: "changelog", load: () => import("./views/changelog.js"), count: "changes" },
  setup: { label: "Setup", icon: "setup", load: () => import("./views/setup.js") },
  present: { label: "Present", icon: "present", load: () => import("./views/present.js"), hidden: true },
};
const FINAL = new Set(["finished", "stopped", "failed", "lost", "not_controlled"]);
const reducedMotion = () => window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

const root = document.getElementById("app");
let store;
let ctx; // shared with views: run, scenario, window, helpers
const els = {};
let renderSeq = 0;
let abort = null;
let playing = null; // {timer} while a playback runs
let source = null; // EventSource for a live run
let renderedAsOf = null; // the as_of of the view now on screen (playback waits for it)
const FRAME_WAIT_MS = 5000;

// ------------------------------------------------------------------ boot

async function boot() {
  const { view, params } = parseHash(location.hash);
  let list;
  let defaultRun;
  try {
    ({ scenarios: list, default_run: defaultRun } = await get("/scenarios"));
  } catch (e) {
    mount(root, h("div", { class: "error" }, `The API did not answer: ${e.message}`));
    return;
  }
  const runs = list.flatMap((sc) => sc.runs.map((r) => ({ ...r, question: sc.question })));
  const run = pickRun(runs, params.run, defaultRun);
  if (!run) {
    mount(root, h("div", { class: "view" }, h("h1", {}, "No runs yet"),
      h("p", { class: "ink2" }, "Run a replay (make replay …) or start one from the API, then reload.")));
    return;
  }
  const start = run.start || run.created_at;
  const end = run.end && new Date(run.end) > new Date(start) ? run.end : run.run_clock;
  const stepMs = stepMsOf(run);
  ctx = {
    run,
    scenarioId: run.scenario_id,
    start,
    end,
    stepMs,
    clock: run.run_clock,
    scale: timeScale(start, end),
    scenario: null,
    status: null,
    ticks: [],
    get,
    send,
    nav,
    day,
    dayTime,
  };
  const asOf = clampAsOf(params.as_of || run.run_clock);
  store = createStore({ view, asOf, params });
  buildShell();
  window.addEventListener("hashchange", onHash);
  store.subscribe(onState);
  await Promise.all([loadScenario(), loadTicks(), loadStatus()]);
  renderTop();
  renderView();
  refreshRail();
  followLive();
}

function clampAsOf(t) {
  const lo = new Date(ctx.start).getTime();
  const hi = new Date(ctx.clock).getTime();
  const v = Math.min(Math.max(new Date(t).getTime() || hi, lo), hi);
  return isoZ(new Date(v));
}

async function loadScenario() {
  try {
    ctx.scenario = await get(`/scenarios/${ctx.scenarioId}`, { run: ctx.run.run_id, as_of: ctx.clock });
  } catch {
    ctx.scenario = null;
  }
}

async function loadTicks() {
  try {
    const d = await get(`/scenarios/${ctx.scenarioId}/drivers`, { run: ctx.run.run_id, as_of: ctx.clock, series_from: ctx.start });
    ctx.ticks = ticksFrom(d.drivers);
    ctx.driverIds = d.drivers.map((x) => x.driver.contract_id);
    ctx.scheduled = d.drivers.map((x) => ({ contract: x.driver.contract_id, at: x.driver.resolves_at }));
  } catch {
    ctx.ticks = [];
    ctx.driverIds = [];
    ctx.scheduled = [];
  }
}

async function loadStatus() {
  try {
    ctx.status = await get(`/runs/${ctx.run.run_id}`);
  } catch {
    ctx.status = null;
  }
}

// ------------------------------------------------------------------ navigation and state

function nav(view, params = {}) {
  const s = store.get();
  location.hash = buildHash(view, { ...params, run: ctx.run.run_id, as_of: s.asOf });
}

function onHash() {
  const { view, params } = parseHash(location.hash);
  const patch = { view, params };
  if (params.as_of) patch.asOf = clampAsOf(params.as_of);
  store.set(patch);
}

let lastRail = 0;
const rerender = debounce(() => {
  renderView();
  // while playing back, the rail's counts and budget refresh at most every 2 s (4 requests each)
  if (!playing || Date.now() - lastRail > 2000) {
    lastRail = Date.now();
    refreshRail();
  }
}, 140);

function onState(state, changed) {
  if (changed.includes("asOf")) {
    renderScrubber();
    history.replaceState(null, "", buildHash(state.view, { ...state.params, run: ctx.run.run_id, as_of: state.asOf }));
    rerender();
  }
  if (quietParams && changed.length === 1 && changed[0] === "params") {
    history.replaceState(null, "", buildHash(state.view, { ...state.params, run: ctx.run.run_id, as_of: state.asOf }));
    return;
  }
  if (changed.includes("view") || changed.includes("params")) {
    document.body.classList.toggle("presenting", state.view === "present");
    renderNav();
    renderView();
  }
}

function setAsOf(t) {
  store.set({ asOf: clampAsOf(t) });
}

/** A view's own state in the URL (e.g. the picks) without re-rendering the view: the store keeps
 * it, so a scrub or a reload re-renders with it. Empty values are removed. */
let quietParams = false;
function replaceParams(patch) {
  const params = { ...store.get().params };
  for (const [k, v] of Object.entries(patch)) {
    if (v === undefined || v === null || v === "") delete params[k];
    else params[k] = v;
  }
  quietParams = true;
  try {
    store.set({ params });
  } finally {
    quietParams = false;
  }
}

// ------------------------------------------------------------------ shell

function buildShell() {
  els.nav = h("ul", { class: "nav" });
  els.railFoot = h("div", { class: "rail-foot" });
  els.title = h("div", { class: "title" });
  els.controls = h("div", { class: "controls" });
  els.scrubber = h("div", { class: "scrubber" });
  els.view = h("main", { class: "view", id: "view", tabindex: "-1" });
  mount(
    root,
    h("div", { class: "shell" },
      h("nav", { class: "rail", "aria-label": "Views" },
        h("div", { class: "brand" },
          h("div", { class: "brand-mark" }, icon("reasoning")),
          h("div", {}, h("div", { class: "brand-name" }, "fin556"), h("div", { class: "brand-sub" }, "Research harness"))),
        els.nav,
        els.railFoot),
      h("div", { class: "main" },
        h("header", { class: "topbar" }, h("div", { class: "topline" }, els.title, els.controls), els.scrubber),
        els.view)),
  );
  document.body.classList.toggle("presenting", store.get().view === "present");
  renderNav();
}

function renderNav(counts = ctx.counts || {}) {
  const current = store.get().view;
  mount(els.nav, Object.entries(VIEWS).filter(([, v]) => !v.hidden).map(([key, v]) =>
    h("li", {}, h("a", {
      href: buildHash(key, { run: ctx.run.run_id, as_of: store.get().asOf }),
      "aria-current": key === current ? "page" : null,
    }, icon(v.icon), v.label, v.count && counts[v.count] !== undefined ? h("span", { class: "count" }, String(counts[v.count])) : null))));
  // phone width: the rail is a horizontal tab strip; keep the current tab in view
  const a = els.nav.querySelector("[aria-current]");
  const strip = els.nav.closest(".rail");
  if (a && strip && strip.scrollWidth > strip.clientWidth) {
    const box = strip.getBoundingClientRect();
    const r = a.getBoundingClientRect();
    strip.scrollLeft += r.left - box.left - (box.width - r.width) / 2;
  }
}

function renderTop() {
  const sc = ctx.scenario;
  const n = sc ? sc.targets.length : 0;
  const name = ctx.scenarioId.replace(/^scn_/, "").replace(/_/g, " ");
  mount(els.title,
    h("h1", {}, `${name} → ${n} target${n === 1 ? "" : "s"}`),
    h("div", { class: "sub" }, "Scenario ", h("code", {}, ctx.scenarioId.replace(/^scn_/, "")),
      ctx.run.dataset_id ? [" · replay of ", h("code", {}, ctx.run.dataset_id)] : null));
  renderControls();
  renderScrubber();
}

function statusPill() {
  const st = ctx.status;
  const live = isLive();
  if (live && st.state === "paused") return h("span", { class: "pill good" }, h("span", { class: "dot" }), "Replay paused");
  if (live) return h("span", { class: "pill info" }, h("span", { class: "dot" }), st.state === "starting" ? "Starting" : "Live replay");
  if (st && st.state === "stopped") return h("span", { class: "pill warn" }, "Stopped");
  if (st && (st.state === "failed" || st.state === "lost")) return h("span", { class: "pill bad" }, st.state === "lost" ? "Worker lost" : "Failed");
  return h("span", { class: "pill good" }, h("span", { class: "dot" }), playing ? "Playing back" : "Replay finished");
}

function isLive() {
  return Boolean(ctx.status && ctx.status.controlled && !FINAL.has(ctx.status.state));
}

function renderControls() {
  const live = isLive();
  const runningLive = live && ctx.status.state !== "paused";
  const isPlaying = runningLive || Boolean(playing);
  els.asofTime = h("time", { datetime: store.get().asOf }, dayTime(store.get().asOf));
  mount(els.controls,
    statusPill(),
    h("div", { class: "asof" }, h("span", { class: "caps" }, "As of"), els.asofTime),
    // one group, so the buttons wrap together (never "<" on one row and the rest on the next)
    h("div", { class: "control-buttons" },
      h("button", { class: "btn icon-only", type: "button", "aria-label": "Previous event", onclick: onPrev }, icon("prev")),
      h("button", { class: "btn primary", type: "button", onclick: onPlay, "aria-pressed": isPlaying ? "true" : "false" },
        icon(isPlaying ? "pause" : "play"), isPlaying ? "Pause" : "Play"),
      h("button", { class: "btn icon-only", type: "button", "aria-label": live ? "Step one clock step" : "Next event", onclick: onNext }, icon("next")),
      h("button", { class: "btn", type: "button", onclick: () => nav("present") }, icon("present"), "Present")));
}

function renderScrubber() {
  if (!els.scrubber) return;
  const asOf = store.get().asOf;
  const f = ctx.scale.toFrac(asOf);
  if (els.asofTime) {
    els.asofTime.textContent = dayTime(asOf);
    els.asofTime.setAttribute("datetime", asOf);
  }
  if (els.thumb && els.fill && els.range) {
    els.thumb.style.left = `${f * 100}%`;
    els.fill.style.width = `${f * 100}%`;
    if (document.activeElement !== els.range) els.range.value = String(Math.round(f * 1000));
    els.range.setAttribute("aria-valuetext", dayTime(asOf));
    renderResults(asOf);
    return;
  }
  const labels = axisLabels(ctx.start, ctx.end);
  els.fill = h("div", { class: "fill", style: { width: `${f * 100}%` } });
  els.thumb = h("div", { class: "thumb", style: { left: `${f * 100}%` } });
  els.range = h("input", {
    type: "range", min: "0", max: "1000", step: "1", value: String(Math.round(f * 1000)),
    "aria-label": "Time: drag to see the state at any past moment", "aria-valuetext": dayTime(asOf),
    oninput: (e) => {
      stopPlayback();
      const t = ctx.scale.fromFrac(Number(e.target.value) / 1000);
      const span = ctx.scale.end - ctx.scale.start;
      // never snap to a result tick: its publish time is not known before it happens
      const snappable = ctx.ticks.filter((k) => k.kind !== "resolution");
      setAsOf(floorToStep(snap(t, snappable, span / 150), ctx.start, ctx.stepMs));
    },
  });
  const clockF = ctx.scale.toFrac(ctx.clock);
  els.results = h("div", { class: "results" });
  renderResults(asOf);
  mount(els.scrubber,
    h("div", { class: "track" }),
    clockF < 1 ? h("div", { class: "track future", style: { left: `${clockF * 100}%` }, title: "not yet run" }) : null,
    els.fill,
    ctx.ticks.filter((k) => k.kind !== "resolution").map((k) => h("div", { class: ["tick", k.kind], style: { left: `${ctx.scale.toFrac(k.at) * 100}%` }, title: `${k.kind.replace("_", " ")} · ${k.contract} · ${dayTime(k.at)}` })),
    els.results,
    els.range,
    els.thumb,
    h("div", { class: "labels", "aria-hidden": "true" }, labels.at.map((d) =>
      h("span", { style: { left: `${ctx.scale.toFrac(d) * 100}%` } }, labelText(d, labels.unit)))));
}

/** The results on the scrubber at ``asOf`` (phase 5f, no look-ahead): a published result shows
 * at its publish time only once that time has come; before, only its scheduled resolve time. */
function renderResults(asOf) {
  if (!els.results) return;
  const { published, scheduled } = resultMarks(ctx.ticks, ctx.scheduled, asOf, ctx.scale);
  const at = (t) => ({ left: `${ctx.scale.toFrac(t) * 100}%` });
  mount(els.results,
    published.map((r) => [
      h("div", { class: ["tick", "resolution"], style: at(r.at), title: `result published · ${r.contracts.join(", ")} · ${dayTime(r.at)}` }),
      h("span", { class: ["tick-label", r.edge], style: at(r.at) }, `Result published ${dayTime(r.at)}`)]),
    scheduled.map((r) => [
      h("div", { class: ["tick", "scheduled"], style: at(r.at), title: `scheduled to resolve · ${r.contracts.join(", ")} · ${dayTime(r.at)}` }),
      r.label ? h("span", { class: ["tick-label", "scheduled", r.edge], style: at(r.at) }, `Scheduled to resolve ${dayTime(r.at)}`) : null]));
}

// ------------------------------------------------------------------ rail: counts, budget, escalations

async function refreshRail() {
  const asOf = store.get().asOf;
  const q = { run: ctx.run.run_id, as_of: asOf };
  const base = `/scenarios/${ctx.scenarioId}`;
  const [claims, activity, changes, esc] = await Promise.all([
    get(`${base}/claims`, q).catch(() => null),
    get(`${base}/activity`, q).catch(() => null),
    get(`${base}/changelog`, q).catch(() => null),
    get("/escalations", { run: ctx.run.run_id, as_of: asOf }).catch(() => null),
  ]);
  if (store.get().asOf !== asOf) return; // a newer scrub is on its way
  ctx.counts = {
    claims: claims ? claims.claims.length + claims.refused.length : undefined,
    events: activity ? timelineCount(activity.steps) : undefined, // = the timeline's cards
    changes: changes ? changes.entries.length : undefined,
  };
  renderNav();
  const b = activity && activity.budget;
  const used = b ? b.today_llm_calls / b.max_llm_calls_per_day : null;
  mount(els.railFoot,
    b ? [h("div", { class: "rail-row" }, h("span", {}, "LLM budget today"), h("span", { class: "num" }, prob(used))),
      h("div", { class: "budget-bar", role: "img", "aria-label": `LLM budget used today ${prob(used)}` },
        h("span", { style: { width: `${Math.min(used, 1) * 100}%` } })),
      // phase 5g: the run's calls, the opening pass included (today may be a later day)
      h("div", { class: "rail-row", dataset: { budget: "run" } }, h("span", {}, "LLM calls this run"),
        h("span", { class: "num" }, `${b.used_llm_calls} / ${b.max_llm_calls_per_run}`)),
      b.opening_pass_llm_calls ? h("div", { class: "rail-note" }, `${b.opening_pass_llm_calls} in the opening research pass`) : null] : null,
    esc ? h("div", { class: "rail-row" }, h("span", {}, "Escalations open"), h("span", { class: "num" }, String(openEscalations(esc.escalations).length))) : null,
    h("div", { class: "rail-note" }, `Run ${ctx.run.run_id}`, ctx.run.dataset_id ? ` · dataset ${ctx.run.dataset_id}` : "",
      ". Every number comes from the API at the time on the scrubber."));
}

// ------------------------------------------------------------------ the view

async function renderView() {
  const seq = ++renderSeq;
  if (abort) abort.abort();
  abort = new AbortController();
  const s = store.get();
  const spec = VIEWS[s.view] || VIEWS.overview;
  try {
    const mod = await spec.load();
    if (seq !== renderSeq) return;
    const container = h("div", { class: "view-inner", dataset: { view: s.view, asOf: s.asOf } });
    await mod.render(container, {
      ...ctx, asOf: s.asOf, params: s.params, signal: abort.signal, setAsOf, replaceParams, store, startPlayback, stopPlayback,
      refresh: async () => { await loadStatus(); renderControls(); renderView(); refreshRail(); },
    });
    if (seq !== renderSeq) return;
    mount(els.view, container);
    renderedAsOf = s.asOf;
  } catch (e) {
    if (seq !== renderSeq || (e && e.name === "AbortError")) return;
    const err = errorText(e);
    mount(els.view, h("div", { class: ["card", "error", `error-${err.kind}`], role: "alert" },
      h("h2", {}, err.title), h("p", {}, err.text)));
    renderedAsOf = s.asOf;
  }
}

// ------------------------------------------------------------------ play, step, live

function stopPlayback() {
  if (playing) {
    clearTimeout(playing.timer);
    playing = null;
    renderControls();
  }
}

/** Play back a finished run from the scrubber's time to the clock, smoothly (or in event jumps
 * with reduced motion). Data is re-read at most every 250 ms; nothing is recomputed. */
function startPlayback(from, { seconds = 60, onTick } = {}) {
  stopPlayback();
  const start = new Date(from).getTime() >= new Date(ctx.clock).getTime() ? ctx.start : from;
  const span = new Date(ctx.clock).getTime() - new Date(start).getTime();
  const reduce = reducedMotion();
  const frames = reduce
    ? [...ctx.ticks.map((k) => k.at).filter((t) => t > start), ctx.clock]
    : playbackTimes(start, ctx.clock, Math.max(span / (seconds * 4), ctx.stepMs));
  let i = 0;
  playing = { timer: null };
  renderControls();
  const tick = () => {
    if (!playing) return;
    if (i >= frames.length) {
      stopPlayback();
      refreshRail();
      return;
    }
    setAsOf(floorToStep(frames[i++], ctx.start, ctx.stepMs));
    if (onTick) onTick(store.get().asOf);
    // the next frame waits for this one to be on screen (up to 5 s), so a slow API shows every
    // frame, slower, instead of aborting each render for the next and showing only the last
    const target = store.get().asOf;
    const began = Date.now();
    const wait = () => {
      if (!playing) return;
      const waited = Date.now() - began;
      const shown = renderedAsOf === target;
      if (waited >= (reduce ? 1000 : 250) && (shown || waited >= FRAME_WAIT_MS)) tick();
      else playing.timer = setTimeout(wait, 40);
    };
    playing.timer = setTimeout(wait, 40);
  };
  tick();
}

async function command(kind) {
  try {
    ctx.status = kind === "stop"
      ? await send("DELETE", `/runs/${ctx.run.run_id}`)
      : await send("POST", `/runs/${ctx.run.run_id}/${kind}`);
  } catch (e) {
    ctx.status = await get(`/runs/${ctx.run.run_id}`).catch(() => ctx.status);
  }
  renderControls();
}

function onPlay() {
  if (isLive()) return command(ctx.status.state === "paused" ? "resume" : "pause");
  if (playing) return stopPlayback();
  startPlayback(store.get().asOf);
}

function onPrev() {
  stopPlayback();
  const k = prevTick(store.get().asOf, ctx.ticks);
  setAsOf(k ? k.at : ctx.start);
}

function onNext() {
  if (isLive() && ctx.status.state === "paused") return command("step");
  stopPlayback();
  const k = nextTick(store.get().asOf, ctx.ticks);
  setAsOf(k ? k.at : ctx.clock);
}

/** A live run: follow its SSE stream; the scrubber follows the clock while it was at the clock. */
function followLive() {
  if (!isLive() || !window.EventSource) return;
  source = new EventSource(`/api/runs/${encodeURIComponent(ctx.run.run_id)}/stream`);
  const refresh = debounce(async () => {
    const atClock = store.get().asOf === clampAsOf(ctx.clock);
    if (ctx.status && ctx.status.clock) ctx.clock = ctx.status.clock;
    await loadTicks();
    renderTop();
    if (atClock) setAsOf(ctx.clock);
    else rerender();
  }, 700);
  source.addEventListener("status", (e) => {
    ctx.status = JSON.parse(e.data);
    renderControls();
    refresh();
  });
  for (const kind of ["forecast", "changelog", "event"]) source.addEventListener(kind, refresh);
  source.addEventListener("end", () => {
    source.close();
    source = null;
    loadStatus().then(renderControls);
  });
}


boot();
