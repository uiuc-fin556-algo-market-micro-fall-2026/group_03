// Operator actions (phase 5e): the budget and redirect forms and the list of past actions (on the
// AI reasoning screen), and the flag / withdraw form of a claim card (on the Evidence screen). The
// API validates every action by code; the worker applies it at the replay clock it has reached.
import { ApiError } from "../api.js";
import { h, mount } from "../dom.js";
import { dayTime } from "../format.js";
import {
  MAX_INSTRUCTIONS,
  actionRows,
  budgetBody,
  canAct,
  flagBody,
  redirectBody,
  settled,
} from "../operator.js";

const STATE_PILL = { applied: "good", rejected: "bad", queued: "info" };

/** POST an action; wait (up to ~15 s) for the worker to apply or reject it; then refresh. */
export async function submit(ctx, path, body, msg) {
  mount(msg, h("span", { class: "muted" }, "Sending…"));
  let st;
  try {
    st = await ctx.send("POST", `/runs/${ctx.run.run_id}/${path}`, body);
  } catch (e) {
    mount(msg, h("span", { class: "form-error", role: "alert" }, e instanceof ApiError ? e.detail : e.message));
    return false;
  }
  const seq = st.commands[st.commands.length - 1].seq;
  mount(msg, h("span", { class: "muted" }, "Queued; the worker applies it at the replay clock…"));
  for (let i = 0; i < 60 && !settled(st, seq); i++) {
    await new Promise((r) => setTimeout(r, 250));
    st = await ctx.get(`/runs/${ctx.run.run_id}`).catch(() => st);
  }
  if (ctx.refresh) await ctx.refresh();
  return true;
}

function field(label, input, hint) {
  return h("label", { class: "field" }, h("span", { class: "caps" }, label), input, hint ? h("span", { class: "small muted" }, hint) : null);
}

function budgetForm(ctx, op) {
  const lim = op.limits || {};
  const perDay = h("input", { type: "text", inputmode: "numeric", name: "per_day", value: String(op.per_day ?? ""), autocomplete: "off" });
  const calls = h("input", { type: "text", inputmode: "numeric", name: "max_llm_calls_per_day", value: String(op.max_llm_calls_per_day ?? ""), autocomplete: "off" });
  const reason = h("input", { type: "text", name: "reason", maxlength: "500", placeholder: "why", autocomplete: "off" });
  const msg = h("div", { class: "form-msg", "aria-live": "polite" });
  const range = (k, unit) => (lim[k] ? `${lim[k].min.toLocaleString("en-US")}–${lim[k].max.toLocaleString("en-US")} ${unit}` : "");
  return h("form", {
    class: "op-form", dataset: { form: "budget" },
    onsubmit: (e) => {
      e.preventDefault();
      const fields = { reason: reason.value };
      if (perDay.value.trim() !== String(op.per_day)) fields.per_day = perDay.value;
      if (calls.value.trim() !== String(op.max_llm_calls_per_day)) fields.max_llm_calls_per_day = calls.value;
      const { body, errors } = budgetBody(fields, lim);
      if (errors.length) return mount(msg, h("span", { class: "form-error", role: "alert" }, errors.join(". ")));
      submit(ctx, "budget", body, msg);
    },
  },
    h("h3", {}, "Per-day budget"),
    h("div", { class: "op-row" },
      field("Tokens per day", perDay, range("per_day", "tokens")),
      field("LLM calls per day", calls, range("max_llm_calls_per_day", "calls"))),
    field("Reason", reason),
    h("div", { class: "op-actions" }, h("button", { class: "btn primary", type: "submit" }, "Change budget"), msg));
}

