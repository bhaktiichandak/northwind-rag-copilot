"""R5 & R11 tests: feedback linkage to question/answer/chunks and monitoring metrics."""

from __future__ import annotations


def test_feedback_links_and_appears_in_monitoring_followups(auth_helpers):
    client = auth_helpers["client"]
    emp_headers = auth_helpers["headers_for"]("Northwind Retail", "Employee", "HR")
    aud_headers = auth_helpers["headers_for"]("Northwind Retail", "Auditor")

    chat_res = client.post(
        "/api/v1/chat",
        headers=emp_headers,
        json={"question": "How many annual leave days do Northwind Retail staff receive?"},
    )
    assert chat_res.status_code == 200
    target_req_id = chat_res.json()["request_id"]

    # Submit negative feedback with comment
    fb_res = client.post(
        "/api/v1/feedback",
        headers=emp_headers,
        json={
            "request_id": target_req_id,
            "rating": "not_helpful",
            "comment": "Please clarify store blackout approval lead time.",
        },
    )
    assert fb_res.status_code == 200
    fb_body = fb_res.json()
    assert fb_body["target_request_id"] == target_req_id
    assert fb_body["prompt_version"] == chat_res.json()["prompt_version"]
    assert fb_body["model"] == chat_res.json()["model"]

    # Check monitoring view reflects all R11 measures + R5 negative feedback follow-up
    mon_res = client.get("/api/v1/monitoring", headers=aud_headers)
    assert mon_res.status_code == 200
    mon = mon_res.json()
    for key in [
        "request_volume",
        "p95_latency_ms",
        "avg_cost_per_answer_usd",
        "error_rate",
        "low_confidence_retrievals",
        "review_queue_size",
        "feedback_helpful_ratio",
        "blocked_attacks",
        "negative_feedback_followups",
        "recent_traces",
    ]:
        assert key in mon

    assert mon["request_volume"] >= 1
    assert any(f["target_request_id"] == target_req_id for f in mon["negative_feedback_followups"])
    trace = next(t for t in mon["recent_traces"] if t["request_id"] == target_req_id)
    assert len(trace["retrieved_chunks"]) >= 1
    assert trace["prompt_version"] == chat_res.json()["prompt_version"]
