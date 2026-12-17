"""Human review queue endpoints (R1, R4)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query

from api.dependencies import AppContainer, get_container, get_current_principal, get_request_id
from api.schemas import (
    ReviewDecisionRequest,
    ReviewDecisionResponse,
    ReviewItem,
    ReviewListResponse,
)

router = APIRouter(prefix="/reviews", tags=["Human Review"])


@router.get("", response_model=ReviewListResponse, summary="List human review queue for caller's company")
def list_reviews(
    status: str | None = Query(default=None, description="Optional filter: Pending, Approved, Edited, Rejected"),
    request_id: str = Depends(get_request_id),
    principal: dict[str, Any] = Depends(get_current_principal),
    container: AppContainer = Depends(get_container),
) -> ReviewListResponse:
    items = container.review_service.list_reviews(principal, status_filter=status)
    return ReviewListResponse(
        request_id=request_id,
        reviews=[ReviewItem(**it) for it in items],
    )


@router.post("/{review_id}", response_model=ReviewDecisionResponse, summary="Approve, edit, or reject a pending answer")
def decide_review(
    review_id: str,
    body: ReviewDecisionRequest,
    request_id: str = Depends(get_request_id),
    principal: dict[str, Any] = Depends(get_current_principal),
    container: AppContainer = Depends(get_container),
) -> ReviewDecisionResponse:
    updated = container.review_service.decide_review(
        request_id=request_id,
        user=principal,
        review_id=review_id,
        decision=body.decision,
        edited_answer=body.edited_answer,
        reviewer_note=body.reviewer_note,
    )
    return ReviewDecisionResponse(request_id=request_id, review=ReviewItem(**updated))
