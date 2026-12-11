"""RAG evaluation on the fictional sample documents.

Offline run: embeddings are a lexical stand-in (hashed bag of words), so the retrieval
scores say how the pipeline behaves, NOT how well Gemini embeddings retrieve. Latency
then covers the database search and application code, without any network call.

Set EVAL_OUTPUT_DIR to also write the results as JSON.
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any

import pytest

from app.core.gemini_config import get_gemini_settings
from app.rag.embedding_manager import EmbeddingManager
from app.rag.evaluation import SAMPLE_CASES, evaluate_answers, evaluate_retrieval, judge_answer
from app.rag.ingestion_service import IngestionService
from app.rag.rag_pipeline import RagPipeline
from app.services.gemini_service import GeminiService
from tests.fixtures.rag_fakes import THRESHOLD

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts"))
from ingest_documents import ingest_samples  # noqa: E402

SAMPLE_DIR = Path(__file__).resolve().parents[3] / "knowledge_base" / "sample_documents"


def _save(name: str, report: dict[str, Any]) -> None:
    if directory := os.environ.get("EVAL_OUTPUT_DIR"):
        Path(directory).mkdir(parents=True, exist_ok=True)
        Path(directory, name).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")


def _ingest(service: IngestionService, admin_id) -> int:
    results = ingest_samples(service, admin_id, SAMPLE_DIR)
    return sum(r.chunk_count for r in results)


def test_every_expected_fact_is_in_its_expected_document() -> None:
    """Guards the labels: a wrong label would silently distort every score."""
    texts = {}
    for path in SAMPLE_DIR.iterdir():
        texts[path.stem] = path.read_text(encoding="utf-8").casefold()
    names = {
        "Refund Policy (sample)": "refund_policy",
        "Order Cancellation Policy (sample)": "order_cancellation_policy",
        "Shipping and Delivery Policy (sample)": "shipping_and_delivery_policy",
        "Payment Troubleshooting Guide (sample)": "payment_troubleshooting_guide",
        "Product Warranty Policy (sample)": "product_warranty_policy",
        "Product Return Policy (sample)": "product_return_policy",
        "Frequently Asked Questions (sample)": "frequently_asked_questions",
    }
    for case in SAMPLE_CASES:
        for document in case.expected_documents:
            for fact in case.expected_facts:
                assert fact.casefold() in texts[names[document]], (case.question, fact)


def test_offline_retrieval_evaluation(knowledge_base) -> None:
    chunks = _ingest(knowledge_base.ingestion, knowledge_base.admin_id)
    report: dict[str, Any] = {"embeddings": "lexical stand-in", "threshold": THRESHOLD, "chunks": chunks}
    for k in (1, 3, 5):
        retrieval = knowledge_base.retrieval(top_k=k)
        report[f"k{k}"] = asdict(evaluate_retrieval(
            lambda q: [c.document_name for c in retrieval.search(q).chunks], k=k
        ))
    _save("rag_offline.json", report)

    # A floor that catches a broken pipeline, not a quality claim.
    assert report["k5"]["hit_rate"] >= 0.8
    assert report["k5"]["recall"] >= report["k3"]["recall"] >= report["k1"]["recall"]


@pytest.mark.live
def test_live_rag_evaluation(knowledge_base) -> None:
    """Real embeddings, answers and judge. Costs roughly 100 model calls."""
    key = get_gemini_settings().gemini_api_key
    if not (key and key.get_secret_value().strip()):
        pytest.skip("GEMINI_API_KEY is not configured: no live call was made")

    embeddings = EmbeddingManager()
    settings = knowledge_base.settings.model_copy(update={"similarity_threshold": 0.5})
    _ingest(IngestionService(knowledge_base.factory, embeddings, settings), knowledge_base.admin_id)
    knowledge_base.embeddings, knowledge_base.settings = embeddings, settings
    retrieval = knowledge_base.retrieval()

    report: dict[str, Any] = {"embeddings": embeddings.model, "threshold": settings.similarity_threshold}
    report["retrieval"] = asdict(evaluate_retrieval(
        lambda q: [c.document_name for c in retrieval.search(q).chunks], k=settings.top_k
    ))
    pipeline, gemini = RagPipeline(retrieval), GeminiService()
    answers = {case.question: pipeline.answer_with_rag(case.question) for case in SAMPLE_CASES}
    report["answers"] = asdict(evaluate_answers(answers.__getitem__))
    verdicts = [
        judge_answer(gemini, question, result)
        for question, result in answers.items()
        if result.retrieved_sources
    ]
    report["judge_estimates"] = {
        "method": "one Gemini call per answer with retrieved passages",
        "judged": len(verdicts),
        "faithful": sum(v.grounded for v in verdicts),
        "relevant": sum(v.relevant for v in verdicts),
    }
    _save("rag_live.json", report)
    assert report["retrieval"]["hit_rate"] >= 0.8
