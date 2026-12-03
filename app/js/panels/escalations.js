// The escalation queue (phase 5g) on the AI reasoning screen: each item's cell, the reviewers'
// reasons gate by gate, and on a live run started here a reason field with Accept / Reject. The
// API validates every verdict by code (accept is refused when a code gate failed); the worker
// applies it at the replay clock and records it as a user edit. Other runs show the queue only.
import { h, mount } from "../dom.js";
import { dayTime } from "../format.js";
import { canAct, openEscalations, resolveBody, shortEscalation } from "../operator.js";
import { submit } from "./operator.js";

const STATUS_PILL = { open: "warn", accepted: "good", rejected: "bad", superseded: "info" };
const GATE_NAMES = {
  reasoning_review: "Reasoning review",
  double_estimate: "Double estimate",
  rationale_ids: "Rationale ids",
  source_check: "Source check",
  point_in_time: "Point in time",
  overconfidence: "Overconfidence",
  placebo: "Placebo",
  honest_null: "Honest null",
  exposure_basis: "Exposure basis",
  operator_flag: "Operator flag",
  escalation: "Why escalated",
};

function cellText(e) {
  if (!e.subject_id) return null;
  const cell = e.outcome_id && e.target_id ? `${e.outcome_id} → ${e.target_id}` : e.subject_id;
  return `${cell} · version ${e.subject_version}${e.proposed_by ? ` by ${e.proposed_by}` : ""}`;
}

function reasons(e) {
  if (!(e.gates || []).length) return h("p", { class: "small" }, e.reason);
  return h("ul", { class: "steps esc-gates" }, e.gates.map((g) =>
    h("li", { dataset: { gate: g.gate } },
      h("span", { class: "who" }, GATE_NAMES[g.gate] || g.gate),
      h("span", { class: "ink2" }, (g.reasons || []).join("; ") || g.status),
      h("span", { class: "cost" }, `${g.kind} · ${g.status}`))));
}

function resolveForm(ctx, e) {
  const reason = h("input", { type: "text", name: "reason", maxlength: "500", placeholder: "why", autocomplete: "off", "aria-label": "Reason" });
  const msg = h("div", { class: "form-msg", "aria-live": "polite" });
  const refused = e.accept_refused || [];
  const send = (decision) => {
    const { body, errors } = resolveBody(decision, reason.value, refused);
    if (errors.length) return mount(msg, h("span", { class: "form-error", role: "alert" }, errors.join(". ")));
    submit(ctx, `escalations/${encodeURIComponent(e.id)}/resolve`, body, msg);
  };
  return h("form", { class: "op-form esc-form", onsubmit: (ev) => ev.preventDefault() },
    reason,
    h("div", { class: "op-actions" },
      h("button", {
        class: "btn primary", type: "button", disabled: refused.length > 0, onclick: () => send("accept"),
        title: refused.length ? `Refused: code gate(s) failed (${refused.join(", ")})` : null,
      }, "Accept"),
      h("button", { class: "btn", type: "button", onclick: () => send("reject") }, "Reject"),
      msg),
    refused.length ? h("p", { class: "small muted" }, `Only reject is possible: code gate(s) failed (${refused.join(", ")}).`) : null);
}

function item(ctx, e, live) {
  const v = e.verdict;
  const status = e.status || "open";
  return h("article", { class: "esc-item", dataset: { escalation: e.id, status } },
    h("div", { class: "esc-head" },
      h("b", {}, dayTime(e.created_at)),
      h("span", { class: ["pill", STATUS_PILL[status]] }, status),
      h("span", { class: "small muted" }, shortEscalation(e.id))),
    cellText(e) ? h("p", { class: "small" }, cellText(e)) : null,
    reasons(e),
    v ? h("p", { class: "small", dataset: { verdict: v.decision } },
      h("b", {}, v.decision === "accept" ? "Accepted" : "Rejected"), ` by ${v.by} at ${dayTime(v.at)}: ${v.reason}`) : null,
    status === "superseded" ? h("p", { class: "small muted" }, "A newer version was written since; nothing left to decide.") : null,
    status === "open" && live ? resolveForm(ctx, e) : null);
}

/** The queue card, or null when the run has no escalation at this time. */
export function escalationQueue(ctx, list) {
  if (!(list || []).length) return null;
  const live = canAct(ctx.status);
  const open = openEscalations(list).length;
  return h("section", { class: "card esc-queue", style: { marginBottom: "16px" } },
    h("div", { class: "card-head" }, h("h2", {}, "Escalation queue"),
      h("span", { class: ["pill", open ? "warn" : "good"] }, `${open} open`)),
    live ? null : h("p", { class: "small muted", dataset: { readonly: "1" } },
      "Read-only: accept and reject are offered on runs started here while they are running or paused (the replay worker applies them)."),
    list.map((e) => item(ctx, e, live)));
}
