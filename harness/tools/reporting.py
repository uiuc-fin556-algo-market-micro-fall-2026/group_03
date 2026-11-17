"""``submit_report``: the reporter's prose (phase-2.md §2d). Validates, stores nothing.

Code renders every number of the report; the reporter writes only two prose sections,
``summary`` and ``reading``. The tool refuses prose that would break the report: headings,
tables or footnote definitions; a footnote reference the draft does not define (when the run
binds the allowed ids with :func:`submit_report_tool`); a decimal number or percentage in a
sentence without a footnote reference; more than ``MAX_WORDS`` words per section.
"""

from __future__ import annotations

import re
from datetime import datetime

from pydantic import Field

from harness.core.footnotes import DEFINITION, REF, unfootnoted_prose_numbers
from harness.core.models import NonBlankStr
from harness.tools.context import ToolContext
from harness.tools.registry import Tool, ToolInput, ToolOutput, ToolRejected

MAX_WORDS = 300
_REF_SHAPE = re.compile(r"^[pfc]\d+$")


class ReportIn(ToolInput):
    summary: NonBlankStr = Field(description="What the report finds, in plain sentences.")
    reading: NonBlankStr = Field(
        description="How strong the evidence is: what is sourced, what is weak or missing."
    )


class ReportOut(ToolOutput):
    summary: str
    reading: str
    note: str


def _check(name: str, text: str, allowed: frozenset[str] | None) -> None:
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("#"):
            raise ToolRejected("rejected", f"{name}: no heading lines, please")
        if stripped.startswith("|"):
            raise ToolRejected(
                "rejected", f"{name}: no table lines; the tables are rendered by code"
            )
    if DEFINITION.search(text):
        raise ToolRejected("rejected", f"{name}: no footnote definition lines; cite existing ones")
    words = len(text.split())
    if words > MAX_WORDS:
        raise ToolRejected("rejected", f"{name}: {words} words, at most {MAX_WORDS} words")
    for ref in REF.findall(text):
        if (allowed is not None and ref not in allowed) or not _REF_SHAPE.match(ref):
            raise ToolRejected("rejected", f"{name}: footnote [^{ref}] does not exist in the draft")
    bad = unfootnoted_prose_numbers(text)
    if bad:
        sentence, nums = bad[0]
        raise ToolRejected(
            "rejected",
            f"{name}: {nums} in '{sentence[:80]}' need a footnote from the draft "
            "(or leave the number out)",
        )


def submit_report_tool(allowed: frozenset[str] | None) -> Tool:
    """The tool, bound to the draft's footnote ids (``None``: check the reference shape only)."""

    def submit_report(args: ReportIn, ctx: ToolContext, as_of: datetime) -> ReportOut:
        _check("summary", args.summary, allowed)
        _check("reading", args.reading, allowed)
        return ReportOut(
            summary=args.summary,
            reading=args.reading,
            note="prose recorded; a later submission replaces it",
        )

    return Tool(
        "submit_report",
        "Submit the two prose sections of the report: `summary` and `reading`. Cite footnotes "
        "of the draft as [^id]; add no numbers of your own.",
        ReportIn,
        ReportOut,
        submit_report,
    )


# ------------------------------------------------------------------ changelog (phase 3d)

MAX_WHY_WORDS = 150
LINK_ID = re.compile(r"\b(?:evt|est|clm|fct|act|tgt|out|mkt)_[\w.:#-]*\w")


class ChangelogIn(ToolInput):
    why: NonBlankStr = Field(
        description="Why the forecast changed, in plain sentences, citing the ids it rests on."
    )


class ChangelogOut(ToolOutput):
    why: str
    cited: list[str]
    note: str


def check_why(text: str, allowed: frozenset[str] | None) -> list[str]:
    """Validate the changelog's ``why``; return the link ids it cites. Raises ToolRejected."""
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith(("#", "|")):
            raise ToolRejected("rejected", "why: plain sentences only (no headings or tables)")
    if REF.search(text) or DEFINITION.search(text):
        raise ToolRejected("rejected", "why: no footnotes here; cite ids from the links instead")
    words = len(text.split())
    if words > MAX_WHY_WORDS:
        raise ToolRejected("rejected", f"why: {words} words, at most {MAX_WHY_WORDS} words")
    nums = [n for _, found in unfootnoted_prose_numbers(text) for n in found]
    if nums:
        raise ToolRejected(
            "rejected",
            f"why: no decimal numbers or percentages ({', '.join(nums)}); the numbers are "
            "already in the entry, written by code",
        )
    cited = list(dict.fromkeys(LINK_ID.findall(text)))
    if allowed is not None:
        unknown = [c for c in cited if c not in allowed]
        if unknown:
            raise ToolRejected("rejected", f"why: {', '.join(unknown)} not in the entry's links")
    if not cited:
        raise ToolRejected("rejected", "why: cite at least one id from the entry's links")
    return cited


def submit_changelog_tool(allowed: frozenset[str] | None) -> Tool:
    """The reporter's changelog prose, bound to one entry's link ids (``None``: any id)."""

    def submit_changelog(args: ChangelogIn, ctx: ToolContext, as_of: datetime) -> ChangelogOut:
        cited = check_why(args.why, allowed)
        return ChangelogOut(
            why=args.why, cited=cited, note="recorded; a later submission replaces it"
        )

    return Tool(
        "submit_changelog",
        "Submit why the forecast changed (`why`): plain sentences that cite ids from the "
        "entry's links; no numbers of your own.",
        ChangelogIn,
        ChangelogOut,
        submit_changelog,
    )


TOOLS = [submit_report_tool(None), submit_changelog_tool(None)]
