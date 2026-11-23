// node --test: app/js/format.js
import assert from "node:assert/strict";
import { test } from "node:test";
import * as f from "../../app/js/format.js";

test("effects are signed percent with a real minus", () => {
  assert.equal(f.effect(0.005), "+0.5%");
  assert.equal(f.effect(-0.018), "−1.8%");
  assert.equal(f.effect(0.00001), "±0.0%");
  assert.equal(f.effect(0.1234, 2), "+12.34%");
});

test("a missing number is never shown as 0", () => {
  for (const v of [null, undefined, NaN, "0.1"]) {
    assert.equal(f.effect(v), "");
    assert.equal(f.prob(v), "");
    assert.equal(f.interval(v, 0.1), "");
  }
  assert.equal(f.effectOrStatus({ status: "no_detectable_effect" }), f.NO_EFFECT);
  assert.equal(f.effectOrStatus({ status: "pending" }), f.PENDING);
  assert.equal(f.effectOrStatus(null), f.PENDING);
  assert.equal(f.effectOrStatus({ status: "estimated", mean: -0.004 }), "−0.4%");
  assert.equal(f.effectOrStatus({ status: "estimated" }), "", "estimated without a mean: nothing");
});

test("held estimates are named, never shown as plain pending", () => {
  assert.equal(f.statusText("pending", { e1: "escalated" }), "Escalated for review");
  assert.equal(f.statusText("pending", { e1: "awaiting_review" }), "Awaiting review");
  assert.equal(
    f.effectOrStatus({ status: "pending", held_estimates: { a: "in_review", b: "escalated" } }),
    "Escalated for review",
  );
});

test("probabilities and point changes", () => {
  assert.equal(f.prob(0.613), "61%");
  assert.equal(f.probDigits(0.087), "9");
  assert.deepEqual(f.points(-0.17), { text: "17.0 pts", dir: "down", arrow: "▼" });
  assert.equal(f.points(0.014).dir, "up");
  assert.equal(f.points(0.0001).dir, "flat");
  assert.equal(f.points(null), null);
  assert.equal(f.signedPoints(0.134), "+13.4 pts");
  assert.equal(f.interval(-0.049, 0.04), "−4.9% to +4.0%");
});

test("dates are UTC", () => {
  assert.equal(f.day("2026-10-15T00:00:00Z"), "Oct 15");
  assert.equal(f.dayTime("2026-10-14T14:05:00Z"), "Oct 14 14:05 UTC");
  assert.equal(f.month("2026-06-30T23:00:00-02:00"), "Jul");
  assert.equal(f.isoZ(new Date(Date.UTC(2026, 9, 15, 6))), "2026-10-15T06:00:00Z");
});

test("labels", () => {
  assert.equal(f.targetLabel("tgt_SYN_ENRG"), "SYN_ENRG");
  assert.equal(f.initials("Sen. Maya Okonkwo-Lind"), "MO");
  assert.equal(f.initials("Rep. Dana Whitcombe"), "DW");
  assert.equal(f.initials("Tom Kesselring"), "TK");
  assert.equal(f.initials(""), "?");
  assert.equal(f.tokens(1400), "1.4k tok");
  assert.equal(f.tokens(30), "30 tok");
});

test("a resolved contract's headline is its result, never 0%", () => {
  assert.equal(f.resolvedLabel("yes"), "Resolved: Yes");
  assert.equal(f.resolvedLabel("no"), "Resolved: No");
  assert.equal(f.resolvedLabel(null), "");
});

test("claim chips: one per driver outcome and one per target, from the citing cells", () => {
  const cells = [
    { outcome_id: "out_SENATE_D_yes", target_id: "tgt_SYN_ENRG", contract_id: "SENATE_D", outcome: "yes" },
    { outcome_id: "out_SENATE_D_yes", target_id: "tgt_SYN_XXUT", contract_id: "SENATE_D", outcome: "yes" },
    { outcome_id: "out_joint", target_id: "tgt_SYN_ENRG" },
  ];
  const { drivers, targets } = f.claimChips(cells, ["GOV_XX", "HOUSE_D", "SENATE_D"]);
  assert.deepEqual(drivers, [{ contract: "SENATE_D", outcome: "Yes", index: 2, cell: "out_SENATE_D_yes|tgt_SYN_ENRG" }]);
  assert.deepEqual(targets.map((t) => t.label), ["SYN_ENRG", "SYN_XXUT"]);
  assert.deepEqual(f.claimChips(undefined), { drivers: [], targets: [] });
});

test("the rail's AI-reasoning count is the timeline's number of events", () => {
  const steps = [{ events: [{}, {}] }, { events: [] }, { events: [{}] }, {}];
  assert.equal(f.eventCount(steps), 3);
  assert.equal(f.eventCount(undefined), 0);
});

test("the opening research pass is counted as a card (phase 5g)", () => {
  const onlyOpening = [{ at: "t0", opening_pass: { llm_calls: 253 }, events: [] }];
  assert.equal(f.eventCount(onlyOpening), 0);
  assert.equal(f.timelineCount(onlyOpening), 1);
  const steps = [{ opening_pass: { llm_calls: 5 }, events: [{}] }, { events: [{}, {}] }, {}];
  assert.equal(f.timelineCount(steps), 4);
  assert.equal(f.timelineCount(undefined), 0);
});

test("arrows in code-written text never break from their numbers", () => {
  assert.equal(f.arrows("out_A_no 0.564 -> 1.000"), "out_A_no 0.564 → 1.000");
  assert.equal(f.arrows(undefined), "");
});

test("a version rejected in human review shows as such, never as a number (phase 5g)", () => {
  assert.equal(f.statusText("pending", { est_a: "rejected" }), "Rejected in review");
  assert.equal(f.effectOrStatus({ status: "pending", held_estimates: { est_a: "rejected" } }), "Rejected in review");
});
