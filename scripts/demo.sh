#!/usr/bin/env bash
# Class demo in one command (phase 5): build (or reuse) the demo run, start the web app and print
# a short guided path through the screens. No LLM calls, no network, no .env needed.
#
#   scripts/demo.sh                 # inside the dev container, from the repo root
#   REBUILD=1 scripts/demo.sh       # rebuild the demo run first
#   HOST=0.0.0.0 scripts/demo.sh    # the scripts/dev.sh route (its published port needs 0.0.0.0)
#   PORT=8001 scripts/demo.sh       # another port
#
# The app listens on HOST:PORT inside the container (default 127.0.0.1:8000; VS Code forwards it).
# It answers only requests addressed to localhost or 127.0.0.1 (harness/api/security.py).
# Stop it with Ctrl-C. Everything it writes is under runs/demo/ (git-ignored).
set -euo pipefail

cd "$(dirname "$0")/.."
HOST="${HOST:-127.0.0.1}"
PORT="${PORT:-8000}"
RUN="api_test"
BASE="http://localhost:${PORT}/"
Q="run=${RUN}"

if [[ "${REBUILD:-0}" == "1" ]]; then
  uv run python scripts/build_demo_run.py --force
else
  uv run python scripts/build_demo_run.py
fi

cat <<EOF

  Demo: a synthetic two-day replay (three contracts, four companies), no LLM calls.
  Open ${BASE} in your browser, then follow this path (about 4 minutes):

  1. Overview          ${BASE}#overview?${Q}&as_of=2026-11-03T12:00:00Z
     Market odds are the input; each company's expected effect is a belief curve with its
     80% band. Drag the time scrubber at the top: nothing from after that time is shown.
  2. What-if matrix    ${BASE}#matrix?${Q}
     If this outcome happens, how does this company move? Click a cell for its evidence.
     Blank evidence reads "no detectable effect", never 0.
  3. Pick the winners  ${BASE}#picks?${Q}&as_of=2026-11-03T12:00:00Z
     Choose Yes / No per contract and watch every company's effect update (math in code).
  4. Evidence graph    ${BASE}#graph?${Q}&target=SYN_ENRG
     Sources -> claims -> estimates -> forecast; click a box for its quote or arithmetic.
  5. Evidence          ${BASE}#evidence?${Q}
     Every claim with its exact quote highlighted in the source text.
  6. AI reasoning      ${BASE}#reasoning?${Q}
     What woke up, why (the orchestrator's own words), and what it cost.
  7. Compare dates     ${BASE}#compare?${Q}&from=2026-11-03T09:00:00Z
     Belief then (dashed) and now (filled), and why it changed.
  8. Present           ${BASE}#present?${Q}
     Replays the run from its start with captions written by code. Exit returns here.

  The app listens on ${HOST}:${PORT} inside the container. Ctrl-C stops it.

EOF
exec uv run python scripts/api.py --runs-dir runs/demo --host "${HOST}" --port "${PORT}"
