"""Qdrant vector store adapter implementing VectorStorePort (`ADR-003`)."""

from typing import Any
from uuid import UUID

from qdrant_client import AsyncQdrantClient, models

from groundline_core import (
    AuthContext,
    ChunkVectorPoint,
    Settings,
    VectorCandidate,
    VectorStoreUnavailableError,
)
from groundline_retrieval.filters import RetrievalFilterBuilder


class QdrantVectorStore:
    """Async Qdrant adapter with named `dense` vector storage and ACL pre-filtering."""

    def __init__(self, settings: Settings) -> None:
        self._client = AsyncQdrantClient(
            url=settings.qdrant_url,
            api_key=settings.qdrant_api_key or None,
            timeout=10,
            check_compatibility=False,
        )

    async def ensure_namespace(self, namespace: str, *, dimensions: int) -> None:
        """Idempotently ensure target Qdrant collection and required security indexes exist."""
        try:
            exists = await self._client.collection_exists(namespace)
            if not exists:
                await self._client.create_collection(
                    collection_name=namespace,
                    vectors_config={
                        "dense": models.VectorParams(
                            size=dimensions,
                            distance=models.Distance.COSINE,
                        )
                    },
                    sparse_vectors_config={
                        "sparse": models.SparseVectorParams(modifier=models.Modifier.IDF)
                    },
                )
        except Exception as exc:
            raise VectorStoreUnavailableError(
                f"Qdrant namespace initialization failed: {type(exc).__name__}"
            ) from exc

    async def upsert_points(self, namespace: str, points: list[ChunkVectorPoint]) -> None:
        """Upsert chunk vectors and normalized security payload fields."""
        if not points:
            return
        await self.ensure_namespace(namespace, dimensions=len(points[0].dense_vector))
        structs = [
            models.PointStruct(
                id=str(pt.chunk_id),
                vector={"dense": pt.dense_vector},
                payload={
                    "tenant_id": str(pt.tenant_id),
                    "collection_id": str(pt.collection_id),
                    "document_id": str(pt.document_id),
                    "document_version_id": str(pt.document_version_id),
                    "index_config_id": str(pt.index_config_id),
                    "collection_visibility": pt.collection_visibility,
                    "collection_acl_principals": pt.collection_acl_principals,
                    "visibility": pt.visibility,
                    "acl_principals": pt.acl_principals,
                    "acl_version": pt.acl_version,
                    "status": pt.status,
                    "metadata": pt.metadata,
                },
            )
            for pt in points
        ]
        try:
            await self._client.upsert(collection_name=namespace, points=structs, wait=True)
        except Exception as exc:
            raise VectorStoreUnavailableError(
                f"Qdrant upsert failed: {type(exc).__name__}"
            ) from exc

    async def set_document_status(
        self,
        namespace: str,
        *,
        tenant_id: UUID,
        document_id: UUID,
        status: str,
    ) -> None:
        """Update document lifecycle status payload (`active` / `deleting`) across its points."""
        selector = models.Filter(
            must=[
                models.FieldCondition(
                    key="tenant_id", match=models.MatchValue(value=str(tenant_id))
                ),
                models.FieldCondition(
                    key="document_id", match=models.MatchValue(value=str(document_id))
                ),
            ]
        )
        try:
            if not await self._client.collection_exists(namespace):
                return
            await self._client.set_payload(
                collection_name=namespace,
                payload={"status": status},
                points=selector,
                wait=True,
            )
        except Exception as exc:
            raise VectorStoreUnavailableError(
                f"Qdrant set_document_status failed: {type(exc).__name__}"
            ) from exc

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
        """Sync effective document ACL payload fields on Qdrant points."""
        selector = models.Filter(
            must=[
                models.FieldCondition(
                    key="tenant_id", match=models.MatchValue(value=str(tenant_id))
                ),
                models.FieldCondition(
                    key="document_id", match=models.MatchValue(value=str(document_id))
                ),
            ]
        )
        try:
            if not await self._client.collection_exists(namespace):
                return
            await self._client.set_payload(
                collection_name=namespace,
                payload={
                    "collection_visibility": collection_visibility,
                    "collection_acl_principals": collection_acl_principals,
                    "visibility": visibility,
                    "acl_principals": acl_principals,
                    "acl_version": acl_version,
                },
                points=selector,
                wait=True,
            )
        except Exception as exc:
            raise VectorStoreUnavailableError(
                f"Qdrant sync_document_acl failed: {type(exc).__name__}"
            ) from exc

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
        """Sync collection ACL payload fields across existing Qdrant points."""
        selector = models.Filter(
            must=[
                models.FieldCondition(
                    key="tenant_id", match=models.MatchValue(value=str(tenant_id))
                ),
                models.FieldCondition(
                    key="collection_id", match=models.MatchValue(value=str(collection_id))
                ),
            ]
        )
        try:
            if not await self._client.collection_exists(namespace):
                return
            await self._client.set_payload(
                collection_name=namespace,
                payload={
                    "collection_visibility": collection_visibility,
                    "collection_acl_principals": collection_acl_principals,
                    "acl_version": acl_version,
                },
                points=selector,
                wait=True,
            )
        except Exception as exc:
            raise VectorStoreUnavailableError(
                f"Qdrant sync_collection_acl failed: {type(exc).__name__}"
            ) from exc

    async def delete_by_version(
        self,
        namespace: str,
        *,
        tenant_id: UUID,
        document_version_id: UUID,
    ) -> None:
        """Delete vector points belonging to a superseded or deleted DocumentVersion."""
        selector = models.Filter(
            must=[
                models.FieldCondition(
                    key="tenant_id", match=models.MatchValue(value=str(tenant_id))
                ),
                models.FieldCondition(
                    key="document_version_id",
                    match=models.MatchValue(value=str(document_version_id)),
                ),
            ]
        )
        try:
            if not await self._client.collection_exists(namespace):
                return
            await self._client.delete(
                collection_name=namespace,
                points_selector=models.FilterSelector(filter=selector),
                wait=True,
            )
        except Exception as exc:
            raise VectorStoreUnavailableError(
                f"Qdrant delete_by_version failed: {type(exc).__name__}"
            ) from exc

    async def delete_by_document(
        self,
        namespace: str,
        *,
        tenant_id: UUID,
        document_id: UUID,
    ) -> None:
        """Delete all vector points belonging to a deleted Document."""
        selector = models.Filter(
            must=[
                models.FieldCondition(
                    key="tenant_id", match=models.MatchValue(value=str(tenant_id))
                ),
                models.FieldCondition(
                    key="document_id", match=models.MatchValue(value=str(document_id))
                ),
            ]
        )
        try:
            if not await self._client.collection_exists(namespace):
                return
            await self._client.delete(
                collection_name=namespace,
                points_selector=models.FilterSelector(filter=selector),
                wait=True,
            )
        except Exception as exc:
            raise VectorStoreUnavailableError(
                f"Qdrant delete_by_document failed: {type(exc).__name__}"
            ) from exc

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
        """Execute single-stage ACL-prefiltered dense vector similarity search."""
        qdrant_filter = RetrievalFilterBuilder.build(
            ctx,
            collection_ids=collection_ids,
            metadata_filters=metadata_filters,
        )
        try:
            if not await self._client.collection_exists(namespace):
                return []
            resp = await self._client.query_points(
                collection_name=namespace,
                query=query_vector,
                using="dense",
                query_filter=qdrant_filter,
                limit=limit,
                with_payload=True,
            )
        except Exception as exc:
            raise VectorStoreUnavailableError(
                f"Qdrant query_dense failed: {type(exc).__name__}"
            ) from exc

        candidates: list[VectorCandidate] = []
        for point in resp.points:
            payload = dict(point.payload or {})
            candidates.append(
                VectorCandidate(
                    chunk_id=UUID(str(point.id)),
                    document_id=UUID(str(payload["document_id"])),
                    document_version_id=UUID(str(payload["document_version_id"])),
                    collection_id=UUID(str(payload["collection_id"])),
                    score=float(point.score),
                    payload=payload,
                )
            )
        return candidates

    async def close(self) -> None:
        """Close underlying async Qdrant client."""
        await self._client.close()
