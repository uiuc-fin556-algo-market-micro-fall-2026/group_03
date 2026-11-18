"""Nothing from after ``as_of`` in any response (phase-5.md §5a, CLAUDE.md rule 2).

Every GET route (``endpoints.urls``) at several times: every timestamp anywhere in the response
must be at or before the ``as_of`` the response says it used. Allowed later: the run's clock
(``run_clock``) and a contract's scheduled ``resolves_at`` (fixed in advance). ``/scenarios`` is
the catalogue of runs (each with its planned window); it takes no ``as_of`` and is not swept.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import datetime, timedelta
from typing import Any

import pytest
from api_run import END, START
from endpoints import urls
from fastapi.testclient import TestClient

from harness.store import RunStore

ISO = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:\d{2})$")
ALLOWED_LATER = frozenset({"run_clock", "resolves_at"})
TIMES = [START, START + timedelta(hours=3), START + timedelta(hours=20), END - timedelta(hours=1)]


def _t(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def timestamps(value: Any, key: str = "") -> Iterator[tuple[str, str]]:
    if isinstance(value, dict):
        for k, v in value.items():
            if k not in ALLOWED_LATER:
                yield from timestamps(v, k)
    elif isinstance(value, list):
        for v in value:
            yield from timestamps(v, key)
    elif isinstance(value, str) and ISO.match(value):
        yield key, value


@pytest.mark.parametrize("at", TIMES, ids=lambda t: t.strftime("%dT%H"))
def test_no_timestamp_after_as_of(client: TestClient, store: RunStore, at: datetime) -> None:
    checked = 0
    for url in urls(client.app, store):  # type: ignore[arg-type]
        if url == "/scenarios" or url.startswith("/runs"):
            continue  # the run catalogue and the control plane (wall-clock times, no as_of)
        r = client.get(url, params={"as_of": at.isoformat()})
        if r.status_code == 404:
            continue  # the object did not exist yet at that time
        assert r.status_code == 200, (url, r.status_code, r.text[:200])
        body = r.json()
        used = _t(body["meta"]["as_of"]) if "meta" in body else at
        assert used <= at
        late = [(k, v) for k, v in timestamps(body) if _t(v) > used]
        assert not late, f"{url} at {at}: {late[:3]}"
        checked += 1
    assert checked >= 12


def test_an_object_created_later_is_404_before_it_existed(
    client: TestClient, store: RunStore
) -> None:
    from harness.core.models import Claim

    late = max(store.objects.query(Claim), key=lambda c: c.created_at)
    before = (late.created_at - timedelta(seconds=1)).isoformat()
    assert client.get(f"/claims/{late.id}", params={"as_of": before}).status_code == 404
    assert client.get(f"/claims/{late.id}").status_code == 200
