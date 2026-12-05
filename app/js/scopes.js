// Scoped drivers (7c v3): a driver that applies to some targets only. Pure functions, no DOM.
// A target outside a driver's scope has no term for it: "not exposed", never a null or a zero.
import { targetLabel } from "./format.js";

/** The contract an outcome belongs to (its one component). */
export function contractOf(outcome) {
  const keys = Object.keys((outcome && outcome.components) || {});
  return keys.length ? keys[0] : null;
}

/** Outcomes split into those of every-target drivers and those of scoped drivers, order kept. */
export function groupOutcomes(outcomes, scopes) {
  const sc = scopes || {};
  const core = [];
  const scoped = [];
  for (const o of outcomes || []) (contractOf(o) in sc ? scoped : core).push(o);
  return { core, scoped };
}

/** Whether a driver applies to a target: always, unless it is scoped and the target is outside. */
export function applies(contractId, targetId, scopes) {
  const scope = (scopes || {})[contractId];
  return !scope || scope.includes(targetId);
}

/** The targets some scoped driver applies to, in the given order. */
export function exposedTargets(targets, scopes) {
  const any = new Set(Object.values(scopes || {}).flat());
  return (targets || []).filter((t) => any.has(t));
}

/** Hover text for a target a scoped driver leaves out. */
export function notExposedText(contractId, scopes) {
  const scope = (scopes || {})[contractId] || [];
  const names = scope.map(targetLabel).join(", ");
  return scope.length
    ? `Not exposed: ${contractId} applies only to ${names}, so this target has no term for it.`
    : `Not exposed: ${contractId} applies to no target.`;
}

/** "10 drivers · 18 target pairs" for the section header. */
export function scopeSummary(scopes) {
  const ids = Object.keys(scopes || {});
  const pairs = ids.reduce((n, id) => n + scopes[id].length, 0);
  return `${ids.length} driver${ids.length === 1 ? "" : "s"} · ${pairs} target pair${pairs === 1 ? "" : "s"}`;
}
