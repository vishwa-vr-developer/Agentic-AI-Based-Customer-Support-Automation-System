"""Conversation records (``conversations.id`` is the LangGraph thread id)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session

from app.core.authorization import Actor, customer_scope
from app.core.exceptions import AuthorizationError, ConflictError, RecordNotFoundError
from app.core.redaction import redact
from app.models import ActorType, Conversation, ConversationStatus, SenderType
from app.repositories import (
    audit_repository,
    conversation_repository,
    customer_repository,
    ticket_repository,
)
from app.tools import inputs, views
from app.tools.base import ToolBase, ToolResult


class ConversationTools(ToolBase):
    def record_message(
        self,
        actor: Actor,
        conversation_id: uuid.UUID,
        customer_id: uuid.UUID,
        sender: SenderType,
        content: str,
        *,
        agent_name: str | None = None,
        meta: dict[str, Any] | None = None,
        escalated: bool = False,
    ) -> ToolResult:
        """Create the conversation if needed and append one (already redacted) message."""

        def operation(session: Session):
            customer_scope(session, actor, customer_id)
            if customer_repository.get(session, customer_id) is None:
                raise RecordNotFoundError("Customer not found")
            conversation = conversation_repository.get_or_create(session, conversation_id, customer_id)
            if escalated:
                conversation.conversation_status = ConversationStatus.ESCALATED
            message = conversation_repository.add_message(
                session, conversation.id, sender, content, agent_name=agent_name, meta=meta
            )
            return {"message_id": str(message.id)}

        return self._run("conversation.record_message", actor, operation)

    def _conversation(
        self, session: Session, actor: Actor, conversation_id: uuid.UUID, *, for_update: bool = False
    ) -> Conversation:
        """An archived conversation is gone for its customer; staff can still read it."""
        scope = customer_scope(session, actor)
        conversation = conversation_repository.get(session, conversation_id, for_update=for_update)
        if (
            conversation is None
            or (scope is not None and conversation.customer_id != scope)
            or (conversation.archived_at is not None and not actor.is_staff)
        ):
            raise RecordNotFoundError("Conversation not found")
        return conversation

    def create(self, actor: Actor, title: str | None = None) -> ToolResult:
        def operation(session: Session):
            customer_id = customer_scope(session, actor)
            if customer_id is None or customer_repository.get(session, customer_id) is None:
                raise AuthorizationError("Only a customer can start a conversation")
            conversation = conversation_repository.create(
                session, customer_id, redact(title)[:255] if title else None
            )
            return views.conversation_view(conversation, staff=actor.is_staff)

        return self._run("conversation.create", actor, operation)

    def get(self, actor: Actor, conversation_id: uuid.UUID) -> ToolResult:
        def operation(session: Session):
            return views.conversation_view(
                self._conversation(session, actor, conversation_id), staff=actor.is_staff
            )

        return self._run("conversation.get", actor, operation)

    def page(self, actor: Actor, **filters: Any) -> ToolResult:
        def operation(session: Session):
            args = inputs.ConversationPage(**filters)
            conversations, total = conversation_repository.page(
                session,
                customer_id=customer_scope(session, actor, args.customer_id),
                include_archived=args.include_archived and actor.is_staff,
                page=args.page, page_size=args.page_size, newest_first=args.newest_first,
            )
            items = [views.conversation_view(c, staff=actor.is_staff) for c in conversations]
            return {"items": items, "total": total, "page": args.page, "page_size": args.page_size}

        return self._run("conversation.page", actor, operation)

    def page_messages(self, actor: Actor, conversation_id: uuid.UUID, **paging: Any) -> ToolResult:
        def operation(session: Session):
            args = inputs.Page(**paging)
            conversation = self._conversation(session, actor, conversation_id)
            messages, total = conversation_repository.page_messages(
                session, conversation.id,
                page=args.page, page_size=args.page_size, newest_first=args.newest_first,
            )
            items = [views.message_view(m, staff=actor.is_staff) for m in messages]
            return {"items": items, "total": total, "page": args.page, "page_size": args.page_size}

        return self._run("conversation.page_messages", actor, operation)

    def archive(self, actor: Actor, conversation_id: uuid.UUID) -> ToolResult:
        """Soft delete by the owner or an administrator. Nothing is removed."""

        def operation(session: Session):
            if actor.type is ActorType.SUPPORT_AGENT:
                raise AuthorizationError("Only the customer or an administrator can delete a conversation")
            conversation = self._conversation(session, actor, conversation_id, for_update=True)
            if ticket_repository.has_open_approval(session, conversation.id):
                raise ConflictError("A request from this conversation is still awaiting review")
            if conversation.archived_at is None:
                conversation.archived_at = datetime.now(UTC)
                session.flush()
                audit_repository.record(
                    session, actor, "conversation.archived", "conversation", conversation.id
                )
            return {"conversation_id": str(conversation.id), "archived": True}

        return self._run("conversation.archive", actor, operation)

    def get_messages(self, actor: Actor, conversation_id: uuid.UUID, limit: int = 100) -> ToolResult:
        def operation(session: Session):
            conversation = conversation_repository.get(session, conversation_id)
            scope = customer_scope(session, actor)
            if conversation is None or (scope is not None and conversation.customer_id != scope):
                raise RecordNotFoundError("Conversation not found")
            return [
                {"sender": m.sender_type.value, "content": m.message_content, "at": m.created_at.isoformat()}
                for m in conversation_repository.messages(session, conversation.id, limit=max(1, min(limit, 500)))
            ]

        return self._run("conversation.get_messages", actor, operation)
