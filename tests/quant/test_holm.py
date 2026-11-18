"""holm(): Holm-Bonferroni step-down adjusted p-values (session 4g). Known answers."""

from __future__ import annotations

import pytest

from harness.quant.holm import holm


def test_known_adjusted_values() -> None:
    # p sorted: 0.01, 0.02, 0.03, 0.04 with m = 4 -> 0.04, 0.06, 0.06 (monotone), 0.06
    r = holm({"a": 0.03, "b": 0.01, "c": 0.04, "d": 0.02}, alpha=0.05)
    assert r["b"].adjusted == pytest.approx(0.04) and r["b"].rank == 1 and r["b"].rejected
    assert r["d"].adjusted == pytest.approx(0.06) and not r["d"].rejected
    assert r["a"].adjusted == pytest.approx(0.06) and r["c"].adjusted == pytest.approx(0.06)
    assert {x.family_size for x in r.values()} == {4}


def test_step_down_stops_at_the_first_failure() -> None:
    # 0.001 * 3 = 0.003 rejected; 0.04 * 2 = 0.08 not; 0.045 not (even though 0.045 * 1 < 0.05)
    r = holm({"a": 0.001, "b": 0.04, "c": 0.045}, alpha=0.05)
    assert [r[k].rejected for k in "abc"] == [True, False, False]
    assert r["c"].adjusted == pytest.approx(0.08)  # monotone: never below an earlier one


def test_one_member_is_the_raw_test_and_ties_keep_input_order() -> None:
    assert holm({"x": 0.049}, alpha=0.05)["x"].rejected
    r = holm({"a": 0.01, "b": 0.01}, alpha=0.05)
    assert (r["a"].rank, r["b"].rank) == (1, 2) and r["a"].adjusted == r["b"].adjusted == 0.02


def test_adjusted_values_are_capped_at_one_and_empty_is_empty() -> None:
    assert holm({"a": 0.6, "b": 0.7}, alpha=0.05)["b"].adjusted == 1.0
    assert holm({}, alpha=0.05) == {}


# ------------------------------------------------------------------ BH (post-hoc sensitivity only)


def test_benjamini_hochberg_known_values() -> None:
    from harness.quant.holm import benjamini_hochberg

    # sorted 0.01, 0.02, 0.03, 0.04, m = 4: m/i * p = 0.04, 0.04, 0.04, 0.04 -> all rejected
    r = benjamini_hochberg({"a": 0.03, "b": 0.01, "c": 0.04, "d": 0.02}, alpha=0.05)
    assert all(x.rejected for x in r.values())
    assert [r[k].adjusted for k in "bdac"] == pytest.approx([0.04, 0.04, 0.04, 0.04])
    # step-up: 0.001, 0.04, 0.045 (m=3): 0.003, 0.06, 0.045 -> monotone from the top 0.003, 0.045,
    # 0.045: all three rejected (Holm rejects only the first)
    r = benjamini_hochberg({"a": 0.001, "b": 0.04, "c": 0.045}, alpha=0.05)
    assert [r[k].rejected for k in "abc"] == [True, True, True]
    assert r["b"].adjusted == pytest.approx(0.045) and r["a"].adjusted == pytest.approx(0.003)
    assert benjamini_hochberg({}, alpha=0.05) == {}
