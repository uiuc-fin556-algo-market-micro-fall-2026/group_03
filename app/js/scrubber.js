// Time scrubber logic (phase 5c): the mapping between a run's time window and a position on the
// track, its ticks, snapping and playback steps. Pure functions, no DOM.

const ms = (t) => (t instanceof Date ? t.getTime() : new Date(t).getTime());

/** A linear map between [start, end] (times) and [0, 1] (fraction of the track). */
export function timeScale(start, end) {
  const a = ms(start);
  const b = ms(end);
  if (!(b > a)) throw new Error("end must be after start");
  const clamp = (t) => Math.min(Math.max(t, a), b);
  return {
    start: a,
    end: b,
    toFrac: (t) => (clamp(ms(t)) - a) / (b - a),
    fromFrac: (f) => new Date(a + Math.min(Math.max(f, 0), 1) * (b - a)),
    clamp: (t) => new Date(clamp(ms(t))),
  };
}

/** Round a time down to the run's step (the replay clock only stops on steps). */
export function floorToStep(t, start, stepMs) {
  const a = ms(start);
  const n = Math.floor((ms(t) - a) / stepMs);
  return new Date(a + Math.max(n, 0) * stepMs);
}

/** The run's clock step in ms, from the run summary's ``step_seconds``; 1 hour when absent. */
export function stepMsOf(run) {
  const s = Number(run && run.step_seconds);
  return Number.isFinite(s) && s > 0 ? s * 1000 : 3_600_000;
}

/** One label per publish time of the run's results (the resolution ticks), for the scrubber;
 * ``edge`` keeps a label near either end inside the track. */
export function resolutionLabels(ticks, scale = null) {
  const seen = new Set();
  const out = [];
  for (const k of ticks || []) {
    if (k.kind !== "resolution" || seen.has(ms(k.at))) continue;
    seen.add(ms(k.at));
    const f = scale ? scale.toFrac(k.at) : 0.5;
    out.push({ at: k.at, contracts: [k.contract], edge: f < 0.12 ? "left" : f > 0.88 ? "right" : null });
  }
  for (const k of ticks || []) {
    const r = out.find((x) => ms(x.at) === ms(k.at));
    if (k.kind === "resolution" && r && !r.contracts.includes(k.contract)) r.contracts.push(k.contract);
  }
  return out;
}

const LABEL_GAP = 0.3; // share of the track a scrubber label may need

/** What the scrubber may show about the run's results at ``asOf`` (phase 5f, no look-ahead):
 * ``published``: one mark per publish time at or before ``asOf`` (as resolutionLabels);
 * ``scheduled``: for each contract whose result is not published by ``asOf``, its scheduled
 * resolve time only (from ``scheduled`` [{contract, at}]), one mark per time. Pure. */
export function resultMarks(ticks, scheduled, asOf, scale = null) {
  const t = ms(asOf);
  const known = (ticks || []).filter((k) => k.kind === "resolution" && ms(k.at) <= t);
  const done = new Set(known.map((k) => k.contract));
  const byTime = new Map();
  for (const s of scheduled || []) {
    if (!s || !s.at || done.has(s.contract)) continue;
    if (scale && (ms(s.at) < scale.start || ms(s.at) > scale.end)) continue; // outside the run
    const key = ms(s.at);
    if (!byTime.has(key)) byTime.set(key, { at: s.at, contracts: [] });
    byTime.get(key).contracts.push(s.contract);
  }
  const edge = (at) => {
    const f = scale ? scale.toFrac(at) : 0.5;
    return f < 0.12 ? "left" : f > 0.88 ? "right" : null;
  };
  const published = resolutionLabels(known, scale);
  // a scheduled mark keeps its tick, but its text only where it can't overlap another label
  const taken = published.map((p) => (scale ? scale.toFrac(p.at) : 0.5));
  const pending = [...byTime.values()].sort((a, b) => ms(a.at) - ms(b.at)).map((x) => {
    const f = scale ? scale.toFrac(x.at) : 0.5;
    const label = !scale || taken.every((g) => Math.abs(g - f) > LABEL_GAP);
    if (label) taken.push(f);
    return { ...x, edge: edge(x.at), label };
  });
  return { published, scheduled: pending };
}

/** The nearest tick within ``toleranceMs`` of ``t``, else ``t`` itself. */
export function snap(t, ticks, toleranceMs) {
  let best = null;
  for (const k of ticks) {
    const d = Math.abs(ms(k.at) - ms(t));
    if (d <= toleranceMs && (best === null || d < best.d)) best = { d, at: ms(k.at) };
  }
  return new Date(best ? best.at : ms(t));
}

