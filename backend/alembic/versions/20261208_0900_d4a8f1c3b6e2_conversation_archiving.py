"""Conversation archiving (FastAPI backend, Phase 7)

Additive: one nullable column, so that deleting a conversation through the API hides it
without removing messages or execution logs.

Downgrading drops the column: archived conversations become visible again.

Revision ID: d4a8f1c3b6e2
Revises: c7d2e4f6a1b9
Create Date: 2026-12-08 09:00:00+00:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "d4a8f1c3b6e2"
down_revision: Union[str, None] = "c7d2e4f6a1b9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("conversations", sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("conversations", "archived_at")
