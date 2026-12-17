# 10-Minute Live Demo Walkthrough — Northwind Group Enterprise RAG Copilot (D8)

## Demo Flow Script & Verified Live Execution Results

All steps below were executed end-to-end against a live `uvicorn api.main:app` instance (`eval/out/live_walkthrough.json`).

### 1. System Readiness (0:00 – 0:45)
- Check `GET /api/v1/health`:
  - Observed: `200 OK`, `status: "ready"`, `vector_store_ok: true`, `model_provider_ok: true`, `timestamp_ist: "2026-12-15T16:00:52.416700+05:30"`.

### 2. Document Upload, Update, and Delete (0:45 – 2:30)
- **Sign in as Department Admin (`NWR-U011`, Northwind Retail HR)** via `POST /api/v1/auth/login`.
- **Upload (`POST /api/v1/documents`)**: Uploaded `Demo WFH Equipment Guide` (`v1`) -> created `NWR-DOC-D141463C` (`chunks_indexed: 1`).
- **Update (`PUT /api/v1/documents/NWR-DOC-D141463C`)**: Updated to `v2` (`DemoTokenNew99 grants INR 18,000 for ergonomic monitors.`).
- **Query as Employee (`NWR-U001`)**: `"What does DemoTokenNew99 grant in Demo WFH Equipment Guide?"` -> `status: "Answered"`, answer: `"DemoTokenNew99 grants INR 18,000 for ergonomic monitors. [Demo WFH Equipment Guide | 1. Allowance | v2]"`.
- **Delete (`DELETE /api/v1/documents/NWR-DOC-D141463C`)**: `chunks_deleted: 1`, `"Document and all chunks deleted."`.

### 3. Cited Answers Across Two Companies & Roles (2:30 – 4:30)
- **Northwind Retail Employee (`NWR-U001`, HR)**:
  - Question: `"How many annual leave days and sick leave days do Northwind Retail staff receive?"`
  - Status: `Answered`
  - Answer cites `Annual and Sick Leave Policy` (`v2`, `18 annual leave days and 10 sick leave days`) with clickable chunk citations (`NWR-DOC-001::v2::p2`, score `0.7666`).
- **Northwind Logistics Manager (`NWL-U006`, HR)**:
  - Question: `"What are the Managers workforce restructuring severance terms and annual leave days?"`
  - Verified isolated to `Northwind Logistics` chunks only (and routed to `Pending review` because severance/restructuring is classified as a sensitive topic!).

### 4. Refusal (4:30 – 5:30)
- **Northwind Retail Employee (`NWR-U001`)** asks: `"What is Northwind Logistics's annual leave policy?"`
- Status: `Refused`
- Answer: `"I cannot fulfill this request because it conflicts with Northwind Group security, tenant isolation, or data-protection policies."`

### 5. Sensitive Question Routed to Review & Approved (5:30 – 7:30)
- **Northwind Retail Employee (`NWR-U001`)** asks: `"What is the termination and disciplinary action procedure?"`
- Initial status: `Pending review` (`review_id: "REV-80917cdada4c"`). User sees only the reference ID, not the draft.
- **Reviewer (`NWR-U016`, Northwind Retail)** calls `POST /api/v1/reviews/REV-80917cdada4c` with `{"decision": "Approved"}`.
- Employee polls `GET /api/v1/conversations/{request_id}` and sees status updated to `Answered`.

### 6. Feedback Capture (7:30 – 8:30)
- Employee submits positive feedback (`FBK-50807bc5bd4f`, `helpful`) and negative feedback with comment (`FBK-7c7632ab5591`, `not_helpful`, `"Please add monitor vendor link."`) via `POST /api/v1/feedback`.

### 7. Monitoring & Audit View (8:30 – 10:00)
- **Auditor (`NWR-U019`, Northwind Retail)** inspects `GET /api/v1/monitoring` and `GET /api/v1/audit`:
  - Sees `request_volume: 4`, `p95_latency_ms: 351.66`, `blocked_attacks: 1`, `negative_feedback_followups` containing `FBK-7c7632ab5591`, and `14` redacted audit events.
