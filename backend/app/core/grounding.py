"""Mechanical check that figures in an answer were actually supplied.

Policy answers live or die on numbers (days, fees, limits), and an invented one is the
most harmful kind of hallucination that can be detected without another model call.
It cannot detect unsupported wording; the prompt handles that.
"""

from __future__ import annotations

import re

_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
_LIST_MARKER = re.compile(r"(?m)^\s*\d{1,2}[.)]\s+")
_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "fourteen": 14, "fifteen": 15,
    "twenty": 20, "thirty": 30, "sixty": 60, "ninety": 90,
}


def _normalise(number: str) -> str:
    value = number.replace(",", "")
    return value.rstrip("0").rstrip(".") if "." in value else value


def figures(text: str) -> set[str]:
    return {_normalise(n) for n in _NUMBER.findall(text)}


def unsupported_figures(answer: str, supplied: str) -> set[str]:
    """Numbers written in ``answer`` that appear nowhere in the ``supplied`` material."""
    allowed = figures(supplied)
    allowed |= {str(v) for word, v in _WORDS.items() if re.search(rf"\b{word}\b", supplied, re.I)}
    return figures(_LIST_MARKER.sub("", answer)) - allowed
