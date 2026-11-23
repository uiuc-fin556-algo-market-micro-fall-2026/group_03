// Operator actions (phase 5e): the panel's logic. Pure functions, no DOM. The API validates every
// action by code; these only shape the forms and the list of past actions.

const FINAL = new Set(["finished", "stopped", "failed", "lost", "not_controlled"]);
export const MAX_INSTRUCTIONS = 2000;

/** Actions are offered on a run started through the API that hasn't ended. */
export function canAct(status) {
  return Boolean(status && status.controlled && !FINAL.has(status.state));
}

const int = (s) => {
  const t = String(s ?? "").trim().replace(/[,_\s]/g, "");
  return /^\d+$/.test(t) ? Number(t) : null;
};

/** The budget form -> {body, errors}. Empty fields are left as they are; at least one is needed. */
export function budgetBody(fields, limits = {}) {
  const errors = [];
  const body = {};
  for (const [name, label] of [["per_day", "Tokens per day"], ["max_llm_calls_per_day", "LLM calls per day"]]) {
    const raw = String(fields[name] ?? "").trim();
    if (!raw) continue;
    const v = int(raw);
    const lim = limits[name];
    if (v === null || v <= 0) errors.push(`${label}: a whole number above 0`);
    else if (lim && v > lim.max) errors.push(`${label}: at most ${lim.max.toLocaleString("en-US")} (the scenario's limit)`);
    else if (lim && v < lim.min) errors.push(`${label}: at least ${lim.min.toLocaleString("en-US")} (the per-event cap)`);
    else body[name] = v;
  }
  if (!Object.keys(body).length && !errors.length) errors.push("Change at least one value");
  const reason = String(fields.reason ?? "").trim();
  if (!reason) errors.push("Say why (a short reason)");
  return errors.length ? { body: null, errors } : { body: { ...body, reason }, errors: [] };
}

/** The redirect form -> {body, errors}. */
export function redirectBody(fields) {
  const errors = [];
  const instructions = String(fields.instructions ?? "").trim();
  const reason = String(fields.reason ?? "").trim();
  if (!fields.instance_id) errors.push("Choose a role instance");
  if (!instructions) errors.push("Write the new instructions");
  if (instructions.length > MAX_INSTRUCTIONS) errors.push(`Instructions: at most ${MAX_INSTRUCTIONS} characters`);
  if (!reason) errors.push("Say why (a short reason)");
  return errors.length ? { body: null, errors } : { body: { instance_id: fields.instance_id, instructions, reason }, errors: [] };
}

/** The flag form (flag or withdraw) -> {body, errors}. */
export function flagBody(claimId, reason) {
  const r = String(reason ?? "").trim();
  return r ? { body: { claim_id: claimId, reason: r }, errors: [] } : { body: null, errors: ["Say why (a short reason)"] };
}

/** A past action in words: "Budget: 400,000 tokens/day". */
export function actionLabel(a) {
  if (!a) return "";
  if (a.action === "budget") {
    const parts = [];
    if (a.per_day) parts.push(`${a.per_day.toLocaleString("en-US")} tokens/day`);
    if (a.max_llm_calls_per_day) parts.push(`${a.max_llm_calls_per_day.toLocaleString("en-US")} LLM calls/day`);
    return `Budget: ${parts.join(", ")}`;
  }
  if (a.action === "redirect") return `Redirect ${a.instance_id}`;
  if (a.action === "flag_claim") return `Flag ${String(a.claim_id).replace(/^clm_/, "")} as wrong`;
  if (a.action === "withdraw_flag") return `Withdraw the flag on ${String(a.claim_id).replace(/^clm_/, "")}`;
  if (a.action === "resolve_escalation") return `${a.decision === "reject" ? "Reject" : "Accept"} escalation ${shortEscalation(a.escalation_id)}`;
  return String(a.action || "action");
}

/** "esc_ver_est_impact_analyst-4_out_X_tgt_Y_v3_1" -> "impact_analyst-4_out_X_tgt_Y_v3_1". */
export function shortEscalation(id) {
  return String(id ?? "").replace(/^esc_ver_(est_|mev_)?/, "");
}

/** A verdict on an escalation -> {body, errors} (phase 5g). Accept is refused, here as in the
 * API, when a code gate failed in the escalated review. */
export function resolveBody(decision, reason, acceptRefused = []) {
  const errors = [];
  const r = String(reason ?? "").trim();
  if (decision !== "accept" && decision !== "reject") errors.push("Choose accept or reject");
  if (decision === "accept" && acceptRefused.length) {
    errors.push(`Accept is refused: code gate(s) failed (${acceptRefused.join(", ")}); only reject is possible`);
  }
  if (!r) errors.push("Say why (a short reason)");
  return errors.length ? { body: null, errors } : { body: { decision, reason: r }, errors: [] };
}

/** The queue's open items (the rail counts these). */
export function openEscalations(list) {
  return (list || []).filter((e) => !e.status || e.status === "open");
}

/** The run's operator actions, newest first, with their state: queued / applied / rejected. */
export function actionRows(commands) {
  return (commands || [])
    .filter((c) => c.kind === "operator")
    .map((c) => ({
      seq: c.seq,
      label: actionLabel(c.action),
      reason: (c.action && c.action.reason) || "",
      state: c.result || "queued",
      errors: c.errors || [],
      requestedAt: c.created_at,
      appliedAt: c.applied_at || null,
      by: c.source || "user",
    }))
    .reverse();
}

/** True once the action with ``seq`` has a result (the worker applied or rejected it). */
export function settled(status, seq) {
  const c = ((status && status.commands) || []).find((x) => x.seq === seq);
  return Boolean(c && c.result);
}

/** A claim's flag, if it has an active one. */
export function flagOf(flags, claimId) {
  return (flags || []).find((f) => f.claim_id === claimId) || null;
}
