"""FastAPI dependencies for container state, JWT/API-key authentication, and rate limiting."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from fastapi import Depends, Header, HTTPException, Request, status

from api.config import Settings
from api.services.chat_service import ChatService
from api.services.database import Database
from api.services.document_service import DocumentService
from api.services.feedback_service import FeedbackService
from api.services.ingestion import IngestionService
from api.services.llm_provider import LLMProvider
from api.services.monitoring_service import MonitoringService
from api.services.rag_graph import RAGWorkflow
from api.services.review_service import ReviewService
from api.services.security import SlidingWindowRateLimiter, decode_access_token, hash_api_key
from api.services.vector_store import VectorStore


@dataclass
class AppContainer:
    settings: Settings
    db: Database
    llm: LLMProvider
    vector_store: VectorStore
    ingestion: IngestionService
    workflow: RAGWorkflow
    chat_service: ChatService
    document_service: DocumentService
    review_service: ReviewService
    feedback_service: FeedbackService
    monitoring_service: MonitoringService
    rate_limiter: SlidingWindowRateLimiter


def get_container(request: Request) -> AppContainer:
    return request.app.state.container


def get_request_id(request: Request) -> str:
    return getattr(request.state, "request_id", "REQ-UNKNOWN")


def get_current_principal(
    request: Request,
    authorization: str | None = Header(default=None),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    """Authenticate caller via Bearer JWT or X-API-Key and enforce sliding-window rate limits."""
    settings = container.settings

    if authorization and authorization.lower().startswith("bearer "):
        token = authorization.split(" ", 1)[1].strip()
        payload = decode_access_token(token, settings)
        user = container.db.get_user(user_id=payload["sub"])
        if not user or not user["active"]:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User account inactive or unknown.")
        # Always enforce authoritative company/department/role from DB matching signed JWT
        if (
            user["company"] != payload.get("company")
            or user["role"] != payload.get("role")
            or user["department"] != payload.get("department")
        ):
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token claims mismatch user record.")
        allowed, _ = container.rate_limiter.check_and_consume(
            f"user:{user['user_id']}", settings.rate_limit_user_per_min
        )
        if not allowed:
            raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="User rate limit exceeded.")
        return {**user, "auth_type": "jwt"}

    if x_api_key:
        key_hash = hash_api_key(x_api_key.strip(), settings.effective_api_key_salt())
        client = container.db.get_api_client_by_hash(key_hash)
        if not client:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid API key.")
        path = request.url.path
        if not any(path.startswith(ep) for ep in client["allowed_endpoints"]):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="API key is not authorized for this endpoint.")
        allowed, _ = container.rate_limiter.check_and_consume(
            f"apikey:{client['client_id']}", settings.rate_limit_api_key_per_min
        )
        if not allowed:
            raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="API key rate limit exceeded.")
        return {
            "user_id": client["client_id"],
            "name": client["name"],
            "email": f"{client['client_id'].lower()}@service.local",
            "company": client["company"],
            "department": "IT",
            "role": "Employee",
            "active": True,
            "auth_type": "api_key",
        }

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Authentication required: provide Authorization Bearer JWT or X-API-Key header.",
    )
