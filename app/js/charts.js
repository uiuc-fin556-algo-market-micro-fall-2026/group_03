// Chart geometry (phase 5c): pure functions that turn API data into SVG path strings and numbers.
// Drawing (createElementNS) is in svg.js. The frontend never computes a forecast: belief curves
// are drawn from the bins the API stores (a two-peaked forecast stays two-peaked).

const isNum = (x) => typeof x === "number" && Number.isFinite(x);
const r2 = (x) => Math.round(x * 100) / 100;

/** A linear scale [d0, d1] -> [r0, r1]. */
export function linear(d0, d1, r0, r1) {
  const k = d1 === d0 ? 0 : (r1 - r0) / (d1 - d0);
  const f = (x) => r0 + (x - d0) * k;
  f.invert = (y) => (k === 0 ? d0 : d0 + (y - r0) / k);
  return f;
}

/** A symmetric effect domain covering every estimated forecast's widest interval, in whole
 * percent, at least ±2%: forecasts -> [-0.08, 0.08]. */
export function effectDomain(forecasts, floor = 0.02) {
  let m = floor;
  for (const f of forecasts || []) {
    if (!f || f.status !== "estimated") continue;
    const widest = (f.intervals || []).reduce((a, i) => (i.level > (a ? a.level : 0) ? i : a), null);
    for (const v of [f.ci_low, f.ci_high, widest && widest.low, widest && widest.high]) {
      if (isNum(v)) m = Math.max(m, Math.abs(v));
    }
  }
  const pct = Math.ceil(m * 100 - 1e-9);
  return [-pct / 100, pct / 100];
}

/** Points of a belief curve: one per bin centre, plus the outer edges at zero density.
 * ``x`` maps an effect to pixels; ``y`` maps a density to pixels (0 at the baseline). */
export function curvePoints(shape, x, y) {
  if (!shape || !Array.isArray(shape.bin_edges) || !Array.isArray(shape.density)) return [];
  const e = shape.bin_edges;
  const pts = [[x(e[0]), y(0)]];
  for (let i = 0; i < shape.density.length; i++) {
    pts.push([x((e[i] + e[i + 1]) / 2), y(shape.density[i])]);
  }
  pts.push([x(e[e.length - 1]), y(0)]);
  return pts;
}

/** The largest density in a shape (for a shared vertical scale across rows). */
export function maxDensity(shape) {
  return shape && Array.isArray(shape.density) && shape.density.length
    ? Math.max(...shape.density)
    : 0;
}

export function linePath(pts) {
  return pts.length ? `M${pts.map(([a, b]) => `${r2(a)},${r2(b)}`).join("L")}` : "";
}

/** A closed area under ``pts`` down to the baseline ``base``. */
export function areaPath(pts, base) {
  if (!pts.length) return "";
  const first = pts[0][0];
  const last = pts[pts.length - 1][0];
  return `${linePath(pts)}L${r2(last)},${r2(base)}L${r2(first)},${r2(base)}Z`;
}

/** The part of a curve between x-pixels ``a`` and ``b`` (an interval band), with interpolated ends. */
export function clipPoints(pts, a, b) {
  if (pts.length < 2 || !(b > a)) return [];
  const at = (xp) => {
    for (let i = 1; i < pts.length; i++) {
      const [x0, y0] = pts[i - 1];
      const [x1, y1] = pts[i];
      if (xp >= x0 && xp <= x1) return [xp, x1 === x0 ? y0 : y0 + ((xp - x0) / (x1 - x0)) * (y1 - y0)];
    }
    return null;
  };
  const lo = Math.max(a, pts[0][0]);
  const hi = Math.min(b, pts[pts.length - 1][0]);
  if (!(hi > lo)) return [];
  const inner = pts.filter(([px]) => px > lo && px < hi);
  return [at(lo), ...inner, at(hi)].filter(Boolean);
}

