// node --test: app/js/compare.js and app/js/captions.js
import assert from "node:assert/strict";
import { test } from "node:test";
import { INTRO, captionAt } from "../../app/js/captions.js";
import { compareRows, oddsChange, whyChanged } from "../../app/js/compare.js";
import { day } from "../../app/js/format.js";

test("compare: a change only when both sides have a number", () => {
  const then = [
    { target_id: "tgt_A", status: "estimated", mean: 0.002 },
    { target_id: "tgt_B", status: "no_detectable_effect" },
    { target_id: "tgt_C", status: "pending" },
  ];
  const now = [
    { target_id: "tgt_A", status: "estimated", mean: -0.004 },
    { target_id: "tgt_B", status: "no_detectable_effect" },
    { target_id: "tgt_C", status: "estimated", mean: 0.01 },
  ];
  const rows = Object.fromEntries(compareRows(then, now).map((r) => [r.target, r]));
  assert.equal(rows.tgt_A.change, "down");
  assert.ok(Math.abs(rows.tgt_A.delta + 0.006) < 1e-12);
  assert.equal(rows.tgt_B.delta, null);
  assert.equal(rows.tgt_B.change, "none");
  assert.equal(rows.tgt_C.change, "status");
});

test("why it changed comes from the changelog between the dates", () => {
  const entries = [
    { created_at: "2026-10-08T01:00:00Z", trigger: { summary: "debate moved the odds" }, changes: [{ target_id: "tgt_A", kind: "material" }] },
    { created_at: "2026-10-14T14:00:00Z", trigger: { summary: "macro-shock day" }, changes: [{ target_id: "tgt_A", kind: "material" }, { target_id: "tgt_B", kind: "minor" }] },
  ];
  assert.equal(whyChanged(entries, "tgt_A", day), "2 changes; latest Oct 14: macro-shock day");
  // a minor update listed in a material entry is not a change of that target (5e review)
  assert.equal(whyChanged(entries, "tgt_B", day), "No material change in this period");
});

test("odds then -> now", () => {
  const mk = (p) => [{ driver: { contract_id: "H", title: "t" }, outcome_label: "House", probability_of_record: p }];
  const [r] = oddsChange(mk(0.48), mk(0.61));
  assert.equal(r.label, "House");
  assert.ok(Math.abs(r.delta - 0.13) < 1e-12);
  assert.equal(oddsChange(mk(null), mk(0.61))[0].delta, null);
  assert.equal(r.resolved, null);
  const done = [{ driver: { contract_id: "H", title: "t" }, probability_of_record: 0,
    venues: [{ venue: "B", of_record: false }, { venue: "A", of_record: true, resolution: "no" }] }];
  assert.equal(oddsChange(mk(0.48), done)[0].resolved, "no"); // shown as "Resolved: No", not 0%
});

test("captions are written by code from changelog and events", () => {
  const events = [
    { kind: "market_move", occurred_at: "2026-10-14T14:00:00Z",
      payload: { contract_id: "HOUSE_D", p_before: 0.78, p_after: 0.61, venue: "A" } },
    { kind: "heartbeat", occurred_at: "2026-10-15T00:00:00Z", payload: {} },
  ];
  const changelog = [{ material: true, created_at: "2026-10-14T15:00:00Z",
    trigger: { summary: "HOUSE_D 0.780 -> 0.610 on A" }, what_changed: "tgt_A: v2 -> v3" }];
  assert.equal(captionAt("2026-10-14T14:30:00Z", { events, changelog }).text,
    "HOUSE_D odds moved from 78% to 61% on A.");
  assert.equal(captionAt("2026-10-14T16:00:00Z", { events, changelog }).text,
    "HOUSE_D 0.780 -> 0.610 on A. tgt_A: v2 -> v3");
  assert.equal(captionAt("2026-06-01T00:00:00Z", { events, changelog }).text, INTRO);
  assert.equal(captionAt("2026-10-20T00:00:00Z", { events, changelog }).text, INTRO, "old news fades");
});
