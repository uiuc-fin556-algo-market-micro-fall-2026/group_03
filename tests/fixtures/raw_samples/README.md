# Raw samples for the recorded-data builder tests (phase 7b)

Tiny, made-up files in the shapes of the real raw sources (docs/data-sources.md). Synthetic only: no real
trades, prices or articles. `tests/data/recorded/conftest.py` copies them to a temp folder and zips `kalshi/` and
`equity/` the way the real downloads come. All times fall inside the mini dataset's window (from 2026-11-02 00:00
UTC), so the phase 1 contract tests can run on the built dataset.