/** Everything a belief-curve row draws. Null and pending forecasts draw no curve at all. */
export function beliefCurve(forecast, { width, height, domain, yMax }) {
  if (!forecast || forecast.status !== "estimated" || !forecast.shape) return null;
  const x = linear(domain[0], domain[1], 0, width);
  const top = yMax || maxDensity(forecast.shape) || 1;
  const y = linear(0, top, height, 2);
  const pts = curvePoints(forecast.shape, x, y);
  const band = isNum(forecast.ci_low) && isNum(forecast.ci_high)
    ? clipPoints(pts, x(forecast.ci_low), x(forecast.ci_high))
    : [];
  return {
    area: areaPath(pts, height),
    line: linePath(pts),
    band: areaPath(band, height),
    meanX: isNum(forecast.mean) ? r2(x(forecast.mean)) : null,
    zeroX: r2(x(0)),
    sign: isNum(forecast.mean) && forecast.mean < 0 ? "neg" : "pos",
  };
}

/** Count of local maxima of a shape's density (a check that bimodal stays bimodal). */
export function peaks(shape) {
  const d = (shape && shape.density) || [];
  let n = 0;
  for (let i = 0; i < d.length; i++) {
    const left = i === 0 ? -1 : d[i - 1];
    const right = i === d.length - 1 ? -1 : d[i + 1];
    if (d[i] > 0 && d[i] > left && d[i] >= right) n++;
  }
  return n;
}

/** A time series as a path: points [{ts, p}] over the time scale ``x`` and probability scale ``y``. */
export function seriesPath(points, x, y) {
  return linePath((points || []).map((pt) => [x(new Date(pt.ts).getTime()), y(pt.p)]));
}

/** Sparkline: line and area for one venue's series, over its own time span. */
export function sparkline(points, { width, height, pmin = 0, pmax = 1 }) {
  const ps = (points || []).filter((pt) => isNum(pt.p));
  if (!ps.length) return { line: "", area: "" };
  const t0 = new Date(ps[0].ts).getTime();
  const t1 = new Date(ps[ps.length - 1].ts).getTime();
  const x = linear(t0, t1 > t0 ? t1 : t0 + 1, 0, width);
  const y = linear(pmin, pmax, height, 0);
  const pts = ps.map((pt) => [x(new Date(pt.ts).getTime()), y(pt.p)]);
  return { line: linePath(pts), area: areaPath(pts, height) };
}

/** Diverging fill for a matrix cell: blue for +, red for −, strength by |mean| / maxAbs.
 * Returns a CSS colour using the tokens; a null cell is the neutral grey. */
export function divergingFill(cell, maxAbs) {
  if (!cell || cell.status !== "estimated" || !isNum(cell.mean)) return "var(--mid)";
  const t = Math.min(Math.abs(cell.mean) / (maxAbs || 1), 1);
  const pct = Math.round(18 + t * 62); // never fully saturated: text stays readable
  return `color-mix(in srgb, var(${cell.mean < 0 ? "--neg" : "--pos"}) ${pct}%, var(--surface))`;
}

/** Event labels along the top of a chart (phase 5e): ``items`` [{x, label, ...}] in pixels; a
 * label that would overlap the previous kept one is dropped. Each kept item gets ``anchor``
 * ("start" near the left edge, "end" near the right, else "middle"). Pure. */
export function placeLabels(items, { left, right, charW = 5.6, gap = 8 } = {}) {
  const out = [];
  let lastRight = -Infinity;
  for (const it of [...(items || [])].sort((a, b) => a.x - b.x)) {
    if (!(it.x >= left && it.x <= right)) continue;
    const w = String(it.label).length * charW;
    let anchor = "middle";
    let a = it.x - w / 2;
    if (a < left) { anchor = "start"; a = it.x; }
    if (a + w > right) { anchor = "end"; a = it.x - w; }
    if (a < lastRight + gap) continue;
    out.push({ ...it, anchor });
    lastRight = a + w;
  }
  return out;
}

/** A curved link between two boxes (right edge of one to the left edge of the next). */
export function linkPath(x1, y1, x2, y2) {
  const dx = Math.max((x2 - x1) / 2, 12);
  return `M${r2(x1)},${r2(y1)}C${r2(x1 + dx)},${r2(y1)} ${r2(x2 - dx)},${r2(y2)} ${r2(x2)},${r2(y2)}`;
}
