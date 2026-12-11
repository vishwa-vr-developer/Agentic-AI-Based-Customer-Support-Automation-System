"""Conservative text normalisation that does not change meaning.

NFC (not NFKC) is used so symbols such as fractions and superscripts keep their value.
Words are never rejoined across hyphenated line breaks ("non-\\nrefundable").
"""

from __future__ import annotations

import re
import unicodedata

_INVISIBLE = re.compile("[\u00ad\u200b-\u200f\u2060\ufeff]")
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")
_SPACES = re.compile("[ \t  -  ]+")


def clean_text(text: str) -> str:
    text = unicodedata.normalize("NFC", text)
    for separator in ("\r\n", "\r", "\f", " ", " "):
        text = text.replace(separator, "\n")
    text = _CONTROL.sub(" ", _INVISIBLE.sub("", text))
    lines = []
    for line in text.split("\n"):
        indent = len(line) - len(line.lstrip(" "))  # keep list nesting
        body = _SPACES.sub(" ", line).strip()
        lines.append(" " * min(indent, 8) + body if body else "")
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
