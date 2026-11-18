// node --test: app/js/whatif.js ("Pick the winners" logic: picks <-> URL, null handling, words)
import assert from "node:assert/strict";
import { test } from "node:test";
import * as w from "../../app/js/whatif.js";

test("picks round-trip through the URL in the drivers' order", () => {
  const order = ["HOUSE_D", "SENATE_D", "GOV_XX"];
  const picks = w.parsePicks("GOV_XX:no,HOUSE_D:yes");
  assert.deepEqual(picks, { GOV_XX: "no", HOUSE_D: "yes" });
  assert.equal(w.serializePicks(picks, order), "HOUSE_D:yes,GOV_XX:no");
  assert.deepEqual(w.parsePicks(w.serializePicks(picks, order)), picks);
  assert.equal(w.serializePicks({}, order), "");
  assert.equal(w.serializePicks({ Z: "yes", A: "no" }), "A:no,Z:yes");
});

test("malformed parts of a URL are ignored; the API validates the rest", () => {
  assert.deepEqual(w.parsePicks("A:maybe,B,:yes,C:no, D : yes"), { C: "no", D: "yes" });
  assert.deepEqual(w.parsePicks(""), {});
  assert.deepEqual(w.parsePicks(undefined), {});
});

test("setting a pick back to market odds removes it", () => {
  const p = w.setPick({}, "A", "yes");
  assert.deepEqual(p, { A: "yes" });
  assert.deepEqual(w.setPick(p, "A", "no"), { A: "no" });
  assert.deepEqual(w.setPick(p, "A", w.MARKET), {});
  assert.deepEqual(p, { A: "yes" }); // not mutated
});

test("a pick against a published result is dropped and reported", () => {
  const drivers = [{ contract_id: "A", resolved: "no" }, { contract_id: "B" }, { contract_id: "C", resolved: "yes" }];
  const out = w.dropConflicts({ A: "yes", B: "no", C: "yes" }, drivers);
  assert.deepEqual(out.picks, { B: "no", C: "yes" });
  assert.deepEqual(out.dropped, [{ contractId: "A", picked: "yes", resolved: "no" }]);
  assert.equal(w.droppedText(out.dropped), "Dropped A: Yes contradicts its result (No)");
  assert.equal(w.droppedText([]), "");
});

test("a resolved contract is locked and says its result, never 0%", () => {
  assert.deepEqual(w.choice({ contract_id: "A", resolved: "no", p: 0 }), { value: "no", locked: true, note: "Resolved: No" });
  assert.deepEqual(w.choice({ contract_id: "A", picked: "yes" }), { value: "yes", locked: false, note: "" });
  assert.equal(w.choice({ contract_id: "A" }).value, w.MARKET);
  assert.equal(w.resolvedLabel("yes"), "Resolved: Yes");
  assert.equal(w.resolvedLabel(undefined), "");
});

test("the horizon in words", () => {
  assert.equal(w.horizonText(1), "by the day after the result");
  assert.equal(w.horizonText(3), "by 3 days after the result");
  assert.equal(w.horizonText(0.5), "by 0.5 days after the result");
  assert.equal(w.horizonText(undefined), "by the day after the result");
});

test("rests-on counts the null picks instead of hiding them", () => {
  assert.equal(w.restsOnText({ picks: 0, estimated: 0, no_detectable_effect: 0, pending: 0 }), "At market odds");
  assert.equal(w.restsOnText({ picks: 3, estimated: 1, no_detectable_effect: 2, pending: 0 }),
    "Rests on 1 of 3 picks · 2 with no detectable effect");
  assert.equal(w.restsOnText({ picks: 1, estimated: 1, no_detectable_effect: 0, pending: 0 }), "Rests on 1 of 1 pick");
  assert.equal(w.restsOnText({ picks: 2, estimated: 0, no_detectable_effect: 2, pending: 0 }),
    "None of your 2 picks has a detectable effect here");
  assert.equal(w.restsOnText({ picks: 1, estimated: 0, no_detectable_effect: 1, pending: 0 }),
    "Your pick has no detectable effect here");
  assert.equal(w.restsOnText({ picks: 2, estimated: 0, no_detectable_effect: 1, pending: 1 }),
    "None of your 2 picks has a detectable effect here · 1 pending");
  assert.equal(w.restsOnText({ picks: 2, estimated: 1, no_detectable_effect: 0, pending: 1 }),
    "Rests on 1 of 2 picks · 1 pending");
});

