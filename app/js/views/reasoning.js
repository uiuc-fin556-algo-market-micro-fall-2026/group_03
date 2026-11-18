// AI reasoning (phase 5c, mockup v2-ai-reasoning): each event, the orchestrator's reason in its own
// words (the directive reason), then router, directives, roles, verifier gates and tokens.
import { add, h } from "../dom.js";
import { dayTime, eventCount, tokens } from "../format.js";
import { icon } from "../icons.js";
import { eventText } from "../captions.js";
import { operatorCard } from "../panels/operator.js";

const TITLES = {
  market_move: "Market move",
  new_source: "New source",
  heartbeat: "Scheduled sweep",
  user_edit: "Scenario edited",
  resolution: "Resolution",
};
const ROLE_NAMES = {
  stance_researcher: "Stance researcher",
  impact_analyst: "Impact analyst",
  market_attributor: "Market attributor",
  reasoning_reviewer: "Verifier panel",
  independent_analyst: "Independent analyst",
  planner: "Planner",
  reporter: "Reporter",
  orchestrator: "Orchestrator",
};

function byRole(calls) {
  const out = {};
  for (const c of calls) {
    const r = (out[c.role] ||= { n: 0, tin: 0, tout: 0, failed: 0, tools: {} });
    r.n += 1;
    r.tin += c.tokens_in || 0;
    r.tout += c.tokens_out || 0;
    if (c.ok === false) r.failed += 1;
  }
  return out;
}

function episode(step, ev) {
  const e = ev.event;
  const reason = ev.directives.find((d) => d.reason && d.kind !== "noop") || ev.directives.find((d) => d.reason);
  const bad = ev.reviews.some((r) => r.outcome !== "accepted") || ev.directives.some((d) => d.status === "rejected");
  const llm = byRole(step.llm_calls);
  const tools = {};
  for (const t of step.tool_calls) {
    const r = (tools[t.role] ||= { n: 0, failed: 0, names: new Set() });
    r.n += 1;
    if (!t.ok) r.failed += 1;
    r.names.add(t.tool);
  }
  const items = [];
  for (const rt of ev.routes) {
    items.push(["Router", `${rt.status}${rt.merged_into ? ` into ${rt.merged_into}` : ""}${rt.reason ? ` · ${rt.reason}` : ""}${rt.tags.length ? ` · ${rt.tags.join(", ")}` : ""}`, null]);
  }
  for (const d of ev.directives) {
    items.push(["Orchestrator", h("span", {}, "directive ", h("code", {}, `${d.kind}${d.instance_id ? ` ${d.instance_id}` : ""}`),
      d.status === "rejected" ? h("span", { class: "rejected-note" }, ` rejected: ${(d.errors || []).join("; ")}`) : null,
      ` · ${d.source}`), null]);
  }
  for (const [role, r] of Object.entries(tools)) {
    items.push([ROLE_NAMES[role] || role, `${r.n} tool call${r.n === 1 ? "" : "s"} (${[...r.names].join(", ")})${r.failed ? ` · ${r.failed} refused` : ""}`,
      llm[role] ? tokens(llm[role].tin + llm[role].tout) : "code"]);
  }
  for (const [role, r] of Object.entries(llm)) {
    if (!tools[role]) items.push([ROLE_NAMES[role] || role, `${r.n} LLM call${r.n === 1 ? "" : "s"}${r.failed ? ` · ${r.failed} failed` : ""}`, tokens(r.tin + r.tout)]);
  }
  for (const rv of ev.reviews) {
    const g = Object.values(rv.gates);
    const passed = g.filter((x) => x === "pass").length;
    items.push(["Verifier panel", h("span", {}, h("span", { class: rv.outcome === "accepted" ? "dir-up" : "dir-down" }, `${passed}/${g.length} gates passed`),
      ` · ${rv.outcome}${rv.reasons.length ? ` · ${rv.reasons.join("; ")}` : ""}`), rv.llm_calls ? `${rv.llm_calls} LLM` : "code"]);
  }
  return h("article", { class: "episode", dataset: { event: e.id, createdAt: e.created_at } },
    h("div", { class: ["episode-icon", bad ? "warn" : null], "aria-hidden": "true" }, icon(bad ? "warn" : "pulse")),
    h("div", {},
      h("div", { class: "episode-title" }, episodeTitle(e), h("time", { datetime: e.occurred_at }, dayTime(e.occurred_at))),
      reason ? h("div", { class: "reason" }, h("b", {}, "Orchestrator: "), `“${reason.reason}”`) : null,
      h("ul", { class: "steps" }, items.map(([who, what, cost]) =>
        h("li", {}, h("span", { class: "who" }, who), h("span", { class: "ink2" }, what), cost ? h("span", { class: "cost" }, cost) : null)))));
}

/** "Scenario edited: also look at …": the kind's title once, even when the event's own text
 * already starts with it. */
function episodeTitle(e) {
  const p = e.payload || {};
  if (p.operator) return `Operator action: ${String(p.description || "").replace(/^Operator /, "")}`;
  const prefix = `${TITLES[e.kind] || e.kind}: `;
  const text = eventText(e).replace(/\.$/, "");
  return text.startsWith(prefix) ? text : prefix + text;
}

export async function render(root, ctx) {
  const q = { run: ctx.run.run_id, as_of: ctx.asOf };
  const [act, esc] = await Promise.all([
    ctx.get(`/scenarios/${ctx.scenarioId}/activity`, q, { signal: ctx.signal }),
    ctx.get("/escalations", q, { signal: ctx.signal }),
  ]);
  const episodes = [];
  for (const step of [...act.steps].reverse()) {
    for (const ev of step.events) episodes.push(episode(step, ev));
  }
  const b = act.budget;
  add(root, 
    h("div", { class: "view-head" }, h("h1", {}, "How the AI thought"),
      h("p", {}, "What woke up, why, and what it cost. Market moves go to the attributor; new sources go to the stance researcher for that person.")),
    await operatorCard(ctx),
    esc.escalations.length ? h("section", { class: "card", style: { marginBottom: "16px" } },
      h("div", { class: "card-head" }, h("h2", {}, "Escalation queue"), h("span", { class: "pill warn" }, `${esc.escalations.length} open`)),
      esc.escalations.map((x) => h("p", { class: "small", dataset: { escalation: x.id } }, h("b", {}, dayTime(x.created_at)), ` · ${x.reason}`))) : null,
    h("section", { class: "card" },
      h("div", { class: "card-head" }, h("h2", {}, "Timeline"),
        h("span", { class: "small muted num" },
          `${eventCount(act.steps)} event${eventCount(act.steps) === 1 ? "" : "s"} · ${b.used_llm_calls} LLM calls · ${tokens(b.used_tokens)} so far (setup pass included)`)),
      episodes.length ? episodes : h("p", { class: "empty" }, "Nothing has happened yet at this time.")),
  );
}
