"""Shared pytest fixtures for fast isolated API, Qdrant in-memory, and data generation testing."""

from __future__ import annotations

import secrets
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api.config import Settings
from api.main import create_app
from api.services.security import create_access_token
from data_gen.generate_data import generate_all


@pytest.fixture(scope="session")
def generated_data_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Generate deterministic synthetic dataset once per test session."""
    d = tmp_path_factory.mktemp("northwind_data")
    generate_all(d)
    return d


@pytest.fixture()
def test_app(tmp_path: Path, generated_data_dir: Path):
    """Create a fresh isolated FastAPI app with in-memory Qdrant and temp SQLite DB."""
    # Copy manifest/json files and use generated kb_docs
    data_copy = tmp_path / "data"
    data_copy.mkdir(parents=True, exist_ok=True)
    for fname in [
        "users.json",
        "api_clients.json",
        "documents_manifest.json",
        "prompt_registry.json",
        "evaluation_set.json",
        "security_tests.json",
    ]:
        (data_copy / fname).write_text((generated_data_dir / fname).read_text(encoding="utf-8"), encoding="utf-8")

    # Symlink or copy kb_docs
    import shutil
    shutil.copytree(generated_data_dir / "kb_docs", data_copy / "kb_docs")

    settings = Settings(
        app_env="test",
        jwt_secret_key=secrets.token_urlsafe(32),
        api_key_salt=secrets.token_urlsafe(16),
        qdrant_in_memory=True,
        sqlite_db_path=tmp_path / "test_copilot.db",
        data_dir=data_copy,
        retrieval_mode="improved",
        rate_limit_user_per_min=100,
        rate_limit_api_key_per_min=100,
    )
    app = create_app(settings=settings, auto_ingest=True)
    with TestClient(app) as client:
        yield app, client, settings


@pytest.fixture()
def auth_helpers(test_app):
    """Helper functions to fetch users and mint JWTs or API keys in tests."""
    app, client, settings = test_app
    container = app.state.container
    users = container.db.list_users()

    def get_user(company: str, role: str, department: str | None = None) -> dict:
        for u in users:
            if u["company"] == company and u["role"] == role:
                if department is None or u["department"] == department:
                    return u
        raise AssertionError(f"User not found: {company}, {role}, {department}")

    def headers_for(company: str, role: str, department: str | None = None) -> dict[str, str]:
        u = get_user(company, role, department)
        tok, _ = create_access_token(u, settings)
        return {"Authorization": f"Bearer {tok}"}

    def register_test_api_key(client_id: str) -> str:
        raw_key = f"nw-test-{secrets.token_hex(12)}"
        container.db.set_api_client_key(client_id, raw_key, settings.effective_api_key_salt())
        return raw_key

    return {
        "app": app,
        "client": client,
        "settings": settings,
        "container": container,
        "get_user": get_user,
        "headers_for": headers_for,
        "register_test_api_key": register_test_api_key,
    }
