// Present-mode captions (phase 5c), written by code from the run's own events and changelog: no LLM.

export const INTRO =
  "Replaying the season. Market odds are the input; every forecast re-weights as they move, " +
  "using only what was known that day.";

const ms = (t) => new Date(t).getTime();

function eventText(e) {
  const p = e.payload || {};
  if (e.kind === "market_move" && typeof p.p_before === "number" && typeof p.p_after === "number") {
    const a = Math.round(p.p_before * 100);
    const b = Math.round(p.p_after * 100);
    return `${p.contract_id} odds moved from ${a}% to ${b}%${p.venue ? ` on ${p.venue}` : ""}.`;
  }
  if (e.kind === "resolution") return `${p.contract_id} resolved ${p.value}.`;
  if (e.kind === "new_source") return `New document: ${p.title || p.doc_id}.`;
  if (e.kind === "user_edit" && p.operator) return `${p.description}.`;
  if (e.kind === "user_edit") return `Scenario edited: ${p.description || "a user edit"}.`;
  if (e.kind === "heartbeat") return "Scheduled sweep: forecasts re-checked.";
  return `${e.kind}.`;
}

/** The caption at ``asOf``: the latest material changelog entry, else the latest notable event,
 * within ``windowMs`` before it; otherwise the intro. Returns {at, text}. */
export function captionAt(asOf, { events = [], changelog = [] }, windowMs = 36 * 3_600_000) {
  const t = ms(asOf);
  const recent = (x) => ms(x) <= t && t - ms(x) <= windowMs;
  const chg = changelog.filter((c) => c.material && recent(c.created_at));
  if (chg.length) {
    const c = chg[chg.length - 1];
    const lead = c.trigger && c.trigger.summary ? `${c.trigger.summary}. ` : "";
    return { at: c.created_at, text: `${lead}${c.what_changed}`.trim() };
  }
  const notable = events.filter((e) => e.kind !== "heartbeat" && recent(e.occurred_at));
  if (notable.length) {
    const e = notable[notable.length - 1];
    return { at: e.occurred_at, text: eventText(e) };
  }
  return { at: null, text: INTRO };
}

export { eventText };
