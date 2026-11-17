"""Version rules of the append-only object store (phase-2.md §2a)."""

from __future__ import annotations

import pytest
from store_samples import T0, T1, T2, make_estimate, sample_objects

from harness.core.models import ImpactEstimate
from harness.store import RunStore, StoreError, VersionConflictError


def test_put_v1_then_get(run_store: RunStore) -> None:
    store = run_store.objects
    est = make_estimate()
    store.put(est)
    assert store.get("est_a") == est
    assert store.get("est_a", version=1) == est


def test_get_missing_returns_none(run_store: RunStore) -> None:
    assert run_store.objects.get("est_nope") is None
    run_store.objects.put(make_estimate())
    assert run_store.objects.get("est_a", version=2) is None


def test_get_unknown_prefix_is_an_error(run_store: RunStore) -> None:
    with pytest.raises(StoreError, match="prefix"):
        run_store.objects.get("zzz_1")


def test_first_version_must_be_1(run_store: RunStore) -> None:
    with pytest.raises(VersionConflictError, match="expected version 1"):
        run_store.objects.put(make_estimate(version=2))


def test_next_version_accepted_and_latest_returned(run_store: RunStore) -> None:
    store = run_store.objects
    v1 = make_estimate()
    store.put(v1)
    v2 = v1.next_version(created_at=T1, mean=0.5)
    store.put(v2)
    assert store.get("est_a") == v2
    assert store.get("est_a", version=1) == v1


def test_duplicate_version_rejected(run_store: RunStore) -> None:
    store = run_store.objects
    store.put(make_estimate())
    with pytest.raises(VersionConflictError, match="expected version 2"):
        store.put(make_estimate(mean=0.9))


def test_skipped_version_rejected(run_store: RunStore) -> None:
    store = run_store.objects
    store.put(make_estimate())
    with pytest.raises(VersionConflictError, match="expected version 2"):
        store.put(make_estimate(version=3, created_at=T2))


def test_created_at_must_not_go_backwards(run_store: RunStore) -> None:
    store = run_store.objects
    store.put(make_estimate(created_at=T1))
    with pytest.raises(VersionConflictError, match="created_at"):
        store.put(make_estimate(version=2, created_at=T0))


def test_same_created_at_as_previous_version_is_allowed(run_store: RunStore) -> None:
    store = run_store.objects
    store.put(make_estimate())
    store.put(make_estimate(version=2))
    assert store.get("est_a").version == 2  # type: ignore[union-attr]


def test_history_in_version_order(run_store: RunStore) -> None:
    store = run_store.objects
    v1 = make_estimate()
    v2 = v1.next_version(created_at=T1)
    v3 = v2.next_version(created_at=T2)
    for obj in (v1, v2, v3):
        store.put(obj)
    assert store.history("est_a") == [v1, v2, v3]
    assert store.history("est_nope") == []


def test_rejected_put_writes_nothing(run_store: RunStore) -> None:
    store = run_store.objects
    store.put(make_estimate())
    with pytest.raises(VersionConflictError):
        store.put(make_estimate(version=3))
    assert [o.version for o in store.history("est_a")] == [1]


def test_put_rejects_non_core_objects(run_store: RunStore) -> None:
    with pytest.raises(StoreError, match="not a core object"):
        run_store.objects.put("est_a")  # type: ignore[arg-type]


def test_query_filters_on_indexed_columns_and_returns_current(run_store: RunStore) -> None:
    store = run_store.objects
    for obj in sample_objects():
        store.put(obj)
    v1 = make_estimate()
    store.put(v1)
    v2 = v1.next_version(created_at=T1, target_id="tgt_b")
    store.put(v2)

    assert {e.id for e in store.query(ImpactEstimate)} == {"est_a", "est_null"}
    assert store.query(ImpactEstimate, target_id="tgt_b") == [v2]
    assert store.query(ImpactEstimate, target_id="tgt_a", status="no_detectable_effect") == [
        o for o in sample_objects() if o.id == "est_null"
    ]
    # Every row carries the run's scenario id.
    assert len(store.query(ImpactEstimate, scenario_id="scn_test")) == 2
    assert store.query(ImpactEstimate, scenario_id="scn_other") == []


def test_query_unknown_filter_is_an_error(run_store: RunStore) -> None:
    with pytest.raises(StoreError, match="cannot filter"):
        run_store.objects.query(ImpactEstimate, mean=0.01)


def test_concurrent_puts_of_the_same_version_admit_exactly_one(run_store: RunStore) -> None:
    from concurrent.futures import ThreadPoolExecutor

    store = run_store.objects
    store.put(make_estimate())

    def attempt(i: int) -> bool:
        try:
            store.put(make_estimate(version=2, mean=float(i)))
        except VersionConflictError:
            return False
        return True

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(attempt, range(32)))
    assert results.count(True) == 1
    assert [o.version for o in store.history("est_a")] == [1, 2]


def test_query_by_created_by(run_store: RunStore) -> None:
    from harness.core.models import Claim

    store = run_store.objects
    for obj in sample_objects():
        store.put(obj)
    store.put(make_estimate())
    assert [e.id for e in store.query(ImpactEstimate, created_by="impact_analyst#2")] == ["est_a"]
    assert [c.id for c in store.query(Claim, created_by="stance_researcher#1")] == ["clm_a"]
    assert store.query(Claim, created_by=None) == []
