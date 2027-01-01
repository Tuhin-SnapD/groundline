"""End-to-end document processing pipeline run inside ingestion workers (`RAG-COMP-001` §4)."""

import time
from dataclasses import dataclass
from typing import Any, Protocol
from uuid import UUID, uuid4

from groundline_core import (
    ChunkVectorPoint,
    DimensionMismatchError,
    EmbeddingProviderPort,
    JobEnvelope,
    ModelSpec,
    ObjectStoragePort,
    VectorStorePort,
)
from groundline_processing.chunker import (
    ChunkDraft,
    ChunkingConfig,
    ChunkingEngine,
    ChunkingStrategy,
)
from groundline_processing.parsers import ParserRegistry, PermanentParseError


@dataclass(frozen=True, slots=True)
class ProcessingVersionContext:
    """Authoritative Postgres snapshot needed to process a DocumentVersion."""

    tenant_id: UUID
    collection_id: UUID
    document_id: UUID
    document_version_id: UUID
    index_config_id: UUID
    vector_namespace: str
    mime_type: str
    object_storage_key: str
    upload_metadata: dict[str, Any]
    collection_visibility: str
    collection_acl_principals: list[str]
    document_visibility: str
    document_inherit_collection_acl: bool
    document_acl_principals: list[str]
    document_acl_version: int
    chunking_strategy: ChunkingStrategy
    chunking_params: dict[str, Any]
    embedding_model: ModelSpec


@dataclass(frozen=True, slots=True)
class ProcessingRunResult:
    """Outcome summary from processing a single DocumentVersion."""

    processing_run_id: UUID
    status: str
    chunk_count: int
    token_count: int
    duration_ms: int
    error_code: str | None = None


class ProcessingPersistencePort(Protocol):
    """Repository port provided by worker runtime without cross-package ORM coupling."""

    async def load_version_context(
        self,
        *,
        tenant_id: UUID,
        document_version_id: UUID,
        index_config_id: UUID | None,
    ) -> ProcessingVersionContext | None:
        """Load version, document, collection ACL, and target IndexConfiguration under RLS."""
        ...

    async def claim_job(self, *, tenant_id: UUID, job_id: UUID) -> bool:
        """CAS claim ingestion job; returns False if already completed or permanently failed."""
        ...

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
        """Persist chunks/embeddings, promote Document version, and return prior version IDs."""
        ...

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
        """Record permanent or transient failure diagnostics on version + job."""
        ...


class ProcessingPipeline:
    """Parses raw S3 objects, chunks text, embeds vectors, and persists to Postgres + Qdrant."""

    def __init__(
        self,
        *,
        persistence: ProcessingPersistencePort,
        object_storage: ObjectStoragePort,
        embedding_provider: EmbeddingProviderPort,
        vector_store: VectorStorePort,
        parser_registry: ParserRegistry | None = None,
        chunker: ChunkingEngine | None = None,
    ) -> None:
        self._persistence = persistence
        self._storage = object_storage
        self._embeddings = embedding_provider
        self._vectors = vector_store
        self._parsers = parser_registry or ParserRegistry()
        self._chunker = chunker or ChunkingEngine()

    async def process_job(self, envelope: JobEnvelope) -> ProcessingRunResult:
        """Execute parsing, chunking, embedding, and dual persistence for a queued job."""
        started = time.perf_counter()
        claimed = await self._persistence.claim_job(
            tenant_id=envelope.tenant_id, job_id=envelope.job_id
        )
        if not claimed:
            return ProcessingRunResult(
                processing_run_id=uuid4(),
                status="skipped",
                chunk_count=0,
                token_count=0,
                duration_ms=0,
            )

        ctx = await self._persistence.load_version_context(
            tenant_id=envelope.tenant_id,
            document_version_id=envelope.document_version_id,
            index_config_id=envelope.index_config_id,
        )
        if ctx is None:
            return ProcessingRunResult(
                processing_run_id=uuid4(),
                status="skipped",
                chunk_count=0,
                token_count=0,
                duration_ms=0,
            )

        processing_run_id = uuid4()
        try:
            raw_bytes = await self._storage.get_object_bytes(ctx.object_storage_key)
            parsed = self._parsers.parse(ctx.mime_type, raw_bytes)
            chunk_cfg = ChunkingConfig(
                strategy=ctx.chunking_strategy,
                chunk_size=int(ctx.chunking_params.get("chunk_size", 800)),
                chunk_overlap=int(ctx.chunking_params.get("chunk_overlap", 120)),
            )
            chunks = self._chunker.chunk(
                parsed,
                chunk_cfg,
                processing_run_id=processing_run_id,
                upload_metadata=ctx.upload_metadata,
            )
            texts = [chunk.content for chunk in chunks]
            emb_batch = await self._embeddings.embed_documents(
                texts,
                ctx.embedding_model,
                tenant_id=ctx.tenant_id,
            )
        except (PermanentParseError, DimensionMismatchError) as exc:
            await self._persistence.mark_job_failed(
                tenant_id=ctx.tenant_id,
                document_version_id=ctx.document_version_id,
                job_id=envelope.job_id,
                error_code=exc.error_code,
                error_detail=exc.detail,
                permanent=True,
            )
            return ProcessingRunResult(
                processing_run_id=processing_run_id,
                status="failed",
                chunk_count=0,
                token_count=0,
                duration_ms=int((time.perf_counter() - started) * 1000),
                error_code=exc.error_code,
            )

        # Compute effective document ACL fields pushed to Qdrant payload (`RAG-SEC-001` §3.3)
        if ctx.document_inherit_collection_acl:
            effective_vis = ctx.collection_visibility
            effective_acl = list(ctx.collection_acl_principals)
        else:
            effective_vis = ctx.document_visibility
            effective_acl = list(ctx.document_acl_principals)

        points = [
            ChunkVectorPoint(
                chunk_id=chunk.chunk_id,
                tenant_id=ctx.tenant_id,
                collection_id=ctx.collection_id,
                document_id=ctx.document_id,
                document_version_id=ctx.document_version_id,
                index_config_id=ctx.index_config_id,
                dense_vector=vector,
                collection_visibility=ctx.collection_visibility,
                collection_acl_principals=list(ctx.collection_acl_principals),
                visibility=effective_vis,
                acl_principals=effective_acl,
                acl_version=ctx.document_acl_version,
                status="active",
                metadata=chunk.metadata,
            )
            for chunk, vector in zip(chunks, emb_batch.vectors, strict=True)
        ]

        # Upsert vectors first; only mark Document.current_version_id active once searchable
        await self._vectors.upsert_points(ctx.vector_namespace, points)

        duration_ms = max(1, int((time.perf_counter() - started) * 1000))
        superseded_versions = await self._persistence.persist_indexed_version(
            ctx=ctx,
            processing_run_id=processing_run_id,
            extracted_metadata=parsed.extracted_metadata,
            chunks=chunks,
            embedding_dimensions=emb_batch.dimensions,
            embedding_model_version=emb_batch.model_version,
            total_tokens=emb_batch.total_tokens,
            duration_ms=duration_ms,
            job_id=envelope.job_id,
        )

        for old_version_id in superseded_versions:
            await self._vectors.delete_by_version(
                ctx.vector_namespace,
                tenant_id=ctx.tenant_id,
                document_version_id=old_version_id,
            )

        return ProcessingRunResult(
            processing_run_id=processing_run_id,
            status="indexed",
            chunk_count=len(chunks),
            token_count=emb_batch.total_tokens,
            duration_ms=duration_ms,
        )
