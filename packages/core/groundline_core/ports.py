"""Domain-independent Protocol ports and canonical DTOs (`RAG-COMP-001` §1.1)."""

from dataclasses import dataclass, field
from typing import Any, Protocol
from uuid import UUID

from groundline_core.rbac import AuthContext


class ObjectStoragePort(Protocol):
    """S3-compatible raw document object store abstraction (`ADR-006`)."""

    async def put_object(self, key: str, data: bytes, *, content_type: str) -> None:
        """Persist raw bytes under server-generated tenant-prefixed key."""
        ...

    async def get_object_bytes(self, key: str) -> bytes:
        """Fetch raw object bytes by key."""
        ...

    async def delete_object(self, key: str) -> None:
        """Idempotently delete object (succeeds if key is already absent)."""
        ...

    async def head_object(self, key: str) -> bool:
        """Return True if the object key exists."""
        ...


@dataclass(frozen=True, slots=True)
class JobEnvelope:
    """Opaque work-queue envelope carrying IDs and trace context only (`ADR-005`)."""

    job_id: UUID
    tenant_id: UUID
    job_type: str
    document_id: UUID
    document_version_id: UUID
    index_config_id: UUID | None = None
    attempt: int = 1
    traceparent: str | None = None


@dataclass(frozen=True, slots=True)
class StreamMessage:
    """Decoded queue message paired with its stream entry ID."""

    stream: str
    message_id: str
    envelope: JobEnvelope
    delivery_count: int = 1


class JobQueuePort(Protocol):
    """Async job queue port backed by Redis Streams (`ADR-005`)."""

    async def ensure_groups(self, streams: tuple[str, ...]) -> None:
        """Idempotently create streams and consumer group."""
        ...

    async def enqueue(self, stream: str, envelope: JobEnvelope) -> str:
        """Publish job envelope and return broker message ID."""
        ...

    async def read_group(
        self,
        streams: tuple[str, ...],
        *,
        consumer_name: str,
        count: int = 5,
        block_ms: int = 1000,
    ) -> list[StreamMessage]:
        """Claim new messages from streams."""
        ...

    async def ack(self, stream: str, message_id: str) -> None:
        """Acknowledge message only after durable DB/vector persistence succeeds."""
        ...

    async def reclaim_stale(
        self,
        stream: str,
        *,
        consumer_name: str,
        min_idle_ms: int,
        count: int = 10,
    ) -> list[StreamMessage]:
        """Reclaim unacknowledged pending entries after worker crash/lease expiry."""
        ...

    async def send_to_dlq(
        self,
        source_stream: str,
        message_id: str,
        envelope: JobEnvelope,
        *,
        reason: str,
    ) -> str:
        """Quarantine poison/exhausted message onto DLQ and ACK from source stream."""
        ...


@dataclass(frozen=True, slots=True)
class ModelSpec:
    """Embedding model specification bound to an IndexConfiguration."""

    provider: str
    model: str
    model_version: str
    dimensions: int


@dataclass(frozen=True, slots=True)
class EmbeddingBatchResult:
    """Batched embedding vectors and token/latency telemetry."""

    vectors: list[list[float]]
    provider: str
    model: str
    model_version: str
    dimensions: int
    total_tokens: int
    latency_ms: float


@dataclass(frozen=True, slots=True)
class EmbeddingVectorResult:
    """Single query embedding vector and telemetry."""

    vector: list[float]
    provider: str
    model: str
    model_version: str
    dimensions: int
    total_tokens: int
    latency_ms: float
    cache_hit: bool = False


class EmbeddingProviderPort(Protocol):
    """Provider-independent embedding interface (`ADR-007`)."""

    async def embed_documents(
        self,
        texts: list[str],
        model: ModelSpec,
        *,
        tenant_id: UUID,
    ) -> EmbeddingBatchResult:
        """Embed document chunks cleanly in batches."""
        ...

    async def embed_query(
        self,
        text: str,
        model: ModelSpec,
        *,
        tenant_id: UUID,
    ) -> EmbeddingVectorResult:
        """Embed a search query using tenant-isolated cache key when enabled."""
        ...


@dataclass(frozen=True, slots=True)
class ChunkVectorPoint:
    """Canonical chunk vector + security payload indexed in Qdrant (`RAG-ARCH-REVIEW-001`)."""

    chunk_id: UUID
    tenant_id: UUID
    collection_id: UUID
    document_id: UUID
    document_version_id: UUID
    index_config_id: UUID
    dense_vector: list[float]
    collection_visibility: str
    collection_acl_principals: list[str]
    visibility: str
    acl_principals: list[str]
    acl_version: int
    status: str = "active"
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class VectorCandidate:
    """Candidate chunk returned from Qdrant prior to PostgreSQL hydration."""

    chunk_id: UUID
    document_id: UUID
    document_version_id: UUID
    collection_id: UUID
    score: float
    payload: dict[str, Any]


class VectorStorePort(Protocol):
    """Vector index port supporting dense retrieval and ACL/lifecycle mutations."""

    async def upsert_points(self, namespace: str, points: list[ChunkVectorPoint]) -> None:
        """Upsert chunk vectors and security payloads into target Qdrant namespace."""
        ...

    async def set_document_status(
        self,
        namespace: str,
        *,
        tenant_id: UUID,
        document_id: UUID,
        status: str,
    ) -> None:
        """Synchronously update payload status (`active` / `deleting`) for a document."""
        ...

    async def sync_document_acl(
        self,
        namespace: str,
        *,
        tenant_id: UUID,
        document_id: UUID,
        collection_visibility: str,
        collection_acl_principals: list[str],
        visibility: str,
        acl_principals: list[str],
        acl_version: int,
    ) -> None:
        """Synchronize Qdrant ACL payload fields after collection/document ACL update."""
        ...

    async def sync_collection_acl(
        self,
        namespace: str,
        *,
        tenant_id: UUID,
        collection_id: UUID,
        collection_visibility: str,
        collection_acl_principals: list[str],
        acl_version: int,
    ) -> None:
        """Synchronize collection ACL payload fields on existing points."""
        ...

    async def delete_by_version(
        self,
        namespace: str,
        *,
        tenant_id: UUID,
        document_version_id: UUID,
    ) -> None:
        """Delete vector points belonging to a superseded or purged DocumentVersion."""
        ...

    async def delete_by_document(
        self,
        namespace: str,
        *,
        tenant_id: UUID,
        document_id: UUID,
    ) -> None:
        """Delete all vector points belonging to a deleted Document."""
        ...

    async def query_dense(
        self,
        namespace: str,
        *,
        ctx: AuthContext,
        query_vector: list[float],
        collection_ids: list[UUID] | None,
        metadata_filters: dict[str, Any] | None,
        limit: int,
    ) -> list[VectorCandidate]:
        """Run single-stage pre-filtered dense vector search."""
        ...
