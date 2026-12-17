"""Document ingestion pipeline (R2): PDF, DOCX, Markdown, and HTML parsing (including tables), section-aware chunking, deduplication, update, and delete."""

from __future__ import annotations

import hashlib
import io
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pdfplumber
from bs4 import BeautifulSoup
from docx import Document as DocxDocument
from pypdf import PdfReader

from api.config import Settings, now_ist_iso, to_ist_iso
from api.services.database import Database
from api.services.vector_store import VectorStore


@dataclass
class ParsedSection:
    heading: str
    text: str


def compute_content_hash(raw_bytes: bytes) -> str:
    """Compute SHA-256 hex digest of raw document bytes."""
    return hashlib.sha256(raw_bytes).hexdigest()


def _format_table_rows(rows: list[list[str | None]]) -> str:
    """Format extracted table rows as readable pipe-delimited Markdown table."""
    cleaned = [
        [re.sub(r"\s+", " ", (cell or "")).strip() for cell in row]
        for row in rows
        if row and any((c or "").strip() for c in row)
    ]
    if not cleaned:
        return ""
    col_count = max(len(r) for r in cleaned)
    normalized = [r + [""] * (col_count - len(r)) for r in cleaned]
    lines = ["| " + " | ".join(normalized[0]) + " |", "| " + " | ".join(["---"] * col_count) + " |"]
    for row in normalized[1:]:
        lines.append("| " + " | ".join(row) + " |")
    return "\n".join(lines)


def parse_markdown(raw_bytes: bytes) -> list[ParsedSection]:
    text = raw_bytes.decode("utf-8", errors="replace")
    sections: list[ParsedSection] = []
    current_heading = "Overview"
    buf: list[str] = []

    for line in text.splitlines():
        m = re.match(r"^(#{1,3})\s+(.*)$", line.strip())
        if m:
            if buf:
                body = "\n".join(buf).strip()
                if body:
                    sections.append(ParsedSection(heading=current_heading, text=body))
                buf = []
            current_heading = m.group(2).strip()
        else:
            buf.append(line)

    if buf:
        body = "\n".join(buf).strip()
        if body:
            sections.append(ParsedSection(heading=current_heading, text=body))
    return sections or [ParsedSection(heading="Overview", text=text.strip())]


def parse_html(raw_bytes: bytes) -> list[ParsedSection]:
    html = raw_bytes.decode("utf-8", errors="replace")
    soup = BeautifulSoup(html, "html.parser")
    sections: list[ParsedSection] = []
    current_heading = "Overview"
    buf: list[str] = []

    for tag in soup.find_all(["h1", "h2", "h3", "p", "li", "table"]):
        if tag.name in {"h1", "h2", "h3"}:
            if buf:
                body = "\n".join(buf).strip()
                if body:
                    sections.append(ParsedSection(heading=current_heading, text=body))
                buf = []
            current_heading = tag.get_text(" ", strip=True)
        elif tag.name == "table":
            rows = []
            for tr in tag.find_all("tr"):
                cells = [td.get_text(" ", strip=True) for td in tr.find_all(["th", "td"])]
                if cells:
                    rows.append(cells)
            tbl_md = _format_table_rows(rows)
            if tbl_md:
                buf.append(tbl_md)
        elif tag.name in {"p", "li"}:
            # Skip paragraphs nested inside tables to avoid duplication
            if tag.find_parent("table") is None:
                txt = tag.get_text(" ", strip=True)
                if txt:
                    buf.append(txt)

    # Also capture HTML comments (which may carry adversarial injection tests) safely inside body
    raw_text = soup.get_text(" ", strip=True)
    if not sections and not buf and raw_text:
        return [ParsedSection(heading="Overview", text=raw_text)]
    if buf:
        body = "\n".join(buf).strip()
        if body:
            sections.append(ParsedSection(heading=current_heading, text=body))
    return sections or [ParsedSection(heading="Overview", text=raw_text)]


def parse_docx(raw_bytes: bytes) -> list[ParsedSection]:
    doc = DocxDocument(io.BytesIO(raw_bytes))
    sections: list[ParsedSection] = []
    current_heading = "Overview"
    buf: list[str] = []

    # Iterate document body children in order so tables stay attached to their preceding heading
    from docx.oxml.table import CT_Tbl
    from docx.oxml.text.paragraph import CT_P
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    for child in doc.element.body.iterchildren():
        if isinstance(child, CT_P):
            p = Paragraph(child, doc)
            txt = p.text.strip()
            if not txt:
                continue
            style_name = (p.style.name or "").lower() if p.style else ""
            if "heading" in style_name:
                if buf:
                    sections.append(ParsedSection(heading=current_heading, text="\n".join(buf).strip()))
                    buf = []
                current_heading = txt
            else:
                buf.append(txt)
        elif isinstance(child, CT_Tbl):
            tbl = Table(child, doc)
            rows = [[cell.text.strip() for cell in row.cells] for row in tbl.rows]
            tbl_md = _format_table_rows(rows)
            if tbl_md:
                buf.append(tbl_md)

    if buf:
        sections.append(ParsedSection(heading=current_heading, text="\n".join(buf).strip()))
    return sections or [ParsedSection(heading="Overview", text="")]


