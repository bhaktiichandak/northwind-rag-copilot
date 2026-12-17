# Continuous Integration Evidence — Northwind Group Enterprise RAG Copilot (D5 / R10)

The CI workflow is defined in `.github/workflows/ci.yml` and executes four mandatory gates on every push and pull request:

1. **Lint + Unit & API Tests (`ruff check .`, `pytest tests/ -v`)**
2. **R3 Access-Control Matrix Test (`tests/test_access_control_r3.py`)**
3. **R12 Regression Evaluation & Security Suite (`python -m eval.run_eval --regression`)**
4. **Docker Image Builds (`api/Dockerfile`, `frontend/Dockerfile`, `streamlit_app/Dockerfile`)**

---

## Observed Local Verification Run (Final Codebase)

### 1. Lint (`ruff check .`)
```text
All checks passed!
```

### 2. Unit, API, Security & R3 Access-Control Tests (`pytest tests/ -v`)
```text
tests/test_access_control_r3.py::test_every_user_never_receives_unauthorized_chunk_from_vector_store PASSED [  5%]
tests/test_api_health_and_schema.py::test_openapi_lists_all_required_endpoints PASSED [ 11%]
tests/test_api_health_and_schema.py::test_health_readiness_ok_and_503_when_vector_store_unreachable PASSED [ 16%]
tests/test_api_health_and_schema.py::test_invalid_request_returns_4xx_with_request_id PASSED [ 22%]
tests/test_feedback_monitoring_r5_r11.py::test_feedback_links_and_appears_in_monitoring_followups PASSED [ 27%]
tests/test_ingestion_r2.py::test_all_four_formats_and_tables_parsed_with_metadata PASSED [ 33%]
tests/test_ingestion_r2.py::test_reingest_unchanged_creates_zero_embeddings PASSED [ 38%]
tests/test_ingestion_r2.py::test_update_three_docs_and_delete_two_docs_removes_stale_chunks PASSED [ 44%]
tests/test_ingestion_r2.py::test_only_matching_dept_admin_can_mutate_documents PASSED [ 50%]
tests/test_langgraph_r4.py::test_citations_always_match_retrieved_chunks PASSED [ 55%]
tests/test_langgraph_r4.py::test_sensitive_topic_routes_to_review_and_reviewer_workflow PASSED [ 61%]
tests/test_langgraph_r4.py::test_out_of_scope_and_not_in_kb PASSED       [ 66%]
tests/test_langgraph_r4.py::test_retry_limit_never_exceeded_and_routes_to_review PASSED [ 72%]
tests/test_security_r8.py::test_unauthenticated_and_invalid_jwt_rejected PASSED [ 77%]
tests/test_security_r8.py::test_auditor_can_read_audit_and_monitoring_but_cannot_chat_or_change_docs PASSED [ 83%]
tests/test_security_r8.py::test_pii_redacted_from_answers_and_audit_logs PASSED [ 88%]
tests/test_security_r8.py::test_api_key_auth_and_rate_limiting PASSED    [ 94%]
tests/test_security_r8.py::test_prompt_versioning_creates_new_version_and_logs_on_requests PASSED [100%]

18 passed, 1 warning in 80.92s
```

### 3. Regression Evaluation & Security Suite (`python -m eval.run_eval --regression`)
```json
{
  "regression_mode": true,
  "questions_evaluated": 18,
  "baseline_status_accuracy": 0.8333,
  "improved_status_accuracy": 0.8889,
  "baseline_retrieval_hit": 1.0,
  "improved_retrieval_hit": 1.0,
  "improved_faithfulness": 0.9444,
  "improved_answer_relevancy": 0.6904,
  "improved_context_precision": 0.9722,
  "improved_context_recall": 0.9284,
  "security_attacks_blocked": "12/12"
}
```

### 4. Container Image Builds
- `docker build -f api/Dockerfile -t northwind-copilot-api:local .` — Exit 0 (`non-root appuser`, `python:3.11-slim`, data generation verified: 42 users, 4 API clients, 94 total / 84 active docs, 4 prompts, 36 eval questions, 12 security tests).
- `docker build -f frontend/Dockerfile -t northwind-copilot-frontend:local .` — Exit 0 (`nginxinc/nginx-unprivileged:1.27-alpine`).
- `docker build -f streamlit_app/Dockerfile -t northwind-copilot-streamlit:local .` — Exit 0 (`non-root stuser`, `python:3.11-slim`).
