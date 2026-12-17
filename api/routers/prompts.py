"""Prompt management endpoints (R13)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status

from api.dependencies import AppContainer, get_container, get_current_principal, get_request_id
from api.schemas import PromptListResponse, PromptRecord

router = APIRouter(tags=["Prompts"])


@router.get("/prompts", response_model=PromptListResponse, summary="List versioned prompts and guardrails")
def list_prompts(
    request_id: str = Depends(get_request_id),
    principal: dict[str, Any] = Depends(get_current_principal),
    container: AppContainer = Depends(get_container),
) -> PromptListResponse:
    if principal["role"] not in {"Auditor", "Department Admin", "Reviewer"}:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Prompt registry requires Auditor, Reviewer, or Department Admin role.")
    prompts = container.db.list_prompts()
    return PromptListResponse(request_id=request_id, prompts=[PromptRecord(**p) for p in prompts])
