"""Retrieval, reranking, context building, grounded generation and evaluation."""

from __future__ import annotations

import sys
import uuid
from pathlib import Path

import pytest

from app.core.exceptions import InvalidInputError
from app.core.grounding import unsupported_figures
from app.rag.context_builder import build_context
from app.rag.evaluation import (
    SAMPLE_CASES,
    EvaluationCase,
    evaluate_answers,
    evaluate_retrieval,
    precision_at_k,
    recall_at_k,
    reciprocal_rank,
)
from app.rag.rag_pipeline import RagPipeline
from app.rag.reranker import GeminiReranker
from app.rag.schemas import (
    NOT_FOUND_MESSAGE,
    UNAVAILABLE_ANSWER,
    EvidenceLevel,
    RetrievalStatus,
    RetrievedChunk,
)
from tests.fixtures import ai_fakes
from tests.fixtures.agent_fakes import FakeBrain, make_deps, reply

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts"))
from ingest_documents import ingest_samples  # noqa: E402

REFUND_LABEL = "Refund Policy (sample) - How and when money is returned"
QUESTION = "How long does an approved refund take to reach me?"


def chunk(text: str, score: float = 0.8, index: int = 0, document: str = "Doc", **extra) -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=uuid.uuid4(), document_id=uuid.uuid5(uuid.NAMESPACE_DNS, document), chunk_index=index,
        chunk_content=text, document_name=document, similarity_score=score, **extra,
    )


@pytest.fixture
def samples(knowledge_base):
    ingest_samples(knowledge_base.ingestion, knowledge_base.admin_id)
    return knowledge_base


def pipeline(retrieval, brain: FakeBrain) -> RagPipeline:
    return RagPipeline(retrieval, make_deps(brain).responses)


# ------------------------------------------------------------------- units
def test_context_is_deduplicated_limited_and_grouped():
    chunks = [
        chunk("beta second", 0.9, 1, "B"),
        chunk("alpha", 0.8, 0, "A"),
        chunk("beta first", 0.7, 0, "B"),
        chunk("Alpha", 0.6, 3, "A"),
        chunk("gamma", 0.5, 0, "C"),
    ]
    built = build_context(chunks, max_chunks=3, max_chars=10_000)
    assert [c.chunk_content for c in built.chunks] == ["beta first", "beta second", "alpha"]
    assert (built.duplicates_removed, built.over_budget) == (1, 1)
    assert build_context(chunks, max_chunks=5, max_chars=12).over_budget > 0


def test_source_labels_are_customer_safe():
    labelled = chunk("x", section_title="Fees", page_number=2, source="upload/secret/path.pdf")
    assert labelled.label == "Doc - Fees (p. 2)"


def test_reranker_orders_and_drops_unrelated_passages():
    chunks = [chunk("a", 0.9), chunk("b", 0.8), chunk("c", 0.7)]
    brain = FakeBrain(rerank={"scores": [{"index": 0, "relevance": 0}, {"index": 2, "relevance": 3},
                                         {"index": 1, "relevance": 1}]})
    ranked = GeminiReranker(make_deps(brain).gemini).rerank("q", chunks, limit=5)
    assert [c.chunk_content for c in ranked] == ["c", "b"]


def test_reranker_failure_keeps_similarity_order():
    brain = FakeBrain(rerank=ai_fakes.api_error(400))
    chunks = [chunk("a"), chunk("b"), chunk("c")]
    assert GeminiReranker(make_deps(brain).gemini).rerank("q", chunks, limit=2) == chunks[:2]


@pytest.mark.parametrize(
    ("answer", "supplied", "invented"),
    [
        ("It takes 5 to 7 days.", "usually 5 to 7 business days", set()),
        ("Rs. 1,299.00 applies", "price 1299", set()),
        ("You have 7 days.", "within seven days", set()),
        ("1. Open the case\n2. Hold the button", "open the case, hold the button", set()),
        ("You have 45 days.", "within 10 days", {"45"}),
    ],
)
def test_figure_grounding(answer, supplied, invented):
    assert unsupported_figures(answer, supplied) == invented


def test_metrics():
    retrieved, expected = ["x", "a", "a"], frozenset({"a", "b"})
    assert precision_at_k(retrieved, expected, 3) == pytest.approx(2 / 3)
    assert recall_at_k(retrieved, expected, 3) == 0.5
    assert reciprocal_rank(retrieved, expected) == 0.5
    cases = [EvaluationCase("q1", frozenset({"a"})), EvaluationCase("q2", frozenset())]
    report = evaluate_retrieval({"q1": ["b", "a"], "q2": []}.__getitem__, cases, k=2)
    assert (report.hit_rate, report.mean_reciprocal_rank, report.no_context_accuracy) == (1.0, 0.5, 1.0)


