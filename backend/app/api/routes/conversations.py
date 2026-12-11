from __future__ import annotations

import uuid

from fastapi import APIRouter

from app.api.dependencies import (
    ContainerDep,
    CurrentUser,
    CustomerUser,
    NewestFirst,
    OldestFirst,
    rate_limit,
)
from app.schemas.api import (
    ArchivedOut,
    ConversationCreate,
    ConversationOut,
    Envelope,
    MessageOut,
    Page,
    ok,
)

router = APIRouter(prefix="/conversations", tags=["Conversations"])


@router.post("", response_model=Envelope[ConversationOut], status_code=201, summary="Start a conversation",
             response_model_exclude_unset=True, dependencies=[rate_limit("write")])
def create_conversation(body: ConversationCreate, container: ContainerDep, principal: CustomerUser):
    result = container.tools.conversations.create(principal.actor, body.title)
    return ok(result.unwrap(), "Conversation created")


@router.get("", response_model=Envelope[Page[ConversationOut]], summary="List conversations",
            response_model_exclude_unset=True)
def list_conversations(
    container: ContainerDep,
    principal: CurrentUser,
    paging: NewestFirst,
    customer_id: uuid.UUID | None = None,
    include_archived: bool = False,
):
    """Customers see their own. Support staff see all, or one customer's, and may include
    archived ones."""
    result = container.tools.conversations.page(
        principal.actor, customer_id=customer_id, include_archived=include_archived, **paging.as_kwargs()
    )
    return ok(result.unwrap())


@router.get("/{conversation_id}", response_model=Envelope[ConversationOut], summary="One conversation",
            response_model_exclude_unset=True)
def get_conversation(conversation_id: uuid.UUID, container: ContainerDep, principal: CurrentUser):
    return ok(container.tools.conversations.get(principal.actor, conversation_id).unwrap())


@router.get("/{conversation_id}/messages", response_model=Envelope[Page[MessageOut]],
            summary="Messages of a conversation (oldest first)", response_model_exclude_unset=True)
def get_messages(
    conversation_id: uuid.UUID, container: ContainerDep, principal: CurrentUser, paging: OldestFirst
):
    result = container.tools.conversations.page_messages(
        principal.actor, conversation_id, **paging.as_kwargs()
    )
    return ok(result.unwrap())


@router.delete("/{conversation_id}", response_model=Envelope[ArchivedOut], summary="Delete (archive)",
               dependencies=[rate_limit("write")])
def delete_conversation(conversation_id: uuid.UUID, container: ContainerDep, principal: CurrentUser):
    """A soft delete: the conversation disappears for the customer, and messages and logs
    are kept for audit. Refused (409) while a request from it awaits review. Allowed for the
    owner and administrators."""
    result = container.tools.conversations.archive(principal.actor, conversation_id)
    return ok(result.unwrap(), "Conversation deleted")
