// Evidence (phase 5c, mockup v2-evidence): actor stance profiles; claim cards with the quoted span
// highlighted inside the source text, source URL, published and retrieved times, confidence.
// Rejected claims (failed source check) and refused ones (never stored) stay visible, in red.
import { add, h, highlighted } from "../dom.js";
import { claimChips, day, dayTime, initials } from "../format.js";
import { buildHash } from "../router.js";
import { driverClass } from "../svg.js";
import { canAct, flagOf } from "../operator.js";
import { flagControl } from "../panels/operator.js";

const AVATAR_COLORS = ["var(--d1)", "var(--d2)", "var(--d3)", "var(--brand)", "var(--warn)", "var(--ink-2)"];

/** A stable colour from a name (never from any affiliation). */
function avatarColor(name) {
  let n = 0;
  for (const ch of String(name)) n = (n * 31 + ch.charCodeAt(0)) >>> 0;
  return AVATAR_COLORS[n % AVATAR_COLORS.length];
}

/** The source text around the quoted span (the whole text when short). */
function excerpt(text, span, radius = 260) {
  if (!span) return { text: text.slice(0, radius * 2), span: null };
  const a = Math.max(0, span.start - radius);
  const b = Math.min(text.length, span.end + radius);
  const lead = a > 0 ? "…" : "";
  const shifted = { start: span.start - a + lead.length, end: span.end - a + lead.length };
  return { text: lead + text.slice(a, b) + (b < text.length ? "…" : ""), span: shifted };
}

export async function render(root, ctx) {
  const q = { run: ctx.run.run_id, as_of: ctx.asOf };
  const body = await ctx.get(`/scenarios/${ctx.scenarioId}/claims`, q, { signal: ctx.signal });
  const sourceIds = [...new Set(body.claims.map((c) => c.claim.source_id).filter((id) => !id.startsWith("mev_")))];
  const sources = Object.fromEntries((await Promise.all(sourceIds.map((id) =>
    ctx.get(`/sources/${encodeURIComponent(id)}`, q, { signal: ctx.signal }).then((s) => [id, s]).catch(() => [id, null])))));
  const actorName = Object.fromEntries(body.actors.map((a) => [a.id, a.name]));
  const live = canAct(ctx.status);
  const op = live ? await ctx.get(`/runs/${ctx.run.run_id}/operator`, {}, { signal: ctx.signal }).catch(() => null) : null;
  const flagging = op && op.accepting ? (cl) => flagControl(ctx, cl.id, flagOf(op.flags, cl.id)) : null;
  const filter = ctx.params.filter || "all";
  const chips = [["all", "All"], ...body.actors.map((a) => [a.id, a.name]), ["rejected", "Rejected"]];
  const keep = (c) => filter === "all" || (filter === "rejected" ? c.status === "rejected" : c.claim.about.includes(filter));
  const claims = body.claims.filter(keep);
  const refused = filter === "all" || filter === "rejected" ? body.refused
    : body.refused.filter((x) => (x.about || []).includes(filter));

  add(root, 
    h("div", { class: "view-head" }, h("h1", {}, "Evidence"),
      h("p", {}, "Every number traces back to a claim, and every claim carries its exact quote, its source and when it was retrieved. Claims that fail review stay visible, marked as rejected.")),
    h("div", { class: "grid cols-4" }, body.actors.map((a) => {
      const n = body.claims.filter((c) => c.claim.about.includes(a.id)).length;
      const stance = a.stances[0];
      return h("section", { class: "card actor", dataset: { actor: a.id } },
        h("div", { class: "actor-top" },
          h("span", { class: "avatar", style: { "--av": avatarColor(a.name) }, "aria-hidden": "true" }, initials(a.name)),
          h("div", {}, h("b", {}, a.name), h("div", { class: "small muted" }, a.kind))),
        h("p", { class: stance ? null : "muted" }, stance ? `${stance.topic}: ${stance.position}` : "No sourced stance yet"),
        h("span", { class: "small muted" }, `${n} claim${n === 1 ? "" : "s"}`));
    })),
    h("div", { class: "chips", role: "group", "aria-label": "Filter claims", style: { marginTop: "18px" } },
      chips.map(([key, label]) => h("button", { class: "chip", type: "button", "aria-pressed": String(key === filter),
        onclick: () => ctx.nav("evidence", { filter: key === "all" ? "" : key }) }, label))),
    claims.length || refused.length
      ? h("div", { class: "grid cols-3" },
        claims.map((c) => claimCard(c, sources[c.claim.source_id], actorName, flagging, ctx)),
        refused.map((x) => refusedCard(x, actorName)))
      : h("p", { class: "card empty" }, "No claims yet at this time."),
  );
}

