"""Contract tests for Python SDK health, ingestion, and retrieval against RAG-API-001 schemas."""

from typing import Any
from uuid import uuid4

import httpx
import pytest

from groundline_sdk import AsyncGroundlineClient, GroundlineAPIError, GroundlineClient


@pytest.mark.contract
def test_sync_sdk_health_and_m4_contracts() -> None:
    """Verify GroundlineClient parses health, index config, collection, upload, & retrieve."""
    tenant_id = uuid4()
    idx_id = uuid4()
    col_id = uuid4()
    doc_id = uuid4()
    ver_id = uuid4()
    job_id = uuid4()
    run_id = uuid4()
    chunk_id = uuid4()
    passage_id = uuid4()

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/health/live":
            return httpx.Response(200, json={"status": "alive", "checks": {}})
        if path == "/health/ready":
            return httpx.Response(
                200,
                json={
                    "status": "ready",
                    "checks": {
                        "postgresql": {"status": "up", "latency_ms": 2},
                        "qdrant": {"status": "up", "latency_ms": 3},
                    },
                },
            )
        if path == "/api/v1/index-configurations" and request.method == "POST":
            return httpx.Response(
                201,
                json={
                    "id": str(idx_id),
                    "tenant_id": str(tenant_id),
                    "name": "default-1536",
                    "version": 1,
                    "chunking_strategy": "recursive",
                    "chunking_params": {"chunk_size": 800, "chunk_overlap": 120},
                    "embedding_provider": "deterministic",
                    "embedding_model": "deterministic-1536",
                    "embedding_model_version": "v1",
                    "embedding_dimensions": 1536,
                    "sparse_strategy": "none",
                    "vector_namespace": "chunks_1536_cosine",
                    "status": "active",
                },
            )
        if path == "/api/v1/collections" and request.method == "POST":
            return httpx.Response(
                201,
                json={
                    "id": str(col_id),
                    "tenant_id": str(tenant_id),
                    "active_index_config_id": str(idx_id),
                    "name": "eng-docs",
                    "visibility": "tenant",
                    "acl_principals": [],
                    "acl_version": 1,
                },
            )
        if path == f"/api/v1/collections/{col_id}/documents" and request.method == "POST":
            assert request.headers.get("Idempotency-Key") == "idem-1"
            return httpx.Response(
                202,
                json={
                    "document_id": str(doc_id),
                    "version_id": str(ver_id),
                    "version_number": 1,
                    "sha256": "a" * 64,
                    "job_id": str(job_id),
                    "status": "queued",
                    "status_url": f"/api/v1/ingestion-jobs/{job_id}",
                },
            )
        if path == "/api/v1/retrieve" and request.method == "POST":
            return httpx.Response(
                200,
                json={
                    "retrieval_run_id": str(run_id),
                    "mode_used": "dense",
                    "degraded": False,
                    "passages": [
                        {
                            "retrieved_passage_id": str(passage_id),
                            "chunk_id": str(chunk_id),
                            "document_id": str(doc_id),
                            "document_version_id": str(ver_id),
                            "collection_id": str(col_id),
                            "content": "RTO target is 15 minutes.",
                            "source_location": {"char_start": 0, "char_end": 25},
                            "metadata": {"department": "eng"},
                            "scores": {"dense_score": 0.91},
                            "rank": 1,
                        }
                    ],
                    "diagnostics": {
                        "total_latency_ms": 14,
                        "embedding_latency_ms": 2,
                        "dense_latency_ms": 8,
                        "hydration_latency_ms": 4,
                        "candidates_evaluated": 1,
                        "stale_filtered_count": 0,
                    },
                },
            )
        return httpx.Response(404)

    sdk = GroundlineClient("http://groundline.test", api_key="glk_test1234_secretvalue")
    sdk._client = httpx.Client(
        base_url="http://groundline.test",
        transport=httpx.MockTransport(handler),
    )
    try:
        assert sdk.health_live().status == "alive"
        assert sdk.health_ready().checks["postgresql"]["status"] == "up"
        idx = sdk.create_index_configuration(name="default-1536")
        col = sdk.create_collection(name="eng-docs", active_index_config_id=idx.id)
        accepted = sdk.ingest_document(
            col.id,
            filename="rto.md",
            content=b"# RTO\nRTO target is 15 minutes.",
            content_type="text/markdown",
            idempotency_key="idem-1",
        )
        assert accepted.status == "queued"
        ret = sdk.retrieve("RTO target", collection_ids=[col.id])
        assert ret.passages[0].chunk_id == chunk_id
        assert ret.diagnostics.stale_filtered_count == 0
    finally:
        sdk.close()


