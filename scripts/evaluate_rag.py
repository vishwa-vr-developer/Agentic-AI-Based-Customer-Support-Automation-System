"""Measure RAG quality on the sample documents with the REAL database and Gemini.

    python scripts/ingest_documents.py --samples
    python scripts/evaluate_rag.py              # retrieval metrics (embedding calls only)
    python scripts/evaluate_rag.py --answers    # also generate and score answers

The score table shows how similar relevant and irrelevant questions look to the
embedding model; use it to choose RAG_SIMILARITY_THRESHOLD.
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.core.exceptions import AppError  # noqa: E402
from app.rag.config import get_rag_settings  # noqa: E402
from app.rag.evaluation import SAMPLE_CASES, evaluate_answers, evaluate_retrieval  # noqa: E402
from app.rag.rag_pipeline import RagPipeline  # noqa: E402
from app.rag.retrieval_service import create_retrieval_service  # noqa: E402
from ingest_documents import preflight  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--answers", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")
    if problem := preflight():
        print(problem, file=sys.stderr)
        return 1
    settings = get_rag_settings()
    retrieval = create_retrieval_service(settings=settings)
    if retrieval is None:
        print("RAG_ENABLED is false.", file=sys.stderr)
        return 1

    try:
        print(f"{'best':>6}  {'answerable':<10}  question")
        for case in SAMPLE_CASES:
            hits = retrieval.retriever.retrieve(case.question, top_k=1, similarity_threshold=-1.0)
            best = f"{hits[0].similarity_score:.3f}" if hits else "-"
            print(f"{best:>6}  {str(case.answerable):<10}  {case.question}")

        report = evaluate_retrieval(
            lambda q: [c.document_name for c in retrieval.search(q).chunks],
            k=settings.top_k,
        )
        print(f"\nthreshold={settings.similarity_threshold} top_k={report.k}")
        print(report)
        if args.answers:
            print(evaluate_answers(RagPipeline(retrieval).answer_with_rag))
    except AppError as exc:
        print(f"Evaluation failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
