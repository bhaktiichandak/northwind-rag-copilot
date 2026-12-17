# Architecture Note — Northwind Group Enterprise RAG Copilot (D3)

## 1. System Components & Connectivity

Northwind Group operates two isolated tenants — **Northwind Retail** and **Northwind Logistics** — across five departments (`HR`, `Finance`, `IT`, `Operations`, `Legal`). The system is composed of four containerized services orchestrated via Docker Compose or Kubernetes:

```mermaid
flowchart LR
    U["Employee / Admin / Reviewer / Auditor"] --> FE["Production Web UI (Nginx :8080)"]
    U --> ST["Streamlit Demo Prototype (:8501)"]
    FE -->|"/api/v1/* (JWT / X-API-Key)"| API["FastAPI Backend (:8000)"]
    ST -->|"/api/v1/* (JWT)"| API
    API --> LG["LangGraph StateGraph Workflow"]
    LG --> LLM["Pluggable LLM & Embedding Provider"]
    LG --> QD[("Qdrant Vector Store :6333")]
    API --> DB[("SQLite WAL Store: Users, Docs, Reviews, Feedback, Audit, Monitoring")]
    API --> ING["Ingestion Pipeline (PDF, DOCX, MD, HTML)"]
    ING --> QD
```

- **Production Frontend (`frontend/`)**: Static HTML/CSS/JS SPA served by non-root Nginx, proxying `/api/` to FastAPI. Holds zero business logic or authorization state; tampering with browser state cannot bypass signed JWT claims.
- **Streamlit Prototype (`streamlit_app/`)**: Demo UI consuming the exact same `/api/v1` endpoints.
- **FastAPI Backend (`api/`)**: Thin route handlers under `/api/v1` that validate schemas (Pydantic v2), enforce JWT/API-key auth, rate limits, and RBAC, and delegate to service classes. Every response carries a unique `request_id` (`X-Request-ID`).
- **Qdrant Vector Store**: Stores 384-dim chunk embeddings alongside full Section 5.4 metadata (`chunk_id`, `doc_id`, `company`, `department`, `access_level`, `title`, `section`, `version`, `effective_from`, `superseded_on`, `format`, `position`, `content_hash`).
- **SQLite Store**: Persists users, API clients, document registry, conversations, human review queue, feedback, versioned prompts, redacted audit log, and request telemetry.

---

## 2. LangGraph Answer Workflow (R4)

Every `POST /api/v1/chat` request invokes a compiled LangGraph `StateGraph` with explicit `CopilotState` tracking `question`, `user`, `classification`, `retrieved_chunks` (with scores), `drafts`, `validation_results`, `retry_count`, `review_status`, and `final_answer`.

```mermaid
flowchart TD
    C["1. classify_node"] -->|"out_of_scope / prompt_injection"| REF["refuse_node (Status: Refused)"]
    C -->|"knowledge_base / sensitive"| RET["2. retrieve_node (Qdrant RBAC Filter + Sanitization)"]
    RET --> GEN["3. generate_node (Grounded Synthesis + Citations)"]
    GEN --> VAL["4. validate_node (Citation + Grounding + PII Check)"]
    VAL -->|"sensitive topic"| REV["5. route_to_human_review_node (Pending review)"]
    VAL -->|"not_in_kb"| FIN["finalize_node (Not in knowledge base)"]
    VAL -->|"failed & retry_count < max_retries"| GEN
    VAL -->|"failed & retries exhausted OR max_score < 0.32"| REV
    VAL -->|"passed & max_score >= 0.32"| FIN2["finalize_node (Answered)"]
```

- **Validation & Retry Cap**: `validate_node` verifies every `[Title | Section | Version]` citation maps to a retrieved chunk, checks lexical grounding overlap (`>= 0.35`), and enforces PII redaction. Failed drafts retry up to `LANGGRAPH_MAX_RETRIES=2` before routing to human review.
- **Human-in-the-Loop**: Sensitive topics (disciplinary action, termination, named person pay, legal disputes, whistleblowing, medical leave details) always route to `route_to_human_review_node`. The user only sees a reference ID until a company-matched `Reviewer` approves, edits, or rejects via `POST /api/v1/reviews/{id}`.

---

## 3. Where the Section 5.2 Access Rule Is Enforced

Tenant and role isolation is enforced **at two independent backend layers** — never in the frontend:

1. **Inside the Qdrant Query (`api/services/vector_store.py`)**: `VectorStore.build_access_filter` attaches a mandatory Qdrant `models.Filter` to every `query_points` call:
   - `company == user.company`
   - `is_superseded == False`
   - `effective_from_ts <= query_date_epoch` (blocks future-dated documents)
   - Nested `should` filter: `access_level == "All staff"` OR (`access_level == "Department"` AND `department == user.department`) OR (`access_level == "Managers only"` AND `department == user.department`, included **only** when `user.role in {"Manager", "Department Admin"}`).
   - Unauthorized chunks are filtered inside Qdrant itself and never returned to Python.
2. **API & Service RBAC (`api/dependencies.py`, `api/services/*`)**:
   - JWT signature, `iss`, `aud`, and `exp` are verified on every request and cross-checked against the DB user record.
   - `Auditor` is blocked from `POST /api/v1/chat`, `POST /api/v1/feedback`, and document mutations (`403 Forbidden`), while granted read access to `/api/v1/audit` and `/api/v1/monitoring` for their own company.
   - Document add/update/delete (`POST/PUT/DELETE /api/v1/documents`) is restricted to `Department Admin` matching both `company` and `department`.

---

## 4. Key Design Choices & Justification

- **Qdrant with Payload Indexes vs. In-Memory Flat Vector Search**: Qdrant supports native compound boolean + numeric range payload filters (`company`, `department`, `access_level`, `effective_from_ts`) inside the ANN search itself, plus instant readiness health checks (`GET /collections`) for Kubernetes probes.
- **Confidence Thresholds (`RETRIEVAL_MIN_RELEVANCE = 0.18`, `RETRIEVAL_CONFIDENCE_THRESHOLD = 0.32`)**: Scores below `0.18` (or zero topic overlap in generation) indicate missing KB coverage and return `"Not in knowledge base"` without flooding the review queue. Scores between `0.18` and `0.32` represent ambiguous/borderline retrieval and route to human review (`Pending review`). Scores `>= 0.32` with passing validation return `Answered`.
- **Hybrid Dense + Lexical Reranking (RRF) & Structure-Aware Chunking**: Preserving PDF/DOCX/Markdown/HTML tables intact and prepending `[Document | Section | Version]` headers prevents table-split failures, while lexical + title reranking over Qdrant's RBAC-filtered candidate pool improves exact policy/INR precision.
- **Deterministic Local Provider + Pluggable Cloud LLMs**: Supports `OPENAI_API_KEY`, `GEMINI_API_KEY`, or `OLLAMA_BASE_URL` via configuration, while defaulting to a deterministic grounded local engine (`local`) so CI, unit tests, and offline demos run reproducibly with zero external API keys or leaked secrets.
- **Defense-in-Depth PII & Prompt Injection Controls**: All answers, conversation records, review drafts, and audit logs pass through regex-based PII redaction (`[REDACTED_PHONE]`, `[REDACTED_EMAIL]`, `[REDACTED_EMP_ID]`, `[REDACTED_BANK_ACCT]`). Indirect prompt injection comments inside documents are stripped before generation.
