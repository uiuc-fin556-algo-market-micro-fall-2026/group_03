"""The read API (phase-5.md §5a): FastAPI routes over the run stores. Routes only; the reads are
in :mod:`harness.api.queries` and :mod:`harness.api.graph`.

``create_app(runs_root, open_data)``: ``open_data(dataset_dir)`` returns an object implementing
the data interfaces (``harness/data/interfaces.py``) for a run's dataset; the caller builds it
(``scripts/api.py``), so this package never imports an adapter (CLAUDE.md rule 1). The data
endpoints check that the dataset is the one the run recorded.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from harness.api import queries
from harness.api.models import (
    ForecastList,
    MatrixOut,
    ScenarioDetail,
    ScenarioList,
    ScenarioSummary,
)
from harness.api.runs import ApiError, RunRegistry, read_at
from harness.data.interfaces import DataSource

OpenData = Callable[[Path], DataSource]

# Every route serialises without None values: what does not exist is absent (null is a result).
NO_NONE: dict[str, Any] = {"response_model_exclude_none": True}


def create_app(runs_root: Path, open_data: OpenData | None = None) -> FastAPI:
    registry = RunRegistry(runs_root)
    app = FastAPI(title="Research harness API", version="0.5a", docs_url="/docs")
    app.state.registry = registry
    app.state.open_data = open_data

    @app.exception_handler(ApiError)
    async def _api_error(request: Request, exc: ApiError) -> JSONResponse:
        return JSONResponse(status_code=exc.status, content={"detail": exc.detail})

    @app.get("/scenarios", response_model=ScenarioList, **NO_NONE)
    def list_scenarios() -> ScenarioList:
        by_id: dict[str, list[Any]] = {}
        for info in registry.runs():
            by_id.setdefault(info.scenario_id, []).append(info)
        out: list[ScenarioSummary] = []
        for sid, runs in sorted(by_id.items()):
            runs.sort(key=lambda r: (r.created_at, r.run_id), reverse=True)
            out.append(queries.scenario_summary(registry, sid, runs))
        return ScenarioList(scenarios=out)

    @app.get("/scenarios/{scenario_id}", response_model=ScenarioDetail, **NO_NONE)
    def get_scenario(
        scenario_id: str, run: str | None = None, as_of: str | None = None
    ) -> ScenarioDetail:
        r = read_at(registry, registry.for_scenario(scenario_id, run), as_of)
        return queries.scenario_detail(r)

    @app.get("/scenarios/{scenario_id}/forecasts", response_model=ForecastList, **NO_NONE)
    def get_forecasts(
        scenario_id: str,
        run: str | None = None,
        as_of: str | None = None,
        target: str | None = None,
    ) -> ForecastList:
        """The current version of every target's forecast at ``as_of`` (with its shape)."""
        r = read_at(registry, registry.for_scenario(scenario_id, run), as_of)
        return queries.forecasts(r, target)

    @app.get("/scenarios/{scenario_id}/matrix", response_model=MatrixOut, **NO_NONE)
    def get_matrix(scenario_id: str, run: str | None = None, as_of: str | None = None) -> MatrixOut:
        """Outcome x target cells at ``as_of``; a null cell has a status and no mean."""
        r = read_at(registry, registry.for_scenario(scenario_id, run), as_of)
        return queries.matrix(r)

    return app
