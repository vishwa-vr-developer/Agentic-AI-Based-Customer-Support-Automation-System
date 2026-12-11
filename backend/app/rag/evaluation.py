"""RAG evaluation: deterministic retrieval and answer metrics, plus an optional LLM judge.

Metrics are only as meaningful as the embeddings and model used to produce the results:
run ``scripts/evaluate_rag.py`` against the real services before quoting any number.
Retrieval is scored per document (a chunk is relevant if its document is expected).
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from math import ceil
from statistics import mean, median
from time import perf_counter

from pydantic import BaseModel, Field

from app.core.prompts import PromptTemplate, render_blocks
from app.rag.schemas import EvidenceLevel, RagAnswer
from app.services.gemini_service import GeminiService


@dataclass(frozen=True)
class EvaluationCase:
    question: str
    expected_documents: frozenset[str]  # empty = the knowledge base cannot answer this
    expected_facts: tuple[str, ...] = ()
    topic: str = ""

    @property
    def answerable(self) -> bool:
        return bool(self.expected_documents)


def _case(topic: str, question: str, document: str | None, *facts: str) -> EvaluationCase:
    return EvaluationCase(question, frozenset([document] if document else []), facts, topic)


REFUND = "Refund Policy (sample)"
CANCEL = "Order Cancellation Policy (sample)"
SHIPPING = "Shipping and Delivery Policy (sample)"
PAYMENT = "Payment Troubleshooting Guide (sample)"
WARRANTY = "Product Warranty Policy (sample)"
RETURNS = "Product Return Policy (sample)"
FAQ = "Frequently Asked Questions (sample)"

# Questions about the fictional documents in knowledge_base/sample_documents/.
SAMPLE_CASES: tuple[EvaluationCase, ...] = (
    _case("refund policy", "How long does an approved refund take to reach me?", REFUND, "5 to 7"),
    _case("refund policy", "Are gift cards refundable?", REFUND, "not refundable"),
    _case("order cancellation", "Can I cancel my order after it has been shipped?", CANCEL, "cannot"),
    _case("order cancellation", "Is there a fee to cancel before shipping?", CANCEL, "free"),
    _case("delivery timelines", "How many days does standard delivery take?", SHIPPING, "3 to 5"),
    _case("shipping charges", "What is the shipping charge for a small order?", SHIPPING, "79"),
    _case("payment failures", "My payment failed but the money was deducted. What happens?", PAYMENT, "5 to 7"),
    _case("product warranty", "How long is the warranty on earbuds?", WARRANTY, "12"),
    _case("return eligibility", "Within how many days can I return a product?", RETURNS, "10"),
    _case("product usage", "How do I pair the wireless earbuds with my phone?", FAQ, "Bluetooth"),
    _case("product usage", "Can the speaker be used in the rain?", FAQ, "water resistant"),
    _case("refund policy", "How is a cash on delivery order refunded?", REFUND, "bank transfer"),
    _case("refund policy", "Where does the money of an approved refund go?", REFUND, "original payment method"),
    _case("order cancellation", "When is the money for a cancelled prepaid order sent back?", CANCEL, "3 business days"),
    _case("delivery timelines", "How fast is express delivery?", SHIPPING, "1 to 2"),
    _case("shipping charges", "From what order value is standard shipping free?", SHIPPING, "999"),
    _case("tracking", "I have not seen my tracking information yet, how long does it take?", SHIPPING, "24 hours"),
    _case("payment failures", "My card was declined. What should I check?", PAYMENT, "expired"),
    _case("payment failures", "How long can a UPI payment stay pending?", PAYMENT, "24 hours"),
    _case("payment safety", "Will your staff ask me for my one-time code?", PAYMENT, "never"),
    _case("product warranty", "How long is the warranty on a backpack?", WARRANTY, "6"),
    _case("product warranty", "Does the warranty cover physical damage?", WARRANTY, "not covered"),
    _case("return eligibility", "Can I return opened earbuds?", RETURNS, "hygiene"),
    _case("return process", "How soon is the courier pickup for a return?", RETURNS, "2 business days"),
    _case("product usage", "How long does the fitness band take to charge?", FAQ, "2 hours"),
    _case("support", "What are your customer support hours?", FAQ, "9 AM"),
    _case("no context", "Do you offer student discounts?", None),
    _case("no context", "What is your policy on international warranty transfers to pets?", None),
    _case("no context", "Which stocks should I invest in?", None),
    _case("no context", "Do you have a physical store in Chennai?", None),
    _case("no context", "Can I pay with cryptocurrency?", None),
    _case("no context", "What is the interest rate on your instalment plan?", None),
)


# ----------------------------------------------------------------- retrieval
def precision_at_k(retrieved: Sequence[str], expected: frozenset[str], k: int) -> float:
    return sum(name in expected for name in retrieved[:k]) / k


def recall_at_k(retrieved: Sequence[str], expected: frozenset[str], k: int) -> float:
    return len(expected & set(retrieved[:k])) / len(expected)


def reciprocal_rank(retrieved: Sequence[str], expected: frozenset[str]) -> float:
    return next((1 / rank for rank, name in enumerate(retrieved, 1) if name in expected), 0.0)


@dataclass
class RetrievalReport:
    k: int
    answerable_cases: int
    precision: float
    recall: float
    mean_reciprocal_rank: float
    hit_rate: float
    no_context_accuracy: float | None  # unanswerable questions that retrieved nothing
    context_relevance: float  # answerable: share of retrieved passages from an expected document
    latency_ms_median: float
    latency_ms_p95: float
    misses: list[str] = field(default_factory=list)


def evaluate_retrieval(
    search: Callable[[str], Sequence[str]],
    cases: Sequence[EvaluationCase] = SAMPLE_CASES,
    *,
    k: int = 5,
) -> RetrievalReport:
    """``search(question)`` returns document names, best first (one per retrieved passage)."""
    results, latencies = [], []
    for case in cases:
        started = perf_counter()
        names = list(search(case.question))
        latencies.append((perf_counter() - started) * 1000)
        results.append((case, names))
    latencies.sort()
    answerable = [(c, r) for c, r in results if c.answerable]
    unanswerable = [r for c, r in results if not c.answerable]
    return RetrievalReport(
        k=k,
        answerable_cases=len(answerable),
        precision=mean(precision_at_k(r, c.expected_documents, k) for c, r in answerable),
        recall=mean(recall_at_k(r, c.expected_documents, k) for c, r in answerable),
        mean_reciprocal_rank=mean(reciprocal_rank(r, c.expected_documents) for c, r in answerable),
        hit_rate=mean(bool(c.expected_documents & set(r[:k])) for c, r in answerable),
        no_context_accuracy=mean(not r for r in unanswerable) if unanswerable else None,
        context_relevance=mean(
            sum(name in c.expected_documents for name in r) / len(r) if r else 0.0 for c, r in answerable
        ),
        latency_ms_median=round(median(latencies), 2),
        latency_ms_p95=round(latencies[max(0, ceil(0.95 * len(latencies)) - 1)], 2),
        misses=[c.question for c, r in answerable if not c.expected_documents & set(r[:k])],
    )


# ------------------------------------------------------------------- answers
@dataclass
class AnswerReport:
    source_attribution: float  # answerable: an expected document was cited
    completeness: float  # answerable: share of expected facts present in the answer
    no_context_behaviour: float | None  # unanswerable: no answer claimed, review requested
    failures: list[str] = field(default_factory=list)


def evaluate_answers(
    answer: Callable[[str], RagAnswer], cases: Sequence[EvaluationCase] = SAMPLE_CASES
) -> AnswerReport:
    attribution: list[bool] = []
    completeness: list[float] = []
    no_context: list[bool] = []
    failures: list[str] = []
    for case in cases:
        result = answer(case.question)
        if not case.answerable:
            ok = result.evidence is EvidenceLevel.NONE and result.requires_human_review
            no_context.append(ok)
        else:
            names = {c.document_name for c in result.retrieved_sources if c.label in result.cited_sources}
            cited = bool(names & case.expected_documents)
            found = [f.casefold() in result.answer.casefold() for f in case.expected_facts]
            attribution.append(cited)
            completeness.append(mean(found) if found else 1.0)
            ok = cited and all(found)
        if not ok:
            failures.append(case.question)
    return AnswerReport(
        source_attribution=mean(attribution) if attribution else 0.0,
        completeness=mean(completeness) if completeness else 0.0,
        no_context_behaviour=mean(no_context) if no_context else None,
        failures=failures,
    )


# ---------------------------------------------------------- optional LLM judge
class AnswerVerdict(BaseModel):
    grounded: bool  # faithfulness: nothing in the answer goes beyond the passages
    relevant: bool  # the answer addresses the question asked
    unsupported_statements: list[str] = Field(default_factory=list)


_JUDGE_PROMPT = PromptTemplate(
    name="answer_judge",
    role="You audit customer-support answers.",
    task=(
        "Decide whether every factual statement in the answer is supported by the passages, and "
        "whether the answer addresses the question."
    ),
    input_requirements="<data name=\"question\">, <data name=\"passages\"> and <data name=\"answer\">.",
    output_requirements=(
        "grounded (true only if everything is supported), relevant (true only if the question is "
        "answered or the answer says it cannot be) and any unsupported statements."
    ),
    context_handling="Use only the passages. Do not use outside knowledge.",
)


def judge_answer(gemini: GeminiService, question: str, result: RagAnswer) -> AnswerVerdict:
    """Costs one model call per answer. A model's opinion: report it as an estimate."""
    return gemini.generate_structured_response(
        render_blocks({
            "question": question,
            "passages": [c.chunk_content for c in result.retrieved_sources],
            "answer": result.answer,
        }),
        AnswerVerdict,
        system_instruction=_JUDGE_PROMPT.system_instruction(),
    ).data
