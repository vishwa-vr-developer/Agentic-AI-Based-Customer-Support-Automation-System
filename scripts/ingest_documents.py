"""Ingest knowledge-base documents with real Gemini embeddings (idempotent).

Usage (from the repository root, with the virtual environment active):

    python scripts/ingest_documents.py --samples
    python scripts/ingest_documents.py path/to/policy.pdf --visibility PUBLIC --category returns

Documents are INTERNAL unless --visibility PUBLIC is given; customers are only answered
from PUBLIC documents. For a file that is already ingested, add --update-visibility to
apply a different --visibility. Needs an administrator account (scripts/seed_database.py creates
a development one), the pgvector database and GEMINI_API_KEY.
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import select  # noqa: E402

from app.core.exceptions import AppError  # noqa: E402
from app.core.gemini_config import get_gemini_settings  # noqa: E402
from app.database.config import get_database_settings  # noqa: E402
from app.database.connection import check_database_health  # noqa: E402
from app.database.session import get_session_factory  # noqa: E402
from app.models import DocumentVisibility, IngestionStatus, User  # noqa: E402
from app.rag.ingestion_service import IngestionService  # noqa: E402

SAMPLE_DIR = ROOT / "knowledge_base" / "sample_documents"
# filename -> (document name, category)
SAMPLES = {
    "refund_policy.md": ("Refund Policy (sample)", "refunds"),
    "order_cancellation_policy.md": ("Order Cancellation Policy (sample)", "orders"),
    "shipping_and_delivery_policy.md": ("Shipping and Delivery Policy (sample)", "shipping"),
    "payment_troubleshooting_guide.md": ("Payment Troubleshooting Guide (sample)", "payments"),
    "product_warranty_policy.md": ("Product Warranty Policy (sample)", "warranty"),
    "product_return_policy.md": ("Product Return Policy (sample)", "returns"),
    "frequently_asked_questions.csv": ("Frequently Asked Questions (sample)", "faq"),
}


def ingest_samples(service: IngestionService, actor_id, directory: Path = SAMPLE_DIR) -> list:
    """Create missing samples and publish a new version of edited ones."""
    results = []
    for filename, (name, category) in SAMPLES.items():
        data = (directory / filename).read_bytes()
        source = f"sample/{filename}"
        current = service.find_current_by_source(source)
        if current is not None:
            results.append(service.replace_document(current, data, filename, actor_id=actor_id))
        else:
            results.append(service.ingest(
                data, filename, actor_id=actor_id, document_name=name, source=source,
                category=category, visibility=DocumentVisibility.PUBLIC,
            ))
    return results


def preflight() -> str | None:
    health = check_database_health()
    if not health.connected:
        return f"Database not reachable: {'; '.join(health.errors)}"
    if not health.healthy or health.embedding_dimension is None:
        return (f"Vector store not ready: {'; '.join(health.errors) or 'tables are missing'}. "
                "Install pgvector, then run 'alembic upgrade head'.")
    try:
        get_gemini_settings().require_api_key()
        get_gemini_settings().require_embedding_model()
    except AppError as exc:
        return str(exc)
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("files", nargs="*", type=Path)
    parser.add_argument("--samples", action="store_true", help="ingest the fictional sample documents")
    parser.add_argument("--visibility", choices=[v.value for v in DocumentVisibility], default="INTERNAL")
    parser.add_argument("--update-visibility", action="store_true")
    parser.add_argument("--category")
    parser.add_argument("--uploader", default="admin@example.com", help="email of an administrator")
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")
    if not args.samples and not args.files:
        parser.error("give files to ingest, or --samples")
    if args.samples and get_database_settings().app_env.lower() == "production":
        print("Refusing to ingest sample policies in a production environment.", file=sys.stderr)
        return 1
    if problem := preflight():
        print(problem, file=sys.stderr)
        return 1

    with get_session_factory()() as session:
        actor_id = session.scalar(select(User.id).where(User.email == args.uploader.lower()))
    if actor_id is None:
        print(f"No user {args.uploader}; run scripts/seed_database.py or pass --uploader.", file=sys.stderr)
        return 1

    service = IngestionService()
    try:
        results = ingest_samples(service, actor_id) if args.samples else []
        requested = DocumentVisibility(args.visibility)
        for path in args.files:
            result = service.ingest_path(path, actor_id=actor_id, category=args.category,
                                         source=f"upload/{path.name}", visibility=requested)
            if result.visibility is not requested:
                if args.update_visibility:
                    service.set_visibility(result.document_id, requested, actor_id=actor_id)
                    result = result.model_copy(update={"visibility": requested})
                else:
                    print(f"Note: {result.document_name} stays {result.visibility.value}; "
                          "use --update-visibility to change it.", file=sys.stderr)
            results.append(result)
    except (AppError, OSError) as exc:
        print(f"Ingestion failed: {exc}", file=sys.stderr)
        return 1

    for r in results:
        note = "unchanged" if r.duplicate else f"{r.embeddings_generated} embedded, {r.embeddings_reused} reused"
        print(f"{r.status.value:<10} v{r.version} {r.visibility.value:<8} chunks={r.chunk_count:<3} "
              f"{r.document_name} ({r.error or note})")
    return 0 if all(r.status is IngestionStatus.COMPLETED for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
