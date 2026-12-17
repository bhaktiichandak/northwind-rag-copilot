"""Feedback endpoint (R1, R5)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends

from api.dependencies import AppContainer, get_container, get_current_principal, get_request_id
from api.schemas import FeedbackRequest, FeedbackResponse

router = APIRouter(tags=["Feedback"])


@router.post("/feedback", response_model=FeedbackResponse, summary="Rate an answer with optional comment")
def post_feedback(
    body: FeedbackRequest,
    request_id: str = Depends(get_request_id),
    principal: dict[str, Any] = Depends(get_current_principal),
    container: AppContainer = Depends(get_container),
) -> FeedbackResponse:
    res = container.feedback_service.submit_feedback(
        current_request_id=request_id,
        user=principal,
        target_request_id=body.request_id,
        rating=body.rating,
        comment=body.comment,
    )
    return FeedbackResponse(**res)
