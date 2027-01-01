"""PostgreSQL worker persistence adapter, delete purge handler, and OutboxRelay."""

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from groundline_core import (
    AuditEventCreate,
    AuthContext,
    JobEnvelope,
    JobQueuePort,
    ModelSpec,
    ObjectStoragePort,
    PostgresAuditLogger,
    VectorStorePort,
    build_principals,
    tenant_transaction,
)
from groundline_processing import (
    ChunkDraft,
    ChunkingStrategy,
    ChunkModel,
    EmbeddingModel,
    ProcessingRunModel,
    ProcessingVersionContext,
)


class PostgresWorkerPersistence:
    """Implements ProcessingPersistencePort + delete purge & outbox relay under RLS."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory
        self._audit = PostgresAuditLogger()

    async def claim_job(self, *, tenant_id: UUID, job_id: UUID) -> bool:
        """CAS transition from `queued`/`retrying` to `running` inside tenant RLS transaction."""
        async with tenant_transaction(self._session_factory, tenant_id) as session:
            row = (
                await session.execute(
                    text(
                        """
                        UPDATE ingestion_jobs
                        SET status = 'running',
                            attempt_count = attempt_count + 1,
                            updated_at = now()
                        WHERE id = :job_id
                          AND status IN ('queued', 'retrying', 'running')
                        RETURNING id
                        """
                    ),
                    {"job_id": str(job_id)},
                )
            ).first()
            return row is not None

    async def load_version_context(
        self,
        *,
        tenant_id: UUID,
        document_version_id: UUID,
        index_config_id: UUID | None,
    ) -> ProcessingVersionContext | None:
        """Load version, document, collection ACL, and target IndexConfiguration under RLS."""
        async with tenant_transaction(self._session_factory, tenant_id) as session:
            row = (
                await session.execute(
                    text(
                        """
                        SELECT
                            dv.id AS version_id,
                            dv.mime_type,
                            dv.object_storage_key,
                            dv.upload_metadata,
                            d.id AS document_id,
                            d.collection_id,
                            d.visibility AS doc_visibility,
                            d.inherit_collection_acl,
                            d.acl_principals AS doc_acl_principals,
                            d.acl_version AS doc_acl_version,
                            d.lifecycle_status,
                            c.visibility AS col_visibility,
                            c.acl_principals AS col_acl_principals,
                            COALESCE(:override_idx, c.active_index_config_id) AS target_idx_id
                        FROM document_versions dv
                        JOIN documents d ON d.id = dv.document_id AND d.tenant_id = dv.tenant_id
                        JOIN collections c ON c.id = d.collection_id AND c.tenant_id = d.tenant_id
                        WHERE dv.id = :version_id
                        """
                    ),
                    {
                        "version_id": str(document_version_id),
                        "override_idx": str(index_config_id) if index_config_id else None,
                    },
                )
            ).mappings().first()

            if row is None or row["lifecycle_status"] != "active":
                return None

            idx_row = (
                await session.execute(
                    text(
                        """
                        SELECT
                            id,
                            chunking_strategy,
                            chunking_params,
                            embedding_provider,
                            embedding_model,
                            embedding_model_version,
                            embedding_dimensions,
                            vector_namespace
                        FROM index_configurations
                        WHERE id = :idx_id
                        """
                    ),
                    {"idx_id": str(row["target_idx_id"])},
                )
            ).mappings().first()
            if idx_row is None:
                return None

            strategy: ChunkingStrategy = str(idx_row["chunking_strategy"])  # type: ignore[assignment]
            return ProcessingVersionContext(
                tenant_id=tenant_id,
                collection_id=UUID(str(row["collection_id"])),
                document_id=UUID(str(row["document_id"])),
                document_version_id=UUID(str(row["version_id"])),
                index_config_id=UUID(str(idx_row["id"])),
                vector_namespace=str(idx_row["vector_namespace"]),
                mime_type=str(row["mime_type"]),
                object_storage_key=str(row["object_storage_key"]),
                upload_metadata=dict(row["upload_metadata"] or {}),
                collection_visibility=str(row["col_visibility"]),
                collection_acl_principals=list(row["col_acl_principals"] or []),
                document_visibility=str(row["doc_visibility"]),
                document_inherit_collection_acl=bool(row["inherit_collection_acl"]),
                document_acl_principals=list(row["doc_acl_principals"] or []),
                document_acl_version=int(row["doc_acl_version"]),
                chunking_strategy=strategy,
                chunking_params=dict(idx_row["chunking_params"] or {}),
                embedding_model=ModelSpec(
                    provider=str(idx_row["embedding_provider"]),
                    model=str(idx_row["embedding_model"]),
                    model_version=str(idx_row["embedding_model_version"]),
                    dimensions=int(idx_row["embedding_dimensions"]),
                ),
            )

    async def persist_indexed_version(
        self,
        *,
        ctx: ProcessingVersionContext,
        processing_run_id: UUID,
        extracted_metadata: dict[str, Any],
        chunks: list[ChunkDraft],
        embedding_dimensions: int,
        embedding_model_version: str,
        total_tokens: int,
        duration_ms: int,
        job_id: UUID,
    ) -> list[UUID]:
        """Persist chunks + embeddings, mark version indexed, and supersede prior versions."""
        async with tenant_transaction(self._session_factory, ctx.tenant_id) as session:
            session.add(
                ProcessingRunModel(
                    id=processing_run_id,
                    tenant_id=ctx.tenant_id,
                    document_version_id=ctx.document_version_id,
                    index_config_id=ctx.index_config_id,
                    status="succeeded",
                    chunk_count=len(chunks),
                    embedding_tokens=total_tokens,
                    duration_ms=duration_ms,
                    completed_at=datetime.now(UTC),
                )
            )
            await session.flush()

            for ch in chunks:
                session.add(
                    ChunkModel(
                        id=ch.chunk_id,
                        tenant_id=ctx.tenant_id,
                        processing_run_id=processing_run_id,
                        document_version_id=ctx.document_version_id,
                        collection_id=ctx.collection_id,
                        document_id=ctx.document_id,
                        chunk_index=ch.chunk_index,
                        content=ch.content,
                        content_hash=ch.content_hash,
                        token_count=ch.token_count,
                        source_location=ch.source_location,
                        metadata_json=ch.metadata,
                    )
                )
                session.add(
                    EmbeddingModel(
                        tenant_id=ctx.tenant_id,
                        chunk_id=ch.chunk_id,
                        index_config_id=ctx.index_config_id,
                        vector_point_id=str(ch.chunk_id),
                        model_version=embedding_model_version,
                        dimensions=embedding_dimensions,
                        status="indexed",
                    )
                )

            # Supersede earlier indexed versions & promote Document.current_version_id
            old_rows = (
                await session.execute(
                    text(
                        """
                        UPDATE document_versions
                        SET status = 'superseded'
                        WHERE document_id = :doc_id
                          AND id <> :ver_id
                          AND status = 'indexed'
                        RETURNING id
                        """
                    ),
                    {"doc_id": str(ctx.document_id), "ver_id": str(ctx.document_version_id)},
                )
            ).all()
            superseded_ids = [UUID(str(r.id)) for r in old_rows]

            await session.execute(
                text(
                    """
                    UPDATE document_versions
                    SET status = 'indexed',
                        extracted_metadata = CAST(:ext_meta AS jsonb)
                    WHERE id = :ver_id
                    """
                ),
                {
                    "ver_id": str(ctx.document_version_id),
                    "ext_meta": _json_dumps(extracted_metadata),
                },
            )
            await session.execute(
                text(
                    """
                    UPDATE documents
                    SET current_version_id = :ver_id,
                        updated_at = now()
                    WHERE id = :doc_id
                      AND lifecycle_status = 'active'
                    """
                ),
                {"doc_id": str(ctx.document_id), "ver_id": str(ctx.document_version_id)},
            )
            await session.execute(
                text(
                    """
                    UPDATE ingestion_jobs
                    SET status = 'succeeded',
                        updated_at = now()
                    WHERE id = :job_id
                    """
                ),
                {"job_id": str(job_id)},
            )
            return superseded_ids

    async def mark_job_failed(
        self,
        *,
        tenant_id: UUID,
        document_version_id: UUID,
        job_id: UUID,
        error_code: str,
        error_detail: str,
        permanent: bool,
    ) -> None:
        """Record failure diagnostics on IngestionJob and DocumentVersion."""
        job_status = "failed" if permanent else "retrying"
        async with tenant_transaction(self._session_factory, tenant_id) as session:
            await session.execute(
                text(
                    """
                    UPDATE ingestion_jobs
                    SET status = :status,
                        error_code = :code,
                        error_detail = :detail,
                        updated_at = now()
                    WHERE id = :job_id
                    """
                ),
                {
                    "status": job_status,
                    "code": error_code[:64],
                    "detail": error_detail[:2000],
                    "job_id": str(job_id),
                },
            )
            if permanent:
                await session.execute(
                    text(
                        """
                        UPDATE document_versions
                        SET status = 'failed',
                            error_code = :code,
                            error_detail = :detail
                        WHERE id = :ver_id
                        """
                    ),
                    {
                        "code": error_code[:64],
                        "detail": error_detail[:2000],
                        "ver_id": str(document_version_id),
                    },
                )

    async def mark_job_dead_lettered(
        self,
        *,
        tenant_id: UUID,
        document_version_id: UUID,
        job_id: UUID,
        reason: str,
    ) -> None:
        """Mark exhausted/poison job as dead_lettered in PostgreSQL."""
        async with tenant_transaction(self._session_factory, tenant_id) as session:
            await session.execute(
                text(
                    """
                    UPDATE ingestion_jobs
                    SET status = 'dead_lettered',
                        error_code = 'DEAD_LETTERED',
                        error_detail = :reason,
                        updated_at = now()
                    WHERE id = :job_id
                    """
                ),
                {"reason": reason[:2000], "job_id": str(job_id)},
            )
            await session.execute(
                text(
                    """
                    UPDATE document_versions
                    SET status = 'failed',
                        error_code = 'DEAD_LETTERED',
                        error_detail = :reason
                    WHERE id = :ver_id
                    """
                ),
                {"reason": reason[:2000], "ver_id": str(document_version_id)},
            )

    async def purge_deleted_document(
        self,
        *,
        envelope: JobEnvelope,
        object_storage: ObjectStoragePort,
        vector_store: VectorStorePort,
        default_vector_namespace: str,
    ) -> None:
        """Purge Qdrant vectors, S3 blobs, chunks, and mark Document `deleted`."""
        async with tenant_transaction(
            self._session_factory, envelope.tenant_id, include_deleted=True
        ) as session:
            col_ns_row = (
                await session.execute(
                    text(
                        """
                        SELECT ic.vector_namespace, t.organization_id
                        FROM documents d
                        JOIN collections c
                          ON c.id = d.collection_id AND c.tenant_id = d.tenant_id
                        JOIN index_configurations ic
                          ON ic.id = c.active_index_config_id AND ic.tenant_id = c.tenant_id
                        JOIN tenants t ON t.id = d.tenant_id
                        WHERE d.id = :doc_id
                        """
                    ),
                    {"doc_id": str(envelope.document_id)},
                )
            ).mappings().first()
            version_rows = (
                await session.execute(
                    text(
                        "SELECT id, object_storage_key FROM document_versions "
                        "WHERE document_id = :doc_id"
                    ),
                    {"doc_id": str(envelope.document_id)},
                )
            ).mappings().all()

        namespace = (
            str(col_ns_row["vector_namespace"]) if col_ns_row else default_vector_namespace
        )
        org_id = UUID(str(col_ns_row["organization_id"])) if col_ns_row else envelope.tenant_id

        await vector_store.delete_by_document(
            namespace,
            tenant_id=envelope.tenant_id,
            document_id=envelope.document_id,
        )
        for ver in version_rows:
            await object_storage.delete_object(str(ver["object_storage_key"]))

        async with tenant_transaction(
            self._session_factory, envelope.tenant_id, include_deleted=True
        ) as session:
            await session.execute(
                text("DELETE FROM chunks WHERE document_id = :doc_id"),
                {"doc_id": str(envelope.document_id)},
            )
            await session.execute(
                text(
                    "UPDATE document_versions SET status = 'deleted' "
                    "WHERE document_id = :doc_id"
                ),
                {"doc_id": str(envelope.document_id)},
            )
            await session.execute(
                text(
                    """
                    UPDATE documents
                    SET lifecycle_status = 'deleted',
                        current_version_id = NULL,
                        updated_at = now()
                    WHERE id = :doc_id
                    """
                ),
                {"doc_id": str(envelope.document_id)},
            )
            await session.execute(
                text(
                    "UPDATE ingestion_jobs SET status = 'succeeded', updated_at = now() "
                    "WHERE id = :job_id"
                ),
                {"job_id": str(envelope.job_id)},
            )
            sys_ctx = AuthContext(
                organization_id=org_id,
                tenant_id=envelope.tenant_id,
                actor_id=envelope.tenant_id,
                actor_type="system",
                roles=frozenset({"system"}),
                permissions=frozenset({"documents:delete"}),
                principals=build_principals(
                    tenant_id=envelope.tenant_id,
                    actor_id=envelope.tenant_id,
                    actor_type="system",
                    roles=frozenset({"system"}),
                ),
            )
            await self._audit.record(
                session,
                sys_ctx,
                AuditEventCreate(
                    action="document.purged",
                    resource_type="document",
                    resource_id=str(envelope.document_id),
                    outcome="success",
                ),
            )

    async def flush_outbox(self, job_queue: JobQueuePort, *, limit: int = 50) -> int:
        """Relay undispatched `outbox_events` rows into Redis Streams (`ADR-005`)."""
        async with self._session_factory() as session:
            async with session.begin():
                rows = (
                    await session.execute(
                        text(
                            "SELECT id, tenant_id, stream_name, payload "
                            "FROM claim_undispatched_outbox_events(:limit)"
                        ),
                        {"limit": limit},
                    )
                ).mappings().all()

        dispatched = 0
        for row in rows:
            payload = dict(row["payload"] or {})
            env = JobEnvelope(
                job_id=UUID(str(payload["job_id"])),
                tenant_id=UUID(str(row["tenant_id"])),
                job_type=str(payload["job_type"]),
                document_id=UUID(str(payload["document_id"])),
                document_version_id=UUID(str(payload["document_version_id"])),
                index_config_id=(
                    UUID(str(payload["index_config_id"]))
                    if payload.get("index_config_id")
                    else None
                ),
            )
            await job_queue.enqueue(str(row["stream_name"]), env)
            async with tenant_transaction(self._session_factory, env.tenant_id) as session:
                await session.execute(
                    text(
                        "UPDATE outbox_events SET dispatched_at = now(), dispatch_error = NULL "
                        "WHERE id = :id"
                    ),
                    {"id": str(row["id"])},
                )
            dispatched += 1
        return dispatched


def _json_dumps(value: dict[str, Any]) -> str:
    import json

    return json.dumps(value)