function redirectForm(ctx, op) {
  const select = h("select", { name: "instance_id" },
    h("option", { value: "" }, "Choose a role instance"),
    (op.instances || []).map((i) => h("option", { value: i.instance_id }, `${i.instance_id} (${i.role.replace(/_/g, " ")})`)));
  const text = h("textarea", { name: "instructions", rows: "3", maxlength: String(MAX_INSTRUCTIONS), placeholder: "New instructions for its next run" });
  const reason = h("input", { type: "text", name: "reason", maxlength: "500", placeholder: "why", autocomplete: "off" });
  const msg = h("div", { class: "form-msg", "aria-live": "polite" });
  return h("form", {
    class: "op-form", dataset: { form: "redirect" },
    onsubmit: (e) => {
      e.preventDefault();
      const { body, errors } = redirectBody({ instance_id: select.value, instructions: text.value, reason: reason.value });
      if (errors.length) return mount(msg, h("span", { class: "form-error", role: "alert" }, errors.join(". ")));
      submit(ctx, "redirect", body, msg);
    },
  },
    h("h3", {}, "Redirect a role"),
    field("Role instance", select),
    field("Instructions", text),
    field("Reason", reason),
    h("div", { class: "op-actions" }, h("button", { class: "btn primary", type: "submit", disabled: !(op.instances || []).length }, "Redirect"), msg));
}

function pastActions(status) {
  const rows = actionRows(status && status.commands);
  if (!rows.length) return h("p", { class: "muted small" }, "No operator actions yet.");
  return h("ul", { class: "op-list" }, rows.map((r) => h("li", { dataset: { seq: String(r.seq), state: r.state } },
    h("span", { class: ["pill", STATE_PILL[r.state]] }, r.state),
    h("span", {}, h("b", {}, r.label), r.reason ? h("span", { class: "muted" }, ` · ${r.reason}`) : null,
      r.errors.length ? h("span", { class: "rejected-note" }, ` · ${r.errors.join("; ")}`) : null),
    h("span", { class: "small muted num" }, `${r.by} · asked ${dayTime(r.requestedAt)}${r.appliedAt ? ` · applied at ${dayTime(r.appliedAt)}` : ""}`))));
}

/** The operator card on the AI reasoning screen, or null for a run that takes no actions. */
export async function operatorCard(ctx) {
  const st = ctx.status;
  const hasActions = actionRows(st && st.commands).length > 0;
  if (!canAct(st) && !hasActions) return null;
  let op = null;
  if (canAct(st)) op = await ctx.get(`/runs/${ctx.run.run_id}/operator`, {}, { signal: ctx.signal }).catch(() => null);
  return h("section", { class: "card operator-card", style: { marginBottom: "16px" } },
    h("div", { class: "card-head" }, h("h2", {}, "Operator"),
      h("span", { class: "small muted" }, op && op.accepting ? "Applied by the replay worker at the replay clock; recorded as user edits." : "This run takes no more actions.")),
    op && op.accepting ? h("div", { class: "grid cols-2" }, budgetForm(ctx, op), redirectForm(ctx, op)) : null,
    h("h3", {}, "Your actions"),
    pastActions(st));
}

/** The flag (or withdraw) control at the bottom of a claim card on a live run. */
export function flagControl(ctx, claimId, flag) {
  const box = h("div", { class: "flag-box" });
  const closed = () => mount(box,
    flag ? h("span", { class: "pill warn" }, `Flagged by you: ${flag.reason}`) : null,
    h("button", { class: "btn small-btn", type: "button", onclick: open }, flag ? "Withdraw flag" : "Flag as wrong"));
  function open() {
    const reason = h("input", { type: "text", maxlength: "500", placeholder: flag ? "why withdraw" : "why is it wrong?", "aria-label": "Reason" });
    const msg = h("div", { class: "form-msg", "aria-live": "polite" });
    mount(box, h("form", {
      class: "flag-form",
      onsubmit: (e) => {
        e.preventDefault();
        const { body, errors } = flagBody(claimId, reason.value);
        if (errors.length) return mount(msg, h("span", { class: "form-error", role: "alert" }, errors.join(". ")));
        submit(ctx, flag ? "flags/withdraw" : "flags", body, msg);
      },
    }, reason,
    h("button", { class: "btn primary small-btn", type: "submit" }, flag ? "Withdraw" : "Flag"),
    h("button", { class: "btn small-btn", type: "button", onclick: closed }, "Cancel"), msg));
    reason.focus();
  }
  closed();
  return box;
}
