"""Deterministic business rules (English keyword patterns).

Safety-critical routing must not depend only on a model's judgement. These patterns can
only ADD caution (more review, more agents); they never approve or execute anything.
"""

from __future__ import annotations

import re

from app.models.enums import RefundReason


def _compile(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern, re.IGNORECASE)


SAFETY = _compile(
    r"\b(caught fire|on fire|smok(e|ing)|spark(s|ed|ing)?|melt(ed|ing)?|explod\w*|electric shock|"
    r"(gave|got|getting) (me |us )?an? shock|injur\w*|burn(ed|t)? (me|my))\b"
)
LEGAL_OR_FRAUD = _compile(
    r"\b(lawyer|legal action|sue|consumer (court|forum)|report (you|this) to|police|fraud\w*|scam\w*|"
    r"theft|stole|stolen|steal(ing)?)\b"
)
HUMAN_REQUEST = _compile(
    r"\b(real person|human( agent| being| support)?|live agent|representative|"
    r"(talk|speak|connect me|transfer me) (to|with) (a |an |your |the )?(person|someone|agent|manager|supervisor|human)|"
    r"(put|get|pass|take|bring) me (through |over )?(to )?(a |an |the |your )?"
    r"(person|someone|agent|manager|supervisor|human)|"
    r"(i|we) (want|need|would like|demand) (to (see|get|have) )?(a |an |the |your )?(supervisor|manager)|"
    r"escalate (this|my|the|it)|"
    r"(somebody|someone|anyone)\b[^.?!]{0,30}\b(call|phone|ring) me|"
    r"(do not|don'?t) want (to (talk|speak) (to|with) )?(a |another )?(bot|robot|chatbot))\b"
)
PAYMENT_DISPUTE = _compile(
    r"(charged (me )?(twice|two times|again)|double[- ]?charg\w*|duplicate (charge|payment)|"
    r"unauthori[sz]ed|did ?n.t (make|authori[sz]e)|\bi (never|did not) (made|make|authori[sz]ed?)|"
    r"chargeback|dispute|fraud\w*)"
)
ACCOUNT_PROTECTED = _compile(
    r"(hack\w*|compromised|someone (else )?(is |has )?(used|using|accessed)|unauthori[sz]ed|"
    r"password|log ?in|sign ?in|locked out|account (is )?locked|(delete|close|deactivate) (my )?account|"
    r"(change|update) (my )?(email|phone|mobile)|verification code|otp|"
    r"(can'?t|cannot|can not|unable to) (get ?in(to)?|access|open) (to )?my account|"
    r"(someone|somebody)( else)?\b[^.?!]{0,40}\bmy account)"
)
ACCOUNT_SECURITY_INCIDENT = _compile(r"(hack\w*|compromised|unauthori[sz]ed|someone (else )?(is |has )?)")
# A question about whether a refund is possible, as opposed to asking for one.
ELIGIBILITY_QUESTION = _compile(
    r"\beligib\w*|\bqualif(y|ies|ied)\b|\b(can|could|may) i (still )?return\b|"
    r"\b(can|could|may) i still (get (a |my )?(refund|money back))|\bis it too late\b"
)
QUESTION_FORM = _compile(r"\?|^\s*(am|is|are|can|could|would|will|does|do|may)\b")
EXPLICIT_REFUND_REQUEST = _compile(
    r"\b(i (want|need|would like|am requesting) (a |my |to (get|request|claim) (a |my )?)?"
    r"(refund|money back|reimbursement)|please (refund|give|send|process|open|issue)|refund me|"
    r"give me (a |my )?(refund|money)|send (me )?my money)"
)
REFUND_WORDS = _compile(r"\b(refund\w*|money back|reimburse\w*)\b")
PAYMENT_WORDS = _compile(
    r"\b(charged|double[- ]?charg\w*|debited|deducted|transaction|payment (failed|pending|issue|problem))\b"
)
ACCOUNT_DATA = _compile(
    r"\b(my (account (status|details|information)|profile|(support )?tickets?|support requests?|"
    r"order history|past orders|recent orders)|status of my (account|ticket)|is my account)\b"
)
HOW_TO = _compile(r"\bhow (do|can|to|would|should)\b")
ADDRESS_WORDS = _compile(r"\b(address|where (is it|will it be) (going|sent))\b")
IDENTIFIER_TOKEN = _compile(r"\b[a-z]{2,5}-[a-z0-9-]+")

# A message that is nothing but a greeting (use with fullmatch).
GREETING = _compile(
    r"\W*(hi+|hello+|hey+|good (morning|afternoon|evening)|vanakkam|namaste)( there| team)?\W*"
)

# First match wins. These only describe the request; they never decide a refund.
_REFUND_REASONS: tuple[tuple[RefundReason, re.Pattern[str]], ...] = (
    (RefundReason.DUPLICATE_CHARGE, _compile(r"(charged (me )?(twice|two times)|double[- ]?charg|duplicate (charge|payment))")),
    (RefundReason.WRONG_ITEM, _compile(r"\b(wrong|different) (item|product|one|colou?r|size|model)\b")),
    (RefundReason.DAMAGED_ITEM, _compile(r"\b(damaged|cracked|dented|torn|crushed)\b")),
    (RefundReason.DEFECTIVE_ITEM, _compile(r"\b(defective|faulty|broken|not working|stopped working|does ?n.t work|dead)\b")),
    (RefundReason.NOT_DELIVERED, _compile(r"(never (arrived|received|came)|not (been )?(delivered|received)|did ?n.t (arrive|receive|get it))")),
    (RefundReason.NOT_AS_DESCRIBED, _compile(r"not as (described|advertised|shown)")),
    (RefundReason.ORDER_CANCELLED, _compile(r"\bcancel(l?ed|lation)?\b")),
    (RefundReason.CHANGED_MIND, _compile(r"(changed my mind|no longer (need|want)|do ?n.t (want|need) it)")),
)


ORDER_NUMBER = _compile(r"\bORD-[A-Z0-9]+(?:-[A-Z0-9]+)*\b")
# "And what about the payment for it?": the order is named earlier in the conversation.
REFERS_BACK = _compile(r"\b(it|its|that|this|same)\b")


def order_number_from_history(history: list[dict[str, str]], message: str) -> str | None:
    """The order number a message points back to ("it", "that order"), or None.

    Only used when the message names no order itself. The number is still checked against
    the customer's own records by the tools, like any number the customer types.
    """
    if ORDER_NUMBER.search(message) or not REFERS_BACK.search(message):
        return None
    for item in reversed(history):
        content = item.get("content", "")
        if content == message:
            continue
        found = ORDER_NUMBER.findall(content)
        if found:
            return found[-1].upper()
    return None


def refund_reason(message: str) -> RefundReason:
    return next((code for code, pattern in _REFUND_REASONS if pattern.search(message)), RefundReason.UNSPECIFIED)
