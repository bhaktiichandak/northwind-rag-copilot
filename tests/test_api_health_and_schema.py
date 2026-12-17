"""R1 & R9 tests: OpenAPI completeness, request IDs, 4xx validation errors, and /health readiness checks."""

from __future__ import annotations


def test_openapi_lists_all_required_endpoints(test_app):
    _, client, _ = test_app
    resp = client.get("/api/v1/openapi.json")
    assert resp.status_code == 200
    paths = resp.json()["paths"]

    required_paths = [
        "/api/v1/health",
        "/api/v1/health/live",
        "/api/v1/chat",
        "/api/v1/feedback",
        "/api/v1/documents",
        "/api/v1/documents/{doc_id}",
        "/api/v1/reviews",
        "/api/v1/reviews/{review_id}",
        "/api/v1/audit",
        "/api/v1/monitoring",
        "/api/v1/prompts",
    ]
    for p in required_paths:
        assert p in paths, f"Missing OpenAPI path: {p}"


def test_health_readiness_ok_and_503_when_vector_store_unreachable(test_app, monkeypatch):
    app, client, _ = test_app
    r_ok = client.get("/api/v1/health")
    assert r_ok.status_code == 200
    assert r_ok.json()["status"] == "ready"
    assert r_ok.json()["vector_store_ok"] is True
    assert r_ok.headers["X-Request-ID"].startswith("REQ-")

    # Simulate unreachable Qdrant
    monkeypatch.setattr(
        app.state.container.vector_store,
        "check_health",
        lambda: (False, "qdrant_unreachable: connection refused"),
    )
    r_fail = client.get("/api/v1/health")
    assert r_fail.status_code == 503
    assert r_fail.json()["status"] == "degraded"
    assert r_fail.json()["vector_store_ok"] is False

    # Liveness remains 200
    r_live = client.get("/api/v1/health/live")
    assert r_live.status_code == 200
    assert r_live.json()["status"] == "alive"


def test_invalid_request_returns_4xx_with_request_id(auth_helpers):
    client = auth_helpers["client"]
    headers = auth_helpers["headers_for"]("Northwind Retail", "Employee", "HR")

    # Empty / too-short question
    r = client.post("/api/v1/chat", headers=headers, json={"question": "hi"})
    assert 400 <= r.status_code < 500
    body = r.json()
    assert "request_id" in body
    assert body["error_code"] == "VALIDATION_ERROR"
    assert r.headers["X-Request-ID"] == body["request_id"]
