// Compare mode (phase 5c): two ordinary as_of reads and the changelog between them. Pure; no new math:
// the change is the difference of two stored forecast means, shown only when both exist.

const isNum = (x) => typeof x === "number" && Number.isFinite(x);
const byTarget = (list) => Object.fromEntries((list || []).map((f) => [f.target_id, f]));

export function compareRows(thenList, nowList) {
  const then = byTarget(thenList);
  const now = byTarget(nowList);
  const ids = [...new Set([...Object.keys(then), ...Object.keys(now)])].sort();
  return ids.map((id) => {
    const a = then[id] || null;
    const b = now[id] || null;
    const both = a && b && a.status === "estimated" && b.status === "estimated";
    const delta = both && isNum(a.mean) && isNum(b.mean) ? b.mean - a.mean : null;
    let change = "none"; // both null, or no number on either side
    if (delta !== null) change = Math.abs(delta) < 5e-5 ? "same" : delta > 0 ? "up" : "down";
    else if ((a && a.status) !== (b && b.status)) change = "status";
    return { target: id, then: a, now: b, delta, change };
  });
}

/** Why a target changed between the dates: from the material changelog entries in the window. */
export function whyChanged(entries, targetId, day) {
  // only a material change of this target: an entry also lists the minor updates it made
  const mine = (entries || []).filter((e) => (e.changes || []).some((c) => c.target_id === targetId && c.kind === "material"));
  if (!mine.length) return "No material change in this period";
  const latest = mine[mine.length - 1];
  const trigger = (latest.trigger && latest.trigger.summary) || latest.what_changed;
  const n = mine.length;
  return `${n} change${n === 1 ? "" : "s"}; latest ${day(latest.created_at)}: ${trigger}`;
}

/** Odds then -> now per driver, from two /drivers reads. */
export function oddsChange(thenDrivers, nowDrivers) {
  const then = Object.fromEntries((thenDrivers || []).map((d) => [d.driver.contract_id, d]));
  return (nowDrivers || []).map((d) => {
    const a = then[d.driver.contract_id];
    const pa = a ? a.probability_of_record : null;
    const pb = d.probability_of_record;
    const rec = (d.venues || []).find((v) => v.of_record) || {};
    return {
      resolved: rec.resolution || null,
      contract: d.driver.contract_id,
      label: d.outcome_label || d.driver.title,
      then: isNum(pa) ? pa : null,
      now: isNum(pb) ? pb : null,
      delta: isNum(pa) && isNum(pb) ? pb - pa : null,
    };
  });
}
