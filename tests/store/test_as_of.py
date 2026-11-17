"""Point-in-time reads: ``as_of(t)`` sees the latest version created at or before ``t``."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from store_samples import T0, T1, T2, T3, make_estimate

from harness.core.models import ImpactEstimate
from harness.store import RunStore


@pytest.fixture
def three_versions(run_store: RunStore) -> list[ImpactEstimate]:
    v1 = make_estimate(created_at=T0)
    v2 = v1.next_version(created_at=T1, target_id="tgt_b")
    v3 = v2.next_version(created_at=T2)
    for obj in (v1, v2, v3):
        run_store.objects.put(obj)
    return [v1, v2, v3]


def test_as_of_picks_latest_version_at_or_before_t(
    run_store: RunStore, three_versions: list[ImpactEstimate]
) -> None:
    v1, v2, v3 = three_versions
    store = run_store.objects
    assert store.as_of(T0).get("est_a") == v1
    assert store.as_of(T1 - timedelta(microseconds=1)).get("est_a") == v1
    assert store.as_of(T1).get("est_a") == v2  # boundary is inclusive
    assert store.as_of(T3).get("est_a") == v3


def test_as_of_before_first_version_sees_nothing(
    run_store: RunStore, three_versions: list[ImpactEstimate]
) -> None:
    view = run_store.objects.as_of(T0 - timedelta(seconds=1))
    assert view.get("est_a") is None
    assert view.history("est_a") == []
    assert view.query(ImpactEstimate) == []


def test_as_of_hides_later_explicit_versions_and_history(
    run_store: RunStore, three_versions: list[ImpactEstimate]
) -> None:
    v1, v2, _ = three_versions
    view = run_store.objects.as_of(T1)
    assert view.get("est_a", version=3) is None
    assert view.get("est_a", version=1) == v1
    assert view.history("est_a") == [v1, v2]


def test_as_of_query_uses_the_version_visible_then(
    run_store: RunStore, three_versions: list[ImpactEstimate]
) -> None:
    v1, v2, _ = three_versions
    store = run_store.objects
    # At T0 the estimate pointed at tgt_a; from T1 it points at tgt_b.
    assert store.as_of(T0).query(ImpactEstimate, target_id="tgt_a") == [v1]
    assert store.as_of(T0).query(ImpactEstimate, target_id="tgt_b") == []
    assert store.as_of(T1).query(ImpactEstimate, target_id="tgt_a") == []
    assert store.as_of(T1).query(ImpactEstimate, target_id="tgt_b") == [v2]


def test_as_of_compares_instants_not_zones(
    run_store: RunStore, three_versions: list[ImpactEstimate]
) -> None:
    from datetime import timezone

    plus_two = timezone(timedelta(hours=2))
    v2 = three_versions[1]
    assert run_store.objects.as_of(T1.astimezone(plus_two)).get("est_a") == v2


def test_as_of_rejects_naive_datetime(run_store: RunStore) -> None:
    with pytest.raises(ValueError, match="naive"):
        run_store.objects.as_of(datetime(2026, 10, 1, 12, 0))


def test_as_of_view_is_read_only(run_store: RunStore) -> None:
    assert not hasattr(run_store.objects.as_of(T0), "put")
