"""The reporter's changelog entry (phase-3.md §3d): prose only, bound to the entry's links."""

from __future__ import annotations

import pytest
from agents_samples import done, reply
from tools_samples import make_context

from harness.agents.changelog import link_ids, run_changelog_reporter
from harness.llm.client import FakeLLM
from harness.store import RunStore
from harness.tools.registry import ToolRejected
from harness.tools.reporting import check_why

LINKS = {
    "events": ["evt_new_source_doc_1"],
    "estimates": ["est_ia1_out_x_tgt_a"],
    "claims": ["clm_1", "clm_2"],
    "forecasts": ["fct_tgt_a"],
}
ALLOWED = link_ids(LINKS)


def test_a_good_why_returns_the_ids_it_cites() -> None:
    text = "The analyst's new estimate est_ia1_out_x_tgt_a rests on clm_1 and clm_2. Two sources."
    assert check_why(text, ALLOWED) == ["est_ia1_out_x_tgt_a", "clm_1", "clm_2"]


@pytest.mark.parametrize(
    ("text", "match"),
    [
        ("# Heading\nclm_1 says so.", "plain sentences"),
        ("| a | b |\nclm_1", "plain sentences"),
        ("It rose by 0.02 because of clm_1.", "no decimal numbers"),
        ("It rose 3% because of clm_1.", "no decimal numbers"),
        ("See [^f1] and clm_1.", "no footnotes"),
        ("It rests on clm_9.", "clm_9 not in the entry's links"),
        ("It rests on a new filing.", "cite at least one id"),
        ("clm_1 " + "word " * 150, "at most 150 words"),
    ],
)
def test_bad_whys_are_rejected(text: str, match: str) -> None:
    with pytest.raises(ToolRejected, match=match):
        check_why(text, ALLOWED)


def test_unbound_tool_accepts_any_id() -> None:
    assert check_why("It rests on clm_9.", None) == ["clm_9"]


def test_the_reporter_writes_the_why_after_a_rejection(run_store: RunStore) -> None:
    bad = {"why": "It rose by 0.02 on clm_1."}
    good = {"why": "The new estimate est_ia1_out_x_tgt_a cites clm_1."}
    llm = FakeLLM([reply(("submit_changelog", bad)), reply(("submit_changelog", good)), done()])
    ctx = make_context(run_store, agent_id="reporter#2")
    result, why = run_changelog_reporter(
        scenario="Question: test",
        trigger={"kind": "new_source", "summary": "doc_1 <script>"},
        what_changed="tgt_a: mean 0.0050 -> 0.0140 (material: mean moved 0.57 sd)",
        links=LINKS,
        llm=llm,
        ctx=ctx,
    )
    assert result.status == "done" and result.role == "reporter"
    assert why == good["why"]
    system = llm.calls[0].system
    assert "<changelog_entry>" in system and "0.0050 -> 0.0140" in system
    assert "doc_1 \\u003cscript>" in system and "<script>" not in system
    assert "submit_changelog" in {t.name for t in llm.calls[0].tools or []}
    assert "submit_report" not in system
    errors = [c for c in run_store.logs.tool_calls(agent_id="reporter#2") if not c.ok]
    assert len(errors) == 1 and "no decimal numbers" in (errors[0].error or "")


def test_no_accepted_why_returns_none(run_store: RunStore) -> None:
    llm = FakeLLM([done("gave up")])
    _, why = run_changelog_reporter(
        scenario="Question: test",
        trigger={"kind": "new_source"},
        what_changed="x",
        links=LINKS,
        llm=llm,
        ctx=make_context(run_store, agent_id="reporter#2"),
    )
    assert why is None
