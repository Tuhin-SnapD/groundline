"""Typed sync and async Python SDK client for Groundline REST API (`FR-12`)."""

import json
from typing import Any
from uuid import UUID

import httpx
from pydantic import BaseModel, Field


class HealthStatus(BaseModel):
    """Typed response model for /health/live and /health/ready."""

    status: str
    checks: dict[str, Any] = Field(default_factory=dict)


class IndexConfigRecord(BaseModel):
    """Typed IndexConfiguration representation."""

    id: UUID
    tenant_id: UUID
    name: str
    version: int
    chunking_strategy: str
    chunking_params: dict[str, Any]
    embedding_provider: str
    embedding_model: str
    embedding_model_version: str
    embedding_dimensions: int
    sparse_strategy: str
    vector_namespace: str
    status: str


class CollectionRecord(BaseModel):
    """Typed Collection representation."""

    id: UUID
    tenant_id: UUID
    active_index_config_id: UUID
    name: str
    description: str | None = None
    visibility: str
    acl_principals: list[str]
    acl_version: int


class IngestionAccepted(BaseModel):
    """Typed response from `POST /api/v1/collections/{id}/documents`."""

    document_id: UUID
    version_id: UUID
    version_number: int
    sha256: str
    job_id: UUID
    status: str
    status_url: str


class IngestionJobRecord(BaseModel):
    """Typed response from `GET /api/v1/ingestion-jobs/{job_id}`."""

    id: UUID
    tenant_id: UUID
    document_version_id: UUID
    index_config_id: UUID | None = None
    job_type: str
    status: str
    attempt_count: int
    error_code: str | None = None
    error_detail: str | None = None


class DocumentRecord(BaseModel):
    """Typed Document metadata and ACL state."""

    id: UUID
    tenant_id: UUID
    collection_id: UUID
    current_version_id: UUID | None = None
    title: str
    visibility: str
    inherit_collection_acl: bool
    acl_principals: list[str]
    acl_version: int
    user_metadata: dict[str, Any]
    lifecycle_status: str


class RetrievedPassage(BaseModel):
    """Typed passage returned by `/api/v1/search` and `/api/v1/retrieve`."""

    retrieved_passage_id: UUID
    chunk_id: UUID
    document_id: UUID
    document_version_id: UUID
    collection_id: UUID
    content: str
    source_location: dict[str, Any]
    metadata: dict[str, Any]
    scores: dict[str, float]
    rank: int


class RetrievalDiagnostics(BaseModel):
    """Typed diagnostics returned by retrieval endpoints."""

    total_latency_ms: int
    embedding_latency_ms: int
    dense_latency_ms: int
    hydration_latency_ms: int
    candidates_evaluated: int
    stale_filtered_count: int


class RetrievalResponse(BaseModel):
    """Typed response from `POST /api/v1/search` and `POST /api/v1/retrieve`."""

    retrieval_run_id: UUID
    mode_used: str
    degraded: bool
    passages: list[RetrievedPassage]
    diagnostics: RetrievalDiagnostics


class GroundlineAPIError(httpx.HTTPStatusError):
    """An HTTP error with the API's problem details, when available."""

    def __init__(self, error: httpx.HTTPStatusError, problem: dict[str, Any] | None) -> None:
        super().__init__(str(error), request=error.request, response=error.response)
        self.status_code: int = error.response.status_code
        self.problem: dict[str, Any] | None = problem
        self.error_code: str | None = self._field("error_code")
        self.title: str | None = self._field("title")
        self.detail: str | None = self._field("detail")
        self.request_id: str | None = self._field("request_id")
        self.trace_id: str | None = self._field("trace_id")

    def _field(self, name: str) -> str | None:
        value = self.problem.get(name) if self.problem is not None else None
        return value if isinstance(value, str) else None


def _raise_for_status(response: httpx.Response) -> None:
    try:
        response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        if not response.is_error:
            raise
        try:
            body = response.json()
        except ValueError:
            body = None
        problem = body if isinstance(body, dict) else None
        raise GroundlineAPIError(exc, problem) from exc


def _build_auth_headers(
    *,
    api_key: str | None,
    bearer_token: str | None,
    tenant_id: str | None,
) -> dict[str, str]:
    headers: dict[str, str] = {}
    if api_key:
        headers["X-API-Key"] = api_key
    elif bearer_token:
        headers["Authorization"] = f"Bearer {bearer_token}"
    if tenant_id:
        headers["X-Tenant-ID"] = tenant_id
    return headers


