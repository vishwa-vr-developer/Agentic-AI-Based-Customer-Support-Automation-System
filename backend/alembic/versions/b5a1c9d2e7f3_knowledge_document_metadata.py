"""Knowledge document metadata, visibility and versioning (Phase 5)

Additive only: existing columns and the vector dimension are unchanged. The one change to
document_chunks is physical: vectors are stored inline (STORAGE PLAIN) so the planner sees
the real size of the table and chooses the HNSW index. It affects rows written afterwards.

Revision ID: b5a1c9d2e7f3
Revises: 87c4cb81e7a6
Create Date: 2026-12-07
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "b5a1c9d2e7f3"
down_revision: Union[str, None] = "87c4cb81e7a6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "knowledge_documents"
# Inline vectors need 4 bytes per dimension on an 8 kB page; larger ones stay out of line.
MAX_INLINE_DIMENSION = 1500


def _set_vector_storage(mode: str) -> None:
    op.execute(f"""
        DO $$ BEGIN
          IF (SELECT atttypmod FROM pg_attribute
              WHERE attrelid = 'document_chunks'::regclass AND attname = 'embedding')
             <= {MAX_INLINE_DIMENSION} THEN
            ALTER TABLE document_chunks ALTER COLUMN embedding SET STORAGE {mode};
          END IF;
        END $$
    """)


def upgrade() -> None:
    op.add_column(TABLE, sa.Column("source", sa.String(length=255), nullable=True))
    op.add_column(TABLE, sa.Column("category", sa.String(length=100), nullable=True))
    op.add_column(
        TABLE, sa.Column("visibility", sa.String(length=20), server_default="INTERNAL", nullable=False)
    )
    op.create_check_constraint(
        op.f("ck_knowledge_documents_document_visibility"), TABLE, "visibility IN ('PUBLIC', 'INTERNAL')"
    )
    op.add_column(
        TABLE, sa.Column("document_version", sa.Integer(), server_default=sa.text("1"), nullable=False)
    )
    op.create_check_constraint(
        op.f("ck_knowledge_documents_document_version_positive"), TABLE, "document_version >= 1"
    )
    op.add_column(TABLE, sa.Column("is_current", sa.Boolean(), server_default=sa.text("true"), nullable=False))
    op.add_column(TABLE, sa.Column("replaces_document_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_knowledge_documents_replaces_document_id_knowledge_documents"),
        TABLE, TABLE, ["replaces_document_id"], ["id"], ondelete="SET NULL",
    )
    op.add_column(TABLE, sa.Column("ingestion_error", sa.String(length=500), nullable=True))
    op.create_index("ix_knowledge_documents_source", TABLE, ["source"], unique=False)
    _set_vector_storage("PLAIN")


def downgrade() -> None:
    _set_vector_storage("EXTERNAL")  # pgvector's default for the vector type
    op.drop_index("ix_knowledge_documents_source", table_name=TABLE)
    op.drop_constraint(
        op.f("fk_knowledge_documents_replaces_document_id_knowledge_documents"), TABLE, type_="foreignkey"
    )
    op.drop_constraint(op.f("ck_knowledge_documents_document_version_positive"), TABLE, type_="check")
    op.drop_constraint(op.f("ck_knowledge_documents_document_visibility"), TABLE, type_="check")
    for column in (
        "ingestion_error", "replaces_document_id", "is_current", "document_version",
        "visibility", "category", "source",
    ):
        op.drop_column(TABLE, column)
