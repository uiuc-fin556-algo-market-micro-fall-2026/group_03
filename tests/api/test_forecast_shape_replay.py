"""Safeguard for the forecast shape (docs/decisions.md "Forecast shape"), on a whole replay.

With ``analysis.forecast_shape`` on or off, the two run stores are identical once the forecasts'
``shape`` key is removed: every forecast number, every version, every changelog entry and log row.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from api_run import SCENARIO_ID, api_replay, config

import harness.store.digest as digest
from harness.core.models import Forecast
from harness.store import RunStore


def _digest_without_shape(path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    clean = digest._clean

    def without_shape(table: str, body: dict[str, Any]) -> dict[str, Any]:
        out = clean(table, body)
        if table == "forecasts":
            out.pop("shape", None)
        return out

    with monkeypatch.context() as m:
        m.setattr(digest, "_clean", without_shape)
        with RunStore.open(path, scenario_id=SCENARIO_ID) as s:
            return digest.store_digest(s)


def test_shape_on_or_off_gives_the_same_store(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    on = api_replay(tmp_path / "on" / "run", cfg=config(forecast_shape=True))
    off = api_replay(tmp_path / "off" / "run", cfg=config(forecast_shape=False))
    assert on.digest != off.digest  # the full digest sees the stored shapes
    a = _digest_without_shape(on.run_dir / "store.sqlite", monkeypatch)
    b = _digest_without_shape(off.run_dir / "store.sqlite", monkeypatch)
    assert a == b

    with RunStore.open(on.run_dir / "store.sqlite", scenario_id=SCENARIO_ID) as s:
        versions = [v for f in s.objects.query(Forecast) for v in s.objects.history(f.id)]
    estimated = [v for v in versions if isinstance(v, Forecast) and v.status == "estimated"]
    assert estimated and all(v.shape is not None for v in estimated)
    assert all(v.shape is None for v in versions if isinstance(v, Forecast) and v not in estimated)
