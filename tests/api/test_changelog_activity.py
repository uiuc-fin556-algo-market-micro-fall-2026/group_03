"""/changelog (and compare), /activity and /escalations (phase-5.md §5a)."""

from __future__ import annotations

from datetime import datetime

from api_run import SCENARIO_ID
from fastapi.testclient import TestClient

from harness.store import RunStore

BASE = f"/scenarios/{SCENARIO_ID}"
RUN = "api_test"


def iso(t: datetime) -> str:
    return t.isoformat().replace("+00:00", "Z")


def test_changelog_lists_material_changes_by_default(client: TestClient, store: RunStore) -> None:
    every = store.logs.changelog(run_id=RUN)
    body = client.get(f"{BASE}/changelog").json()
    assert [e["id"] for e in body["entries"]] == [r.id for r in every if r.material]
    full = client.get(f"{BASE}/changelog", params={"include_minor": "true"}).json()
    assert [e["id"] for e in full["entries"]] == [r.id for r in every]
    for e in full["entries"]:
        assert e["what_changed"] and e["why"] and e["written_by"] and e["trigger"]["kind"]


def test_null_versions_in_the_changelog_have_no_numbers(client: TestClient) -> None:
    full = client.get(f"{BASE}/changelog", params={"include_minor": "true"}).json()
    nums = [n for e in full["entries"] for c in e["changes"] for n in (c.get("old"), c["new"]) if n]
    nulls = [n for n in nums if n["status"] != "estimated"]
    assert nulls
    for n in nulls:
        assert not {"mean", "ci_low", "ci_high", "ci_level"} & set(n)
    assert any("mean" in n for n in nums if n["status"] == "estimated")


def test_compare_is_two_reads_plus_the_changelog_between(
    client: TestClient, store: RunStore
) -> None:
    every = store.logs.changelog(run_id=RUN)
    assert len(every) >= 3
    t1, t2 = every[0].created_at, every[-1].created_at
    then = client.get(f"{BASE}/forecasts", params={"as_of": iso(t1)}).json()
    now = client.get(f"{BASE}/forecasts", params={"as_of": iso(t2)}).json()
    assert then["meta"]["as_of"] == iso(t1) and now["meta"]["as_of"] == iso(t2)
    between = client.get(
        f"{BASE}/changelog",
        params={"from": iso(t1), "to": iso(t2), "include_minor": "true"},
    ).json()
    assert [e["id"] for e in between["entries"]] == [r.id for r in every if t1 < r.created_at <= t2]
    assert between["window_from"] == iso(t1) and between["window_to"] == iso(t2)


def test_changelog_window_never_goes_past_as_of(client: TestClient, store: RunStore) -> None:
    every = store.logs.changelog(run_id=RUN)
    mid = every[1].created_at
    body = client.get(
        f"{BASE}/changelog",
        params={"as_of": iso(mid), "to": "2030-01-01T00:00:00Z", "include_minor": "true"},
    ).json()
    assert body["window_to"] == iso(mid)
    assert all(e["created_at"] <= iso(mid) for e in body["entries"])
    bad = client.get(f"{BASE}/changelog", params={"from": iso(mid), "to": iso(every[0].created_at)})
    assert bad.status_code == 422


def test_activity_steps_show_events_directives_reviews_and_calls(
    client: TestClient, store: RunStore
) -> None:
    body = client.get(f"{BASE}/activity").json()
    steps = body["steps"]
    assert [s["at"] for s in steps] == sorted(s["at"] for s in steps)
    kinds = {e["event"]["kind"] for s in steps for e in s["events"]}
    assert {"user_edit", "new_source"} <= kinds
    edit = next(e for s in steps for e in s["events"] if e["event"]["kind"] == "user_edit")
    assert edit["routes"][0]["status"] == "handled"
    assert any(d["reason"] == "user edit" for d in edit["directives"])
    outcomes = {r["outcome"] for s in steps for e in s["events"] for r in e["reviews"]}
    assert "escalated" in outcomes
    calls = [c for s in steps for c in s["llm_calls"]]
    assert len(calls) == len(store.logs.llm_calls(run_id=RUN))
    tools = [t for s in steps for t in s["tool_calls"]]
    assert len(tools) == len(store.logs.tool_calls(run_id=RUN))
    for t in tools:
        assert not {"args", "result", "result_summary"} & set(t)


