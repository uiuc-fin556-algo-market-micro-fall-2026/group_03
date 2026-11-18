// The only place the frontend talks to the server (phase 5c). Everything goes through /api.
// State-changing calls send JSON (the server refuses anything else; docs/decisions.md threat model).

export const BASE = "/api";

/** "/api/scenarios/x/forecasts?as_of=..." with empty parameters left out. */
export function apiUrl(path, params = {}) {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== null && v !== "") q.set(k, String(v));
  }
  const s = q.toString();
  const clean = path.startsWith("/") ? path : `/${path}`;
  return `${BASE}${clean}${s ? `?${s}` : ""}`;
}

export class ApiError extends Error {
  constructor(status, detail) {
    super(`${status}: ${detail}`);
    this.status = status;
    this.detail = detail;
  }
}

async function handle(r) {
  if (r.ok) return r.json();
  let detail = r.statusText;
  try {
    detail = (await r.json()).detail || detail;
  } catch {
    /* not JSON */
  }
  throw new ApiError(r.status, detail);
}

export async function get(path, params, { signal } = {}) {
  return handle(await fetch(apiUrl(path, params), { signal, headers: { Accept: "application/json" } }));
}

export async function send(method, path, body = {}) {
  return handle(
    await fetch(apiUrl(path), {
      method,
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify(body),
    }),
  );
}
