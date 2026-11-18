// Present mode (phase 5c, mockup v2-present): full screen (rail hidden), replays the season from its
// start, with captions written by code from the run's events and changelog (no LLM); an Exit button.
import { captionAt } from "../captions.js";
import { add, h } from "../dom.js";
import { dayTime } from "../format.js";
import { driverCard, effectCard, oddsCard } from "./overview.js";

let started = false;
let unsubscribe = null;

export async function render(root, ctx) {
  if (!started) {
    started = true;
    unsubscribe = ctx.store.subscribe((s, changed) => {
      if (changed.includes("view") && s.view !== "present") {
        started = false;
        ctx.stopPlayback();
        if (unsubscribe) unsubscribe();
      }
    });
    ctx.startPlayback(ctx.start, { seconds: 180 });
  }
  const q = { run: ctx.run.run_id, as_of: ctx.asOf };
  const base = `/scenarios/${ctx.scenarioId}`;
  const opt = { signal: ctx.signal };
  const [drivers, forecasts, activity, changelog] = await Promise.all([
    ctx.get(`${base}/drivers`, { ...q, series_from: ctx.start }, opt),
    ctx.get(`${base}/forecasts`, q, opt),
    ctx.get(`${base}/activity`, q, opt),
    ctx.get(`${base}/changelog`, q, opt),
  ]);
  const events = activity.steps.flatMap((st) => st.events.map((e) => e.event));
  const cap = captionAt(ctx.asOf, { events, changelog: changelog.entries });
  const text = cap.text.split("\n")[0];
  // The caption comes first in the page: fixed at the bottom on wide screens, in the flow (above
  // the cards, never over one) on phones.
  add(root, 
    h("div", { class: "view-head" }, h("h1", {}, "Overview")),
    h("div", { class: "caption-bar", role: "status", "aria-live": "polite" },
      h("time", { datetime: ctx.asOf }, dayTime(ctx.asOf)),
      h("p", {}, text),
      h("button", { class: "btn", type: "button", onclick: () => ctx.nav("overview") }, "Exit")),
    h("div", { class: "grid cols-3" }, drivers.drivers.map((d, i) => driverCard(d, i))),
    h("div", { class: "grid cols-2", style: { marginTop: "16px" } }, effectCard(forecasts.forecasts, ctx), oddsCard(drivers.drivers, ctx, drivers.events)),
  );
}
