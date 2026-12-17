"""Document management service (R2/R8): enforces Department Admin company+department RBAC and audits every change."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

from fastapi import HTTPException, status

from api.config import Settings, now_ist_iso
from api.services.database import Database
from api.services.ingestion import IngestionService


class DocumentService:
    """Handles RBAC-validated document upload, update, delete, and listing."""

    ALLOWED_EXT = {".pdf": "PDF", ".docx": "DOCX", ".md": "Markdown", ".markdown": "Markdown", ".html": "HTML", ".htm": "HTML"}

    def __init__(self, settings: Settings, db: Database, ingestion: IngestionService) -> None:
        self.settings = settings
        self.db = db
        self.ingestion = ingestion

    def _require_dept_admin(self, user: dict[str, Any], company: str, department: str, request_id: str, action: str) -> None:
        if user["role"] != "Department Admin":
            self.db.append_audit(
                user_id=user["user_id"], role=user["role"], company=user["company"],
                action=f"{action}_DENIED", target=f"{company}/{department}", request_id=request_id,
                reason="Only Department Admin can modify documents.",
            )
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only a Department Admin can add, update, or delete documents.")
        if user["company"] != company or user["department"] != department:
            self.db.append_audit(
                user_id=user["user_id"], role=user["role"], company=user["company"],
                action=f"{action}_DENIED", target=f"{company}/{department}", request_id=request_id,
                reason="Cross-company or cross-department document mutation denied.",
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Department Admin can manage documents only for their own company and department.",
            )

    def list_documents(self, user: dict[str, Any]) -> list[dict[str, Any]]:
        if user["role"] == "Auditor":
            return self.db.list_documents(company=user["company"], department=None, role=None)
        return self.db.list_documents(company=user["company"], department=user["department"], role=user["role"])

    def upload_document(
        self,
        *,
        request_id: str,
        user: dict[str, Any],
        title: str,
        department: str,
        company: str | None = None,
        access_level: str,
        version: str,
        effective_from: str | None,
        filename: str,
        raw_bytes: bytes,
    ) -> dict[str, Any]:
        target_company = company or user["company"]
        self._require_dept_admin(user, target_company, department, request_id, "DOCUMENT_CREATE")
        fmt = self._validate_file(filename, raw_bytes)

        code = "NWR" if target_company == "Northwind Retail" else "NWL"
        doc_id = f"{code}-DOC-{uuid.uuid4().hex[:8].upper()}"
        rel_path = f"uploads/{code.lower()}/{department.lower()}/{doc_id}_{version}_{Path(filename).name}"
        target_path = self.settings.data_dir / rel_path
        target_path.parent.mkdir(parents=True, exist_ok=True)
        target_path.write_bytes(raw_bytes)

        res = self.ingestion.ingest_document(
            doc_id=doc_id,
            company=target_company,
            department=department,
            title=title,
            version=version,
            effective_from=effective_from or now_ist_iso(),
            superseded_on=None,
            access_level=access_level,
            fmt=fmt,
            raw_bytes=raw_bytes,
            file_path=rel_path,
            uploaded_by=user["user_id"],
        )
        self.db.append_audit(
            user_id=user["user_id"], role=user["role"], company=target_company,
            action="DOCUMENT_CREATED", target=doc_id, request_id=request_id,
            after={"title": title, "version": version, "access_level": access_level, "chunks": res["chunks_indexed"]},
        )
        return {
            "document": res["document"],
            "chunks_indexed": res["chunks_indexed"],
            "skipped_unchanged": res["skipped_unchanged"],
            "message": "Document uploaded and indexed." if not res["skipped_unchanged"] else "Document unchanged; embedding skipped.",
        }

    def update_document(
        self,
        *,
        request_id: str,
        user: dict[str, Any],
        doc_id: str,
        title: str | None,
        access_level: str | None,
        version: str | None,
        effective_from: str | None,
        filename: str,
        raw_bytes: bytes,
    ) -> dict[str, Any]:
        existing = self.db.get_document(doc_id)
        if not existing:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found.")

        self._require_dept_admin(user, existing["company"], existing["department"], request_id, "DOCUMENT_UPDATE")
        fmt = self._validate_file(filename, raw_bytes)

        new_version = version or self._bump_version(existing["version"])
        new_title = title or existing["title"]
        new_access = access_level or existing["access_level"]
        new_eff = effective_from or now_ist_iso()

        rel_path = f"uploads/{existing['company'].lower().replace(' ', '_')}/{existing['department'].lower()}/{doc_id}_{new_version}_{Path(filename).name}"
        target_path = self.settings.data_dir / rel_path
        target_path.parent.mkdir(parents=True, exist_ok=True)
        target_path.write_bytes(raw_bytes)

        res = self.ingestion.ingest_document(
            doc_id=doc_id,
            company=existing["company"],
            department=existing["department"],
            title=new_title,
            version=new_version,
            effective_from=new_eff,
            superseded_on=None,
            access_level=new_access,
            fmt=fmt,
            raw_bytes=raw_bytes,
            file_path=rel_path,
            uploaded_by=user["user_id"],
        )
        self.db.append_audit(
            user_id=user["user_id"], role=user["role"], company=existing["company"],
            action="DOCUMENT_UPDATED", target=doc_id, request_id=request_id,
            before={"version": existing["version"], "content_hash": existing["content_hash"]},
            after={"version": new_version, "content_hash": res["document"]["content_hash"], "chunks": res["chunks_indexed"]},
        )
        return {
            "document": res["document"],
            "chunks_indexed": res["chunks_indexed"],
            "skipped_unchanged": res["skipped_unchanged"],
            "message": "Document updated and stale chunks replaced." if not res["skipped_unchanged"] else "Document unchanged; skipped re-embedding.",
        }

    def delete_document(self, *, request_id: str, user: dict[str, Any], doc_id: str) -> dict[str, Any]:
        existing = self.db.get_document(doc_id)
        if not existing:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found.")
        self._require_dept_admin(user, existing["company"], existing["department"], request_id, "DOCUMENT_DELETE")

        deleted_chunks = self.ingestion.delete_document(doc_id)
        self.db.append_audit(
            user_id=user["user_id"], role=user["role"], company=existing["company"],
            action="DOCUMENT_DELETED", target=doc_id, request_id=request_id,
            before={"title": existing["title"], "version": existing["version"], "chunks": existing["chunk_count"]},
            after={"deleted": True, "chunks_deleted": deleted_chunks},
        )
        return {"doc_id": doc_id, "chunks_deleted": deleted_chunks, "message": "Document and all chunks deleted."}

    def _validate_file(self, filename: str, raw_bytes: bytes) -> str:
        if not raw_bytes:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Uploaded file cannot be empty.")
        if len(raw_bytes) > self.settings.max_upload_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail=f"File exceeds maximum size limit of {self.settings.max_upload_bytes} bytes.",
            )
        ext = Path(filename).suffix.lower()
        if ext not in self.ALLOWED_EXT:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Unsupported file extension '{ext}'. Allowed: PDF, DOCX, Markdown (.md), HTML (.html).",
            )
        return self.ALLOWED_EXT[ext]

    @staticmethod
    def _bump_version(ver: str) -> str:
        if ver.startswith("v") and ver[1:].isdigit():
            return f"v{int(ver[1:]) + 1}"
        return f"{ver}.1"
