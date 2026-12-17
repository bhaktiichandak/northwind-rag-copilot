"""Monitoring view endpoint (R11, R5)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends

from api.dependencies import AppContainer, get_container, get_current_principal, get_request_id
from api.schemas import MonitoringResponse

router = APIRouter(tags=["Monitoring"])


@router.get("/monitoring", response_model=MonitoringResponse, summary="Telemetry, cost, latency, quality, and feedback follow-up view")
def get_monitoring(
    request_id: str = Depends(get_request_id),
    principal: dict[str, Any] = Depends(get_current_principal),
    container: AppContainer = Depends(get_container),
) -> MonitoringResponse:
    summary = container.monitoring_service.get_summary(principal)
    return MonitoringResponse(request_id=request_id, **summary)
