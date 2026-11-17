"""Footnote and number rules shared by the report check and the reporter's tool.

Markdown footnote references look like ``[^c3]``; definitions like ``[^c3]: text`` at the start
of a line. :func:`numbers_in` finds numbers while ignoring footnote references, ISO dates and
digits that are part of a name (``ABC1``, ``agent-2``). :func:`unfootnoted_prose_numbers`
applies the prose rule: a sentence with a decimal number or a percentage must contain a
footnote reference (dates and whole-number counts are exempt).
"""

from __future__ import annotations

import re

REF = re.compile(r"\[\^([^\]\s]+)\](?!:)")
DEFINITION = re.compile(r"^\[\^([^\]\s]+)\]:\s?(.*)$", re.M)
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}(?:[T ][\d:.]+(?:Z|[+-]\d{2}:\d{2})?)?")
_NUMBER = re.compile(r"(?<![\w.])[-+−]?\d+(?:\.\d+)?%?(?!\w|\.\d)")
_SENTENCE = re.compile(r"(?<=[.!?])\s+")


def numbers_in(text: str) -> list[str]:
    text = REF.sub(" ", text)
    text = _DATE.sub(" ", text)
    return _NUMBER.findall(text)


def unfootnoted_prose_numbers(text: str) -> list[tuple[str, list[str]]]:
    """(sentence, decimals/percentages) for every sentence that breaks the prose rule."""
    found = []
    for sentence in _SENTENCE.split(text):
        nums = [n for n in numbers_in(sentence) if "." in n or n.endswith("%")]
        if nums and not REF.search(sentence):
            found.append((sentence.strip(), nums))
    return found
