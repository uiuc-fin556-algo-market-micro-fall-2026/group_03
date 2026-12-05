// "Pick the winners" (session 5d): the screen's logic. Pure functions, no DOM, no math beyond
// formatting: every number comes from GET /scenarios/{id}/what-if (computed by the forecaster).
// A pick is "yes" or "no" per contract; no entry means "at market odds".
import { effect, resolvedLabel, statusText, NO_EFFECT } from "./format.js";

const isNum = (x) => typeof x === "number" && Number.isFinite(x);
export const MARKET = "market";
const VALUES = new Set(["yes", "no"]);

/** "A:yes,B:no" -> {A: "yes", B: "no"}; malformed parts are ignored (the API validates). */
export function parsePicks(raw) {
  const out = {};
  for (const part of String(raw || "").split(",")) {
    const i = part.lastIndexOf(":");
    if (i <= 0) continue;
    const cid = part.slice(0, i).trim();
    const v = part.slice(i + 1).trim();
    if (cid && VALUES.has(v)) out[cid] = v;
  }
  return out;
}

/** {A: "yes"} -> "A:yes", in the drivers' order (else alphabetical), so the URL is stable. */
export function serializePicks(picks, order = []) {
  const ids = Object.keys(picks || {}).filter((k) => VALUES.has(picks[k]));
  const rank = (id) => {
    const i = order.indexOf(id);
    return i < 0 ? order.length : i;
  };
  ids.sort((a, b) => rank(a) - rank(b) || a.localeCompare(b));
  return ids.map((id) => `${id}:${picks[id]}`).join(",");
}

/** A new picks object with one contract set to "yes", "no" or back to market odds. */
export function setPick(picks, contractId, value) {
  const out = { ...(picks || {}) };
  if (value === MARKET || !VALUES.has(value)) delete out[contractId];
  else out[contractId] = value;
  return out;
}

/** The picks a time's published results allow: a pick against a result is dropped.
 * Returns {picks, dropped: [{contractId, resolved}]}. */
export function dropConflicts(picks, drivers) {
  const out = { ...(picks || {}) };
  const dropped = [];
  for (const d of drivers || []) {
    const p = out[d.contract_id];
    if (p && d.resolved && p !== d.resolved) {
      delete out[d.contract_id];
      dropped.push({ contractId: d.contract_id, picked: p, resolved: d.resolved });
    }
  }
  return { picks: out, dropped };
}

export { resolvedLabel };

/** The notice for picks a published result contradicted: "Dropped HOUSE_D: Yes contradicts its
 * result (No)". */
export function droppedText(dropped) {
  const cap = (v) => (v === "yes" ? "Yes" : v === "no" ? "No" : String(v));
  return (dropped || []).length
    ? `Dropped ${dropped.map((x) => `${x.contractId}: ${cap(x.picked)} contradicts its result (${cap(x.resolved)})`).join("; ")}`
    : "";
}

/** What a driver's three-way control shows: the selected value and whether it is locked. */
export function choice(driver) {
  if (driver.resolved) return { value: driver.resolved, locked: true, note: resolvedLabel(driver.resolved) };
  return { value: driver.picked || MARKET, locked: false, note: "" };
}

/** The forecast horizon in words: 1 day -> "by the day after the result". */
export function horizonText(days) {
  if (!isNum(days) || days === 1) return "by the day after the result";
  const n = Number.isInteger(days) ? String(days) : days.toFixed(1);
  return `by ${n} days after the result`;
}

/** How many picks a target's result rests on, in words. Null picks are counted, never hidden. */
export function restsOnText(r) {
  if (!r || !r.picks) return "At market odds";
  const n = r.picks;
  const of = `${r.estimated} of ${n} pick${n === 1 ? "" : "s"}`;
  const extra = [];
  if (r.no_detectable_effect) extra.push(`${r.no_detectable_effect} with no detectable effect`);
  if (r.pending) extra.push(`${r.pending} pending`);
  if (!r.estimated) {
    const none = n === 1 ? "Your pick has no detectable effect here" : `None of your ${n} picks has a detectable effect here`;
    return r.pending ? `${none} · ${r.pending} pending` : none;
  }
  return `Rests on ${of}${extra.length ? ` · ${extra.join(", ")}` : ""}`;
}

