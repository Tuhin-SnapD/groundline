"""Document ingestion, versioning, permissions, deletion, and reindexing orchestration."""

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol
from uuid import UUID, uuid4

from pydantic import BaseModel
from sqlalchemy import func, select, text

from groundline_core import (
    AuditEventCreate,
    AuditLoggerPort,
    AuthContext,
    IdempotencyConflictError,
    JobEnvelope,
    JobQueuePort,
    ObjectStoragePort,
    Permission,
    RBACAuthorizer,
    ResourceNotFoundError,
    Settings,
    UnitOfWorkPort,
    ValidationError,
    VectorStorePort,
    get_logger,
)
from groundline_ingestion.models import (
    DocumentModel,
    DocumentSourceModel,
    DocumentVersionModel,
    IdempotencyKeyModel,
    IngestionJobModel,
    OutboxEventModel,
)
from groundline_ingestion.validation import (
    build_object_storage_key,
    validate_upload_metadata,
    validate_upload_payload,
)

INGEST_STREAM = "groundline:ingest"
REINDEX_STREAM = "groundline:reindex"
_LOGGER = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class CollectionIndexSnapshot:
    """Collection binding snapshot returned by CollectionLookupPort."""

    collection_id: UUID
    active_index_config_id: UUID
    vector_namespace: str


class CollectionLookupPort(Protocol):
    """Port to verify collection existence & active IndexConfiguration under RLS."""

    async def get_collection_snapshot(
        self,
        ctx: AuthContext,
        collection_id: UUID,
    ) -> CollectionIndexSnapshot | None:
        """Return active IndexConfiguration binding or None if missing in tenant."""
        ...


@dataclass(frozen=True, slots=True)
class IngestDocumentCommand:
    """Command payload accepted by IngestionService.ingest_document."""

    collection_id: UUID
    filename: str | None
    content_type: str | None
    data: bytes
    upload_metadata: dict[str, Any]
    source_key: str | None = None
    title: str | None = None
    visibility: str = "tenant"
    inherit_collection_acl: bool = True
    acl_principals: list[str] | None = None
    idempotency_key: str | None = None


class IngestionAcceptedResult(BaseModel):
    """Response payload for `POST /api/v1/collections/{id}/documents` (`202 Accepted`)."""

    document_id: UUID
    version_id: UUID
    version_number: int
    sha256: str
    job_id: UUID
    status: str
    status_url: str


class IngestionJobView(BaseModel):
    """Status view for `GET /api/v1/ingestion-jobs/{job_id}`."""

    id: UUID
    tenant_id: UUID
    document_version_id: UUID
    index_config_id: UUID | None
    job_type: str
    status: str
    attempt_count: int
    error_code: str | None
    error_detail: str | None
    created_at: datetime
    updated_at: datetime


class DocumentVersionView(BaseModel):
    """Version snapshot returned by `GET /api/v1/documents/{id}/versions`."""

    id: UUID
    document_id: UUID
    version_number: int
    sha256: str
    mime_type: str
    original_filename: str
    byte_size: int
    status: str
    error_code: str | None
    created_at: datetime


class DocumentView(BaseModel):
    """Document metadata & ACL state returned by document inspection endpoints."""

    id: UUID
    tenant_id: UUID
    collection_id: UUID
    current_version_id: UUID | None
    title: str
    visibility: str
    inherit_collection_acl: bool
    acl_principals: list[str]
    acl_version: int
    user_metadata: dict[str, Any]
    lifecycle_status: str
    created_at: datetime
    updated_at: datetime


class ReindexAcceptedResult(BaseModel):
    """Summary returned when triggering a collection reindex."""

    collection_id: UUID
    target_index_config_id: UUID
    jobs_enqueued: int
    job_ids: list[UUID]


