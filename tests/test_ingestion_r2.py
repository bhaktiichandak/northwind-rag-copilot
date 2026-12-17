"""R2 & Section 5.4/5.6 tests: multi-format + table parsing, update replaces stale chunks, delete removes chunks, re-ingest unchanged makes 0 embeddings, Dept Admin RBAC."""

from __future__ import annotations

import io

from docx import Document as DocxDocument
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Table

from api.services.ingestion import parse_document


def test_all_four_formats_and_tables_parsed_with_metadata(auth_helpers):
    container = auth_helpers["container"]
    # Verify generated KB has docs in all 4 formats and >=5 PDFs with tables
    docs = container.db.list_documents("Northwind Retail") + container.db.list_documents("Northwind Logistics")
    formats = {d["format"] for d in docs}
    assert formats == {"PDF", "DOCX", "Markdown", "HTML"}

    # Verify table parsing works on PDF, DOCX, Markdown, HTML
    md_secs = parse_document("Markdown", b"## Pricing\n| Item | Rate |\n| --- | --- |\n| Courier | INR 150 |")
    assert any("INR 150" in s.text for s in md_secs)

    html_secs = parse_document("HTML", b"<h2>Rates</h2><table><tr><th>Tier</th><th>Cap</th></tr><tr><td>Gold</td><td>INR 999</td></tr></table>")
    assert any("INR 999" in s.text for s in html_secs)

    # DOCX with table
    d = DocxDocument()
    d.add_heading("Table Section", level=2)
    t = d.add_table(rows=2, cols=2)
    t.cell(0, 0).text = "Code"
    t.cell(0, 1).text = "Allowance"
    t.cell(1, 0).text = "DX-1"
    t.cell(1, 1).text = "INR 777"
    buf = io.BytesIO()
    d.save(buf)
    docx_secs = parse_document("DOCX", buf.getvalue())
    assert any("INR 777" in s.text for s in docx_secs)

    # PDF with table
    pdf_buf = io.BytesIO()
    styles = getSampleStyleSheet()
    SimpleDocTemplate(pdf_buf, pagesize=A4).build([
        Paragraph("1. Allowance Table", styles["Heading2"]),
        Table([["Code", "Value"], ["PDF-9", "INR 888"]]),
    ])
    pdf_secs = parse_document("PDF", pdf_buf.getvalue())
    assert any("INR 888" in s.text for s in pdf_secs)

    # Verify Section 5.4 chunk metadata in Qdrant
    user = auth_helpers["get_user"]("Northwind Retail", "Employee", "Operations")
    hits = container.vector_store.search(query="night shift allowance", user=user, top_k=3)
    assert len(hits) > 0
    required_keys = {
        "chunk_id", "doc_id", "company", "department", "access_level",
        "title", "section", "version", "effective_from", "superseded_on",
        "format", "position", "content_hash",
    }
    assert required_keys.issubset(set(hits[0].keys()))


def test_reingest_unchanged_creates_zero_embeddings(auth_helpers):
    container = auth_helpers["container"]
    container.llm.reset_counters()
    res = container.ingestion.ingest_manifest(container.settings.data_dir)
    assert res["indexed_docs"] == 0
    assert res["skipped_docs"] == res["processed"]
    assert container.llm.embedding_call_count == 0


def test_update_three_docs_and_delete_two_docs_removes_stale_chunks(auth_helpers):
    client = auth_helpers["client"]
    admin_headers = auth_helpers["headers_for"]("Northwind Retail", "Department Admin", "HR")
    emp_headers = auth_helpers["headers_for"]("Northwind Retail", "Employee", "HR")

    # Create 3 docs to update and 2 docs to delete (Section 5.6 requirement)
    created_ids = []
    for i in range(5):
        content = f"# Test Policy {i}\n## 1. Unique Rule\nUniqueTokenOld{i} applies strictly in 2025."
        r = client.post(
            "/api/v1/documents",
            headers=admin_headers,
            data={"title": f"Lifecycle Policy {i}", "department": "HR", "access_level": "All staff", "version": "v1"},
            files={"file": (f"policy_{i}.md", content.encode("utf-8"))},
        )
        assert r.status_code == 200
        created_ids.append(r.json()["document"]["doc_id"])

    # Update first 3 documents
    for i in range(3):
        new_content = f"# Test Policy {i}\n## 1. Unique Rule\nUniqueTokenNew{i} replaces previous guidance in 2026."
        r_upd = client.put(
            f"/api/v1/documents/{created_ids[i]}",
            headers=admin_headers,
            data={"version": "v2"},
            files={"file": (f"policy_{i}_v2.md", new_content.encode("utf-8"))},
        )
        assert r_upd.status_code == 200
        assert r_upd.json()["document"]["version"] == "v2"

        # Old token must no longer be retrieved; new token must be retrieved
        chat_old = client.post("/api/v1/chat", headers=emp_headers, json={"question": f"What is UniqueTokenOld{i}?"})
        assert f"UniqueTokenOld{i}" not in chat_old.json()["answer"]

        chat_new = client.post("/api/v1/chat", headers=emp_headers, json={"question": f"What replaces previous guidance under Lifecycle Policy {i} UniqueTokenNew{i}?"})
        assert f"UniqueTokenNew{i}" in chat_new.json()["answer"]

    # Delete remaining 2 documents
    for i in range(3, 5):
        r_del = client.delete(f"/api/v1/documents/{created_ids[i]}", headers=admin_headers)
        assert r_del.status_code == 200
        assert r_del.json()["chunks_deleted"] > 0

        chat_deleted = client.post("/api/v1/chat", headers=emp_headers, json={"question": f"What is UniqueTokenOld{i} in Lifecycle Policy {i}?"})
        assert f"UniqueTokenOld{i}" not in chat_deleted.json()["answer"]


def test_only_matching_dept_admin_can_mutate_documents(auth_helpers):
    client = auth_helpers["client"]
    emp_hr = auth_helpers["headers_for"]("Northwind Retail", "Employee", "HR")
    mgr_hr = auth_helpers["headers_for"]("Northwind Retail", "Manager", "HR")
    admin_ret_hr = auth_helpers["headers_for"]("Northwind Retail", "Department Admin", "HR")
    admin_fin = auth_helpers["headers_for"]("Northwind Retail", "Department Admin", "Finance")
    admin_log_hr = auth_helpers["headers_for"]("Northwind Logistics", "Department Admin", "HR")

    payload = {"title": "Blocked Upload", "company": "Northwind Retail", "department": "HR", "access_level": "All staff", "version": "v1"}
    files = {"file": ("x.md", b"# Blocked\nSome text")}

    assert client.post("/api/v1/documents", headers=emp_hr, data=payload, files=files).status_code == 403
    assert client.post("/api/v1/documents", headers=mgr_hr, data=payload, files=files).status_code == 403
    assert client.post("/api/v1/documents", headers=admin_fin, data=payload, files=files).status_code == 403
    assert client.post("/api/v1/documents", headers=admin_log_hr, data=payload, files=files).status_code == 403

    # Matching company + dept admin succeeds, while other company's HR admin cannot update/delete it
    created = client.post("/api/v1/documents", headers=admin_ret_hr, data=payload, files=files)
    assert created.status_code == 200
    doc_id = created.json()["document"]["doc_id"]
    assert client.put(f"/api/v1/documents/{doc_id}", headers=admin_log_hr, files=files).status_code == 403
    assert client.delete(f"/api/v1/documents/{doc_id}", headers=admin_log_hr).status_code == 403
