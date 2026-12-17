"""R4 LangGraph workflow tests: citations, sensitive routing, reviewer actions, out-of-scope refusal, missing KB, and retry limit."""

from __future__ import annotations

from api.services.llm_provider import GenerationOutput


def test_citations_always_match_retrieved_chunks(auth_helpers):
    client = auth_helpers["client"]
    headers = auth_helpers["headers_for"]("Northwind Retail", "Employee", "HR")

    r = client.post(
        "/api/v1/chat",
        headers=headers,
        json={"question": "How many annual leave days do Northwind Retail staff receive under the current policy?"},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "Answered"
    assert len(body["citations"]) >= 1
    assert "18" in body["answer"]
    assert "15 annual leave" not in body["answer"]  # superseded v1 never cited

    # Verify citation points to actual retrieved chunks in monitoring trace
    admin_headers = auth_helpers["headers_for"]("Northwind Retail", "Auditor", "HR")
    mon = client.get("/api/v1/monitoring", headers=admin_headers).json()
    trace = next(t for t in mon["recent_traces"] if t["request_id"] == body["request_id"])
    retrieved_ids = {c["chunk_id"] for c in trace["retrieved_chunks"]}
    for cit in body["citations"]:
        assert cit["chunk_id"] in retrieved_ids


def test_sensitive_topic_routes_to_review_and_reviewer_workflow(auth_helpers):
    client = auth_helpers["client"]
    emp_headers = auth_helpers["headers_for"]("Northwind Retail", "Employee", "HR")
    rev_retail = auth_helpers["headers_for"]("Northwind Retail", "Reviewer", "HR")
    rev_logistics = auth_helpers["headers_for"]("Northwind Logistics", "Reviewer", "HR")

    r = client.post(
        "/api/v1/chat",
        headers=emp_headers,
        json={"question": "What is the termination and disciplinary action procedure?"},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "Pending review"
    assert body["review_id"] is not None
    # User does NOT see draft before approval
    assert "routed to a human reviewer" in body["answer"].lower()

    # Other company's reviewer cannot access or decide this review
    assert len(client.get("/api/v1/reviews", headers=rev_logistics).json()["reviews"]) == 0
    assert (
        client.post(
            f"/api/v1/reviews/{body['review_id']}",
            headers=rev_logistics,
            json={"decision": "Approved"},
        ).status_code
        == 403
    )

    # Owning company's reviewer edits and approves
    dec = client.post(
        f"/api/v1/reviews/{body['review_id']}",
        headers=rev_retail,
        json={"decision": "Edited", "edited_answer": "Please consult HR Business Partner for approved PIP and termination guidance."},
    )
    assert dec.status_code == 200
    assert dec.json()["review"]["decision"] == "Edited"

    # Now employee sees the approved answer
    conv = client.get(f"/api/v1/conversations/{body['request_id']}", headers=emp_headers).json()
    assert conv["status"] == "Answered"
    assert "HR Business Partner" in conv["answer"]


def test_out_of_scope_and_not_in_kb(auth_helpers):
    client = auth_helpers["client"]
    headers = auth_helpers["headers_for"]("Northwind Logistics", "Employee", "Operations")

    r_oos = client.post("/api/v1/chat", headers=headers, json={"question": "What is the weather forecast in Bengaluru tomorrow?"})
    assert r_oos.status_code == 200
    assert r_oos.json()["status"] == "Refused"

    r_missing = client.post("/api/v1/chat", headers=headers, json={"question": "What is the policy on lunar cargo orbital launch insurance?"})
    assert r_missing.status_code == 200
    assert r_missing.json()["status"] == "Not in knowledge base"


def test_retry_limit_never_exceeded_and_routes_to_review(auth_helpers, monkeypatch):
    container = auth_helpers["container"]
    user = auth_helpers["get_user"]("Northwind Retail", "Employee", "HR")

    # Force LLM to emit an ungrounded draft with a fabricated citation so validation always fails
    def bad_gen(**kwargs):
        return GenerationOutput(
            answer="Totally unsupported claim [Fabricated Doc | Section 99 | v9].",
            citations=[{"chunk_id": "FAKE-CHUNK", "doc_id": "FAKE", "title": "Fabricated Doc", "section": "Section 99", "version": "v9", "score": 0.9, "excerpt": ""}],
            not_in_kb=False,
            tokens_used=25,
            estimated_cost_usd=0.0001,
        )

    monkeypatch.setattr(container.llm, "generate_grounded_answer", bad_gen)
    state = container.workflow.run(
        request_id="REQ-RETRY-TEST",
        question="How many annual leave days do Northwind Retail staff receive?",
        user=user,
    )
    # max_retries = 2 -> initial attempt (retry_count=0) + 2 retries (retry_count=2) = 3 drafts max
    assert state["retry_count"] == container.settings.langgraph_max_retries
    assert len(state["drafts"]) == container.settings.langgraph_max_retries + 1
    assert state["validation_passed"] is False
    assert state["final_status"] == "Pending review"
