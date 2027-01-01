"""Document ingestion, version history, permission update, and deletion endpoints."""

import json
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, Header, Query, Response, UploadFile, status
from pydantic import BaseModel, Field

from apps.api.dependencies import get_ingestion_service, require_permission
from groundline_core import AuthContext, Permission, ValidationError
from groundline_ingestion import (
    DocumentVersionView,
    DocumentView,
    IngestDocumentCommand,
    IngestionAcceptedResult,
    IngestionJobView,
    IngestionService,
)

router = APIRouter(tags=["documents"])


class DocumentListResponse(BaseModel):
    """Collection document listing response."""

    items: list[DocumentView]


class DocumentVersionListResponse(BaseModel):
    """Document version history response."""

    items: list[DocumentVersionView]


class DocumentPermissionsPatchRequest(BaseModel):
    """Payload for `PATCH /api/v1/documents/{document_id}/permissions`."""

    visibility: str = Field(pattern=r"^(tenant|restricted)$")
    inherit_collection_acl: bool
    acl_principals: list[str] = Field(default_factory=list)


def _parse_json_dict(raw: str | None, *, field_name: str) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
        if not isinstance(parsed, dict):
            raise ValueError("must be object")
        return parsed
    except ValueError as exc:
        raise ValidationError(f"Malformed JSON object in '{field_name}'.") from exc


def _parse_json_list(raw: str | None, *, field_name: str) -> list[str] | None:
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
        if not isinstance(parsed, list):
            raise ValueError("must be array")
        return [str(x) for x in parsed]
    except ValueError as exc:
        raise ValidationError(f"Malformed JSON array in '{field_name}'.") from exc


@router.post(
    "/collections/{collection_id}/documents",
    response_model=IngestionAcceptedResult,
    status_code=status.HTTP_202_ACCEPTED,
)
async def upload_document(
    collection_id: UUID,
    response: Response,
    file: Annotated[UploadFile, File(...)],
    ctx: Annotated[AuthContext, Depends(require_permission(Permission.DOCUMENTS_WRITE))],
    svc: Annotated[IngestionService, Depends(get_ingestion_service)],
    metadata: Annotated[str | None, Form()] = None,
    source_key: Annotated[str | None, Form()] = None,
    title: Annotated[str | None, Form()] = None,
    visibility: Annotated[str, Form()] = "tenant",
    inherit_collection_acl: Annotated[bool, Form()] = True,
    acl_principals: Annotated[str | None, Form()] = None,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> IngestionAcceptedResult:
    """Ingest a PDF, DOCX, TXT, MD, or HTML upload asynchronously (`202 Accepted`)."""
    raw_bytes = await file.read()
    cmd = IngestDocumentCommand(
        collection_id=collection_id,
        filename=file.filename,
        content_type=file.content_type,
        data=raw_bytes,
        upload_metadata=_parse_json_dict(metadata, field_name="metadata"),
        source_key=source_key,
        title=title,
        visibility=visibility,
        inherit_collection_acl=inherit_collection_acl,
        acl_principals=_parse_json_list(acl_principals, field_name="acl_principals"),
        idempotency_key=idempotency_key,
    )
    result, replayed = await svc.ingest_document(ctx, cmd)
    if replayed:
        response.headers["Idempotency-Replayed"] = "true"
    return result


@router.get("/ingestion-jobs/{job_id}", response_model=IngestionJobView)
async def get_ingestion_job(
    job_id: UUID,
    ctx: Annotated[AuthContext, Depends(require_permission(Permission.DOCUMENTS_READ))],
    svc: Annotated[IngestionService, Depends(get_ingestion_service)],
) -> IngestionJobView:
    """Poll asynchronous ingestion or reindex job state."""
    return await svc.get_job_status(ctx, job_id)


@router.get("/collections/{collection_id}/documents", response_model=DocumentListResponse)
async def list_collection_documents(
    collection_id: UUID,
    ctx: Annotated[AuthContext, Depends(require_permission(Permission.DOCUMENTS_READ))],
    svc: Annotated[IngestionService, Depends(get_ingestion_service)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> DocumentListResponse:
    """List documents inside a collection."""
    return DocumentListResponse(
        items=await svc.list_collection_documents(ctx, collection_id, limit=limit)
    )


@router.get("/documents/{document_id}", response_model=DocumentView)
async def get_document(
    document_id: UUID,
    ctx: Annotated[AuthContext, Depends(require_permission(Permission.DOCUMENTS_READ))],
    svc: Annotated[IngestionService, Depends(get_ingestion_service)],
) -> DocumentView:
    """Inspect document metadata, active version, and ACL configuration."""
    return await svc.get_document(ctx, document_id)


@router.get("/documents/{document_id}/versions", response_model=DocumentVersionListResponse)
async def list_document_versions(
    document_id: UUID,
    ctx: Annotated[AuthContext, Depends(require_permission(Permission.DOCUMENTS_READ))],
    svc: Annotated[IngestionService, Depends(get_ingestion_service)],
) -> DocumentVersionListResponse:
    """Inspect immutable DocumentVersion history."""
    return DocumentVersionListResponse(items=await svc.list_document_versions(ctx, document_id))


@router.patch("/documents/{document_id}/permissions", response_model=DocumentView)
async def update_document_permissions(
    document_id: UUID,
    payload: DocumentPermissionsPatchRequest,
    ctx: Annotated[AuthContext, Depends(require_permission(Permission.DOCUMENTS_ADMIN))],
    svc: Annotated[IngestionService, Depends(get_ingestion_service)],
) -> DocumentView:
    """Update document-level visibility, collection inheritance, and ACL principals."""
    return await svc.update_permissions(
        ctx,
        document_id=document_id,
        visibility=payload.visibility,
        inherit_collection_acl=payload.inherit_collection_acl,
        acl_principals=payload.acl_principals,
    )


@router.delete("/documents/{document_id}")
async def delete_document(
    document_id: UUID,
    ctx: Annotated[AuthContext, Depends(require_permission(Permission.DOCUMENTS_DELETE))],
    svc: Annotated[IngestionService, Depends(get_ingestion_service)],
) -> dict[str, Any]:
    """Delete a document (sync Qdrant/Postgres hide + async purge of content)."""
    return await svc.delete_document(ctx, document_id)
