"""Application configuration and IST time helpers."""

from __future__ import annotations

import os
import secrets
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

IST = timezone(timedelta(hours=5, minutes=30))


def now_ist() -> datetime:
    """Return current datetime in IST (UTC+05:30)."""
    return datetime.now(IST)


def now_ist_iso() -> str:
    """Return current ISO-8601 timestamp in IST (UTC+05:30)."""
    return now_ist().isoformat()


def to_ist_iso(dt: datetime | str | None) -> str | None:
    """Normalize a datetime or ISO string to IST ISO-8601."""
    if dt is None:
        return None
    if isinstance(dt, str):
        parsed = datetime.fromisoformat(dt)
    else:
        parsed = dt
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=IST)
    return parsed.astimezone(IST).isoformat()


def iso_to_epoch(iso_str: str) -> float:
    """Convert an ISO-8601 string to UTC epoch seconds."""
    parsed = datetime.fromisoformat(iso_str)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=IST)
    return parsed.timestamp()


_EPHEMERAL_DEV_KEY = secrets.token_urlsafe(32)


class Settings(BaseSettings):
    """Typed application settings loaded from environment variables."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "Northwind Enterprise RAG Copilot"
    app_version: str = "1.0.0"
    app_env: str = Field(default="development")
    log_level: str = Field(default="INFO")
    allow_demo_login: bool = Field(default=True)

    # JWT & API Key settings (never hardcode real secrets in repo)
    jwt_secret_key: str = Field(default="")
    jwt_algorithm: str = Field(default="HS256")
    jwt_issuer: str = Field(default="northwind-copilot-auth")
    jwt_audience: str = Field(default="northwind-copilot-api")
    jwt_expiry_minutes: int = Field(default=120)
    api_key_salt: str = Field(default="")

    # Vector Store
    qdrant_url: str = Field(default="http://localhost:6333")
    qdrant_collection: str = Field(default="northwind_chunks")
    qdrant_api_key: str = Field(default="")
    qdrant_in_memory: bool = Field(default=False)

    # Model Providers
    llm_provider: str = Field(default="local")  # local | openai | gemini | ollama
    embedding_provider: str = Field(default="local")  # local | openai | gemini | ollama
    llm_model: str = Field(default="northwind-grounded-local-v1")
    embedding_model: str = Field(default="northwind-hybrid-embed-384")
    openai_api_key: str = Field(default="")
    gemini_api_key: str = Field(default="")
    ollama_base_url: str = Field(default="http://localhost:11434")

    # Retrieval & LangGraph
    retrieval_top_k: int = Field(default=5, ge=1, le=20)
    retrieval_confidence_threshold: float = Field(default=0.32, ge=0.0, le=1.0)
    retrieval_min_relevance: float = Field(default=0.18, ge=0.0, le=1.0)
    langgraph_max_retries: int = Field(default=2, ge=0, le=5)
    retrieval_mode: str = Field(default="improved")  # baseline | improved

    # Security & Rate Limiting
    rate_limit_user_per_min: int = Field(default=60, ge=1)
    rate_limit_api_key_per_min: int = Field(default=120, ge=1)
    max_question_length: int = Field(default=1000, ge=20, le=10000)
    max_upload_bytes: int = Field(default=10 * 1024 * 1024)

    # Paths
    sqlite_db_path: Path = Field(default=Path("runtime/copilot.db"))
    data_dir: Path = Field(default=Path("data"))

    def effective_jwt_secret(self) -> str:
        """Return configured JWT secret or an ephemeral dev secret (disallowed in production)."""
        if self.jwt_secret_key:
            return self.jwt_secret_key
        if self.app_env.lower() == "production":
            raise RuntimeError("JWT_SECRET_KEY must be set in production.")
        return _EPHEMERAL_DEV_KEY

    def effective_api_key_salt(self) -> str:
        if self.api_key_salt:
            return self.api_key_salt
        return os.environ.get("API_KEY_SALT", "northwind-dev-salt-ephemeral")


@lru_cache
def get_settings() -> Settings:
    """Return cached Settings instance."""
    return Settings()
