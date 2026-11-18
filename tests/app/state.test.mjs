// node --test: app/js/state.js
import assert from "node:assert/strict";
import { test } from "node:test";
import { createStore, debounce } from "../../app/js/state.js";

test("subscribers hear what changed, and nothing when nothing changed", () => {
  const store = createStore({ view: "overview", asOf: "a" });
  const heard = [];
  const off = store.subscribe((s, changed) => heard.push([s.asOf, changed]));
  store.set({ asOf: "b" });
  store.set({ asOf: "b" });
  store.set({ view: "matrix", asOf: "b" });
  off();
  store.set({ asOf: "c" });
  assert.deepEqual(heard, [["b", ["asOf"]], ["b", ["view"]]]);
  assert.equal(store.get().asOf, "c");
});

test("debounce runs once, after the last call", async () => {
  const calls = [];
  const f = debounce((x) => calls.push(x), 20);
  f(1);
  f(2);
  f(3);
  await new Promise((r) => setTimeout(r, 60));
  assert.deepEqual(calls, [3]);
});