class IngestionService:
    """Manages upload validation, S3 persistence, outbox dispatch, permissions, & deletion."""

    def __init__(
        self,
        *,
        uow: UnitOfWorkPort,
        rbac: RBACAuthorizer,
        audit_logger: AuditLoggerPort,
        object_storage: ObjectStoragePort,
        job_queue: JobQueuePort,
        vector_store: VectorStorePort,
        collection_lookup: CollectionLookupPort,
        settings: Settings,
    ) -> None:
        self._uow = uow
        self._rbac = rbac
        self._audit = audit_logger
        self._storage = object_storage
        self._queue = job_queue
        self._vectors = vector_store
        self._collections = collection_lookup
        self._settings = settings

    async def ingest_document(
        self,
        ctx: AuthContext,
        cmd: IngestDocumentCommand,
    ) -> tuple[IngestionAcceptedResult, bool]:
        """Validate upload, write S3 + Postgres + outbox, and return `(result, replayed)`."""
        self._rbac.authorize(ctx, Permission.DOCUMENTS_WRITE, collection_id=cmd.collection_id)

        if cmd.visibility not in {"tenant", "restricted"}:
            raise ValidationError("visibility must be 'tenant' or 'restricted'.")

        safe_name, canonical_mime = validate_upload_payload(
            filename=cmd.filename,
            declared_content_type=cmd.content_type,
            data=cmd.data,
            max_upload_bytes=self._settings.max_upload_bytes,
        )
        clean_meta = validate_upload_metadata(cmd.upload_metadata)
        file_sha256 = hashlib.sha256(cmd.data).hexdigest()

        req_fingerprint_payload = json.dumps(
            {
                "collection_id": str(cmd.collection_id),
                "sha256": file_sha256,
                "source_key": cmd.source_key,
                "metadata": clean_meta,
                "visibility": cmd.visibility,
                "inherit_collection_acl": cmd.inherit_collection_acl,
                "acl_principals": sorted(cmd.acl_principals or []),
            },
            sort_keys=True,
        )
        req_sha256 = hashlib.sha256(req_fingerprint_payload.encode("utf-8")).hexdigest()
        endpoint_key = f"POST:/api/v1/collections/{cmd.collection_id}/documents"

        col_snapshot = await self._collections.get_collection_snapshot(ctx, cmd.collection_id)
        if col_snapshot is None:
            raise ResourceNotFoundError("Collection not found.")

        # Check idempotency key + deduplication state cleanly before writing to S3
        async with self._uow.session(ctx) as session:
            if cmd.idempotency_key:
                existing_idem = (
                    await session.execute(
                        select(IdempotencyKeyModel).where(
                            IdempotencyKeyModel.endpoint == endpoint_key,
                            IdempotencyKeyModel.idempotency_key == cmd.idempotency_key,
                            IdempotencyKeyModel.expires_at > datetime.now(UTC),
                        )
                    )
                ).scalar_one_or_none()
                if existing_idem is not None:
                    if existing_idem.request_sha256 != req_sha256:
                        raise IdempotencyConflictError(
                            "Idempotency-Key reused with different request payload."
                        )
                    return IngestionAcceptedResult.model_validate(existing_idem.response_body), True

            existing_doc: DocumentModel | None = None
            source_id: UUID | None = None

            if cmd.source_key:
                source_row = (
                    await session.execute(
                        select(DocumentSourceModel).where(
                            DocumentSourceModel.collection_id == cmd.collection_id,
                            DocumentSourceModel.external_source_key == cmd.source_key,
                        )
                    )
                ).scalar_one_or_none()
                if source_row is not None:
                    source_id = source_row.id
                    existing_doc = (
                        await session.execute(
                            select(DocumentModel).where(
                                DocumentModel.document_source_id == source_row.id,
                                DocumentModel.lifecycle_status == "active",
                            )
                        )
                    ).scalar_one_or_none()

            # Check duplicate upload by exact SHA-256 within same document or collection
            dup_stmt = (
                select(DocumentVersionModel, DocumentModel)
                .join(DocumentModel, DocumentModel.id == DocumentVersionModel.document_id)
                .where(
                    DocumentModel.collection_id == cmd.collection_id,
                    DocumentModel.lifecycle_status == "active",
                    DocumentVersionModel.sha256 == file_sha256,
                    DocumentVersionModel.status.in_(["pending", "processing", "indexed"]),
                )
            )
            if existing_doc is not None:
                dup_stmt = dup_stmt.where(DocumentVersionModel.document_id == existing_doc.id)

            dup_pair = (await session.execute(dup_stmt.limit(1))).first()
            if dup_pair is not None:
                dup_ver, _dup_doc = dup_pair
                latest_job = (
                    await session.execute(
                        select(IngestionJobModel)
                        .where(IngestionJobModel.document_version_id == dup_ver.id)
                        .order_by(IngestionJobModel.created_at.desc())
                        .limit(1)
                    )
                ).scalar_one_or_none()
                dup_job_id = latest_job.id if latest_job is not None else uuid4()
                res = IngestionAcceptedResult(
                    document_id=dup_ver.document_id,
                    version_id=dup_ver.id,
                    version_number=dup_ver.version_number,
                    sha256=dup_ver.sha256,
                    job_id=dup_job_id,
                    status="deduplicated",
                    status_url=f"/api/v1/ingestion-jobs/{dup_job_id}",
                )
                return res, False

        document_id = existing_doc.id if existing_doc is not None else uuid4()
        version_id = uuid4()
        job_id = uuid4()
        s3_key = build_object_storage_key(
            tenant_id=ctx.tenant_id,
            collection_id=cmd.collection_id,
            document_id=document_id,
            version_id=version_id,
            sha256=file_sha256,
        )

        # Stream bytes to S3 prior to DB commit (`RAG-COMP-001` §3 failure rule)
        await self._storage.put_object(s3_key, cmd.data, content_type=canonical_mime)

        envelope = JobEnvelope(
            job_id=job_id,
            tenant_id=ctx.tenant_id,
            job_type="ingest",
            document_id=document_id,
            document_version_id=version_id,
            index_config_id=col_snapshot.active_index_config_id,
        )
        outbox_id = uuid4()

        try:
            async with self._uow.session(ctx) as session:
                if cmd.source_key and source_id is None:
                    src = DocumentSourceModel(
                        id=uuid4(),
                        tenant_id=ctx.tenant_id,
                        collection_id=cmd.collection_id,
                        source_type="api_upload",
                        external_source_key=cmd.source_key,
                    )
                    session.add(src)
                    await session.flush()
                    source_id = src.id

                if existing_doc is None:
                    doc = DocumentModel(
                        id=document_id,
                        tenant_id=ctx.tenant_id,
                        collection_id=cmd.collection_id,
                        document_source_id=source_id,
                        title=(cmd.title or safe_name).strip(),
                        visibility=cmd.visibility,
                        inherit_collection_acl=cmd.inherit_collection_acl,
                        acl_principals=list(cmd.acl_principals or []),
                        acl_version=1,
                        user_metadata=clean_meta,
                        lifecycle_status="active",
                    )
                    session.add(doc)
                    await session.flush()
                    next_version_num = 1
                else:
                    max_ver = (
                        await session.execute(
                            select(func.coalesce(func.max(DocumentVersionModel.version_number), 0))
                            .where(DocumentVersionModel.document_id == document_id)
                        )
                    ).scalar_one()
                    next_version_num = int(max_ver) + 1
                    merged_user_meta = dict(existing_doc.user_metadata)
                    merged_user_meta.update(clean_meta)
                    existing_doc.user_metadata = merged_user_meta
                    existing_doc.updated_at = datetime.now(UTC)

                ver = DocumentVersionModel(
                    id=version_id,
                    tenant_id=ctx.tenant_id,
                    document_id=document_id,
                    version_number=next_version_num,
                    sha256=file_sha256,
                    mime_type=canonical_mime,
                    original_filename=safe_name,
                    byte_size=len(cmd.data),
                    object_storage_key=s3_key,
                    upload_metadata=clean_meta,
                    status="pending",
                )
                session.add(ver)
                await session.flush()

                job = IngestionJobModel(
                    id=job_id,
                    tenant_id=ctx.tenant_id,
                    document_version_id=version_id,
                    index_config_id=col_snapshot.active_index_config_id,
                    job_type="ingest",
                    idempotency_key=cmd.idempotency_key,
                    status="queued",
                )
                session.add(job)

                outbox_payload = {
                    "job_id": str(envelope.job_id),
                    "tenant_id": str(envelope.tenant_id),
                    "job_type": envelope.job_type,
                    "document_id": str(envelope.document_id),
                    "document_version_id": str(envelope.document_version_id),
                    "index_config_id": str(envelope.index_config_id),
                }
                session.add(
                    OutboxEventModel(
                        id=outbox_id,
                        tenant_id=ctx.tenant_id,
                        stream_name=INGEST_STREAM,
                        payload=outbox_payload,
                    )
                )

                result = IngestionAcceptedResult(
                    document_id=document_id,
                    version_id=version_id,
                    version_number=next_version_num,
                    sha256=file_sha256,
                    job_id=job_id,
                    status="queued",
                    status_url=f"/api/v1/ingestion-jobs/{job_id}",
                )

                if cmd.idempotency_key:
                    session.add(
                        IdempotencyKeyModel(
                            id=uuid4(),
                            tenant_id=ctx.tenant_id,
                            endpoint=endpoint_key,
                            idempotency_key=cmd.idempotency_key,
                            request_sha256=req_sha256,
                            response_status=202,
                            response_body=result.model_dump(mode="json"),
                            expires_at=datetime.now(UTC) + timedelta(hours=24),
                        )
                    )

                await self._audit.record(
                    session,
                    ctx,
                    AuditEventCreate(
                        action="document.ingested",
                        resource_type="document",
                        resource_id=str(document_id),
                        outcome="success",
                        details={
                            "version_id": str(version_id),
                            "version_number": next_version_num,
                            "mime_type": canonical_mime,
                            "byte_size": len(cmd.data),
                        },
                    ),
                )
        except Exception:
            # Compensating cleanup so failed DB commit leaves zero orphaned S3 objects
            try:
                await self._storage.delete_object(s3_key)
            except Exception as cleanup_exc:
                _LOGGER.warning("s3_compensating_delete_failed", error=type(cleanup_exc).__name__)
            raise

        # Fast-path Redis dispatch; on Redis outage, OutboxRelay recovers safely from outbox_events
        try:
            await self._queue.enqueue(INGEST_STREAM, envelope)
            async with self._uow.session(ctx) as session:
                outbox_row = (
                    await session.execute(
                        select(OutboxEventModel).where(OutboxEventModel.id == outbox_id)
                    )
                ).scalar_one_or_none()
                if outbox_row is not None:
                    outbox_row.dispatched_at = datetime.now(UTC)
        except Exception as exc:
            _LOGGER.warning(
                "redis_fast_dispatch_deferred_to_outbox",
                job_id=str(job_id),
                error=type(exc).__name__,
            )

        return result, False

    async def get_job_status(self, ctx: AuthContext, job_id: UUID) -> IngestionJobView:
        """Fetch IngestionJob status under PostgreSQL RLS."""
        self._rbac.authorize(ctx, Permission.DOCUMENTS_READ)
        async with self._uow.session(ctx) as session:
            job = (
                await session.execute(
                    select(IngestionJobModel).where(IngestionJobModel.id == job_id)
                )
            ).scalar_one_or_none()
        if job is None:
            raise ResourceNotFoundError("Ingestion job not found.")
        return IngestionJobView(
            id=job.id,
            tenant_id=job.tenant_id,
            document_version_id=job.document_version_id,
            index_config_id=job.index_config_id,
            job_type=job.job_type,
            status=job.status,
            attempt_count=job.attempt_count,
            error_code=job.error_code,
            error_detail=job.error_detail,
            created_at=job.created_at,
            updated_at=job.updated_at,
        )

    async def get_document(self, ctx: AuthContext, document_id: UUID) -> DocumentView:
        """Fetch Document metadata under PostgreSQL RLS."""
        self._rbac.authorize(ctx, Permission.DOCUMENTS_READ)
        async with self._uow.session(ctx) as session:
            doc = (
                await session.execute(select(DocumentModel).where(DocumentModel.id == document_id))
            ).scalar_one_or_none()
        if doc is None:
            raise ResourceNotFoundError("Document not found.")
        self._rbac.authorize(ctx, Permission.DOCUMENTS_READ, collection_id=doc.collection_id)
        return self._to_doc_view(doc)

    async def list_collection_documents(
        self,
        ctx: AuthContext,
        collection_id: UUID,
        *,
        limit: int = 20,
    ) -> list[DocumentView]:
        """List active/deleting documents in a collection."""
        self._rbac.authorize(ctx, Permission.DOCUMENTS_READ, collection_id=collection_id)
        async with self._uow.session(ctx) as session:
            rows = (
                await session.execute(
                    select(DocumentModel)
                    .where(
                        DocumentModel.collection_id == collection_id,
                        DocumentModel.lifecycle_status != "deleted",
                    )
                    .order_by(DocumentModel.created_at.desc(), DocumentModel.id.desc())
                    .limit(limit)
                )
            ).scalars().all()
        return [self._to_doc_view(row) for row in rows]

    async def list_document_versions(
        self, ctx: AuthContext, document_id: UUID
    ) -> list[DocumentVersionView]:
        """List immutable DocumentVersions for a document."""
        self._rbac.authorize(ctx, Permission.DOCUMENTS_READ)
        async with self._uow.session(ctx) as session:
            doc = (
                await session.execute(select(DocumentModel).where(DocumentModel.id == document_id))
            ).scalar_one_or_none()
            if doc is None:
                raise ResourceNotFoundError("Document not found.")
            rows = (
                await session.execute(
                    select(DocumentVersionModel)
                    .where(DocumentVersionModel.document_id == document_id)
                    .order_by(DocumentVersionModel.version_number.desc())
                )
            ).scalars().all()
        return [
            DocumentVersionView(
                id=v.id,
                document_id=v.document_id,
                version_number=v.version_number,
                sha256=v.sha256,
                mime_type=v.mime_type,
                original_filename=v.original_filename,
                byte_size=v.byte_size,
                status=v.status,
                error_code=v.error_code,
                created_at=v.created_at,
            )
            for v in rows
        ]

    async def update_permissions(
        self,
        ctx: AuthContext,
        *,
        document_id: UUID,
        visibility: str,
        inherit_collection_acl: bool,
        acl_principals: list[str],
    ) -> DocumentView:
        """Update document-level ACL fields, bump `acl_version`, and sync Qdrant."""
        self._rbac.authorize(ctx, Permission.DOCUMENTS_ADMIN)
        if visibility not in {"tenant", "restricted"}:
            raise ValidationError("visibility must be 'tenant' or 'restricted'.")

        col_snapshot: CollectionIndexSnapshot | None = None
        col_acl_tuple: tuple[str, list[str]] = ("tenant", [])
        async with self._uow.session(ctx) as session:
            doc = (
                await session.execute(select(DocumentModel).where(DocumentModel.id == document_id))
            ).scalar_one_or_none()
            if doc is None or doc.lifecycle_status != "active":
                raise ResourceNotFoundError("Document not found.")
            self._rbac.authorize(ctx, Permission.DOCUMENTS_ADMIN, collection_id=doc.collection_id)

            doc.visibility = visibility
            doc.inherit_collection_acl = inherit_collection_acl
            doc.acl_principals = sorted(set(acl_principals))
            doc.acl_version += 1
            doc.updated_at = datetime.now(UTC)

            col_row = (
                await session.execute(
                    text(
                        "SELECT visibility, acl_principals FROM collections WHERE id = :cid"
                    ),
                    {"cid": str(doc.collection_id)},
                )
            ).mappings().first()
            if col_row is not None:
                col_acl_tuple = (
                    str(col_row["visibility"]),
                    list(col_row["acl_principals"] or []),
                )

            await self._audit.record(
                session,
                ctx,
                AuditEventCreate(
                    action="document.permissions_updated",
                    resource_type="document",
                    resource_id=str(doc.id),
                    outcome="success",
                    details={
                        "visibility": doc.visibility,
                        "inherit_collection_acl": doc.inherit_collection_acl,
                        "acl_version": doc.acl_version,
                    },
                ),
            )
            view = self._to_doc_view(doc)

        col_snapshot = await self._collections.get_collection_snapshot(ctx, view.collection_id)
        if col_snapshot is not None:
            effective_vis = col_acl_tuple[0] if inherit_collection_acl else view.visibility
            effective_acl = col_acl_tuple[1] if inherit_collection_acl else view.acl_principals
            try:
                await self._vectors.sync_document_acl(
                    col_snapshot.vector_namespace,
                    tenant_id=ctx.tenant_id,
                    document_id=view.id,
                    collection_visibility=col_acl_tuple[0],
                    collection_acl_principals=col_acl_tuple[1],
                    visibility=effective_vis,
                    acl_principals=effective_acl,
                    acl_version=view.acl_version,
                )
            except Exception as exc:
                # Hydration already enforces updated Postgres acl_version immediately
                _LOGGER.warning("qdrant_acl_sync_deferred", error=type(exc).__name__)
        return view

    async def delete_document(self, ctx: AuthContext, document_id: UUID) -> dict[str, Any]:
        """Mark document `deleting`, hide in Qdrant immediately, and dispatch async purge."""
        self._rbac.authorize(ctx, Permission.DOCUMENTS_DELETE)

        purge_job_id = uuid4()
        target_version_id: UUID | None = None
        collection_id: UUID | None = None

        async with self._uow.session(ctx) as session:
            doc = (
                await session.execute(select(DocumentModel).where(DocumentModel.id == document_id))
            ).scalar_one_or_none()
            if doc is None or doc.lifecycle_status == "deleted":
                raise ResourceNotFoundError("Document not found.")
            self._rbac.authorize(ctx, Permission.DOCUMENTS_DELETE, collection_id=doc.collection_id)
            collection_id = doc.collection_id

            doc.lifecycle_status = "deleting"
            doc.deleted_at = datetime.now(UTC)
            doc.updated_at = datetime.now(UTC)

            versions = (
                await session.execute(
                    select(DocumentVersionModel).where(
                        DocumentVersionModel.document_id == doc.id
                    )
                )
            ).scalars().all()
            for v in versions:
                v.status = "deleting"
                if target_version_id is None:
                    target_version_id = v.id

            if target_version_id is not None:
                session.add(
                    IngestionJobModel(
                        id=purge_job_id,
                        tenant_id=ctx.tenant_id,
                        document_version_id=target_version_id,
                        index_config_id=None,
                        job_type="delete",
                        status="queued",
                    )
                )
                session.add(
                    OutboxEventModel(
                        id=uuid4(),
                        tenant_id=ctx.tenant_id,
                        stream_name=INGEST_STREAM,
                        payload={
                            "job_id": str(purge_job_id),
                            "tenant_id": str(ctx.tenant_id),
                            "job_type": "delete",
                            "document_id": str(doc.id),
                            "document_version_id": str(target_version_id),
                        },
                    )
                )

            await self._audit.record(
                session,
                ctx,
                AuditEventCreate(
                    action="document.deleted",
                    resource_type="document",
                    resource_id=str(doc.id),
                    outcome="success",
                    details={"purge_job_id": str(purge_job_id)},
                ),
            )

        assert collection_id is not None
        col_snapshot = await self._collections.get_collection_snapshot(ctx, collection_id)
        if col_snapshot is not None:
            try:
                await self._vectors.set_document_status(
                    col_snapshot.vector_namespace,
                    tenant_id=ctx.tenant_id,
                    document_id=document_id,
                    status="deleting",
                )
            except Exception as exc:
                _LOGGER.warning("qdrant_sync_hide_failed", error=type(exc).__name__)

        if target_version_id is not None:
            try:
                await self._queue.enqueue(
                    INGEST_STREAM,
                    JobEnvelope(
                        job_id=purge_job_id,
                        tenant_id=ctx.tenant_id,
                        job_type="delete",
                        document_id=document_id,
                        document_version_id=target_version_id,
                    ),
                )
            except Exception as exc:
                _LOGGER.warning("delete_dispatch_deferred_to_outbox", error=type(exc).__name__)

        return {
            "document_id": str(document_id),
            "lifecycle_status": "deleting",
            "purge_job_id": str(purge_job_id),
        }

    async def trigger_reindex(
        self,
        ctx: AuthContext,
        *,
        collection_id: UUID,
        target_index_config_id: UUID,
    ) -> ReindexAcceptedResult:
        """Queue async reindexing of all active documents in a collection to target index config."""
        self._rbac.authorize(ctx, Permission.INDEXES_WRITE, collection_id=collection_id)
        col = await self._collections.get_collection_snapshot(ctx, collection_id)
        if col is None:
            raise ResourceNotFoundError("Collection not found.")

        job_ids: list[UUID] = []
        envelopes: list[JobEnvelope] = []

        async with self._uow.session(ctx) as session:
            idx_exists = (
                await session.execute(
                    text("SELECT id FROM index_configurations WHERE id = :id"),
                    {"id": str(target_index_config_id)},
                )
            ).scalar_one_or_none()
            if idx_exists is None:
                raise ResourceNotFoundError("Target IndexConfiguration not found.")

            active_docs = (
                await session.execute(
                    select(DocumentModel).where(
                        DocumentModel.collection_id == collection_id,
                        DocumentModel.lifecycle_status == "active",
                        DocumentModel.current_version_id.is_not(None),
                    )
                )
            ).scalars().all()

            for doc in active_docs:
                assert doc.current_version_id is not None
                jid = uuid4()
                job_ids.append(jid)
                session.add(
                    IngestionJobModel(
                        id=jid,
                        tenant_id=ctx.tenant_id,
                        document_version_id=doc.current_version_id,
                        index_config_id=target_index_config_id,
                        job_type="reindex",
                        status="queued",
                    )
                )
                env = JobEnvelope(
                    job_id=jid,
                    tenant_id=ctx.tenant_id,
                    job_type="reindex",
                    document_id=doc.id,
                    document_version_id=doc.current_version_id,
                    index_config_id=target_index_config_id,
                )
                envelopes.append(env)
                session.add(
                    OutboxEventModel(
                        id=uuid4(),
                        tenant_id=ctx.tenant_id,
                        stream_name=REINDEX_STREAM,
                        payload={
                            "job_id": str(env.job_id),
                            "tenant_id": str(env.tenant_id),
                            "job_type": "reindex",
                            "document_id": str(env.document_id),
                            "document_version_id": str(env.document_version_id),
                            "index_config_id": str(target_index_config_id),
                        },
                    )
                )

            await self._audit.record(
                session,
                ctx,
                AuditEventCreate(
                    action="collection.reindex_triggered",
                    resource_type="collection",
                    resource_id=str(collection_id),
                    outcome="success",
                    details={
                        "target_index_config_id": str(target_index_config_id),
                        "jobs_enqueued": len(job_ids),
                    },
                ),
            )

        for env in envelopes:
            try:
                await self._queue.enqueue(REINDEX_STREAM, env)
            except Exception as exc:
                _LOGGER.warning("reindex_dispatch_deferred_to_outbox", error=type(exc).__name__)

        return ReindexAcceptedResult(
            collection_id=collection_id,
            target_index_config_id=target_index_config_id,
            jobs_enqueued=len(job_ids),
            job_ids=job_ids,
        )

    @staticmethod
    def _to_doc_view(doc: DocumentModel) -> DocumentView:
        return DocumentView(
            id=doc.id,
            tenant_id=doc.tenant_id,
            collection_id=doc.collection_id,
            current_version_id=doc.current_version_id,
            title=doc.title,
            visibility=doc.visibility,
            inherit_collection_acl=doc.inherit_collection_acl,
            acl_principals=list(doc.acl_principals or []),
            acl_version=doc.acl_version,
            user_metadata=dict(doc.user_metadata or {}),
            lifecycle_status=doc.lifecycle_status,
            created_at=doc.created_at,
            updated_at=doc.updated_at,
        )
