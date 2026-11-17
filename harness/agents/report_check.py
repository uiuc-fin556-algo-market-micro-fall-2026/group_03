"""Report check (code): makes the v1 criterion testable (phase-2.md §2d).

The run fails if, in ``report.md``:

- any cell of the probability, forecast or matrix table (row label and header excepted)
  contains a number but no footnote reference;
- a sentence of the prose sections (Summary, Reading the evidence) contains a decimal number or
  a percentage but no footnote reference (dates and whole-number counts are exempt);
- any footnote reference has no definition, or a footnote is defined twice;
- a footnote definition names a claim, estimate or forecast id that is not in the store.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from harness.agents.report import CHECKED_TABLES, PROSE_SECTIONS
from harness.store import StoreError, StoreView

_REF = re.compile(r"\[\^([^\]\s]+)\](?!:)")
_DEF = re.compile(r"^\[\^([^\]\s]+)\]:\s?(.*)$", re.M)
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}(?:[T ][\d:.]+(?:Z|[+-]\d{2}:\d{2})?)?")
_NUMBER = re.compile(r"(?<![\w.])[-+−]?\d+(?:\.\d+)?%?(?!\w|\.\d)")
_IDS = re.compile(r"\b(?:clm|est|fct)_[\w-]+")
_SENTENCE = re.compile(r"(?<=[.!?])\s+")


@dataclass(frozen=True)
class CheckResult:
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def numbers_in(text: str) -> list[str]:
    """Numbers in ``text``, ignoring footnote refs, dates and digits that are part of a name."""
    text = _REF.sub(" ", text)
    text = _DATE.sub(" ", text)
    return _NUMBER.findall(text)


def _sections(md: str) -> dict[str, str]:
    parts = re.split(r"^## (.+)$", md, flags=re.M)
    return {parts[i].strip(): parts[i + 1] for i in range(1, len(parts) - 1, 2)}


def _split_row(line: str) -> list[str]:
    cells = re.split(r"(?<!\\)\|", line.strip())
    return [c.strip() for c in cells[1:-1]]


def check_report(md: str, store: StoreView) -> CheckResult:
    problems: list[str] = []
    sections = _sections(md)

    for heading in CHECKED_TABLES:
        body = sections.get(heading)
        if body is None:
            problems.append(f"{heading}: section missing")
            continue
        lines = [ln for ln in body.splitlines() if ln.strip().startswith("|")]
        for line in lines[2:]:  # skip header and separator
            cells = _split_row(line)
            if not cells:
                continue
            label = cells[0]
            for cell in cells[1:]:
                nums = numbers_in(cell)
                if nums and not _REF.search(cell):
                    problems.append(
                        f"{heading}: row '{label}' cell '{cell}' has number(s) {nums} "
                        "with no footnote"
                    )

    for heading in PROSE_SECTIONS.values():
        body = sections.get(heading, "")
        for sentence in _SENTENCE.split(body):
            nums = [n for n in numbers_in(sentence) if "." in n or n.endswith("%")]
            if nums and not _REF.search(sentence):
                problems.append(f"{heading}: '{sentence.strip()[:80]}' has {nums} with no footnote")

    definitions: dict[str, str] = {}
    for fid, text in _DEF.findall(md):
        if fid in definitions:
            problems.append(f"footnote [^{fid}] is defined more than once")
        definitions[fid] = text
    for ref in dict.fromkeys(_REF.findall(md)):
        if ref not in definitions:
            problems.append(f"footnote reference [^{ref}] has no definition")
    for fid, text in definitions.items():
        for oid in dict.fromkeys(_IDS.findall(text)):
            try:
                found = store.get(oid)
            except StoreError:
                found = None
            if found is None:
                problems.append(f"footnote [^{fid}] names {oid}, which is not in the store")
    return CheckResult(problems=problems)
