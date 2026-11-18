// Draws chart geometry (charts.js) as SVG (phase 5c). Colours come from the CSS tokens via classes.
import {
  beliefCurve,
  effectDomain,
  linear,
  linePath,
  placeLabels,
  seriesPath,
  sparkline,
} from "./charts.js";
import { h, s } from "./dom.js";
import { effect } from "./format.js";
import { labelText } from "./scrubber.js";

const DRIVER_CLASSES = ["d1", "d2", "d3"];

/** One fixed colour class per driver, everywhere (by its position among the scenario's drivers). */
export function driverClass(index) {
  return DRIVER_CLASSES[index % DRIVER_CLASSES.length];
}

/** A small sparkline: area + line in the driver's colour. */
export function sparkSvg(points, cls, { width = 300, height = 34, pmin = 0, pmax = 1 } = {}) {
  const g = sparkline(points, { width, height, pmin, pmax });
  return s(
    "svg",
    { class: ["spark", cls], viewBox: `0 0 ${width} ${height}`, preserveAspectRatio: "none", role: "img",
      "aria-label": "odds over time" },
    s("line", { class: "spark-base", x1: 0, x2: width, y1: height / 2, y2: height / 2 }),
    s("path", { class: "spark-area", d: g.area }),
    s("path", { class: "spark-line", d: g.line }),
  );
}

/** A belief curve row: the density with its 80% band; the mean as a tick. Null draws the axis only. */
export function beliefSvg(forecast, { width = 300, height = 40, domain, yMax, then = null } = {}) {
  const geo = beliefCurve(forecast, { width, height, domain, yMax });
  const zero = linear(domain[0], domain[1], 0, width)(0);
  const parts = [
    s("line", { class: "curve-axis", x1: 0, x2: width, y1: height, y2: height }),
    s("line", { class: "curve-zero", x1: zero, x2: zero, y1: 0, y2: height }),
  ];
  if (geo) {
    parts.push(
      s("path", { class: ["curve-area", geo.sign], d: geo.area }),
      s("path", { class: ["curve-band", geo.sign], d: geo.band }),
      s("path", { class: ["curve-line", geo.sign], d: geo.line }),
    );
    if (geo.meanX !== null) {
      parts.push(s("line", { class: ["curve-mean", geo.sign], x1: geo.meanX, x2: geo.meanX, y1: 2, y2: height }));
      parts.push(s("circle", { class: ["curve-mean-dot", geo.sign], cx: geo.meanX, cy: 3, r: 2.5 }));
    }
  }
  if (then) {
    const old = beliefCurve(then, { width, height, domain, yMax });
    if (old) parts.push(s("path", { class: "curve-then", d: old.line }));
  }
  return s(
    "svg",
    { class: "belief", viewBox: `0 0 ${width} ${height}`, preserveAspectRatio: "none", role: "img",
      "aria-label": geo ? `belief curve, mean ${effect(forecast.mean)}` : "no curve" },
    parts,
  );
}

/** The axis labels above belief rows: "−8%   0   +8%". HTML text, so it keeps its size when the
 * curve column is narrow (an SVG stretched with the column shrank it to a few pixels on phones). */
export function curveAxis(domain) {
  return h("div", { class: "curve-labels", "aria-hidden": "true" },
    h("span", {}, effect(domain[0], 0)), h("span", {}, "0"), h("span", {}, effect(domain[1], 0)));
}

/** The odds chart's drawing width: the card's width on a phone (its text then stays 10 px), the
 * mockup's 460 elsewhere. */
export function oddsWidth(viewport) {
  const v = Number(viewport);
  return Number.isFinite(v) && v > 0 && v < 600 ? Math.max(260, Math.round(v - 64)) : 460;
}

export { effectDomain };

/** The odds chart: each driver's venue-of-record series over the run window; event markers;
 * the future (after ``asOf``) shaded as "not yet known". */
export function oddsSvg(drivers, { start, end, asOf, labels, events = [], width = 460, height = 230 }) {
  const pad = { l: 34, r: 8, t: 30, b: 20 };
  const t0 = new Date(start).getTime();
  const t1 = new Date(end).getTime();
  const x = linear(t0, t1, pad.l, width - pad.r);
  const y = linear(0, 1, height - pad.b, pad.t);
  const parts = [];
  for (const p of [0, 0.25, 0.5, 0.75, 1]) {
    parts.push(s("line", { class: "grid", x1: pad.l, x2: width - pad.r, y1: y(p), y2: y(p) }));
    parts.push(s("text", { class: "tick", x: pad.l - 4, y: y(p) + 3, "text-anchor": "end" }, `${p * 100}%`));
  }
  for (const d of labels.at) {
    parts.push(s("text", { class: "tick", x: x(d.getTime()), y: height - 4, "text-anchor": "middle" },
      labelText(d, labels.unit)));
  }
  const ax = x(Math.min(Math.max(new Date(asOf).getTime(), t0), t1));
  parts.push(s("rect", { class: "future", x: ax, y: pad.t, width: Math.max(width - pad.r - ax, 0),
    height: height - pad.t - pad.b }));
  if (width - pad.r - ax > 60) {
    parts.push(s("text", { class: "future-label", x: (ax + width - pad.r) / 2, y: (pad.t + height - pad.b) / 2,
      "text-anchor": "middle" }, "not yet known"));
  }
  drivers.forEach((dr, i) => {
    const venue = dr.venues.find((v) => v.of_record) || dr.venues[0];
    if (!venue) return;
    const pts = venue.series.filter((pt) => new Date(pt.ts).getTime() <= new Date(asOf).getTime());
    parts.push(s("path", { class: ["odds-line", driverClass(i)], d: seriesPath(pts, x, y) }));
    const last = pts[pts.length - 1];
    if (last) parts.push(s("circle", { class: ["odds-dot", driverClass(i)], cx: x(new Date(last.ts).getTime()), cy: y(last.p), r: 3 }));
    for (const m of dr.markers) {
      const mx = x(new Date(m.at).getTime());
      const what = m.kind === "confounded"
        ? `confounded window (excluded from attribution): ${m.factor_id || "a factor"} moved${m.z !== undefined ? ` ${Math.abs(m.z).toFixed(1)} sd` : ""}`
        : m.kind.replace("_", " ");
      parts.push(s("line", { class: ["marker", m.kind], x1: mx, x2: mx, y1: pad.t, y2: height - pad.b },
        s("title", {}, `${what}: ${dr.driver.contract_id}`)));
    }
  });
  // phase 5e: short labels for the news the run handled and the published results (known at asOf)
  const known = (events || []).filter((e) => new Date(e.at).getTime() <= new Date(asOf).getTime());
  for (const e of known.filter((x) => x.kind === "new_source")) {
    const ex = x(new Date(e.at).getTime());
    parts.push(s("line", { class: "news-line", x1: ex, x2: ex, y1: pad.t - 4, y2: height - pad.b }));
  }
  const placed = placeLabels(known.map((e) => ({ ...e, x: x(new Date(e.at).getTime()) })),
    { left: pad.l, right: width - pad.r });
  for (const e of placed) {
    parts.push(s("text", { class: ["event-label", e.kind], x: e.x, y: pad.t - 10, "text-anchor": e.anchor },
      e.label, s("title", {}, e.title)));
  }
  parts.push(s("line", { class: "now-line", x1: ax, x2: ax, y1: pad.t - 6, y2: height - pad.b }));
  return s("svg", { class: "odds", viewBox: `0 0 ${width} ${height}`, role: "img", "aria-label": "odds so far" }, parts);
}

export { linePath };
