// node --test: app/js/router.js and app/js/api.js
import assert from "node:assert/strict";
import { test } from "node:test";
import { ApiError, apiUrl, errorText } from "../../app/js/api.js";
import { VIEWS, buildHash, parseHash } from "../../app/js/router.js";

test("ten views (5d adds picks); Scenario links (phase 6) is not one of them", () => {
  assert.equal(VIEWS.length, 10);
  assert.ok(VIEWS.includes("picks"));
  assert.ok(!VIEWS.some((v) => v.includes("link")));
});

test("hash round-trips and ignores unknown views and keys", () => {
  const h = buildHash("matrix", { as_of: "2026-10-15T00:00:00Z", run: "r1", junk: "x", target: "" });
  assert.equal(h, "#matrix?run=r1&as_of=2026-10-15T00%3A00%3A00Z");
  assert.deepEqual(parseHash(h), { view: "matrix", params: { run: "r1", as_of: "2026-10-15T00:00:00Z" } });
  assert.deepEqual(parseHash("#nope?evil=1"), { view: "overview", params: {} });
  assert.deepEqual(parseHash(""), { view: "overview", params: {} });
});

test("the Setup view, and old #scenario links still open it", () => {
  assert.ok(VIEWS.includes("setup") && !VIEWS.includes("scenario"));
  assert.deepEqual(parseHash("#scenario?run=r1"), { view: "setup", params: { run: "r1" } });
  assert.equal(buildHash("setup", { run: "r1" }), "#setup?run=r1");
});

test("the picks travel in the hash", () => {
  const h = buildHash("picks", { run: "r1", picks: "A:yes,B:no", target: "X" });
  assert.deepEqual(parseHash(h), { view: "picks", params: { run: "r1", target: "X", picks: "A:yes,B:no" } });
});

test("api urls are under /api and skip empty parameters", () => {
  assert.equal(apiUrl("/scenarios/s/forecasts", { as_of: "2026-10-15T00:00:00Z", run: null, target: "" }),
    "/api/scenarios/s/forecasts?as_of=2026-10-15T00%3A00%3A00Z");
  assert.equal(apiUrl("runs"), "/api/runs");
});

test("an old run's error gets its own title; other errors keep the server's words", () => {
  const old = errorText(new ApiError(409, "This run was made by an older version of the harness (…)", "old_run"));
  assert.equal(old.kind, "old_run");
  assert.equal(old.title, "This run was made by an older version");
  assert.match(old.text, /older version/);
  const other = errorText(new ApiError(404, "no target 'X'"));
  assert.deepEqual(other, { kind: "error", title: "This view could not be shown", text: "no target 'X'" });
  assert.equal(errorText(new Error("boom")).text, "boom");
});

test("pickRun: the URL's run, else the server's default run, else the first", async () => {
  const { pickRun } = await import("../../app/js/router.js");
  const runs = [{ run_id: "a" }, { run_id: "b" }, { run_id: "c" }];
  assert.equal(pickRun(runs, "c", "b").run_id, "c");
  assert.equal(pickRun(runs, undefined, "b").run_id, "b");
  assert.equal(pickRun(runs, "gone", "b").run_id, "b");
  assert.equal(pickRun(runs, undefined, undefined).run_id, "a");
  assert.equal(pickRun([], "a", "b"), undefined);
});