class GroundlineClient:
    """Synchronous HTTP client for Groundline REST API."""

    def __init__(
        self,
        base_url: str,
        *,
        api_key: str | None = None,
        bearer_token: str | None = None,
        tenant_id: str | None = None,
        timeout: float = 15.0,
    ) -> None:
        headers = _build_auth_headers(
            api_key=api_key, bearer_token=bearer_token, tenant_id=tenant_id
        )
        self._client = httpx.Client(base_url=base_url.rstrip("/"), headers=headers, timeout=timeout)

    def health_live(self) -> HealthStatus:
        """Check API liveness."""
        response = self._client.get("/health/live")
        _raise_for_status(response)
        return HealthStatus.model_validate(response.json())

    def health_ready(self) -> HealthStatus:
        """Check API and backing-service readiness."""
        response = self._client.get("/health/ready")
        _raise_for_status(response)
        return HealthStatus.model_validate(response.json())

    def create_index_configuration(
        self,
        *,
        name: str,
        chunking_strategy: str = "recursive",
        chunking_params: dict[str, Any] | None = None,
        embedding_provider: str = "deterministic",
        embedding_model: str = "deterministic-1536",
        embedding_model_version: str = "v1",
        embedding_dimensions: int = 1536,
        vector_namespace: str = "chunks_1536_cosine",
    ) -> IndexConfigRecord:
        """Create an immutable versioned IndexConfiguration."""
        response = self._client.post(
            "/api/v1/index-configurations",
            json={
                "name": name,
                "chunking_strategy": chunking_strategy,
                "chunking_params": chunking_params or {"chunk_size": 800, "chunk_overlap": 120},
                "embedding_provider": embedding_provider,
                "embedding_model": embedding_model,
                "embedding_model_version": embedding_model_version,
                "embedding_dimensions": embedding_dimensions,
                "vector_namespace": vector_namespace,
            },
        )
        _raise_for_status(response)
        return IndexConfigRecord.model_validate(response.json())

    def create_collection(
        self,
        *,
        name: str,
        active_index_config_id: UUID | str,
        visibility: str = "tenant",
        acl_principals: list[str] | None = None,
        description: str | None = None,
    ) -> CollectionRecord:
        """Create a knowledge collection."""
        response = self._client.post(
            "/api/v1/collections",
            json={
                "name": name,
                "active_index_config_id": str(active_index_config_id),
                "visibility": visibility,
                "acl_principals": acl_principals or [],
                "description": description,
            },
        )
        _raise_for_status(response)
        return CollectionRecord.model_validate(response.json())

    def ingest_document(
        self,
        collection_id: UUID | str,
        *,
        filename: str,
        content: bytes,
        content_type: str = "text/plain",
        metadata: dict[str, Any] | None = None,
        source_key: str | None = None,
        visibility: str = "tenant",
        inherit_collection_acl: bool = True,
        acl_principals: list[str] | None = None,
        idempotency_key: str | None = None,
    ) -> IngestionAccepted:
        """Upload a document for asynchronous parsing and indexing."""
        data: dict[str, str] = {
            "visibility": visibility,
            "inherit_collection_acl": str(inherit_collection_acl).lower(),
        }
        if metadata is not None:
            data["metadata"] = json.dumps(metadata)
        if source_key is not None:
            data["source_key"] = source_key
        if acl_principals is not None:
            data["acl_principals"] = json.dumps(acl_principals)

        headers = {"Idempotency-Key": idempotency_key} if idempotency_key else {}
        response = self._client.post(
            f"/api/v1/collections/{collection_id}/documents",
            files={"file": (filename, content, content_type)},
            data=data,
            headers=headers,
        )
        _raise_for_status(response)
        return IngestionAccepted.model_validate(response.json())

    def get_ingestion_job(self, job_id: UUID | str) -> IngestionJobRecord:
        """Poll asynchronous ingestion job status."""
        response = self._client.get(f"/api/v1/ingestion-jobs/{job_id}")
        _raise_for_status(response)
        return IngestionJobRecord.model_validate(response.json())

    def get_document(self, document_id: UUID | str) -> DocumentRecord:
        """Fetch Document metadata and ACL state."""
        response = self._client.get(f"/api/v1/documents/{document_id}")
        _raise_for_status(response)
        return DocumentRecord.model_validate(response.json())

    def update_document_permissions(
        self,
        document_id: UUID | str,
        *,
        visibility: str,
        inherit_collection_acl: bool,
        acl_principals: list[str],
    ) -> DocumentRecord:
        """Update document-level visibility and ACL principals."""
        response = self._client.patch(
            f"/api/v1/documents/{document_id}/permissions",
            json={
                "visibility": visibility,
                "inherit_collection_acl": inherit_collection_acl,
                "acl_principals": acl_principals,
            },
        )
        _raise_for_status(response)
        return DocumentRecord.model_validate(response.json())

    def delete_document(self, document_id: UUID | str) -> dict[str, Any]:
        """Trigger synchronous hide and asynchronous purge for a document."""
        response = self._client.delete(f"/api/v1/documents/{document_id}")
        _raise_for_status(response)
        result: dict[str, Any] = response.json()
        return result

    def retrieve(
        self,
        query: str,
        *,
        collection_ids: list[UUID | str] | None = None,
        mode: str = "dense",
        top_k: int = 5,
        metadata_filters: dict[str, Any] | None = None,
    ) -> RetrievalResponse:
        """Execute ACL-aware retrieval via `/api/v1/retrieve`."""
        payload: dict[str, Any] = {"query": query, "mode": mode, "top_k": top_k}
        if collection_ids is not None:
            payload["collection_ids"] = [str(cid) for cid in collection_ids]
        if metadata_filters is not None:
            payload["filters"] = {"metadata": metadata_filters}
        response = self._client.post("/api/v1/retrieve", json=payload)
        _raise_for_status(response)
        return RetrievalResponse.model_validate(response.json())

    def close(self) -> None:
        """Close underlying HTTP connection pool."""
        self._client.close()