# ------------------------------------------------------- retrieval on pgvector
def test_semantic_retrieval_ranks_the_matching_passage_first(samples):
    hits = samples.retrieval().retriever.retrieve(QUESTION)
    assert hits[0].label == REFUND_LABEL
    scores = [h.similarity_score for h in hits]
    assert scores == sorted(scores, reverse=True) and scores[-1] >= samples.settings.similarity_threshold
    assert hits[0].document_name and hits[0].source == "sample/refund_policy.md"


def test_relevance_threshold_filters_results(samples):
    assert samples.retrieval(similarity_threshold=0.99).search(QUESTION).chunks == []
    assert len(samples.retrieval(similarity_threshold=-1.0).search(QUESTION, top_k=3).chunks) == 3


# ------------------------------------------------------------------ pipeline
def test_grounded_answer_with_sources(samples):
    brain = FakeBrain(reply=reply("Approved refunds arrive within 5 to 7 business days.",
                                  sources=(REFUND_LABEL, "Invented source")))
    result = pipeline(samples.retrieval(), brain).answer_with_rag(QUESTION)
    assert result.retrieval_status is RetrievalStatus.SUCCESS
    assert result.cited_sources == [REFUND_LABEL]
    assert result.evidence in (EvidenceLevel.HIGH, EvidenceLevel.MODERATE)
    assert result.requires_human_review is False
    prompt = brain.calls[-1][1]
    assert "5 to 7 business days" in prompt and '<data name="knowledge_base">' in prompt


def test_answer_with_an_invented_figure_is_never_returned(samples):
    brain = FakeBrain(reply=reply("Refunds arrive in 45 days.", sources=(REFUND_LABEL,)))
    result = pipeline(samples.retrieval(), brain).answer_with_rag(QUESTION)
    assert result.answer == UNAVAILABLE_ANSWER and "45" not in result.answer
    assert result.requires_human_review


def test_uncited_answer_is_flagged_for_review(samples):
    brain = FakeBrain(reply=reply("Refunds go back to your payment method."))
    result = pipeline(samples.retrieval(), brain).answer_with_rag(QUESTION)
    assert result.evidence is EvidenceLevel.LOW and result.requires_human_review


def test_no_relevant_context_never_calls_the_model(samples):
    brain = FakeBrain()
    result = pipeline(samples.retrieval(similarity_threshold=0.9), brain).answer_with_rag(
        "Do you offer student discounts?"
    )
    assert result.retrieval_status is RetrievalStatus.NO_RELEVANT_DOCUMENTS
    assert result.answer == NOT_FOUND_MESSAGE and result.requires_human_review
    assert result.retrieved_sources == [] and brain.calls == []


def test_embedding_failure_is_reported_not_raised(samples):
    samples.client.models.embed_content.side_effect = ai_fakes.api_error(401, message="provider detail")
    result = pipeline(samples.retrieval(), FakeBrain()).answer_with_rag(QUESTION)
    assert result.retrieval_status is RetrievalStatus.FAILED and result.requires_human_review
    assert "provider detail" not in result.answer


def test_generation_failure_is_reported(samples):
    result = pipeline(samples.retrieval(), FakeBrain(reply=ai_fakes.api_error(400))).answer_with_rag(QUESTION)
    assert result.answer == UNAVAILABLE_ANSWER and result.evidence is EvidenceLevel.NONE


def test_disabled_and_empty_queries():
    disabled = RagPipeline(None, make_deps(FakeBrain()).responses)
    assert disabled.answer_with_rag("x").retrieval_status is RetrievalStatus.DISABLED
    with pytest.raises(InvalidInputError):
        disabled.answer_with_rag("  ")


def test_evaluation_harness_runs_end_to_end(samples):
    """Verifies the harness only: the numbers reflect the lexical stand-in, not Gemini."""
    retrieval = samples.retrieval()
    report = evaluate_retrieval(lambda q: [c.document_name for c in retrieval.search(q).chunks])
    assert report.answerable_cases == sum(c.answerable for c in SAMPLE_CASES)
    assert 0 <= report.precision <= 1 and 0 <= report.hit_rate <= 1
    answers = evaluate_answers(pipeline(retrieval, FakeBrain()).answer_with_rag)
    assert 0 <= answers.completeness <= 1 and answers.no_context_behaviour is not None