/** The change against market odds as {text, kind}: kind "none" (no picks), "null" (the picks
 * have no detectable effect: words, never 0), "status" (one side has no number), or "up"/"down". */
export function changeView(t) {
  const picks = (t && t.rests_on && t.rests_on.picks) || 0;
  if (!picks) return { text: "", kind: "none" };
  if (isNum(t.change)) {
    const kind = Math.abs(t.change) < 5e-5 ? "same" : t.change > 0 ? "up" : "down";
    return { text: effect(t.change), kind };
  }
  const a = t.picked && t.picked.status;
  const b = t.market && t.market.status;
  if (a === "estimated" && b === "estimated") return { text: NO_EFFECT, kind: "null" };
  if (a !== b) return { text: `${statusText(b) || "—"} → ${statusText(a) || effect(t.picked.mean)}`, kind: "status" };
  return { text: NO_EFFECT, kind: "null" };
}

/** The scenario's own words for a driver's outcomes, or null when it gave none (the no label
 * is then the default "not: …"). */
export function outcomeWords(driver) {
  const yes = driver && driver.label;
  const no = driver && driver.no_label;
  if (!yes || !no || /^not: /.test(no)) return null;
  return { yes, no };
}

/** Short button words for a driver's two outcomes: the scenario's words without the trailing
 * words both share, keeping at least two words a side ("D wins TX governor" / "R wins TX
 * governor" -> "D wins" / "R wins"); a side still longer than ``max`` falls back to Yes / No. */
export function buttonWords(driver, max = 16) {
  const w = outcomeWords(driver);
  if (!w) return { yes: "Yes", no: "No" };
  const a = w.yes.split(" ");
  const b = w.no.split(" ");
  while (a.length > 2 && b.length > 2 && a[a.length - 1] === b[b.length - 1]) {
    a.pop();
    b.pop();
  }
  const yes = a.join(" ");
  const no = b.join(" ");
  return { yes: yes.length <= max ? yes : "Yes", no: no.length <= max ? no : "No" };
}

/** The detail rows for one target: each pick with its cell and its share of the change. */
export function pickRows(t, drivers) {
  const byId = Object.fromEntries((drivers || []).map((d, i) => [d.contract_id, { ...d, index: i }]));
  return ((t && t.picks) || []).map((e) => {
    const d = byId[e.contract_id] || { title: e.contract_id, index: 0 };
    const est = e.cell_status === "estimated" && isNum(e.cell_mean);
    const words = outcomeWords(d);
    return {
      contractId: e.contract_id,
      title: words ? e.contract_id : d.label || d.title, // with the scenario's words, they name the pick
      index: d.index,
      picked: words ? words[e.picked] : e.picked === "yes" ? "Yes" : "No",
      cell: est ? effect(e.cell_mean) : statusText(e.cell_status),
      cellNull: !est,
      shift: isNum(e.shift) ? effect(e.shift) : "",
      shiftSign: isNum(e.shift) ? (e.shift < 0 ? "neg" : "pos") : "",
    };
  });
}

/** 7c v3: the picks that do not apply to a target (scoped drivers outside their scope), in
 * words, or "" when every pick applies. */
export function notExposedText(t) {
  const ids = (t && t.not_exposed) || [];
  if (!ids.length) return "";
  return `not exposed to ${ids.join(", ")}`;
}

/** Drivers split into every-target ones and scoped ones (7c v3), order and index kept. */
export function splitDrivers(drivers) {
  const all = (drivers || []).map((d, index) => ({ d, index }));
  return { core: all.filter((x) => !x.d.scope), scoped: all.filter((x) => x.d.scope) };
}

/** The drivers left at market odds, for the "others at their market odds" line. */
export function unpicked(drivers) {
  return (drivers || []).filter((d) => !d.picked && !d.resolved);
}
