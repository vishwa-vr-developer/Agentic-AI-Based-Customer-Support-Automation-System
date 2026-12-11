"""Best-effort masking of secrets and payment data in logs and model inputs."""

from __future__ import annotations

import re

_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"AIza[0-9A-Za-z_\-]{20,}"), "[REDACTED_API_KEY]"),
    (re.compile(r"eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}"), "[REDACTED_TOKEN]"),
    (re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._\-]{12,}"), r"\1 [REDACTED_TOKEN]"),
    (re.compile(r"(?i)\b(password|passwd|pwd|secret|api[_\-]?key|cvv|cvc)\b(\s*(?:[:=]|is)\s*)\S+"),
     r"\1\2[REDACTED]"),
    (re.compile(r"(://[^:/@\s]+:)[^@\s]+(@)"), r"\1***\2"),
)
_CARD_CANDIDATE = re.compile(r"(?<![\w-])(?:\d[ -]?){12,18}\d(?![\w-])")


def _luhn_valid(digits: str) -> bool:
    total = 0
    for position, char in enumerate(reversed(digits)):
        value = int(char)
        if position % 2:
            value = value * 2 - 9 if value > 4 else value * 2
        total += value
    return total % 10 == 0


def _mask_card(match: re.Match[str]) -> str:
    digits = re.sub(r"\D", "", match.group(0))
    return "[REDACTED_CARD]" if _luhn_valid(digits) else match.group(0)


def redact(text: str) -> str:
    """Return ``text`` with API keys, tokens, passwords, URL passwords and card numbers masked."""
    for pattern, replacement in _PATTERNS:
        text = pattern.sub(replacement, text)
    return _CARD_CANDIDATE.sub(_mask_card, text)


def mask_email(email: str) -> str:
    local, _, domain = email.partition("@")
    return f"{local[:1]}***@{domain}" if domain else "***"


def mask_phone(phone: str | None) -> str | None:
    if not phone:
        return None
    digits = re.sub(r"\D", "", phone)
    return f"***{digits[-4:]}"


def mask_payment_method(label: str) -> str:
    """Payment method labels hold no secrets by design; mask anything identifying anyway."""
    label = redact(label)
    label = re.sub(r"[\w.\-]+@[\w.\-]+", lambda m: mask_email(m.group(0)), label)
    return re.sub(r"\d[\d -]{3,}\d", lambda m: "****" + re.sub(r"\D", "", m.group(0))[-4:], label)


def contains_credential(text: str) -> bool:
    """True if ``text`` holds an API key, token, URL password or card number.

    Unlike :func:`redact` this ignores phrases such as "password is ...", which ordinary
    help text uses without containing a secret.
    """
    if any(pattern.search(text) for pattern, _ in (*_PATTERNS[:3], _PATTERNS[4])):
        return True
    return _CARD_CANDIDATE.sub(_mask_card, text) != text