class AsyncGroundlineClient:
    """Asynchronous HTTP client for Groundline REST API."""

    def __init__(
        self,
        base_url: str,
        *,
        api_key: str | None = None,
        bearer_token: str | None = None,
        tenant_id: str | None = None,
        timeout: float = 15.0,
    ) -> None:
        headers = _build_auth_headers(
            api_key=api_key, bearer_token=bearer_token, tenant_id=tenant_id
        )
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/"), headers=headers, timeout=timeout
        )

    async def health_live(self) -> HealthStatus:
        """Check API liveness."""
        response = await self._client.get("/health/live")
        _raise_for_status(response)
        return HealthStatus.model_validate(response.json())

    async def health_ready(self) -> HealthStatus:
        """Check API and backing-service readiness."""
        response = await self._client.get("/health/ready")
        _raise_for_status(response)
        return HealthStatus.model_validate(response.json())

    async def create_index_configuration(
        self,
        *,
        name: str,
        chunking_strategy: str = "recursive",
        chunking_params: dict[str, Any] | None = None,
        embedding_provider: str = "deterministic",
        embedding_model: str = "deterministic-1536",
        embedding_model_version: str = "v1",
        embedding_dimensions: int = 1536,
        vector_namespace: str = "chunks_1536_cosine",
    ) -> IndexConfigRecord:
        """Create an immutable versioned IndexConfiguration."""
        response = await self._client.post(
            "/api/v1/index-configurations",
            json={
                "name": name,
                "chunking_strategy": chunking_strategy,
                "chunking_params": chunking_params or {"chunk_size": 800, "chunk_overlap": 120},
                "embedding_provider": embedding_provider,
                "embedding_model": embedding_model,
                "embedding_model_version": embedding_model_version,
                "embedding_dimensions": embedding_dimensions,
                "vector_namespace": vector_namespace,
            },
        )
        _raise_for_status(response)
        return IndexConfigRecord.model_validate(response.json())

    async def create_collection(
        self,
        *,
        name: str,
        active_index_config_id: UUID | str,
        visibility: str = "tenant",
        acl_principals: list[str] | None = None,
        description: str | None = None,
    ) -> CollectionRecord:
        """Create a knowledge collection."""
        response = await self._client.post(
            "/api/v1/collections",
            json={
                "name": name,
                "active_index_config_id": str(active_index_config_id),
                "visibility": visibility,
                "acl_principals": acl_principals or [],
                "description": description,
            },
        )
        _raise_for_status(response)
        return CollectionRecord.model_validate(response.json())

    async def ingest_document(
        self,
        collection_id: UUID | str,
        *,
        filename: str,
        content: bytes,
        content_type: str = "text/plain",
        metadata: dict[str, Any] | None = None,
        source_key: str | None = None,
        visibility: str = "tenant",
        inherit_collection_acl: bool = True,
        acl_principals: list[str] | None = None,
        idempotency_key: str | None = None,
    ) -> IngestionAccepted:
        """Upload a document for asynchronous parsing and indexing."""
        data: dict[str, str] = {
            "visibility": visibility,
            "inherit_collection_acl": str(inherit_collection_acl).lower(),
        }
        if metadata is not None:
            data["metadata"] = json.dumps(metadata)
        if source_key is not None:
            data["source_key"] = source_key
        if acl_principals is not None:
            data["acl_principals"] = json.dumps(acl_principals)

        headers = {"Idempotency-Key": idempotency_key} if idempotency_key else {}
        response = await self._client.post(
            f"/api/v1/collections/{collection_id}/documents",
            files={"file": (filename, content, content_type)},
            data=data,
            headers=headers,
        )
        _raise_for_status(response)
        return IngestionAccepted.model_validate(response.json())

    async def get_ingestion_job(self, job_id: UUID | str) -> IngestionJobRecord:
        """Poll asynchronous ingestion job status."""
        response = await self._client.get(f"/api/v1/ingestion-jobs/{job_id}")
        _raise_for_status(response)
        return IngestionJobRecord.model_validate(response.json())

    async def retrieve(
        self,
        query: str,
        *,
        collection_ids: list[UUID | str] | None = None,
        mode: str = "dense",
        top_k: int = 5,
        metadata_filters: dict[str, Any] | None = None,
    ) -> RetrievalResponse:
        """Execute ACL-aware retrieval via `/api/v1/retrieve`."""
        payload: dict[str, Any] = {"query": query, "mode": mode, "top_k": top_k}
        if collection_ids is not None:
            payload["collection_ids"] = [str(cid) for cid in collection_ids]
        if metadata_filters is not None:
            payload["filters"] = {"metadata": metadata_filters}
        response = await self._client.post("/api/v1/retrieve", json=payload)
        _raise_for_status(response)
        return RetrievalResponse.model_validate(response.json())

    async def aclose(self) -> None:
        """Close underlying async HTTP connection pool."""
        await self._client.aclose()
