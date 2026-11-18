// URL hash <-> view state (phase 5c): "#matrix?as_of=2026-10-15T00:00:00Z&run=r1". Pure.

export const VIEWS = [
  "overview",
  "matrix",
  "picks",
  "compare",
  "graph",
  "evidence",
  "reasoning",
  "changelog",
  "scenario",
  "present",
];
const KEYS = ["run", "as_of", "from", "target", "cell", "filter", "claim", "picks"];

export function parseHash(hash) {
  const raw = String(hash || "").replace(/^#/, "");
  const [name, query = ""] = raw.split("?", 2);
  const view = VIEWS.includes(name) ? name : "overview";
  const params = {};
  for (const [k, v] of new URLSearchParams(query)) if (KEYS.includes(k) && v) params[k] = v;
  return { view, params };
}

export function buildHash(view, params = {}) {
  const v = VIEWS.includes(view) ? view : "overview";
  const q = new URLSearchParams();
  for (const k of KEYS) if (params[k] !== undefined && params[k] !== null && params[k] !== "") q.set(k, params[k]);
  const s = q.toString();
  return `#${v}${s ? `?${s}` : ""}`;
}
