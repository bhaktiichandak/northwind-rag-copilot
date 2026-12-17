"""Health and readiness endpoints (R1, R9)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Response, status

from api.config import now_ist_iso
from api.dependencies import AppContainer, get_container, get_request_id
from api.schemas import HealthResponse

router = APIRouter(tags=["Health"])


@router.get("/health/live", response_model=HealthResponse, summary="Liveness probe")
def liveness(request_id: str = Depends(get_request_id)) -> HealthResponse:
    return HealthResponse(
        request_id=request_id,
        status="alive",
        vector_store_ok=True,
        model_provider_ok=True,
        timestamp_ist=now_ist_iso(),
        details={"probe": "liveness"},
    )


@router.get(
    "/health",
    response_model=HealthResponse,
    responses={503: {"model": HealthResponse}},
    summary="Liveness + readiness check (verifies vector store and model provider)",
)
def readiness(
    response: Response,
    request_id: str = Depends(get_request_id),
    container: AppContainer = Depends(get_container),
) -> HealthResponse:
    vs_ok, vs_msg = container.vector_store.check_health()
    llm_ok, llm_msg = container.llm.check_health()
    is_ready = vs_ok and llm_ok
    if not is_ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return HealthResponse(
        request_id=request_id,
        status="ready" if is_ready else "degraded",
        vector_store_ok=vs_ok,
        model_provider_ok=llm_ok,
        timestamp_ist=now_ist_iso(),
        details={"vector_store": vs_msg, "model_provider": llm_msg},
    )
