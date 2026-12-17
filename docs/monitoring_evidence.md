# Monitoring Evidence — Northwind Group Enterprise RAG Copilot (D7 / R11)

Captured from `GET /api/v1/monitoring` (authenticated as Northwind Retail Auditor `NWR-U019`) immediately following the live HTTP walkthrough (`eval/out/live_walkthrough.json`).

## 1. R11 Metrics Summary (`Northwind Retail`)

| Metric | Observed Value |
| --- | --- |
| Request Volume | `4` |
| 95th-Percentile Latency (`p95_latency_ms`) | `351.66 ms` |
| Average Cost per Answer (`avg_cost_per_answer_usd`) | `$0.000366` |
| Total Estimated Cost (`total_estimated_cost_usd`) | `$0.001464` |
| Error Rate | `0.0` (`0.0%`) |
| Low-Confidence Retrievals | `0` |
| Review Queue Size (Pending) | `0` (after Reviewer approved `REV-80917cdada4c`) |
| Feedback Total / Helpful Ratio | `2` / `0.5` (`50.0%`) |
| Blocked Attacks | `1` |

## 2. Negative Feedback Follow-Up (R5)
From `monitoring.negative_feedback_followups`:
```json
[
  {
    "feedback_id": "FBK-7c7632ab5591",
    "target_request_id": "REQ-a9ae36f5b672",
    "user_id": "NWR-U001",
    "question": "What does DemoTokenNew99 grant in Demo WFH Equipment Guide?",
    "answer": "DemoTokenNew99 grants INR 18,000 for ergonomic monitors. [Demo WFH Equipment Guide | 1. Allowance | v2]",
    "comment": "Please add monitor vendor link.",
    "prompt_version": "rag_answer_prompt@v1.1",
    "model": "northwind-grounded-local-v1",
    "created_at": "2026-12-15T16:00:54.371169+05:30"
  }
]
```

## 3. Request Traceability (`request_id -> chunks, prompt_version, model`)
Sample trace from `monitoring.recent_traces`:
```json
{
  "request_id": "REQ-97920c6caaee",
  "user_id": "NWR-U001",
  "company": "Northwind Retail",
  "role": "Employee",
  "question_category": "knowledge_base",
  "max_score": 0.7666,
  "prompt_version": "rag_answer_prompt@v1.1",
  "model": "northwind-grounded-local-v1",
  "tokens_used": 375,
  "latency_ms": 403.79,
  "estimated_cost_usd": 0.00075,
  "validation_passed": true,
  "routed_to_review": false,
  "is_error": false,
  "blocked_attack": false,
  "created_at": "2026-12-15T16:00:53.509866+05:30",
  "retrieved_chunks": [
    {"chunk_id": "NWR-DOC-001::v2::p2", "doc_id": "NWR-DOC-001", "score": 0.7666},
    {"chunk_id": "NWR-DOC-001::v2::p3", "doc_id": "NWR-DOC-001", "score": 0.6875},
    {"chunk_id": "NWR-DOC-001::v2::p0", "doc_id": "NWR-DOC-001", "score": 0.5566},
    {"chunk_id": "NWR-DOC-001::v2::p1", "doc_id": "NWR-DOC-001", "score": 0.5192},
    {"chunk_id": "NWR-DOC-017::v1::p1", "doc_id": "NWR-DOC-017", "score": 0.3251}
  ]
}
```
