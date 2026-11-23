// Number and text formatting (phase 5c). Pure functions, no DOM.
// Rule: a value that does not exist is shown as words, never as 0 ("null is a result").

export const NO_EFFECT = "No detectable effect";
export const PENDING = "Pending research";
export const MINUS = "−"; // typographic minus, as in the mockup's numbers

const HELD = {
  awaiting_review: "Awaiting review",
  escalated: "Escalated for review",
  in_review: "In review",
  rejected: "Rejected in review", // phase 5g: a person rejected the version
};

const isNum = (x) => typeof x === "number" && Number.isFinite(x);

/** A signed effect from a return fraction: 0.005 -> "+0.5%", -0.018 -> "−1.8%". */
export function effect(x, digits = 1) {
  if (!isNum(x)) return "";
  const v = x * 100;
  const s = Math.abs(v).toFixed(digits);
  if (Number(s) === 0) return `±${s}%`;
  return `${v > 0 ? "+" : MINUS}${s}%`;
}

/** A probability 0..1 as whole percent: 0.613 -> "61%". */
export function prob(p) {
  if (!isNum(p)) return "";
  return `${Math.round(p * 100)}%`;
}

/** A probability as its bare number (the big digits on a driver card): 0.613 -> "61". */
export function probDigits(p) {
  return isNum(p) ? String(Math.round(p * 100)) : "";
}

/** A change in probability points with its direction: 0.17 -> {text: "17.0 pts", dir: "down"|"up"|"flat"}. */
export function points(delta, digits = 1) {
  if (!isNum(delta)) return null;
  const pts = delta * 100;
  const text = `${Math.abs(pts).toFixed(digits)} pts`;
  const dir = Number(Math.abs(pts).toFixed(digits)) === 0 ? "flat" : pts > 0 ? "up" : "down";
  return { text, dir, arrow: dir === "up" ? "▲" : dir === "down" ? "▼" : "" };
}

/** A signed change in points: +0.134 -> "+13.4 pts". */
export function signedPoints(delta, digits = 1) {
  if (!isNum(delta)) return "";
  const pts = delta * 100;
  const s = Math.abs(pts).toFixed(digits);
  if (Number(s) === 0) return `±${s} pts`;
  return `${pts > 0 ? "+" : MINUS}${s} pts`;
}

/** An interval: "−4.9% to +4.0%". */
export function interval(lo, hi, digits = 1) {
  if (!isNum(lo) || !isNum(hi)) return "";
  return `${effect(lo, digits)} to ${effect(hi, digits)}`;
}

/** A contract's published result as its headline: "Resolved: Yes" / "Resolved: No" (never "0%"). */
export function resolvedLabel(resolution) {
  if (resolution === "yes") return "Resolved: Yes";
  if (resolution === "no") return "Resolved: No";
  return "";
}

/** The words for a forecast or cell that has no number. */
export function statusText(status, held) {
  if (status === "no_detectable_effect") return NO_EFFECT;
  if (status === "pending") {
    const states = held ? Object.values(held) : [];
    for (const k of ["escalated", "rejected", "awaiting_review", "in_review"]) {
      if (states.includes(k)) return HELD[k];
    }
    return PENDING;
  }
  return "";
}

/** What a forecast or cell shows: its effect when estimated, else its words. Never "0". */
export function effectOrStatus(item, digits = 1) {
  if (item && item.status === "estimated" && isNum(item.mean)) return effect(item.mean, digits);
  return statusText(item ? item.status : "pending", item ? item.held_estimates || item.held : null);
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const pad = (n) => String(n).padStart(2, "0");

export function toDate(t) {
  return t instanceof Date ? t : new Date(t);
}

/** "Oct 15" (UTC). */
export function day(t) {
  const d = toDate(t);
  return `${MONTHS[d.getUTCMonth()]} ${d.getUTCDate()}`;
}

/** "Oct 15 00:00 UTC". */
export function dayTime(t, zone = true) {
  const d = toDate(t);
  return `${day(d)} ${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())}${zone ? " UTC" : ""}`;
}

/** "Jun" for a month axis. */
export function month(t) {
  return MONTHS[toDate(t).getUTCMonth()];
}

/** An ISO time the API accepts: "2026-10-15T00:00:00Z" (seconds, UTC, zone always). */
export function isoZ(t) {
  return toDate(t).toISOString().replace(/\.\d{3}Z$/, "Z");
}

/** "1.4k tok". */
export function tokens(n) {
  if (!isNum(n)) return "";
  return n >= 1000 ? `${(n / 1000).toFixed(1)}k tok` : `${n} tok`;
}

/** A target's short label: "tgt_SYN_ENRG" -> "SYN_ENRG". */
export function targetLabel(id) {
  return typeof id === "string" ? id.replace(/^tgt_/, "") : "";
}

/** The chips at the bottom of a claim card (phase 5e), from the cells whose estimates cite it:
 * one per driver outcome (with its colour index among ``driverIds`` and a cell to open in the
 * matrix) and one per target (to open its evidence graph). Pure. */
export function claimChips(cells, driverIds = []) {
  const drivers = new Map();
  const targets = new Map();
  for (const c of cells || []) {
    if (c.contract_id) {
      const key = `${c.contract_id}|${c.outcome || ""}`;
      if (!drivers.has(key)) {
        const i = driverIds.indexOf(c.contract_id);
        drivers.set(key, {
          contract: c.contract_id,
          outcome: c.outcome === "yes" ? "Yes" : c.outcome === "no" ? "No" : "",
          index: i < 0 ? 0 : i,
          cell: `${c.outcome_id}|${c.target_id}`,
        });
      }
    }
    if (!targets.has(c.target_id)) targets.set(c.target_id, { target: c.target_id, label: targetLabel(c.target_id) });
  }
  return { drivers: [...drivers.values()], targets: [...targets.values()] };
}

/** How many events the AI reasoning timeline shows (one card each, phase 5e). */
export function eventCount(steps) {
  return (steps || []).reduce((n, s) => n + ((s && s.events) || []).length, 0);
}

/** How many cards the AI reasoning timeline shows: its events plus the opening research pass
 * (phase 5g: a run whose only activity is that pass counted 0). The rail shows this number. */
export function timelineCount(steps) {
  return eventCount(steps) + (steps || []).filter((s) => s && s.opening_pass).length;
}

/** Code-written text with "a -> b": a real arrow that never breaks from its numbers. */
export function arrows(text) {
  return String(text ?? "").replace(/ -> /g, "\u00a0→\u00a0");
}

/** Initials of a name for an avatar: "Sen. Maya Okonkwo-Lind" -> "MO". */
export function initials(name) {
  const words = String(name || "")
    .replace(/^(Sen|Rep|Gov|Dr|Mr|Ms|Mrs)\.\s+/i, "")
    .split(/[\s-]+/)
    .filter((w) => /^[A-Za-z]/.test(w));
  if (!words.length) return "?";
  return (words[0][0] + (words.length > 1 ? words[1][0] : "")).toUpperCase();
}
