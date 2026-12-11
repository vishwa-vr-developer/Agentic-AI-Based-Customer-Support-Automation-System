from __future__ import annotations

import asyncio
import contextvars
import logging

from fastapi import APIRouter

from app.api.dependencies import ContainerDep, CustomerUser, rate_limit
from app.api.errors import ApiError
from app.schemas.api import ChatRequest, ChatResponse
from app.services import chat_service

logger = logging.getLogger(__name__)
router = APIRouter(tags=["Chat"])


@router.post("/chat", response_model=ChatResponse, summary="Send a message to the support assistant",
             dependencies=[rate_limit("chat")])
async def chat(body: ChatRequest, container: ContainerDep, principal: CustomerUser):
    """Runs one turn of the LangGraph workflow for the signed-in customer.

    Omit `conversation_id` to start a conversation; send it back to continue. While a
    request awaits human approval the reply says so and no new work starts.

    On a timeout (504) a turn that has started keeps running: read the conversation's
    messages before sending again. The response is not wrapped in the standard envelope.
    """
    turn = asyncio.get_running_loop().run_in_executor(
        container.chat_executor,
        contextvars.copy_context().run,  # keeps the request id on the turn's logs and audit rows
        chat_service.handle_message,
        container.agents, container.tools, principal.actor, body.message, body.conversation_id,
    )
    try:
        return await asyncio.wait_for(turn, container.settings.chat_timeout_seconds)
    except TimeoutError:
        logger.warning("Chat turn exceeded the time limit")
        raise ApiError(
            504, "TIMEOUT", "The reply is taking too long. Check the conversation before sending again."
        ) from None
