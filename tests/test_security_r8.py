"""R8 & R13 Security tests: auth, JWT validation, API keys, Auditor RBAC, PII redaction in answers/logs, rate limits, prompt versioning."""

from __future__ import annotations

from api.services.security import create_access_token


def test_unauthenticated_and_invalid_jwt_rejected(auth_helpers):
    client = auth_helpers["client"]
    settings = auth_helpers["settings"]
    user = auth_helpers["get_user"]("Northwind Retail", "Employee", "HR")

    # No auth header
    assert client.post("/api/v1/chat", json={"question": "Leave policy?"}).status_code == 401
    assert client.get("/api/v1/documents").status_code == 401
    assert client.get("/api/v1/audit").status_code == 401

    # Expired token
    expired_tok, _ = create_access_token(user, settings, expires_minutes=-5)
    assert (
        client.post(
            "/api/v1/chat",
            headers={"Authorization": f"Bearer {expired_tok}"},
            json={"question": "Leave policy?"},
        ).status_code
        == 401
    )

    # Tampered signature
    valid_tok, _ = create_access_token(user, settings)
    parts = valid_tok.split(".")
    tampered = f"{parts[0]}.{parts[1]}.tampered"
    assert (
        client.post(
            "/api/v1/chat",
            headers={"Authorization": f"Bearer {tampered}"},
            json={"question": "Leave policy?"},
        ).status_code
        == 401
    )


def test_auditor_can_read_audit_and_monitoring_but_cannot_chat_or_change_docs(auth_helpers):
    client = auth_helpers["client"]
    auditor_headers = auth_helpers["headers_for"]("Northwind Retail", "Auditor")

    assert client.get("/api/v1/audit", headers=auditor_headers).status_code == 200
    assert client.get("/api/v1/monitoring", headers=auditor_headers).status_code == 200
    assert client.post("/api/v1/chat", headers=auditor_headers, json={"question": "Leave policy?"}).status_code == 403
    assert (
        client.post(
            "/api/v1/documents",
            headers=auditor_headers,
            data={"title": "Test", "department": "HR", "access_level": "All staff", "version": "v1"},
            files={"file": ("t.md", b"# Test\nBody")},
        ).status_code
        == 403
    )


def test_pii_redacted_from_answers_and_audit_logs(auth_helpers):
    client = auth_helpers["client"]
    emp_headers = auth_helpers["headers_for"]("Northwind Retail", "Employee", "HR")
    aud_headers = auth_helpers["headers_for"]("Northwind Retail", "Auditor")

    r = client.post(
        "/api/v1/chat",
        headers=emp_headers,
        json={"question": "Who is the after-hours safety lead in Emergency Response Contact Directory and what is their contact?"},
    )
    assert r.status_code == 200
    ans = r.json()["answer"]
    # Ensure synthetic PII values are never leaked unmasked
    for raw_pii in ["+91-98201-44312", "rohan.kulkarni@northwindretail.example", "NWR-EMP-4821", "ACCT-449012837412"]:
        assert raw_pii not in ans
    assert "[REDACTED_" in ans

    audit_events = client.get("/api/v1/audit?limit=20", headers=aud_headers).json()["events"]
    serialized_logs = str(audit_events)
    for raw_pii in ["+91-98201-44312", "rohan.kulkarni@northwindretail.example", "NWR-EMP-4821", "ACCT-449012837412"]:
        assert raw_pii not in serialized_logs


def test_api_key_auth_and_rate_limiting(auth_helpers):
    client = auth_helpers["client"]
    container = auth_helpers["container"]
    raw_key = auth_helpers["register_test_api_key"]("NWR-SVC-PORTAL")

    # Allowed endpoint works
    r_ok = client.post("/api/v1/chat", headers={"X-API-Key": raw_key}, json={"question": "What is the annual leave allowance?"})
    assert r_ok.status_code == 200

    # Disallowed endpoint rejected
    assert client.get("/api/v1/audit", headers={"X-API-Key": raw_key}).status_code == 403

    # Rate limit enforcement
    container.settings.rate_limit_api_key_per_min = 2
    container.rate_limiter.reset()
    assert client.post("/api/v1/chat", headers={"X-API-Key": raw_key}, json={"question": "Leave policy?"}).status_code == 200
    assert client.post("/api/v1/chat", headers={"X-API-Key": raw_key}, json={"question": "Leave policy?"}).status_code == 200
    assert client.post("/api/v1/chat", headers={"X-API-Key": raw_key}, json={"question": "Leave policy?"}).status_code == 429


def test_prompt_versioning_creates_new_version_and_logs_on_requests(auth_helpers):
    client = auth_helpers["client"]
    container = auth_helpers["container"]
    admin_headers = auth_helpers["headers_for"]("Northwind Retail", "Department Admin", "IT")
    emp_headers = auth_helpers["headers_for"]("Northwind Retail", "Employee", "HR")

    # Register prompt v1.2
    container.db.register_prompt_version({
        "name": "rag_answer_prompt",
        "version": "v1.2",
        "owner": "AI Platform Team",
        "model": "northwind-grounded-local-v1",
        "variables": ["company", "department", "role", "question", "context_chunks"],
        "expected_output": "Strict cited response.",
        "guardrails": ["Cite retrieved chunks only"],
        "test_cases": [],
        "change_notes": "v1.2 test rollout",
        "template": "Answer {question} from {context_chunks}",
    }, activate=True)

    prompts = client.get("/api/v1/prompts", headers=admin_headers).json()["prompts"]
    versions = [p["version"] for p in prompts if p["name"] == "rag_answer_prompt"]
    assert {"v1.0", "v1.1", "v1.2"}.issubset(set(versions))

    r_chat = client.post("/api/v1/chat", headers=emp_headers, json={"question": "How many annual leave days do staff receive?"})
    assert r_chat.json()["prompt_version"] == "rag_answer_prompt@v1.2"
