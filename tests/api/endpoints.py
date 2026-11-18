"""Every GET route of the app, filled with real ids from the full run (for whole-API tests).

New routes are picked up automatically; a path parameter without a sample here fails loudly, so a
new endpoint can't slip past the privacy and as_of tests.
"""

from __future__ import annotations

import re
from collections.abc import Iterator

from fastapi import FastAPI
from fastapi.routing import APIRoute

from harness.core.models import Claim, ImpactEstimate, ImpactTarget
from harness.store import RunStore

SKIP = {"/openapi.json", "/docs", "/docs/oauth2-redirect", "/redoc"}


def samples(store: RunStore) -> dict[str, list[str]]:
    claims = store.objects.query(Claim)
    estimates = [e for e in store.objects.query(ImpactEstimate) if e.created_by is not None]
    return {
        "scenario_id": ["scn_mini_api"],
        "run_id": ["api_test"],
        "claim_id": [c.id for c in claims],
        "estimate_id": [e.id for e in estimates][:6],
        "target": [t.target_id for t in store.objects.query(ImpactTarget)],
        "source_id": sorted({c.source_id for c in claims}),
    }


def urls(app: FastAPI, store: RunStore) -> Iterator[str]:
    values = samples(store)
    for route in app.routes:
        if not isinstance(route, APIRoute) or "GET" not in route.methods or route.path in SKIP:
            continue
        names = re.findall(r"{(\w+)}", route.path)
        if not names:
            yield route.path
            continue
        missing = [n for n in names if not values.get(n)]
        assert not missing, f"{route.path}: no sample value for {missing}"
        first = values[names[0]]
        for value in first:
            path = route.path.replace("{" + names[0] + "}", value)
            for n in names[1:]:
                path = path.replace("{" + n + "}", values[n][0])
            yield path
