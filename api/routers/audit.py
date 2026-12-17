"""Audit log endpoint (R8)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status

from api.dependencies import AppContainer, get_container, get_current_principal, get_request_id
from api.schemas import AuditEventRecord, AuditListResponse

router = APIRouter(tags=["Audit"])


@router.get("/audit", response_model=AuditListResponse, summary="Read redacted audit log for caller's company")
def get_audit_log(
    limit: int = Query(default=100, ge=1, le=500),
    request_id: str = Depends(get_request_id),
    principal: dict[str, Any] = Depends(get_current_principal),
    container: AppContainer = Depends(get_container),
) -> AuditListResponse:
    if principal["role"] not in {"Auditor", "Department Admin"}:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Audit log access requires Auditor or Department Admin role.")
    events = container.db.list_audit(company=principal["company"], limit=limit)
    return AuditListResponse(request_id=request_id, events=[AuditEventRecord(**ev) for ev in events])
