"""Screenshots of every screen for the visual review against docs/mockups/v2-*.png (phase 5c).

    uv run python scripts/screenshots.py --run-id <run_id> [--runs-dir runs] [--as-of ISO]
        [--out runs/screens] [--port 8765]

Serves the web app over ``--runs-dir`` on localhost, opens each of the ten screens in headless
Chromium (Playwright; installed in the dev container image) in light and dark mode at desktop
(1440 px) and phone (390 px) width, and saves ``<out>/<run_id>/<screen>-<theme>-<size>.png``
(``runs/`` is git-ignored). Present mode is captured a few seconds into its playback. Prints the
paths; makes no LLM calls and writes nothing to the run.
"""

from __future__ import annotations

import argparse
import sys
import threading
import time
from collections.abc import Sequence
from pathlib import Path
from urllib.parse import quote

import uvicorn

from harness.api.security import allowed_hosts
from harness.api.web import create_web_app
from harness.data.filestore import FileStoreAdapter
from harness.data.interfaces import DataSource

SCREENS = (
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
)
SIZES = {"desktop": (1440, 1000), "phone": (390, 844)}
THEMES = ("light", "dark")


def open_data(dataset: Path) -> DataSource:
    return FileStoreAdapter(dataset)


def serve(runs_dir: Path, port: int) -> uvicorn.Server:
    app = create_web_app(runs_dir, open_data, hosts=allowed_hosts(port))
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    threading.Thread(target=srv.run, daemon=True).start()
    deadline = time.monotonic() + 30
    while not srv.started:
        if time.monotonic() > deadline:
            raise SystemExit("the app did not start")
        time.sleep(0.05)
    return srv


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--run-id", required=True)
    ap.add_argument("--runs-dir", type=Path, default=Path("runs"))
    ap.add_argument("--as-of", help="the scrubber time (default: the run's clock)")
    ap.add_argument("--out", type=Path, default=Path("runs/screens"))
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument(
        "--picks",
        help='picks for the "Pick the winners" screen, e.g. HOUSE_D:yes,GOV_XX:no (default none)',
    )
    ap.add_argument("--picks-target", help="the target opened on that screen, e.g. SYN_ENRG")
    args = ap.parse_args(argv)
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("playwright is not installed (it comes with the dev container image; see SETUP.md)")
        return 2
    srv = serve(args.runs_dir, args.port)
    out = args.out / args.run_id
    out.mkdir(parents=True, exist_ok=True)
    base = f"http://localhost:{args.port}/"
    errors: list[str] = []
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for theme in THEMES:
                for size, (w, hgt) in SIZES.items():
                    page = browser.new_context(
                        viewport={"width": w, "height": hgt}, color_scheme=theme
                    ).new_page()
                    page.on("pageerror", lambda e: errors.append(str(e)))
                    page.on(
                        "console",
                        lambda m: errors.append(m.text) if m.type == "error" else None,
                    )
                    for screen in SCREENS:
                        q = f"run={quote(args.run_id)}"
                        if args.as_of:
                            q += f"&as_of={quote(args.as_of)}"
                        if screen == "picks" and args.picks:
                            q += f"&picks={quote(args.picks)}"
                        if screen == "picks" and args.picks_target:
                            q += f"&target={quote(args.picks_target)}"
                        page.goto(f"{base}#{screen}?{q}")
                        page.wait_for_selector(f'[data-view="{screen}"]', timeout=30_000)
                        page.wait_for_load_state("networkidle")
                        page.wait_for_timeout(3000 if screen == "present" else 400)
                        path = out / f"{screen}-{theme}-{size}.png"
                        page.screenshot(path=str(path), full_page=screen != "present")
                        print(path)
                    page.context.close()
            browser.close()
    finally:
        srv.should_exit = True
    if errors:
        print("browser errors:", *sorted(set(errors)), sep="\n  ", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
