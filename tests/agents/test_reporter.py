"""The reporter: writes prose only, through submit_report (validated, stores nothing)."""

from __future__ import annotations

from typing import Any

import pytest
from agents_samples import done, reply, seed_report_store
from tools_samples import AS_OF, RUN_ID, SCENARIO_ID, make_context

from harness.agents.report import build_report_data, render_markdown
from harness.agents.reporter import footnote_ids, run_reporter
from harness.llm.client import FakeLLM
from harness.store import RunStore
from harness.tools import default_registry
from harness.tools.permissions import ROLE_PERMISSIONS
from harness.tools.registry import Registry
from harness.tools.reporting import submit_report_tool

ALLOWED = frozenset({"p1", "f1", "c1"})


@pytest.fixture
def reg() -> Registry:
    return Registry([submit_report_tool(ALLOWED)], {"reporter": frozenset({"submit_report"})})


def submit(reg: Registry, run_store: RunStore, **kw: Any):  # type: ignore[no-untyped-def]
    args = {
        "summary": "One target moves [^f1].",
        "reading": "The evidence is one quote [^c1].",
    } | kw
    return reg.call(
        "reporter", "submit_report", args, make_context(run_store, agent_id="reporter#1")
    )


def test_valid_prose_is_echoed_and_nothing_is_stored(reg: Registry, run_store: RunStore) -> None:
    res = submit(reg, run_store)
    assert res.ok, res.error
    assert res.result is not None and res.result["summary"] == "One target moves [^f1]."
    from harness.store.schema import OBJECT_SPECS

    assert all(run_store.objects.query(s.model) == [] for s in OBJECT_SPECS)


@pytest.mark.parametrize(
    ("kw", "message"),
    [
        ({"summary": "## New heading\ntext"}, "heading"),
        ({"reading": "| a | b |\n|---|---|"}, "table"),
        ({"reading": "[^x9]: my own footnote"}, "footnote definition"),
        ({"summary": "Moves a lot [^c99]."}, "c99"),
        ({"summary": "It falls by 0.04 overall."}, "0.04"),
        ({"summary": "It falls 4% overall."}, "4%"),
        ({"summary": "word " * 400}, "words"),
    ],
)
def test_bad_prose_is_rejected_with_a_reason(
    reg: Registry, run_store: RunStore, kw: dict[str, Any], message: str
) -> None:
    res = submit(reg, run_store, **kw)
    assert res.error is not None and res.error.code == "rejected", res
    assert message in res.error.message


def test_dates_and_counts_are_fine(reg: Registry, run_store: RunStore) -> None:
    assert submit(reg, run_store, summary="On 2026-11-03, 3 of 8 targets moved [^f1].").ok


def test_default_tool_checks_reference_shape_only(run_store: RunStore) -> None:
    res = default_registry().call(
        "reporter",
        "submit_report",
        {"summary": "See [^c42].", "reading": "Weak."},
        make_context(run_store, agent_id="reporter#1"),
    )
    assert res.ok, res.error


def test_only_the_reporter_submits_a_report() -> None:
    for role, tools in ROLE_PERMISSIONS.items():
        assert ("submit_report" in tools) == (role == "reporter"), role
        assert ("submit_changelog" in tools) == (role == "reporter"), role
    assert ROLE_PERMISSIONS["reporter"] == {
        "query_claims",
        "read_sibling_trail",
        "submit_report",
        "submit_changelog",
        "declare_done",
    }


def test_default_registry_can_replace_a_tool() -> None:
    reg = default_registry(replace=[submit_report_tool(ALLOWED)])
    assert reg.tool_names.count("submit_report") == 1
    import dataclasses

    stray = dataclasses.replace(submit_report_tool(ALLOWED), name="not_a_tool")
    with pytest.raises(ValueError, match="not_a_tool"):
        default_registry(replace=[stray])


# ------------------------------------------------------------------ the role


def test_run_reporter_returns_the_prose(run_store: RunStore) -> None:
    seeded = seed_report_store(run_store)
    data = build_report_data(
        run_store.objects.as_of(AS_OF),
        run_id=RUN_ID,
        scenario_id=SCENARIO_ID,
        as_of=AS_OF,
        probabilities=seeded["probabilities"],
        cells=seeded["aggregate"].cells,
    )
    draft = render_markdown(data)
    ids = footnote_ids(data)
    assert {"p1", "p2", "f1", "f2", "c1"} <= ids
    prose = {"summary": "One target moves [^f1].", "reading": "Only one sourced claim [^c1]."}
    llm = FakeLLM([reply(("submit_report", prose)), done()])
    ctx = make_context(run_store, agent_id="reporter#1")
    reg = default_registry(replace=[submit_report_tool(frozenset(ids))])
    result, got = run_reporter(draft, ids, llm=llm, registry=reg, ctx=ctx)
    assert result.status == "done" and got == prose
    system = llm.calls[0].system
    assert "<report_draft>" in system and "{{" not in system and "[^c1]" in system


def test_run_reporter_without_a_submission_gives_no_prose(run_store: RunStore) -> None:
    llm = FakeLLM([done()])
    ctx = make_context(run_store, agent_id="reporter#1")
    result, got = run_reporter(
        "# draft", frozenset(), llm=llm, registry=default_registry(), ctx=ctx
    )
    assert got is None
