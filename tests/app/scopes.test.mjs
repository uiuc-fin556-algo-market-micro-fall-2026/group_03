// node --test: app/js/scopes.js (7c v3 scoped drivers in the matrix) and the what-if helpers for them
import assert from "node:assert/strict";
import { test } from "node:test";
import * as sc from "../../app/js/scopes.js";
import * as w from "../../app/js/whatif.js";

const scopes = { GOV_TX_D: ["tgt_EQIX", "tgt_VST"], GOV_NV_D: [] };
const out = (id, cid) => ({ id, label: id, components: { [cid]: true } });

test("outcomes split into every-target and scoped drivers, order kept", () => {
  const os = [out("h1", "HOUSE_D"), out("g1", "GOV_TX_D"), out("s1", "SENATE_D"), out("g2", "GOV_NV_D")];
  const g = sc.groupOutcomes(os, scopes);
  assert.deepEqual(g.core.map((o) => o.id), ["h1", "s1"]);
  assert.deepEqual(g.scoped.map((o) => o.id), ["g1", "g2"]);
  assert.deepEqual(sc.groupOutcomes(os, null).scoped, []); // a run with no scopes: all core
});

test("a scoped driver applies only inside its scope; an unscoped one everywhere", () => {
  assert.equal(sc.applies("GOV_TX_D", "tgt_VST", scopes), true);
  assert.equal(sc.applies("GOV_TX_D", "tgt_ALAB", scopes), false);
  assert.equal(sc.applies("GOV_NV_D", "tgt_VST", scopes), false);
  assert.equal(sc.applies("HOUSE_D", "tgt_ALAB", scopes), true);
  assert.deepEqual(sc.exposedTargets(["tgt_ALAB", "tgt_EQIX", "tgt_VST"], scopes), ["tgt_EQIX", "tgt_VST"]);
});

test("the not-exposed hover names the scope; the header counts drivers and pairs", () => {
  assert.match(sc.notExposedText("GOV_TX_D", scopes), /applies only to EQIX, VST/);
  assert.match(sc.notExposedText("GOV_NV_D", scopes), /applies to no target/);
  assert.equal(sc.scopeSummary(scopes), "2 drivers · 2 target pairs");
});

test("pick buttons use the scenario's words without their shared tail", () => {
  const d = (yes, no) => ({ label: yes, no_label: no });
  assert.deepEqual(w.buttonWords(d("D wins TX governor", "R wins TX governor")), { yes: "D wins", no: "R wins" });
  assert.deepEqual(w.buttonWords(d("D wins House", "R holds House")), { yes: "D wins", no: "R holds" });
  assert.deepEqual(w.buttonWords(d("D wins MI governor", "not D (R or independent) wins MI governor")), { yes: "D wins", no: "No" });
  assert.deepEqual(w.buttonWords({ label: "X", no_label: "not: X" }), { yes: "Yes", no: "No" });
});

test("a target outside a pick's scope says so; drivers split with their index kept", () => {
  assert.equal(w.notExposedText({ not_exposed: ["GOV_TX_D"] }), "not exposed to GOV_TX_D");
  assert.equal(w.notExposedText({}), "");
  const s = w.splitDrivers([{ contract_id: "HOUSE_D" }, { contract_id: "GOV_TX_D", scope: ["tgt_VST"] }]);
  assert.deepEqual(s.core.map((x) => [x.d.contract_id, x.index]), [["HOUSE_D", 0]]);
  assert.deepEqual(s.scoped.map((x) => [x.d.contract_id, x.index]), [["GOV_TX_D", 1]]);
});