/** Ticks from driver markers (market moves, resolutions), sorted and de-duplicated by time+kind. */
export function ticksFrom(drivers) {
  const seen = new Set();
  const out = [];
  for (const d of drivers || []) {
    for (const m of d.markers || []) {
      const key = `${m.at}|${m.kind}`;
      if (seen.has(key)) continue;
      seen.add(key);
      out.push({ at: m.at, kind: m.kind, contract: d.driver.contract_id, eventId: m.event_id });
    }
  }
  return out.sort((x, y) => ms(x.at) - ms(y.at));
}

/** The tick strictly before / after ``t`` (for the ‹ › buttons), or null. */
export function prevTick(t, ticks) {
  let found = null;
  for (const k of ticks) if (ms(k.at) < ms(t)) found = k;
  return found;
}

export function nextTick(t, ticks) {
  for (const k of ticks) if (ms(k.at) > ms(t)) return k;
  return null;
}

/** First instant of each month inside [start, end], for the axis labels. */
export function monthStarts(start, end) {
  const a = new Date(ms(start));
  const b = ms(end);
  const out = [];
  let d = new Date(Date.UTC(a.getUTCFullYear(), a.getUTCMonth(), 1));
  if (d.getTime() < a.getTime()) d = new Date(Date.UTC(a.getUTCFullYear(), a.getUTCMonth() + 1, 1));
  while (d.getTime() <= b) {
    out.push(d);
    d = new Date(Date.UTC(d.getUTCFullYear(), d.getUTCMonth() + 1, 1));
  }
  return out;
}

const HOUR = 3_600_000;
const HOUR_STEPS = [1, 2, 3, 6, 12];

/** Every ``every`` hours on the UTC clock (00:00, 06:00, ...) inside [start, end]. */
function hourMarks(start, end, every) {
  const step = every * HOUR;
  const out = [];
  for (let t = Math.ceil(ms(start) / step) * step; t <= ms(end); t += step) out.push(new Date(t));
  return out;
}

/** Axis labels for a run window: months for a season, days for weeks, and hours for a run shorter
 * than 3 days (at most ``maxHours`` labels, on round hours). */
export function axisLabels(start, end, { maxHours = 8 } = {}) {
  const span = ms(end) - ms(start);
  const DAY = 86_400_000;
  if (span > 45 * DAY) return { unit: "month", at: monthStarts(start, end) };
  if (span < 3 * DAY) {
    const every = HOUR_STEPS.find((k) => span / (k * HOUR) <= maxHours) || 24;
    return { unit: "hour", at: hourMarks(start, end, every) };
  }
  const out = [];
  const a = new Date(ms(start));
  let d = new Date(Date.UTC(a.getUTCFullYear(), a.getUTCMonth(), a.getUTCDate()));
  if (d.getTime() < a.getTime()) d = new Date(d.getTime() + DAY);
  const every = span > 14 * DAY ? 7 : 1;
  while (d.getTime() <= ms(end)) {
    out.push(d);
    d = new Date(d.getTime() + every * DAY);
  }
  return { unit: "day", at: out };
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** The text of one axis label: "Jun"; "Nov 4"; "06:00", or "Nov 4" at midnight on an hour axis. */
export function labelText(d, unit) {
  const t = new Date(ms(d));
  const dayText = `${MONTHS[t.getUTCMonth()]} ${t.getUTCDate()}`;
  if (unit === "month") return MONTHS[t.getUTCMonth()];
  if (unit === "hour" && (t.getUTCHours() || t.getUTCMinutes())) {
    return `${String(t.getUTCHours()).padStart(2, "0")}:${String(t.getUTCMinutes()).padStart(2, "0")}`;
  }
  return dayText;
}

/** The times a playback visits from ``from`` to ``to`` (inclusive), every ``stepMs``. */
export function playbackTimes(from, to, stepMs) {
  const out = [];
  for (let t = ms(from); t <= ms(to); t += stepMs) out.push(new Date(t));
  if (!out.length || out[out.length - 1].getTime() !== ms(to)) out.push(new Date(ms(to)));
  return out;
}

/** True when ``t`` is after the scrubber time: drawn grey as "not yet known". */
export function isFuture(t, asOf) {
  return ms(t) > ms(asOf);
}
