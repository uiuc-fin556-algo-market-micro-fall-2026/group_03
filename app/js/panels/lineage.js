// Lineage panel (phase 5c): what is behind one number. Claims with their quotes, market evidence
// (beta, se, windows, confounded windows excluded, placebo), verifier gates with icon and word.
import { h } from "../dom.js";
import { day, dayTime, effect, interval, statusText, targetLabel } from "../format.js";
import { icon } from "../icons.js";

const GATE_NAMES = {
  point_in_time: "Point-in-time",
  source_check: "Source check",
  operator_flag: "Operator flag",
  rationale_ids: "Rationale ids",
  overconfidence: "Overconfidence",
  placebo: "Placebo",
  honest_null: "Honest null",
  exposure_basis: "Exposure basis",
  reasoning_review: "Reasoning review",
  double_estimate: "Double estimate",
  escalation: "Escalation",
};
const GATE_WORD = { pass: "passed", fail: "failed", flag: "flagged", skipped: "skipped" };
const GATE_ICON = { pass: "check", fail: "cross", flag: "warn", skipped: "minus" };

export function gateList(gates) {
  if (!gates || !gates.length) return h("p", { class: "muted small" }, "No review yet.");
  return h("ul", { class: "gates" }, gates.map((g) =>
    h("li", {},
      h("span", { class: ["gate-mark", g.status], role: "img", "aria-label": GATE_WORD[g.status] }, icon(GATE_ICON[g.status] || "dot")),
      h("span", {}, h("b", {}, GATE_NAMES[g.gate] || g.gate), ` · ${GATE_WORD[g.status] || g.status}`,
        g.reasons && g.reasons.length ? h("span", { class: "muted" }, ` · ${g.reasons.join("; ")}`) : null))));
}

export function evidenceKv(m) {
  const rows = [
    ["Status", m.status.replace(/_/g, " ")],
    ["β per 100 pts", m.beta !== undefined ? `${m.beta.toFixed(3)}${m.se !== undefined ? ` (se ${m.se.toFixed(3)})` : ""}` : null],
    ["Windows", `${m.n_windows} used · ${m.excluded_windows.length} confounded excluded`],
    ["Placebo p", m.placebo_p !== undefined ? `${m.placebo_p.toFixed(2)} (${m.placebo_n} windows)` : null],
    ["Move", `${m.move_pts.toFixed(1)} pts on ${m.venue}`],
    ["Note", m.note || null],
  ].filter(([, v]) => v !== null);
  return h("dl", { class: "kv" }, rows.map(([k, v]) => [h("dt", {}, k), h("dd", {}, v)]));
}

/** The panel for a matrix cell: the cell, then each estimate's lineage. */
export async function cellPanel(cell, outcome, ctx) {
  const head = h("div", {},
    h("div", { class: "caps" }, `${targetLabel(cell.target_id)} · if ${outcome ? outcome.label : cell.outcome_id}`),
    h("div", { class: "headline" },
      cell.status === "estimated"
        ? [h("span", { class: ["big", cell.mean < 0 ? "neg" : "pos"] }, effect(cell.mean)),
          h("span", { class: "num muted small" }, `${Math.round(cell.ci_level * 100)}% ${interval(cell.ci_low, cell.ci_high)}`)]
        : h("span", { class: "null-text" }, statusText(cell.status, cell.held))),
    cell.method ? h("p", { class: "small ink2", style: { marginTop: "6px" } }, methodText(cell)) : null,
    cell.note ? h("p", { class: "small muted" }, cell.note) : null);
  const ids = [...cell.estimate_ids];
  const lineages = await Promise.all(ids.map((id) =>
    ctx.get(`/estimates/${encodeURIComponent(id)}/lineage`, { run: ctx.run.run_id, as_of: ctx.asOf }, { signal: ctx.signal }).catch(() => null)));
  return h("div", { class: "lineage" }, head, lineages.filter(Boolean).map((l) => estimateBlock(l, ctx)));
}

function methodText(cell) {
  if (cell.method === "research_and_market") return "Research prior combined with market evidence (precision-weighted).";
  if (cell.method === "market_led") return "Research found no number; a wide neutral prior combined with market evidence.";
  return "Research estimate (no market evidence combined).";
}

// 7c v2: labelled exposure facts are not sources and are never shown as claims.
const EXPOSURE_LABEL = {
  model_background: "Background knowledge, not sourced",
  entity_record: "From the entity record, not a source",
};

export function exposureBlock(e) {
  const facts = e.exposure_basis || [];
  if (!facts.length) return null;
  return [h("h3", {}, "Exposure facts (not sources)"), facts.map((f) =>
    h("div", { class: "claim-line" },
      h("span", { class: "tag" }, EXPOSURE_LABEL[f.kind] || f.kind), " ", f.text,
      f.entity_id ? h("span", { class: "muted" }, ` — ${f.entity_id}`) : null))];
}

export function estimateBlock(l, ctx) {
  const e = l.estimate;
  const last = l.verifications[l.verifications.length - 1];
  return h("div", { dataset: { estimate: e.id } },
    h("h3", {}, "Supporting claims"),
    l.claims.length
      ? l.claims.map((c) => h("div", { class: ["claim-line", c.status === "rejected" ? "rejected-note" : null] },
        h("span", { class: "tag" }, c.claim.id.replace(/^clm_/, "")), " “", c.claim.quoted_span, "” ",
        h("span", { class: "muted" }, `— ${c.source && c.source.title ? c.source.title : c.claim.source_id}, ${day(c.claim.published_at)}`),
        c.status === "rejected" ? h("div", {}, `Rejected: ${(c.rejected_because || []).join("; ")}`) : null))
      : h("p", { class: "small muted" }, e.status === "no_detectable_effect" ? `No detectable effect: ${e.rationale || "no sourced mechanism"}` : "No claims cited."),
    exposureBlock(e),
    l.market_evidence.length ? [h("h3", {}, "Market evidence"), l.market_evidence.map(evidenceKv)] : null,
    h("h3", {}, "Verifier gates"),
    last ? [gateList(last.gates), h("p", { class: "small muted", style: { marginTop: "6px" } },
      `Review ${last.version} · ${last.outcome}${last.reasons.length ? ` · ${last.reasons.join("; ")}` : ""} · ${dayTime(last.as_of)}`)]
      : h("p", { class: "small muted" }, "Not reviewed (the verifier panel is off for this run)."),
    l.directives.length ? [h("h3", {}, "Why it ran"), l.directives.map((d) =>
      h("p", { class: "small" }, h("b", {}, `${d.kind} ${d.instance_id || ""}`), d.reason ? ` — “${d.reason}”` : ""))] : null,
    h("p", { class: "small muted", style: { marginTop: "10px" } }, `Estimate ${e.id} v${e.version} · by ${e.created_by || "the runtime"}`),
  );
}