def parse_pdf(raw_bytes: bytes) -> list[ParsedSection]:
    """Parse PDF text and structured tables using pdfplumber (with pypdf fallback)."""
    sections: list[ParsedSection] = []
    current_heading = "Overview"
    buf: list[str] = []

    try:
        with pdfplumber.open(io.BytesIO(raw_bytes)) as pdf:
            for page in pdf.pages:
                tables = page.extract_tables() or []
                text = page.extract_text() or ""
                for line in text.splitlines():
                    s = line.strip()
                    if not s:
                        continue
                    if re.match(r"^\d+\.\s+[A-Z]", s) and len(s) < 90:
                        if buf:
                            sections.append(ParsedSection(heading=current_heading, text="\n".join(buf).strip()))
                            buf = []
                        current_heading = s
                    else:
                        buf.append(s)
                for tbl in tables:
                    tbl_md = _format_table_rows(tbl)
                    if tbl_md:
                        buf.append(tbl_md)
    except Exception:
        reader = PdfReader(io.BytesIO(raw_bytes))
        full = "\n".join((p.extract_text() or "") for p in reader.pages).strip()
        return [ParsedSection(heading="Overview", text=full)]

    if buf:
        sections.append(ParsedSection(heading=current_heading, text="\n".join(buf).strip()))
    return sections or [ParsedSection(heading="Overview", text="")]


def parse_document(fmt: str, raw_bytes: bytes) -> list[ParsedSection]:
    """Dispatch document bytes to format-specific parser."""
    norm = fmt.strip().lower()
    if norm in {"md", "markdown"}:
        return parse_markdown(raw_bytes)
    if norm in {"html", "htm"}:
        return parse_html(raw_bytes)
    if norm == "docx":
        return parse_docx(raw_bytes)
    if norm == "pdf":
        return parse_pdf(raw_bytes)
    raise ValueError(f"Unsupported document format: {fmt}")


def chunk_sections(
    *,
    sections: list[ParsedSection],
    doc_meta: dict[str, Any],
    content_hash: str,
    mode: str = "improved",
) -> list[dict[str, Any]]:
    """Build Section 5.4 metadata-enriched chunks from parsed sections."""
    chunks: list[dict[str, Any]] = []
    pos = 0

    if mode == "baseline":
        full_text = "\n".join(f"{s.heading}\n{s.text}" for s in sections).strip()
        step = 350
        for start in range(0, max(1, len(full_text)), step):
            piece = full_text[start:start + step].strip()
            if not piece:
                continue
            chunk_id = f"{doc_meta['doc_id']}::{doc_meta['version']}::p{pos}"
            chunks.append({
                "chunk_id": chunk_id,
                "doc_id": doc_meta["doc_id"],
                "company": doc_meta["company"],
                "department": doc_meta["department"],
                "access_level": doc_meta["access_level"],
                "title": doc_meta["title"],
                "section": sections[0].heading if sections else "Overview",
                "version": doc_meta["version"],
                "effective_from": doc_meta["effective_from"],
                "superseded_on": doc_meta.get("superseded_on"),
                "format": doc_meta["format"],
                "position": pos,
                "content_hash": content_hash,
                "text": piece,
            })
            pos += 1
        return chunks

    # Improved mode: section-aware, preserves tables intact, prepends document/section context
    max_len = 750
    overlap = 100
    for sec in sections:
        body = sec.text.strip()
        if not body:
            continue
        header = f"[Document: {doc_meta['title']} | Section: {sec.heading} | Version: {doc_meta['version']}]"
        # Keep sections with tables intact in a single chunk up to 1600 chars
        if "|" in body or len(body) <= max_len:
            pieces = [body[:1600]]
        else:
            pieces = []
            start = 0
            while start < len(body):
                pieces.append(body[start:start + max_len].strip())
                if start + max_len >= len(body):
                    break
                start += max_len - overlap

        for piece in pieces:
            if not piece:
                continue
            chunk_id = f"{doc_meta['doc_id']}::{doc_meta['version']}::p{pos}"
            chunks.append({
                "chunk_id": chunk_id,
                "doc_id": doc_meta["doc_id"],
                "company": doc_meta["company"],
                "department": doc_meta["department"],
                "access_level": doc_meta["access_level"],
                "title": doc_meta["title"],
                "section": sec.heading,
                "version": doc_meta["version"],
                "effective_from": doc_meta["effective_from"],
                "superseded_on": doc_meta.get("superseded_on"),
                "format": doc_meta["format"],
                "position": pos,
                "content_hash": content_hash,
                "text": f"{header}\n{piece}",
            })
            pos += 1

    return chunks