@pytest.mark.contract
async def test_async_sdk_health_contract() -> None:
    """Verify AsyncGroundlineClient parses /health/live and /health/ready contracts."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health/live":
            return httpx.Response(200, json={"status": "alive", "checks": {}})
        return httpx.Response(200, json={"status": "ready", "checks": {}})

    sdk = AsyncGroundlineClient("http://groundline.test")
    sdk._client = httpx.AsyncClient(
        base_url="http://groundline.test",
        transport=httpx.MockTransport(handler),
    )
    try:
        live = await sdk.health_live()
        ready = await sdk.health_ready()
        assert live.status == "alive"
        assert ready.status == "ready"
    finally:
        await sdk.aclose()


# All public HTTP methods must use the shared error handling, including DELETE
# and the methods that exist only on the synchronous client.
_COMMON_METHODS = [
    ("health_live", (), {}),
    ("health_ready", (), {}),
    ("create_index_configuration", (), {"name": "default"}),
    ("create_collection", (), {"name": "docs", "active_index_config_id": "index"}),
    ("ingest_document", ("collection",), {"filename": "doc.txt", "content": b"doc"}),
    ("get_ingestion_job", ("job",), {}),
    ("retrieve", ("query",), {}),
]
_SYNC_ONLY_METHODS = [
    ("get_document", ("doc",), {}),
    (
        "update_document_permissions",
        ("doc",),
        {"visibility": "tenant", "inherit_collection_acl": True, "acl_principals": []},
    ),
    ("delete_document", ("doc",), {}),
]


@pytest.mark.contract
@pytest.mark.parametrize(
    ("client_type", "method", "args", "kwargs"),
    [("sync", *call) for call in _COMMON_METHODS + _SYNC_ONLY_METHODS]
    + [("async", *call) for call in _COMMON_METHODS],
)
@pytest.mark.parametrize(
    ("status_code", "error_code"),
    [(401, "AUTH_EXPIRED"), (409, "CONFLICT"), (500, None)],
)
async def test_sdk_error_contract(
    client_type: str,
    method: str,
    args: tuple[str, ...],
    kwargs: dict[str, Any],
    status_code: int,
    error_code: str | None,
) -> None:
    problem = (
        {
            "type": f"https://groundline.dev/errors/{error_code.lower()}",
            "title": "Request failed",
            "status": status_code,
            "detail": "Synthetic problem detail",
            "instance": "/example",
            "error_code": error_code,
            "request_id": "request-123",
            "trace_id": "a" * 32,
        }
        if error_code is not None
        else None
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if problem is not None:
            return httpx.Response(
                status_code,
                json=problem,
                headers={"Content-Type": "application/problem+json; charset=utf-8"},
            )
        return httpx.Response(status_code, text="Upstream service error")

    transport = httpx.MockTransport(handler)
    sdk: GroundlineClient | AsyncGroundlineClient
    if client_type == "sync":
        sdk = GroundlineClient("http://groundline.test")
        sdk._client.close()
        sdk._client = httpx.Client(base_url="http://groundline.test", transport=transport)
    else:
        sdk = AsyncGroundlineClient("http://groundline.test")
        await sdk._client.aclose()
        sdk._client = httpx.AsyncClient(base_url="http://groundline.test", transport=transport)
    try:
        with pytest.raises(GroundlineAPIError) as caught:
            call = getattr(sdk, method)
            if isinstance(sdk, AsyncGroundlineClient):
                await call(*args, **kwargs)
            else:
                call(*args, **kwargs)
        error = caught.value
        assert error.status_code == status_code
        assert error.problem == problem
        assert error.error_code == error_code
        assert error.title == (problem["title"] if problem else None)
        assert error.detail == (problem["detail"] if problem else None)
        assert error.request_id == (problem["request_id"] if problem else None)
        assert error.trace_id == (problem["trace_id"] if problem else None)
        cause = error.__cause__
        assert isinstance(cause, httpx.HTTPStatusError)
        assert error.request is cause.request
        assert error.response is cause.response
        assert error.response.status_code == status_code
        if problem is None:
            assert error.response.text == "Upstream service error"
    finally:
        if isinstance(sdk, AsyncGroundlineClient):
            await sdk.aclose()
        else:
            sdk.close()


@pytest.mark.contract
@pytest.mark.parametrize(
    ("content", "expected"),
    [
        (b"{invalid", None),
        (b"[]", None),
        (b"null", None),
        (b"\xff", None),
        (b'{"request_id": 1, "trace_id": null}', {"request_id": 1, "trace_id": None}),
    ],
)
def test_sdk_error_incomplete_problem(content: bytes, expected: dict[str, Any] | None) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            500, content=content, headers={"Content-Type": "application/problem+json"}
        )

    sdk = GroundlineClient("http://groundline.test")
    sdk._client.close()
    sdk._client = httpx.Client(
        base_url="http://groundline.test", transport=httpx.MockTransport(handler)
    )
    try:
        with pytest.raises(GroundlineAPIError) as caught:
            sdk.health_live()
        error = caught.value
        assert error.status_code == 500
        assert error.problem == expected
        assert error.error_code is None
        assert error.request_id is None
        assert error.trace_id is None
        assert isinstance(error.__cause__, httpx.HTTPStatusError)
    finally:
        sdk.close()
