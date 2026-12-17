"""FastAPI application entrypoint for Northwind Group Enterprise RAG Copilot."""

from __future__ import annotations

import json
import logging
import os
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from api.config import Settings, get_settings
from api.dependencies import AppContainer
from api.routers import audit, auth, chat, documents, feedback, health, monitoring, prompts, reviews
from api.services.chat_service import ChatService
from api.services.database import Database
from api.services.document_service import DocumentService
from api.services.feedback_service import FeedbackService
from api.services.ingestion import IngestionService
from api.services.llm_provider import LLMProvider
from api.services.monitoring_service import MonitoringService
from api.services.rag_graph import RAGWorkflow
from api.services.review_service import ReviewService
from api.services.security import SlidingWindowRateLimiter, redact_pii

logger = logging.getLogger("northwind.api")


def build_container(settings: Settings) -> AppContainer:
    """Construct dependency container for the API and tests."""
    db = Database(settings.sqlite_db_path)
    api_keys_raw = os.environ.get("API_CLIENT_KEYS_JSON", "")
    api_keys_map = json.loads(api_keys_raw) if api_keys_raw.strip() else None
    db.seed_from_data_dir(settings.data_dir, settings.effective_api_key_salt(), api_keys_map)

    llm = LLMProvider(settings)
    vector_store = VectorStore(settings, llm)
    ingestion = IngestionService(settings, db, vector_store)
    workflow = RAGWorkflow(settings, db, vector_store, llm)

    return AppContainer(
        settings=settings,
        db=db,
        llm=llm,
        vector_store=vector_store,
        ingestion=ingestion,
        workflow=workflow,
        chat_service=ChatService(settings, db, workflow),
        document_service=DocumentService(settings, db, ingestion),
        review_service=ReviewService(db),
        feedback_service=FeedbackService(db),
        monitoring_service=MonitoringService(settings, db),
        rate_limiter=SlidingWindowRateLimiter(window_seconds=60),
    )


# Late import to keep top-level clean
from api.services.vector_store import VectorStore  # noqa: E402


def create_app(settings: Settings | None = None, auto_ingest: bool | None = None) -> FastAPI:
    cfg = settings or get_settings()
    logging.basicConfig(level=getattr(logging, cfg.log_level.upper(), logging.INFO))

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        container = build_container(cfg)
        app.state.container = container

        should_ingest = auto_ingest if auto_ingest is not None else os.environ.get("AUTO_INGEST_ON_STARTUP", "true").lower() == "true"
        if should_ingest and (cfg.data_dir / "documents_manifest.json").exists():
            try:
                vs_ok, _ = container.vector_store.check_health()
                if vs_ok:
                    summary = container.ingestion.ingest_manifest(cfg.data_dir)
                    logger.info("Startup KB ingestion complete: %s", summary)
            except Exception as exc:
                logger.warning("Startup KB ingestion deferred (vector store unavailable): %s", redact_pii(str(exc)))
        yield

    app = FastAPI(
        title=cfg.app_name,
        version=cfg.app_version,
        description="Tenant-isolated, RBAC-enforced Enterprise RAG Copilot for Northwind Retail & Northwind Logistics.",
        openapi_url="/api/v1/openapi.json",
        docs_url="/api/v1/docs",
        redoc_url="/api/v1/redoc",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def request_id_middleware(request: Request, call_next):
        req_id = request.headers.get("X-Request-ID") or f"REQ-{uuid.uuid4().hex[:12]}"
        request.state.request_id = req_id
        response = await call_next(request)
        response.headers["X-Request-ID"] = req_id
        return response

    @app.exception_handler(HTTPException)
    async def http_exception_handler(request: Request, exc: HTTPException):
        req_id = getattr(request.state, "request_id", "REQ-UNKNOWN")
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "request_id": req_id,
                "error_code": f"HTTP_{exc.status_code}",
                "message": redact_pii(str(exc.detail)),
            },
            headers={"X-Request-ID": req_id},
        )

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(request: Request, exc: RequestValidationError):
        req_id = getattr(request.state, "request_id", "REQ-UNKNOWN")
        return JSONResponse(
            status_code=422,
            content={
                "request_id": req_id,
                "error_code": "VALIDATION_ERROR",
                "message": "Request validation failed.",
                "details": exc.errors(),
            },
            headers={"X-Request-ID": req_id},
        )

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception):
        req_id = getattr(request.state, "request_id", "REQ-UNKNOWN")
        logger.error("Unhandled error [%s]: %s", req_id, redact_pii(str(exc)))
        return JSONResponse(
            status_code=500,
            content={
                "request_id": req_id,
                "error_code": "INTERNAL_SERVER_ERROR",
                "message": "An unexpected internal error occurred.",
            },
            headers={"X-Request-ID": req_id},
        )

    prefix = "/api/v1"
    app.include_router(health.router, prefix=prefix)
    app.include_router(auth.router, prefix=prefix)
    app.include_router(chat.router, prefix=prefix)
    app.include_router(feedback.router, prefix=prefix)
    app.include_router(documents.router, prefix=prefix)
    app.include_router(reviews.router, prefix=prefix)
    app.include_router(audit.router, prefix=prefix)
    app.include_router(monitoring.router, prefix=prefix)
    app.include_router(prompts.router, prefix=prefix)

    return app


app = create_app()