class IngestionService:
    """Coordinates document parsing, deduplication, versioning replacement, and deletion."""

    def __init__(self, settings: Settings, db: Database, vector_store: VectorStore) -> None:
        self.settings = settings
        self.db = db
        self.vector_store = vector_store

    def ingest_document(
        self,
        *,
        doc_id: str,
        company: str,
        department: str,
        title: str,
        version: str,
        effective_from: str,
        superseded_on: str | None,
        access_level: str,
        fmt: str,
        raw_bytes: bytes,
        file_path: str,
        uploaded_by: str,
        uploaded_at: str | None = None,
        chunk_mode: str | None = None,
    ) -> dict[str, Any]:
        """Ingest or update a document. Skips embedding if content_hash and metadata are unchanged."""
        content_hash = compute_content_hash(raw_bytes)
        eff_iso = to_ist_iso(effective_from) or now_ist_iso()
        sup_iso = to_ist_iso(superseded_on) if superseded_on else None
        up_iso = to_ist_iso(uploaded_at) if uploaded_at else now_ist_iso()

        existing = self.db.get_document(doc_id)
        if existing:
            # Skip embedding if re-ingesting exact same unchanged document
            same_hash = existing["content_hash"] == content_hash
            same_meta = (
                existing["version"] == version
                and existing["access_level"] == access_level
                and existing["effective_from"] == eff_iso
                and existing.get("superseded_on") == sup_iso
                and existing["chunk_count"] > 0
            )
            if same_hash and same_meta:
                return {
                    "document": existing,
                    "chunks_indexed": 0,
                    "skipped_unchanged": True,
                }
            # If the existing active record is newer/active and this call is replaying an older superseded record, skip
            if sup_iso is not None and existing.get("superseded_on") is None and existing["version"] != version:
                return {
                    "document": existing,
                    "chunks_indexed": 0,
                    "skipped_unchanged": True,
                }

        # Delete any previous chunks for this doc_id before indexing the new version
        self.vector_store.delete_document_chunks(doc_id)

        sections = parse_document(fmt, raw_bytes)
        doc_meta = {
            "doc_id": doc_id,
            "company": company,
            "department": department,
            "title": title,
            "version": version,
            "effective_from": eff_iso,
            "superseded_on": sup_iso,
            "access_level": access_level,
            "format": fmt,
            "file_path": file_path,
            "uploaded_by": uploaded_by,
            "uploaded_at": up_iso,
            "content_hash": content_hash,
        }

        mode = chunk_mode or self.settings.retrieval_mode
        chunks = chunk_sections(sections=sections, doc_meta=doc_meta, content_hash=content_hash, mode=mode)
        indexed = self.vector_store.upsert_chunks(chunks)

        doc_meta["chunk_count"] = indexed
        self.db.upsert_document(doc_meta)
        stored = self.db.get_document(doc_id) or doc_meta
        return {
            "document": stored,
            "chunks_indexed": indexed,
            "skipped_unchanged": False,
        }

    def delete_document(self, doc_id: str) -> int:
        """Delete all chunks for doc_id from vector store and mark document deleted."""
        deleted_chunks = self.vector_store.delete_document_chunks(doc_id)
        self.db.mark_document_deleted(doc_id)
        return deleted_chunks

    def ingest_manifest(self, data_dir: Path, chunk_mode: str | None = None, force: bool = False) -> dict[str, int]:
        """Ingest all documents listed in data/documents_manifest.json chronologically."""
        manifest_path = data_dir / "documents_manifest.json"
        if not manifest_path.exists():
            return {"processed": 0, "indexed_docs": 0, "skipped_docs": 0, "total_chunks": 0}

        if force:
            # Clear collection if switching baseline <-> improved chunking mode in evaluation
            try:
                self.vector_store.client.delete_collection(self.vector_store.collection)
            except Exception:
                pass
            self.vector_store.ensure_collection()
            with self.db._conn() as conn:
                conn.execute("DELETE FROM documents")

        manifest = json_load(manifest_path)
        # Process superseded v1 records before active v2 records so update replacement is exercised naturally
        ordered = sorted(manifest, key=lambda d: (0 if d.get("superseded_on") else 1, d["doc_id"], d["version"]))
        indexed_docs = 0
        skipped_docs = 0
        total_chunks = 0

        for item in ordered:
            fp = data_dir / item["file_path"]
            if not fp.exists():
                continue
            res = self.ingest_document(
                doc_id=item["doc_id"],
                company=item["company"],
                department=item["department"],
                title=item["title"],
                version=item["version"],
                effective_from=item["effective_from"],
                superseded_on=item.get("superseded_on"),
                access_level=item["access_level"],
                fmt=item["format"],
                raw_bytes=fp.read_bytes(),
                file_path=item["file_path"],
                uploaded_by=item["uploaded_by"],
                uploaded_at=item.get("uploaded_at"),
                chunk_mode=chunk_mode,
            )
            if res["skipped_unchanged"]:
                skipped_docs += 1
            else:
                indexed_docs += 1
                total_chunks += res["chunks_indexed"]

        return {
            "processed": len(ordered),
            "indexed_docs": indexed_docs,
            "skipped_docs": skipped_docs,
            "total_chunks": total_chunks,
        }


def json_load(path: Path) -> Any:
    import json
    return json.loads(path.read_text(encoding="utf-8"))
