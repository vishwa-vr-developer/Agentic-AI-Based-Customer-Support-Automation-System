"""Agent tools and business logic (Phase 6)

Additive: four new tables (order_items, refunds, ticket_events, audit_logs), new nullable or
defaulted columns on orders and escalation_requests, and the ticket status ESCALATED.
Upgrading removes no table, column or row.

Downgrading drops the new tables and columns WITH their data; ESCALATED tickets become
IN_PROGRESS.

Revision ID: c7d2e4f6a1b9
Revises: b5a1c9d2e7f3
Create Date: 2026-12-08 03:56:44.094052+00:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'c7d2e4f6a1b9'
down_revision: Union[str, None] = 'b5a1c9d2e7f3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TICKET_STATUS_CHECK = "ck_support_tickets_ticket_status"
OLD_TICKET_STATUSES = ("OPEN", "IN_PROGRESS", "WAITING_FOR_CUSTOMER", "RESOLVED", "CLOSED")
NEW_TICKET_STATUSES = ("OPEN", "IN_PROGRESS", "WAITING_FOR_CUSTOMER", "ESCALATED", "RESOLVED", "CLOSED")


def _set_ticket_statuses(statuses: tuple[str, ...]) -> None:
    values = ", ".join(f"'{s}'" for s in statuses)
    op.drop_constraint(op.f(TICKET_STATUS_CHECK), "support_tickets", type_="check")
    op.create_check_constraint(op.f(TICKET_STATUS_CHECK), "support_tickets", f"status IN ({values})")


def upgrade() -> None:
    _set_ticket_statuses(NEW_TICKET_STATUSES)
    op.create_table('audit_logs',
    sa.Column('actor_type', sa.Enum('CUSTOMER', 'SUPPORT_AGENT', 'ADMIN', 'SYSTEM', 'PAYMENT_PROVIDER', name='audit_actor', native_enum=False, create_constraint=True, length=20), nullable=False),
    sa.Column('actor_id', sa.Uuid(), nullable=True),
    sa.Column('action', sa.String(length=100), nullable=False),
    sa.Column('entity_type', sa.String(length=50), nullable=False),
    sa.Column('entity_id', sa.Uuid(), nullable=True),
    sa.Column('outcome', sa.String(length=30), nullable=False),
    sa.Column('details', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('id', sa.Uuid(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_audit_logs'))
    )
    op.create_index('ix_audit_logs_action_created', 'audit_logs', ['action', 'created_at'], unique=False)
    op.create_index('ix_audit_logs_entity', 'audit_logs', ['entity_type', 'entity_id'], unique=False)
    op.create_table('order_items',
    sa.Column('order_id', sa.Uuid(), nullable=False),
    sa.Column('product_id', sa.Uuid(), nullable=False),
    sa.Column('product_name', sa.String(length=255), nullable=False),
    sa.Column('quantity', sa.Integer(), nullable=False),
    sa.Column('unit_price', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('id', sa.Uuid(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint('quantity > 0', name=op.f('ck_order_items_quantity_positive')),
    sa.CheckConstraint('unit_price >= 0', name=op.f('ck_order_items_unit_price_non_negative')),
    sa.ForeignKeyConstraint(['order_id'], ['orders.id'], name=op.f('fk_order_items_order_id_orders'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['product_id'], ['products.id'], name=op.f('fk_order_items_product_id_products'), ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_order_items')),
    sa.UniqueConstraint('order_id', 'product_id', name='uq_order_items_order_id_product_id')
    )
    op.create_index('ix_order_items_product_id', 'order_items', ['product_id'], unique=False)
    op.create_table('ticket_events',
    sa.Column('sequence', sa.BigInteger(), sa.Identity(always=False), nullable=False),
    sa.Column('ticket_id', sa.Uuid(), nullable=False),
    sa.Column('event_type', sa.Enum('CREATED', 'STATUS_CHANGED', 'PRIORITY_CHANGED', 'ASSIGNED', 'ESCALATED', 'INTERNAL_NOTE', 'CUSTOMER_MESSAGE', 'STAFF_REPLY', 'DECISION', name='ticket_event_type', native_enum=False, create_constraint=True, length=30), nullable=False),
    sa.Column('actor_type', sa.Enum('CUSTOMER', 'SUPPORT_AGENT', 'ADMIN', 'SYSTEM', 'PAYMENT_PROVIDER', name='ticket_event_actor', native_enum=False, create_constraint=True, length=20), nullable=False),
    sa.Column('actor_user_id', sa.Uuid(), nullable=True),
    sa.Column('is_internal', sa.Boolean(), server_default=sa.text('true'), nullable=False),
    sa.Column('body', sa.Text(), nullable=True),
    sa.Column('old_value', sa.String(length=100), nullable=True),
    sa.Column('new_value', sa.String(length=100), nullable=True),
    sa.Column('id', sa.Uuid(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("event_type <> 'INTERNAL_NOTE' OR is_internal", name=op.f('ck_ticket_events_notes_are_internal')),
    sa.ForeignKeyConstraint(['actor_user_id'], ['users.id'], name=op.f('fk_ticket_events_actor_user_id_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['ticket_id'], ['support_tickets.id'], name=op.f('fk_ticket_events_ticket_id_support_tickets'), ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_ticket_events'))
    )
    op.create_index('ix_ticket_events_ticket_sequence', 'ticket_events', ['ticket_id', 'sequence'], unique=False)
    op.create_table('refunds',
    sa.Column('refund_number', sa.String(length=50), nullable=False),
    sa.Column('order_id', sa.Uuid(), nullable=False),
    sa.Column('payment_id', sa.Uuid(), nullable=False),
    sa.Column('customer_id', sa.Uuid(), nullable=False),
    sa.Column('amount', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('currency', sa.String(length=3), nullable=False),
    sa.Column('reason_code', sa.Enum('ORDER_CANCELLED', 'DEFECTIVE_ITEM', 'DAMAGED_ITEM', 'WRONG_ITEM', 'NOT_AS_DESCRIBED', 'NOT_DELIVERED', 'CHANGED_MIND', 'DUPLICATE_CHARGE', 'OTHER', 'UNSPECIFIED', name='refund_reason', native_enum=False, create_constraint=True, length=30), nullable=False),
    sa.Column('reason_text', sa.Text(), nullable=True),
    sa.Column('status', sa.Enum('REQUESTED', 'PENDING_APPROVAL', 'APPROVED', 'REJECTED', 'PROCESSING', 'COMPLETED', 'FAILED', name='refund_status', native_enum=False, create_constraint=True, length=30), server_default='REQUESTED', nullable=False),
    sa.Column('idempotency_key', sa.String(length=200), nullable=False),
    sa.Column('conversation_id', sa.Uuid(), nullable=True),
    sa.Column('escalation_id', sa.Uuid(), nullable=True),
    sa.Column('evaluation', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('decided_by_id', sa.Uuid(), nullable=True),
    sa.Column('decision_notes', sa.Text(), nullable=True),
    sa.Column('decided_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('provider_reference', sa.String(length=100), nullable=True),
    sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('id', sa.Uuid(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("status <> 'COMPLETED' OR (provider_reference IS NOT NULL AND completed_at IS NOT NULL)", name=op.f('ck_refunds_completed_requires_confirmation')),
    sa.CheckConstraint('amount > 0', name=op.f('ck_refunds_amount_positive')),
    sa.CheckConstraint('currency = upper(currency) AND char_length(currency) = 3', name=op.f('ck_refunds_currency_iso')),
    sa.ForeignKeyConstraint(['conversation_id'], ['conversations.id'], name=op.f('fk_refunds_conversation_id_conversations'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['customer_id'], ['customers.id'], name=op.f('fk_refunds_customer_id_customers'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['decided_by_id'], ['users.id'], name=op.f('fk_refunds_decided_by_id_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['escalation_id'], ['escalation_requests.id'], name=op.f('fk_refunds_escalation_id_escalation_requests'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['order_id'], ['orders.id'], name=op.f('fk_refunds_order_id_orders'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['payment_id'], ['payments.id'], name=op.f('fk_refunds_payment_id_payments'), ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_refunds')),
    sa.UniqueConstraint('idempotency_key', name=op.f('uq_refunds_idempotency_key')),
    sa.UniqueConstraint('refund_number', name=op.f('uq_refunds_refund_number'))
    )
    op.create_index('ix_refunds_customer_created', 'refunds', ['customer_id', 'created_at'], unique=False)
    op.create_index('ix_refunds_escalation_id', 'refunds', ['escalation_id'], unique=False)
    op.create_index('ix_refunds_order_id', 'refunds', ['order_id'], unique=False)
    op.create_index('ix_refunds_payment_id', 'refunds', ['payment_id'], unique=False)
    op.create_index('ix_refunds_status', 'refunds', ['status'], unique=False)
    op.create_index('uq_refunds_one_open_per_order', 'refunds', ['order_id'], unique=True, postgresql_where=sa.text("status IN ('REQUESTED', 'PENDING_APPROVAL', 'APPROVED', 'PROCESSING', 'FAILED')"))
    op.add_column('escalation_requests', sa.Column('conversation_id', sa.Uuid(), nullable=True))
    op.add_column('escalation_requests', sa.Column('idempotency_key', sa.String(length=200), nullable=True))
    op.add_column('escalation_requests', sa.Column('requires_approval', sa.Boolean(), server_default=sa.text('false'), nullable=False))
    op.add_column('escalation_requests', sa.Column('context', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False))
    op.add_column('escalation_requests', sa.Column('decided_by_id', sa.Uuid(), nullable=True))
    op.create_index('ix_escalation_requests_conversation_id', 'escalation_requests', ['conversation_id'], unique=False)
    op.create_unique_constraint(op.f('uq_escalation_requests_idempotency_key'), 'escalation_requests', ['idempotency_key'])
    op.create_foreign_key(op.f('fk_escalation_requests_decided_by_id_users'), 'escalation_requests', 'users', ['decided_by_id'], ['id'], ondelete='SET NULL')
    op.create_foreign_key(op.f('fk_escalation_requests_conversation_id_conversations'), 'escalation_requests', 'conversations', ['conversation_id'], ['id'], ondelete='RESTRICT')
    op.add_column('orders', sa.Column('delivered_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('orders', sa.Column('cancelled_at', sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.execute("UPDATE support_tickets SET status = 'IN_PROGRESS' WHERE status = 'ESCALATED'")
    _set_ticket_statuses(OLD_TICKET_STATUSES)
    op.drop_column('orders', 'cancelled_at')
    op.drop_column('orders', 'delivered_at')
    op.drop_constraint(op.f('fk_escalation_requests_conversation_id_conversations'), 'escalation_requests', type_='foreignkey')
    op.drop_constraint(op.f('fk_escalation_requests_decided_by_id_users'), 'escalation_requests', type_='foreignkey')
    op.drop_constraint(op.f('uq_escalation_requests_idempotency_key'), 'escalation_requests', type_='unique')
    op.drop_index('ix_escalation_requests_conversation_id', table_name='escalation_requests')
    op.drop_column('escalation_requests', 'decided_by_id')
    op.drop_column('escalation_requests', 'context')
    op.drop_column('escalation_requests', 'requires_approval')
    op.drop_column('escalation_requests', 'idempotency_key')
    op.drop_column('escalation_requests', 'conversation_id')
    op.drop_index('uq_refunds_one_open_per_order', table_name='refunds', postgresql_where=sa.text("status IN ('REQUESTED', 'PENDING_APPROVAL', 'APPROVED', 'PROCESSING', 'FAILED')"))
    op.drop_index('ix_refunds_status', table_name='refunds')
    op.drop_index('ix_refunds_payment_id', table_name='refunds')
    op.drop_index('ix_refunds_order_id', table_name='refunds')
    op.drop_index('ix_refunds_escalation_id', table_name='refunds')
    op.drop_index('ix_refunds_customer_created', table_name='refunds')
    op.drop_table('refunds')
    op.drop_index('ix_ticket_events_ticket_sequence', table_name='ticket_events')
    op.drop_table('ticket_events')
    op.drop_index('ix_order_items_product_id', table_name='order_items')
    op.drop_table('order_items')
    op.drop_index('ix_audit_logs_entity', table_name='audit_logs')
    op.drop_index('ix_audit_logs_action_created', table_name='audit_logs')
    op.drop_table('audit_logs')
