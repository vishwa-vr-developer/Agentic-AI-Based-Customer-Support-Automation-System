"""Indexes for case-insensitive lookups by record number (Phase 9)

Orders, payments, refunds and tickets are looked up with ``upper(number) = ...``. The
unique indexes on the plain columns cannot serve that, so staff lookups (which have no
customer filter to narrow them) read the whole table.

Additive: indexes only. Building them blocks writes to the table for the duration.

Revision ID: e5b9a2d7c4f1
Revises: d4a8f1c3b6e2
Create Date: 2026-12-08 13:00:00+00:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "e5b9a2d7c4f1"
down_revision: Union[str, None] = "d4a8f1c3b6e2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

INDEXES = (
    ("ix_orders_order_number_upper", "orders", "upper(order_number)"),
    ("ix_payments_reference_upper", "payments", "upper(payment_reference)"),
    ("ix_refunds_refund_number_upper", "refunds", "upper(refund_number)"),
    ("ix_support_tickets_number_upper", "support_tickets", "upper(ticket_number)"),
)


def upgrade() -> None:
    for name, table, expression in INDEXES:
        op.create_index(name, table, [sa.text(expression)])


def downgrade() -> None:
    for name, table, _ in INDEXES:
        op.drop_index(name, table_name=table)
