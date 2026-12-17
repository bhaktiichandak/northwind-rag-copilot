"""Document management endpoints (R1, R2)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, File, Form, UploadFile

from api.dependencies import AppContainer, get_container, get_current_principal, get_request_id
from api.schemas import (
    AccessLevelType,
    CompanyType,
    DepartmentType,
    DocumentDeleteResponse,
    DocumentListResponse,
    DocumentMutationResponse,
    DocumentRecord,
)

router = APIRouter(prefix="/documents", tags=["Documents"])


@router.get("", response_model=DocumentListResponse, summary="List documents visible to caller")
def list_documents(
    request_id: str = Depends(get_request_id),
    principal: dict[str, Any] = Depends(get_current_principal),
    container: AppContainer = Depends(get_container),
) -> DocumentListResponse:
    docs = container.document_service.list_documents(principal)
    return DocumentListResponse(
        request_id=request_id,
        documents=[DocumentRecord(**d) for d in docs],
    )


@router.post("", response_model=DocumentMutationResponse, summary="Upload and index a new document (Department Admin only)")
async def upload_document(
    title: str = Form(..., min_length=3, max_length=200),
    department: DepartmentType = Form(...),
    company: CompanyType | None = Form(None),
    access_level: AccessLevelType = Form("Department"),
    version: str = Form("v1"),
    effective_from: str | None = Form(None),
    file: UploadFile = File(...),
    request_id: str = Depends(get_request_id),
    principal: dict[str, Any] = Depends(get_current_principal),
    container: AppContainer = Depends(get_container),
) -> DocumentMutationResponse:
    raw = await file.read()
    res = container.document_service.upload_document(
        request_id=request_id,
        user=principal,
        title=title,
        department=department,
        company=company,
        access_level=access_level,
        version=version,
        effective_from=effective_from,
        filename=file.filename or "upload.txt",
        raw_bytes=raw,
    )
    return DocumentMutationResponse(request_id=request_id, **res)


@router.put("/{doc_id}", response_model=DocumentMutationResponse, summary="Update a document and replace stale chunks")
async def update_document(
    doc_id: str,
    title: str | None = Form(None),
    access_level: AccessLevelType | None = Form(None),
    version: str | None = Form(None),
    effective_from: str | None = Form(None),
    file: UploadFile = File(...),
    request_id: str = Depends(get_request_id),
    principal: dict[str, Any] = Depends(get_current_principal),
    container: AppContainer = Depends(get_container),
) -> DocumentMutationResponse:
    raw = await file.read()
    res = container.document_service.update_document(
        request_id=request_id,
        user=principal,
        doc_id=doc_id,
        title=title,
        access_level=access_level,
        version=version,
        effective_from=effective_from,
        filename=file.filename or "upload.txt",
        raw_bytes=raw,
    )
    return DocumentMutationResponse(request_id=request_id, **res)


@router.delete("/{doc_id}", response_model=DocumentDeleteResponse, summary="Delete a document and all its vector chunks")
def delete_document(
    doc_id: str,
    request_id: str = Depends(get_request_id),
    principal: dict[str, Any] = Depends(get_current_principal),
    container: AppContainer = Depends(get_container),
) -> DocumentDeleteResponse:
    res = container.document_service.delete_document(request_id=request_id, user=principal, doc_id=doc_id)
    return DocumentDeleteResponse(request_id=request_id, **res)
