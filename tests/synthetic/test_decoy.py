"""7c v2: the decoy synthetic config (midterms_v1 plus a null that looks exposed)."""

from __future__ import annotations

from pathlib import Path

from harness.data.filestore import FileStoreAdapter
from harness.eval.truth_access import load_truth
from harness.synthetic.configs import CONFIGS, DECOY, MIDTERMS_V1, MIDTERMS_V1_DECOY
from harness.synthetic.generator import generate

V1_TICKERS = [
    "SYN_ENRG",
    "SYN_DEFN",
    "SYN_HLTH",
    "SYN_XXUT",
    "SYN_WEAK",
    "SYN_NUL1",
    "SYN_NUL2",
    "SYN_NUL3",
]


def test_midterms_v1_is_unchanged_and_the_decoy_is_appended() -> None:
    assert [t.ticker for t in MIDTERMS_V1.targets] == V1_TICKERS
    assert [t.ticker for t in MIDTERMS_V1_DECOY.targets] == [*V1_TICKERS, "SYN_DRIL"]
    assert CONFIGS["midterms_v1_decoy"] is MIDTERMS_V1_DECOY
    rest = MIDTERMS_V1_DECOY.model_dump(exclude={"name", "targets"})
    assert rest == MIDTERMS_V1.model_dump(exclude={"name", "targets"})


def test_the_decoy_looks_exposed_but_has_no_effect() -> None:
    enrg = next(t for t in MIDTERMS_V1.targets if t.ticker == "SYN_ENRG")
    assert DECOY.role == "null" and not any(DECOY.beta.values())
    assert DECOY.sector == enrg.sector and DECOY.lam == enrg.lam
    assert set(DECOY.exposures) == set(enrg.exposures)


def test_generated_truth_lists_the_decoy_as_null(tmp_path: Path) -> None:
    out = tmp_path / "decoy"
    generate(MIDTERMS_V1_DECOY, out)
    truth = load_truth(out)
    assert "SYN_DRIL" in truth.null_targets
    entity = FileStoreAdapter(out).entities.lookup("CO_SYN_DRIL", as_of=MIDTERMS_V1.end)
    assert entity is not None