const est = (mean) => ({ status: "estimated", mean });

test("the change against market odds: a number, or words, never 0", () => {
  const r1 = { picks: 1, estimated: 1, no_detectable_effect: 0, pending: 0 };
  assert.deepEqual(w.changeView({ rests_on: r1, picked: est(0.03), market: est(0.01), change: 0.02 }), { text: "+2.0%", kind: "up" });
  assert.deepEqual(w.changeView({ rests_on: r1, picked: est(0), market: est(0.01), change: -0.01 }), { text: "−1.0%", kind: "down" });
  const r0 = { picks: 2, estimated: 0, no_detectable_effect: 2, pending: 0 };
  // no change field: the picks have no detectable effect on this target
  assert.deepEqual(w.changeView({ rests_on: r0, picked: est(0.01), market: est(0.01) }), { text: "No detectable effect", kind: "null" });
  const nul = { status: "no_detectable_effect" };
  assert.deepEqual(w.changeView({ rests_on: r0, picked: nul, market: nul }), { text: "No detectable effect", kind: "null" });
  assert.deepEqual(w.changeView({ rests_on: { picks: 0 }, picked: est(0.01), market: est(0.01) }), { text: "", kind: "none" });
  const pending = w.changeView({ rests_on: r1, picked: est(0.02), market: { status: "pending" } });
  assert.equal(pending.kind, "status");
  assert.match(pending.text, /^Pending research → \+2\.0%$/);
});

test("detail rows: each pick's cell or its null status, and its share", () => {
  const drivers = [
    { contract_id: "HOUSE_D", title: "House" },
    { contract_id: "SENATE_D", title: "Senate contract", label: "Senate" },
  ];
  const t = {
    picks: [
      { contract_id: "SENATE_D", picked: "yes", cell_status: "estimated", cell_mean: -0.05, shift: -0.0445 },
      { contract_id: "HOUSE_D", picked: "no", cell_status: "no_detectable_effect" },
    ],
  };
  const rows = w.pickRows(t, drivers);
  assert.deepEqual(rows[0], {
    contractId: "SENATE_D", title: "Senate", index: 1, picked: "Yes",
    cell: "−5.0%", cellNull: false, shift: "−4.5%", shiftSign: "neg",
  });
  assert.equal(rows[1].cell, "No detectable effect");
  assert.equal(rows[1].cellNull, true);
  assert.equal(rows[1].shift, "");
  assert.equal(rows[1].index, 0);
});

test("the scenario's own outcome words, when it gives them", () => {
  assert.deepEqual(w.outcomeWords({ label: "House flips", no_label: "House holds" }), { yes: "House flips", no: "House holds" });
  assert.equal(w.outcomeWords({ label: "Democrats win House", no_label: "not: Democrats win House" }), null);
  assert.equal(w.outcomeWords({}), null);
  const rows = w.pickRows({ picks: [{ contract_id: "H", picked: "no", cell_status: "no_detectable_effect" }] },
    [{ contract_id: "H", title: "t", label: "House flips", no_label: "House holds" }]);
  assert.equal(rows[0].picked, "House holds");
  assert.equal(rows[0].title, "H"); // not "House flips: House holds"
});

test("unpicked drivers are the ones at market odds", () => {
  const ds = [{ contract_id: "A", picked: "yes" }, { contract_id: "B" }, { contract_id: "C", resolved: "no" }];
  assert.deepEqual(w.unpicked(ds).map((d) => d.contract_id), ["B"]);
});
