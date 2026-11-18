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
  constructor(status, detail, code = null) {
    super(`${status}: ${detail}`);
    this.status = status;
    this.detail = detail;
    this.code = code;
  }
}

/** What a view shows when it can't load: a title and the server's words. Pure. */
export function errorText(e) {
  if (e instanceof ApiError && e.code === "old_run") {
    return { kind: "old_run", title: "This run was made by an older version", text: e.detail };
  }
  const text = e instanceof ApiError ? e.detail : (e && e.message) || String(e);
  return { kind: "error", title: "This view could not be shown", text };
}

async function handle(r) {
  if (r.ok) return r.json();
  let detail = r.statusText;
  let code = null;
  try {
    const body = await r.json();
    detail = body.detail || detail;
    code = body.code || null;
  } catch {
    /* not JSON */
  }
  throw new ApiError(r.status, detail, code);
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