def test_activity_budget_counts_what_was_used_by_as_of(client: TestClient, store: RunStore) -> None:
    llm = store.logs.llm_calls(run_id=RUN)
    mid = sorted(c.created_at for c in llm)[len(llm) // 2]
    body = client.get(f"{BASE}/activity", params={"as_of": iso(mid)}).json()
    b = body["budget"]
    upto = [c for c in llm if c.created_at <= mid]
    assert b["used_llm_calls"] == len(upto)
    assert b["used_tokens"] == sum((c.tokens_in or 0) + (c.tokens_out or 0) for c in upto)
    assert b["today"] == mid.date().isoformat()
    assert all(d["clock_time"] <= iso(mid) for d in b["days"])
    assert b["max_llm_calls_per_run"] == 100
    assert all(s["at"] <= iso(mid) for s in body["steps"])


def test_the_opening_pass_is_its_own_entry(client: TestClient, store: RunStore) -> None:
    """Phase 5g: the calls with no event (the opening research pass) are counted: the step at the
    run's start carries them, and the budget says how many of the run's calls they are."""
    llm = store.logs.llm_calls(run_id=RUN)
    opening = [c for c in llm if c.event_id is None]
    assert opening
    body = client.get(f"{BASE}/activity").json()
    marked = [s for s in body["steps"] if s.get("opening_pass")]
    [step] = marked
    op = step["opening_pass"]
    assert op["llm_calls"] == len(opening) and op["roles"]
    assert op["tokens_in"] == sum(c.tokens_in or 0 for c in opening)
    assert step["at"] == iso(min(c.created_at for c in opening))
    assert {c.get("event_id") for s in body["steps"] for c in s["llm_calls"]} - {None}
    b = body["budget"]
    assert b["opening_pass_llm_calls"] == len(opening)
    spent = sum((c.tokens_in or 0) + (c.tokens_out or 0) for c in opening)
    assert b["opening_pass_tokens"] == spent
    assert b["used_llm_calls"] >= b["opening_pass_llm_calls"]


def test_activity_window_and_limit(client: TestClient) -> None:
    every = client.get(f"{BASE}/activity").json()["steps"]
    last2 = client.get(f"{BASE}/activity", params={"limit": 2}).json()["steps"]
    assert [s["at"] for s in last2] == [s["at"] for s in every[-2:]]
    after = client.get(f"{BASE}/activity", params={"from": every[0]["at"]}).json()["steps"]
    assert [s["at"] for s in after] == [s["at"] for s in every[1:]]


def test_escalations_are_the_review_queue_at_as_of(client: TestClient, store: RunStore) -> None:
    [esc] = store.logs.escalations(run_id=RUN)
    body = client.get("/escalations", params={"run": RUN}).json()
    [got] = body["escalations"]
    assert got["id"] == esc.id and got["scenario_id"] == SCENARIO_ID and got["status"] == "open"
    assert "overconfidence" in got["reason"] and got["links"]
    before = client.get("/escalations", params={"run": RUN, "as_of": "2026-11-03T06:00:00Z"})
    assert before.json()["escalations"] == []
    other = client.get("/escalations", params={"scenario": "scn_other"}).json()
    assert other["escalations"] == []


def test_a_changelog_entry_credits_results_published_together(client: TestClient) -> None:
    """Phase 5f: HOUSE_D and SENATE_D publish in the same hour; the entry names both."""
    body = client.get(
        f"/scenarios/{SCENARIO_ID}/changelog", params={"include_minor": "true"}
    ).json()
    res = [e for e in body["entries"] if e["trigger"]["kind"] == "resolution"]
    assert res, "the mini run's results change the forecasts"
    entry = res[0]
    assert "HOUSE_D" in entry["trigger"]["summary"] and "SENATE_D" in entry["trigger"]["summary"]
    assert len(entry["trigger"]["also"]) >= 1
    assert set(entry["links"]["events"]) >= {x["event_id"] for x in entry["trigger"]["also"]}
