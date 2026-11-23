// node --test: app/js/operator.js (operator panel logic)
import assert from "node:assert/strict";
import { test } from "node:test";
import * as o from "../../app/js/operator.js";

const LIMITS = { per_day: { min: 50000, max: 1000000 }, max_llm_calls_per_day: { min: 20, max: 300 } };

test("actions are offered only on live runs started through the API", () => {
  assert.equal(o.canAct({ controlled: true, state: "paused" }), true);
  assert.equal(o.canAct({ controlled: true, state: "running" }), true);
  assert.equal(o.canAct({ controlled: true, state: "finished" }), false);
  assert.equal(o.canAct({ controlled: false, state: "not_controlled" }), false);
  assert.equal(o.canAct(null), false);
});

test("the budget form: within the limits, at least one value, a reason", () => {
  assert.deepEqual(o.budgetBody({ per_day: "400,000", reason: " slow down " }, LIMITS),
    { body: { per_day: 400000, reason: "slow down" }, errors: [] });
  assert.deepEqual(o.budgetBody({ max_llm_calls_per_day: "120", per_day: "", reason: "r" }, LIMITS).body,
    { max_llm_calls_per_day: 120, reason: "r" });
  assert.match(o.budgetBody({ per_day: "2000000", reason: "r" }, LIMITS).errors[0], /at most 1,000,000/);
  assert.match(o.budgetBody({ per_day: "10", reason: "r" }, LIMITS).errors[0], /per-event cap/);
  assert.match(o.budgetBody({ per_day: "1.5", reason: "r" }, LIMITS).errors[0], /whole number/);
  assert.deepEqual(o.budgetBody({ reason: "r" }, LIMITS).errors, ["Change at least one value"]);
  assert.deepEqual(o.budgetBody({ per_day: "400000" }, LIMITS).errors, ["Say why (a short reason)"]);
});

test("the redirect and flag forms", () => {
  assert.deepEqual(o.redirectBody({ instance_id: "planner#1", instructions: " focus ", reason: "r" }).body,
    { instance_id: "planner#1", instructions: "focus", reason: "r" });
  assert.equal(o.redirectBody({ instance_id: "", instructions: "x", reason: "r" }).errors[0], "Choose a role instance");
  assert.match(o.redirectBody({ instance_id: "a#1", instructions: "x".repeat(2001), reason: "r" }).errors[0], /2000/);
  assert.deepEqual(o.flagBody("clm_a", " misread "), { body: { claim_id: "clm_a", reason: "misread" }, errors: [] });
  assert.equal(o.flagBody("clm_a", "").body, null);
});

test("past actions, newest first, queued until the worker answers", () => {
  const rows = o.actionRows([
    { seq: 1, kind: "pause", source: "user", created_at: "t1" },
    { seq: 2, kind: "operator", source: "user", created_at: "t2", action: { action: "budget", per_day: 400000, reason: "r" }, result: "applied", applied_at: "c2" },
    { seq: 3, kind: "operator", source: "user", created_at: "t3", action: { action: "flag_claim", claim_id: "clm_x_1", reason: "bad" }, result: "rejected", errors: ["clm_x_1 is already flagged"] },
    { seq: 4, kind: "operator", source: "user", created_at: "t4", action: { action: "redirect", instance_id: "planner#1", instructions: "x", reason: "r" } },
  ]);
  assert.deepEqual(rows.map((r) => [r.seq, r.label, r.state]), [
    [4, "Redirect planner#1", "queued"],
    [3, "Flag x_1 as wrong", "rejected"],
    [2, "Budget: 400,000 tokens/day", "applied"],
  ]);
  assert.deepEqual(rows[1].errors, ["clm_x_1 is already flagged"]);
  assert.equal(rows[2].appliedAt, "c2");
  assert.equal(o.settled({ commands: [{ seq: 2, result: "applied" }] }, 2), true);
  assert.equal(o.settled({ commands: [{ seq: 4 }] }, 4), false);
  assert.equal(o.actionLabel({ action: "withdraw_flag", claim_id: "clm_y" }), "Withdraw the flag on y");
});

test("a claim's active flag", () => {
  const flags = [{ claim_id: "clm_a", reason: "misread" }];
  assert.equal(o.flagOf(flags, "clm_a").reason, "misread");
  assert.equal(o.flagOf(flags, "clm_b"), null);
});

test("a verdict needs a reason, and accept is refused after a failed code gate (phase 5g)", () => {
  assert.deepEqual(o.resolveBody("reject", " no source "), { body: { decision: "reject", reason: "no source" }, errors: [] });
  assert.deepEqual(o.resolveBody("accept", "fine").body, { decision: "accept", reason: "fine" });
  assert.match(o.resolveBody("accept", "fine", ["rationale_ids"]).errors[0], /only reject is possible/);
  assert.equal(o.resolveBody("reject", "fine", ["rationale_ids"]).errors.length, 0);
  assert.match(o.resolveBody("reject", "  ").errors[0], /Say why/);
  assert.match(o.resolveBody("maybe", "r").errors[0], /accept or reject/);
});

test("the queue's open items and the resolve action's label", () => {
  const list = [{ status: "open" }, { status: "accepted" }, { status: "superseded" }, {}];
  assert.equal(o.openEscalations(list).length, 2);
  assert.equal(o.openEscalations(undefined).length, 0);
  assert.equal(o.shortEscalation("esc_ver_est_impact_analyst-4_out_X_tgt_Y_v3_1"), "impact_analyst-4_out_X_tgt_Y_v3_1");
  assert.equal(o.actionLabel({ action: "resolve_escalation", decision: "reject", escalation_id: "esc_ver_est_a_v1_1" }), "Reject escalation a_v1_1");
});
