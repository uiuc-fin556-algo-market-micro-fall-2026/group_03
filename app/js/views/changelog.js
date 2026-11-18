// Changelog (phase 5c, mockup v2-changelog): material changes only: before -> after, trigger, why.
import { add, h } from "../dom.js";
import { arrows, day, effect, interval, statusText, targetLabel } from "../format.js";

function nums(n) {
  if (!n) return h("span", { class: "muted" }, "new");
  if (n.status !== "estimated") return h("span", { class: "null-text" }, statusText(n.status));
  return h("span", { class: n.mean < 0 ? "neg" : "pos" }, effect(n.mean));
}

export async function render(root, ctx) {
  const body = await ctx.get(`/scenarios/${ctx.scenarioId}/changelog`, { run: ctx.run.run_id, as_of: ctx.asOf }, { signal: ctx.signal });
  const rows = [];
  for (const e of [...body.entries].reverse()) {
    for (const c of e.changes.filter((x) => x.kind === "material")) {
      rows.push(h("article", { class: "chg", dataset: { entry: e.id, createdAt: e.created_at } },
        h("time", { datetime: e.created_at }, day(e.created_at)),
        h("div", {},
          h("div", { class: "chg-title" }, h("span", { class: "mono" }, targetLabel(c.target_id)), ` · ${(e.trigger && e.trigger.kind || "").replace(/_/g, " ")}`),
          h("div", { class: "chg-nums" }, nums(c.old), " → ", nums(c.new),
            c.new.status === "estimated" ? h("span", { class: "muted" }, `  ${Math.round(c.new.ci_level * 100)}% ${interval(c.new.ci_low, c.new.ci_high)}`) : null),
          h("p", { class: "chg-why" }, arrows(e.why)),
          h("p", { class: "small muted", style: { marginTop: "6px" } },
            `${(e.trigger && e.trigger.summary) || ""} · written by ${e.written_by} · `,
            h("a", { href: "#", onclick: (ev) => { ev.preventDefault(); ctx.nav("graph", { target: targetLabel(c.target_id) }); } }, "evidence graph")))));
    }
  }
  add(root, 
    h("div", { class: "view-head" }, h("h1", {}, "Changelog"),
      h("p", {}, "Only material changes get an entry: the trigger, what changed, and why. Probability-only updates are re-weighted by code with no LLM calls.")),
    h("section", { class: "card" }, rows.length ? rows : h("p", { class: "empty" }, "No material change yet at this time.")),
  );
}
