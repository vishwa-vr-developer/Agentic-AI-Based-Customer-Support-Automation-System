from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.exceptions import AuthorizationError
from app.models import Conversation, Message, SenderType
from app.repositories.paging import ordering, paginate


def get(session: Session, conversation_id: uuid.UUID, *, for_update: bool = False) -> Conversation | None:
    return session.get(Conversation, conversation_id, with_for_update=for_update or None)


def create(session: Session, customer_id: uuid.UUID, title: str | None = None) -> Conversation:
    conversation = Conversation(customer_id=customer_id, conversation_title=title)
    session.add(conversation)
    session.flush()
    session.refresh(conversation)  # server defaults (created_at)
    return conversation


def page(
    session: Session,
    *,
    customer_id: uuid.UUID | None,
    include_archived: bool,
    page: int,
    page_size: int,
    newest_first: bool = True,
) -> tuple[list[Conversation], int]:
    query = select(Conversation)
    if customer_id is not None:
        query = query.where(Conversation.customer_id == customer_id)
    if not include_archived:
        query = query.where(Conversation.archived_at.is_(None))
    order_by = ordering(newest_first, Conversation.created_at, Conversation.id)
    return paginate(session, query, order_by, page=page, page_size=page_size)


def page_messages(
    session: Session, conversation_id: uuid.UUID, *, page: int, page_size: int, newest_first: bool = False
) -> tuple[list[Message], int]:
    query = select(Message).where(Message.conversation_id == conversation_id)
    order_by = ordering(newest_first, Message.created_at, Message.id)
    return paginate(session, query, order_by, page=page, page_size=page_size)


def get_or_create(session: Session, conversation_id: uuid.UUID, customer_id: uuid.UUID) -> Conversation:
    """``conversation_id`` is also the LangGraph thread id. Safe under concurrent calls."""
    session.execute(
        insert(Conversation)
        .values(id=conversation_id, customer_id=customer_id)
        .on_conflict_do_nothing(index_elements=[Conversation.id])
    )
    conversation = session.get(Conversation, conversation_id)
    if conversation is None or conversation.customer_id != customer_id:
        raise AuthorizationError("This conversation belongs to another customer")
    return conversation


def add_message(
    session: Session,
    conversation_id: uuid.UUID,
    sender: SenderType,
    content: str,
    *,
    agent_name: str | None = None,
    meta: dict[str, Any] | None = None,
) -> Message:
    message = Message(
        conversation_id=conversation_id,
        sender_type=sender,
        message_content=content,
        agent_name=agent_name,
        meta=meta or {},
        # Not now(): messages written in one transaction must keep their order.
        created_at=datetime.now(UTC),
    )
    session.add(message)
    session.flush()
    return message


def messages(session: Session, conversation_id: uuid.UUID, *, limit: int = 100) -> list[Message]:
    """The latest ``limit`` messages, oldest first."""
    latest = session.scalars(
        select(Message)
        .where(Message.conversation_id == conversation_id)
        .order_by(Message.created_at.desc())
        .limit(limit)
    )
    return list(reversed(list(latest)))
