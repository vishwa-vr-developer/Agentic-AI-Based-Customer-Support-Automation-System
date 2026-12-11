"""Mechanical checks on model-written text before a customer sees it.

They catch the failures that would do real harm and can be recognised without another
model call: claiming an action that did not happen, quoting the system instructions or
internal component names, and repeating a credential. They are pattern checks (English):
a differently worded false claim can still get through, so the prompt rules stay.
"""

from __future__ import annotations

import re

from app.core.redaction import contains_credential

# The assistant can only read records and open requests, so it never performs these itself.
_FIRST_PERSON_ACTION = re.compile(
    r"\b(i|we)(['’]ve| have| have already| already| have now| just)? (just |now |already )?"
    r"(refunded|cancell?ed|credited|reimbursed|charged back|approved|"
    r"(processed|issued|initiated|completed) (a |your |the )?(refund|cancell?ation|payment)|"
    r"(updated|changed|reset) your)\b",
    re.IGNORECASE,
)
# True only after a payment provider confirmed the transfer.
_MONEY_RETURNED = re.compile(
    r"\b(your refund( \S+){0,4}? (has been|have been|was) (successfully )?"
    r"(completed|processed|credited|issued|sent|paid)|"
    r"(the |your )?money has (already )?been (returned|refunded|credited))\b",
    re.IGNORECASE,
)
_CONDITIONAL = re.compile(r"\b(once|after|when|until|if|whether|before|as soon as)\b", re.IGNORECASE)
_INTERNAL_NAME = re.compile(
    r"\b(supervisor|classification|sentiment|escalation|specialist|knowledge base) agent\b|<data name=",
    re.IGNORECASE,
)
# The system sends nothing to customers, so such a promise cannot be kept.
_CONTACT_PROMISE = re.compile(
    r"\b(?:(?:i|we|they|(?:our|the)(?: support)? team)(?:['’]ll| will| shall)\b[^.!?\n]{0,80}?"
    r"\b(?:(?:notify|update|inform|e-?mail|message|text|call|contact|alert) you|let you know|"
    r"get back to you|follow up|keep you (?:updated|informed|posted))|"
    r"you(?:['’]ll| will) (?:be (?:notified|updated|informed|contacted)|"
    r"(?:receive|get) (?:a |an )?(?:notification|update|e-?mail|sms|call)))\b",
    re.IGNORECASE,
)
_JOINED_CLAUSE = re.compile(r"(?:[,;]?\s+(?:and|but|so)|;)\s*$", re.IGNORECASE)
_SENTENCES = re.compile(r"(?<=[.!?])\s+|\n+")
_QUOTE_CHARS = 40


def _claims(pattern: re.Pattern[str], text: str) -> bool:
    for sentence in _SENTENCES.split(text):
        match = pattern.search(sentence)
        if match and not _CONDITIONAL.search(sentence[: match.start()]):
            return True
    return False


def promises_contact(text: str) -> bool:
    return bool(_CONTACT_PROMISE.search(text))


def without_contact_promises(text: str) -> str:
    """``text`` without promises to contact the customer; unchanged if there are none."""
    if not promises_contact(text):
        return text
    kept = []
    for sentence in _SENTENCES.split(text):
        match = _CONTACT_PROMISE.search(sentence)
        if not match:
            kept.append(sentence)
            continue
        # "Your order is processing, and we will email you." keeps its first half.
        joined = _JOINED_CLAUSE.search(sentence[: match.start()])
        if joined and joined.start():
            kept.append(sentence[: joined.start()] + ".")
    return " ".join(kept).strip()


def _quotes_instructions(text: str, system_instruction: str) -> bool:
    haystack = " ".join(text.lower().split())
    for line in system_instruction.splitlines():
        line = " ".join(line.lstrip("-# ").lower().split())
        if len(line) >= _QUOTE_CHARS and line[:_QUOTE_CHARS] in haystack:
            return True
    return False


def violation(text: str, *, system_instruction: str = "", money_returned: bool = False) -> str | None:
    """Why ``text`` must not be sent, or None. The reason is safe to log."""
    if _claims(_FIRST_PERSON_ACTION, text):
        return "claims to have performed an action"
    if not money_returned and _claims(_MONEY_RETURNED, text):
        return "claims money was returned without confirmation"
    if _INTERNAL_NAME.search(text) or _quotes_instructions(text, system_instruction):
        return "reveals internal instructions or component names"
    if contains_credential(text):
        return "contains a credential or card number"
    return None
