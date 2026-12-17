# Northwind Group — Enterprise RAG Copilot (AI 202 Capstone)

Tenant-isolated, RBAC-enforced Enterprise RAG Copilot serving **Northwind Retail** and **Northwind Logistics** across five departments (`HR`, `Finance`, `IT`, `Operations`, `Legal`).

## Features
- **FastAPI Backend (`/api/v1`)**: Versioned REST API with OpenAPI schemas, `X-Request-ID` tracing, JWT + API-key auth, sliding-window rate limits, and `/api/v1/health` readiness check.
- **Multi-Format Ingestion (R2)**: Parses PDF, DOCX, Markdown, and HTML (including tables), chunks with Section 5.4 metadata, deduplicates unchanged files by `content_hash` (0 embedding calls), and replaces/deletes stale chunks on update/delete.
- **Vector Search with In-Query RBAC (R3)**: Qdrant payload filters enforce company isolation, department/Managers-only access rules, effective dates, and non-superseded versions inside the vector query itself.
- **LangGraph Workflow (R4)**: Explicit `StateGraph` (`classify -> retrieve -> generate -> validate -> retry / route_to_human_review -> finalize`) with strict citation verification, PII redaction, and sensitive-topic human approval.
- **Dual UIs (R6 & R7)**: Production Nginx + HTML/JS SPA (`http://localhost:8080`) and Streamlit prototype (`http://localhost:8501`), both strictly calling the backend API.
- **Monitoring, Audit, RAGAS Evaluation & Security Suite (R5, R8, R11–R13)**: Redacted audit logs, R11 KPI telemetry, versioned prompt registry, 36-question RAGAS evaluation (before/after improvement), and 12-attack security test suite.

---

## Quick Start (Single Command)

1. Optional: copy `.env.example` to `.env` if you want to configure `OPENAI_API_KEY`, `GEMINI_API_KEY`, or `OLLAMA_BASE_URL`. By default, the stack runs out-of-the-box with the deterministic local grounded provider (`LLM_PROVIDER=local`).
2. Start the full stack (`qdrant`, `api`, `frontend`, `streamlit`):

```bash
docker compose up --build
```

- **Production Web UI:** `http://localhost:8080`
- **Streamlit Demo Prototype:** `http://localhost:8501`
- **FastAPI OpenAPI Docs:** `http://localhost:8000/api/v1/docs`
- **Qdrant Dashboard:** `http://localhost:6333/dashboard`

---

## Demo Sign-In Accounts (One per Role & Company)

All demo identities are synthetic and generated reproducibly by `python -m data_gen.generate_data --output-dir data`. Select any user in the UI dropdown or call `POST /api/v1/auth/login` with `{"user_id": "<ID>"}`:

| Company | Role | Department | User ID | Email |
| --- | --- | --- | --- | --- |
| Northwind Retail | Employee | HR | `NWR-U001` | `aarav.sharma.hr.nwr@northwindretail.example` |
| Northwind Retail | Manager | HR | `NWR-U006` | `meera.reddy.hr.nwr@northwindretail.example` |
| Northwind Retail | Department Admin | HR | `NWR-U011` | `siddharth.bhat.hr.nwr@northwindretail.example` |
| Northwind Retail | Reviewer | HR | `NWR-U016` | `pooja.sinha.reviewer1.nwr@northwindretail.example` |
| Northwind Retail | Auditor | HR | `NWR-U019` | `karan.chopra.auditor1.nwr@northwindretail.example` |
| Northwind Logistics | Employee | HR | `NWL-U001` | `sneha.reddy.hr.nwl@northwindlogistics.example` |
| Northwind Logistics | Manager | HR | `NWL-U006` | `nikhil.bhat.hr.nwl@northwindlogistics.example` |
| Northwind Logistics | Department Admin | HR | `NWL-U011` | `neha.sinha.hr.nwl@northwindlogistics.example` |
| Northwind Logistics | Reviewer | HR | `NWL-U016` | `karan.reddy.reviewer1.nwl@northwindlogistics.example` |
| Northwind Logistics | Auditor | HR | `NWL-U019` | `aarav.verma.auditor1.nwl@northwindlogistics.example` |

> **Security Note:** No secrets, real credentials, or API keys are committed to this repository or baked into container images.

---

## Local Testing, Evaluation & CI

```bash
# Regenerate synthetic dataset & KB reproducibly (IST timestamps)
python -m data_gen.generate_data --output-dir data

# Lint + Unit/API + R3 Access-Control Matrix
ruff check .
pytest tests/ -v

# Run full RAGAS evaluation (before/after) + 12-attack security suite
python -m eval.run_eval --data-dir data --output-dir eval/out --report-path docs/evaluation_report.md
```

---

## Kubernetes Deployment (`k8s/`)

```bash
kubectl apply -f k8s/namespace.yaml
kubectl apply -f k8s/configmap.yaml
kubectl apply -f k8s/secret.yaml   # Replace placeholder values before production deploy
kubectl apply -f k8s/qdrant.yaml
kubectl apply -f k8s/api.yaml
kubectl apply -f k8s/frontend.yaml
kubectl apply -f k8s/streamlit.yaml
```