/** Drivers and targets the claim is about (from the estimates citing it), as links. */
function chips(cells, ctx) {
  const { drivers, targets } = claimChips(cells, ctx.driverIds || []);
  if (!drivers.length && !targets.length) return null;
  const q = { run: ctx.run.run_id, as_of: ctx.asOf };
  return h("div", { class: "claim-chips" },
    drivers.map((d) => h("a", { class: ["chip-link", driverClass(d.index)], href: buildHash("matrix", { ...q, cell: d.cell }), title: "Open the cell in the what-if matrix" },
      h("span", { class: "swatch" }), `${d.contract}${d.outcome ? ` ${d.outcome}` : ""}`)),
    targets.map((t) => h("a", { class: "chip-link target", href: buildHash("graph", { ...q, target: t.label }), title: "Open its evidence graph" }, t.label)));
}

function claimCard(c, src, actorName, flagging = null, ctx = null) {
  const cl = c.claim;
  const rejected = c.status === "rejected";
  const ex = src ? excerpt(src.text, (src.claims.find((x) => x.claim_id === cl.id) || {}).span) : null;
  return h("article", { class: ["card", "claim-card", rejected ? "rejected" : null], dataset: { claim: cl.id, createdAt: cl.created_at } },
    h("div", { class: "claim-top" }, h("span", { class: "tag" }, cl.id.replace(/^clm_/, "")),
      h("span", { class: "conf" }, "confidence", h("span", { class: "bar" }, h("span", { style: { width: `${cl.confidence * 100}%` } })),
        h("span", { class: "num" }, cl.confidence.toFixed(2)))),
    rejected ? h("p", { class: "rejected-note" }, `Rejected: ${(c.rejected_because || []).join("; ")}`) : null,
    h("div", { class: "quote" }, ex ? highlighted(ex.text, ex.span) : ["“", h("mark", { class: "hl" }, cl.quoted_span), "”"]),
    h("p", { class: "small" }, cl.text),
    h("div", { class: "claim-meta" },
      cl.about.map((a) => h("span", {}, actorName[a] || a)),
      c.source && c.source.source_type ? h("span", {}, c.source.source_type) : null,
      h("span", {}, `published ${day(cl.published_at)}`),
      h("span", {}, `retrieved ${dayTime(cl.retrieved_at, false)}`),
      h("span", {}, `cited by ${c.cited_by.length} estimate${c.cited_by.length === 1 ? "" : "s"}`)),
    h("div", { class: "claim-url" }, cl.source_url),
    ctx ? chips(c.cells, ctx) : null,
    flagging ? flagging(cl) : null,
  );
}

function refusedCard(x, actorName) {
  return h("article", { class: ["card", "claim-card", "rejected"], dataset: { refused: x.attempted_at } },
    h("div", { class: "claim-top" }, h("span", { class: "tag" }, "refused"), h("span", {}, dayTime(x.attempted_at))),
    h("p", { class: "rejected-note" }, `Never stored: ${x.reason}`),
    x.quoted_span ? h("div", { class: "quote" }, "“", x.quoted_span, "”") : null,
    x.text ? h("p", { class: "small" }, x.text) : null,
    h("div", { class: "claim-meta" }, (x.about || []).map((a) => h("span", {}, actorName[a] || a)),
      x.source_id ? h("span", {}, `source ${x.source_id}`) : null, x.agent_id ? h("span", {}, x.agent_id) : null),
  );
}
