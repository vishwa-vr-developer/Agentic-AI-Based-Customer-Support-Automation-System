"""Display formatting. Stored values are shown as they are; nothing is estimated."""

from __future__ import annotations

import re
from datetime import datetime
from decimal import Decimal, InvalidOperation

from utils.constants import LABELS

MISSING = "Not available"
_MARKDOWN = re.compile(r"([\\`*_{}\[\]()<>#+\-.!|~$:=&])")
# Web addresses become clickable by themselves; an invisible character stops that.
_AUTOLINK = re.compile(r"(?i)\b(?:(?:https?|ftp)(?=://)|www(?=\.))")


def escape(text: object) -> str:
    """Text from the API shown through Markdown: no links, images, HTML or formulas."""
    unlinked = _AUTOLINK.sub(lambda match: f"{match.group(0)}\u2060", str(text))
    return _MARKDOWN.sub(r"\\\1", unlinked)


def escape_block(text: object) -> str:
    """Like :func:`escape`, keeping line breaks."""
    return "  \n".join(escape(line.strip()) for line in str(text).splitlines())


def label(value: str | None) -> str:
    if not value:
        return MISSING
    return LABELS.get(value, value.replace("_", " ").capitalize())


def money(amount: object, currency: str | None) -> str:
    try:
        number = f"{Decimal(str(amount)):,.2f}"
    except (InvalidOperation, ValueError):
        return MISSING
    return f"{currency} {number}" if currency else number


def when(value: str | None) -> str:
    """An ISO timestamp as sent by the API (in the server's time zone)."""
    if not value:
        return MISSING
    try:
        return datetime.fromisoformat(value).strftime("%d %b %Y, %H:%M")
    except ValueError:
        return value


def day(value: str | None) -> str:
    if not value:
        return MISSING
    try:
        return datetime.fromisoformat(value).strftime("%d %b %Y")
    except ValueError:
        return value
