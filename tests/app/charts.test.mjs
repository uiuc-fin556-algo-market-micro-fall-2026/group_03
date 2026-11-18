// node --test: app/js/charts.js (chart geometry; the frontend never computes a forecast)
import assert from "node:assert/strict";
import { test } from "node:test";
import * as c from "../../app/js/charts.js";

function shape(centres, sds, weights, lo = -0.1, hi = 0.1, n = 40) {
  const edges = Array.from({ length: n + 1 }, (_, i) => lo + ((hi - lo) * i) / n);
  const density = [];
  for (let i = 0; i < n; i++) {
    const x = (edges[i] + edges[i + 1]) / 2;
    density.push(centres.reduce((a, m, k) => a + weights[k] * Math.exp(-(((x - m) / sds[k]) ** 2) / 2), 0));
  }
  return { bin_edges: edges, density, mass_in_range: 0.998, widening_level: 0.8 };
}

const FC = {
  status: "estimated",
  mean: -0.004,
  ci_low: -0.049,
  ci_high: 0.04,
  intervals: [{ level: 0.5, low: -0.02, high: 0.01 }, { level: 0.8, low: -0.049, high: 0.04 },
    { level: 0.95, low: -0.071, high: 0.062 }],
  shape: shape([-0.004], [0.03], [1]),
};

test("the effect domain is symmetric whole percent covering the widest interval", () => {
  assert.deepEqual(c.effectDomain([FC]), [-0.08, 0.08]);
  assert.deepEqual(c.effectDomain([{ status: "no_detectable_effect" }]), [-0.02, 0.02]);
  assert.deepEqual(c.effectDomain([]), [-0.02, 0.02]);
});

test("a belief curve follows the stored bins, with the 80% band inside it", () => {
  const g = c.beliefCurve(FC, { width: 300, height: 40, domain: [-0.08, 0.08] });
  assert.ok(g.area.startsWith("M") && g.area.endsWith("Z"));
  assert.ok(g.band.startsWith("M"));
  assert.equal(g.zeroX, 150);
  assert.ok(Math.abs(g.meanX - (150 - 0.004 * (300 / 0.16))) < 0.01);
  assert.equal(g.sign, "neg");
  const xs = [...g.band.matchAll(/[ML](-?[\d.]+),/g)].map((m) => Number(m[1]));
  const lo = 150 - 0.049 * (300 / 0.16);
  const hi = 150 + 0.04 * (300 / 0.16);
  assert.ok(Math.min(...xs) >= lo - 0.01 && Math.max(...xs) <= hi + 0.01);
});

test("a two-outcome forecast keeps both peaks (never a normal fitted to mean and sd)", () => {
  const bimodal = shape([-0.05, 0.05], [0.006, 0.006], [1, 1]);
  assert.equal(c.peaks(bimodal), 2);
  const g = c.beliefCurve({ ...FC, mean: 0, ci_low: -0.06, ci_high: 0.06, shape: bimodal },
    { width: 200, height: 40, domain: [-0.1, 0.1] });
  const ys = [...g.line.matchAll(/[ML]-?[\d.]+,(-?[\d.]+)/g)].map((m) => Number(m[1]));
  const mid = ys[Math.floor(ys.length / 2)];
  assert.ok(mid > Math.min(...ys) + 20, "the valley between the peaks is drawn low");
});

test("null and pending forecasts draw no curve", () => {
  assert.equal(c.beliefCurve({ status: "no_detectable_effect" }, { width: 1, height: 1, domain: [-1, 1] }), null);
  assert.equal(c.beliefCurve({ status: "estimated", mean: 0.01 }, { width: 1, height: 1, domain: [-1, 1] }), null);
});

test("matrix cells: blue for +, red for -, grey for null; never saturated", () => {
  assert.equal(c.divergingFill({ status: "no_detectable_effect" }, 0.05), "var(--mid)");
  assert.match(c.divergingFill({ status: "estimated", mean: 0.05 }, 0.05), /var\(--pos\) 80%/);
  assert.match(c.divergingFill({ status: "estimated", mean: -0.01 }, 0.05), /var\(--neg\) 30%/);
  assert.match(c.divergingFill({ status: "estimated", mean: -0.5 }, 0.05), /var\(--neg\) 80%/);
});

test("sparklines, series and links are well-formed paths", () => {
  const pts = [{ ts: "2026-06-01T00:00:00Z", p: 0.5 }, { ts: "2026-06-02T00:00:00Z", p: 0.6 }];
  const sp = c.sparkline(pts, { width: 100, height: 20 });
  assert.equal(sp.line, "M0,10L100,8");
  assert.equal(c.sparkline([], { width: 100, height: 20 }).line, "");
  const x = c.linear(Date.parse(pts[0].ts), Date.parse(pts[1].ts), 0, 10);
  assert.equal(c.seriesPath(pts, x, c.linear(0, 1, 100, 0)), "M0,50L10,40");
  assert.equal(c.linkPath(0, 0, 100, 50), "M0,0C50,0 50,50 100,50");
});

test("event labels: overlapping ones are dropped, edge ones anchored inward", () => {
  const items = [
    { x: 300, label: "Debate night" },
    { x: 40, label: "Scandal" },
    { x: 60, label: "Too close" },
    { x: 450, label: "HOUSE_D: No" },
    { x: 999, label: "outside" },
  ];
  const kept = c.placeLabels(items, { left: 34, right: 452 });
  assert.deepEqual(kept.map((k) => [k.label, k.anchor]), [
    ["Scandal", "start"],
    ["Debate night", "middle"],
    ["HOUSE_D: No", "end"],
  ]);
  assert.deepEqual(c.placeLabels([], { left: 0, right: 10 }), []);
});

test("the odds chart is drawn at the phone's width, so its text keeps its size", async () => {
  const { oddsWidth } = await import("../../app/js/svg.js");
  assert.equal(oddsWidth(390), 326);
  assert.equal(oddsWidth(320), 260);
  assert.equal(oddsWidth(1440), 460);
  assert.equal(oddsWidth(undefined), 460);
});
