# Phase 9 — A second scenario from a different domain (stretch)

Goal: prove the harness is generic. A scenario from a domain other than elections should run end to end with
**only new configuration and data**: a scenario YAML, a synthetic generator config (and later, recorded data), and
nothing new in `harness/` outside `harness/synthetic/`.

Sessions: **9a** pick the scenario + generalise the generator config → **9b** run it through phases 2–4 → **9c** write-up.

---

## 9a. Scenario and synthetic data

- Pick a non-election scenario with a prediction-market driver and clear targets. Examples to choose from:
  - a central-bank rate decision market → banks, homebuilders, real-estate trusts;
  - a regulatory approval market (e.g. a drug approval) → the sponsor and its competitors;
  - a trade or tariff decision market → importers and exporters in affected sectors.
  Write the choice and the reason in `docs/decisions.md`.
- Make the synthetic generator fully **config-driven**, if it isn't yet: drivers, jump days, factors, targets with
  planted effects (including nulls and a low-signal target), confounding shock days, entities and text templates
  all come from the config file. The midterm config must still produce byte-identical output after this change
  (regression test against the old hash).
- New config `harness/synthetic/configs/<scenario>_v1.yaml` and scenario `scenarios/<scenario>_synthetic.yaml`.

## 9b. Run it

- `make synth`, `make run-static`, `make replay` and `make score-math` on the new scenario, with no code changes.
- **Genericity rule:** if anything in `harness/` (outside `harness/synthetic/`) has to change for the new scenario
  to work, that is a **genericity bug**. Log it in `docs/decisions.md`, fix it generically (no `if scenario == …`),
  and add a test that would have caught it.
- The domain-word check from phase 1 still passes, extended with the new domain's words.

## 9c. Write-up

- `docs/genericity.md`: what the new scenario needed, every genericity bug found and how it was fixed, and the
  four-check results side by side with the midterm scenario.

## Acceptance checklist
- [ ] Second scenario chosen and logged.
- [ ] Generator fully config-driven; midterm output unchanged (hash test).
- [ ] New scenario passes the phase 4 math-tier checks over ≥ 20 seeds.
- [ ] Zero scenario-specific code in `harness/` outside `synthetic/`; every genericity bug logged with a test.
- [ ] `docs/genericity.md` written.

## Phase 9 summary
_(Claude Code fills this in when the phase is done.)_
