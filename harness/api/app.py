"""The read API (phase-5.md §5a): FastAPI routes over the run stores. Routes only; the reads are
in :mod:`harness.api.queries` and :mod:`harness.api.graph`.

``create_app(runs_root, open_data)``: ``open_data(dataset_dir)`` returns an object implementing
the data interfaces (``harness/data/interfaces.py``) for a run's dataset; the caller builds it
(``scripts/api.py``), so this package never imports an adapter (CLAUDE.md rule 1). The data
endpoints check that the dataset is the one the run recorded.
"""

from __future__ import annotations

import os
import re
import sqlite3
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import FastAPI, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse

from harness.api import activity, drivers, evidence, graph, queries, whatif
from harness.api.control import (
    Controller,
    Launcher,
    RunId,
    SubprocessLauncher,
    add_control_routes,
)
from harness.api.models import (
    ActivityOut,
    ChangelogOut,
    ClaimDetail,
    ClaimList,
    DriversOut,
    EscalationList,
    ForecastList,
    GraphOut,
    LineageOut,
    MatrixOut,
    ScenarioDetail,
    ScenarioList,
    ScenarioSummary,
    SourceOut,
    WhatIfOut,
)
from harness.api.runs import (
    ApiError,
    RunInfo,
    RunRegistry,
    old_run,
    read_at,
    scenario_config,
)
from harness.api.security import RequestGuard, allowed_hosts
from harness.api.stream import Cursor, stream
from harness.core.models import Claim
from harness.data.interfaces import DataSource

OpenData = Callable[[Path], DataSource]

# sqlite's wording for a store older than the code reading it (only the name is shown).
MISSING_SCHEMA = re.compile(r"no such (table|column): ([\w.]+)")

# Every route serialises without None values: what does not exist is absent (null is a result).
NO_NONE: dict[str, Any] = {"response_model_exclude_none": True}


