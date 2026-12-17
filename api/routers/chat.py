"""Chat and conversation endpoints (R1, R4)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends

from api.dependencies import AppContainer, get_container, get_current_principal, get_request_id
from api.schemas import ChatRequest, ChatResponse, ConversationListResponse, ConversationRecord

router = APIRouter(tags=["Chat"])


@router.post("/chat", response_model=ChatResponse, summary="Ask a knowledge-base question")
def post_chat(
    body: ChatRequest,
    request_id: str = Depends(get_request_id),
    principal: dict[str, Any] = Depends(get_current_principal),
    container: AppContainer = Depends(get_container),
) -> ChatResponse:
    result = container.chat_service.ask(
        request_id=request_id,
        user=principal,
        question=body.question,
        top_k=body.top_k,
        query_date=body.query_date,
    )
    return ChatResponse(**result)


@router.get("/conversations", response_model=ConversationListResponse, summary="List current user's conversations")
def list_conversations(
    request_id: str = Depends(get_request_id),
    principal: dict[str, Any] = Depends(get_current_principal),
    container: AppContainer = Depends(get_container),
) -> ConversationListResponse:
    items = container.chat_service.list_user_conversations(principal)
    return ConversationListResponse(
        request_id=request_id,
        conversations=[ConversationRecord(**it) for it in items],
    )


@router.get("/conversations/{target_request_id}", response_model=ConversationRecord, summary="Fetch single conversation status/answer")
def get_conversation(
    target_request_id: str,
    principal: dict[str, Any] = Depends(get_current_principal),
    container: AppContainer = Depends(get_container),
) -> ConversationRecord:
    item = container.chat_service.get_conversation_for_user(target_request_id, principal)
    return ConversationRecord(**item)
