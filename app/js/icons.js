// Line icons for the rail (phase 5c), drawn as small SVG paths (24 x 24, stroke = currentColor).
import { s } from "./dom.js";

const PATHS = {
  overview: ["M4 20V10", "M10 20V4", "M16 20v-7", "M3 20h18"],
  matrix: ["M4 4h16v16H4z", "M4 10h16", "M4 15h16", "M10 4v16", "M15 4v16"],
  picks: ["M9 11l3 3 8-8", "M20 12v7a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1h11"],
  compare: ["M4 5h7v14H4z", "M13 5h7v14h-7z", "M6 9h3", "M15 9h3", "M6 13h3", "M15 13h3"],
  graph: ["M6 6m-2 0a2 2 0 1 0 4 0a2 2 0 1 0-4 0", "M18 12m-2 0a2 2 0 1 0 4 0a2 2 0 1 0-4 0",
    "M6 18m-2 0a2 2 0 1 0 4 0a2 2 0 1 0-4 0", "M8 6c5 0 4 6 8 6", "M8 18c5 0 4-6 8-6"],
  evidence: ["M6 3h9l4 4v14H6z", "M15 3v4h4", "M9 12h7", "M9 16h7"],
  reasoning: ["M3 12h4l2-5 4 10 2-5h6"],
  changelog: ["M12 12m-9 0a9 9 0 1 0 18 0a9 9 0 1 0-18 0", "M12 7v5l3 2"],
  scenario: ["M4 7h10", "M18 7h2", "M4 17h4", "M12 17h8", "M16 7m-2 0a2 2 0 1 0 4 0a2 2 0 1 0-4 0",
    "M10 17m-2 0a2 2 0 1 0 4 0a2 2 0 1 0-4 0"],
  present: ["M3 4h18v12H3z", "M8 20h8", "M12 16v4"],
  play: ["M8 5l11 7-11 7z"],
  pause: ["M8 5v14", "M16 5v14"],
  prev: ["M15 6l-6 6 6 6"],
  next: ["M9 6l6 6-6 6"],
  check: ["M5 12l4 4 10-10"],
  cross: ["M6 6l12 12", "M18 6L6 18"],
  warn: ["M12 3l10 18H2z", "M12 10v4", "M12 17v.5"],
  pulse: ["M3 12h4l2-5 4 10 2-5h6"],
  minus: ["M6 12h12"],
  dot: ["M12 12m-3 0a3 3 0 1 0 6 0a3 3 0 1 0-6 0"],
};

export function icon(name, cls = "icon") {
  return s(
    "svg",
    { class: cls, viewBox: "0 0 24 24", "aria-hidden": "true", focusable: "false" },
    (PATHS[name] || PATHS.dot).map((d) => s("path", { d })),
  );
}