def create_app(
    runs_root: Path,
    open_data: OpenData | None = None,
    *,
    launcher: Launcher | None = None,
    scenario_roots: Iterable[Path] = (Path("scenarios"),),
    hosts: Iterable[str] | None = None,
    env: Mapping[str, str] | None = None,
    stream_poll: float = 0.5,
    default_run: str | None = None,
) -> FastAPI:
    """The API over ``runs_root``. ``hosts``: the ``host:port`` values requests may name
    (default localhost and 127.0.0.1 on port 8000); see :mod:`harness.api.security`.
    ``default_run``: the run the frontend opens when its URL names none (it must exist)."""
    registry = RunRegistry(runs_root)
    if default_run is not None and default_run not in {r.run_id for r in registry.runs()}:
        raise ValueError(f"default run {default_run!r} is not under {runs_root}")
    app = FastAPI(title="Research harness API", version="0.5b", docs_url="/docs")
    app.state.registry = registry
    app.state.open_data = open_data
    app.middleware("http")(RequestGuard(hosts if hosts is not None else allowed_hosts()))
    controller = Controller(
        runs_root,
        launcher if launcher is not None else SubprocessLauncher(),
        scenario_roots,
        env if env is not None else os.environ,
    )
    app.state.controller = controller
    add_control_routes(app, controller)

    @app.get("/runs/{run_id}/stream")
    async def run_stream(
        run_id: RunId, request: Request, cursor: str | None = None
    ) -> StreamingResponse:
        """Server-Sent Events: forecasts, changelog, events, directives, reviews, call summaries
        and status of one run, in replay-clock order; resumable with Last-Event-ID."""
        cur = Cursor.decode(cursor or request.headers.get("last-event-id"))
        controller.status(run_id)  # 404 now rather than inside the stream
        return StreamingResponse(
            stream(controller, run_id, cur, poll=stream_poll),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    datasets: dict[str, DataSource | None] = {}

    def data_for(info: RunInfo) -> DataSource | None:
        """The run's dataset through the data interfaces, if it is the one the run recorded."""
        if info.run_id not in datasets:
            ds = None
            cfg = scenario_config(info)
            if open_data is not None and cfg is not None and cfg.dataset.is_dir():
                ds = open_data(cfg.dataset)
                if ds.manifest.model_dump(mode="json") != info.dataset_manifest:
                    ds = None  # the dataset changed since the run: never serve it as the run's
            datasets[info.run_id] = ds
        return datasets[info.run_id]

    def holding(object_id: str, run: str | None) -> RunInfo:
        """The named run, else the newest run whose store holds ``object_id``."""
        if run is not None:
            return registry.run(run)
        for info in registry.newest_first():
            if registry.store(info).objects.get(object_id) is not None:
                return info
        raise ApiError(404, f"no run holds {object_id!r}")

    @app.exception_handler(ApiError)
    async def _api_error(request: Request, exc: ApiError) -> JSONResponse:
        body = (
            {"detail": exc.detail} if exc.code is None else {"detail": exc.detail, "code": exc.code}
        )
        return JSONResponse(status_code=exc.status, content=body)

    @app.exception_handler(sqlite3.OperationalError)
    async def _old_store(request: Request, exc: sqlite3.OperationalError) -> JSONResponse:
        """A store written before a table or column existed (e.g. no ``verifications`` before
        phase 4) is an old run, not a server fault; anything else is re-raised as a 500."""
        missing = MISSING_SCHEMA.match(str(exc))
        if missing is None:
            raise exc
        return await _api_error(request, old_run(f"its store has no {missing[2]} {missing[1]}"))

    @app.get("/scenarios", response_model=ScenarioList, **NO_NONE)
    def list_scenarios() -> ScenarioList:
        by_id: dict[str, list[Any]] = {}
        for info in registry.runs():
            by_id.setdefault(info.scenario_id, []).append(info)
        out: list[ScenarioSummary] = []
        for sid, runs in sorted(by_id.items()):
            runs.sort(key=lambda r: (r.created_at, r.run_id), reverse=True)
            out.append(queries.scenario_summary(registry, sid, runs))
        return ScenarioList(scenarios=out, default_run=default_run)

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

    @app.get("/scenarios/{scenario_id}/drivers", response_model=DriversOut, **NO_NONE)
    def get_drivers(
        scenario_id: str,
        run: str | None = None,
        as_of: str | None = None,
        series_from: str | None = None,
    ) -> DriversOut:
        """Each driver's odds per venue at as_of: latest, 7-day change, hourly series, markers."""
        info = registry.for_scenario(scenario_id, run)
        r = read_at(registry, info, as_of)
        return drivers.drivers(r, data_for(info), series_from=series_from)

    @app.get("/scenarios/{scenario_id}/claims", response_model=ClaimList, **NO_NONE)
    def get_claims(
        scenario_id: str,
        run: str | None = None,
        as_of: str | None = None,
        actor: str | None = None,
        target: str | None = None,
        source_type: str | None = None,
    ) -> ClaimList:
        """Claims at ``as_of`` (rejected ones included), refused claims, actor stance profiles."""
        info = registry.for_scenario(scenario_id, run)
        r = read_at(registry, info, as_of)
        return evidence.claims(
            r, data_for(info), actor=actor, target=target, source_type=source_type
        )

    @app.get("/claims/{claim_id}", response_model=ClaimDetail, **NO_NONE)
    def get_claim(claim_id: str, run: str | None = None, as_of: str | None = None) -> ClaimDetail:
        """One claim with its source URL, quoted span and where the span sits in the source."""
        info = holding(claim_id, run)
        return evidence.claim_detail(read_at(registry, info, as_of), data_for(info), claim_id)

    @app.get("/sources/{source_id}", response_model=SourceOut, **NO_NONE)
    def get_source(source_id: str, run: str | None = None, as_of: str | None = None) -> SourceOut:
        """A source document's text at ``as_of``, with the spans its claims quote."""
        info = registry.run(run) if run is not None else _newest(source_id)
        return evidence.source(read_at(registry, info, as_of), data_for(info), source_id)

    def _newest(source_id: str) -> RunInfo:
        for info in registry.newest_first():
            if registry.store(info).objects.query(Claim, source_id=source_id):
                return info
        runs = registry.newest_first()
        if not runs:
            raise ApiError(404, "no runs")
        return runs[0]

    @app.get("/estimates/{estimate_id}/lineage", response_model=LineageOut, **NO_NONE)
    def get_lineage(
        estimate_id: str, run: str | None = None, as_of: str | None = None
    ) -> LineageOut:
        """Claims, market evidence, reviews and gates, directives and calls behind an estimate."""
        info = holding(estimate_id, run)
        return evidence.lineage(read_at(registry, info, as_of), data_for(info), estimate_id)

    @app.get("/scenarios/{scenario_id}/changelog", response_model=ChangelogOut, **NO_NONE)
    def get_changelog(
        scenario_id: str,
        run: str | None = None,
        as_of: str | None = None,
        from_: Annotated[str | None, Query(alias="from")] = None,
        to: str | None = None,
        include_minor: bool = False,
    ) -> ChangelogOut:
        """Material forecast changes (``include_minor`` for all) in ``(from, to]``, up to as_of."""
        r = read_at(registry, registry.for_scenario(scenario_id, run), as_of)
        return activity.changelog(r, from_=from_, to=to, include_minor=include_minor)

    @app.get("/scenarios/{scenario_id}/activity", response_model=ActivityOut, **NO_NONE)
    def get_activity(
        scenario_id: str,
        run: str | None = None,
        as_of: str | None = None,
        from_: Annotated[str | None, Query(alias="from")] = None,
        limit: Annotated[int | None, Query(ge=1)] = None,
    ) -> ActivityOut:
        """Events, routing, directives (with reasons), reviews and call summaries, and budget."""
        r = read_at(registry, registry.for_scenario(scenario_id, run), as_of)
        return activity.activity(r, from_=from_, limit=limit)

    @app.get("/scenarios/{scenario_id}/targets/{target}/graph", response_model=GraphOut, **NO_NONE)
    def get_graph(
        scenario_id: str, target: str, run: str | None = None, as_of: str | None = None
    ) -> GraphOut:
        """Sources -> claims and market evidence -> outcome estimates -> forecast, with the
        forecast's arithmetic; rejected claims included."""
        info = registry.for_scenario(scenario_id, run)
        return graph.graph(read_at(registry, info, as_of), data_for(info), target)

    @app.get("/scenarios/{scenario_id}/what-if", response_model=WhatIfOut, **NO_NONE)
    def get_what_if(
        scenario_id: str,
        run: str | None = None,
        as_of: str | None = None,
        picks: str | None = None,
        on_resolved: Literal["reject", "drop"] = "reject",
    ) -> WhatIfOut:
        """Every target's forecast with the picked outcomes fixed (``picks=A:yes,B:no``) and the
        other drivers at their market odds, next to the forecast at market odds. Computed by the
        replay's forecaster at as_of; nothing is stored."""
        info = registry.for_scenario(scenario_id, run)
        return whatif.what_if(read_at(registry, info, as_of), data_for(info), picks, on_resolved)

    @app.get("/escalations", response_model=EscalationList, **NO_NONE)
    def get_escalations(
        as_of: str | None = None, scenario: str | None = None, run: str | None = None
    ) -> EscalationList:
        """The human review queue across runs (or one scenario or run)."""
        return activity.escalations(registry, as_of=as_of, scenario=scenario, run=run)

    return app
