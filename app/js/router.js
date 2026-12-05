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
  "setup",
  "present",
];
const KEYS = ["run", "as_of", "from", "target", "cell", "filter", "claim", "picks"];

// Old names that still open their view (links saved before a rename).
const ALIASES = { scenario: "setup" };

export function parseHash(hash) {
  const raw = String(hash || "").replace(/^#/, "");
  const [given, query = ""] = raw.split("?", 2);
  const name = ALIASES[given] || given;
  const view = VIEWS.includes(name) ? name : "overview";
  const params = {};
  for (const [k, v] of new URLSearchParams(query)) if (KEYS.includes(k) && v) params[k] = v;
  return { view, params };
}

/** The run to open: the one the URL names, else the server's default run, else the first. */
export function pickRun(runs, wanted, fallback) {
  return (
    runs.find((r) => r.run_id === wanted) ||
    runs.find((r) => r.run_id === fallback) ||
    runs[0]
  );
}

export function buildHash(view, params = {}) {
  const v = VIEWS.includes(view) ? view : "overview";
  const q = new URLSearchParams();
  for (const k of KEYS) if (params[k] !== undefined && params[k] !== null && params[k] !== "") q.set(k, params[k]);
  const s = q.toString();
  return `#${v}${s ? `?${s}` : ""}`;
}
